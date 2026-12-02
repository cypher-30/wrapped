#!/usr/bin/env python
"""Read local Claude Code + GitHub Copilot history and compute Wrapped metrics.

Standard library only. Read-only towards every source. Numbers are kept in a ledger
(~/.claude/wrapped/ledger.json, readable by you only) so stats survive the tools deleting their own logs.

    python -I collect.py [year|month|week|all|YYYY] [--check] [--home DIR]

Ledger tables, all keyed by a stable id so re-reading a file never double counts:
  P prompts  [ts, source, session, project, words, command, please, thanks]
  U replies  [ts, source, session, model, fresh_in, out, cache_read, cache_write, credits]
  T tools    [ts, source, session, tool]
No prompt text is ever written to the ledger.
"""
import argparse
import contextlib
import datetime as dt
import glob
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import unquote

VERSION = 1
SOURCES = {"claude": "Claude Code", "cli": "Copilot CLI", "vscode": "Copilot in VS Code", "jb": "Copilot in JetBrains"}
# Slash commands that only drive the interface; they are commands, not prompts.
UI_COMMANDS = set("""clear model compact resume exit quit usage cost config status login logout effort fast
plugin plugins mcp help context rewind theme permissions hooks agents memory doctor vim add-dir rename color
export copy stats statusline terminal-setup reload-plugins upgrade release-notes tasks bashes skills ide
remote-control rc feedback bug advisor keybindings privacy-settings extra-usage mobile desktop chrome""".split())


# ---------- helpers ----------
def places(home=None):
    """Where each tool keeps its history on Windows, macOS and Linux. Folders that do not exist are ignored."""
    env = os.environ if home is None else {}  # an explicit home must never pick up the real one
    home = Path(home or Path.home())
    config = [Path(env.get("APPDATA") or home / "AppData" / "Roaming"), home / "Library" / "Application Support",
              Path(env.get("XDG_CONFIG_HOME") or home / ".config")]
    return SimpleNamespace(
        home=home, claude=Path(env.get("CLAUDE_CONFIG_DIR") or home / ".claude"),
        copilot=Path(env.get("COPILOT_HOME") or home / ".copilot"),
        vscode=[c / app / "User" for c in config for app in ("Code", "Code - Insiders")])


@contextlib.contextmanager
def temp_dir(parent=None):
    """TemporaryDirectory that tolerates files a browser or virus scanner still holds (works on Python 3.9)."""
    d = tempfile.mkdtemp(prefix="wrapped-", dir=parent)
    try:
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)


def iso(s):
    """ISO string -> epoch seconds. A naive string is UTC (SQLite datetime('now'))."""
    if isinstance(s, (int, float)):
        return int(s / 1000) if s > 1e11 else int(s)
    try:
        # Python before 3.11 only accepts fractions of exactly 3 or 6 digits
        s = re.sub(r"\.(\d+)", lambda m: "." + m[1][:6].ljust(6, "0"), str(s))
        d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return 0
    return int((d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)).timestamp())


def jsonl(path, must=()):
    """Yield parsed lines; `must` is a cheap substring pre-filter for huge logs."""
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if must and not any(m in line for m in must):
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue  # a half-written last line in a live session
            if isinstance(d, dict):
                yield d


def text_stats(t):
    t = t or ""
    low = t.lower()
    return [len(t.split()), len(re.findall(r"\b(?:please|pls|plz)\b", low)),
            len(re.findall(r"\b(?:thanks|thank you|thx)\b", low))]


def command_of(t):
    m = re.match(r"/([A-Za-z][\w-]*(?::[\w-]+)?)(?=\s|$)", t or "")
    return m.group(1).lower() if m else ""


def project_of(path, home):
    if not path:
        return ""
    norm = lambda x: re.sub(r"^file:/*", "/", str(x).replace("\\", "/")).strip("/")
    p = norm(path)
    if p.lower() == norm(home).lower():  # otherwise the folder name is the person's user name
        return "Home folder"
    return p.split("/")[-1]


def model_name(m):
    """Same model, same name, whichever tool it was used from."""
    m = (m or "").lower().split("/")[-1]
    m = re.sub(r"\[.*?\]$", "", m)
    m = re.sub(r"^.*?(?=claude-)", "", m)  # Bedrock: us.anthropic.claude-...
    m = re.sub(r"[-@]20\d{6}.*$", "", m)
    if m in ("", "auto", "none"):
        return "Auto (not recorded)"
    c = re.match(r"claude-(opus|sonnet|haiku|fable)-(\d+)(?:[.-](\d{1,2})(?!\d))?", m)
    if c:
        return f"Claude {c[1].title()} {c[2]}" + (f".{c[3]}" if c[3] else "")
    c = re.match(r"claude-(\d+)(?:[.-](\d+))?-(opus|sonnet|haiku)", m)
    if c:
        return f"Claude {c[3].title()} {c[1]}" + (f".{c[2]}" if c[2] else "")
    if m.startswith("gpt-"):
        ver, *rest = m[4:].split("-")
        return " ".join([f"GPT-{ver}"] + [r.title() for r in rest])
    return m.replace("-", " ").title()


def tool_group(t):
    t = (t or "").lower()
    if t.startswith("mcp__") or re.search(r"browser|playwright|click_element|mcp-server", t):
        return "Connected apps"
    for name, pat in (
        ("Planning", r"todo|task_complete|^task(create|update|list|get)|plan|report_intent|skill|toolsearch|ask_?user|advisor"),
        ("Agents", r"^agent$|^task$|subagent|_agent|sendmessage"),
        ("Web", r"web|fetch|url"),
        ("Search", r"^rg$|grep|glob|search|find|list_dir|listdir|file_search|usages"),
        ("Edit", r"edit|write(?!_)|create|replace|patch|insert"),
        ("Shell", r"shell|bash|terminal|command|monitor"),
        ("Read", r"read|view|get_?errors|get_file|open"),
    ):
        if re.search(pat, t):
            return name
    return "Other"


# ---------- ledger ----------
class Ledger:
    def __init__(self, path):
        self.path = Path(path)
        self.d = {"version": VERSION, "files": {}, "P": {}, "U": {}, "T": {}, "june": {}}
        if self.path.exists():
            try:
                old = json.loads(self.path.read_text(encoding="utf-8"))
            except ValueError:
                raise SystemExit(f"The saved history at {self.path} is damaged. Nothing was changed. "
                                 "Restore it from a backup, or rename it to start again.") from None
            if old.get("version") == VERSION:
                self.d = old
            else:
                shutil.copy2(self.path, self.path.with_suffix(f".v{old.get('version')}.json"))
        self.P, self.U, self.T = self.d["P"], self.d["U"], self.d["T"]
        self.skipped = 0

    @contextlib.contextmanager
    def guard(self):
        """One unreadable or unfamiliar file must not stop the whole run."""
        try:
            yield
        except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError):
            self.skipped += 1

    def changed(self, path):
        st = os.stat(path)
        sig = [st.st_size, st.st_mtime_ns]
        if self.d["files"].get(str(path)) == sig:
            return None
        return sig

    def done(self, path, sig):
        self.d["files"][str(path)] = sig

    def prompt(self, key, ts, src, sid, project, text):
        if ts and key not in self.P:
            w, pl, th = text_stats(text)
            self.P[key] = [ts, src, sid, project, w, command_of(text) if src == "claude" else "", pl, th]

    def reply(self, key, ts, src, sid, model, fi=0, out=0, cr=0, cw=0, credits=0):
        old = self.U.get(key)
        # Streaming writes one message many times; keep the most complete copy.
        if ts and (not old or (out or 0) > old[5] or (credits or 0) > old[8]):
            self.U[key] = [ts, src, sid, model_name(model) if model is not None else "",
                           max(fi or 0, 0), out or 0, cr or 0, cw or 0, round(credits or 0, 4)]

    def tool(self, key, ts, src, sid, name):
        if ts and key not in self.T:
            self.T[key] = [ts, src, sid, name or "?"]

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.unlink(missing_ok=True)
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as fh:  # owner only
            fh.write(json.dumps(self.d, separators=(",", ":")))
        os.replace(tmp, self.path)


# ---------- readers ----------
def read_claude_prompts(L, home, h):
    if h.exists() and (sig := L.changed(h)):
        for d in jsonl(h):
            t, sid = d.get("display") or "", d.get("sessionId") or "?"
            ts = d.get("timestamp") or 0
            L.prompt(f"c:{sid[:13]}:{ts}:{len(t)}", iso(ts), "claude", sid, project_of(d.get("project"), home), t)
        L.done(h, sig)


def read_claude_summary(L, sc):
    # Old totals cover days whose transcripts Claude has already deleted. They are only
    # usable if no transcript overlaps, because the per-model figures are one lump sum.
    if sc.exists() and (sig := L.changed(sc)):
        s = json.loads(sc.read_text(encoding="utf-8"))
        end = iso(str(s.get("lastComputedDate")) + "T12:00:00")
        first = min((u[0] for k, u in L.U.items() if u[1] == "claude" and not k.startswith("sc:")), default=1 << 40)
        if end and end < first:
            for k in [k for k in L.U if k.startswith("sc:")]:
                del L.U[k]
            for m, u in (s.get("modelUsage") or {}).items():
                L.reply("sc:" + m, end, "claude", "", m, u.get("inputTokens"), u.get("outputTokens"),
                        u.get("cacheReadInputTokens"), u.get("cacheCreationInputTokens"))
            L.d["june"] = {a["date"]: a.get("toolCallCount", 0) for a in s.get("dailyActivity") or []}
        L.done(sc, sig)


def read_claude(L, W):
    home, base = W.home, W.claude
    with L.guard():
        read_claude_prompts(L, home, base / "history.jsonl")
    for f in glob.glob(str(base / "projects" / "**" / "*.jsonl"), recursive=True):
        with L.guard():
            if not (sig := L.changed(f)):
                continue
            for d in jsonl(f, ('"assistant"',)):
                if d.get("type") != "assistant":
                    continue
                m = d.get("message") or {}
                if m.get("model") == "<synthetic>" or not m.get("id"):
                    continue
                ts, sid, u = iso(d.get("timestamp")), d.get("sessionId") or "?", m.get("usage") or {}
                L.reply("c:" + m["id"], ts, "claude", sid, m.get("model"), u.get("input_tokens"), u.get("output_tokens"),
                        u.get("cache_read_input_tokens"), u.get("cache_creation_input_tokens"))
                for b in m.get("content") or []:
                    if isinstance(b, dict) and b.get("type") in ("tool_use", "server_tool_use") and b.get("id"):
                        L.tool("c:" + b["id"], ts, "claude", sid, b.get("name"))
            L.done(f, sig)
    with L.guard():
        read_claude_summary(L, base / "stats-cache.json")


def copy_db(src, tmp):
    """Copy db + WAL and open the copy. Never open a live database, even read-only."""
    for ext in ("", "-wal"):
        if os.path.exists(str(src) + ext):
            shutil.copyfile(str(src) + ext, os.path.join(tmp, src.name + ext))
    return sqlite3.connect(os.path.join(tmp, src.name))


def read_copilot_cli(L, W, notes, texts):
    home, base = W.home, W.copilot
    must = ('"session.start"', '"user.message"', '"tool.execution_start"', '"session.resume"')
    for f in glob.glob(str(base / "session-state" / "*" / "events.jsonl")):
        with L.guard():
            if not (sig := L.changed(f)):
                continue
            sid, proj = Path(f).parent.name, ""
            for d in jsonl(f, must):
                t, x, ts = d.get("type"), d.get("data") or {}, iso(d.get("timestamp"))
                if t in ("session.start", "session.resume"):
                    proj = project_of((x.get("context") or {}).get("cwd"), home) or proj
                elif t == "user.message":
                    # agentId / other sources are sub-agent and autopilot traffic, not typed by a person
                    if not d.get("agentId") and x.get("source") in (None, "", "user"):
                        L.prompt("g:" + d["id"], ts, "cli", sid, proj, x.get("content"))
                elif t == "tool.execution_start":
                    L.tool("g:" + str(x.get("toolCallId")), ts, "cli", sid, x.get("toolName"))
            L.done(f, sig)

    db = base / "session-store.db"  # (data.db is never opened: it holds account tokens)
    if not db.exists():
        return
    with temp_dir() as tmp:
        try:
            c = copy_db(db, tmp)
            try:
                for r in c.execute("""select id, created_at, session_id, model, input_tokens, output_tokens,
                        cache_read_tokens, cache_write_tokens, total_nano_aiu from assistant_usage_events"""):
                    i, at, sid, model, inp, out, cr, cw, aiu = r
                    inp, cr, cw = inp or 0, cr or 0, cw or 0  # here input already includes the cached part
                    L.reply(f"g:{i}:{at}", iso(at), "cli", sid, model, inp - cr - cw, out, cr, cw, (aiu or 0) / 1e9)
                cwd = dict(c.execute("select id, cwd from sessions"))
                have = {p[2] for k, p in L.P.items() if p[1] == "cli" and not k.startswith("gt:")}
                typed = {(p[2], p[4]) for p in L.P.values() if p[1] == "cli"}
                for sid, n, msg, at in c.execute("select session_id, turn_index, user_message, timestamp from turns"):
                    # this table also holds autopilot turns; only quote ones matching a typed prompt
                    if msg and (sid not in have or (sid, len(msg.split())) in typed):
                        texts.append((iso(at), msg))
                    if sid not in have and msg:
                        L.prompt(f"gt:{sid}:{n}", iso(at), "cli", sid, project_of(cwd.get(sid), home), msg)
            finally:
                c.close()
        except (sqlite3.Error, OSError) as e:
            notes.append(f"Copilot CLI database could not be read this time ({type(e).__name__}); saved totals were used.")


def replay(path):
    """Rebuild a VS Code chat session from its change log (0 initial, 1 set, 2 append, 3 delete)."""
    state = {}
    for d in jsonl(path):
        kind, key, v = d.get("kind"), d.get("k") or [], d.get("v")
        if kind == 0:
            state = v or {}
            continue
        if not key:
            continue
        try:
            node = state
            for part in key[:-1]:
                node = node[part]
            last = key[-1]
            if kind == 1:
                if isinstance(node, list) and last == len(node):
                    node.append(v)
                else:
                    node[last] = v
            elif kind == 2:
                if isinstance(node, dict):
                    arr = node.setdefault(last, [])
                else:
                    arr = node[last]
                if d.get("i") is not None:
                    del arr[d["i"]:]
                arr.extend(v or [])
            elif kind == 3:
                del node[last]
        except (KeyError, IndexError, TypeError):
            continue
    return state


def read_vscode(L, W):
    home = W.home
    for user in W.vscode:
        files = glob.glob(str(user / "workspaceStorage" / "*" / "chatSessions" / "*.json*"))
        files += glob.glob(str(user / "globalStorage" / "emptyWindowChatSessions" / "*.json*"))
        for f in files:
            with L.guard():
                if not (sig := L.changed(f)):
                    continue
                s = replay(f) if f.endswith(".jsonl") else json.loads(Path(f).read_text(encoding="utf-8"))
                proj, ws = "", Path(f).parent.parent / "workspace.json"
                if ws.exists():
                    w = json.loads(ws.read_text(encoding="utf-8"))
                    proj = project_of(unquote(w.get("folder") or ""), home)
                sid = s.get("sessionId") or Path(f).stem
                for r in s.get("requests") or []:
                    if not isinstance(r, dict) or not r.get("requestId"):
                        continue
                    # setup.agent is the sign-in prompt; copilotcli is logged by the CLI itself
                    if (r.get("agent") or {}).get("id") in ("setup.agent", "copilotcli") or r.get("isSystemInitiated"):
                        continue
                    rid, ts = r["requestId"], iso(r.get("timestamp") or 0)
                    msg = r.get("message")
                    L.prompt("v:" + rid, ts, "vscode", sid, proj, msg.get("text") if isinstance(msg, dict) else msg)
                    meta = ((r.get("result") or {}).get("metadata")) or {}
                    L.reply("v:" + rid, ts, "vscode", sid, meta.get("resolvedModel") or r.get("modelId") or "auto",
                            r.get("promptTokens"), r.get("completionTokens"), 0, 0, r.get("copilotCredits"))
                    for n, part in enumerate(r.get("response") or []):
                        if isinstance(part, dict) and part.get("kind") == "toolInvocationSerialized":
                            L.tool(f"v:{part.get('toolCallId') or rid + str(n)}", ts, "vscode", sid, part.get("toolId"))
                L.done(f, sig)


def read_jetbrains(L, W):
    for f in glob.glob(str(W.copilot / "jb" / "*" / "*.jsonl")):
        with L.guard():
            if not (sig := L.changed(f)):
                continue
            sid = Path(f).parent.name
            for d in jsonl(f):
                t, x, ts = d.get("type"), d.get("data") or {}, iso(d.get("timestamp"))
                if t in ("user.message", "user.message_rendered") and x.get("turnId"):
                    body = x.get("content") if t == "user.message" else x.get("renderedMessage")
                    L.prompt("j:" + x["turnId"], ts, "jb", sid, "", body if isinstance(body, str) else "")
                elif t == "assistant.message":
                    L.reply("j:" + str(x.get("messageId")) + ":" + str(x.get("iterationNumber")), ts, "jb", sid, None)
                elif t == "tool.execution_start":
                    L.tool("j:" + str(x.get("toolCallId")), ts, "jb", sid, x.get("toolName"))
            L.done(f, sig)


# ---------- periods ----------
def period(arg, now=None):
    now = now or dt.datetime.now()
    day = dt.datetime.combine(now.date(), dt.time())
    a = (arg or "year").lower().strip()
    if a == "year":
        a = str(now.year)
    if a == "week":
        return day - dt.timedelta(days=6), now, "Last 7 days", "week"
    if a == "month":
        return day - dt.timedelta(days=29), now, "Last 30 days", "month"
    if a == "all":
        return dt.datetime(2000, 1, 1), now, "All time", "all"
    if re.fullmatch(r"20\d\d", a):
        y = int(a)
        return dt.datetime(y, 1, 1), min(dt.datetime(y + 1, 1, 1) - dt.timedelta(seconds=1), now), a, a
    raise SystemExit(f"Unknown period '{arg}'. Use: year, month, week, all, or a year such as 2026.")


# ---------- metrics ----------
def streak(days):
    best, run, prev, end = 0, 0, None, None
    for d in sorted(days):
        run = run + 1 if prev and (d - prev).days == 1 else 1
        if run > best:
            best, end = run, d
        prev = d
    return best, end


UNSAFE = re.compile(r"""@|https?:|www\.|[A-Za-z]:[\\/]|[\\/]\w+[\\/]|\\|~/|\[(?:Pasted|Image)|
    \b(?:password|passwd|pwd|token|secret|api.?key|pin|otp|login|credentials?|passphrase|bearer|cvv|ssn)\b|\d{6,}|\d[\d\s.-]{6,}\d|\S{25,}|
    (?=\S*\d)(?=\S*[A-Za-z])\S{12,}""", re.I | re.X)


# A private or company model name must not end up on the image people post.
PUBLIC_MODEL = re.compile(r"(Claude (Opus|Sonnet|Haiku|Fable) [\d.]+|GPT-[\w.]+( (Codex|Mini|Nano|Max|Pro|Turbo|Preview|Chat))*|"
                          r"O\d( (Mini|Pro|Preview))?|Gemini [\d.]+( (Pro|Flash|Lite|Preview))*|Grok [\w. ]{1,16})$")


def words_slide(texts):
    """Quotes for the private story. Anything that resembles a secret, address or path is dropped."""
    clean = []
    for t in texts:
        t = " ".join(t.split())
        if t and not t.startswith(("/", "!", "<", "#")) and not UNSAFE.search(t):
            clean.append(t)
    short = [t for t in clean if len(t) <= 60 and re.search(r"[a-zA-Z]{2}", t)]
    rep = Counter(t.lower().strip(" .!?") for t in short)
    grams = Counter()
    for t in {t.lower() for t in clean if len(t) < 1500}:
        seen = set()
        for clause in re.split(r"[.!?,;:()\n]+", t):
            w = re.findall(r"[a-z']+", clause)
            for n in (4, 5, 6):
                seen |= {" ".join(w[i:i + n]) for i in range(len(w) - n + 1)}
        grams.update(seen)
    phrase = max(grams.items(), key=lambda g: (g[1] * (len(g[0].split()) - 2.5), g[0]), default=None)
    top = rep.most_common(1)
    shortest = min(short, key=lambda t: (len(t), t), default=None)
    return {
        "shortest": shortest,
        "repeated": {"text": top[0][0], "n": top[0][1]} if top and top[0][1] > 1 else None,
        "phrase": {"text": phrase[0], "n": phrase[1]} if phrase and phrase[1] > 2 else None,
    }


def persona(hours, groups):
    total = sum(hours) or 1
    blocks = {"Night": [22, 23, 0, 1, 2, 3, 4], "Dawn": list(range(5, 12)),
              "Daylight": list(range(12, 18)), "Evening": list(range(18, 22))}
    # rate per hour, so a longer block does not win just by being longer
    when = max(blocks, key=lambda b: sum(hours[h] for h in blocks[b]) / len(blocks[b]))
    share = round(100 * sum(hours[h] for h in blocks[when]) / total)
    base = {"Shell": .36, "Read": .24, "Edit": .18, "Search": .12, "Web": .06, "Agents": .02, "Connected apps": .06}
    n = sum(groups.values()) or 1
    style = max(base, key=lambda g: (groups.get(g, 0) / n) / base[g] if groups.get(g, 0) / n > .04 else 0)
    names = {"Shell": ("Commander", "You let the terminal do the talking."),
             "Read": ("Investigator", "You read everything before touching anything."),
             "Edit": ("Builder", "You came to change files, and you did."),
             "Search": ("Detective", "If it is in there, you will find it."),
             "Web": ("Scout", "You send your agents out to look things up."),
             "Agents": ("Director", "Why do one thing when a team can do five?"),
             "Connected apps": ("Conductor", "Your agents work well beyond the code editor.")}
    noun, line = names[style] if groups else ("Thinker", "You came for the conversation.")
    return {"name": f"{when} {noun}", "line": line, "when": when, "share": share, "style": style if groups else ""}


def metrics(L, texts, arg, now=None):
    start, end, label, slug = period(arg, now)
    a, b = int(start.timestamp()), int(end.timestamp())
    loc = dt.datetime.fromtimestamp
    P = [p for p in L.P.values() if a <= p[0] <= b]
    U = {k: u for k, u in L.U.items() if a <= u[0] <= b}
    if L.d["june"] and min(L.d["june"]) < start.date().isoformat():
        # the old summary is one lump sum; if it began before this period it cannot be split, so leave it out
        U = {k: u for k, u in U.items() if not k.startswith("sc:")}
    T = [t for t in L.T.values() if a <= t[0] <= b]
    prompts = [p for p in P if p[5] not in UI_COMMANDS]
    june = {d: n for d, n in L.d["june"].items() if start.date().isoformat() <= d <= end.date().isoformat()}
    if not prompts:
        return {"label": label, "slug": slug, "empty": True}

    live = [u for k, u in U.items() if not k.startswith("sc:")]
    days, hours, week = Counter(), [0] * 24, [0] * 7
    by_src, months, sess_p = Counter(), defaultdict(Counter), Counter()
    for p in prompts:
        d = loc(p[0])
        days[d.date()] += 1
        hours[d.hour] += 1
        week[d.weekday()] += 1
        by_src[p[1]] += 1
        months[d.strftime("%Y-%m")][p[1]] += 1
        sess_p[(p[1], p[2])] += 1

    # Active time: gaps of up to 10 minutes between events in a session count as working.
    marks = defaultdict(list)
    for r in prompts + live + T:
        marks[(r[1], r[2])].append(r[0])
    active, span_start = {}, {}
    for s, ts in marks.items():
        ts.sort()
        active[s] = sum(y - x for x, y in zip(ts, ts[1:]) if y - x <= 600)
        span_start[s] = ts[0]
    src_active = Counter()
    for s, n in active.items():
        src_active[s[0]] += n
    long_s = max(active, key=active.get)
    sess_proj = {(p[1], p[2]): p[3] for p in prompts if p[3]}

    models = defaultdict(lambda: {"out": 0, "replies": 0, "src": Counter()})
    tok = Counter()
    src_stats = {s: Counter() for s in SOURCES}
    for k, u in U.items():
        for n, v in zip(("in", "out", "cr", "cw"), u[4:8]):
            tok[n] += v
        src_stats[u[1]]["out"] += u[5]
        src_stats[u[1]]["credits"] += u[8]
        if not k.startswith("sc:"):
            src_stats[u[1]]["replies"] += 1
        if u[3]:
            m = models[u[3]]
            m["out"] += u[5]
            m["src"][u[1]] += u[5]
            m["replies"] += not k.startswith("sc:")
    ranked = sorted(models.items(), key=lambda m: (-m[1]["out"], -m[1]["replies"]))
    out_total = sum(m["out"] for _, m in ranked) or 1
    named = [m for m in ranked if not m[0].startswith("Auto")] or ranked

    groups, tools = Counter(), Counter()
    for t in T:
        groups[tool_group(t[3])] += 1
        tools[t[3]] += 1
        src_stats[t[1]]["tools"] += 1
    src_stats["claude"]["tools"] += sum(june.values())
    n_tools = len(T) + sum(june.values())

    projects, pname = Counter(), {}
    for p in prompts:
        if p[3] and p[3] != "Home folder":
            projects[p[3].lower()] += 1
            pname.setdefault(p[3].lower(), p[3])
    commands = Counter(p[5] for p in P if p[5])

    best, best_end = streak(days)
    top_day = max(days, key=lambda d: (days[d], d))
    first = min(days)
    span_from = max(start.date(), first)
    src_of = lambda s: "claude" if s == "claude" else "copilot"
    duo = {g: Counter() for g in ("claude", "copilot")}
    duo_days = defaultdict(set)
    for s, c in src_stats.items():
        duo[src_of(s)].update(c)
        duo[src_of(s)]["prompts"] += by_src[s]
        duo[src_of(s)]["active"] += src_active[s]
    for p in prompts:
        duo_days[src_of(p[1])].add(loc(p[0]).date())
    for (s, _sid) in sess_p:
        duo[src_of(s)]["sessions"] += 1
    for g in duo:
        duo[g]["days"] = len(duo_days[g])

    mlist = []
    if months:
        y, m = map(int, min(months).split("-"))
        while f"{y}-{m:02d}" <= max(months):
            key = f"{y}-{m:02d}"
            mlist.append({"m": key, **{s: months[key][s] for s in SOURCES}})
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)

    who = persona(hours, groups)
    night = sum(hours[h] for h in (0, 1, 2, 3, 4))
    words = sum(p[4] for p in prompts)
    please, thanks = sum(p[6] for p in prompts), sum(p[7] for p in prompts)
    weekend = week[5] + week[6]
    cache_base = tok["in"] + tok["cr"] + tok["cw"]
    ach = [(c, t, d) for c, t, d in (
        (best >= 7, "On a roll", f"{best} days in a row"),
        (days[top_day] >= 75, "All in", f"{days[top_day]} prompts in one day"),
        (active[long_s] >= 4 * 3600, "Marathon", f"{active[long_s] / 3600:.1f} active hours in one session"),
        (n_tools >= 10000, "Heavy machinery", f"{n_tools:,} tool calls"),
        (len(named) >= 8, "Model collector", f"{len(named)} different models"),
        (duo["claude"]["prompts"] >= 50 and duo["copilot"]["prompts"] >= 50, "Bilingual", "Fluent in Claude and Copilot"),
        (len(commands) >= 10, "Slash master", f"{len(commands)} different slash commands"),
        (night >= 100, "After hours", f"{night:,} prompts between midnight and 5 AM"),
        (weekend / len(prompts) >= .3, "Weekender", f"{round(100 * weekend / len(prompts))}% of prompts on weekends"),
        (please >= 50, "Good manners", f"Said please {please:,} times"),
        (len(projects) >= 15, "Many hats", f"{len(projects)} different projects"),
        (cache_base and tok["cr"] / cache_base >= .9, "Recycler", f"{100 * tok['cr'] / max(cache_base, 1):.0f}% of input came from cache"),
    ) if c]

    # Coverage, stated from the data rather than assumed
    c_prompt = {loc(p[0]).strftime("%Y-%m") for p in prompts if p[1] == "claude"}
    c_reply = Counter(loc(u[0]).strftime("%Y-%m") for u in live if u[1] == "claude")
    c_all = Counter(loc(p[0]).strftime("%Y-%m") for p in prompts if p[1] == "claude")
    lump = {loc(u[0]).strftime("%Y-%m") for k, u in U.items() if k.startswith("sc:")}
    # a healthy month has several replies per prompt; far fewer means transcripts are missing
    thin = sorted(m for m in c_prompt if m not in lump and c_reply[m] < 2 * c_all[m])
    join = lambda x: x[0] if len(x) == 1 else ", ".join(x[:-1]) + " and " + x[-1]
    mon = lambda m: dt.datetime.strptime(m, "%Y-%m").strftime("%B" if label.isdigit() else "%B %Y")
    miss = []
    if thin:
        miss.append("Claude had already deleted most or all detailed logs for " + join(list(map(mon, thin)))
                    + ". Prompts are counted; replies, tokens, models and tools are too low.")
    if lump:
        miss.append("In " + join(list(map(mon, sorted(lump)))) + ", Claude kept only a partial summary of tokens and tool calls.")
    if by_src["jb"]:
        miss.append("JetBrains chats do not record the model or tokens.")
    if by_src["vscode"]:
        miss.append("VS Code logs one reply per request, so its reply count is low.")
    if any(by_src[s] for s in ("cli", "vscode", "jb")):
        miss.append("Copilot's inline code suggestions are not saved on this computer, so they are not counted.")
    seen = []
    for s in SOURCES:
        ts = [p[0] for p in prompts if p[1] == s]
        if ts:
            f = lambda t: f"{loc(t).day} {loc(t):%b}" + ("" if label.isdigit() else f" {loc(t):%Y}")
            seen.append({"src": s, "name": SOURCES[s], "n": len(ts), "from": f(min(ts)), "to": f(max(ts))})

    nice = lambda d: f"{d.day} {d:%B}"
    wd = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    quotes = words_slide([t for ts, t in texts if a <= ts <= b])
    top = [{"name": n, "out": m["out"], "pct": round(100 * m["out"] / out_total, 1), "replies": m["replies"],
            "both": len({src_of(s) for s in m["src"]}) > 1} for n, m in named[:5]]
    return {
        "label": label, "slug": slug, "empty": False,
        "prompts": len(prompts), "sessions": len(sess_p), "days": len(days), "words": words,
        "spanDays": (end.date() - span_from).days + 1, "replies": len(live), "tools": n_tools,
        "activeHours": round(sum(active.values()) / 3600), "perSession": round(len(prompts) / len(sess_p), 1),
        "models": top, "modelCount": len(named), "months": mlist, "sources": SOURCES,
        "bySrc": dict(by_src), "duo": {g: {k: round(v) for k, v in c.items()} for g, c in duo.items()},
        "tokens": {**tok, "total": sum(tok.values()), "cachePct": round(100 * tok["cr"] / cache_base, 1) if cache_base else 0},
        "toolGroups": [{"name": n, "n": c} for n, c in groups.most_common() if n != "Other"][:7],
        "projects": [{"name": pname[n], "n": c} for n, c in projects.most_common(5)],
        "commands": [{"name": "/" + n, "n": c} for n, c in commands.most_common(5)],
        "heat": {d.isoformat(): n for d, n in sorted(days.items())},
        "range": [span_from.isoformat(), end.date().isoformat()],
        "streak": {"n": best, "end": nice(best_end)}, "topDay": {"date": nice(top_day), "n": days[top_day]},
        "hours": hours, "week": week, "peakHour": max(range(24), key=lambda h: hours[h]),
        "peakDay": wd[max(range(7), key=lambda i: week[i])],
        "longest": {"hours": round(active[long_s] / 3600, 1), "prompts": sess_p[long_s], "src": SOURCES[long_s[0]],
                    "date": nice(loc(span_start[long_s])), "project": sess_proj.get(long_s, "")},
        "voice": {**quotes, "please": please, "thanks": thanks, "longest": max(p[4] for p in prompts),
                  "avg": round(words / len(prompts))},
        "persona": who, "achievements": [{"t": t, "d": d} for _, t, d in ach],
        "coverage": {"seen": seen, "missing": miss},
        # The only data the share image receives: no projects, commands, paths or prompt text.
        "share": {"label": label, "persona": who["name"], "prompts": len(prompts), "days": len(days), "streak": best,
                  "tools": n_tools, "models": [m["name"] for m in top if PUBLIC_MODEL.match(m["name"])], "tokens": sum(tok.values()),
                  "claude": duo["claude"]["prompts"], "copilot": duo["copilot"]["prompts"], "hours": hours},
    }


def collect(W, ledger_path):
    L, notes, texts = Ledger(ledger_path), [], []
    read_claude(L, W)
    read_copilot_cli(L, W, notes, texts)
    read_vscode(L, W)
    read_jetbrains(L, W)
    h = W.claude / "history.jsonl"
    with L.guard():
        texts += [] if not h.exists() else [(iso(d.get("timestamp") or 0), d.get("display") or "") for d in jsonl(h)]
    if L.skipped:
        notes.append(f"{L.skipped} history file{'s' * (L.skipped > 1)} could not be read and "
                     f"{'were' if L.skipped > 1 else 'was'} skipped.")
    L.save()
    return L, texts, notes


def build(arg="year", home=None, ledger=None, now=None):
    W = places(home)
    period(arg, now)  # reject a bad period before the slow part
    L, texts, notes = collect(W, ledger or W.claude / "wrapped" / "ledger.json")
    m = metrics(L, texts, arg, now)
    if not m["empty"]:
        m["coverage"]["missing"] += notes
    return L, m


def check(L):
    print("ledger rows by source")
    for name, tab in (("prompts", L.P), ("replies", L.U), ("tools", L.T)):
        c = Counter(r[1] for r in tab.values())
        print(f"  {name:8}", {s: c[s] for s in SOURCES}, "total", sum(c.values()))
    for s in SOURCES:
        ts = [p[0] for p in L.P.values() if p[1] == s]
        if ts:
            print(f"  {s:7}", dt.datetime.fromtimestamp(min(ts)), "->", dt.datetime.fromtimestamp(max(ts)))
    other = Counter(t[3] for t in L.T.values() if tool_group(t[3]) == "Other")
    print("  ungrouped tools", other.most_common(12))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("period", nargs="?", default="year")
    ap.add_argument("--home")
    ap.add_argument("--ledger")
    ap.add_argument("--check", action="store_true")
    o = ap.parse_args()
    t0 = time.time()
    L, m = build(o.period, o.home, o.ledger)
    if o.check:
        check(L)
        print(f"  {time.time() - t0:.1f}s")
    else:
        print(json.dumps(m, indent=1, ensure_ascii=False))
