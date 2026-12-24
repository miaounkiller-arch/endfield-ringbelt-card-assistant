import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import llm_comment as lc


STATE = {
    "hand": ["BJ", "SJ", "2", "A", "K", "Q", "Q", "J", "J", "10", "9", "8", "6", "5"],
    "counts": {"self": 13, "left": 17, "right": 11},
    "landlord": "right",
    "target_seat": "right",
    "stage": "play",
    "own_turn": True,
    "played": {"left": [], "self": [], "right": ["A", "K", "Q", "J", "10", "9"]},
}
ADVICE = {
    "recommended": {"action": "pass", "text": "放弃 / 不出", "reason": "无合法压牌"},
    "alternatives": [],
    "legal_move_count": 0,
}


class StubHandler(BaseHTTPRequestHandler):
    response_text = '{"choice":"放弃 / 不出","comment":"保留炸弹，等待机会。"}'

    def log_message(self, fmt, *args):
        return

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        try:
            self.rfile.read(length)
        except Exception:
            pass
        body = json.dumps({"response": self.response_text}, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class LlmCommentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), StubHandler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def test_normalize_url_and_timeout(self):
        self.assertEqual(lc.normalize_ollama_url("192.168.1.9:11434"), "http://192.168.1.9:11434")
        self.assertEqual(lc.normalize_ollama_url(f"{self.url}/api/generate"), self.url)
        self.assertEqual(lc.normalize_ollama_url("https://gpu.lan:11434/"), "https://gpu.lan:11434")
        self.assertEqual(lc.normalize_timeout("1"), lc.MIN_TIMEOUT)
        self.assertEqual(lc.normalize_timeout("999"), lc.MAX_TIMEOUT)
        self.assertEqual(lc.normalize_timeout("abc"), lc.DEFAULT_TIMEOUT)

    def test_prompt_and_signature(self):
        built = lc.build_prompt(STATE, ADVICE)
        self.assertIsNotNone(built)
        prompt, recommended = built
        self.assertEqual(recommended, "放弃 / 不出")
        self.assertIn("合法候选", prompt)
        self.assertIn("推荐操作：放弃 / 不出", prompt)
        self.assertIn("我的手牌：BJ SJ 2 A", prompt)
        sig = lc.state_signature(STATE, ADVICE)
        self.assertEqual(sig, lc.state_signature(dict(STATE), dict(ADVICE)))
        other = dict(STATE, hand=STATE["hand"][:-1])
        self.assertNotEqual(sig, lc.state_signature(other, ADVICE))
        self.assertIsNone(lc.build_prompt(STATE, {}))

    def test_validate_comment(self):
        self.assertEqual(lc.validate_comment("保留炸弹", ["放弃 / 不出"], "放弃 / 不出"), None)
        self.assertEqual(lc.validate_comment("放弃 / 不出", ["放弃 / 不出"], "放弃 / 不出"), "放弃 / 不出")
        self.assertEqual(lc.validate_comment(" 放弃 / 不出 ", ["放弃 / 不出"], "放弃 / 不出"), "放弃 / 不出")
        self.assertEqual(lc.validate_comment("放弃 / 不出\n", ["放弃 / 不出"], "放弃 / 不出"), None)
        self.assertEqual(lc.validate_comment("出 A", ["放弃 / 不出", "出 A"], "放弃 / 不出"), None)
        self.assertEqual(lc._extract_json('```json\n{"a": 1}\n```'), {"a": 1})
        self.assertIsNone(lc._extract_json("not json at all"))

    def test_request_comment_with_stub(self):
        result = lc.request_comment(STATE, ADVICE, url=self.url, timeout=3)
        self.assertEqual(result["text"], "保留炸弹，等待机会。")
        self.assertEqual(result["choice"], "放弃 / 不出")
        self.assertEqual(result["source"], "llm")
        StubHandler.response_text = "抱歉，我建议出 A"
        try:
            self.assertIsNone(lc.request_comment(STATE, ADVICE, url=self.url, timeout=3))
        finally:
            StubHandler.response_text = '{"choice":"放弃 / 不出","comment":"保留炸弹，等待机会。"}'

    def test_assistant_async_and_toggle(self):
        assistant = lc.CommentAssistant()
        self.assertFalse(assistant.status()["enabled"])
        assistant.request(STATE, ADVICE)
        self.assertFalse(assistant.status()["pending"])
        assistant.configure(enabled=True, model="qwen2.5:3b-instruct", timeout=3)
        # 直接注入服务地址，验证异步链路（实际运行时读取 OLLAMA_URL 环境变量）
        assistant.url = self.url
        assistant.request(STATE, ADVICE)
        self.assertTrue(assistant.status()["pending"])
        deadline = __import__("time").time() + 5
        while assistant.status()["pending"] and __import__("time").time() < deadline:
            __import__("time").sleep(0.05)
        status = assistant.status()
        self.assertFalse(status["pending"])
        self.assertEqual(status["comment"]["text"], "保留炸弹，等待机会。")
        # 关闭后不再展示点评
        assistant.configure(enabled=False)
        self.assertIsNone(assistant.status()["comment"])
        self.assertFalse(assistant.status()["pending"])


if __name__ == "__main__":
    unittest.main()
