FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 HERMES_HOME=/data/hermes HOME=/data
RUN --mount=type=secret,id=build_ca \
    if [ -f /run/secrets/build_ca ]; then export PIP_CERT=/run/secrets/build_ca; fi \
    && python -m pip install --no-cache-dir 'hermes-agent[feishu]==0.19.0' 'lark-oapi==1.6.8' 'qrcode==7.4.2' starlette uvicorn cryptography httpx \
    && useradd --create-home --home-dir /data --uid 10001 bot
WORKDIR /opt/feishu
COPY --chmod=644 event_bridge.py feishu_service.py ./
USER bot
CMD ["python", "-m", "uvicorn", "feishu_service:create_app", "--factory", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]
