# Wrapped

A Wrapped-style recap of your AI coding, built from the history already on your computer. It covers **Claude Code** and **GitHub Copilot** (CLI, VS Code and JetBrains) and plays as a full-screen story in your browser.

![Three story slides and the share card, made from invented data](docs/story.png)

*These pictures use invented data.*

## Install

You need [Claude Code](https://code.claude.com) and Python 3.9 or newer. There are no other packages to install.

```
claude plugin marketplace add cypher-30/wrapped
claude plugin install wrapped@cypher-30
```

Start a new Claude Code session, then type:

```
/wrapped
```

If another command is already called `/wrapped`, use the full name, `/wrapped:wrapped`.

<details>
<summary>Or clone it as a skill</summary>

macOS, Linux or Git Bash:

```
git clone https://github.com/cypher-30/wrapped ~/.claude/skills/wrapped
```

Windows PowerShell:

```
git clone https://github.com/cypher-30/wrapped "$HOME\.claude\skills\wrapped"
```

Use one method, not both.
</details>

## Use

| Type | To see |
|---|---|
| `/wrapped` | This year |
| `/wrapped month` | The last 30 days |
| `/wrapped week` | The last 7 days |
| `/wrapped 2025` | One year |
| `/wrapped all` | Everything found |

In the story, tap or use the arrow keys to move, hold to pause, and press `p` to stop it advancing.

Two files are saved in `Documents/AI Wrapped/<period>/` in your home folder:

- `wrapped.html` is the full story. **It shows project names and short quotes from your prompts, so look through it before you send it to anyone.**
- `share-card.png` is made for posting. It has totals, well-known model names, your busiest hours and your persona, with no project names or prompts. It needs Chrome, Edge, Brave or Chromium; without one you still get the story.

The first run can take a few minutes if you have a lot of history. Later runs take seconds.

## What is in it

Prompts, sessions and active days. Top models. How your tools changed month by month. Claude against Copilot. Tokens and cache. Tools, projects and slash commands. A day-by-day heatmap, streaks and peak hours. Your longest session, your most repeated prompt, a coding persona and badges. The last slides list what was counted and what is missing.

## Privacy

Everything happens on your computer.

- The scripts make no network connections, and there is no account, tracking or server. The story page is also blocked from loading anything from the internet.
- Claude runs the script and sees only what it prints: your headline numbers, top model, persona and the file paths.
- It reads only these places, and never changes them:

| Tool | Read from |
|---|---|
| Claude Code | `history.jsonl`, `projects/` and `stats-cache.json` in `~/.claude` |
| Copilot CLI | `session-state/` and a temporary copy of `session-store.db` in `~/.copilot` |
| Copilot in JetBrains | `~/.copilot/jb/` |
| Copilot in VS Code | Chat sessions, and the project folder each belongs to, in VS Code's user folder |

- It never opens your sign-in files, or Copilot's `data.db`, which holds account tokens.
- It saves a running tally in `~/.claude/wrapped/ledger.json`, so your totals survive when those tools delete old logs. The tally holds counts, times, session ids, and project, command, model and tool names. It has no prompt text.
- Quotes that look like a password, key, email address, phone number, link or path are left out. That filter is a safety net, not a guarantee.

`tests/test_wrapped.py` watches every file, process, connection and database used while the numbers are collected, and fails if any of them is not on this list.

`CLAUDE_CONFIG_DIR`, `COPILOT_HOME` and `XDG_CONFIG_HOME` are respected if you set them.

## Good to know

- **Claude Code deletes old transcripts, after 30 days by default.** Tokens, models and tool calls from before then may be missing the first time you run this. To keep more, set `"cleanupPeriodDays": 365` in `~/.claude/settings.json`. This uses more disk space.
- Copilot's inline suggestions are not saved locally, so they are not counted.
- JetBrains chats do not record models or tokens.
- VS Code history is found for the standard Stable and Insiders installs, not portable or Flatpak ones.
- These tools can change their log formats at any time. If a file cannot be read it is skipped, and the story says so.

## Help

- **"Python was not found":** install Python 3.9 or newer, then open a new terminal.
- **No share image:** install Chrome, Edge, Brave or Chromium and run it again. The story works without it.
- **Numbers look too low:** check the "What was counted" slide near the end. It names the periods with missing logs.
- **Anything else:** [open an issue](https://github.com/cypher-30/wrapped/issues). Issues are public, so do not attach your story or `ledger.json`. For a security problem, use [private reporting](https://github.com/cypher-30/wrapped/security/advisories/new).

## Update or remove

```
claude plugin marketplace update cypher-30
claude plugin update wrapped@cypher-30
claude plugin uninstall wrapped@cypher-30
```

If you cloned it, run `git pull` in the folder to update, or delete the folder to remove it.

Removing it keeps your results and tally. To erase those too, delete `~/.claude/wrapped` and `Documents/AI Wrapped`.

## Develop

```
python tests/test_wrapped.py
python tests/demo.py demo-home
python skills/wrapped/render.py year --home demo-home --out out
```

The last two build a story from invented history. `collect.py` reads and counts, `template.html` is the story, and `render.py` joins them. Tests run on Windows, macOS and Linux.

## Credits

The idea of a recap for Claude Code came from [SabhyaC26/cc-wrapped](https://github.com/SabhyaC26/cc-wrapped). This is a separate project and shares no code with it. Headings use [Roboto Condensed](https://fonts.google.com/specimen/Roboto+Condensed) under the [SIL Open Font License](skills/wrapped/OFL.txt).

Released under the [MIT License](LICENSE). Not affiliated with or endorsed by Anthropic, GitHub, Microsoft, JetBrains or Spotify.
