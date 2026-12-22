FROM node:20-alpine AS frontend-builder

WORKDIR /app/dashboard
COPY dashboard/package*.json ./
RUN npm ci
COPY dashboard/ ./
RUN npm run build

FROM python:3.11-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8000

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/ ./backend/
COPY demo/ ./demo/
COPY eval/ ./eval/
COPY scripts/ ./scripts/
COPY --from=frontend-builder /app/dashboard/dist ./dashboard/dist

EXPOSE 8000

CMD ["python", "scripts/start_prod.py"]
