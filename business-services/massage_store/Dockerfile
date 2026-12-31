FROM python:3.12-slim

ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_INDEX_URL=$PIP_INDEX_URL

COPY business-services/massage_store/requirements.txt ./
RUN pip install --upgrade pip && pip install -r requirements.txt

COPY business-services/massage_store/api ./api
COPY business-services/massage_store/agent ./agent
COPY business-services/massage_store/alembic.ini ./
COPY business-services/massage_store/migrations ./migrations
COPY business-services/massage_store/module.yaml ./

EXPOSE 8300
CMD ["sh", "-c", "alembic upgrade head && uvicorn api.main:app --host 0.0.0.0 --port 8300 --no-access-log"]
