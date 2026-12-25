# ── Build stage ──
FROM python:3.11-slim AS builder

WORKDIR /app

# Install build dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libsndfile1 \
    && rm -rf /var/lib/apt/lists/*

# Copy project files
COPY pyproject.toml .
COPY src/ src/

# Install package
RUN pip install --no-cache-dir --prefix=/install .

# ── Runtime stage ──
FROM python:3.11-slim

# Install runtime system dependencies for audio and OCR
RUN apt-get update && apt-get install -y --no-install-recommends \
    libsndfile1 \
    ffmpeg \
    tesseract-ocr \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Copy installed packages from builder
COPY --from=builder /install /usr/local

# Copy source code
COPY src/ src/
COPY alembic.ini .
COPY alembic/ alembic/

# Create non-root user and writable state directory for providers & plugin state
RUN useradd --create-home kimiko && mkdir -p /var/lib/kimiko && chown kimiko:kimiko /var/lib/kimiko
USER kimiko

EXPOSE 8000

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=15s --retries=3 \
    CMD python -c "import httpx; httpx.get('http://localhost:8000/health', timeout=5.0).raise_for_status()" || exit 1

# Run with uvicorn
CMD ["python", "-m", "uvicorn", "kimiko.main:app", \
    "--host", "0.0.0.0", "--port", "8000", \
    "--workers", "1", "--loop", "uvloop"]
