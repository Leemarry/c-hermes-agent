FROM python:3.12-slim

ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_INDEX_URL=$PIP_INDEX_URL

COPY harness/pyproject.toml ./
COPY harness/app ./app
COPY harness/adapters ./adapters
RUN pip install --upgrade pip && pip install .

COPY harness/alembic.ini ./
COPY harness/alembic ./alembic
COPY harness/web-chat ./web-chat
COPY config ./config
COPY shared-libs/cp_shared ./cp_shared

EXPOSE 8200
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8200 --no-access-log"]
