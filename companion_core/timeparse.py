"""Natural-language times -> epoch seconds (the configured timezone). Deterministic: no model, no clock lookups.

Understands what people actually type: "tomorrow 9am", "tmrw evening", "in 1hr 30", "in half an hour",
"3 weeks from now", "friday 6", "next tues at 7:30pm", "half 6", "17 dec", "17th December 6pm", "17/12",
"tonight", "noon", "this weekend", "next week", plus plain ISO ("2026-12-17T09:00").

Defaults (kept in step with SOUL.md): morning 9am, midday 12pm, afternoon 3pm, evening 6pm,
tonight 8pm, a day with no time 9am, "later" = 3 hours from now.
"""
from __future__ import annotations

import datetime as dt
import re

from . import config

PARTS = {
    "morning": (9, 0), "midday": (12, 0), "noon": (12, 0), "lunchtime": (12, 30), "lunch": (12, 30),
    "afternoon": (15, 0), "evening": (18, 0), "tonight": (20, 0), "night": (20, 0),
    "end of the day": (17, 0), "end of day": (17, 0), "after work": (18, 0), "bedtime": (22, 0),
}
DAY_DEFAULT = (9, 0)
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
WD_ABBR = {"mon": 0, "tue": 1, "tues": 1, "wed": 2, "weds": 2, "thu": 3, "thur": 3, "thurs": 3, "fri": 4,
           "sat": 5, "sun": 6}
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september",
          "october", "november", "december"]
MON = {m: i + 1 for i, m in enumerate(MONTHS)} | {m[:3]: i + 1 for i, m in enumerate(MONTHS)} | {"sept": 9}
FIX = [  # common typos and shorthand
    (r"\b(tmrw|tmrow|tmr|tmoz|tomoz|tomorow|tommorow|tommorrow|tomorro|tommorw|2moro|2morrow)\b", "tomorrow"),
    (r"\b(tonite|2nite|tonigt)\b", "tonight"),
    (r"(?<=\d)(hrs|hr|h)\b", " hours"), (r"\b(hrs|hr)\b", "hours"),
    (r"(?<=\d)(mins|min|m)\b", " minutes"), (r"\b(mins|min)\b", "minutes"),
    (r"\b(wks|wk)\b", "weeks"),
    (r"\bmid day\b", "midday"), (r"\b12\s*noon\b", "noon"),
]
WORDNUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
           "ten": 10, "eleven": 11, "twelve": 12}
NUM = WORDNUM | {"a": 1, "an": 1, "fifteen": 15, "twenty": 20, "thirty": 30, "forty five": 45, "forty-five": 45,
                 "a couple of": 2, "a couple": 2, "couple of": 2, "a few": 3, "few": 3}
HOUR_WORD = r"(\d{1,2}|" + "|".join(WORDNUM) + r")"


class TimeError(ValueError):
    pass


def _now() -> dt.datetime:
    return dt.datetime.now(config.TZ)


def _num(tok: str) -> float:
    tok = tok.strip()
    return NUM[tok] if tok in NUM else float(tok)


def _hour(tok: str) -> int:
    return WORDNUM[tok] if tok in WORDNUM else int(tok)


def _relative(s: str, now: dt.datetime) -> tuple[dt.datetime | None, bool]:
    """'in 2 hours', 'in 1hr 30', 'in half an hour', '3 weeks from now'. Returns (time, is_day_scale)."""
    num = (r"(\d+(?:\.\d+)?|a couple(?: of)?|couple of|a few|few|an?|one|two|three|four|five|six|seven|eight|"
           r"nine|ten|eleven|twelve|fifteen|twenty|thirty|forty[ -]five)")
    unit = r"(minutes?|hours?|days?|weeks?)"
    if re.search(r"\b(in\s+)?half an? hours?\b", s):
        return now + dt.timedelta(minutes=30), False
    if re.search(r"\bin\s+(an?|one)\s+hours?\s+and\s+a\s+half\b", s):
        return now + dt.timedelta(minutes=90), False
    m = re.search(rf"\bin\s+{num}\s*{unit}\b(?:\s*(?:and\s*)?(\d+)(?:\s*minutes?)?\b)?", s) or \
        re.search(rf"\b{num}\s*{unit}\s+(?:from now|later|time)\b", s)
    if not m:
        return None, False
    n, u = _num(m.group(1)), m.group(2)
    mins = n * {"m": 1, "h": 60, "d": 1440, "w": 10080}[u[0]]
    extra = m.group(3) if (m.re.groups >= 3) else None
    if extra and u.startswith("hour"):
        mins += int(extra)
    return now + dt.timedelta(minutes=mins), u[0] in "dw"


def _clock(s: str) -> tuple[int, int, bool] | None:
    """Explicit clock time. Returns (hour, minute, firm) — firm means am/pm is unambiguous."""
    if re.search(r"\bmidnight\b", s):
        return 0, 0, True
    if re.search(r"\b(noon|midday)\b", s):
        return 12, 0, True
    m = re.search(rf"\bhalf (?:past )?{HOUR_WORD}\b", s)
    if m:
        return _hour(m.group(1)), 30, False
    m = re.search(rf"\bquarter past {HOUR_WORD}\b", s)
    if m:
        return _hour(m.group(1)), 15, False
    m = re.search(rf"\bquarter to {HOUR_WORD}\b", s)
    if m:
        return (_hour(m.group(1)) - 1) % 24, 45, False
    m = re.search(r"\b(\d{1,2})[:.](\d{2})\s*(am|pm|a\.m\.|p\.m\.)?(?![\d.])", s)
    if m:
        h, mi, mer = int(m.group(1)), int(m.group(2)), (m.group(3) or "").replace(".", "")
        if h > 23 or mi > 59:
            raise TimeError("that isn't a valid time")
        if mer == "pm" and h < 12:
            h += 12
        if mer == "am" and h == 12:
            h = 0
        return h, mi, bool(mer) or h > 12 or h == 0
    m = re.search(rf"\b{HOUR_WORD}\s*(am|pm|a\.m\.|p\.m\.)", s)
    if m:
        h, mer = _hour(m.group(1)), m.group(2).replace(".", "")
        if not 1 <= h <= 12:
            raise TimeError("that isn't a valid time")
        return (h % 12) + (12 if mer == "pm" else 0), 0, True
    day_words = "|".join(["tomorrow", "today", "tonight"] + WEEKDAYS + list(WD_ABBR))
    months = "|".join(MON)
    m = re.search(rf"\b(?:at|@|for|by|around|about|like|before)\s+{HOUR_WORD}\b(?!\s*(?:st|nd|rd|th|/|-|minutes?|"
                  r"hours?|days?|weeks?)\b)", s) or \
        re.search(rf"\b(?:{day_words})\s+{HOUR_WORD}\b(?![:./]|\s*(?:st|nd|rd|th|{months})\b)", s) or \
        re.fullmatch(HOUR_WORD, s.strip())
    if m:
        h = _hour(m.group(1))
        if not 0 <= h <= 23:
            raise TimeError("that isn't a valid time")
        return h, 0, h > 12 or h == 0
    return None


def _part(s: str) -> tuple[str, tuple[int, int]] | None:
    for k in sorted(PARTS, key=len, reverse=True):
        if re.search(rf"\b{k}\b", s):
            return k, PARTS[k]
    return None


def _month(word: str) -> int | None:
    return MON.get(word.rstrip("."))


def _named_date(s: str) -> tuple[int, int] | None:
    """'17 dec', '17th of December', 'dec 17th' -> (day, month)."""
    for m in re.finditer(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?([a-z]{3,9}\.?)", s):
        if _month(m.group(2)):
            return int(m.group(1)), _month(m.group(2))
    for m in re.finditer(r"\b([a-z]{3,9}\.?)\s+(\d{1,2})(?:st|nd|rd|th)?\b", s):
        if _month(m.group(1)):
            return int(m.group(2)), _month(m.group(1))
    return None


def _date(s: str, now: dt.datetime) -> dt.date | None:
    today = now.date()
    if re.search(r"\bday after tomorrow\b", s):
        return today + dt.timedelta(days=2)
    if re.search(r"\btomorrow\b", s):
        return today + dt.timedelta(days=1)
    if re.search(r"\b(today|tonight|this (morning|afternoon|evening))\b", s):
        return today
    if re.search(r"\bnext week\b", s):
        return today + dt.timedelta(days=7 - today.weekday())
    if re.search(r"\b(this |the )?weekend\b", s):
        return today + dt.timedelta(days=(5 - today.weekday()) % 7)
    day = mon = year = None
    if m := re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", s):
        year, mon, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
    elif named := _named_date(s):
        day, mon = named
    elif m := re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", s):
        day, mon = int(m.group(1)), int(m.group(2))
        if m.group(3):
            year = int(m.group(3)) + (2000 if len(m.group(3)) == 2 else 0)
    elif m := re.search(r"\b(?:on )?(?:the )?(\d{1,2})(?:st|nd|rd|th)\b", s):
        day, mon = int(m.group(1)), today.month
        try:
            if dt.date(today.year, mon, day) < today:
                mon = mon % 12 + 1
                year = today.year + (mon == 1)
        except ValueError:
            raise TimeError("that date doesn't exist") from None
    if day is None:
        wd = next((i for i, n in enumerate(WEEKDAYS) if re.search(rf"\b{n}\b", s)), None)
        if wd is None:
            wd = next((i for ab, i in WD_ABBR.items() if re.search(rf"\b{ab}\b", s)), None)
        if wd is None:
            return None
        ahead = (wd - today.weekday()) % 7
        if ahead == 0 and re.search(r"\bnext\b", s):
            ahead = 7
        return today + dt.timedelta(days=ahead)
    try:
        d = dt.date(year or today.year, mon, day)
    except ValueError:
        raise TimeError("that date doesn't exist") from None
    if year is None and d < today:
        d = d.replace(year=today.year + 1)
    return d


def parse(text: str, now: dt.datetime | None = None) -> float:
    """Epoch seconds for a phrase. Raises TimeError with a human-readable reason when it can't."""
    now = now or _now()
    raw = (text or "").strip()
    if not raw:
        raise TimeError("no time given")
    # ISO / numeric timestamps first (what the model usually sends)
    if re.fullmatch(r"\d{9,11}(\.\d+)?", raw):
        return float(raw)
    try:
        d = dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=config.TZ)
        return d.timestamp()
    except ValueError:
        pass
    s = " " + raw.lower().replace("’", "'").replace(",", " ") + " "
    for pat, rep in FIX:
        s = re.sub(pat, rep, s)
    s = re.sub(r"\s+", " ", s).strip()

    if re.fullmatch(r"(later|later on|later today|in a bit|in a while|shortly)", s):
        t = now + dt.timedelta(hours=3)
        return t.replace(minute=(t.minute // 15) * 15, second=0, microsecond=0).timestamp()

    rel, day_scale = _relative(s, now)
    if rel and not day_scale:
        return rel.replace(second=0, microsecond=0).timestamp()
    rest = re.sub(r"\bin\s+\S+(?:\s+\S+)?\s+(?:days?|weeks?)\b|\b\S+\s+(?:days?|weeks?)\s+(?:from now|time|later)\b",
                  " ", s) if rel else s
    clock = _clock(rest)
    date = rel.date() if rel else _date(s, now)
    part = _part(s)
    if clock is None and part is None and date is None:
        raise TimeError(f"couldn't work out a time from '{raw}'")

    if clock:
        h, mi, firm = clock
        if not firm and 1 <= h <= 12:
            if part and part[1][0] >= 12 and h < 12:
                h += 12  # "tomorrow evening at 7"
            elif part:
                pass  # "tomorrow morning at 8"
            elif date is None or date == now.date():
                if now.replace(hour=h % 24, minute=mi, second=0, microsecond=0) <= now and h < 12:
                    h += 12  # "at 4" said at 11am -> 4pm
            elif h < 8:
                h += 12  # "friday at 6" -> 6pm
    else:
        h, mi = part[1] if part else DAY_DEFAULT

    if date is None:
        t = dt.datetime.combine(now.date(), dt.time(h, mi), config.TZ)
        if t <= now:
            t += dt.timedelta(days=1)
        return t.timestamp()
    if clock and (h, mi) == (0, 0) and "midnight" in s:
        date += dt.timedelta(days=1)  # "midnight tonight/friday" = the end of that day
    t = dt.datetime.combine(date, dt.time(h, mi), config.TZ)
    if t > now:
        return t.timestamp()
    if date == now.date() and part and part[0] in ("tonight", "night") and not clock and now.hour < 23:
        t = now + dt.timedelta(hours=1)  # "tonight" when it's already late: an hour from now
        return t.replace(minute=(t.minute // 5) * 5, second=0, microsecond=0).timestamp()
    if re.search(r"\b(" + "|".join(WEEKDAYS + list(WD_ABBR)) + r")\b", s) and date == now.date():
        return (t + dt.timedelta(days=7)).timestamp()  # "friday 6pm" said on Friday at 7pm
    if t > now - dt.timedelta(minutes=1):
        return now.timestamp() + 5
    raise TimeError("that time has already passed")
