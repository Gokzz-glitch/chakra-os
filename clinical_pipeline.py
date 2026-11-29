from security_settings import TENANT, REGION, PROJECT as PROJECT_ID, MEDIA_BUCKET as GCS_BUCKET
import base64, datetime, hashlib, io, json, os, re, uuid, wave
from typing import Any, Dict, List, Optional, Tuple
from google import genai
from google.genai import types
from google.cloud import bigquery, storage
from google.api_core.exceptions import Conflict
from pydantic import BaseModel

VERTEX_LOCATION = os.getenv("VERTEX_LOCATION", "global")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
TTS_MODEL = os.getenv("TTS_MODEL", "gemini-2.5-flash-preview-tts")
BQ_DATASET = f"{PROJECT_ID}.chakra_clinical_dw"
BQ_TABLE = f"{BQ_DATASET}.procedures"
MAX_EVIDENCE_BYTES = 5 * 1024 * 1024

client = None


def _get_client():
    global client
    if client is None:
        client = genai.Client(vertexai=True, project=PROJECT_ID, location=VERTEX_LOCATION)
    return client

class ClinicalNarrative(BaseModel):
    findings_summary: str
    patient_discharge_english: str
    patient_discharge_tamil: str
    snomed_conclusion: str
    red_flag_precautions_english: str

class VoiceExtraction(BaseModel):
    bbps_right: Optional[int] = None
    bbps_transverse: Optional[int] = None
    bbps_left: Optional[int] = None
    suspected_location: Optional[str] = None
    suspected_size_mm: Optional[float] = None
    clinical_note: str

def scrub_phi(text: str) -> str:
    """Redact common identifier formats in free text."""
    text = re.sub(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", "[REDACTED]", text)
    text = re.sub(r"(?i)\b(?:SSN|social security(?: number)?)\s*[:#-]?\s*\d{3}[- ]?\d{2}[- ]?\d{4}\b", "[REDACTED]", text)
    text = re.sub(r"(?i)\bpassport(?:\s+(?:no\.?|number|id))?\s*[:#-]?\s*[A-Z0-9]{6,12}\b", "[REDACTED]", text)
    # 1. 12-digit Indian National ID / Aadhaar patterns
    text = re.sub(r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}\b", "[ID-REDACTED]", text)
    # 2. 10-digit Indian Mobile phone numbers
    text = re.sub(r"\b[6-9]\d{9}\b", "[PHONE-REDACTED]", text)
    text = re.sub(r"\b\d{10}\b", "[PHONE-REDACTED]", text)
    # 3. ABHA Address / Ayushman Bharat IDs
    text = re.sub(r"\b[a-zA-Z0-9._%+-]+@abdm\b", "[ABHA-REDACTED]", text, flags=re.IGNORECASE)
    text = re.sub(r"\b\d{2}-\d{4}-\d{4}-\d{4}\b", "[ABHA-REDACTED]", text)
    # 4. Medical Record Numbers (MRN / UHID / PID)
    text = re.sub(r"\b(MRN|UHID|PID)[-:\s]*[A-Za-z0-9]+\b", "[MRN-REDACTED]", text, flags=re.IGNORECASE)
    text = re.sub(r"(?i)\b(?:DOB|date of birth|born)\s*[:=-]?\s*(?:\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}|\d{1,2}\s+[a-z]+\s+\d{4}|[a-z]+\s+\d{1,2},?\s+\d{4})", "[DOB-REDACTED]", text)
    # 6. Explicit patient name headers
    text = re.sub(r"\b(Patient|Pt|Patient Name|Name)[-:\s]+([A-Z][a-z]+(\s+[A-Z][a-z]+)*)\b", r"\1: [NAME-REDACTED]", text)
    for pattern in (
        r"\b\d{3}-\d{2}-\d{4}\b",
        r"\b\d{3}[ -]?\d{3}[ -]?\d{4}\b",
        r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b",
        r"\b[A-Z]{5}\d{4}[A-Z]\b",
        r"\b\d{14}\b",
        r"\b[A-Z]\d{7}\b",
    ):
        text = re.sub(pattern, "[REDACTED]", text)
    return text.strip()

def evaluate_bbps(r: int, t: int, l: int) -> Tuple[bool, str]:
    total = r + t + l
    ok = (total >= 6) and (r >= 2) and (t >= 2) and (l >= 2)
    msg = (
        f"Adequate (Total {total}/9; all segments >= 2)"
        if ok else f"Inadequate (Total {total}/9; segment < 2 -> repeat <= 1 yr)"
    )
    return ok, msg

def surveillance_years(n_polyps: int, max_mm: Optional[float], bbps_ok: bool) -> Tuple[int, str]:
    """Clinical surveillance interval per USMSTF/ESGE 2020 guidelines with fail-closed safety."""
    if not bbps_ok:
        return 1, "Repeat <= 1 year (inadequate bowel prep, USMSTF/ESGE 2020)"
    if n_polyps == 0:
        return 10, "10 years (normal screening, USMSTF/ESGE 2020)"
    if max_mm is None or max_mm <= 0:
        return 3, "Provisional 3 years (lesion size indeterminate; pending histopathology confirmation)"
    if n_polyps >= 5 or max_mm >= 10.0:
        return 3, "3 years (high-risk criteria: >=5 lesions or >=10 mm; pending histology)"
    if n_polyps >= 3:
        return 3, "3-5 years (3-4 small lesions; pending histology)"
    return 7, "7-10 years (1-2 small lesions <10 mm, USMSTF/ESGE 2020; pending histology)"

def parse_voice_note(transcript: str) -> Dict[str, Any]:
    if len(transcript) > 2000:
        raise ValueError("Transcript exceeds maximum allowed length of 2,000 characters")
    clean = scrub_phi(transcript[:2000])
    result = dict.fromkeys(("bbps_right", "bbps_transverse", "bbps_left", "suspected_location", "suspected_size_mm"))
    result["clinical_note"] = clean
    scores = re.search(r"\bBBPS\s*(?:right\s*)?([0-3])\s*[,/ -]\s*(?:transverse\s*)?([0-3])\s*[,/ -]\s*(?:left\s*)?([0-3])\b", clean, re.I)
    if scores:
        for name, value in zip(("bbps_right", "bbps_transverse", "bbps_left"), scores.groups()):
            result[name] = int(value)
    size = re.search(r"\b(\d{1,3}(?:\.\d+)?)\s*mm\b", clean, re.I)
    if size:
        result["suspected_size_mm"] = float(size[1])
    # Segment names following BBPS are score labels rather than lesion locations.
    locations = clean[scores.end():] if scores else clean
    match = re.search(r"\b(cecum|ascending|transverse|descending|sigmoid|rectum)\b", locations, re.I)
    if match:
        result["suspected_location"] = match[1].capitalize()
    return result


def upload_evidence_frame(proc_id: str, frame_b64: str) -> Optional[str]:
    if not frame_b64:
        return None
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", proc_id or ""):
        raise ValueError("Invalid procedure id")
    try:
        payload = frame_b64.split(",", 1)[-1].strip()
        raw = base64.b64decode(payload, validate=True)
    except Exception as exc:
        raise ValueError("Invalid evidence frame encoding") from exc
    if not raw or len(raw) > MAX_EVIDENCE_BYTES:
        raise ValueError("Evidence frame exceeds allowed size")
    if raw.startswith(b"\xff\xd8\xff"):
        ext, mime = "jpg", "image/jpeg"
    elif raw.startswith(b"\x89PNG\r\n\x1a\n"):
        ext, mime = "png", "image/png"
    else:
        raise ValueError("Unsupported evidence image format")
    try:
        st = storage.Client(project=PROJECT_ID)
        ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        blob_path = f"evidence/{proc_id}_{ts}_{uuid.uuid4().hex[:12]}.{ext}"
        blob = st.bucket(GCS_BUCKET).blob(blob_path)
        blob.upload_from_string(raw, content_type=mime)
        return f"gs://{GCS_BUCKET}/{blob_path}"
    except Exception as e:
        return f"gcs_deferred:{type(e).__name__}"

DISCHARGE_AUDIO = {
    "en": "Your clinician will review the procedure findings and explain the next steps. Please follow the discharge instructions from your care team.",
    "ta": "உங்கள் மருத்துவர் பரிசோதனை முடிவுகளையும் அடுத்த படிகளையும் விளக்குவார். உங்கள் மருத்துவக் குழு வழங்கிய வழிமுறைகளைப் பின்பற்றுங்கள்.",
}


def synthesize_discharge_audio(language: str, voice_name: str = "Kore") -> Dict[str, Any]:
    if language not in DISCHARGE_AUDIO or voice_name not in {"Kore", "Puck"}:
        raise ValueError("Unsupported audio selection")
    clean = DISCHARGE_AUDIO[language]
    last_err = None
    for model_id in (TTS_MODEL, "gemini-2.5-flash"):
        try:
            resp = _get_client().models.generate_content(
                model=model_id,
                contents=clean,
                config=types.GenerateContentConfig(
                    response_modalities=["AUDIO"],
                    speech_config=types.SpeechConfig(
                        voice_config=types.VoiceConfig(
                            prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice_name)
                        )
                    ),
                ),
            )
            for cand in (resp.candidates or []):
                for part in (cand.content.parts or []):
                    if getattr(part, "inline_data", None) and part.inline_data.data:
                        audio_bytes = part.inline_data.data
                        if not audio_bytes.startswith(b"RIFF"):
                            buf = io.BytesIO()
                            with wave.open(buf, "wb") as wf:
                                wf.setnchannels(1)
                                wf.setsampwidth(2)
                                wf.setframerate(24000)
                                wf.writeframes(audio_bytes)
                            audio_bytes = buf.getvalue()
                        return {
                            "model_used": model_id,
                            "mime_type": "audio/wav",
                            "audio_b64": base64.b64encode(audio_bytes).decode(),
                        }
        except Exception as e:
            last_err = str(e)
    return {"error": last_err or "audio_unavailable"}

def build_clinical_report(payload: Dict[str, Any], hitl_approved: bool = False) -> Dict[str, Any]:
    timer = payload.get('withdrawal_time_seconds')
    timer_text = 'incomplete' if timer is None else f'{timer/60:.1f} min'
    bbps = payload["bbps_scores"]
    bbps_ok, bbps_reason = evaluate_bbps(bbps["right"], bbps["transverse"], bbps["left"])

    # Strict Clinical Safety Gate: Never promote unverified CADe detections to approved findings
    approved = payload.get("approved_findings", [])
    max_mm = payload.get("max_mm")
    surv_yr, surv_reason = surveillance_years(len(approved), max_mm, bbps_ok)
    # Only aggregate measurements below are submitted to the narrative provider.

    prompt = (
        "You are a clinical GI reporting assistant. Draft a concise colonoscopy report and empathetic "
        "post-procedure discharge notes in clear English and natural Tamil strictly grounded in the "
        "aggregate measurements below. Explicitly note that histopathology is PENDING "
        "and never claim optical malignancy diagnosis. Include clear emergency return precautions.\n"
        f"BBPS: {bbps_reason}. Withdrawal time: {timer_text}.\n"
        f"Clinician-accepted candidates: {len(approved)}. Surveillance guidance: {surv_yr} yrs ({surv_reason}).\n"
    )
    try:
        resp = _get_client().models.generate_content(
            model=GEMINI_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=ClinicalNarrative,
                temperature=0.0,
            ),
        )
        ai = ClinicalNarrative.model_validate_json(resp.text)
    except Exception:
        ai = ClinicalNarrative(
            findings_summary=f"Colonoscopy completed. Bowel preparation was {bbps_reason}. {len(approved)} candidate lesion(s) documented. Histopathology pending.",
            patient_discharge_english="Procedure completed successfully. Rest today and resume normal diet as tolerated. Follow up for pathology results.",
            patient_discharge_tamil="கொலோனோஸ்கோபி பரிசோதனை வெற்றிகரமாக முடிந்தது. இன்று ஓய்வெடுத்து, சாதாரண உணவை உட்கொள்ளவும். பயாப்ஸி முடிவுகளுக்கு மருத்துவரை அணுகவும்.",
            snomed_conclusion="Colonoscopy procedure completed with candidate lesion documentation",
            red_flag_precautions_english="Seek immediate emergency care if you experience severe abdominal pain, persistent rectal bleeding, high fever, or dizziness.",
        )
    status = "final" if hitl_approved else "preliminary"
    consent_meta = payload.get("patient_consent", {"verified": False})
    return {
        "procedure_id": payload["procedure_id"],
        "model_used": GEMINI_MODEL,
        "status": status.upper(),
        "pathology_status": "PENDING_HISTOPATHOLOGY",
        "evidence_gcs_uri": payload.get("evidence_gcs_uri"),
        "patient_consent": consent_meta,
        "bbps": {"total": sum(bbps.values()), "adequate": bbps_ok, "reason": bbps_reason, **bbps},
        "surveillance": {"years": surv_yr, "rationale": surv_reason, "provisional": True},
        "narrative": ai.model_dump(),
        "abdm_fhir_r4": {
            "resourceType": "DiagnosticReport",
            "id": payload["procedure_id"],
            "meta": {"profile": ["https://nrces.in/ndhm/fhir/r4/StructureDefinition/DiagnosticReportRecord"]},
            "status": status,
            "code": {"coding": [{"system": "http://snomed.info/sct", "code": "73761001", "display": "Colonoscopy"}]},
            "subject": {"reference": f"Patient/{payload['patient_anonymized_id']}"},
            "extension": [
                {
                    "url": "https://nrces.in/ndhm/fhir/r4/StructureDefinition/ConsentRecord",
                    "valueString": consent_meta.get("consent_id") or "DPDP-CONSENT-AWAITING"
                }
            ],
            "effectiveDateTime": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "performer": [{"display": payload["endoscopist_id"]}],
            "conclusion": f"{ai.snomed_conclusion} [Pathology: PENDING_HISTOPATHOLOGY]",
        },
    }

def _ensure_bq_table(bq: bigquery.Client):
    ds = bigquery.Dataset(BQ_DATASET)
    ds.location = REGION
    bq.create_dataset(ds, exists_ok=True)
    schema = [
        bigquery.SchemaField("procedure_id", "STRING"),
        bigquery.SchemaField("hospital_id", "STRING"),
        bigquery.SchemaField("department_id", "STRING"),
        bigquery.SchemaField("endoscopist_id", "STRING"),
        bigquery.SchemaField("patient_anonymized_id", "STRING"),
        bigquery.SchemaField("procedure_date", "DATE"),
        bigquery.SchemaField("withdrawal_time_seconds", "INT64"),
        bigquery.SchemaField("bbps_right", "INT64"),
        bigquery.SchemaField("bbps_transverse", "INT64"),
        bigquery.SchemaField("bbps_left", "INT64"),
        bigquery.SchemaField("bbps_total", "INT64"),
        bigquery.SchemaField("bbps_adequate", "BOOL"),
        bigquery.SchemaField("polyps_detected_total", "INT64"),
        bigquery.SchemaField("adenomas_confirmed_total", "INT64"),
        bigquery.SchemaField("surveillance_interval_years", "INT64"),
        bigquery.SchemaField("hitl_signed_off", "BOOL"),
        bigquery.SchemaField("edge_device_model", "STRING"),
        bigquery.SchemaField("edge_mean_latency_ms", "FLOAT64"),
        bigquery.SchemaField("edge_mean_fps", "FLOAT64"),
        bigquery.SchemaField("inserted_at", "TIMESTAMP"),
    ]
    bq.create_table(bigquery.Table(BQ_TABLE, schema=schema), exists_ok=True)
    return schema

def get_bq_analytics() -> Dict[str, Any]:
    bq = bigquery.Client(project=PROJECT_ID, location=REGION)
    _ensure_bq_table(bq)
    sql = f"""
      SELECT endoscopist_id, COUNT(DISTINCT procedure_id) AS total_procedures,
             ROUND(100.0 * COUNTIF(bbps_adequate) / COUNT(1), 1) AS prep_adequacy_pct,
             ROUND(100.0 * COUNTIF(polyps_detected_total > 0) / COUNT(DISTINCT procedure_id), 1) AS pdr_pct,
             ROUND(AVG(withdrawal_time_seconds / 60.0), 2) AS mean_withdrawal_min,
             ROUND(AVG(edge_mean_latency_ms), 1) AS mean_gpu_ms
      FROM `{BQ_TABLE}` WHERE hospital_id = @tenant GROUP BY endoscopist_id ORDER BY total_procedures DESC LIMIT 10
    """
    rows = [dict(r) for r in bq.query(sql, job_config=bigquery.QueryJobConfig(query_parameters=[bigquery.ScalarQueryParameter("tenant", "STRING", TENANT)])).result()]
    return {"table": BQ_TABLE, "mcp_endpoint": "https://bigquery.googleapis.com/mcp", "metrics": rows}

def commit_and_query_bq(payload: Dict[str, Any], report: Dict[str, Any], hitl_approved: bool = False) -> Dict[str, Any]:
    if not hitl_approved:
        raise ValueError("Mandatory clinician HITL attestation required before BigQuery commit")
    bq = bigquery.Client(project=PROJECT_ID, location=REGION)
    schema = _ensure_bq_table(bq)
    signed_at = report["attestation"]["signed_at"]
    approved = payload.get("approved_findings", [])
    row = {
        "procedure_id": payload["procedure_id"],
        "hospital_id": TENANT,
        "department_id": "GASTRO-SUITE-B",
        "endoscopist_id": payload["endoscopist_id"],
        "patient_anonymized_id": payload["patient_anonymized_id"],
        "procedure_date": signed_at[:10],
        "withdrawal_time_seconds": int(payload["withdrawal_time_seconds"]),
        "bbps_right": report["bbps"]["right"],
        "bbps_transverse": report["bbps"]["transverse"],
        "bbps_left": report["bbps"]["left"],
        "bbps_total": report["bbps"]["total"],
        "bbps_adequate": report["bbps"]["adequate"],
        "polyps_detected_total": len(approved),
        "adenomas_confirmed_total": 0,
        "surveillance_interval_years": report["surveillance"]["years"],
        "hitl_signed_off": bool(hitl_approved),
        "edge_device_model": payload.get("edge_model", "YOLOViT-CloudRun-L4"),
        "edge_mean_latency_ms": payload.get("latency_ms"),
        "edge_mean_fps": round(1000.0 / payload["latency_ms"], 1) if (payload.get("latency_ms") or 0) > 0 else None,
        "inserted_at": signed_at,
    }
    fields = [field.name for field in schema]
    config = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter(field.name, field.field_type, row[field.name]) for field in schema
    ])
    columns = ", ".join(fields)
    source = ", ".join(f"@{name} AS {name}" for name in fields)
    values = ", ".join(f"S.{name}" for name in fields)
    sql = (f"MERGE `{BQ_TABLE}` T USING (SELECT {source}) S "
           "ON T.hospital_id = S.hospital_id AND T.procedure_id = S.procedure_id "
           f"WHEN NOT MATCHED THEN INSERT ({columns}) VALUES ({values})")
    operation = hashlib.sha256(f"{TENANT}/{row['procedure_id']}".encode()).hexdigest()
    # Identical concurrent submissions join one job. Only confirmed, terminal
    # failures can move to a new job ID. The MERGE also survives job expiry.
    for attempt in range(32):
        job_id = f"chakra_signoff_{operation}_{attempt}"
        try:
            job = bq.query(sql, job_config=config, job_id=job_id, job_retry=None)
        except Conflict:
            job = bq.get_job(job_id, project=PROJECT_ID, location=REGION)
            if job.error_result is not None:
                continue
        job.result(timeout=30, job_retry=None)
        if job.error_result is not None:
            raise RuntimeError("Warehouse commit failed")
        break
    else:
        raise RuntimeError("Warehouse commit requires operator review")
    try:
        analytics = get_bq_analytics()
    except Exception:
        return {"bq_errors": [], "analytics_status": "unavailable", "adr_metrics": [],
                "mcp_endpoint": "https://bigquery.googleapis.com/mcp"}
    return {"bq_errors": [], "analytics_status": "available", "adr_metrics": analytics["metrics"],
            "mcp_endpoint": analytics["mcp_endpoint"]}
