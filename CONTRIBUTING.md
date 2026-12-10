# Contributing

Thanks for helping. Porterly is a small single-user project, so keep changes focused.

## Setup

```bash
pip install -e '.[dev]'
pytest
ruff check .
node tests/test_push_worker.js
```

## Guidelines

- Tests must be offline. No real network, Telegram, Gmail or model calls.
- Never commit real data, `.env`, tokens, databases, or screenshots containing real
  data (emails, locations, names, ids).
- Keep the defaults: no proactive messages (it speaks only when asked or when a
  reminder the user set fires), and email is drafts only.
- Keep pull requests small and focused, and update docs when behaviour changes.
- Commit messages in a Conventional Commits style (`fix:`, `feat:`) are welcome but optional.
