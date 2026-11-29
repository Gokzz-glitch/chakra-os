"""Live inference identity and reference label provenance regressions."""
import hashlib
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient

from conftest import WorkflowClient
from evaluation import score_cohort
import live_model
import main


api = WorkflowClient(main.app)
frame = b"\xff\xd8\xff\xe0sample"
fixture_identity = {"model_id":"yolovit_yolo","checkpoint_sha256":"0"*64}


@pytest.mark.parametrize("status", ["missing", "wrong-model", "wrong-digest"])
def test_live_identity_failure_cannot_create_successful_run(monkeypatch, status):
    code = api.post("/api/v2/rooms").json()["code"]
    before = set(main.RUN_LOGS)
    result = {"count":0, "detections":[]}
    if status != "missing":
        result["model_identity"] = dict(fixture_identity)
        if status == "wrong-model":
            result["model_identity"]["model_id"]="other-checkpoint"
        else:
            result["model_identity"]["checkpoint_sha256"]="1"*64
    post = AsyncMock(return_value=Mock(json=lambda:result))
    monkeypatch.setattr(main.HTTP_CLIENT,"post",post)
    response = api.post(f"/api/v2/rooms/{code}/admin-test-frame", files={"file":("frame.jpg",frame)})
    assert response.status_code == 503 and set(main.RUN_LOGS)==before
    assert post.await_args.kwargs["params"] == dict(fixture_identity, conf=.45)


def test_catalog_refuses_staged_and_unverified_workers(monkeypatch):
    code = api.post("/api/v2/rooms").json()["code"]
    path=f"/api/v2/rooms/{code}/config"
    res=api.get("/api/v2/catalog").json()
    assert [m["id"] for m in res["models"] if m["selectable"]]==["yolovit_yolo"]
    assert api.patch(path, json={"model":"sepnet"}).status_code==409
    monkeypatch.setattr(main.HTTP_CLIENT,"get",AsyncMock(return_value=Mock(json=lambda:{"status":"ready"})))
    assert not any(m["selectable"] for m in api.get("/api/v2/catalog").json()["models"])
    assert api.patch(path,json={"model":"yolovit_yolo"}).status_code==503


def test_persist_verified_worker_identity(monkeypatch):
    code=api.post("/api/v2/rooms").json()["code"]
    result={"model_identity":fixture_identity,"count":2,"detections":[{"conf":.8,"box":[1,2,3,4]}]*2}
    monkeypatch.setattr(main.HTTP_CLIENT,"post",AsyncMock(return_value=Mock(json=lambda:result)))
    before=set(main.RUN_LOGS)
    response=api.post(f"/api/v2/rooms/{code}/admin-test-frame",files={"file":("frame.jpg",frame)})
    assert response.is_success
    run=main.RUN_LOGS[(set(main.RUN_LOGS)-before).pop()]
    assert (run["model"],run["checkpoint_sha256"],run["frames_flagged"]) == ("yolovit_yolo","0"*64,1)


def test_worker_digest_verified_on_exact_snapshot(tmp_path):
    from evaluation.live_worker import load_detector
    src = tmp_path/"model.pt"
    src.write_bytes(b"synthetic-checkpoint")
    identity={"model_id":"mock","checkpoint_sha256":hashlib.sha256(src.read_bytes()).hexdigest()}
    def factory(snapshot):
        src.write_bytes(b"changed original")
        assert Path(snapshot).read_bytes()==b"synthetic-checkpoint"
        return Mock(task="detect")
    _,seen=load_detector(identity,src,factory)
    assert seen==identity
    with pytest.raises(ValueError,match="integrity"):
        load_detector(identity,src,lambda _:pytest.fail("deserialized unapproved weights"))


def test_worker_detect_checks_requested_identity(monkeypatch):
    from evaluation import live_worker
    monkeypatch.setattr(live_worker,"ready",lambda:(object(),fixture_identity))
    monkeypatch.setattr(live_worker,"predict",lambda m,i,b,c:{"model_identity":i,"count":0,"detections":[]})
    with TestClient(live_worker.app) as worker:
        assert worker.get("/warmup").json()["model_identity"]==fixture_identity
        assert worker.post("/detect",params=dict(fixture_identity,model_id="different"),files={"file":("f",frame)}).status_code==409
        assert worker.post("/detect",params=fixture_identity,files={"file":("f",frame)}).json()["model_identity"]==fixture_identity


def records():
    return score_cohort.read("evaluation/cohort.json"), score_cohort.read("evaluation/verified-results.json")


def test_saved_burden_matches_all_receipts_and_ui_asset():
    cohort,report=records()
    result=score_cohort.burden(cohort,report)
    assert result==score_cohort.read("static/evaluation-flag-burden.json")
    assert (result["original_frames"],result["frame_model_evaluations"])==(250877,1003508)
    negatives={row["model"]:row for row in result["by_model_and_source_label"] if row["source_video_label"]=="dataset-labeled no polyp"}
    assert {k:v["flagged_frames"] for k,v in negatives.items()}=={"yolovit_vit":1580,"chakranet":58049,"pvt_pranet":104011,"sepnet":104449}
    assert all(r["frames"]==113016 and r["flagged_clips"]==r["clips"]==20 for r in negatives.values())
    report["runs"][0]["source_sha256"]="invalid"
    with pytest.raises(ValueError):
        score_cohort.burden(cohort,report)


def test_clip_evaluation_requires_independent_complete_adjudications():
    cohort,report=records()
    full=[dict(source_sha256=c["sha256"], reviewer_1="A", reviewer_2="B", review_1="present",
               review_2="present", tie_breaker="", tie_break="", complete_blinded_review="yes") for c in cohort]
    with pytest.raises(ValueError,match="every"):
        score_cohort.score_clips(cohort,report,full[:-1])
    full[0]["review_2"]="absent"
    with pytest.raises(ValueError,match="third"):
        score_cohort.score_clips(cohort,report,full)
    full[0].update(tie_breaker="C",tie_break="absent")
    full[1].update(review_1="indeterminate",review_2="indeterminate")
    outcome=score_cohort.score_clips(cohort,report,full)
    assert outcome["unit"]=="original video"
    for score in outcome["scores"]:
        assert score["fp"]==1 and score["excluded_indeterminate"]==1 and score["tp"]+score["fn"]==58
