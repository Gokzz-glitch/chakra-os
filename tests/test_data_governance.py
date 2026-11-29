"""Clinical data stays outside model prompts and unapproved training manifests."""
import datetime
import json
import uuid
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from google.genai.models import Models

import clinical_pipeline as pipeline
import main
import training_governance as governance

api = TestClient(main.app)
HEADERS = {"origin": "http://testserver", "x-goog-iap-jwt-assertion": "clinician"}
RUN = "2abe559e"
REVIEW = "/api/v2/runs/" + RUN + "/review"
APPROVAL = "/api/v2/runs/" + RUN + "/training-approval"
EXPORT = "/api/v2/runs/export-fl-manifest"


def capture_provider(monkeypatch):
    prompts = []
    def record(_self, *, contents, **kwargs):
        prompts.append(contents)
        raise RuntimeError("Synthetic service unavailable")
    monkeypatch.setattr(Models, "generate_content", record)
    return prompts


def test_provider_receives_only_aggregate_report_measurements(monkeypatch):
    prompts = capture_provider(monkeypatch)
    sentinel = "synthetic confidential phrase"
    result = pipeline.build_clinical_report({
        "procedure_id": "demo", "patient_anonymized_id": sentinel, "endoscopist_id": sentinel,
        "bbps_scores": {"right": 2, "transverse": 2, "left": 1},
        "withdrawal_time_seconds": 400, "max_mm": 7,
        "approved_findings": [{"description": sentinel, "location": sentinel, "evidence": [sentinel]}],
        "voice_notes": [sentinel], "patient_consent": {"patient_signature": sentinel},
    })
    assert result["status"] == "PRELIMINARY"
    assert len(prompts) == 1 and "Clinician-accepted candidates: 1" in prompts[0]
    assert sentinel not in prompts[0]


def test_standalone_input_rejects_free_text_and_unknown_fields(monkeypatch):
    prompts = capture_provider(monkeypatch)
    data = {"bbps_scores": {"right": 2, "left": 2, "transverse": 3}, "accepted_count": 1}
    assert api.post("/api/v2/report", json={**data, "approved_findings": [{"text": "synthetic"}]}, headers=HEADERS).status_code == 422
    assert not prompts
    assert api.post("/api/v2/report", json=data, headers=HEADERS).is_success
    assert len(prompts) == 1


def test_voice_stays_local_and_tts_is_template_only(monkeypatch):
    prompts = capture_provider(monkeypatch)
    note = "Synthetic confidential phrase. BBPS right 3 transverse 2 left 1, 7mm lesion in cecum."
    parsed = pipeline.parse_voice_note(note)
    assert (parsed["bbps_right"], parsed["bbps_transverse"], parsed["bbps_left"]) == (3,2,1)
    assert (parsed["suspected_size_mm"], parsed["suspected_location"]) == (7,"Cecum")
    assert not prompts
    assert api.post("/api/v2/tts", json={"text": note,"language":"en"}, headers=HEADERS).status_code == 422
    assert not prompts
    assert api.post("/api/v2/tts", json={"language":"ta"}, headers=HEADERS).status_code == 503
    assert prompts and set(prompts) == {pipeline.DISCHARGE_AUDIO["ta"]}


def grant(stores, **overrides):
    _, releases = stores
    identifier = str(uuid.uuid4())
    record = dict(hospital_id=main.TENANT, run_id=RUN, purpose="federated-learning",
                  training_permitted=True, deidentification_verified=True, issued_by="steward@example.invalid",
                  provenance_reference="synthetic-origin", permission_reference="synthetic-approval",
                  deidentification_reference="synthetic-verification", derivative_sha256="a"*64,
                  expires_at=(datetime.datetime.now(datetime.timezone.utc)+datetime.timedelta(days=1)).isoformat())
    record.update(overrides)
    releases.blob("training-releases/"+identifier+".json").upload_from_string(json.dumps(record), if_generation_match=0)
    return identifier


@pytest.mark.parametrize("decision",["accepted","dismissed"])
def test_review_then_clearance_then_revocation(decision, training_stores):
    assert api.get(EXPORT, headers=HEADERS).text == ""
    resp=api.post(REVIEW, headers=HEADERS, json={"decision":decision,"reason":"Synthetic clinical-only text"})
    assert resp.is_success and not resp.json()["run"]["fl_eligible"]
    assert api.get(EXPORT, headers=HEADERS).text == ""
    release_id = grant(training_stores)
    assert api.put(APPROVAL, headers=HEADERS, json={"release_id":release_id}).is_success
    row=json.loads(api.get(EXPORT, headers=HEADERS).text)
    assert row == {"asset_sha256":"a"*64,"decision":decision,"purpose":"federated-learning","schema_version":1}
    assert api.delete(APPROVAL, headers=HEADERS).is_success
    assert api.get(EXPORT,headers=HEADERS).text == ""


@pytest.mark.parametrize("override",[
    {"run_id":"unrelated"},{"hospital_id":"another-hospital"},{"training_permitted":False},
    {"deidentification_verified":False},{"issued_by":"clinician@example.invalid"},
    {"expires_at":"2000-01-01T00:00:00Z"},{"provenance_reference":""},
])
def test_training_release_is_authoritative(override,training_stores):
    api.post(REVIEW,headers=HEADERS,json={"decision":"accepted"})
    release_id = grant(training_stores, **override)
    assert api.put(APPROVAL, headers=HEADERS, json={"release_id":release_id}).status_code == 403
    assert not api.get(EXPORT,headers=HEADERS).text


def test_steward_revocation_is_effective_on_next_export(training_stores):
    _, releases = training_stores
    api.post(REVIEW,headers=HEADERS,json={"decision":"dismissed"})
    identifier=grant(training_stores)
    assert api.put(APPROVAL, headers=HEADERS, json={"release_id":identifier}).is_success
    releases.records.clear()
    assert not api.get(EXPORT,headers=HEADERS).text


def test_cloud_failure_cannot_acknowledge_review_or_change_cache(monkeypatch,training_stores):
    reviews, _ = training_stores
    original = reviews.blob
    def unavailable(name):
        obj = original(name)
        obj.upload_from_string = Mock(side_effect=RuntimeError("temporarily unavailable"))
        return obj
    monkeypatch.setattr(reviews,"blob",unavailable)
    resp=api.post(REVIEW,headers=HEADERS,json={"decision":"dismissed","reason":"a new note"})
    assert resp.status_code==503
    assert main.RUN_LOGS[RUN]["clinician_notes"] != "a new note"
    assert not reviews.records
