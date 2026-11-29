# Build from the repository root with -f evaluation/Live.Dockerfile
FROM python:3.11-slim
WORKDIR /srv/chakra
RUN pip install --no-cache-dir fastapi uvicorn[standard] onnxruntime opencv-python-headless pillow numpy python-multipart
COPY evaluation/live_worker.py live_model.py ./
RUN useradd --system --create-home visionworker
USER visionworker
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/warmup', timeout=3)"
CMD ["sh", "-c", "exec uvicorn live_worker:app --host 0.0.0.0 --port ${PORT:-8080} --no-access-log"]
