FROM python:3.14-slim AS dependencies
WORKDIR /source
COPY vendor/hermes-agent/pyproject.toml vendor/hermes-agent/uv.lock ./
RUN --mount=type=secret,id=build_ca \
    if [ -f /run/secrets/build_ca ]; then export PIP_CERT=/run/secrets/build_ca; fi \
    && python -m pip install --no-cache-dir uv==0.14.0 \
    && uv export --frozen --extra mcp --extra feishu --no-dev --no-emit-project -o /requirements.txt --quiet \
    && python -m pip install --no-cache-dir --no-deps --require-hashes --target /deps -r /requirements.txt
COPY vendor/hermes-agent/plugin-catalog/feishu.yaml ./feishu.yaml
RUN python - <<'PY'
from pathlib import Path
import hashlib, tarfile, urllib.request
sha = "7828002508f90f974b9381c6c0dcc5a72e044526"
if f"sha: {sha}" not in Path("feishu.yaml").read_text().splitlines():
    raise ValueError("Verify new official Feishu plugin digest before upgrading")
urllib.request.urlretrieve(f"https://codeload.github.com/NousResearch/hermes-official-plugins/tar.gz/{sha}", "official.tgz")
if hashlib.file_digest(open("official.tgz","rb"), "sha256").hexdigest() != "266191db28cdb0f77b0bfd61d96b86199a44f5d99ff9df57cbc55a8456bc7c74":
    raise ValueError("Invalid Feishu plugin archive")
with tarfile.open("official.tgz") as archive:
    archive.extractall("official", filter="data")
Path(f"official/hermes-official-plugins-{sha}/feishu").rename("/feishu")
PY

FROM python:3.14-slim
ENV PYTHONUNBUFFERED=1 HERMES_HOME=/data/hermes HOME=/data PYTHONPATH=/opt/hermes
RUN apt-get update && apt-get install -y --no-install-recommends bubblewrap \
    && rm -rf /var/lib/apt/lists/* && useradd --create-home --home-dir /data --uid 10001 bot
COPY --from=dependencies /deps /usr/local/lib/python3.14/site-packages
COPY vendor/hermes-agent /opt/hermes
WORKDIR /opt/bridge
COPY --from=dependencies /feishu ./feishu
COPY backend/app/services/runtime_layers.py ./
COPY plugins/hermes-drawer-hub/*.py ./
USER bot
CMD ["python", "-m", "uvicorn", "feishu_service:create_app", "--factory", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]
