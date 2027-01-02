"""Minimal behavior locks for Doc 31 M1/M2 inside thin Harness:
- 200-turn 5-slot structured compaction, /compact <focus> pinning, tool payload offloading (>2 turns)
- Pre-turn validate-refs ACL revocation stripping & v2 stale flagging
- Cold archival recall (search_session_history)
- Real HermesAgentAdapter HTTP dispatch (/internal/capabilities, /internal/turn, /internal/artifact)
- Bounded Agentic Search enrichment (outline + read_asset_slice) eliminating truncation
"""
from __future__ import annotations

import httpx
import pytest

from adapters.hermes import HermesAgentAdapter
from app.compaction import (
    merge_into_state_card,
    offload_old_tool_payloads,
    search_session_history,
    validate_and_prune_state_card,
)
from app.llm import answer_question
from app.main import create_app
from app.store import MemoryChatStore


class _FakeKernelForM1M2:
    def __init__(self, *, ref_statuses: dict[str, dict] | None = None, mount_avail: bool = True) -> None:
        self.ref_statuses = ref_statuses or {}
        self.mount_avail = mount_avail
        self.slice_calls: list[dict] = []

    async def me(self, token: str):
        return {'id': 'u-1', 'tenant_id': 't-1'}

    async def model_config(self, token: str):
        return {'configured': False}

    async def search(self, token: str, query: str, *, limit: int = 8, drawer_id: str | None = None, model_source: str = 'kernel_default'):
        return {
            'query': query,
            'expanded_terms': [query],
            'hits': [
                {
                    'asset_id': 'asset-long-1',
                    'drawer_id': drawer_id or 'drawer-1',
                    'title': 'Q1经营简报.md',
                    'snippet': '这是一个超过三百字的截断摘录开头，' + ('背景说明内容' * 60),
                    'chunk_index': 0,
                }
            ],
        }

    async def tool_get_asset_outline(self, token: str, asset_id: str, *, model_source: str = 'kernel_default'):
        return {'asset_id': asset_id, 'total_chunks': 3, 'outline': [{'heading': '华东异常', 'chunk_index': 1}]}

    async def tool_read_asset_slice(
        self, token: str, asset_id: str, *, chunk_start: int = 0, chunk_end: int = 2, model_source: str = 'kernel_default'
    ):
        self.slice_calls.append({'asset_id': asset_id, 'chunk_start': chunk_start, 'chunk_end': chunk_end})
        return {
            'asset_id': asset_id,
            'version_num': 1,
            'total_chunks': 3,
            'slices': [
                {'chunk_index': 0, 'content': '总览：2026 Q1 经营简报。'},
                {'chunk_index': 1, 'content': '华东异常：3月下旬高峰客服响应从8分钟拉长至21分钟，流失率上升5.8%。'},
                {'chunk_index': 2, 'content': 'Q2 总预算为 36 万元。'},
            ],
        }

    async def validate_refs(self, token: str, refs: list[dict], *, model_source: str = 'kernel_default', harness_key: str | None = None):
        out = []
        for r in refs:
            aid = str(r.get('asset_id') or '')
            if aid in self.ref_statuses:
                out.append({**r, **self.ref_statuses[aid]})
            else:
                out.append({**r, 'status': 'valid', 'current_version_num': r.get('version_num') or 1})
        return {'results': out}

    async def mount_context(self, token: str, *, mount_id: str | None = None, drawer_id: str | None = None):
        if not self.mount_avail:
            return {'available': False}
        return {
            'available': True,
            'tenant_id': '00000000-0000-4000-8000-000000000010',
            'user_id': 'u-1',
            'mount_id': mount_id or '00000000-0000-4000-8000-000000000020',
            'token_hash': 'a' * 64,
        }


@pytest.mark.asyncio
async def test_200_turn_compaction_offloading_validate_refs_and_cold_recall():
    store = MemoryChatStore()
    session = await store.create_session(user_id='u-1', tenant_id='t-1', title='200轮超长会话')
    sid = session['id']

    # Seed 40 messages (20 turns) with citations referencing 2 docs
    msgs = []
    for i in range(1, 21):
        u_msg = await store.add_message(session_id=sid, role='user', content=f'第{i}轮问题：核对核心指标 {i * 10}？')
        a_msg = await store.add_message(
            session_id=sid,
            role='assistant',
            content=f'第{i}轮结论：确认预算指标 {i * 10} 万。',
            citations=[
                {'drawer_id': 'd-keep', 'asset_id': 'a-keep', 'title': '保留文档.md', 'version_num': 1, 'snippet': 'ok'},
                {'drawer_id': 'd-revoke', 'asset_id': 'a-revoke', 'title': '已撤权机密.md', 'version_num': 1, 'snippet': 'secret'},
            ] if i <= 2 else [],
        )
        msgs.extend([u_msg, a_msg])

    # 1) Merge into 5-slot state card with pinned /compact focus
    card = merge_into_state_card(None, messages_to_compact=msgs[:-6], focus='严禁虚构数字，保留36万预算红线')
    assert any('36万预算红线' in g['text'] for g in card['goals_and_redlines'])
    assert len(card['active_doc_ledger']) == 2
    assert card['compacted_turns_count'] >= 15

    # 2) Pre-turn validate-refs: strip revoked asset & mark upgraded v2 doc stale
    kernel = _FakeKernelForM1M2(
        ref_statuses={
            'a-revoke': {'status': 'revoked', 'current_version_num': None, 'reason': 'acl_or_privacy_denied'},
            'a-keep': {'status': 'stale', 'current_version_num': 2, 'reason': '文档已升级至 v2，旧摘录已过期'},
        }
    )
    pruned, stats = await validate_and_prune_state_card(kernel, token='tk', state_card=card)
    assert stats['revoked'] >= 1 and stats['stale'] >= 1
    assert all(d['asset_id'] != 'a-revoke' for d in pruned['active_doc_ledger'])
    kept_doc = next(d for d in pruned['active_doc_ledger'] if d['asset_id'] == 'a-keep')
    assert kept_doc['freshness'] == 'stale'
    assert 'v2' in kept_doc['stale_notice']
    # Decisions citing revoked source must be stripped (Fail-Closed)
    assert all(
        all(r.get('asset_id') != 'a-revoke' for r in (dec.get('source_refs') or []))
        for dec in pruned['verified_decisions']
    )

    # 3) Tool payload offloading (>2 turns old offloaded, <=2 turns kept intact)
    offloaded = await offload_old_tool_payloads(
        store,
        session_id=sid,
        current_turn_no=10,
        tool_events=[
            {'turn_no': 2, 'tool_name': 'read_asset_slice', 'title': '旧文档.md', 'asset_id': 'a-keep', 'version_num': 1, 'chunk_range': '0~2', 'content': 'X' * 500},
            {'turn_no': 9, 'tool_name': 'read_asset_slice', 'title': '新文档.md', 'asset_id': 'a-keep', 'version_num': 1, 'content': 'Y' * 500},
        ],
    )
    assert offloaded[0].get('offloaded') is True and '外置载荷' in offloaded[0]['content']
    assert offloaded[1].get('offloaded') is not True
    assert len(await store.list_tool_payloads(session_id=sid)) == 1

    # 4) Cold archival recall finds turn 1 details even after compaction
    recalled = await search_session_history(store, session_id=sid, user_id='u-1', query='第1轮结论 10', limit=4)
    assert recalled and recalled[0]['turn_no'] == 1


@pytest.mark.asyncio
async def test_hermes_agent_adapter_real_http_dispatch_and_agentic_slice_enrichment():
    seen_requests: list[tuple[str, str]] = []

    def _mock_hermes(request: httpx.Request) -> httpx.Response:
        seen_requests.append((request.method, request.url.path))
        if request.headers.get('X-Service-Token') != 's' * 40:
            return httpx.Response(401)
        if request.url.path == '/internal/capabilities':
            return httpx.Response(200, json={'features': {'mcp': True, 'memory_write': True, 'skill_install': True}})
        if request.url.path == '/internal/turn':
            return httpx.Response(200, json={
                'content': '已在 /workspace 生成分析报告并记住您的偏好。',
                'artifacts': [{'rel_path': 'report.txt', 'name': 'report.txt', 'mime_type': 'text/plain', 'kind': 'file', 'size': 18}],
            })
        if request.url.path == '/internal/artifact':
            return httpx.Response(200, content=b'Q2 budget: 360000', headers={'Content-Type': 'text/plain'})
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_mock_hermes)) as mock_http:
        adapter = HermesAgentAdapter(
            hermes_url='http://hermes-agent:8080',
            internal_token='s' * 40,
            http_client=mock_http,
        )
        caps = await adapter.check_capabilities()
        assert caps['mcp'] is True and caps['memory_write'] is True

        turn = await adapter.execute_turn(
            tenant_id='00000000-0000-4000-8000-000000000010',
            context={'platform': 'web_dm', 'external_chat_id': 'web:s1', 'sender_external_id': 'u-1', 'target_mount_id': '00000000-0000-4000-8000-000000000020'},
            token_hash='a' * 64,
            prompt='帮我生成报告',
        )
        assert turn['engine'] == 'hermes'
        assert len(turn['artifacts']) == 1
        raw, mime = await adapter.fetch_artifact(
            tenant_id='00000000-0000-4000-8000-000000000010',
            mount_id='00000000-0000-4000-8000-000000000020',
            token_hash='a' * 64,
            rel_path='report.txt',
        )
        assert raw == b'Q2 budget: 360000' and mime == 'text/plain'

        # Verify Fast Ask bounded Agentic Search automatically expands truncated multi-chunk hit
        kernel = _FakeKernelForM1M2()
        ans = await answer_question(kernel=kernel, token='tk', prompt='华东3月异常和Q2预算多少？')
        assert len(kernel.slice_calls) == 1
        assert '21分钟' in ans['content'] and '36 万元' in ans['content']

        # Verify /api/v1/chat/ask mode=assistant routes through HermesAgentAdapter when online
        app = create_app(store=MemoryChatStore(), kernel=kernel)
        app.state.hermes_adapter = adapter
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
            resp = await client.post(
                '/api/v1/chat/ask',
                headers={'Authorization': 'Bearer tk'},
                json={'prompt': '帮我改图并写总结', 'mode': 'assistant'},
            )
            assert resp.status_code == 200, resp.text
            data = resp.json()
            assert data['engine'] == 'hermes'
            assert len(data['artifacts']) == 1

            # Verify inline /compact works cleanly
            comp = await client.post(
                '/api/v1/chat/ask',
                headers={'Authorization': 'Bearer tk'},
                json={'session_id': data['session_id'], 'prompt': '/compact 保留预算红线'},
            )
            assert comp.status_code == 200
            assert comp.json()['engine'] == 'compactor'
