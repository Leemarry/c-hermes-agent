ARG RUNTIME_BASE=python:3.12-slim
FROM ${RUNTIME_BASE}
USER root
WORKDIR /app
ARG PIP_INDEX_URL=https://pypi.org/simple
RUN --mount=type=secret,id=build_ca \
    if [ -f /run/secrets/build_ca ]; then export PIP_CERT=/run/secrets/build_ca; fi \
    && python -m pip install --timeout 30 --no-cache-dir 'lark-oapi==1.6.8' 'croniter==6.0.0' 'websockets==15.0.1' 'httpx>=0.27,<1'
COPY --chmod=0444 plugins/hermes-drawer-hub/event_bridge.py ./event_bridge.py
COPY --chmod=0444 services/channel-agent-runtime/*.py ./
USER 10001
CMD ["python","-u","runtime.py"]
