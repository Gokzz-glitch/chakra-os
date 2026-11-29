# CHAKRA GI Clinical OS (V2) — Buildathon Submission Pack

> **Mission.** Reduce the work of preparing a colonoscopy report while preserving the clinician’s ability to inspect the source evidence and approve the final text. The current prototype supports an evaluation with synthetic cases.

---

## 1. Live Deployment URLs

| Component | Target Role / Description | Live URL |
| :--- | :--- | :--- |
| **Backend Console** | Model configuration, 6-digit room pairing, GCS demo video tester, BigQuery analytics | [https://chakra-os-219670109842.asia-south1.run.app/v2/admin](https://chakra-os-219670109842.asia-south1.run.app/v2/admin) |
| **Mobile Scope Bridge** | Camera capture or GCS demo video streamer (Range/206 & OpenCV fallback) | [https://chakra-os-219670109842.asia-south1.run.app/v2/phone](https://chakra-os-219670109842.asia-south1.run.app/v2/phone) |
| **Doctor Clinical HUD** | Standby gate, live candidate overlays, Gemini voice copilot, bilingual discharge, HITL sign-off | [https://chakra-os-219670109842.asia-south1.run.app/v2/doctor](https://chakra-os-219670109842.asia-south1.run.app/v2/doctor) |
| **Real-Time L4 CADe Vision** | Cloud Run NVIDIA L4 GPU worker (24GB VRAM, TensorRT/PyTorch) | [https://chakra-vision-219670109842.asia-southeast1.run.app/warmup](https://chakra-vision-219670109842.asia-southeast1.run.app/warmup) |
| **BigQuery MCP Warehouse** | Read-only clinical DW analytics endpoint (`chakra_clinical_dw.procedures`) | `https://bigquery.googleapis.com/mcp` |
| **Legacy V1 Prototype** | Single-image upload and report prototype | [https://chakra-os-219670109842.asia-south1.run.app/v1](https://chakra-os-219670109842.asia-south1.run.app/v1) |

---

## 2. Technical Architecture Diagram

```mermaid
flowchart TB
    subgraph ClientLayer ["Edge & Client Capture Layer"]
        Phone["📱 Mobile Phone Scope Bridge<br/>(/v2/phone)<br/>Live Camera / GCS Video Streamer"]
        DoctorHUD["🩺 Doctor Clinical HUD<br/>(/v2/doctor)<br/>Standby Gate · Candidate Overlays · Voice Dictation"]
        AdminConsole["⚙️ Admin Console<br/>(/v2/admin)<br/>Model Registry · 6-Digit Code · Direct Inference"]
    end

    subgraph MumbaiRegion ["Google Cloud Region: asia-south1 (Mumbai)"]
        ChakraOS["⚡ chakra-os (Cloud Run)<br/>FastAPI · WebSockets · Range/206 Streaming<br/>Service Account: chakra-review-runtime"]
        BQ["📊 Google BigQuery Warehouse<br/>Dataset: chakra_clinical_dw.procedures<br/>PDR / BBPS Telemetry · MCP Endpoint"]
    end

    subgraph SingaporeRegion ["Google Cloud Region: asia-southeast1 (NVIDIA L4 Compute)"]
        ChakraVision["🔥 chakra-vision (Cloud Run L4 GPU)<br/>NVIDIA L4 24GB VRAM · Scale-to-Zero<br/>CADe candidate boxes"]
    end

    subgraph GlobalAI ["Google Vertex AI & Cloud Storage (Global)"]
        GeminiFlash["🧠 Gemini 3.8 Flash<br/>Filtered Voice Note Parsing<br/>Bilingual Clinical Narrative (EN/TA)<br/>FHIR R4 report draft"]
        GeminiTTS["🔊 Gemini 3.8 Flash Lite TTS<br/>Empathetic Patient Audio Discharge<br/>English & Natural Tamil (Kore Voice)"]
        GCS["🗄️ Google Cloud Storage<br/>Bucket: girpolypposframesrealcolon-chakra-models<br/>Model Weights · Demo Clips · Evidence JPEGs"]
    end

    %% Connections
    AdminConsole -->|Create Room & Config| ChakraOS
    Phone <-->|WebSocket Depth-1 Relay /ws/v2/{code}/phone| ChakraOS
    DoctorHUD <-->|WebSocket Telemetry /ws/v2/{code}/doctor| ChakraOS
    ChakraOS -->|Asynchronous Frame Inference (3s timeout)| ChakraVision
    ChakraVision -->|Detections & Latency| ChakraOS
    ChakraOS -->|Filtered structured input| GeminiFlash
    GeminiFlash -->|Structured BBPS & Lesion Dictation| ChakraOS
    ChakraOS -->|Patient Discharge Text| GeminiTTS
    GeminiTTS -->|WAV Audio Bytes| DoctorHUD
    ChakraOS -->|Evidence Keyframes| GCS
    ChakraOS -->|Stream ldpolyp / sun_seg / 1_35.avi| GCS
    DoctorHUD -->|Mandatory HITL Attested Sign-Off| ChakraOS
    ChakraOS -->|Procedure Quality Metrics Insert| BQ
```

---

## 3. Evaluator Rubric Mapping

### 1. Founder Profile & Founding Team
- **Gokul Rajasekar (Founder & Lead Architect):** Overall clinical OS architecture, endoscopy procedural workflow, and cloud systems engineering.
- **Varsha (Co-Founder & Clinical Operations):** Clinical workflow ergonomics, physician usability validation, and procedural safety protocols.
- **Girupa (Co-Founder & AI Systems):** Curator of the girpolypposframesrealcolon polyp-positive training pipeline built on open-access colonoscopy corpora (including Biffi et al.'s CC BY 4.0 REAL-Colon); NVIDIA L4 edge model deployment and CADe optimization.
- **Jayasri (Co-Founder & Healthcare Compliance):** Ayushman Bharat Digital Mission (ABDM) integration, NRCeS FHIR R4 `DiagnosticReportRecord` schemas, and patient de-identification compliance.
- **Deep Clinical Reality Grounding:** Understands clinical ergonomics—endoscopists cannot look away from surgical monitors, cannot touch physical keyboards in sterile suites, and will reject systems that generate false-positive optical malignancy claims.
- **Interoperability work.** Prototype reports include structured observations and a FHIR-style DiagnosticReport. External conformance testing remains a release milestone.

### 2. Product Potential & Regulatory Navigation
- **Intended use.** The prototype separates report drafting from visual candidate detection. Clinical release requires an intended-use and safety review.
- **Equipment fit.** A phone or tablet can supply camera frames. Compatibility with each named tower, capture path and workflow requires a documented site test.

### 3. Market Viability & Unit Economics
- **Cost per case.** The cloud architecture supports metering. A dedicated pilot will reconcile compute, AI, storage and network charges to completed signed cases. Current artifacts contain no case-level billing reconciliation. [Pilot measurement protocol](evaluation/PILOT_MEASUREMENTS.md)
- **Buyer evidence.** Target endoscopy units that spend clinician time correcting and signing procedure reports. Measure paired completion times and request a priced pilot decision from the budget owner.

### 4. Technical Architecture Excellence
- **Zero-Key Least Privilege IAM:** Runtime executes exclusively under `chakra-review-runtime@girpolypposframesrealcolon.iam.gserviceaccount.com` without hardcoded API keys.
- **Frame processing.** The relay can drop frames during inference. Measure capture-to-display latency, its tail and dropped-frame fraction for each worker and deployment.
- **Deployment geography.** The historical demo connects a Mumbai application and Singapore vision worker. Record every service location and verify the intended data-handling requirements for a pilot.
- **Universal Video Streaming:** GCS clips stream via HTTP 206 Range requests for `.mp4` and an OpenCV frame-extraction fallback for legacy `.avi` files.
- **Mandatory HITL Attestation Gate:** BigQuery commit is structurally blocked with HTTP 400 unless the clinician explicitly verifies findings and confirms pathology remains pending.

### 5. Deep Use of Google AI & Cloud Stack
- **Vertex AI.** The prototype filters dictation and drafts structured observations and bilingual notes for clinician confirmation.
- **Text-to-speech.** Generate English and Tamil discharge audio for review.
- **Cloud Run vision.** The worker returns candidate detections and records its processing time. The displayed frame also incurs capture, network and rendering time.
- **BigQuery.** Attested case records feed procedure counts, preparation and withdrawal-time analytics.

---

## 4. What the evidence establishes

The archived cohort has 60 unique videos, four model passes per video and 240 completed runs. The receipts count 15 CUDA runs and 225 CPU runs. All four models flagged at least one frame in each of the 20 negative-labeled videos. These outcomes support the replay workflow and expose an alert burden for clinician evaluation. [Run receipts](evaluation/verified-results.json) · [Interpretation and scoring](evaluation/EVIDENCE.md)

Run `python -m pytest -v` for offline workflow and security coverage. The suite uses synthetic inputs and substitutes for inference, storage and BigQuery. The five-video fixture supplies a 22.4 ms worker response. Live HUD latency, clinician time saved and cost per signed case each require their own measurement. [Fixture scope](HYBRID_TEST_REPORT.md) · [Pilot measurement protocol](evaluation/PILOT_MEASUREMENTS.md)

## 5. Crisp 3-Minute Live Demo Script

### Minute 1: Setup, 6-Digit Pairing & Video Bridge
1. **Open Backend Console:** Navigate to `https://chakra-os-219670109842.asia-south1.run.app/v2/admin`.
2. **Observe System State:** Green status pills indicate Cloud Run NVIDIA L4 is online and BigQuery is ready.
3. **Mint Pairing Code:** Click **"New 6-Digit Code"** (e.g., `313996`). Procedure ID is auto-assigned (`PROC-20261120-313996`).
4. **Open Mobile Scope Bridge:** In a phone or adjacent browser tab, open `/v2/phone?code=313996`.
5. **Select Cloud Demo Video:** Choose `ldpolyp_clip01.mp4` from the dropdown and click **"Stream Clip"**. The status indicator turns green: *"Paired to Room 313996 · Streaming cloud_demo"*.
6. **Notice Doctor HUD State:** The Doctor HUD remains locked in **Standby**. No bounding boxes or AI overlays appear yet (Clinical Safety Gate).

### Minute 2. Candidate overlays and voice dictation
1. **Open Doctor HUD:** Open `/v2/doctor?code=313996`.
2. **Review Standby Gate:** Banners show *"Doctor Gate Locked (Standby)"*.
3. Start the synthetic procedure. Observe the overlay, worker identity and any unavailable or dropped-frame indicators.
4. **Sterile Voice Dictation:** Click **"Sample Dictation"** (or use microphone):
   > *"BBPS right 3 transverse 3 left 2, 7mm sessile candidate in cecum, cold snare planned."*
5. Inspect the extracted fields and correct them against the sample dictation before approving the measurements.

### Minute 3: End Procedure, Gemini Bilingual Discharge, HITL Sign-Off & BigQuery Commit
1. **End Procedure:** Click **"End Procedure & Generate Report"**.
2. **Review Clinical Report Modal:**
   - Preliminary clinical narrative generated by Gemini 3.8 Flash.
   - Surveillance interval calculated (e.g., 7–10 years per USMSTF/ESGE 2020 guidelines).
   - Pathology explicitly flagged as **`PENDING_HISTOPATHOLOGY`**.
3. **Listen to Bilingual Discharge:**
   - Click **"🔊 Speak English Discharge (Gemini TTS)"** — listens to clear post-procedure instructions.
   - Click **"🔊 Speak Tamil Discharge (Gemini TTS)"** — listens to natural Tamil instructions synthesized via `gemini-3.8-flash-lite-tts` (Kore voice).
4. **Verify HITL Attestation Safety Gate:**
   - Attempt to click Sign-Off without checking the attestation box: the button is disabled, protecting against accidental or unverified commits.
   - Check **"Mandatory Physician HITL Attestation"**.
5. **Sign-Off & BigQuery Commit:**
   - Click **"Sign-Off & Commit to BigQuery Warehouse"**.
   - Inspect the receipt and any write errors. Confirm a durable signed case before counting the task complete.
   - Switch back to `/v2/admin` and refresh BigQuery Metrics to observe the live audit update!
