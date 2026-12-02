"""Write a made-up history into a folder, for screenshots and for trying the story without real data.

    python tests/demo.py DEMO_HOME
    python skills/wrapped/render.py year --home DEMO_HOME --out DEMO_HOME/out
"""
import datetime as dt
import json
import random
import sys
from pathlib import Path

PROJECTS = ["weather-app", "pixel-pets", "recipe-box", "trail-maps", "tiny-synth", "budget-buddy"]
LINES = ["continue", "looks good, ship it", "can you add a test for this", "please fix the failing build", "why is this slow",
         "make the button bigger", "can you explain how this works", "undo that", "add dark mode please", "run it again"]
MODELS = ["claude-opus-5-5"] * 5 + ["claude-sonnet-5-5"] * 3 + ["claude-haiku-5-5"]
TOOLS = ["Bash"] * 4 + ["Read"] * 6 + ["Edit"] * 5 + ["Grep"] * 3 + ["WebSearch", "TodoWrite"]


def write(home, now=None):
    home, now, rnd = Path(home), now or dt.datetime.now(), random.Random(7)
    if (home / ".claude").exists() or (home / ".copilot").exists():
        raise SystemExit(f"{home} already has history in it. Choose an empty folder.")
    put = lambda p, rows: (p.parent.mkdir(parents=True, exist_ok=True),
                           p.write_text("\n".join(map(json.dumps, rows)) + "\n", encoding="utf-8"))
    hist, n = [], 0
    first = dt.datetime(now.year, 1, 1)
    for day in range((now - first).days + 1):
        d = first + dt.timedelta(days=day)
        if rnd.random() < (.6 if d.weekday() > 4 else .22):
            continue
        proj, copilot = rnd.choice(PROJECTS), rnd.random() < (.75 if day < 120 else .2)
        t, rows, sid = d + dt.timedelta(hours=rnd.choice([8, 9, 10, 13, 14, 19, 20, 21]), minutes=rnd.randrange(60)), [], f"demo-{day:03d}"
        if copilot:
            rows.append({"id": sid, "type": "session.start", "timestamp": t.astimezone(dt.timezone.utc).isoformat(),
                         "data": {"context": {"cwd": f"/home/demo/{proj}"}}})
        for _ in range(rnd.randrange(4, 26)):
            t, n = t + dt.timedelta(minutes=rnd.randrange(1, 12)), n + 1
            if t > now:
                break
            at, text = t.astimezone(dt.timezone.utc).isoformat(), rnd.choice(LINES)
            tools = [(f"t{n}-{i}", rnd.choice(TOOLS)) for i in range(rnd.randrange(1, 9))]
            if copilot:
                rows.append({"id": f"u{n}", "type": "user.message", "timestamp": at, "data": {"content": text}})
                rows += [{"type": "tool.execution_start", "timestamp": at, "data": {"toolCallId": i, "toolName": x.lower()}} for i, x in tools]
            else:
                hist.append({"display": text, "timestamp": int(t.timestamp() * 1000), "sessionId": sid, "project": f"/home/demo/{proj}"})
                for i, x in tools:
                    rows.append({"type": "assistant", "timestamp": at, "sessionId": sid, "message": {
                        "id": "m" + i, "model": rnd.choice(MODELS), "content": [{"type": "tool_use", "id": i, "name": x}],
                        "usage": {"input_tokens": rnd.randrange(900), "output_tokens": rnd.randrange(200, 2500),
                                  "cache_read_input_tokens": rnd.randrange(20000, 90000), "cache_creation_input_tokens": rnd.randrange(4000)}}})
        if rows:
            put(home / (f".copilot/session-state/{sid}/events.jsonl" if copilot else f".claude/projects/demo/{sid}.jsonl"), rows)
    hist += [{"display": c, "timestamp": h["timestamp"] + 5, "sessionId": h["sessionId"], "project": h["project"]}
             for h, c in zip(hist[::9], rnd.choices(["/clear", "/plan", "/review", "/usage"], [4, 3, 2, 2], k=len(hist)))]
    put(home / ".claude/history.jsonl", hist)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    write(sys.argv[1])
