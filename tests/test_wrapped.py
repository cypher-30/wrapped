"""Fixture tests. Run: python tests/test_wrapped.py (uses a temp home, never real history)."""
import datetime as dt
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "skills" / "wrapped")]
import collect as c  # noqa: E402
import demo  # noqa: E402
import render  # noqa: E402

NOW = dt.datetime(2026, 12, 2, 12)
EVENTS, WATCH = [], [False]
sys.addaudithook(lambda name, args: EVENTS.append((name, args)) if WATCH[0] else None)


def ms(*a):
    return int(dt.datetime(*a).timestamp() * 1000)


def utc(*a):
    return dt.datetime(*a).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def put(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


class Wrapped(unittest.TestCase):
    def setUp(self):
        self.h = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.h, True)
        put(self.h / ".claude/history.jsonl", [
            {"display": t, "timestamp": ms(*d), "sessionId": "s1", "project": "C:\\work\\SecretProj"} for t, d in (
                ("hello please", (2026, 11, 1, 23, 59)), ("/claude-api go", (2026, 11, 2, 0, 1)), ("/clear", (2026, 11, 2, 0, 2)),
                ("my password is hunter2", (2026, 11, 3, 9)), ("old one", (2025, 12, 31, 23, 59)))])
        msg = lambda out, tid: {"type": "assistant", "timestamp": utc(2026, 11, 1, 23, 59, 30), "sessionId": "s1", "message": {
            "id": "m1", "model": "claude-opus-5-5", "usage": {"input_tokens": 5, "output_tokens": out, "cache_read_input_tokens": 90},
            "content": [{"type": "tool_use", "id": tid, "name": "Bash"}]}}
        self.tr = self.h / ".claude/projects/p/s1.jsonl"
        put(self.tr, [msg(1, "t1"), msg(40, "t2"), msg(40, "t2")])
        put(self.h / ".claude/projects/p/resumed.jsonl", [msg(40, "t2")])  # resumed sessions repeat messages
        ev = lambda i, **x: {"id": i, "type": "user.message", "timestamp": utc(2026, 10, 5, 10), **x}
        put(self.h / ".copilot/session-state/g1/events.jsonl", [
            {"id": "e0", "type": "session.start", "timestamp": utc(2026, 10, 5, 9), "data": {"context": {"cwd": "C:\\work\\App"}}},
            ev("e1", data={"content": "typed"}), ev("e2", data={"content": "auto", "source": "autopilot"}),
            ev("e3", agentId="a", data={"content": "sub", "source": "agent-a"})])
        db = sqlite3.connect(self.h / ".copilot/session-store.db")
        db.executescript("""create table sessions(id,cwd); create table turns(session_id,turn_index,user_message,timestamp);
            create table assistant_usage_events(id,created_at,session_id,model,input_tokens,output_tokens,cache_read_tokens,
            cache_write_tokens,total_nano_aiu);""")
        db.execute("insert into assistant_usage_events values(1,?,'g1','claude-opus-5.5',100,7,80,15,2e9)", (utc(2026, 10, 5, 10),))
        db.execute("insert into turns values('g1',0,'typed',?),('g1',1,'auto pilot text here',?)", (utc(2026, 10, 5, 10),) * 2)
        db.commit()
        db.close()
        req = lambda i, t: {"requestId": i, "timestamp": ms(2026, 6, 9, 10), "message": {"text": t}, "modelId": "copilot/auto", "response": []}
        put(self.h / "AppData/Roaming/Code/User/workspaceStorage/w/chatSessions/v1.jsonl", [
            {"kind": 0, "v": {"sessionId": "v1", "requests": [req("r1", "a")]}},
            {"kind": 2, "k": ["requests"], "v": [req("r2", "undone")]},
            {"kind": 2, "k": ["requests"], "i": 1, "v": [req("r3", "b")]},
            {"kind": 1, "k": ["requests", 1, "result"], "v": {"metadata": {"resolvedModel": "gpt-5.3-codex"}}},
            {"kind": 1, "k": ["requests", 1, "completionTokens"], "v": 12}])
        put(self.h / ".copilot/jb/j1/partition-1.jsonl", [
            {"type": t, "timestamp": utc(2026, 9, 1, 8), "data": {"turnId": "x", "content": "hi", "renderedMessage": "hi"}}
            for t in ("user.message", "user.message_rendered")])

    def run_(self, p="2026"):
        return c.build(p, self.h, now=NOW)

    def test_counts(self):
        L, m = self.run_()
        self.assertEqual(m["bySrc"], {"claude": 3, "cli": 1, "vscode": 2, "jb": 1})  # /clear is not a prompt
        self.assertEqual(L.U["c:m1"][4:8], [5, 40, 90, 0])  # fullest copy of a streamed message, counted once
        self.assertEqual(sum(t[1] == "claude" for t in L.T.values()), 2)
        self.assertEqual([u for u in L.U.values() if u[1] == "cli"][0][4:], [5, 7, 80, 15, 2.0])
        self.assertEqual(L.U["v:r3"][3:6], ["GPT-5.3 Codex", 0, 12])
        self.assertNotIn("v:r2", L.P)
        self.assertEqual(m["models"][0]["name"], "Claude Opus 5.5")  # merged across both tools
        self.assertTrue(m["models"][0]["both"])
        self.assertIn("/claude-api", [x["name"] for x in m["commands"]])

    def test_local_midnight_and_periods(self):
        _, m = self.run_()
        self.assertEqual((m["heat"]["2026-11-01"], m["heat"]["2026-11-02"]), (1, 1))
        self.assertEqual(m["streak"]["n"], 3)
        self.assertEqual(self.run_("2025")[1]["prompts"], 1)
        self.assertEqual(self.run_("all")[1]["prompts"], 8)
        self.assertTrue(self.run_("week")[1]["empty"])
        with self.assertRaises(SystemExit):
            self.run_("banana")

    def test_ledger_survives_deletion_and_reruns(self):
        _, a = self.run_()
        _, b = self.run_()
        self.assertEqual(a, b)
        shutil.rmtree(self.h / ".claude/projects")
        shutil.rmtree(self.h / ".copilot")
        _, d = self.run_()
        for k in ("prompts", "tokens", "tools", "models", "sessions"):
            self.assertEqual(a[k], d[k])

    def test_privacy(self):
        _, m = self.run_()
        led = (self.h / ".claude/wrapped/ledger.json").read_text(encoding="utf-8")
        for t in ("hunter2", "hello please", "typed"):
            self.assertNotIn(t, led)
        self.assertNotIn("hunter2", json.dumps(m))
        self.assertNotIn("auto pilot", json.dumps(m))
        share = json.dumps(m["share"])
        for t in ("SecretProj", "App", "claude-api", "hello", "typed", "\\\\"):
            self.assertNotIn(t, share)
        self.assertEqual(set(m["share"]), {"label", "persona", "prompts", "days", "streak", "tools", "models", "tokens",
                                           "claude", "copilot", "hours"})
        for bad in ("mail me@x.com", "see C:\\Users\\x", "key sk-ant-abc123def456", "call 0712345678", "ring +1 555 010 9999", "ssh 192.168.10.20", "my token is x"):
            self.assertTrue(c.UNSAFE.search(bad), bad)
        for good in ("continue", "go", "make it look better"):
            self.assertFalse(c.UNSAFE.search(good), good)

    def test_private_model_names_stay_off_the_card(self):
        for good in ("Claude Opus 5.5", "GPT-5.3 Codex", "Gemini 3 Pro"):
            self.assertTrue(c.PUBLIC_MODEL.match(good), good)
        for bad in ("Acme Internal 7B", "Claude Opus 5 Acme", "GPT-5 Acme"):
            self.assertFalse(c.PUBLIC_MODEL.match(bad), bad)

    def test_only_touches_what_it_says(self):
        """Watch every file open, process, connection and database while a full run happens."""
        for secret in (".copilot/data.db", ".claude/.credentials.json", ".claude.json", ".copilot/config.json"):
            (self.h / secret).write_text("SECRET", encoding="utf-8")
        EVENTS.clear()
        WATCH[0] = True
        try:
            _, m = self.run_()
            render.page(m)
        finally:
            WATCH[0] = False
        names = {n for n, _ in EVENTS}
        self.assertTrue({"open", "sqlite3.connect"} <= names)  # the watch itself works
        self.assertFalse([n for n in names if n.startswith(("socket.", "subprocess.", "os.system", "os.exec", "os.posix_spawn", "urllib.", "http."))])
        tmp, led = os.path.realpath(tempfile.gettempdir()), str(self.h / ".claude" / "wrapped")
        home = os.path.realpath(self.h)
        allowed = [os.path.join(home, *x.split("/")) for x in (
            ".claude/history.jsonl", ".claude/projects", ".claude/stats-cache.json", ".claude/wrapped", ".copilot/session-state",
            ".copilot/session-store.db", ".copilot/jb", "AppData/Roaming/Code/User/workspaceStorage")]
        for n, a in EVENTS:
            if n == "open" and isinstance(a[0], (str, bytes, os.PathLike)):
                path = os.path.realpath(os.fsdecode(a[0]))
                if path.startswith(home):  # every file opened in the home folder must be one the README lists
                    self.assertTrue(any(path == x or path.startswith(x + os.sep) or path == x + "-wal" for x in allowed), path)
                for secret in ("data.db", ".credentials.json", ".claude.json", "config.json"):
                    self.assertNotEqual(os.path.basename(path), secret)
                if (a[2] or 0) & (os.O_WRONLY | os.O_RDWR | os.O_CREAT):  # writes: only the ledger and its own temp copy
                    ok = path.startswith(os.path.realpath(led)) or (path.startswith(tmp) and "wrapped-" in path and not path.startswith(home))
                    self.assertTrue(ok, path)
            if n == "sqlite3.connect":
                self.assertFalse(os.path.realpath(os.fsdecode(a[0])).startswith(home), "opened the live database")
        if os.name != "nt":
            self.assertEqual((self.h / ".claude/wrapped/ledger.json").stat().st_mode & 0o077, 0)

    def test_page_is_sealed(self):
        _, m = self.run_()
        m["projects"] = [{"name": "</script><img src=x onerror=alert(1)>", "n": 1}]
        html = render.page(m)
        self.assertNotIn("</script><img", html)
        self.assertIn("default-src 'none'", html)
        code = html.split("base64,")[0] + html.split(") format(")[1]
        self.assertEqual([u for u in __import__("re").findall(r"https?://[^\s'\"]+", code) if u != "http://www.w3.org/2000/svg"], [])

    def test_every_system_finds_vscode(self):
        src = self.h / "AppData/Roaming/Code"
        for where in ("Library/Application Support/Code", ".config/Code", ".config/Code - Insiders"):
            (self.h / where).parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(self.h / where))
            src = self.h / where
            shutil.rmtree(self.h / ".claude/wrapped", True)
            self.assertEqual(self.run_()[1]["bySrc"]["vscode"], 2, where)

    def test_strange_and_damaged_files(self):
        put(self.h / ".claude/projects/p/odd.jsonl", [{"type": "assistant", "message": "not a dict"}])
        (self.h / ".claude/projects/p/bad.jsonl").write_bytes(b'\xff\xfe{"assistant"\n{"half')
        put(self.h / ".copilot/session-state/g2/events.jsonl", [{"type": "user.message", "data": {"content": "no id"}}])
        (self.h / ".copilot/session-store.db").write_bytes(b"not a database")
        _, m = self.run_()
        self.assertEqual(m["prompts"], 7)
        self.assertTrue(any("2 history files" in x for x in m["coverage"]["missing"]), m["coverage"]["missing"])
        led = self.h / ".claude/wrapped/ledger.json"
        led.write_text("{broken", encoding="utf-8")
        with self.assertRaises(SystemExit):
            self.run_()
        self.assertEqual(led.read_text(encoding="utf-8"), "{broken")  # never overwritten

    def test_one_tool_or_none(self):
        shutil.rmtree(self.h / ".copilot")
        shutil.rmtree(self.h / "AppData")
        self.assertEqual(self.run_()[1]["bySrc"], {"claude": 3})
        self.assertTrue(c.build("year", tempfile.mkdtemp(dir=self.h), now=NOW)[1]["empty"])

    def test_names_and_times(self):
        for raw, name in (("us.anthropic.claude-sonnet-4-20250514-v1:0", "Claude Sonnet 4"), ("claude-opus-4-5@20251101", "Claude Opus 4.5"),
                          ("claude-3-5-sonnet-20241022", "Claude Sonnet 3.5"), ("claude-opus-5.5", "Claude Opus 5.5"),
                          ("copilot/gpt-5.3-codex", "GPT-5.3 Codex")):
            self.assertEqual(c.model_name(raw), name)
        self.assertEqual(c.iso("2026-01-01T00:00:00.1234567Z"), c.iso("2026-01-01T00:00:00Z"))
        for home, path in (("/home/ana", "file:///home/ana"), ("C:\\Users\\Ana", "file:///c:/Users/Ana"), ("/Users/ana", "/Users/ana/")):
            self.assertEqual(c.project_of(path, home), "Home folder")  # otherwise the user name would show as a project

    def test_old_summary_is_not_squeezed_into_a_later_period(self):
        (self.h / ".claude/stats-cache.json").write_text(json.dumps({"lastComputedDate": "2026-02-01", "modelUsage": {
            "claude-opus-4-5": {"outputTokens": 999}}, "dailyActivity": [{"date": "2025-12-30", "toolCallCount": 1}]}), encoding="utf-8")
        has = lambda p: "Claude Opus 4.5" in [m["name"] for m in self.run_(p)[1]["models"]]
        self.assertFalse(has("2026"))
        self.assertTrue(has("all"))

    def test_demo_history(self):
        h = self.h / "demo"
        demo.write(h, NOW)
        m = c.build("2026", h, now=NOW)[1]
        self.assertGreater(m["prompts"], 500)
        self.assertEqual(len(m["models"]), 3)


if __name__ == "__main__":
    unittest.main()
