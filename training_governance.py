"""Training release authority, run review and minimal metadata manifests."""
import datetime
import json
import re
from uuid import UUID

from fastapi import HTTPException
from google.api_core.exceptions import NotFound, PreconditionFailed
from google.cloud import storage
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

import clinical_access
from security_settings import MEDIA_BUCKET, PROJECT, TENANT


def review_store():
    return storage.Client(project=PROJECT).bucket(MEDIA_BUCKET)


def release_store():
    # The runtime has read-only access. Only an independent data steward can publish this record.
    return clinical_access.bucket()


def prefix():
    return "curation/" + clinical_access.audit_ref("training-release") + "/"


def read_state(run_id):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", run_id):
        raise HTTPException(404, "Unknown run")
    obj = review_store().blob(prefix() + run_id + ".json")
    try:
        obj.reload(timeout=5)
        version = int(obj.generation)
        state = json.loads(obj.download_as_bytes(if_generation_match=version, timeout=5))
        if state.get("tenant") != TENANT or state.get("run_id") != run_id:
            raise ValueError("Unexpected curation record")
        return state, version
    except NotFound:
        return {"tenant": TENANT, "run_id": run_id}, 0
    except PreconditionFailed as exc:
        raise HTTPException(409, "Review changed; refresh and retry") from exc
    except Exception as exc:
        raise HTTPException(503, "Curation record unavailable") from exc


def save_state(state, version):
    try:
        obj = review_store().blob(prefix() + state["run_id"] + ".json")
        obj.upload_from_string(json.dumps(state), content_type="application/json", if_generation_match=version, timeout=5)
    except PreconditionFailed as exc:
        raise HTTPException(409, "Review changed; refresh and retry") from exc
    except Exception as exc:
        raise HTTPException(503, "Curation record could not be saved") from exc


class Release(BaseModel):
    """Steward-issued clearance for a specific reviewed derivative and scope."""
    model_config = ConfigDict(extra="forbid", strict=True)
    hospital_id: str
    run_id: str
    purpose: str
    training_permitted: bool
    deidentification_verified: bool
    provenance_reference: str = Field(min_length=1, max_length=256)
    permission_reference: str = Field(min_length=1, max_length=256)
    deidentification_reference: str = Field(min_length=1, max_length=256)
    derivative_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    issued_by: str = Field(min_length=1, max_length=256)
    expires_at: AwareDatetime


def release_version(run_id, release_id, clinician):
    try:
        grant = release_store().blob("training-releases/" + str(UUID(release_id)) + ".json")
        grant.reload(timeout=5)
        generation = int(grant.generation)
        release = Release.model_validate_json(grant.download_as_bytes(if_generation_match=generation, timeout=5))
    except (NotFound, ValidationError, ValueError):
        return None
    except Exception as exc:
        raise HTTPException(503, "Training clearance unavailable") from exc
    if (release.hospital_id != TENANT or release.run_id != run_id or release.purpose != "federated-learning"
            or not release.training_permitted or not release.deidentification_verified
            or release.issued_by.strip().casefold() == clinician.strip().casefold()
            or release.expires_at <= datetime.datetime.now(datetime.timezone.utc)):
        return None
    return generation, release.derivative_sha256


def is_eligible(state):
    if state.get("decision") not in ("accepted", "dismissed") or not state.get("release_id"):
        return False
    version = release_version(state["run_id"], state["release_id"], state["approved_by"])
    return version is not None and version == (state["release_version"], state["derivative_sha256"])


def present(run, state):
    view = dict(run, fl_eligible=False)
    if "decision" in state:
        view.update(review_status=state["decision"], clinician_label=state["decision"],
                    clinician_notes=state["reason"], reviewer_id=state["reviewer"], reviewed_at=state["reviewed_at"])
    view["fl_eligible"] = is_eligible(state)
    return view


def manifest():
    rows = []
    try:
        for blob in review_store().list_blobs(prefix=prefix(), timeout=10):
            if not blob.name.endswith(".json"):
                continue
            run_id = blob.name[len(prefix()):-5]
            state, _ = read_state(run_id)
            if is_eligible(state):
                rows.append({"asset_sha256": state["derivative_sha256"], "decision": state["decision"],
                             "purpose": "federated-learning", "schema_version": 1})
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(503, "Training manifest unavailable") from exc
    return "\n".join(json.dumps(row) for row in rows) + ("\n" if rows else "")
