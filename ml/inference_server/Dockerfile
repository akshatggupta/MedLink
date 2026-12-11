# BioMedLM inference server (P4b.11/P4b.13) for hosts with an NVIDIA GPU (T4 or better).
# UNTESTED: built and run only on a GPU host; the development machine has no Docker or GPU.
#
# Build from the REPO ROOT (the image needs backend/app for the shared prompt/decoding code):
#   docker build -f ml/inference_server/Dockerfile -t medlink/biomedlm:local .
# Run (adapter downloaded from the Kaggle notebook output into ml/artifacts/biomedlm_lora):
#   docker run --gpus all -e BIOMEDLM_TOKEN=... -v $PWD/ml/artifacts/biomedlm_lora:/models/biomedlm_lora:ro \
#     -v hf-cache:/hf -p 127.0.0.1:8001:8001 medlink/biomedlm:local
# The base model (~10 GB fp32 download, quantised on load) is fetched from Hugging Face into
# HF_HOME on first start; it is never baked into the image or committed.
FROM pytorch/pytorch:2.6.0-cuda12.4-cudnn9-runtime

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HF_HOME=/hf \
    BIOMEDLM_ADAPTER_DIR=/models/biomedlm_lora BIOMEDLM_MERGE=1
WORKDIR /srv

COPY ml/requirements-gpu.txt /tmp/requirements-gpu.txt
RUN pip install --no-cache-dir -r /tmp/requirements-gpu.txt httpx

# Shared code: generator (prompt + 1024-token budget), LLM base/engine, safety texts.
COPY backend/app/__init__.py backend/app/safety_text.py /srv/app/
COPY backend/app/pipeline/__init__.py backend/app/pipeline/contracts.py \
     backend/app/pipeline/generator.py /srv/app/pipeline/
COPY backend/app/llm/ /srv/app/llm/
COPY ml/inference_server/server.py /srv/server.py

RUN useradd --create-home --uid 10001 llm && mkdir -p /hf /models && chown -R llm /hf /srv
USER llm
EXPOSE 8001
HEALTHCHECK --interval=30s --timeout=5s --start-period=600s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8001/healthz', timeout=4).status==200 else 1)"
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8001", "--workers", "1"]
