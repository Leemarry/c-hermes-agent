"""Inspection checklist templates (MVP constants)."""
from __future__ import annotations

INSPECTION_TEMPLATES: tuple[dict, ...] = (
    {
        'kind': 'open',
        'label': '开店检查',
        'items': (
            {'key': 'door_lock', 'label': '门锁与卷帘门完好、无撬动痕迹'},
            {'key': 'power', 'label': '总电源、照明与空调正常开启'},
            {'key': 'robot_boot', 'label': '按摩机器人逐台开机自检正常'},
            {'key': 'linen_clean', 'label': '床品、毛巾与一次性用品已更换'},
        ),
    },
    {
        'kind': 'close',
        'label': '闭店检查',
        'items': (
            {'key': 'robot_shutdown', 'label': '按摩机器人已按流程关机断电'},
            {'key': 'power_off', 'label': '除必要设备外电源已关闭'},
            {'key': 'fire_safe', 'label': '无明火、无违规电器，消防通道畅通'},
            {'key': 'cash_docs', 'label': '重要物品与单据已入柜上锁'},
        ),
    },
    {
        'kind': 'hygiene',
        'label': '卫生检查',
        'items': (
            {'key': 'bed_sheets', 'label': '床单、枕巾一客一换，无明显污渍'},
            {'key': 'floor', 'label': '地面、墙角与理疗区干净无杂物'},
            {'key': 'toilet', 'label': '卫生间与洗手台清洁无异味'},
            {'key': 'supplies', 'label': '精油、酒精、耗材在有效期内且充足'},
        ),
    },
    {
        'kind': 'device',
        'label': '设备安全检查',
        'items': (
            {'key': 'cable', 'label': '电源线与插头无破损、无发热'},
            {'key': 'emergency_stop', 'label': '急停按钮与保护装置有效'},
            {'key': 'noise', 'label': '运行噪音与抖动无异常'},
            {'key': 'clean_cover', 'label': '机身外壳、皮革与接触面完好清洁'},
        ),
    },
)

KIND_LABELS: dict[str, str] = {item['kind']: item['label'] for item in INSPECTION_TEMPLATES}


def get_templates() -> list[dict]:
    return [
        {
            'kind': item['kind'],
            'label': item['label'],
            'items': [dict(check) for check in item['items']],
        }
        for item in INSPECTION_TEMPLATES
    ]
