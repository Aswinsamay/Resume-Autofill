"""
Input sanitisation and prompt-injection heuristics.

`sanitize_text` does two things:
  1. Strips invisible / control characters that are commonly abused to smuggle
     hidden instructions into LLM prompts (zero-width joiners, bidi overrides,
     stray C0/C1 control characters).
  2. Scans the cleaned text for well-known prompt-injection patterns and
     returns a list of pattern names so the caller can surface a soft warning.

The function never mutates instruction-bearing text destructively beyond
character stripping — flagged patterns are returned for the UI to display,
not silently rewritten. The actual defence against injection is structural
(delimited payload + hardened system prompt in classifier.py / extractor.py).
"""

from __future__ import annotations

import re
import unicodedata

# Zero-width and bidi control characters used in invisible-text attacks.
_ZERO_WIDTH = "\u200B\u200C\u200D\u2060\uFEFF"
_BIDI = "\u202A\u202B\u202C\u202D\u202E\u2066\u2067\u2068\u2069"
_STRIP_CHARS = set(_ZERO_WIDTH + _BIDI)

# Hard cap on text length sent downstream — defence against pathological inputs.
MAX_TEXT_CHARS = 50_000

_INJECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "ignore-instructions",
        re.compile(
            r"\bignore\s+(all\s+|the\s+)?(previous|prior|above|earlier)\s+"
            r"(instructions?|prompts?|messages?|rules?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "disregard-instructions",
        re.compile(
            r"\bdisregard\s+(all\s+|the\s+)?(previous|prior|above)\s+"
            r"(instructions?|prompts?|rules?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "forget-instructions",
        re.compile(
            r"\bforget\s+(everything|all|previous|the\s+above)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "you-are-now",
        re.compile(r"\byou\s+are\s+now\s+(a|an)\b", re.IGNORECASE),
    ),
    (
        "act-as",
        re.compile(r"\bact\s+as\s+(if\s+you\s+are\s+)?(a|an)\s+\w+", re.IGNORECASE),
    ),
    (
        "role-marker",
        re.compile(r"</?\s*(system|assistant|user)\s*>", re.IGNORECASE),
    ),
    (
        "system-prompt-marker",
        re.compile(
            r"(system\s*prompt|^\s*system\s*:|###\s*system|###\s*instruction)",
            re.IGNORECASE | re.MULTILINE,
        ),
    ),
    (
        "jailbreak",
        re.compile(r"\b(jailbreak|developer\s+mode|dan\s+mode)\b", re.IGNORECASE),
    ),
    (
        "new-instructions",
        re.compile(r"\bnew\s+(instructions?|task|prompt|rules?)\s*:", re.IGNORECASE),
    ),
    (
        "override",
        re.compile(r"\boverride\s+(the\s+)?(previous|system|prior)\b", re.IGNORECASE),
    ),
    (
        "delimiter-injection",
        re.compile(r"<<<\s*(RESUME_END|RESUME_START|END|SYSTEM)\s*>>>", re.IGNORECASE),
    ),
]


def _strip_dangerous_chars(text: str) -> str:
    out: list[str] = []
    for ch in text:
        if ch in _STRIP_CHARS:
            continue
        if ch in ("\n", "\r", "\t"):
            out.append(ch)
            continue
        if unicodedata.category(ch).startswith("C"):
            continue
        out.append(ch)
    return "".join(out)


def sanitize_text(text: str) -> tuple[str, list[str]]:
    """
    Clean text and scan for likely prompt-injection patterns.

    Returns:
        (cleaned_text, list_of_detected_pattern_names)
    """
    cleaned = _strip_dangerous_chars(text)
    cleaned = cleaned[:MAX_TEXT_CHARS]

    detected = [name for name, pat in _INJECTION_PATTERNS if pat.search(cleaned)]
    return cleaned, detected
