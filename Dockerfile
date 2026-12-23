# Stage 1: Build the frontend
FROM node:20-alpine AS build-step

# Define build arguments for environment variables
# (Vite only exposes vars prefixed VITE_ to client code — see vite.config.ts)
ARG VITE_FIREBASE_API_KEY
ARG VITE_FIREBASE_AUTH_DOMAIN
ARG VITE_FIREBASE_PROJECT_ID
ARG VITE_FIREBASE_STORAGE_BUCKET
ARG VITE_FIREBASE_MESSAGING_SENDER_ID
ARG VITE_FIREBASE_APP_ID
ARG VITE_STRIPE_API_KEY
ARG VITE_POST_HOG_API_KEY
# Drive import. Absent, the button does not render at all, which is the
# intended behaviour for a deploy that has not set them up.
ARG VITE_GOOGLE_CLIENT_ID
ARG VITE_GOOGLE_API_KEY

# Set as environment variables for the build
ENV VITE_FIREBASE_API_KEY=${VITE_FIREBASE_API_KEY}
ENV VITE_FIREBASE_AUTH_DOMAIN=${VITE_FIREBASE_AUTH_DOMAIN}
ENV VITE_FIREBASE_PROJECT_ID=${VITE_FIREBASE_PROJECT_ID}
ENV VITE_FIREBASE_STORAGE_BUCKET=${VITE_FIREBASE_STORAGE_BUCKET}
ENV VITE_FIREBASE_MESSAGING_SENDER_ID=${VITE_FIREBASE_MESSAGING_SENDER_ID}
ENV VITE_FIREBASE_APP_ID=${VITE_FIREBASE_APP_ID}
ENV VITE_STRIPE_API_KEY=${VITE_STRIPE_API_KEY}
ENV VITE_POST_HOG_API_KEY=${VITE_POST_HOG_API_KEY}
ENV VITE_GOOGLE_CLIENT_ID=${VITE_GOOGLE_CLIENT_ID}
ENV VITE_GOOGLE_API_KEY=${VITE_GOOGLE_API_KEY}

WORKDIR /app/frontend

# Copy only package files first to leverage caching
COPY frontend/package.json frontend/package-lock.json ./

# Install dependencies (including dev dependencies needed for build)
RUN npm ci --prefer-offline --no-audit --progress=false

# Copy the remaining files and build
COPY frontend/ ./
RUN npm run build && \
    npm cache clean --force && \
    rm -rf /root/.npm /tmp/*

# Stage 2: Set up the Python backend and dependencies
FROM python:3.10-slim-bookworm AS base

# Define build arguments for Firebase credentials
ARG FIREBASE_PROJECT_ID
ARG FIREBASE_PRIVATE_KEY
ARG FIREBASE_CLIENT_EMAIL
ARG FIREBASE_PRIVATE_KEY_ID
ARG FIREBASE_CLIENT_ID
ARG FIREBASE_CLIENT_CERT_URL
ARG FIREBASE_AUTH_URI
ARG FIREBASE_TOKEN_URI
ARG FIREBASE_AUTH_PROVIDER_CERT_URL

# Set as environment variables
ENV FIREBASE_PROJECT_ID=${FIREBASE_PROJECT_ID}
ENV FIREBASE_PRIVATE_KEY=${FIREBASE_PRIVATE_KEY}
ENV FIREBASE_CLIENT_EMAIL=${FIREBASE_CLIENT_EMAIL}
ENV FIREBASE_PRIVATE_KEY_ID=${FIREBASE_PRIVATE_KEY_ID}
ENV FIREBASE_CLIENT_ID=${FIREBASE_CLIENT_ID}
ENV FIREBASE_CLIENT_CERT_URL=${FIREBASE_CLIENT_CERT_URL}
ENV FIREBASE_AUTH_URI=${FIREBASE_AUTH_URI:-https://accounts.google.com/o/oauth2/auth}
ENV FIREBASE_TOKEN_URI=${FIREBASE_TOKEN_URI:-https://oauth2.googleapis.com/token}
ENV FIREBASE_AUTH_PROVIDER_CERT_URL=${FIREBASE_AUTH_PROVIDER_CERT_URL:-https://www.googleapis.com/oauth2/v1/certs}

# Set environment variables for Python
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_DEFAULT_TIMEOUT=100 \
    POETRY_VERSION=1.5.1

# Install system dependencies
RUN --mount=type=cache,target=/var/cache/apt \
    apt-get -o Acquire::Check-Valid-Until=false -o Acquire::Check-Date=false update && \
    apt-get install -y --no-install-recommends \
    build-essential \
    curl \
    supervisor \
    libpq-dev \
    python3-dev \
    gcc \
    g++ \
    make \
    cmake \
    pkg-config \
    ca-certificates \
    libssl-dev \
    libffi-dev \
    tesseract-ocr \
    # Scanned Vietnamese pages (route tesseract:vie in api/language/languages.py):
    # 0.95-0.99 of the characters, where RapidOCR's default read 0.78-0.90.
    tesseract-ocr-vie \
    # Scanned Arabic, Persian and Urdu: 97-100% of the words, RapidOCR's 0-2%.
    tesseract-ocr-ara \
    tesseract-ocr-fas \
    tesseract-ocr-urd \
    # For drafts saved as PDF (api/services/document_export.py): most scripts,
    # then Chinese and Japanese, then Korean.
    fonts-noto-core \
    fonts-droid-fallback \
    fonts-nanum \
    && rm -rf /var/lib/apt/lists/* \
    && apt-get clean

# Set working directory
WORKDIR /app

# Add the project root to the Python path
ENV PYTHONPATH /app

# Copy requirements first for better layer caching
COPY api/requirements.txt ./

# Install Python dependencies with retry logic
# torch from the CPU-only index: the default wheel adds ~2GB of CUDA
# libraries for a GPU the droplet does not have. Docling needs torch.
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --no-cache-dir --upgrade pip setuptools wheel && \
    pip install --no-cache-dir -r requirements.txt \
        --extra-index-url https://download.pytorch.org/whl/cpu

# Docling's models (page layout, table structure), the embedding model's tokenizer and RapidOCR's
# models, baked into the image so the worker never downloads anything at ingest
# time and runs offline. RapidOCR twice: Docling's copy under the artifacts
# path, one recognizer per OCR route (api/language/languages.all_ocr_routes, ch
# being the default; test_language_coverage checks this list against them),
# and rapidocr's own package-dir copy for figure-page OCR and a scan's first
# reading (docling_processor._ocr_engine).
ENV DOCLING_ARTIFACTS_PATH=/opt/docling-models \
    HF_HOME=/opt/hf
RUN docling-tools models download -o /opt/docling-models layout tableformer && \
    docling-tools models download -o /opt/docling-models rapidocr \
        --rapidocr-backend-lang onnxruntime:ch \
        --rapidocr-backend-lang onnxruntime:cyrillic \
        --rapidocr-backend-lang onnxruntime:korean \
        --rapidocr-backend-lang onnxruntime:arabic \
        --rapidocr-backend-lang onnxruntime:devanagari \
        --rapidocr-backend-lang onnxruntime:el \
        --rapidocr-backend-lang onnxruntime:th && \
    python -c "from transformers import AutoTokenizer; AutoTokenizer.from_pretrained('Qwen/Qwen3-Embedding-0.6B')" && \
    python -c "from rapidocr import EngineType as E, RapidOCR; RapidOCR(params={'Det.engine_type': E.ONNXRUNTIME, 'Cls.engine_type': E.ONNXRUNTIME, 'Rec.engine_type': E.ONNXRUNTIME})"
# Two malloc arenas instead of one per thread: Docling's threaded pipeline
# otherwise keeps freed memory and grows ~300MB over a manual (measured
# 2026-11-23, 1.6GB vs 1.3GB after 30 pages of Goodman GVXC).
ENV HF_HUB_OFFLINE=1 \
    MALLOC_ARENA_MAX=2

# Copy the rest of the backend files
COPY api/ ./api/

# What /docs shows, and its translations (api/guide.py).
COPY README.md ./
COPY docs/DEVELOPERS.md ./docs/
COPY docs/translations/ ./docs/translations/

# The backup and restore script. It runs on the host, not in here; it ships in
# the image so an install that only pulls the image still has it.
COPY syntext ./syntext

# Copy the frontend build from the first stage
COPY --from=build-step /app/frontend/build ./frontend/build

# Clean up
RUN find /usr/local -depth \
    \( \
        -type d -a -name "__pycache__" -o \
        -type f -a -name "*.pyc" -o \
        -type f -a -name "*.pyo" \
    \) -exec rm -rf '{}' + && \
    rm -rf /tmp/*

# Expose the application port
EXPOSE 3000

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=30s --retries=3 \
    CMD curl -f http://localhost:3000/health || exit 1

# Create a simple entrypoint script
RUN echo '#!/bin/sh\nexec "$@"' > /entrypoint.sh && \
    chmod +x /entrypoint.sh

# Set the entrypoint
ENTRYPOINT ["/entrypoint.sh"]

# The commit this image was built from, reported by /health. Last, so a new
# commit rebuilds only this layer. ./syntext passes it; a plain build says
# "unknown".
ARG SYNTEXT_RELEASE=unknown
ENV SYNTEXT_RELEASE=$SYNTEXT_RELEASE

# Command to start FastAPI from the project root
CMD ["python", "-m", "uvicorn", "api.app:app", "--host", "0.0.0.0", "--port", "3000"]