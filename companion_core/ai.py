"""Small, direct model calls for the mini app (~1-2k tokens each, never a full agent turn).

- draft(): write or rewrite an email (only on a tap in the app).
- parse_reminder(): turn "call Mum tomorrow evening" into reminder fields. The time words are kept as
  words and resolved deterministically by timeparse, so the model never does date arithmetic.
"""
from __future__ import annotations

import json
import re
import urllib.request

from . import config

def system_prompt() -> str:
    owner = config.owner_name()
    who = f"the user ({owner}, {config.english_variant()} English)" if owner else f"the user ({config.english_variant()} English)"
    signoff = f'greeting and sign-off "{owner}"' if owner else "greeting and a sign-off with no name"
    return (
        f"You write emails for {who}. Return ONLY JSON: "
        '{"subject": "...", "body": "..."}. '
        f"Body: plain text, {signoff}, no placeholders "
        "unless information is genuinely missing (then use [brackets]). Match the requested tone. Be concise."
    )


def parse_system() -> str:
    return (
        f"You turn the user's reminder requests into JSON. They write {config.english_variant()} English. "
        "Return ONLY JSON with exactly these keys:\n"
        '{"text": str, "kind": "time"|"arrive"|"leave"|"place_enter"|"place_exit", "when": str|null, '
        '"place": str|null, "repeat": "daily"|"weekdays"|"weekly"|null, "after": str|null}\n'
        "- text: the thing to remember as a short instruction, without the time, the place or 'remind me to' "
        "(e.g. 'Call Mum'). Keep their wording; only fix obvious typos.\n"
        "- kind: time = at a clock time or on a date; arrive = when they get home; leave = when they leave home; "
        "place_enter = when they get to one of their saved places; place_exit = when they leave one. "
        "'Home' always means arrive/leave, never a place kind.\n"
        "- when (kind time only, otherwise null): copy their time words in plain English, e.g. 'tomorrow 6pm', "
        "'friday evening', 'in 90 minutes', '17 dec 9am'. Do not work out dates yourself. Defaults: morning 9am, "
        "afternoon 3pm, evening 6pm, tonight 8pm, a day with no time 9am. If they give no time at all, use '9am'.\n"
        "- place (place kinds only, otherwise null): the saved place, spelt exactly as listed; if they name a "
        "place that isn't saved, give their name for it.\n"
        "- repeat: 'daily', 'weekdays' or 'weekly' when they say every day / every weekday / every <day>; "
        "otherwise null. 'Every Tuesday at 7pm' -> when 'tuesday 7pm', repeat 'weekly'.\n"
        "- after (non-time kinds only): an earliest time if they give one, e.g. 'when I get home after 6' -> "
        "'6pm'; otherwise null."
    )


KINDS = {"time", "arrive", "leave", "place_enter", "place_exit"}
KIND_ALIASES = {"home": "arrive", "arrive_home": "arrive", "get_home": "arrive", "leave_home": "leave",
                "place": "place_enter", "enter": "place_enter", "exit": "place_exit"}
REPEATS = {"daily", "weekdays", "weekly"}


def _chat(system: str, user: str, max_tokens: int, temperature: float, timeout: int = 60) -> dict:
    """One OpenRouter chat call in JSON mode; returns the parsed JSON object."""
    req = urllib.request.Request(
        "https://openrouter.ai/api/v1/chat/completions",
        data=json.dumps({
            "model": config.model(),
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "max_tokens": max_tokens + 300, "temperature": temperature,
            "reasoning": {"effort": "minimal"},  # reasoning tokens otherwise eat the budget and leave empty content
            "response_format": {"type": "json_object"},
        }).encode(),
        headers={"Authorization": f"Bearer {config.get('OPENROUTER_API_KEY')}",
                 "Content-Type": "application/json", "X-Title": "companion"})
    content = ""
    for _ in range(2):  # one retry if the model returns nothing
        with urllib.request.urlopen(req, timeout=timeout) as r:
            content = json.loads(r.read())["choices"][0]["message"]["content"] or ""
        if content.strip():
            break
    content = content.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", content, re.S)  # tolerate a stray sentence around the JSON
        if not m:
            raise
        return json.loads(m.group(0))


def draft(instruction: str, tone: str = "friendly", original: dict | None = None,
          current: dict | None = None) -> dict:
    parts = [f"Tone: {tone}.", f"Instruction: {instruction or 'write a suitable reply'}"]
    if original:
        parts.append(f"Replying to email from {original.get('from')} <{original.get('from_addr')}>, "
                     f"subject '{original.get('subject')}':\n{(original.get('body') or '')[:3000]}")
    if current:
        parts.append(f"Current draft to improve:\nSubject: {current.get('subject')}\n{current.get('body')}")
    data = _chat(system_prompt(), "\n\n".join(parts), max_tokens=700, temperature=0.4)
    return {"subject": str(data.get("subject", "")).strip(), "body": str(data.get("body", "")).strip()}


def _opt(v) -> str | None:
    s = str(v).strip() if v is not None else ""
    return None if s.lower() in ("", "null", "none") else s


def parse_reminder(text: str, places: list[str], now_str: str) -> dict:
    """Fields for a reminder, unresolved: {text, kind, when, place, repeat, after}.

    `when`/`after` stay as the user's words (or ISO local) for reminders.parse_when to resolve.
    """
    user = (f"Now: {now_str} ({config.tz_name()} time)\nSaved places: {', '.join(places) or 'none'}\n"
            f"Request: {text}")
    data = _chat(parse_system(), user, max_tokens=200, temperature=0, timeout=30)
    kind = (_opt(data.get("kind")) or "time").lower().replace(" ", "_")
    kind = KIND_ALIASES.get(kind, kind)
    if kind not in KINDS:
        kind = "time"
    repeat = (_opt(data.get("repeat")) or "").lower()
    out = {"text": _opt(data.get("text")) or text.strip(), "kind": kind, "when": _opt(data.get("when")),
           "place": _opt(data.get("place")), "repeat": repeat if repeat in REPEATS else None,
           "after": _opt(data.get("after"))}
    if kind == "time":
        out["place"] = out["after"] = None
    else:
        out["when"] = out["repeat"] = None
        if not kind.startswith("place"):
            out["place"] = None
    return out
