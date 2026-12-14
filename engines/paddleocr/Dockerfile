FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1

# OpenCV and PaddlePaddle runtime libraries.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      libgl1 libglib2.0-0 libgomp1 libsm6 libxext6 libxrender1 \
      ca-certificates curl \
 && rm -rf /var/lib/apt/lists/*

COPY paddleocr/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt && rm /tmp/requirements.txt

COPY common /opt/common
COPY paddleocr/app.py /opt/engine/app.py

# Paddle caches downloaded models here; mounted from ./models/model-cache.
# PADDLE_PDX_ENABLE_MKLDNN_BYDEFAULT=0 forces run_mode=paddle. PaddleX otherwise
# defaults CPU models to oneDNN (mkldnn), which hits a PIR/oneDNN conversion bug
# in PaddlePaddle 3.3.x ("ConvertPirAttribute2RuntimeAttribute not support").
ENV PYTHONPATH=/opt/common \
    PADDLE_PDX_CACHE_HOME=/models/model-cache/paddlex \
    PADDLE_PDX_ENABLE_MKLDNN_BYDEFAULT=0 \
    PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK=True \
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1 \
    FLAGS_use_mkldnn=0

WORKDIR /opt/engine
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=180s --retries=5 \
  CMD ["python", "-c", "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"]

CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
