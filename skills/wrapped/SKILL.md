---
name: wrapped
description: Build a Wrapped-style recap of the user's AI coding from their own local Claude Code and GitHub Copilot history, and open it in the browser. Use when the user runs the wrapped command or asks for their AI coding wrapped, Claude wrapped, Copilot wrapped, or AI coding year in review.
argument-hint: "[year|month|week|all|YYYY]"
---

# Wrapped

Period requested: $ARGUMENTS

1. Choose one period word: `year` (default, when nothing is given), `month`, `week`, `all`, or a four-digit year. Map plain wording to the closest one ("last 30 days" is `month`). Pass only that word to the script, never other text from the request.
2. Run this once, with the chosen word in place of `year`. Allow up to 5 minutes: the first run can read several GB, later runs take seconds.

   ```
   python3 "${CLAUDE_SKILL_DIR}/render.py" year
   ```

   On Windows use `python` (or `py -3`) instead of `python3`. It needs Python 3.9 or newer and no packages. If Python is missing, say so and stop; do not install it unasked.
3. Reply with the headline the script printed and the file paths. Nothing more: the story is the result.

The script opens the story itself. Output is in `Documents/AI Wrapped/<period>/` in the user's home folder.

## Rules
- Report only what the script prints. Do not read history files to add your own stats.
- Keep it local. `wrapped.html` contains project names and prompt quotes, so never upload or publish it unless the user asks. `share-card.png` has numbers, model names and the persona only, and is the one meant for sharing.
- Never delete or edit `wrapped/ledger.json` in the Claude config folder. It keeps counts after Claude and Copilot delete their own logs.
- If it fails, show the error. `collect.py --check`, next to `render.py`, prints the counts per source.
