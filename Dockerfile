# ==========================================
# Stage 1: Build SvelteKit Frontend
# ==========================================
FROM node:22-alpine AS frontend-builder
WORKDIR /app/frontend

COPY frontend/package*.json ./
RUN npm ci

COPY frontend/ ./
RUN npm run build

# ==========================================
# Stage 2: Production Python/FastAPI Runner
# ==========================================
FROM python:3.12-slim
WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# Install build dependencies (curl for healthchecks, build-essential for linking native PyO3 Rust wheels on aarch64)
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Copy backtester engine, data scripts, and server code
COPY backtester/ ./backtester/
COPY server/ ./server/
COPY knowledge_base/ ./knowledge_base/
COPY saved_strategies.json ./
COPY pull_thetadata.py fill_missing_data.py process_optionsdx.py ./
COPY scripts/ ./scripts/


RUN mkdir -p /app/data /app/historical_data

# Copy built frontend assets from stage 1
COPY --from=frontend-builder /app/frontend/build ./frontend/build

# Expose web service port
EXPOSE 3000

CMD ["uvicorn", "server.main:app", "--host", "0.0.0.0", "--port", "3000"]
