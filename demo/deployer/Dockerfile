FROM python:3.11-slim

WORKDIR /app

RUN pip install --no-cache-dir fastapi uvicorn httpx pydantic

COPY deployer/ /app/deployer/

EXPOSE 8002

CMD ["uvicorn", "deployer.app:app", "--host", "0.0.0.0", "--port", "8002"]
