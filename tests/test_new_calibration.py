"""新画面（明日方舟主题斗地主，1920x1080）校准回归测试。

锁定核心识别结果：手牌 rank、底牌、三家牌数、地主身份。
花色按用户要求忽略（不计入断言）。
"""
import unittest
from pathlib import Path

import cv2

from recognizer import ScreenshotRecognizer
from image_io import imread

ROOT = Path(__file__).resolve().parent.parent
CAL = ROOT / "calibration"

# 各帧真值（rank 级，不含花色）
TRUTH = {
    "cal1_120s.jpg": {
        "hand": ["BJ", "SJ", "2", "A", "K", "Q", "Q", "J", "J", "10", "9", "8", "6", "5"],
        "top": ["Q", "A", "Q"],
        "counts": {"left": 17, "right": 11, "self": 14},
        "landlord": "self",
    },
    "cal3_55s.jpg": {
        # 地主 20 张满手：前两张是大小王（旧版手牌 ROI 偏窄，把左侧两张王裁掉了，只认出 18 张）
        "hand": ["BJ", "SJ", "2", "A", "K", "Q", "Q", "J", "J", "10", "9", "8", "8", "7", "6", "6", "5", "5", "4", "3"],
        "top": ["Q", "A", "Q"],
        "counts": {"left": 17, "right": 17, "self": 20},
        "landlord": "self",
    },
    "cal4_175s.jpg": {
        "hand": ["BJ", "SJ", "2", "A", "K", "Q", "Q", "J", "10", "9", "8", "6"],
        "top": ["Q", "A", "Q"],
        "counts": {"left": 17, "right": 9, "self": 12},
        "landlord": "self",
    },
    "cal5_232s.jpg": {
        "hand": ["BJ", "SJ", "2", "Q"],
        "top": ["Q", "A", "Q"],
        "counts": {"left": 17, "right": 9, "self": 4},
        "landlord": "self",
    },
}


class NewCalibrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.recognizer = ScreenshotRecognizer()
        cls.results = {}
        for name in TRUTH:
            path = CAL / name
            if not path.exists():
                continue
            cls.results[name] = cls.recognizer.recognize(imread(str(path)))

    def test_calibration_frames_exist(self):
        for name in TRUTH:
            self.assertTrue((CAL / name).exists(), f"缺少校准帧 {name}")

    def test_hand_rank(self):
        for name, truth in TRUTH.items():
            if name not in self.results:
                continue
            state = self.results[name]["state"]
            self.assertEqual(state["hand"], truth["hand"], f"{name} 手牌识别错误")

    def test_top_cards(self):
        for name, truth in TRUTH.items():
            if name not in self.results:
                continue
            state = self.results[name]["state"]
            self.assertEqual(state["top_cards"], truth["top"], f"{name} 底牌识别错误")
            self.assertFalse(state["top_hidden"], f"{name} 底牌应识别为明牌")

    def test_counts(self):
        for name, truth in TRUTH.items():
            if name not in self.results:
                continue
            state = self.results[name]["state"]
            self.assertEqual(state["counts"], truth["counts"], f"{name} 牌数识别错误")

    def test_landlord(self):
        for name, truth in TRUTH.items():
            if name not in self.results:
                continue
            state = self.results[name]["state"]
            self.assertEqual(state["landlord"], truth["landlord"], f"{name} 地主识别错误")

    def test_played_target(self):
        """出牌区识别：cal1 对手出的 A K Q J 10 9 顺子应识别为 right（上家）。"""
        state = self.results.get("cal1_120s.jpg", {}).get("state", {})
        self.assertEqual(state.get("target_seat"), "right")
        self.assertEqual(state.get("played", {}).get("right"), ["A", "K", "Q", "J", "10", "9"])


if __name__ == "__main__":
    unittest.main()
