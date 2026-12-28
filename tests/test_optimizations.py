"""本次优化的回归测试：性能路径、监控线程、HTTP 加固、配置工具校验、评估脚本与校准集成。"""
import importlib
import http.client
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
from rules import classify, generate_moves, parse_cards  # noqa: E402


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
            names = [t.name for t in threading.enumerate() if t.name in ("ddz-monitor", "ddz-analyze")]
            self.assertEqual(sorted(names), ["ddz-analyze", "ddz-monitor"], "stop 后立刻 start 不应出现重复线程")
        finally:
            monitor.stop()
        time.sleep(0.1)
        self.assertEqual([t for t in threading.enumerate() if t.name in ("ddz-monitor", "ddz-analyze")], [])

    def test_capture_is_not_blocked_by_slow_analysis(self):
        """识别线程被慢帧卡住时，采集线程仍按节拍推进（旧实现会一起被卡住）。"""
        from monitor import WindowMonitor

        entered = threading.Event()
        release = threading.Event()

        def slow_analyzer(frame):
            entered.set()
            release.wait(timeout=5)
            return {"state": {}, "uncertainties": []}

        monitor = WindowMonitor(slow_analyzer)
        try:
            monitor.start({"hwnd": wc.DEMO_HWND, "interval": 0.4})
            self.assertTrue(entered.wait(timeout=3), "识别线程应开始处理第一帧")
            deadline = time.time() + 2.5
            while monitor.status()["frames"] < 3 and time.time() < deadline:
                time.sleep(0.05)
            self.assertGreaterEqual(monitor.status()["frames"], 3, "识别阻塞期间采集应继续进行")
            self.assertEqual(monitor.status()["analyses"], 0)
            release.set()
            deadline = time.time() + 3
            while monitor.status()["analyses"] < 1 and time.time() < deadline:
                time.sleep(0.05)
            self.assertGreaterEqual(monitor.status()["analyses"], 1)
        finally:
            release.set()
            monitor.stop()

    def test_status_since_omits_unchanged_result(self):
        from monitor import WindowMonitor

        monitor = WindowMonitor(lambda frame: {"state": {}, "uncertainties": []})
        full = monitor.status()
        self.assertIn("result", full)
        self.assertNotIn("result", monitor.status(since=monitor.seq))
        self.assertIn("result", monitor.status(since=monitor.seq + 1))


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

    def test_wrong_expected_count_falls_back_to_full_search(self):
        """张数识别给错时（这里故意传 18，实际 20 张），受限搜索不可接受就回退全量搜索。"""
        import recognizer as R

        image = imread(str(ROOT / "calibration" / "cal3_55s.jpg"))
        normalized, _ = R.align_to_reference(image)
        span = R.white_card_span(normalized, R.HAND_ROI)
        bbox = (span[0], R.HAND_ROI[1], span[1] - span[0], R.HAND_ROI[3])
        result = self.recognizer._recognize_grid(normalized, bbox, "hand", expected_count=18)
        self.assertEqual(len(result["cards"]), 20)
        self.assertEqual(result["cards"][:2], ["BJ", "SJ"])

    def test_wide_hand_roi_covers_20_card_hand(self):
        """宽手牌 ROI 下 20 张满手（含两张王）与 17 张夺权手牌都能完整识别。"""
        cal3 = self.recognizer.recognize(imread(str(ROOT / "calibration" / "cal3_55s.jpg")))
        self.assertEqual(len(cal3["state"]["hand"]), 20)
        self.assertEqual(cal3["state"]["hand"][:2], ["BJ", "SJ"])
        self.assertEqual(cal3["state"]["counts"]["self"], 20)
        self.assertEqual([u for u in cal3["uncertainties"] if u["severity"] == "high"], [])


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


class BiddingStageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from recognizer import ScreenshotRecognizer

        cls.recognizer = ScreenshotRecognizer()

    def test_bidding_frame_detected(self):
        """cal0：顶部三张底牌仍为背面且无地主徽章 → 夺权阶段；17 张手牌与三家牌数完整识别。"""
        result = self.recognizer.recognize(imread(str(ROOT / "calibration" / "cal0_20s.jpg")))
        state = result["state"]
        self.assertTrue(state["top_hidden"])
        self.assertEqual(state["stage"], "bidding")
        self.assertEqual(state["landlord"], "unknown")
        self.assertEqual(state["hand"], ["BJ", "SJ", "2", "K", "J", "J", "10", "9", "8", "8", "7", "6", "6", "5", "5", "4", "3"])
        self.assertEqual(state["counts"], {"left": 17, "right": 17, "self": 17})
        self.assertNotIn("landlord", [item["field"] for item in result["uncertainties"]])
        self.assertEqual([item for item in result["uncertainties"] if item["severity"] == "high"], [])
        from app import build_advice

        advice = build_advice(state, result["uncertainties"], False)
        self.assertEqual(advice["recommended"]["action"], "bid")

    def test_play_frames_stay_play_stage(self):
        for name in ("cal1_120s.jpg", "cal2_82s.jpg", "cal4_175s.jpg"):
            state = self.recognizer.recognize(imread(str(ROOT / "calibration" / name)))["state"]
            self.assertEqual(state["stage"], "play", name)

    def test_bid_advice_respects_uncertainty(self):
        hand = parse_cards("3 4 5 6 7")
        confident = advise(hand, "unknown", None, "none", {}, "bidding")
        self.assertIn(confident["recommended"]["action"], ("bid", "bid_cautious", "skip_bid"))
        self.assertIsNone(confident["conditional_recommendation"])
        unsure = advise(hand, "unknown", None, "none", {}, "bidding", True, True, ["手牌识别不确定"])
        self.assertEqual(unsure["recommended"]["action"], "review")
        self.assertIn(unsure["conditional_recommendation"]["action"], ("bid", "bid_cautious", "skip_bid"))
        self.assertIn("手牌识别不确定", unsure["risks"])


class AirplaneRuleTests(unittest.TestCase):
    def test_quad_can_be_split_into_airplane_body(self):
        move = classify(["3"] * 4 + ["4"] * 3 + ["5"])
        self.assertIsNotNone(move)
        self.assertEqual((move.kind, move.main, move.chain), ("airplane_single", 4, 2))
        self.assertIsNone(classify(["4"] * 4 + ["5"] * 3 + ["5"] * 2))  # 张数对不上任何飞机牌型

    def test_generated_moves_are_all_classifiable(self):
        hand = parse_cards("3 3 3 3 4 4 4 5 6")
        moves = generate_moves(hand)
        self.assertTrue(any(m.kind == "airplane_single" and len(m.cards) == 8 for m in moves))
        for move in moves:
            self.assertIsNotNone(classify(move.cards), move.cards)


class AssistantApiGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from app import Handler

        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def _request(self, path, payload=None, headers=None):
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", data=data,
            headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            body = error.read()
            try:
                return error.code, json.loads(body)
            except ValueError:
                return error.code, {}

    def test_samples_endpoint_lists_available_files(self):
        from app import available_samples

        status, data = self._request("/api/samples")
        self.assertEqual(status, 200)
        self.assertEqual(data["samples"], available_samples())
        for number in data["samples"]:
            self.assertTrue((ROOT / "samples" / f"sample{number}.png").is_file())

    def test_cross_site_and_wrong_content_type_rejected(self):
        self.assertEqual(self._request("/api/monitor/stop", {}, headers={"Content-Type": "text/plain"})[0], 403)
        self.assertEqual(self._request("/api/monitor/stop", {}, headers={"Origin": "http://evil.example"})[0], 403)
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/monitor/status", headers={"Host": "evil.example"})
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(request, timeout=10)
        self.assertEqual(ctx.exception.code, 403)

    def test_static_path_traversal_forbidden(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            connection.request("GET", "/../app.py")
            response = connection.getresponse()
            response.read()
            self.assertEqual(response.status, 403)
        finally:
            connection.close()

    def test_bad_analyze_payload_returns_400(self):
        status, data = self._request("/api/analyze", {"image": "data:image/png;base64,AAAA"})
        self.assertEqual(status, 400)
        self.assertIn("error", data)

    def test_reanalyze_manual_state(self):
        payload = {"state": {
            "hand_text": "3 4 5 6 7", "left_text": "", "self_text": "", "right_text": "",
            "count_left": "10", "count_right": "10", "count_self": "5",
            "landlord": "self", "target_seat": "none", "stage": "play", "own_turn": True,
        }}
        status, data = self._request("/api/reanalyze", payload)
        self.assertEqual(status, 200)
        self.assertEqual(data["state"]["hand"], ["3", "4", "5", "6", "7"])
        self.assertEqual(data["state"]["advice"]["recommended"]["action"], "play")


class AdvisorLeadHeuristicTests(unittest.TestCase):
    def test_one_card_opponent_prefers_highest_single(self):
        hand = parse_cards("3 5 7 9 J K 2")
        urgent = advise(hand, "right", None, "none", {"self": 7, "left": 10, "right": 1}, "play")
        self.assertEqual(urgent["recommended"]["action"], "play")
        self.assertEqual(urgent["recommended"]["cards"], ["2"])
        calm = advise(hand, "right", None, "none", {"self": 7, "left": 10, "right": 10}, "play")
        self.assertEqual(calm["recommended"]["cards"], ["3"])  # 无临界对手时仍低牌优先

    def test_two_card_opponent_avoids_leading_pair(self):
        hand = parse_cards("3 3 5 7 9 J K 2")
        urgent = advise(hand, "right", None, "none", {"self": 8, "left": 10, "right": 2}, "play")
        self.assertEqual(urgent["recommended"]["action"], "play")
        self.assertEqual(urgent["recommended"]["kind"], "single")
        calm = advise(hand, "right", None, "none", {"self": 8, "left": 10, "right": 10}, "play")
        self.assertEqual(calm["recommended"]["kind"], "pair")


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
