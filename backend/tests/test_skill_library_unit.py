"""Module C acceptance tests: sensitive scanning, redaction, knowledge re-use safety."""
import pytest
from app.services.skill_library_service import (
    has_blocking_secret, redact_package_payload, redact_sensitive_text,
    sanitize_package_payload, scan_package_payload, scan_sensitive_text,
)


def test_sensitive_scan_hits_phone_email_secret_token_and_url_creds():
    text = '联系人 13812345678 邮箱 alice@example.com\nkey=sk-abcdefghijklmnopqrstu\nAKIAABCDEFGHIJKLMNOP\nBearer abcdefghijklmnopqrstuv\nghp_abcdefghijklmnopqrstuvwx\ncli_abcdef123456\nhttps://user:pass@example.com/x'
    findings = scan_sensitive_text(text)
    types = {f['type'] for f in findings}
    assert {'phone', 'email', 'secret_key', 'token', 'url_with_creds'} <= types
    assert has_blocking_secret(findings) is True
    assert all('13812345678' not in f['excerpt'] for f in findings if f['type'] == 'phone')
    assert all(f['line'] >= 1 for f in findings)


def test_phone_only_is_not_blocking_until_auto_redacted():
    findings = scan_sensitive_text('联系 13900001111 或 bob@company.local')
    assert {f['type'] for f in findings} == {'phone', 'email'}
    assert has_blocking_secret(findings) is False
    redacted = redact_sensitive_text('联系 13900001111 或 bob@company.local')
    assert '13900001111' not in redacted and 'bob@company.local' not in redacted
    assert '[手机号已脱敏]' in redacted and '[邮箱已脱敏]' in redacted


def test_custom_sensitive_keywords_and_redact_package_payload():
    payload = {
        'name': '合同审查', 'role_md_template': '客户华星集团的旧方案，电话 13812345678',
        'skills_json': [{'id': 'contract_check', 'title': '合同检查', 'content_md': 'token sk-abcdefghijklmnopqrstu'}],
        'quick_prompts_json': ['帮我检查合同', '帮我检查合同'],
        'patrol_templates_json': [{'name': '每日巡检', 'cron_expr': '0 9 * * *', 'prompt_instruction': '检查超期', 'severity_threshold': 'high'}],
        'tags_json': ['legal'], 'api_key': 'should_not_pass', 'model_override_json': {'api_key': 'x'},
    }
    cleaned = sanitize_package_payload(payload)
    assert 'api_key' not in cleaned and 'model_override_json' not in cleaned
    assert cleaned['quick_prompts_json'] == ['帮我检查合同']
    assert cleaned['patrol_templates_json'][0]['cron_expr'] == '0 9 * * *'
    findings = scan_package_payload(cleaned, ['华星集团'])
    assert {'phone', 'secret_key', 'sensitive_keyword'} <= {f['type'] for f in findings}
    assert has_blocking_secret(findings) is True
    safe = redact_package_payload(cleaned, ['华星集团'])
    post = scan_package_payload(safe, ['华星集团'])
    assert has_blocking_secret(post) is False
    assert '13812345678' not in str(safe) and 'sk-abcdef' not in str(safe) and '华星集团' not in str(safe)


def test_invalid_patrol_cron_degrades_safely_to_event():
    cleaned = sanitize_package_payload({'name': 'x', 'patrol_templates_json': [{'name': '坏 cron', 'trigger_type': 'cron', 'cron_expr': 'not a cron', 'prompt_instruction': '检查'}]})
    assert cleaned['patrol_templates_json'][0]['trigger_type'] == 'event'
    assert cleaned['patrol_templates_json'][0]['cron_expr'] is None
