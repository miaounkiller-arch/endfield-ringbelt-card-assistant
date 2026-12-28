"""决策流程、独立记牌器与新开一局的回归测试。"""
import json
import sys
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app  # noqa: E402
from advisor import advise  # noqa: E402
from card_counter import CardCounter, DECK  # noqa: E402
from image_io import imread  # noqa: E402
from recognizer import own_turn_buttons  # noqa: E402
from rules import parse_cards  # noqa: E402


class OwnTurnDetectionTests(unittest.TestCase):
    def test_own_turn_buttons_on_calibration_frames(self):
        expected = {
            "cal0_20s.jpg": False,   # 夺权阶段，无出牌/不出按钮
            "cal1_120s.jpg": False,  # 中央「放弃」只是放弃提示，非自己回合
            "cal2_82s.jpg": False,   # 对手行动中
            "cal3_55s.jpg": True,    # 右下角「出牌」按钮（金色高亮）
            "cal4_175s.jpg": False,
            "cal5_232s.jpg": False,
        }
        for name, want in expected.items():
            own, basis, scores = own_turn_buttons(imread(str(ROOT / "calibration" / name)))
            self.assertEqual(own, want, f"{name} {scores} {basis}")

    def test_own_turn_only_trusts_play_and_buchu_buttons(self):
        """灰态「出牌」与左下「不出」按钮算自己回合；中央放弃提示不算。"""
        cases = {
            # 右下角半透明灰色「出牌」按钮（刚轮到自己、还没选牌）
            "own_turn_230s_gray_play.jpg": True,
            # 右下角金色「出牌」+ 左下角亮起「不出」按钮
            "own_turn_239s_buchu.jpg": True,
            # 中央「放弃」是放弃之后的提示，此时轮到其他玩家
            "own_turn_112s_pass_tip.jpg": False,
        }
        for name, want in cases.items():
            own, basis, scores = own_turn_buttons(imread(str(ROOT / "tests" / "fixtures" / name)))
            self.assertEqual(own, want, f"{name} {scores} {basis}")

    def test_analyzer_gates_by_stage_and_turn(self):
        cases = {
            "cal0_20s.jpg": ("bidding", "bid"),
            "cal1_120s.jpg": ("play", "waiting"),
            "cal2_82s.jpg": ("play", "waiting"),
            "cal3_55s.jpg": ("play", "play"),
            "cal4_175s.jpg": ("play", "waiting"),
        }
        for name, (stage, action) in cases.items():
            result = app.analyze_image(imread(str(ROOT / "calibration" / name)))
            state = result["state"]
            self.assertEqual(state["stage"], stage, name)
            self.assertEqual(state["advice"]["recommended"]["action"], action, name)
            if action == "waiting":
                self.assertEqual(state["advice"]["legal_move_count"], 0, name)
                self.assertFalse(app.should_comment(state), name)
            if action == "bid":
                self.assertEqual(state["advice"]["legal_move_count"], 0, name)
                self.assertFalse(app.should_comment(state), name)


class DecisionFlowTests(unittest.TestCase):
    def test_bidding_never_calculates_play_moves(self):
        result = advise(parse_cards("BJ SJ 2 A A 5 5 4 4"), "unknown", None, "none", {}, "bidding")
        self.assertIn(result["recommended"]["action"], ("bid", "bid_cautious", "skip_bid"))
        self.assertEqual(result["legal_move_count"], 0)

    def test_waiting_turn_returns_no_decision(self):
        hand = parse_cards("3 4 5 6 7 8 9 10 J Q K A 2 2")
        result = advise(hand, "self", ["9"], "right", {"self": 14, "right": 5}, "play", own_turn=False)
        self.assertEqual(result["recommended"]["action"], "waiting")
        self.assertEqual(result["legal_move_count"], 0)
        self.assertEqual(result["alternatives"], [])

    def test_no_play_skips_decision(self):
        hand = parse_cards("3 4 5")
        result = advise(hand, "right", ["A", "A", "A"], "right", {"self": 3}, "play",
                        own_turn=True, no_play=True)
        self.assertEqual(result["recommended"]["action"], "no_play")
        self.assertIn("无牌可出", result["recommended"]["text"])
        self.assertEqual(result["legal_move_count"], 0)
        self.assertEqual(result["alternatives"], [])

    def test_own_turn_still_calculates_decision(self):
        hand = parse_cards("3 4 5 6 7 8 9 10 J Q K A 2 2")
        result = advise(hand, "self", None, "none", {"self": 14, "left": 17, "right": 17}, "play", own_turn=True)
        self.assertEqual(result["recommended"]["action"], "play")
        self.assertGreater(result["legal_move_count"], 0)


class CardCounterTests(unittest.TestCase):
    def _frame(self, seat, cards, counts, hand=None):
        played = {name: [] for name in ("left", "right", "self")}
        played[seat] = parse_cards(cards)
        return {
            "stage": "play",
            "played": played,
            "counts": dict(counts),
            "hand": parse_cards(hand or "3 4 5 6 7 8 9 10 J Q K A 2 2 A A"),
            "top_cards": [],
            "top_hidden": False,
            "landlord": "self",
        }

    def test_records_all_plays_and_dedupes_identical_frames(self):
        counter = CardCounter()
        counts = {"left": 17, "right": 17, "self": 17}
        counter.observe(self._frame("right", "", counts))  # 建立基线
        state = self._frame("right", "K K", counts)
        counter.observe(state)
        counter.observe(state)  # 同一帧再次观察不能重复记牌
        counts = {**counts, "left": 15}
        state = self._frame("left", "A A", counts)
        counter.observe(state)
        counts = {**counts, "self": 15}
        state = self._frame("self", "2 2", counts, "3 4 5 6 7 8 9 10 J Q K A A A")
        snap = counter.observe(state)
        self.assertEqual(snap["turns"], 3)
        self.assertEqual(snap["total_played"], 6)
        self.assertEqual([entry["seat"] for entry in snap["history"]], ["self", "left", "right"])
        self.assertEqual(snap["played_by_rank"]["2"], 2)
        self.assertEqual(snap["played_by_rank"]["A"], 2)
        self.assertEqual(snap["unseen_total"], sum(DECK.values()) - 6 - 13)
        self.assertEqual(snap["high_unseen"]["大王"], 1)
        self.assertTrue(any(bomb["text"] == "王炸" for bomb in snap["possible_bombs"]))

    def test_new_deal_detected_by_count_increase(self):
        counter = CardCounter()
        counts = {"left": 17, "right": 17, "self": 17}
        counter.observe(self._frame("right", "", counts))
        counter.observe(self._frame("right", "K K", {**counts, "right": 15}))
        self.assertEqual(counter.snapshot()["turns"], 1)
        # 新一局重新发 17 张，计数回升应自动清空上一局记录
        counter.observe(self._frame("right", "", counts))
        self.assertEqual(counter.snapshot()["turns"], 0)
        self.assertEqual(counter.snapshot()["history"], [])

    def test_reset_clears_history(self):
        counter = CardCounter()
        counts = {"left": 17, "right": 17, "self": 17}
        state = self._frame("right", "", counts)
        counter.observe(state)
        counter.observe(self._frame("right", "3 4 5 6 7", {**counts, "right": 12}))
        self.assertEqual(counter.snapshot(state)["turns"], 1)
        counter.reset()
        self.assertEqual(counter.snapshot(state)["turns"], 0)
        self.assertEqual(counter.snapshot(state)["unseen_total"], sum(DECK.values()) - 16)


class NewGameApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def _request(self, path, payload=None):
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", data=data,
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=15) as response:
            return json.loads(response.read())

    def test_card_counter_and_new_game_endpoints(self):
        counter = self._request("/api/card-counter")
        self.assertIn("history", counter)
        self.assertIn("unseen_by_rank", counter)
        status = self._request("/api/monitor/status")
        self.assertIn("card_counter", status)
        new_game = self._request("/api/new-game", {})
        self.assertEqual(new_game["card_counter"]["turns"], 0)
        self.assertEqual(new_game["seq"], 0)
        self.assertIsNone(new_game["result"])

    def test_reanalyze_respects_no_play_and_waiting(self):
        payload = {
            "state": {
                "hand_text": "3 4 5", "left_text": "", "self_text": "", "right_text": "A A A",
                "count_left": 17, "count_right": 5, "count_self": 3,
                "landlord": "right", "target_seat": "right", "stage": "play",
                "own_turn": True, "no_play": True,
            }
        }
        result = self._request("/api/reanalyze", payload)
        self.assertEqual(result["state"]["advice"]["recommended"]["action"], "no_play")
        self.assertIn("card_counter", result)

        payload["state"]["no_play"] = False
        payload["state"]["own_turn"] = False
        result = self._request("/api/reanalyze", payload)
        self.assertEqual(result["state"]["advice"]["recommended"]["action"], "waiting")


class FrontendFeatureTests(unittest.TestCase):
    def test_ui_has_decision_flow_and_counter_controls(self):
        html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
        js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        for item in ("newGameButton", "counterResetButton", "counterPlayed", "counterUnseen",
                     "unseenGrid", "playLog", "turnText", "noPlay", "新开一局", "记牌器"):
            self.assertIn(item, html)
        for item in ("renderCardCounter", "/api/new-game", "/api/card-counter/reset", "no_play", "waiting"):
            self.assertIn(item, js)

    def test_config_tool_removed(self):
        self.assertFalse((ROOT / "游戏配置工具").exists())
        self.assertFalse((ROOT / "游戏配置").exists())
        self.assertFalse((ROOT / "game_profile.py").exists())
        self.assertFalse((ROOT / "切换游戏使用说明.md").exists())
        bootstrap = (ROOT / "bootstrap_env.py").read_text(encoding="utf-8")
        self.assertNotIn("CONFIG_SCRIPT", bootstrap)
        self.assertNotIn("游戏配置工具", bootstrap)


if __name__ == "__main__":
    unittest.main()
