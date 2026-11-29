from conftest import WorkflowClient
import main


def test_missing_declined_and_withdrawn_consent_block_capture_and_report():
    client = WorkflowClient(main.app)
    room = client.post("/api/v2/rooms").json()
    base = "/api/v2/rooms/" + room["code"]
    choices = {"aware_of_procedure": True, "consent_data_sharing": True}
    assert client.post(base + "/patient-consent", json={}).status_code == 422
    assert client.post(base + "/doctor-start").status_code == 409
    assert client.post(base + "/patient-consent", json=choices).is_success
    assert client.post(base + "/doctor-start").is_success
    choices["consent_data_sharing"] = False
    assert client.post(base + "/patient-consent", json=choices).is_success
    assert client.get(base).json()["doctor_started"] is False
    assert client.post(base + "/doctor-start").status_code == 409
    assert client.post(base + "/end-report").status_code == 409


def test_consent_is_bound_to_patient_procedure_and_tenant():
    client = WorkflowClient(main.app)
    room = client.post("/api/v2/rooms").json()
    base = "/api/v2/rooms/" + room["code"]
    response = client.post(base + "/patient-consent", json={
        "aware_of_procedure": True, "consent_data_sharing": True,
    })
    consent = response.json()["patient_consent"]
    assert "patient_signature" not in consent
    for field in ("patient_anonymized_id", "procedure_id", "hospital_id"):
        main.ROOMS[room["code"]]["patient_consent"] = dict(consent, **{field: "other"})
        assert client.post(base + "/doctor-start").status_code == 409
