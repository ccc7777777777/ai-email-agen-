from __future__ import annotations

import re
from datetime import datetime, timezone

_ACTION = re.compile(
    r"\b(please|could you|can you|action required|please review|respond|reply|"
    r"confirm|complete|submit|approve|schedule|follow up|let me know|by (?:today|tomorrow))\b",
    re.I,
)
_DEADLINE = re.compile(
    r"\b(?:by|before|until|deadline(?:\s+is)?|due(?:\s+on)?)\s+"
    r"([A-Z][a-z]+\s+\d{1,2}(?:,\s*\d{4})?|\d{1,2}/\d{1,2}(?:/\d{2,4})?|"
    r"today|tomorrow|Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\b",
    re.I,
)


def classify(message: dict) -> dict:
    text = f"{message.get('subject', '')}\n{message.get('body', '')}"
    actions = []
    for line in text.splitlines():
        line = line.strip()
        if line and _ACTION.search(line):
            actions.append(line[:240])
            if len(actions) == 3:
                break
    deadline_match = _DEADLINE.search(text)
    if message.get("important") or deadline_match or re.search(
        r"\b(urgent|asap|action required|time-sensitive)\b", text, re.I
    ):
        priority = "high"
    elif message.get("unread") or actions:
        priority = "medium"
    else:
        priority = "low"
    return {
        "priority": priority,
        "actionable": bool(actions),
        "actions": actions,
        "deadline": deadline_match.group(1) if deadline_match else None,
    }


def current_utc() -> str:
    return datetime.now(timezone.utc).isoformat()
