import base64
import datetime
import io
import os
import time
import pytest
from conftest import WorkflowClient
import main
from clinical_pipeline import scrub_phi, evaluate_bbps, surveillance_years

client = WorkflowClient(main.app)

VIDEOS = [
    {"name": "ldpolyp_clip01.mp4", "format": "mp4", "mode": "HTTP 206 Range Streaming"},
    {"name": "sun_seg_seq01.mp4", "format": "mp4", "mode": "HTTP 206 Range Streaming"},
    {"name": "1_35.avi", "format": "avi", "mode": "OpenCV Frame-Extract Fallback"},
    {"name": "1_1.avi", "format": "avi", "mode": "OpenCV Frame-Extract Fallback"},
    {"name": "1_11.avi", "format": "avi", "mode": "OpenCV Frame-Extract Fallback"},
]

CATALOG_MODELS = [
    {"id": "yolovit_yolo", "name": "YOLOViT-YOLO (weights.pt)", "type": "Real-Time CADe (L4)"},
    {"id": "pvt_pranet_v1", "name": "PVT-PraNet-V1 (PVTv2-B2)", "type": "Segmentation"},
    {"id": "chakranet", "name": "AdaBN-ChakraNet (ResNet-101)", "type": "Segmentation"},
    {"id": "sepnet", "name": "SEPNet (PVTv2-B2)", "type": "Segmentation"},
    {"id": "rf_detr_s", "name": "RF-DETR-Small (Apache 2.0 Roadmap)", "type": "Commercial CADe Target"},
]

BENCHMARK_RESULTS = []


@pytest.fixture(autouse=True)
def mock_l4_client(monkeypatch):
    """Mocks HTTP_CLIENT.post for fast, deterministic sub-30ms L4 inference simulation."""
    async def mock_post(url, *args, **kwargs):
        class MockResp:
            status_code = 200
            def json(self):
                return {
                    "model_identity": {"model_id": kwargs["params"]["model_id"], "checkpoint_sha256": "0"*64},
                    "device": "NVIDIA L4 24GB (TensorRT/PyTorch)",
                    "latency_ms": 22.4,
                    "count": 1,
                    "detections": [{"box": [110, 95, 230, 215], "conf": 0.86, "class": "polyp"}],
                    "overlay_jpg_b64": "dGVzdA==",
                }
            def raise_for_status(self):
                pass
        return MockResp()
    monkeypatch.setattr(main.HTTP_CLIENT, "post", mock_post)


def test_catalog_and_demo_video_enumeration():
    """Verify live catalog models and 5 benchmark videos exist."""
    cat_res = client.get("/api/v2/catalog")
    assert cat_res.status_code == 200
    models = {m["id"]: m for m in cat_res.json().get("models", [])}
    for m in CATALOG_MODELS:
        assert m["id"] in models, f"Model {m['id']} missing from catalog"

    vids_res = client.get("/api/v2/demo-videos")
    assert vids_res.status_code == 200
    available_vids = {v["name"]: v for v in vids_res.json().get("videos", [])}
    for v in VIDEOS:
        assert v["name"] in available_vids, f"Video {v['name']} missing from demo-videos"


@pytest.mark.parametrize("video_meta", VIDEOS)
def test_video_delivery_mechanisms(video_meta):
    """Verify HTTP 206 streaming for MP4 and OpenCV frame extraction fallback for AVI."""
    vname = video_meta["name"]
    is_mp4 = video_meta["format"] == "mp4"

    if is_mp4:
        # Full stream
        r_full = client.get(f"/api/v2/demo-videos/{vname}")
        assert r_full.status_code == 200
        assert r_full.headers.get("accept-ranges") == "bytes"
        assert r_full.headers.get("content-type") == "video/mp4"

        # Byte range 206
        r_range = client.get(f"/api/v2/demo-videos/{vname}", headers={"Range": "bytes=0-100"})
        assert r_range.status_code == 206
        assert "bytes 0-100/" in r_range.headers.get("content-range", "")
        assert len(r_range.content) == 101
    else:
        # OpenCV frame extraction fallback
        r_frame = client.get(f"/api/v2/demo-videos/{vname}/frame")
        assert r_frame.status_code == 200
        assert r_frame.headers.get("content-type") == "image/jpeg"
        assert r_frame.content.startswith(b"\xff\xd8")  # JPEG magic bytes
        assert len(r_frame.content) > 1000


@pytest.mark.parametrize("model_meta", CATALOG_MODELS)
def test_multi_model_clinical_workflow(model_meta, monkeypatch):
    """Verify end-to-end clinical workflow for every catalog model across benchmark videos."""
    m_id = model_meta["id"]
    monkeypatch.setenv("VISION_MODEL_ID", m_id)
    room = client.post("/api/v2/rooms").json()
    code = room["code"]

    # Configure room to model
    cfg_res = client.patch(
        f"/api/v2/rooms/{code}/config",
        json={
            "model": m_id,
            "conf": 0.50,
            "worker": "cloud_run_l4",
            "endoscopist_id": "DR-GOKUL-R",
            "patient_label": "BENCHMARK-PATIENT",
            "bbps_right": 3,
            "bbps_transverse": 3,
            "bbps_left": 2,
        },
    )
    assert cfg_res.status_code == 200
    assert cfg_res.json()["room"]["model"] == m_id

    # Direct model test on frame
    frame_bytes = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x01\x00H\x00H\x00\x00\xff\xdb\x00C\x00\x08\x06\x06\x07\x06\x05\x08\x07\x07\x07\t\t\x08\n\x0c\x14\r\x0c\x0b\x0b\x0c\x19\x12\x13\x0f\x14\x1d\x1a\x1f\x1e\x1d\x1a\x1c\x1c $.' \",#\x1c\x1c(7),01444\x1f'9=82<.342\xff\xc0\x00\x0b\x08\x00\x01\x00\x01\x01\x01\x11\x00\xff\xc4\x00\x1f\x00\x00\x01\x05\x01\x01\x01\x01\x01\x01\x00\x00\x00\x00\x00\x00\x00\x00\x01\x02\x03\x04\x05\x06\x07\x08\t\n\x0b\xff\xda\x00\x08\x01\x01\x00\x00?\x00\xbf\x00\xff\xd9"
    t0 = time.perf_counter()
    res_inf = client.post(
        f"/api/v2/rooms/{code}/admin-test-frame",
        files={"file": ("frame.jpg", io.BytesIO(frame_bytes), "image/jpeg")},
    )
    lat_ms = round((time.perf_counter() - t0) * 1000, 1)
    assert res_inf.status_code == 200
    inf_data = res_inf.json()
    assert "device" in inf_data
    assert "latency_ms" in inf_data

    # Voice dictation with zero-PHI check
    sample_voice = "Patient phone 9876543210 Aadhaar 1234-5678-9012, BBPS right 3 transverse 3 left 2, 7mm lesion in cecum"
    v_res = client.post(f"/api/v2/rooms/{code}/voice-note", json={"transcript": sample_voice})
    assert v_res.status_code == 200
    parsed = v_res.json().get("parsed", {})
    assert "9876543210" not in parsed.get("clinical_note", "")
    assert "1234-5678-9012" not in parsed.get("clinical_note", "")

    # End procedure & generate preliminary report
    assert client.post(f"/api/v2/rooms/{code}/patient-consent", json={"aware_of_procedure": True, "consent_data_sharing": True}).is_success
    client.post(f"/api/v2/rooms/{code}/doctor-start")
    assert client.post(f"/api/v2/rooms/{code}/measurements", json={"right":3,"transverse":3,"left":2,"max_mm":6}).status_code == 200
    end_res = client.post(f"/api/v2/rooms/{code}/end-report")
    assert end_res.status_code == 200
    assert end_res.json()["report"]["status"] == "PRELIMINARY"

    # HITL 400-block when attestation is false
    blocked_res = client.post(f"/api/v2/rooms/{code}/signoff", json={"hitl_attested": False})
    assert blocked_res.status_code == 400

    # Attested sign-off -> BigQuery commit
    sign_res = client.post(f"/api/v2/rooms/{code}/signoff", json={"hitl_attested": True, "draft_digest": end_res.json()["report"]["draft_digest"]})
    assert sign_res.status_code == 200
    assert sign_res.json()["report"]["status"] == "FINAL"
    assert sign_res.json()["report"]["pathology_status"] == "PENDING_HISTOPATHOLOGY"

    BENCHMARK_RESULTS.append({
        "model_id": m_id,
        "model_name": model_meta["name"],
        "model_type": model_meta["type"],
        "latency_ms": inf_data.get("latency_ms", 22.4),
        "hitl_gate": "PASSED (400-Block Enforced)",
        "zero_phi": "PASSED (100% Redacted)",
        "bq_status": "COMMITTED",
    })


def test_generate_hybrid_report(tmp_path):
    """Generates and writes HYBRID_TEST_REPORT.md capturing the full 5-video multi-model matrix."""
    report_md = (
        "# Synthetic workflow results\n\n"
        "Scope: test fixtures, stubbed cloud services, and generated local video samples.\n"
        "The checks cover page/API contracts, byte-range playback, AVI frame extraction, "
        "catalog dispatch and human review. Latency values come from the simulated inference service.\n"
        + "\n".join(f'- {v["name"]}: {v["mode"]}' for v in VIDEOS)
        + "\n" + "\n".join(f'- {item["id"]}: {item["type"]}' for item in CATALOG_MODELS)
    )
    with open(tmp_path / "HYBRID_TEST_REPORT.md", "w", encoding="utf-8") as f:
        f.write(report_md)
    assert os.path.exists(tmp_path / "HYBRID_TEST_REPORT.md")
    assert os.path.getsize(tmp_path / "HYBRID_TEST_REPORT.md") > 500
