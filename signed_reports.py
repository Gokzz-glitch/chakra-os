"""Immutable clinical drafts, single-winner attestations and sign-off receipts."""
import copy
import datetime
import hashlib
import json
import re

from fastapi import HTTPException
from google.api_core.exceptions import NotFound, PreconditionFailed

import pathology_journal
from security_settings import TENANT


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _hash(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _blob(procedure, suffix):
    return pathology_journal.bucket().blob(f"reports/{_hash(TENANT)}/{_hash(procedure)}/{suffix}")


def _read(procedure, suffix):
    try:
        return json.loads(_blob(procedure, suffix).download_as_bytes(timeout=10))
    except NotFound:
        return None
    except Exception as exc:
        raise HTTPException(503, "Report journal unavailable") from exc


def _create(procedure, suffix, data):
    """Return the winner of a conditional create, including concurrent retries."""
    try:
        _blob(procedure, suffix).upload_from_string(
            _json(data), content_type="application/json", if_generation_match=0, timeout=10)
        return data
    except PreconditionFailed:
        winner = _read(procedure, suffix)
        if winner is not None:
            return winner
        raise HTTPException(503, "Report journal update could not be verified")
    except Exception as exc:
        raise HTTPException(503, "Report journal write unavailable") from exc


def save_draft(payload, report, workflow):
    procedure = payload["procedure_id"]
    record = {"tenant": TENANT, "workflow": workflow, "payload": payload, "report": report}
    digest = _hash(_json(record))
    _create(procedure, f"drafts/{digest}.json", record)
    return dict(report, draft_digest=digest)


def _draft(procedure, digest):
    if not digest or not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise HTTPException(409, "The digest of the reviewed draft is required")
    record = _read(procedure, f"drafts/{digest}.json")
    if record is None:
        raise HTTPException(404, "Report draft unavailable")
    if (_hash(_json(record)) != digest or record["payload"]["procedure_id"] != procedure
            or record["report"]["procedure_id"] != procedure or record["tenant"] != TENANT):
        raise HTTPException(503, "Stored report integrity check failed")
    return record


def reviewed_draft(procedure, digest):
    return dict(_draft(procedure, digest)["report"], draft_digest=digest)


def signed_record(procedure):
    result = _read(procedure, "signed.json")
    if result is None:
        raise HTTPException(404, "Signed report unavailable")
    return result


def finalize(procedure, digest, signer, commit, *, room_verified=False):
    draft = _draft(procedure, digest)
    if not signer:
        raise HTTPException(403, "Authenticated clinician required")
    receipt = _read(procedure, "signed.json")
    lock = receipt["report"]["attestation"] if receipt else _read(procedure, "attestation.json")
    if lock is None:
        if draft["workflow"] == "room" and not room_verified:
            raise HTTPException(409, "Review and attest through the active procedure")
        lock = _create(procedure, "attestation.json", {
            "draft_digest": digest, "signed_by": signer,
            "signed_at": datetime.datetime.now(datetime.timezone.utc).isoformat()})
    if (lock["draft_digest"], lock["signed_by"]) != (digest, signer):
        raise HTTPException(409, "A different attestation already exists for this procedure")
    if receipt is not None:
        return receipt
    final = copy.deepcopy(draft["report"])
    final.update(status="FINAL", draft_digest=digest, attestation=lock)
    final["abdm_fhir_r4"]["status"] = "final"
    try:
        metrics = commit(draft["payload"], final, hitl_approved=True)
        if metrics.get("bq_errors"):
            raise ValueError("Warehouse rejected the signed procedure")
    except Exception as exc:
        raise HTTPException(503, "Sign-off is pending. Retry the same reviewed draft.") from exc
    return _create(procedure, "signed.json", {"report": final, "bigquery": metrics})
