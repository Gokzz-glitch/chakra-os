import copy
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from google.api_core.exceptions import Conflict

import clinical_pipeline
import main
import signed_reports


client = TestClient(main.app)


def headers(role="clinician"):
    return {"origin": "http://testserver", "x-goog-iap-jwt-assertion": role}


def draft_data(procedure="test-procedure"):
    payload = {
        "procedure_id": procedure, "bbps_scores": {"right": 1, "transverse": 2, "left": 3},
        "endoscopist_id": "operator-supplied", "patient_anonymized_id": "synthetic-subject",
        "withdrawal_time_seconds": 512,
    }
    return payload, main.build_clinical_report(payload, hitl_approved=False)


def test_reviewed_report_survives_restart_exactly_and_retries_once(monkeypatch):
    payload, report = draft_data()
    original = copy.deepcopy(report)
    draft = signed_reports.save_draft(payload, report, "legacy")
    procedure = draft["procedure_id"]
    digest = draft["draft_digest"]
    report["narrative"]["findings_summary"] = "Changed after review"
    main.SESSIONS_V1.clear()
    commit = Mock(return_value={"bq_errors": []})
    monkeypatch.setattr(main, "commit_and_query_bq", commit)
    monkeypatch.setattr(main, "build_clinical_report", Mock(side_effect=AssertionError("Regenerated draft")))
    read_url = f"/api/v2/reports/{procedure}"
    assert client.get(f"{read_url}/drafts/{digest}", headers=headers("operator")).status_code == 403
    archived = client.get(f"{read_url}/drafts/{digest}", headers=headers()).json()["report"]
    assert archived == dict(original, draft_digest=digest)
    url = f"/api/signoff/{procedure}"
    assert client.post(url, headers=headers(), json={"hitl_attested": True}).status_code == 409
    data = {"hitl_attested": True, "draft_digest": digest, "signed_by": "ignored"}
    result = client.post(url, headers=headers(), json=data)
    assert result.status_code == 200, result.text
    signed = result.json()
    assert client.post(url, headers=headers(), json=data).json() == signed
    assert client.get(f"{read_url}/signed", headers=headers()).json() == signed
    assert client.get(f"{read_url}/signed", headers=headers("operator")).status_code == 403
    final = copy.deepcopy(signed["report"])
    evidence = final.pop("attestation")
    assert evidence["signed_by"] == "clinician@example.invalid"
    assert evidence["draft_digest"] == digest and evidence["signed_at"]
    assert final.pop("draft_digest") == digest and final["status"] == "FINAL"
    assert final["abdm_fhir_r4"]["status"] == "final"
    final["status"], final["abdm_fhir_r4"]["status"] = "PRELIMINARY", "preliminary"
    assert final == original
    commit.assert_called_once()


def test_room_signoff_rejects_stale_or_ungated_drafts(monkeypatch):
    operator = headers("operator")
    code = client.post("/api/v2/rooms", headers=operator).json()["code"]
    base = f"/api/v2/rooms/{code}"
    consent = {"aware_of_procedure": True, "consent_data_sharing": True}
    assert client.post(base + "/patient-consent", headers=operator, json=consent).is_success
    assert client.post(base + "/doctor-start", headers=headers()).is_success
    measurements = {"right": 1, "transverse": 2, "left": 3, "max_mm": 7}
    def generate():
        assert client.post(base + "/measurements", headers=headers(), json=measurements).is_success
        result = client.post(base + "/end-report", headers=headers())
        assert result.is_success, result.text
        return result.json()["report"]
    first = generate()
    measurements["max_mm"] = 12
    second = generate()
    payload = {"draft_digest": first["draft_digest"], "hitl_attested": True}
    assert client.post(base + "/signoff", json=payload, headers=headers()).status_code == 409
    payload["draft_digest"] = second["draft_digest"]
    recovery = "/api/signoff/" + second["procedure_id"]
    assert client.post(recovery, json=payload, headers=headers()).status_code == 409
    commit = Mock(side_effect=[{"bq_errors": [{"reason": "failed"}]}, {"bq_errors": []}])
    monkeypatch.setattr(main, "commit_and_query_bq", commit)
    assert client.post(base + "/signoff", json=payload, headers=headers()).status_code == 503
    assert client.get(f"/api/v2/reports/{second['procedure_id']}/signed", headers=headers()).status_code == 404
    main.ROOMS.clear()
    recovered = client.post(recovery, json=payload, headers=headers())
    assert recovered.is_success, recovered.text
    assert recovered.json()["report"]["narrative"] == second["narrative"]
    assert commit.call_count == 2


def test_competing_attestations_have_one_winner():
    payload, report = draft_data()
    digest = signed_reports.save_draft(payload, report, "legacy")["draft_digest"]
    barrier = Barrier(2)
    commit = Mock(return_value={"bq_errors": []})
    def attempt(signer):
        barrier.wait(timeout=3)
        try:
            return signed_reports.finalize(payload["procedure_id"], digest, signer, commit)["report"]["attestation"]["signed_by"]
        except HTTPException as exc:
            assert exc.status_code == 409
            return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(attempt, ["clinician-a", "clinician-b"]))
    assert sum(value is not None for value in outcomes) == 1
    commit.assert_called_once()


def test_failed_journal_write_cannot_create_final_receipt(monkeypatch):
    payload, report = draft_data()
    digest = signed_reports.save_draft(payload, report, "legacy")["draft_digest"]
    real_blob = signed_reports._blob
    blocked = Mock()
    blocked.upload_from_string.side_effect = OSError("offline")
    def outage(procedure, suffix):
        obj = real_blob(procedure, suffix)
        if suffix == "attestation.json":
            obj.upload_from_string = blocked.upload_from_string
        return obj
    monkeypatch.setattr(signed_reports, "_blob", outage)
    commit = Mock()
    with pytest.raises(HTTPException) as failure:
        signed_reports.finalize(payload["procedure_id"], digest, "clinician", commit)
    assert failure.value.status_code == 503
    commit.assert_not_called()


def test_warehouse_joins_existing_commit_and_retries_only_terminal_failures(monkeypatch):
    payload, report = draft_data()
    report["attestation"] = {"signed_at": "2026-01-01T00:00:00+00:00"}
    bq = clinical_pipeline.bigquery.Client()
    bq.query.side_effect = Conflict("job already exists")
    failed, succeeded = Mock(error_result={"reason": "internalError"}), Mock(error_result=None)
    bq.get_job.side_effect = [failed, succeeded]
    monkeypatch.setattr(clinical_pipeline, "get_bq_analytics", Mock(side_effect=RuntimeError))
    result = clinical_pipeline.commit_and_query_bq(payload, report, True)
    assert result["bq_errors"] == [] and result["analytics_status"] == "unavailable"
    failed.result.assert_not_called()
    succeeded.result.assert_called_once()
    first, second = bq.query.call_args_list
    assert first.args[0].startswith("MERGE ") and "T.hospital_id = S.hospital_id" in first.args[0]
    assert first.kwargs["job_id"][:-1] == second.kwargs["job_id"][:-1]
    assert first.kwargs["job_id"].endswith("_0") and second.kwargs["job_id"].endswith("_1")
