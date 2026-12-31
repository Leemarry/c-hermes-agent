import pathlib
import yaml


def test_module_yaml_declares_required_fields():
    root = pathlib.Path(__file__).resolve().parents[1]
    data = yaml.safe_load((root / "module.yaml").read_text(encoding="utf-8"))
    for field in ("id", "name", "version", "table_prefix", "api_base_url", "web_entry_url"):
        assert data.get(field), f"missing {field}"
    assert data["table_prefix"].startswith(f"biz_{data['id']}_")
