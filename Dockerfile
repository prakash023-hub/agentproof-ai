FROM node:24-bookworm-slim AS frontend
WORKDIR /build
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg tesseract-ocr libgomp1 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements-web.txt requirements-asr.txt ./
RUN pip install --no-cache-dir -r requirements-asr.txt
COPY . .
COPY --from=frontend /build/dist ./frontend/dist
RUN useradd --create-home --uid 1000 agentproof && mkdir -p /data && chown -R agentproof:agentproof /data /app
USER agentproof
ENV PYTHONUNBUFFERED=1 STORAGE_DIR=/data HF_HOME=/data/models
EXPOSE 8000
CMD ["python","-m","uvicorn","agentproof.api:create_app","--factory","--host","0.0.0.0","--port","8000"]
