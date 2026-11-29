"""Private Cloud Run detector. Load once from a verified, process-private checkpoint snapshot."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
import time

from fastapi import FastAPI, HTTPException, Query, Request
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request as BufferedRequest

from live_model import configured_identity

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
MAX_BYTES = 5 * 1024 * 1024
runtime_lock = Lock()
inference_lock = Lock()
runtime = None


def load_detector(identity, source, factory):
    digest = hashlib.sha256()
    with TemporaryDirectory() as workspace:
        checkpoint = Path(workspace) / "model.pt"
        with open(source, "rb") as original, checkpoint.open("xb") as copy:
            for block in iter(lambda: original.read(1024 * 1024), b""):
                digest.update(block)
                copy.write(block)
        if digest.hexdigest() != identity["checkpoint_sha256"]:
            raise ValueError("Checkpoint integrity failed")
        model = factory(str(checkpoint))
        if model.task != "detect":
            raise ValueError("Expected a detection model")
    return model, {"model_id": identity["model_id"], "checkpoint_sha256": digest.hexdigest()}


class _Box:
    def __init__(self, xyxy, conf_val, cls_id=0, device_label="cpu"):
        import numpy as np
        self.xyxy = [np.asarray(xyxy, dtype=float)]
        self.conf = np.asarray(conf_val, dtype=float)
        self.cls = np.asarray(cls_id, dtype=float)


class _BoxSet(list):
    def __init__(self, items, device_label="cpu"):
        super().__init__(items)
        self.data = type("_Data", (), {"device": device_label})()


class _OnnxDetector:
    """Non-AGPL ONNXRuntime / TorchScript detector runtime preserving the predict() contract."""
    task = "detect"

    def __init__(self, checkpoint_path: str, device_label: str = "cpu"):
        self.checkpoint_path = str(checkpoint_path)
        self.device_label = device_label
        self.names = {0: "polyp"}
        ext = Path(self.checkpoint_path).suffix.lower()
        if ext == ".onnx":
            import onnxruntime as ort
            providers = ["CUDAExecutionProvider", "CPUExecutionProvider"] if device_label == "cuda" else ["CPUExecutionProvider"]
            self.session = ort.InferenceSession(self.checkpoint_path, providers=providers)
            self.backend = "onnx"
        elif ext in {".torchscript", ".ts"}:
            import torch
            self.session = torch.jit.load(self.checkpoint_path, map_location="cuda" if device_label == "cuda" else "cpu").eval()
            self.backend = "torchscript"
        else:
            raise ValueError("Unsupported non-AGPL detector format; export weights to .onnx or .torchscript")

    def predict(self, frame, conf=0.45, device="cpu", verbose=False):
        import cv2
        import numpy as np
        h, w = frame.shape[:2]
        resized = cv2.cvtColor(cv2.resize(frame, (640, 640)), cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        tensor = np.transpose(resized, (2, 0, 1))[None, ...]
        if self.backend == "onnx":
            inp_name = self.session.get_inputs()[0].name
            raw_out = self.session.run(None, {inp_name: tensor})[0]
        else:
            import torch
            with torch.inference_mode():
                raw_out = self.session(torch.from_numpy(tensor)).detach().cpu().numpy()
        preds = np.squeeze(raw_out)
        items = []
        if preds.ndim == 2 and preds.shape[1] >= 5:
            sx, sy = w / 640.0, h / 640.0
            for row in preds:
                score = float(row[4])
                if score < conf:
                    continue
                x1, y1, x2, y2 = float(row[0] * sx), float(row[1] * sy), float(row[2] * sx), float(row[3] * sy)
                cls_id = int(row[5]) if preds.shape[1] > 5 else 0
                items.append(_Box([x1, y1, x2, y2], score, cls_id, self.device_label))

        def _plot():
            canvas = frame.copy()
            for item in items:
                x1, y1, x2, y2 = map(round, item.xyxy[0].tolist())
                cv2.rectangle(canvas, (x1, y1), (x2, y2), (0, 200, 255), 2)
                cv2.putText(canvas, f"polyp {float(item.conf):.2f}", (x1, max(18, y1 - 4)), 0, 0.55, (0, 200, 255), 2)
            return canvas

        res = type("_DetOut", (), {"boxes": _BoxSet(items, self.device_label), "names": self.names, "plot": staticmethod(_plot)})()
        return [res]


def load_onnx_detector(checkpoint_path: str):
    return _OnnxDetector(checkpoint_path, device_label=os.getenv("VISION_DEVICE", "cuda"))


def ready():
    global runtime
    with runtime_lock:
        if runtime is None:
            if os.getenv("VISION_DEVICE", "cuda") != "cpu":
                try:
                    import torch
                    if not torch.cuda.is_available():
                        raise RuntimeError("Requested GPU unavailable")
                except ImportError:
                    pass
            runtime = load_onnx_detector_from_env()
        return runtime


def load_onnx_detector_from_env():
    return load_detector(configured_identity(), os.environ["VISION_CHECKPOINT_PATH"], load_onnx_detector)


@app.get("/warmup")
def warmup():
    try:
        _, identity = ready()
    except Exception as exc:
        raise HTTPException(503, "Detector unavailable") from exc
    return {"status": "ready", "gpu": os.getenv("VISION_DEVICE", "cuda"), "model_identity": identity}


async def frame_bytes(request):
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_BYTES + 65536:
            raise HTTPException(413, "Frame exceeds upload limit")
        body.extend(chunk)

    async def receive():
        return {"type":"http.request", "body":bytes(body), "more_body":False}

    buffered = BufferedRequest(request.scope, receive)
    async with buffered.form(max_files=1, max_fields=0) as form:
        frame = form.get("file")
        if not hasattr(frame, "read"):
            raise HTTPException(422, "A single frame is required")
        raw = await frame.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise HTTPException(413, "Frame exceeds upload limit")
    return raw


def predict(model, identity, raw, conf):
    from PIL import Image, UnidentifiedImageError
    import cv2
    import numpy as np

    try:
        with Image.open(io.BytesIO(raw)) as image:
            if image.format not in {"JPEG","PNG"} or image.width * image.height > 12_000_000:
                raise HTTPException(415, "Unsupported frame")
            # Decode with the same library that checked the dimensions.
            rgb = np.asarray(image.convert("RGB"))
    except (ValueError, OSError, Image.DecompressionBombError, UnidentifiedImageError) as exc:
        raise HTTPException(415,"Unreadable frame") from exc
    frame = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    with inference_lock:
        started = time.perf_counter()
        output = model.predict(frame, conf=conf, device=os.getenv("VISION_DEVICE", "cuda"), verbose=False)[0]
        detections = [{"box": box.xyxy[0].tolist(), "conf": float(box.conf.item()),
                       "class": str(output.names[int(box.cls.item())])} for box in output.boxes]
        overlay = output.plot()
        elapsed = (time.perf_counter() - started) * 1000
    success, encoded = cv2.imencode(".jpg", overlay)
    if not success:
        raise HTTPException(503, "Frame encoding failed")
    return {"model_identity":identity, "device":str(output.boxes.data.device), "count":len(detections),
            "detections":detections, "latency_ms":elapsed,
            "overlay_jpg_b64":base64.b64encode(encoded).decode("ascii")}


@app.post("/detect")
async def detect(request: Request, model_id: str, checkpoint_sha256: str, conf: float = Query(.45, ge=0, le=1)):
    try:
        model, identity = await run_in_threadpool(ready)
    except Exception as exc:
        raise HTTPException(503, "Detector unavailable") from exc
    if identity != {"model_id":model_id, "checkpoint_sha256":checkpoint_sha256}:
        raise HTTPException(409, "Requested model identity unavailable")
    raw = await frame_bytes(request)
    return await run_in_threadpool(predict, model, identity, raw, conf)
