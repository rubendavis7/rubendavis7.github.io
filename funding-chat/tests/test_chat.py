import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

import httpx2
import uvicorn

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import app as server_app  # noqa: E402
import brain  # noqa: E402
import fakes  # noqa: E402
from guard import HIDDEN, RateLimit, redact  # noqa: E402

FACTS = """// secret note
## How to apply
keywords: apply, get started
Apply here: https://example.com/apply

## UCC filings
keywords: ucc, lien
None at funding. One can be filed on default.

## Contact
keywords: call
Call (555) 555-0100.
"""


class Redaction(unittest.TestCase):
    def test_hides(self):
        for t in ["my ssn is 123-45-6789", "123 45 6789", "123456789", "EIN 12-3456789", "card 4111 1111 1111 1111",
                  "4111-1111-1111-1111", "account number 12345678", "routing: 021000021", "acct # 0012345678901",
                  "account 3055550100"]:
            self.assertIn(HIDDEN, redact(t), t)
            self.assertNotRegex(redact(t), r"\d{4}", t)

    def test_keeps(self):
        for t in ["we do $1,000,000 a year", "$50,000/month", "call me at (305) 555-0100", "305-555-0100", "3055550100",
                  "+1 305 555 0100", "revenue 15000 in 2025 and 20000 in 2026", "credit 620", "$1000000000",
                  "last 4 months, 25000 30000 28000", "10/12/2025", "my account did $50,000 last month"]:
            self.assertEqual(redact(t), t)


class Limits(unittest.TestCase):
    def test_rate(self):
        r = RateLimit(2, 0.1)
        r.hit("a"); r.hit("a")
        self.assertTrue(r.full("a"))
        self.assertFalse(r.full("b"))
        time.sleep(0.15)
        self.assertFalse(r.full("a"))


class Server(unittest.TestCase):
    ai, limits = None, {}

    def setUp(self):
        F = fakes.Fake
        F.requests, F.reply, F.stop, F.status, F.delay = [], ["Hello ", "there."], "end_turn", 200, 0
        self.fake, url = fakes.start()
        self.dir = tempfile.TemporaryDirectory()
        self.facts = Path(self.dir.name, "facts.md")
        self.facts.write_text(FACTS)
        ai = None
        if self.ai == "claude":
            ai = brain.Claude("claude-opus-5-6", "low")
            ai.client = brain.anthropic.AsyncAnthropic(api_key="test", base_url=url, max_retries=0)
        elif self.ai == "ollama":
            ai = brain.Ollama("m", url)
        self.app = server_app.create_app(self.facts, Path(self.dir.name, "c.db"), ai, "password1", **self.limits)
        self.uv = uvicorn.Server(uvicorn.Config(self.app, port=0, log_level="critical", proxy_headers=False))
        self.thread = threading.Thread(target=self.uv.run)
        self.thread.start()
        while not self.uv.started:
            time.sleep(0.01)
        self.url = f"http://127.0.0.1:{self.uv.servers[0].sockets[0].getsockname()[1]}"
        self.me = self.person()

    def tearDown(self):
        self.uv.should_exit = True
        self.thread.join()
        self.app.state.store.db.close()
        self.fake.shutdown()
        self.fake.server_close()
        self.dir.cleanup()

    def person(self):
        c = httpx2.Client(base_url=self.url, trust_env=False)
        self.addCleanup(c.close)
        self.assertEqual(c.get("/").status_code, 200)
        return c

    def ask(self, text, cid=None, who=None):
        r = (who or self.me).post("/api/chat", json={"message": text, "conversation": cid})
        self.assertEqual(r.status_code, 200, r.text)
        events = [json.loads(l) for l in r.text.splitlines()]
        answer = ""
        for e in events:
            answer = answer + e["text"] if e["type"] == "text" else e.get("text", answer) if e["type"] == "replace" else answer
        return events[0].get("conversation"), answer, events


class Basic(Server):
    def test_quick_answers_and_live_edits(self):
        self.assertIn("example.com/apply", self.ask("How do I apply?")[1])
        self.assertIn("on default", self.ask("do you file a UCC?")[1])
        self.assertIn("555-0100", self.ask("zebra")[1])
        self.facts.write_text(FACTS.replace("example.com/apply", "example.com/new"))
        self.assertIn("example.com/new", self.ask("apply")[1])
        self.facts.write_text("")  # a broken edit keeps the last good version
        self.assertIn("example.com/new", self.ask("apply")[1])

    def test_history_is_private_and_removal_keeps_owner_copy(self):
        cid, _, _ = self.ask("How do I apply? my ssn is 123-45-6789")
        self.ask("and ucc?", cid)
        self.assertEqual(len(self.me.get(f"/api/conversations/{cid}").json()), 4)
        other = self.person()
        self.assertEqual(other.get("/api/conversations").json(), [])
        self.assertEqual(other.get(f"/api/conversations/{cid}").status_code, 404)
        self.assertEqual(other.delete(f"/api/conversations/{cid}").status_code, 404)
        self.assertEqual(other.post("/api/chat", json={"message": "x", "conversation": cid}).status_code, 404)
        self.assertEqual(self.me.delete(f"/api/conversations/{cid}").status_code, 200)
        self.assertEqual(self.me.get("/api/conversations").json(), [])
        boss = ("ruben", "password1")
        self.assertEqual(self.me.get("/admin/api/conversations", auth=boss).json()[0]["hidden"], 1)
        csv = self.me.get("/admin/export.csv", auth=boss).text
        self.assertIn("and ucc?", csv)
        self.assertNotIn("6789", csv)
        self.assertEqual(self.me.delete(f"/admin/api/conversations/{cid}", auth=boss).status_code, 200)
        self.assertEqual(self.me.get(f"/admin/api/conversations/{cid}", auth=boss).json(), [])

    def test_admin_is_locked(self):
        for path in ["/admin", "/admin/export.csv", "/admin/api/conversations", "/admin/api/status"]:
            self.assertEqual(self.me.get(path).status_code, 401)
        for _ in range(10):
            self.assertEqual(self.me.get("/admin", auth=("ruben", "nope")).status_code, 401)
        self.assertEqual(self.me.get("/admin", auth=("ruben", "password1")).status_code, 429)

    def test_csv_cannot_run_formulas(self):
        self.ask("=HYPERLINK(1)")
        self.assertIn(",'=HYPERLINK", self.me.get("/admin/export.csv", auth=("ruben", "password1")).text)

    def test_bad_requests(self):
        self.assertEqual(httpx2.post(self.url + "/api/chat", json={"message": "x"}, trust_env=False).status_code, 401)
        self.assertEqual(self.me.post("/api/chat", json={"message": "x" * 4001}).status_code, 422)
        self.assertEqual(self.me.post("/api/chat", json={"message": "x" * 70000}).status_code, 413)
        self.assertEqual(self.me.post("/api/chat", json={"message": "  "}).status_code, 422)

    def test_too_fast(self):
        for _ in range(15):
            self.ask("apply")
        self.assertEqual(self.me.post("/api/chat", json={"message": "x"}).status_code, 429)


class VisitorCap(Server):
    limits = {"max_visitor": 2}

    def test_cap(self):
        self.ask("a"); self.ask("b")
        self.assertEqual(self.me.post("/api/chat", json={"message": "c"}).status_code, 429)
        self.ask("a", who=self.person())


class WithClaude(Server):
    ai, limits = "claude", {"max_ai": 3}

    def test_answer_history_and_request(self):
        cid, answer, _ = self.ask("hi, account number 12345678")
        self.assertEqual(answer, "Hello there.")
        self.ask("more", cid)
        first, second = [r["body"] for r in fakes.Fake.requests]
        self.assertEqual([m["role"] for m in second["messages"]], ["user", "assistant", "user"])
        self.assertNotIn("12345678", json.dumps(second))
        self.assertEqual(first["system"], second["system"])
        self.assertIn("example.com/apply", first["system"])
        self.assertNotIn("secret note", first["system"])
        self.assertEqual((first["fallbacks"], first["output_config"]), ("default", {"effort": "low"}))

    def test_daily_limit_falls_back(self):
        for _ in range(3):
            self.ask("apply")
        self.assertIn("example.com/apply", self.ask("apply")[1])
        self.assertEqual(len(fakes.Fake.requests), 3)

    def test_bad_key_falls_back_and_tells_owner(self):
        fakes.Fake.status = 401
        _, answer, events = self.ask("apply")
        self.assertIn("example.com/apply", answer)
        self.assertNotIn("key", json.dumps(events).lower())
        self.assertIn("ANTHROPIC_API_KEY", self.me.get("/admin/api/status", auth=("ruben", "password1")).json()["last_error"])

    def test_refusal(self):
        fakes.Fake.stop = "refusal"
        self.assertTrue(self.ask("x")[1].startswith(brain.SORRY))

    def test_stop_saves_partial_and_unlocks(self):
        fakes.Fake.reply, fakes.Fake.delay = ["word "] * 40, 0.05
        with self.me.stream("POST", "/api/chat", json={"message": "long"}) as r:
            lines = r.iter_lines()
            cid = json.loads(next(lines))["conversation"]
            next(lines); next(lines)
            self.assertEqual(self.me.post("/api/chat", json={"message": "second"}).status_code, 409)
        time.sleep(0.5)
        saved = self.me.get(f"/api/conversations/{cid}").json()
        self.assertEqual(saved[-1]["role"], "assistant")
        self.assertLess(len(saved[-1]["text"]), 150)
        fakes.Fake.delay = 0
        self.ask("again", cid)


class WithOllama(Server):
    ai = "ollama"

    def test_answer(self):
        self.assertEqual(self.ask("hi")[1], "Hello there.")
        self.assertEqual(fakes.Fake.requests[0]["body"]["messages"][0]["role"], "system")

    def test_down(self):
        fakes.Fake.status = 404
        self.assertIn("example.com/apply", self.ask("apply")[1])


if __name__ == "__main__":
    unittest.main()
