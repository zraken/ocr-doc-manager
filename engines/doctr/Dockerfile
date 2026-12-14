FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1

# OpenCV runtime libraries used by docTR's image pipeline.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      libgl1 libglib2.0-0 libgomp1 libsm6 libxext6 libxrender1 ca-certificates curl \
 && rm -rf /var/lib/apt/lists/*

# CPU-only PyTorch build: the default wheel drags in several gigabytes of CUDA
# libraries that cannot be used on this host.
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu \
      torch==2.11.0 torchvision==0.26.0

COPY doctr/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt && rm /tmp/requirements.txt

COPY common /opt/common
COPY doctr/app.py /opt/engine/app.py

# Weights are cached under /models/model-cache/doctr and survive restarts.
ENV PYTHONPATH=/opt/common \
    DOCTR_CACHE_DIR=/models/model-cache/doctr \
    OMP_NUM_THREADS=2 \
    MKL_NUM_THREADS=2

WORKDIR /opt/engine
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=180s --retries=5 \
  CMD ["python", "-c", "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"]

CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
