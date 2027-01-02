"""Minimal behavior lock for Doc 32 P1-5: Harness Skill Engineering 4-Piece verifier."""
from __future__ import annotations

from app.skill_spec import verify_skill_bundle

GOOD_ENTRYPOINT = """# 季度复盘技能
## 用于
- 季度复盘、经营指标分析、异常波动汇总
## 仅当
- 用户提供经营数据或要求输出季度复盘报告时触发
## 不要用于
- 报销审批、请假打卡、个人闲聊
"""

GOOD_EVALS = {
    'positive_cases': [
        '请帮我做一份 Q1 季度复盘和异常波动汇总',
        '根据这份经营指标分析下增长瓶颈',
    ],
    'negative_cases': [
        '帮我提交一条差旅报销审批',
        '明天请假打卡怎么走流程',
    ],
}


def test_skill_spec_4piece_manifest_determinism_and_eval_gates():
    res1 = verify_skill_bundle(
        slug='quarterly-review',
        version_num=1,
        entrypoint_md=GOOD_ENTRYPOINT,
        files_map={'skills/review.md': '# 步骤\n1. 汇总指标\n2. 列出风险'},
        evals=GOOD_EVALS,
    )
    res2 = verify_skill_bundle(
        slug='quarterly-review',
        version_num=1,
        entrypoint_md=GOOD_ENTRYPOINT,
        files_map={'skills/review.md': '# 步骤\n1. 汇总指标\n2. 列出风险'},
        evals=GOOD_EVALS,
        expected_bundle_sha256=res1['manifest']['bundle_sha256'],
    )
    assert res1['valid'] is True, res1['errors']
    assert res2['valid'] is True, res2['errors']
    assert res1['manifest']['bundle_sha256'] == res2['manifest']['bundle_sha256']
    assert res1['eval_report']['passed'] == 4

    # Tampered SHA-256 must fail
    tampered = verify_skill_bundle(
        slug='quarterly-review',
        version_num=1,
        entrypoint_md=GOOD_ENTRYPOINT,
        files_map={'skills/review.md': '# 被篡改内容'},
        evals=GOOD_EVALS,
        expected_bundle_sha256=res1['manifest']['bundle_sha256'],
    )
    assert tampered['valid'] is False
    assert any('SHA-256' in err for err in tampered['errors'])

    # Missing 不要用于 must fail
    no_neg_section = verify_skill_bundle(
        slug='bad-skill',
        version_num=1,
        entrypoint_md='## 用于\n- 季度复盘\n## 仅当\n- 经营数据',
        evals=GOOD_EVALS,
    )
    assert no_neg_section['valid'] is False
    assert any('不要用于' in err for err in no_neg_section['errors'])

    # >30 non-empty lines must fail
    too_long_md = GOOD_ENTRYPOINT + '\n'.join(f'- 冗余行 {i}' for i in range(32))
    too_long = verify_skill_bundle(
        slug='long-skill',
        version_num=1,
        entrypoint_md=too_long_md,
        evals=GOOD_EVALS,
    )
    assert too_long['valid'] is False
    assert any('30' in err for err in too_long['errors'])

    # False-triggering negative case must fail
    bad_eval = verify_skill_bundle(
        slug='bad-eval',
        version_num=1,
        entrypoint_md=GOOD_ENTRYPOINT,
        evals={
            'positive_cases': ['做一份季度复盘'],
            'negative_cases': ['请帮我做季度复盘'],
        },
    )
    assert bad_eval['valid'] is False
