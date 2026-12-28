"""本次优化的回归测试：性能路径、监控线程、HTTP 加固、配置工具校验、评估脚本与校准集成。"""
import importlib
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import atomic_io  # noqa: E402
import calibration_service  # noqa: E402
import local_http  # noqa: E402
import window_capture as wc  # noqa: E402
from advisor import advise  # noqa: E402
from image_io import imread  # noqa: E402
from rules import parse_cards  # noqa: E402


class FrameFitTests(unittest.TestCase):
    def test_crop_keeps_reference_aspect(self):
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        out = wc.fit_frame(frame, "crop")
        self.assertEqual(out.shape[:2], (1080, 1920), "16:9 画面在 crop 模式下不应被裁切")
        wide = np.zeros((1200, 1920, 3), dtype=np.uint8)
        cropped = wc.fit_frame(wide, "crop")
        self.assertEqual(cropped.shape[:2], (1080, 1920), "16:10 画面应裁成 16:9")

    def test_demo_frame_is_cached(self):
        first = wc.demo_frame(0)
        second = wc.demo_frame(0)
        self.assertIs(first, second)


class MonitorThreadTests(unittest.TestCase):
    def test_stop_then_start_keeps_single_thread(self):
        from monitor import WindowMonitor

        monitor = WindowMonitor(lambda frame: {"state": {}, "uncertainties": []})
        try:
            monitor.start({"hwnd": wc.DEMO_HWND, "interval": 0.4})
            time.sleep(0.2)
            monitor.stop()
            monitor.start({"hwnd": wc.DEMO_HWND, "interval": 0.4})
            time.sleep(0.1)
            alive = [t for t in threading.enumerate() if t.name == "ddz-monitor"]
            self.assertEqual(len(alive), 1, "stop 后立刻 start 不应出现两个采集线程")
        finally:
            monitor.stop()
        time.sleep(0.1)
        self.assertEqual([t for t in threading.enumerate() if t.name == "ddz-monitor"], [])


class LocalHttpGuardTests(unittest.TestCase):
    def test_host_origin_content_type(self):
        local = {"Host": "127.0.0.1:8765", "Content-Type": "application/json"}
        self.assertIsNone(local_http.rejection("GET", {"Host": "127.0.0.1:8765"}))
        self.assertIsNone(local_http.rejection("GET", {"Host": "localhost:8765"}))
        self.assertIsNone(local_http.rejection("POST", local))
        self.assertIsNone(local_http.rejection("POST", {**local, "Origin": "http://127.0.0.1:8765"}))
        self.assertIsNotNone(local_http.rejection("GET", {"Host": "evil.example"}))
        self.assertIsNotNone(local_http.rejection("POST", {**local, "Content-Type": "text/plain"}))
        self.assertIsNotNone(local_http.rejection("POST", {**local, "Origin": "http://evil.example"}))
        self.assertIsNotNone(local_http.rejection("POST", {**local, "Origin": "null"}))


class ConfigToolSecurityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tool_dir = str(ROOT / "游戏配置工具")
        sys.path.insert(0, tool_dir)
        try:
            cls.tool = importlib.import_module("游戏配置工具")
        finally:
            if tool_dir in sys.path:
                sys.path.remove(tool_dir)

    def test_profile_name_validation(self):
        valid = self.tool.valid_profile_name
        self.assertEqual(valid("欢乐斗地主"), "欢乐斗地主")
        self.assertEqual(valid("demo.json"), "demo")
        for bad in ("", "..", "../x", "..\\x", "a/b", "a\\b", "CON", "nul", "x.", "a:b", "a*b"):
            self.assertIsNone(valid(bad), bad)

    def test_http_rejects_traversal_and_cross_site(self):
        tool = self.tool
        with tempfile.TemporaryDirectory() as tmp:
            saved = (tool.gp.PROFILE_DIR, tool.gp.ACTIVE_FILE)
            tool.gp.PROFILE_DIR = Path(tmp) / "profiles"
            tool.gp.PROFILE_DIR.mkdir()
            tool.gp.ACTIVE_FILE = tool.gp.PROFILE_DIR / "当前配置.txt"
            (tool.gp.PROFILE_DIR / "demo.json").write_text('{"name": "demo"}', encoding="utf-8")
            (tool.gp.PROFILE_DIR / "keep.json").write_text('{"name": "keep"}', encoding="utf-8")
            (Path(tmp) / "victim.json").write_text('{"secret": 1}', encoding="utf-8")
            server = ThreadingHTTPServer(("127.0.0.1", 0), tool.Handler)
            port = server.server_address[1]
            threading.Thread(target=server.serve_forever, daemon=True).start()

            def post(path, body, headers=None):
                request = urllib.request.Request(
                    f"http://127.0.0.1:{port}{path}", data=json.dumps(body).encode("utf-8"),
                    headers={"Content-Type": "application/json", **(headers or {})})
                try:
                    with urllib.request.urlopen(request, timeout=5) as response:
                        return response.status, json.loads(response.read())
                except urllib.error.HTTPError as error:
                    return error.code, json.loads(error.read())

            try:
                self.assertEqual(post("/api/delete", {"name": "../victim"})[0], 400)
                self.assertTrue((Path(tmp) / "victim.json").is_file(), "目录外的文件不能被删除")
                self.assertEqual(post("/api/delete", {"name": "demo"})[0], 200)
                self.assertEqual(post("/api/delete", {"name": "demo"})[0], 404)
                self.assertEqual(post("/api/delete", {"name": "keep"}, {"Content-Type": "text/plain"})[0], 403)
                self.assertEqual(post("/api/delete", {"name": "keep"}, {"Origin": "http://evil.example"})[0], 403)
                self.assertTrue((tool.gp.PROFILE_DIR / "keep.json").is_file())
                # 读接口不能借绝对路径读目录外的 JSON
                request = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/profile?name={Path(tmp) / 'victim.json'}")
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(request, timeout=5)
                self.assertEqual(ctx.exception.code, 404)
                # DNS rebinding：Host 不是本地地址直接拒绝
                request = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/profiles", headers={"Host": "evil.example"})
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(request, timeout=5)
                self.assertEqual(ctx.exception.code, 403)
            finally:
                server.shutdown()
                server.server_close()
                tool.gp.PROFILE_DIR, tool.gp.ACTIVE_FILE = saved


class AdviceShapeTests(unittest.TestCase):
    KEYS = {"recommended", "conditional_recommendation", "reasons", "alternatives",
            "risks", "legal_move_count", "context"}

    def test_all_branches_share_same_keys(self):
        hand = parse_cards("3 4 5 6 7")
        cases = [
            advise(hand, "self", None, "none", {"self": 5}, "bidding"),
            advise(hand, "self", None, "none", {"self": 5}, "play", no_play=True),
            advise(hand, "self", ["3", "3"], "right", {"self": 5}, "play"),  # 目标牌型非法
            advise(hand, "self", ["3"], "right", {"self": 5}, "play"),
            advise(hand, "self", None, "none", {"self": 5}, "play"),
            advise(hand, "unknown", ["9"], "unknown", {}, "play", True, True, ["不确定"]),
        ]
        for result in cases:
            self.assertEqual(set(result), self.KEYS)
            self.assertIn("role", result["context"])
            self.assertIn("urgent", result["context"])


class LlmCommentTests(unittest.TestCase):
    def test_play_choice_requires_exact_match(self):
        import llm_comment as lc

        candidates = ["3 4 5 6 7", "4 5 6 7 8"]
        self.assertTrue(lc._choice_matches("3 4 5 6 7", candidates, "3 4 5 6 7", "play"))
        self.assertTrue(lc._choice_matches("34567", candidates, "3 4 5 6 7", "play"))
        self.assertFalse(lc._choice_matches("3", candidates, "3 4 5 6 7", "play"))
        self.assertFalse(lc._choice_matches("4 5 6 7 8", candidates, "3 4 5 6 7", "play"))
        # 过牌类仍允许同义简写
        self.assertTrue(lc._choice_matches("不出", ["放弃 / 不出"], "放弃 / 不出", "pass"))
        self.assertFalse(lc._choice_matches("出 A", ["放弃 / 不出", "出 A"], "放弃 / 不出", "pass"))

    def test_comment_length_limit_matches_prompt(self):
        import llm_comment as lc

        self.assertEqual(lc.MAX_COMMENT_CHARS, 50)
        self.assertIn("不超过 50 字", lc.build_prompt({"hand": ["3"]}, {"recommended": {"text": "放弃 / 不出"}})[0])
        long_comment = "很" * (lc.MAX_COMMENT_CHARS + 1)
        self.assertIsNone(lc.validate_comment(long_comment, ["放弃 / 不出"], "放弃 / 不出", "pass"))


class RecognizerOptimizationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from recognizer import ScreenshotRecognizer

        cls.recognizer = ScreenshotRecognizer()
        cls.cal1 = imread(str(ROOT / "calibration" / "cal1_120s.jpg"))

    def test_repeat_frame_uses_region_cache_and_keeps_result(self):
        first = self.recognizer.recognize(self.cal1)["state"]
        started = time.perf_counter()
        second = self.recognizer.recognize(self.cal1)["state"]
        cached_ms = (time.perf_counter() - started) * 1000
        for key in ("hand", "top_cards", "played", "counts", "landlord", "target_seat"):
            self.assertEqual(first[key], second[key], key)
        self.assertLess(cached_ms, 100, f"同一帧重复识别应命中区域缓存，实际 {cached_ms:.0f}ms")

    def test_count_mismatch_falls_back_to_full_search(self):
        """cal3 界面显示 20 张但实际只有 18 张可见牌：受限搜索不合法时必须回退全量搜索。"""
        image = imread(str(ROOT / "calibration" / "cal3_55s.jpg"))
        state = self.recognizer.recognize(image)["state"]
        self.assertEqual(len(state["hand"]), 18)
        self.assertEqual(state["counts"]["self"], 20)


class ProfileUnificationTests(unittest.TestCase):
    def test_template_dirs_follow_profile(self):
        import bootstrap_templates as bt
        import recognizer
        from game_profile import current as profile

        expected = (ROOT / profile().get("template_dir", "assets/templates")).resolve()
        self.assertEqual(Path(recognizer.TEMPLATE_DIR).resolve(), expected)
        self.assertEqual(Path(calibration_service.TEMPLATE_DIR).resolve(), expected)
        self.assertEqual(Path(bt.OUT).resolve(), expected)
        self.assertEqual(bt.COUNT_ROIS, {k: tuple(v) for k, v in profile()["count_rois"].items()})
        self.assertEqual(bt.HAND_ROI, tuple(profile()["hand_roi"]))

    def test_import_calibration_writes_into_profile_template_dir(self):
        from tests.test_new_calibration import TRUTH as CAL_TRUTH

        truth = CAL_TRUTH["cal1_120s.jpg"]
        payload = {
            "hand": " ".join(truth["hand"]), "top": " ".join(truth["top"]),
            "played_right": "A K Q J 10 9", "played_left": "", "played_self": "",
            "count_left": truth["counts"]["left"], "count_right": truth["counts"]["right"],
            "count_self": truth["counts"]["self"], "landlord": truth["landlord"],
            "stage": "play", "target_seat": "right", "top_hidden": False, "note": "unit-test",
        }
        raw = (ROOT / "calibration" / "cal1_120s.jpg").read_bytes()
        image = imread(str(ROOT / "calibration" / "cal1_120s.jpg"))
        import bootstrap_templates as bt

        with tempfile.TemporaryDirectory() as tmp:
            saved = (calibration_service.TEMPLATE_DIR, calibration_service.CALIBRATION,
                     calibration_service.ANNOTATIONS, bt.OUT)
            template_dir = Path(tmp) / "templates"
            template_dir.mkdir()
            (template_dir / "manifest.json").write_text("[]", encoding="utf-8")
            calibration_service.TEMPLATE_DIR = template_dir
            calibration_service.CALIBRATION = Path(tmp) / "calibration"
            calibration_service.ANNOTATIONS = calibration_service.CALIBRATION / "annotations.json"
            bt.OUT = template_dir
            try:
                summary = calibration_service.import_calibration(image, payload, raw_bytes=raw)
            finally:
                (calibration_service.TEMPLATE_DIR, calibration_service.CALIBRATION,
                 calibration_service.ANNOTATIONS, bt.OUT) = saved
            self.assertGreater(summary["templates_added"], 0)
            manifest = json.loads((template_dir / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(len(manifest), summary["templates_added"])
            for entry in manifest:
                self.assertTrue((template_dir / entry["file"]).is_file(), entry["file"])
            records = json.loads((Path(tmp) / "calibration" / "annotations.json").read_text(encoding="utf-8"))
            self.assertEqual(records[0]["name"], "user0001")
            self.assertEqual(records[0]["note"], "unit-test")


class AtomicIoTests(unittest.TestCase):
    def test_atomic_write_leaves_no_temp_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "sub" / "data.json"
            atomic_io.atomic_write_text(target, '{"ok": true}')
            self.assertEqual(target.read_text(encoding="utf-8"), '{"ok": true}')
            leftovers = [p.name for p in target.parent.iterdir() if p.name != "data.json"]
            self.assertEqual(leftovers, [])


class EvaluateScriptTests(unittest.TestCase):
    def test_truth_and_metrics(self):
        tools_dir = str(ROOT / "tools")
        sys.path.insert(0, tools_dir)
        try:
            evaluate = importlib.import_module("evaluate")
        finally:
            if tools_dir in sys.path:
                sys.path.remove(tools_dir)
        cases = evaluate.build_truth()
        names = {case["name"] for case in cases}
        self.assertTrue({"cal1", "cal2", "cal3", "cal4", "cal5"} <= names)
        report = evaluate.evaluate(include_perturb=False)
        self.assertGreaterEqual(report["overall"]["card_accuracy"], 0.9)
        self.assertEqual(report["overall"]["remaining_count_accuracy"], 1.0)
        self.assertGreater(report["meta"]["avg_ms"], 0)
        by_name = {row["name"]: row for row in report["images"]}
        self.assertTrue(by_name["cal1"]["state_exact"])
        self.assertTrue(by_name["cal4"]["state_exact"])


if __name__ == "__main__":
    unittest.main()
