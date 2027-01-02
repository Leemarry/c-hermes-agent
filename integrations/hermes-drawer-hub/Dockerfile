FROM python:3.14-slim AS dependencies
WORKDIR /source
COPY vendor/hermes-agent/pyproject.toml vendor/hermes-agent/uv.lock ./
RUN --mount=type=secret,id=build_ca \
    if [ -f /run/secrets/build_ca ]; then export PIP_CERT=/run/secrets/build_ca; fi \
    && python -m pip install --no-cache-dir uv==0.14.0 \
    && uv export --frozen --extra mcp --extra feishu --no-dev --no-emit-project -o /requirements.txt --quiet \
    && python -m pip install --no-cache-dir --no-deps --require-hashes --target /deps -r /requirements.txt
COPY vendor/hermes-agent/plugin-catalog/feishu.yaml ./feishu.yaml
COPY vendor/hermes-agent/plugin-catalog/weixin.yaml ./weixin.yaml
RUN python - <<'PY'
from pathlib import Path
import hashlib, tarfile, urllib.request

def fetch_and_extract(sha: str, expected_sha256: str, yaml_name: str, subdirs: dict[str, str]):
    if f"sha: {sha}" not in Path(yaml_name).read_text().splitlines():
        raise ValueError(f"Verify new official plugin digest for {yaml_name} before upgrading")
    tgz = f"official-{sha[:8]}.tgz"
    urllib.request.urlretrieve(f"https://codeload.github.com/NousResearch/hermes-official-plugins/tar.gz/{sha}", tgz)
    if hashlib.file_digest(open(tgz, "rb"), "sha256").hexdigest() != expected_sha256:
        raise ValueError(f"Invalid official plugin archive: {tgz}")
    out_dir = f"official-{sha[:8]}"
    with tarfile.open(tgz) as archive:
        archive.extractall(out_dir, filter="data")
    for src_sub, dst_abs in subdirs.items():
        Path(f"{out_dir}/hermes-official-plugins-{sha}/{src_sub}").rename(dst_abs)

fetch_and_extract(
    "7828002508f90f974b9381c6c0dcc5a72e044526",
    "266191db28cdb0f77b0bfd61d96b86199a44f5d99ff9df57cbc55a8456bc7c74",
    "feishu.yaml",
    {"feishu": "/feishu"},
)
fetch_and_extract(
    "29d4315d151fed9cd4c8c4e196f3dc5007ad4167",
    "fafe82fe7985354bfca2bf704fb2cb748fa5b895d9862a8e771b52c15e7cc485",
    "weixin.yaml",
    {"weixin": "/weixin"},
)
PY

FROM python:3.14-slim
ENV PYTHONUNBUFFERED=1 HERMES_HOME=/data/hermes HOME=/data PYTHONPATH=/opt/hermes
RUN apt-get update && apt-get install -y --no-install-recommends bubblewrap \
    && rm -rf /var/lib/apt/lists/* && useradd --create-home --home-dir /data --uid 10001 bot
COPY --from=dependencies /deps /usr/local/lib/python3.14/site-packages
COPY vendor/hermes-agent /opt/hermes
WORKDIR /opt/bridge
COPY --from=dependencies /feishu ./feishu
COPY --from=dependencies /weixin ./weixin
COPY shared-libs/cp_shared/runtime_layers.py ./
COPY config ./config
COPY integrations/hermes-drawer-hub/*.py ./
USER bot
CMD ["python", "-m", "uvicorn", "feishu_service:create_app", "--factory", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]
