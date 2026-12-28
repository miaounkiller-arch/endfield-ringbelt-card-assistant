"""《明日方舟：终末地》环带斗牌固定布局参数（1920x1080 参考画幅）。

本工具专注环带斗牌，不再提供切换 / 编辑游戏配置的功能；
识别区域与牌面取样参数统一在此维护，与牌面模板库 assets/templates/ 对应。
"""
from __future__ import annotations

LAYOUT = {
    "name": "明日方舟终末地环带斗牌",
    "reference": {"w": 1920, "h": 1080},
    "template_dir": "assets/templates",
    "hand_roi": [450, 685, 1500, 842],
    "top_roi": [867, 70, 1159, 195],
    "count_rois": {
        "left": [170, 626, 242, 656],
        "right": [1692, 628, 1715, 652],
        "self": [930, 858, 1045, 900],
    },
    "play_rois": {
        "left": [1080, 340, 1340, 500],
        "right": [1080, 340, 1340, 500],
        "self": [760, 500, 1360, 660],
    },
    "landlord_badge_rois": {
        "self": [876, 846, 940, 912],
        "left": [336, 584, 402, 660],
        "right": [1601, 603, 1644, 634],
    },
    "hand_zoom_crop": [430, 665, 1520, 860],
    "card_settings": {
        "hand": {"full": 55, "min_step": 20.0, "rank_kind": "rank", "rank_scale": 1.0,
                 "rank_top_offset": 8, "card_top_offset": 0, "max": 20, "joker_scale": 1.0,
                 "suit_kind": "suit", "suit_scale": 1.0, "suit_delta": 60},
        "top": {"full": 88, "min_step": 60.0, "rank_kind": "top_rank", "rank_scale": 1.0,
                "rank_top_offset": 6, "card_top_offset": 0, "max": 3, "joker_scale": 0.82,
                "suit_kind": "top_suit", "suit_scale": 1.0, "suit_delta": 50},
        "table": {"full": 30, "min_step": 24.0, "rank_kind": "table_rank", "rank_scale": 1.0,
                  "rank_top_offset": 0, "card_top_offset": 0, "max": 12, "joker_scale": 0.65,
                  "suit_kind": "table_suit", "suit_scale": 1.0, "suit_delta": 40},
    },
}

REQUIRED_KEYS = ("reference", "template_dir", "hand_roi", "top_roi",
                 "count_rois", "play_rois", "landlord_badge_rois", "card_settings")
