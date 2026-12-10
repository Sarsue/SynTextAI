# Syntext's speech service (speech/app.py). Optional: docker-compose.selfhost.yml
# runs it only under the `speech` profile (CPU) or `speech-gpu` (NVIDIA GPU).
#
# CUDA=1 adds the CUDA libraries Whisper needs on a GPU (about 1 GB). A CPU
# install builds with CUDA=0 and skips them; the compose file does this for the
# `speech` profile.
FROM python:3.11-slim

ARG CUDA=1

RUN pip install --no-cache-dir --root-user-action=ignore \
        "faster-whisper==1.1.1" "requests>=2.31" "fastapi>=0.110" "uvicorn>=0.29" "nvidia-ml-py>=12" \
    && if [ "$CUDA" = "1" ]; then \
        pip install --no-cache-dir --root-user-action=ignore \
            "nvidia-cublas-cu12==12.*" "nvidia-cudnn-cu12==9.*"; \
    fi

# CTranslate2 looks for libcublas.so.12 on the library path, not in the pip
# packages; without this a GPU install fails with "libcublas.so.12 not found".
RUN printf '#!/bin/sh\nLD_LIBRARY_PATH="$(ls -d /usr/local/lib/python3.11/site-packages/nvidia/*/lib 2>/dev/null | paste -sd: -)"\nexport LD_LIBRARY_PATH\nexec "$@"\n' > /entry.sh \
    && chmod +x /entry.sh

WORKDIR /srv
COPY app.py .

# Models download on first use into HF_HOME, a volume, so they survive rebuilds.
ENV HF_HOME=/models PYTHONUNBUFFERED=1
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health', timeout=4)"
ENTRYPOINT ["/entry.sh"]
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
