# ════════════════════════════════════════════════════════════════════════════
# BilikSantri — Dockerfile
# Multi-stage build untuk image yang ringan (<200MB)
# ════════════════════════════════════════════════════════════════════════════

# ─── Stage 1: Builder ─────────────────────────────────────────────────────────
FROM python:3.12-slim AS builder

# Set working directory
WORKDIR /app

# Install system dependencies needed for building some Python packages
RUN apt-get update && apt-get install -y \
    gcc \
    libffi-dev \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies ke virtual environment
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Copy dan install requirements dulu (layer caching)
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

# ─── Stage 2: Runtime ─────────────────────────────────────────────────────────
FROM python:3.12-slim AS runtime

# Metadata
LABEL maintainer="BilikSantri Team"
LABEL description="Platform Konseling Digital untuk Institusi Pendidikan"
LABEL version="1.0.0"

WORKDIR /app

# Copy virtual environment dari stage builder
COPY --from=builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Security: jangan jalankan sebagai root
RUN groupadd -r appuser && useradd -r -g appuser appuser

# Copy source code
COPY backend/ ./backend/
COPY frontend/ ./frontend/
COPY migrations/ ./migrations/

# Set ownership
RUN chown -R appuser:appuser /app

# Switch ke non-root user
USER appuser

# Environment defaults (override via docker-compose .env)
ENV PYTHONUNBUFFERED=1
ENV PYTHONDONTWRITEBYTECODE=1
ENV HOST=0.0.0.0
ENV PORT=8000

# Expose port
EXPOSE 8000

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=15s --retries=3 \
    CMD python -c "import httpx; httpx.get('http://localhost:8000/health', timeout=5)" || exit 1

# Entry point
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
