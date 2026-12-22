FROM python:3.11-slim

WORKDIR /app

RUN pip install --no-cache-dir fastapi uvicorn prometheus-client pydantic psycopg2-binary

COPY shop_api/ /app/shop_api/

EXPOSE 8001

CMD ["uvicorn", "shop_api.app:app", "--host", "0.0.0.0", "--port", "8001"]
