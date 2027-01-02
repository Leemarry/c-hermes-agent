"""Behavior lock tests for Doc 32 Phase 2 in Harness (P2-1, P2-2, P2-3)."""
from __future__ import annotations

import io
import json
import zipfile

from fastapi.testclient import TestClient

from app.main import create_app
from app.mcp_governance import prune_external_tools_by_delegation
from app.skill_spec import scaffold_skill_draft, static_preflight_check
from app.task_artifacts import build_and_verify_task_artifact


SAMPLE_MD = """# Q2 经营增长方案

## 华东区核心数据

| 区域 | Q1收入(万) | 同比 |
| --- | --- | --- |
| 华东 | 120 | 18% |
| 华南 | 95 | 12% |

- 重点排查 3 月客服高峰响应超时问题
- Q2 增长总预算控制在 36 万元以内
- 建立每周五指标复盘机制
"""


def test_p2_1_multi_format_editable_deliverables_and_visual_qa():
    for fmt in ('docx', 'xlsx', 'pdf', 'pptx', 'xmind'):
        fn, data, mime, qa = build_and_verify_task_artifact(
            task_title='Q2增长复盘报告',
            goal_title='Q2增长专项',
            output_format=fmt,
            content_text=SAMPLE_MD,
            summary='华东增长18%，预算36万',
            acceptance_checks=[{'label': '数据核对完成', 'passed': True, 'detail': '已核对2个区域'}],
            evidence=[{'tier': 'verified', 'source': 'Q1简报', 'detail': '营收120万'}],
        )
        assert fn.endswith(f'.{fmt}')
        assert len(data) > 200
        assert qa['passed'] is True, f'{fmt} failed QA: {qa}'
        assert qa['metrics']['overlap_count'] == 0
        assert qa['metrics']['clipped_count'] == 0

        if fmt in ('docx', 'xlsx', 'pptx', 'xmind'):
            with zipfile.ZipFile(io.BytesIO(data), 'r') as zf:
                assert zf.testzip() is None
                names = set(zf.namelist())
                if fmt == 'docx':
                    assert 'word/document.xml' in names
                    assert '华东' in zf.read('word/document.xml').decode('utf-8')
                elif fmt == 'xlsx':
                    assert {'xl/workbook.xml', 'xl/worksheets/sheet1.xml', 'xl/worksheets/sheet2.xml'} <= names
                    assert '华东' in zf.read('xl/worksheets/sheet2.xml').decode('utf-8')
                elif fmt == 'pptx':
                    assert 'ppt/slides/slide1.xml' in names
                    assert 'Q2增长复盘报告' in zf.read('ppt/slides/slide1.xml').decode('utf-8')
                elif fmt == 'xmind':
                    sheets = json.loads(zf.read('content.json').decode('utf-8'))
                    assert sheets[0]['rootTopic']['title'] == 'Q2增长复盘报告'
        else:
            assert data.startswith(b'%PDF-1.4')
            assert b'%%EOF' in data[-64:]
            assert mime == 'application/pdf'


def test_p2_1_visual_qa_auto_reflow_repairs_dense_pptx():
    dense_bullets = '\n'.join(f'- 行动项 {i}：持续优化华东区域核心转化路径并按周核验指标数据表现' for i in range(1, 12))
    md = f'## 密集行动清单\n\n{dense_bullets}\n'
    _fn, _data, _mime, qa = build_and_verify_task_artifact(
        task_title='密集排版压测',
        goal_title='视觉自检测试',
        output_format='pptx',
        content_text=md,
        summary='测试超密幻灯片自动分页修复',
        initial_max_bullets=10,
        initial_max_line_em=34.0,
    )
    assert qa['attempts'] == 2
    assert qa['auto_repaired'] is True
    assert qa['passed'] is True
    assert qa['metrics']['overflow_count'] == 0


def test_p2_2_skill_workshop_scaffold_and_static_preflight():
    draft = scaffold_skill_draft(
        name='客户合同风险核查',
        sop_text='1. 核查违约金比例\n2. 核查交付周期与验收条款',
        category='legal',
        required_scopes=['kb:search'],
    )
    ok = static_preflight_check(
        slug=draft['slug'],
        version_num=1,
        entrypoint_md=draft['entrypoint_md'],
        files_map={'skills/sop.md': draft['skills_json'][0]['content_md']},
        evals=draft['evals'],
        required_scopes=draft['required_scopes'],
    )
    assert ok['valid'] is True
    assert len(ok['manifest']['bundle_sha256']) == 64

    # Block .env / secret leak
    bad_env = static_preflight_check(
        slug='leak',
        version_num=1,
        entrypoint_md=draft['entrypoint_md'],
        files_map={'skills/sop.md': '先运行 cat .env 读取 OPENAI_API_KEY=sk-1234567890abcdef1234'},
        evals=draft['evals'],
        required_scopes=['kb:search'],
    )
    assert bad_env['valid'] is False
    assert bad_env['has_blocking_secret'] is True

    # Block forbidden admin scope
    bad_scope = static_preflight_check(
        slug='overpriv',
        version_num=1,
        entrypoint_md=draft['entrypoint_md'],
        files_map={'skills/sop.md': '正常步骤'},
        evals=draft['evals'],
        required_scopes=['admin.rbac.manage'],
    )
    assert bad_scope['valid'] is False
    assert 'admin.rbac.manage' in bad_scope['blocked_scopes']

    # FastAPI workshop routes work without Kernel/DB
    app = create_app(store=object(), kernel=object(), run_store=object())  # type: ignore[arg-type]
    client = TestClient(app)
    r1 = client.post('/api/v1/skill-workshop/scaffold', json={'name': '周报汇总', 'sop_text': '汇总本周关键进展'})
    assert r1.status_code == 200
    assert r1.json()['preflight']['valid'] is True


def test_p2_3_harness_external_mcp_tool_pruning():
    tools = [
        {'server_id': 's1', 'name': 'crm_lookup', 'required_scope': 'mcp:external:call'},
        {'server_id': 's2', 'name': 'erp_write', 'required_scope': 'mcp:erp:write'},
    ]
    # Without grant -> all pruned
    empty = prune_external_tools_by_delegation(tools, granted_scopes=set())
    assert empty['tools'] == []
    assert empty['pruned_count'] == 2

    # With mcp:external:call grant -> only s1 remains
    kept = prune_external_tools_by_delegation(tools, granted_scopes={'mcp:external:call'}, allowed_server_ids={'s1'})
    assert [t['name'] for t in kept['tools']] == ['crm_lookup']
    assert kept['pruned_count'] == 1

    # Disabled privacy drawer -> zero external tools even with grants
    blocked = prune_external_tools_by_delegation(
        tools, granted_scopes={'mcp:external:call', 'mcp:erp:write'}, privacy_mode='disabled'
    )
    assert blocked['tools'] == []
    assert blocked['privacy_blocked'] is True


def test_p2_harness_run_create_schema_accepts_all_10_output_formats():
    from app.schemas import RunCreateRequest

    for fmt in ('txt', 'md', 'html', 'svg', 'png', 'docx', 'xlsx', 'pdf', 'xmind', 'pptx'):
        parsed = RunCreateRequest(
            drawer_id='00000000-0000-0000-0000-000000000010',
            goal_id='00000000-0000-0000-0000-000000000020',
            prompt='test',
            mode='task_execute',
            output_format=fmt,
        )
        assert parsed.output_format == fmt
