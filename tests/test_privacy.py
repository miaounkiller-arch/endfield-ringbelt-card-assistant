import unittest

import numpy as np

import image_io
import window_capture as wc
from recognizer import ScreenshotRecognizer


class DemoPrivacyTests(unittest.TestCase):
    def test_id_regions_cover_names_and_uid(self):
        points = [(160, 600), (180, 610), (1670, 600), (1780, 600), (120, 1040), (250, 1045)]
        for x, y in points:
            with self.subTest(point=(x, y)):
                self.assertTrue(any(rx <= x < rx + rw and ry <= y < ry + rh
                                    for rx, ry, rw, rh in image_io.ID_REGIONS))

    def test_anonymize_changes_only_id_regions(self):
        raw = image_io.imread(wc.ROOT / "calibration" / "cal1_120s.jpg")
        self.assertIsNotNone(raw)
        blurred = image_io.anonymize_ids(raw)
        self.assertEqual(blurred.shape, raw.shape)
        for rx, ry, rw, rh in image_io.ID_REGIONS:
            self.assertFalse(np.array_equal(raw[ry:ry + rh, rx:rx + rw],
                                            blurred[ry:ry + rh, rx:rx + rw]))
        # 手牌、底牌、牌数区域不受影响
        for key, box in (("hand", (574, 685, 1376, 842)), ("count_right", (1692, 628, 1715, 652))):
            x1, y1, x2, y2 = box
            with self.subTest(region=key):
                self.assertTrue(np.array_equal(raw[y1:y2, x1:x2], blurred[y1:y2, x1:x2]))

    def test_demo_frames_are_anonymized(self):
        files = wc._demo_files()
        self.assertTrue(files)
        for index, path in enumerate(files):
            with self.subTest(frame=path.name):
                expected = image_io.anonymize_ids(image_io.imread(str(path)))
                frame = wc.demo_frame(index)
                self.assertTrue(np.array_equal(frame, expected))

    def test_demo_privacy_keeps_recognition(self):
        raw = image_io.imread(wc.ROOT / "calibration" / "cal1_120s.jpg")
        rec = ScreenshotRecognizer()
        before = rec.recognize(raw)["state"]
        after = rec.recognize(wc.demo_frame(0))["state"]
        for key in ("hand", "top_cards", "counts", "landlord", "target_seat"):
            with self.subTest(field=key):
                self.assertEqual(before.get(key), after.get(key))


if __name__ == "__main__":
    unittest.main()
