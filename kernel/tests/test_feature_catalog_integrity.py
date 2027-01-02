"""Anti-feature-loss integrity gate, unified non-sensitive config lock & production security guard tests.

Runs in every CI/verify-all regression pass to guarantee:
1. No feature listed in config/feature-catalog.json silently loses its backend route,
   mounted frontend component, or automated test lock during refactoring.
2. config/platform-defaults.json holds zero secrets and valid numeric bounds.
3. Production startup rejects default weak secrets/passwords.
4. Admin can live-update tenant platform limits (max_assistants_per_user, max_upload_file_mb, etc.)
   with immediate enforcement (e.g. HTTP 413 streaming upload cap) and double-signature audit.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.core.config import Settings
from app.core.platform_limits import (
    load_feature_catalog_doc,
    load_platform_defaults_doc,
    resolve_tenant_limits,
)
from app.main import app as kernel_app
from test_phase1_invariants import auth_headers, login_user

REPO_ROOT = Path(__file__).resolve().parents[2]
SECRET_RE = re.compile(r'(Admin@123456|dev-change-me|dev-internal-service-token|minioadmin123|drawer_hub_secret|sk-[a-zA-Z0-9]{12,})')


def test_platform_defaults_config_is_non_sensitive_and_valid():
    raw_text = (REPO_ROOT / 'config' / 'platform-defaults.json').read_text(encoding='utf-8')
    assert not SECRET_RE.search(raw_text), 'config/platform-defaults.json 不得包含任何密码、默认密钥或 API Key'
    doc = load_platform_defaults_doc()
    limits = doc['limits']
    assert len(limits) >= 20
    for key, spec in limits.items():
        assert isinstance(spec['default'], int) and not isinstance(spec['default'], bool), key
        assert int(spec['min']) <= int(spec['default']) <= int(spec['max']), f'{key} 默认值越界'
        assert spec['label'] and spec['unit'] and spec['category'], f'{key} 缺少中文描述元数据'


def test_feature_catalog_anchors_all_exist_and_are_wired():
    """Hard anti-feature-loss gate: every cataloged feature must still be mounted end-to-end."""
    doc = load_feature_catalog_doc()
    features = doc.get('features') or []
    assert len(features) >= 20

    registered_routes = set(kernel_app.openapi()['paths'].keys())
    defaults_keys = set(load_platform_defaults_doc()['limits'].keys())

    web_src_root = REPO_ROOT / 'web-console' / 'src'
    all_web_prod_text = '\n'.join(
        p.read_text(encoding='utf-8', errors='ignore')
        for p in web_src_root.rglob('*')
        if p.is_file() and p.suffix in {'.ts', '.tsx'} and '__tests__' not in p.parts
    )

    seen_ids: set[str] = set()
    missing_routes: list[str] = []
    missing_files: list[str] = []
    unmounted_components: list[str] = []
    missing_tests: list[str] = []
    bad_limit_refs: list[str] = []

    for feat in features:
        fid = feat['id']
        assert fid not in seen_ids, f'重复功能编号: {fid}'
        seen_ids.add(fid)
        for lk in feat.get('related_limits') or []:
            if lk not in defaults_keys:
                bad_limit_refs.append(f'{fid}:{lk}')
        anchors = feat.get('anchors') or {}
        for rpath in anchors.get('backend_routes') or []:
            if rpath not in registered_routes:
                missing_routes.append(f'{fid} -> {rpath}')
        for frel in anchors.get('frontend_files') or []:
            fp = REPO_ROOT / frel
            if not fp.is_file():
                missing_files.append(f'{fid} -> {frel}')
            elif frel.startswith('web-console/src/components/'):
                stem = fp.stem
                if not re.search(rf"from\s+['\"][^'\"]*/{re.escape(stem)}['\"]", all_web_prod_text):
                    unmounted_components.append(f'{fid} -> {frel}')
        for trel in anchors.get('test_locks') or []:
            if not (REPO_ROOT / trel).is_file():
                missing_tests.append(f'{fid} -> {trel}')

    assert not bad_limit_refs, f'功能目录引用了不存在的配置键: {bad_limit_refs}'
    assert not missing_routes, f'以下功能后端路由已丢失: {missing_routes}'
    assert not missing_files, f'以下功能前端文件已丢失: {missing_files}'
    assert not unmounted_components, f'以下功能组件已从生产页面卸载（疑似孤岛死代码）: {unmounted_components}'
    assert not missing_tests, f'以下功能测试锁文件已丢失: {missing_tests}'


def test_production_security_guard_rejects_default_secrets():
    dev_settings = Settings(app_env='development')
    dev_settings.validate_production_security()

    prod_bad = Settings(
        app_env='production',
        database_url='postgresql+asyncpg://drawer_hub:drawer_hub_secret@db:5432/drawer_hub',
        jwt_secret_key='dev-change-me-in-production-drawer-hub-secret-key',
        internal_service_token='dev-internal-service-token-change-me',
        bootstrap_admin_password='Admin@123456',
        minio_secret_key='minioadmin123',
    )
    with pytest.raises(RuntimeError) as exc_info:
        prod_bad.validate_production_security()
    msg = str(exc_info.value)
    for key in ('JWT_SECRET_KEY', 'INTERNAL_SERVICE_TOKEN', 'BOOTSTRAP_ADMIN_PASSWORD', 'MINIO_SECRET_KEY', 'DATABASE_URL'):
        assert key in msg

    prod_ok = Settings(
        app_env='production',
        jwt_secret_key='prod-strong-jwt-secret-key-0123456789abcdef',
        internal_service_token='prod-strong-internal-service-token-0123456789',
        bootstrap_admin_password='Prod#StrongPassword!9876',
        minio_secret_key='ProdMinioStrongSecret!9876',
        database_url='postgresql+asyncpg://prod_user:ProdDbPass9876@db:5432/drawer_hub',
    )
    prod_ok.validate_production_security()


def test_resolve_tenant_limits_syncs_legacy_and_clamps_bounds():
    eff = resolve_tenant_limits({
        'max_assistants_per_user': 7,
        'collab_project_policy': {'default_limit_mb': 4096},
        'limits': {'max_upload_file_mb': 999999, 'min_personal_carve_mb': 1},
    })
    assert eff['max_assistants_per_user'] == 7
    assert eff['collab_project_limit_mb'] == 4096
    assert eff['max_upload_file_mb'] == 2048
    assert eff['min_personal_carve_mb'] == 10


@pytest.mark.asyncio
async def test_admin_platform_limits_live_update_enforces_streaming_upload_413_and_catalog_search(client):
    admin_tok, _ = await login_user(client, 'admin', 'Admin@123456')

    # 1. Capabilities exposes unified live limits
    cap = await client.get('/api/v1/system/capabilities', headers=auth_headers(admin_tok))
    assert cap.status_code == 200
    cap_limits = cap.json()['limits']
    assert cap_limits['max_assistants_per_user'] == 3
    assert cap_limits['assistant_workspace_quota_mb'] == 200
    assert cap_limits['max_runtime_artifact_mb'] == 10
    assert cap_limits['max_upload_file_mb'] == 100

    # 2. Feature catalog search hits real anchored features
    cat_resp = await client.get('/api/v1/system/feature-catalog?q=微信', headers=auth_headers(admin_tok))
    assert cat_resp.status_code == 200
    cat_data = cat_resp.json()
    assert cat_data['total'] >= 20
    assert any(item['id'] == 'F17' for item in cat_data['items'])

    # 3. Admin updates max_assistants_per_user=5 and max_upload_file_mb=1 (instant effect)
    upd = await client.put(
        '/api/v1/system/platform-limits',
        headers=auth_headers(admin_tok),
        json={'updates': {'max_assistants_per_user': 5, 'max_upload_file_mb': 1}},
    )
    assert upd.status_code == 200, upd.text
    assert upd.json()['limits']['max_assistants_per_user'] == 5
    assert upd.json()['limits']['max_upload_file_mb'] == 1

    # 4. Ops-only parameter cannot be mutated via web API
    bad_ops = await client.put(
        '/api/v1/system/platform-limits',
        headers=auth_headers(admin_tok),
        json={'updates': {'max_concurrent_task_runs': 9}},
    )
    assert bad_ops.status_code == 422

    # 5. Out-of-bounds value rejected with 422
    bad_range = await client.put(
        '/api/v1/system/platform-limits',
        headers=auth_headers(admin_tok),
        json={'updates': {'max_assistants_per_user': 999}},
    )
    assert bad_range.status_code == 422

    # 6. Upload > 1 MB is immediately rejected with HTTP 413 by streaming guard
    drawers_resp = await client.get('/api/v1/drawers', headers=auth_headers(admin_tok))
    personal = next(d for d in drawers_resp.json()['accessible'] if d['drawer_type'] == 'personal')
    oversized = b'x' * (1024 * 1024 + 128)
    up_413 = await client.post(
        f"/api/v1/drawers/{personal['id']}/assets",
        headers=auth_headers(admin_tok),
        files={'file': ('too_big.bin', oversized, 'application/octet-stream')},
    )
    assert up_413.status_code == 413, up_413.text

    # 7. Reset back to defaults with null value
    reset = await client.put(
        '/api/v1/system/platform-limits',
        headers=auth_headers(admin_tok),
        json={'updates': {'max_assistants_per_user': None, 'max_upload_file_mb': None}},
    )
    assert reset.status_code == 200
    assert reset.json()['limits']['max_assistants_per_user'] == 3
    assert reset.json()['limits']['max_upload_file_mb'] == 100
