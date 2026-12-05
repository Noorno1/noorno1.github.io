"""Regression tests for reasoning-model (Qwen) responses: content=null, <think> tags,
chat_template_kwargs, max_tokens and the readiness wait. Offline (local test server)."""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import config  # noqa: E402
import llm as llm_mod  # noqa: E402
from llm import LLM, LLMUnavailable, message_text  # noqa: E402

SEEN: list[dict] = []
REPLY: dict = {}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        SEEN.append(body)
        if REPLY.get("reject_kwargs") and "chat_template_kwargs" in body:
            data = b'{"error": "Unrecognized request argument supplied: chat_template_kwargs"}'
            self.send_response(400)
        else:
            data = json.dumps({"choices": [{"message": REPLY["message"], "finish_reason": "stop"}]}).encode()
            self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data)


def resp(**msg):
    return {"choices": [{"message": msg, "finish_reason": "length"}]}


class TestMessageText(unittest.TestCase):
    def test_null_content_falls_back_to_reasoning(self):
        self.assertEqual(message_text(resp(content=None, reasoning_content="OK")), "OK")

    def test_null_everything_fails_gracefully(self):
        with self.assertRaises(LLMUnavailable) as cm:
            message_text(resp(content=None, reasoning_content=None))
        self.assertIn("no text", str(cm.exception))
        with self.assertRaises(LLMUnavailable):
            message_text({"choices": []})

    def test_think_tags_are_stripped(self):
        self.assertEqual(message_text(resp(content="<think>hmm, let me see</think>\n{\"a\": 1}")), '{"a": 1}')


class TestServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}/v1"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        SEEN.clear()
        REPLY.clear()
        self.p = mock.patch.object(config, "LLM_WAIT_SCRIPT", "")
        self.p.start()

    def tearDown(self):
        self.p.stop()

    def test_judge_with_null_content(self):
        REPLY["message"] = {"content": None, "reasoning_content":
                            'The subject is clearly named. {"relevant": true, "score": 0.9, "reason": "named"}'}
        ok, score, why = LLM(base_url=self.url).judge("Jordan Example", "", "Jordan Example was sentenced.")
        self.assertTrue(ok)
        self.assertEqual(score, 0.9)
        self.assertEqual(SEEN[0]["max_tokens"], 600)
        self.assertEqual(SEEN[0]["chat_template_kwargs"], {"enable_thinking": False})

    def test_kwargs_dropped_when_rejected(self):
        REPLY.update(reject_kwargs=True, message={"content": "OK"})
        self.assertEqual(LLM(base_url=self.url).chat("s", "u"), "OK")
        self.assertIn("chat_template_kwargs", SEEN[0])
        self.assertNotIn("chat_template_kwargs", SEEN[1])

    def test_empty_reply_raises_not_crashes(self):
        REPLY["message"] = {"content": None}
        with self.assertRaises(LLMUnavailable):
            LLM(base_url=self.url).health()


class TestWait(unittest.TestCase):
    def test_wait_script_runs_before_first_request_and_fails_loudly(self):
        tmp = Path(tempfile.mkdtemp())
        script = tmp / "wait.py"
        script.write_text("import sys; open(sys.argv[0] + '.ran', 'w').write(' '.join(sys.argv[1:])); sys.exit(2)\n")
        with mock.patch.object(config, "LLM_WAIT_SCRIPT", str(script)):
            with self.assertRaises(LLMUnavailable) as cm:
                LLM(base_url="http://127.0.0.1:9/v1", max_wait=5).chat("s", "u")
            self.assertIn("not ready", str(cm.exception))
            self.assertIn("--timeout 5", (tmp / "wait.py.ran").read_text())

    def test_no_llm_never_waits_or_calls(self):
        with mock.patch.object(config, "LLM_WAIT_SCRIPT", "/nonexistent/wait.py"), \
                mock.patch.object(llm_mod.subprocess, "run") as run:
            l = LLM(enabled=False)
            l.health()
            self.assertTrue(l.judge("A B", "", "A B was here")[0])
            run.assert_not_called()

    def test_bundled_waiter_gives_up(self):
        sys.path.insert(0, str(ROOT / "tools"))
        import wait_for_qwen
        logs = []
        ok, why = wait_for_qwen.wait("http://127.0.0.1:9/v1", timeout=0.5, log=logs.append, sleep=lambda s: None)
        self.assertFalse(ok)
        self.assertIn("unreachable", why)
        self.assertIn("FAILED", logs[-1])


if __name__ == "__main__":
    unittest.main(verbosity=2)
