"""从录屏抽帧扩充校准后的识别回归测试。

覆盖：16 张打码抽帧与真值清单、视频模板入库、按钮/倒计时/聊天面板误检防护、
黑边与亮度扰动鲁棒性、出牌区 3 与 9 区分，以及留出帧的手牌准确率下限。
"""
import json
import unittest
from pathlib import Path

import cv2
import numpy as np

from image_io import ID_REGIONS, anonymize_ids, imread
from recognizer import ScreenshotRecognizer, chat_overlay
from tests.test_new_calibration import TRUTH as CAL_TRUTH

ROOT = Path(__file__).resolve().parent.parent
TRUTH_PATH = ROOT / "calibration" / "video_truth.json"


def _video_cases():
    return json.loads(TRUTH_PATH.read_text(encoding="utf-8"))


class VideoCalibrationDataTests(unittest.TestCase):
    def test_truth_frames_exist_and_are_anonymized(self):
        cases = _video_cases()
        self.assertEqual(len(cases), 16)
        self.assertEqual(sum(1 for item in cases if item["split"] == "harvest"), 8)
        self.assertEqual(sum(1 for item in cases if item["split"] == "holdout"), 8)
        for item in cases:
            path = ROOT / item["path"]
            self.assertTrue(path.is_file(), f"缺少录屏校准帧 {path}")
            image = imread(str(path))
            self.assertIsNotNone(image)
            self.assertEqual(image.shape[:2], (1080, 1920))
            # 再次打码几乎不改变像素，说明保存前已处理过 ID
            once = anonymize_ids(image)
            self.assertLess(float(np.abs(once.astype(np.int16) - image.astype(np.int16)).mean()), 2.0)
            for x, y, rw, rh in ID_REGIONS:
                self.assertLess(float(image[y:y + rh, x:x + rw].std()), 40.0, item["name"])

    def test_manifest_contains_video_templates(self):
        manifest = json.loads((ROOT / "assets" / "templates" / "manifest.json").read_text(encoding="utf-8"))
        video_entries = [item for item in manifest if str(item.get("source", "")).startswith("video_")]
        self.assertGreaterEqual(len(video_entries), 50)
        for item in video_entries:
            self.assertTrue((ROOT / "assets" / "templates" / item["file"]).is_file(), item["file"])


class VideoFrameRecognitionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rec = ScreenshotRecognizer()
        cls.cases = {item["name"]: item for item in _video_cases()}

    def _recognize(self, name):
        return self.rec.recognize(imread(str(ROOT / self.cases[name]["path"])))

    def test_bidding_buttons_not_treated_as_played_cards(self):
        state = self._recognize("video_024s")["state"]
        self.assertEqual(state["stage"], "bidding")
        self.assertTrue(state["top_hidden"])
        self.assertEqual(state["played"], {"left": [], "right": [], "self": []})

    def test_countdown_timer_not_treated_as_played_card(self):
        state = self._recognize("video_056s")["state"]
        self.assertEqual(state["counts"], {"left": 17, "right": 17, "self": 20})
        self.assertEqual(state["played"], {"left": [], "right": [], "self": []})

    def test_chat_overlay_is_flagged_and_skipped(self):
        image = imread(str(ROOT / "calibration" / "cal1_120s.jpg"))
        self.assertFalse(chat_overlay(image))
        blocked = image.copy()
        blocked[460:900, 650:1350] = (220, 220, 220)
        self.assertTrue(chat_overlay(blocked))
        result = self.rec.recognize(blocked)
        self.assertTrue(any(u["field"] == "chat_overlay" for u in result["uncertainties"]))
        self.assertEqual(result["state"]["hand"], [])
        self.assertEqual(result["state"]["counts"], {"left": None, "right": None, "self": None})

    def test_letterbox_and_brightness_keep_hand_and_counts(self):
        base = imread(str(ROOT / "calibration" / "cal1_120s.jpg"))
        truth = CAL_TRUTH["cal1_120s.jpg"]
        letterbox = cv2.copyMakeBorder(base, 86, 86, 0, 0, cv2.BORDER_CONSTANT, value=(18, 24, 22))
        bright = cv2.convertScaleAbs(base, alpha=1.0, beta=30)
        for image in (letterbox, bright):
            state = self.rec.recognize(image)["state"]
            self.assertEqual(state["hand"], truth["hand"])
            self.assertEqual(state["counts"], truth["counts"])

    def test_table_straight_last_card_is_3_not_9(self):
        state = self._recognize("video_086s")["state"]
        self.assertEqual(state["played"]["self"], ["8", "7", "6", "5", "4", "3"])

    def test_holdout_hand_accuracy(self):
        hits = total = 0
        for name, item in self.cases.items():
            if item["split"] != "holdout":
                continue
            state = self._recognize(name)["state"]
            truth = [label if label in ("SJ", "BJ") or label[-1] not in "SHCD" else label[:-1]
                     for label in item["hand"]]
            pred = state["hand"]
            dp = [[0] * (len(pred) + 1) for _ in range(len(truth) + 1)]
            for i in range(1, len(truth) + 1):
                for j in range(1, len(pred) + 1):
                    dp[i][j] = (dp[i - 1][j - 1] + 1 if truth[i - 1] == pred[j - 1]
                                else max(dp[i - 1][j], dp[i][j - 1]))
            hits += dp[-1][-1]
            total += len(truth)
            self.assertEqual(len(pred), len(truth), f"{name} 手牌张数错误")
        # 留出集含一张手牌展开动画中的瞬时帧（video_086s，牌面未落到同一基线），
        # 其余 7 帧稳定画面逐牌接近全对，故下限取 88%。
        self.assertGreaterEqual(hits / total, 0.88, "留出帧逐牌准确率低于 88%")


if __name__ == "__main__":
    unittest.main()
