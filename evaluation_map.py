"""Fictional training cohort; no remote results or links in the reviewer."""
import json
from pathlib import Path
from fastapi import APIRouter
from fastapi.responses import FileResponse
router = APIRouter()
@router.get("/v2/assets/evaluation-galaxy.js")
def script():
    return FileResponse("static/evaluation-galaxy.js", media_type="text/javascript")
@router.get("/api/v2/evaluation/live")
def cohort():
    patients = json.loads(Path("static/cohort-index.json").read_text(encoding="utf-8"))
    return {"patients": patients, "models": [], "runs": [], "batch": "training", "checked": None}
