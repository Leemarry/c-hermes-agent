FROM python:3.12-slim
WORKDIR /app
COPY business-services/replace_me/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY business-services/replace_me/ ./
CMD ["sh", "-c", "alembic upgrade head && uvicorn api.main:app --host 0.0.0.0 --port 8400"]
