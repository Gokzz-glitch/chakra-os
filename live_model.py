"""Contract between the clinical API and its independently configured inference worker."""
import asyncio
from functools import lru_cache
import os
import re
from threading import Lock
from urllib.parse import urlsplit

from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2.id_token import fetch_id_token_credentials


def configured_identity():
    model = os.getenv("VISION_MODEL_ID", "")
    digest = os.getenv("VISION_CHECKPOINT_SHA256", "")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", model) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("Configure a model ID and an independently approved SHA-256 digest")
    return {"model_id": model, "checkpoint_sha256": digest}


def checked_identity(result):
    expected = configured_identity()
    observed = result.get("model_identity") if isinstance(result, dict) else None
    if observed != expected:
        raise ValueError("Worker identity does not match the approved model")
    return dict(observed)


@lru_cache(maxsize=4)
def credentials(audience):
    return fetch_id_token_credentials(audience, request=GoogleRequest())


token_lock = Lock()


def _auth_headers(audience):
    with token_lock:
        creds = credentials(audience)
        if not creds.valid:
            creds.refresh(GoogleRequest())
        return {"Authorization": "Bearer " + creds.token}


async def worker_headers(endpoint, production):
    if not endpoint:
        raise ValueError("Vision service is unconfigured")
    if not production:
        return {}
    url = urlsplit(endpoint)
    if url.scheme != "https" or not url.hostname or url.username or url.password or url.query or url.fragment:
        raise ValueError("A private HTTPS worker endpoint is required")
    audience = os.getenv("VISION_AUDIENCE") or f"https://{url.netloc}"
    return await asyncio.to_thread(_auth_headers, audience)
