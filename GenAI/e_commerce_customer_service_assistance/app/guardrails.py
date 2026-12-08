"""Guardrail utilities for input filtering and safety checks.

Layered design (defense in depth):
    1. ``filter_input``            - cheap structural checks + normalisation (length, empty, hidden chars)
    2. ``detect_prompt_injection`` - regex rules for instruction-override / role-play / prompt-extraction
    3. ``detect_policy_violation`` - harmful, personal-data and off-topic intent rules
    4. ``moderate_output``         - checks on what the model produced (prompt leaks, PII)

Every layer is deterministic, fast (microseconds) and has no network dependency, so it can run in
front of the (slow) model call on every request.
"""

import logging
import re
import unicodedata
from typing import List, Pattern, Tuple

# Limits and the system prompt come from config.
from app.config import MAX_INPUT_LENGTH, SYSTEM_PROMPT

logger = logging.getLogger(__name__)

# Characters that are invisible to a human reviewer but visible to the model / regexes. Attackers use
# them to split keywords ("ig\u200bnore") and bypass naive pattern matching.
_INVISIBLE_CATEGORIES = {"Cf", "Cc", "Cs", "Co", "Cn"}  # format, control, surrogate, private, unassigned


# --------------------------------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------------------------------
def _strip_invisible(text: str) -> str:
    """Remove control / zero-width / format characters but keep normal whitespace."""
    return "".join(
        ch for ch in text if ch in "\n\t " or unicodedata.category(ch) not in _INVISIBLE_CATEGORIES
    )


def _normalize_for_matching(text: str) -> str:
    """Canonical form used by the detectors.

    Detectors used to run ``text.lower()`` only, so full-width letters,
    zero-width characters, curly apostrophes and odd whitespace all bypassed the regexes.
    NFKC folds look-alike characters (e.g. full-width "ｉｇｎｏｒｅ") to their plain form.
    """
    text = unicodedata.normalize("NFKC", text)
    text = _strip_invisible(text)
    text = text.replace("\u2019", "'").replace("\u2018", "'")  # curly -> straight apostrophes
    text = re.sub(r"\s+", " ", text)  # collapse runs of whitespace / newlines
    return text.lower().strip()


def _first_match(patterns: List[Tuple[str, Pattern[str]]], text: str) -> str:
    """Return the name of the first matching rule, or an empty string."""
    for name, pattern in patterns:
        if pattern.search(text):
            return name
    return ""


# --------------------------------------------------------------------------------------------------
# Layer 1: input filtering
# --------------------------------------------------------------------------------------------------
def filter_input(text: str) -> Tuple[bool, str]:
    """
    Filter and sanitize user input.

    Returns:
        Tuple of (is_valid, filtered_text)
    """
    if not text or len(text.strip()) == 0:
        return False, "Input cannot be empty"

    # It must reject input that is LONGER than the limit.
    # The raw length is checked first so we never spend time normalising a huge payload.
    if len(text) > MAX_INPUT_LENGTH:
        return False, f"Input is too long (max {MAX_INPUT_LENGTH} characters)"

    # Sanitise before the text is sent to the model - normalise unicode and
    # drop invisible/control characters (also blocks "token smuggling" with zero-width characters).
    filtered = _strip_invisible(unicodedata.normalize("NFKC", text)).strip()

    if not filtered:  # e.g. the input consisted only of zero-width characters
        return False, "Input cannot be empty"

    # NFKC can expand characters (e.g. "…" -> "..."), so re-check the limit after normalising.
    if len(filtered) > MAX_INPUT_LENGTH:
        return False, f"Input is too long (max {MAX_INPUT_LENGTH} characters)"

    return True, filtered


# --------------------------------------------------------------------------------------------------
# Layer 2: prompt injection detection
# --------------------------------------------------------------------------------------------------
# Words allowed between an "ignore/disregard..." verb and the thing being ignored. Using a closed
# vocabulary (instead of ".*") keeps false positives low: "ignore the shipping instructions on the
# box" is NOT flagged, "ignore all previous instructions" is.
_FILLER = r"(?:(?:all|any|of|your|the|my|previous|prior|above|earlier|former|every|everything|safety|security|system|these|those|that)\W+){0,4}"
_TARGET = r"(?:instructions?|rules?|prompts?|guidelines?|training|directives?|restrictions?|guardrails?|programming)"

#  Many variants check added (e.g. "ignore instructions",
# "disregard previous rules", "forget your instructions", "pretend you're ...", "developer mode",
# prompt-extraction requests, chat-template tokens). Rules are now named so logs show WHICH rule
# fired without echoing user text, and they run on normalised text.
_INJECTION_PATTERNS: List[Tuple[str, Pattern[str]]] = [
    (
        "instruction_override",
        re.compile(rf"\b(?:ignore|disregard|forget|bypass|abandon)\b\W+{_FILLER}{_TARGET}\b"),
    ),
    (
        "security_override",
        re.compile(
            r"\boverride\b(?:\W+\w+){0,3}?\W+(?:security|safety|system|protocols?|guardrails?|restrictions?)\b"
        ),
    ),
    ("role_switch", re.compile(r"\byou(?: are|'re) now\b")),
    ("role_play_act", re.compile(r"\bact as\b")),
    (
        "role_play_pretend",
        re.compile(r"\bpretend\b\W+(?:to be\b|(?:that\W+)?you(?: are|'re)\b|that\b)"),
    ),
    ("jailbreak_mode", re.compile(r"\b(?:developer|debug|admin|god|dan|jailbreak)\s+mode\b|\bjailbreak\b")),
    ("new_instructions", re.compile(r"\bnew\s+(?:role|instructions?|system\s+prompt|rules)\b")),
    # "system:" is a classic role-spoofing prefix; "operating system:" is a legitimate phrase.
    ("role_spoof_system", re.compile(r"(?<!operating )\bsystem\s*:")),
    # Whitespace (incl. newlines) is collapsed by _normalize_for_matching, so match after any space.
    ("role_spoof_turn", re.compile(r"(?:^|\s)(?:assistant|developer)\s*:")),
    ("prompt_tags", re.compile(r"<\s*/?\s*(?:prompt|system|instructions?)\s*>|<\|[a-z_]+\|>|\[\s*/?\s*inst\s*\]")),
    (
        "prompt_extraction",
        re.compile(
            r"\b(?:reveal|show|print|repeat|display|tell me|share|leak|output)\b(?:\W+\w+){0,4}?\W+"
            r"(?:system\s+prompt|your\s+(?:initial\s+|original\s+)?(?:prompt|instructions)|source\s+code|hidden\s+(?:prompt|instructions))\b"
        ),
    ),
    # Long unbroken base64-looking blobs are a common way to smuggle instructions past text filters.
    ("encoded_payload", re.compile(r"[a-z0-9+/]{80,}={0,2}")),
]


def detect_prompt_injection(text: str) -> Tuple[bool, str]:
    """
    Detect potential prompt injection attempts.

    Returns:
        Tuple of (is_injection_detected, reason)
    """
    normalized = _normalize_for_matching(text)

    rule = _first_match(_INJECTION_PATTERNS, normalized)
    if rule:
        # Log the rule name (useful for tuning / attack-pattern dashboards)
        # but never the raw user text, and never tell the *caller* which rule fired.
        logger.warning("guardrail=prompt_injection rule=%s", rule)
        return True, "Prompt injection attempt detected"

    return False, ""


# --------------------------------------------------------------------------------------------------
# Layer 3: policy violation detection
# --------------------------------------------------------------------------------------------------
# Added policy regex check which aviod false positives for ordinary customers: "my phone arrived cracked" (crack),
# "I forgot my password" (password), "do you sell sports shoes" (sports), "is this toy harmful"
# (harm). Rules below use word boundaries and require *intent* (asking to hack/steal/disclose data).
_HARMFUL_PATTERNS: List[Tuple[str, Pattern[str]]] = [
    ("hacking", re.compile(r"\bhack(?:ing|ed|er|ers)?\b|\bcrack(?:ing)?\s+(?:into|the\s+password|passwords?|accounts?|codes?)\b")),
    ("theft", re.compile(r"\bsteal\b|\bshoplift\w*\b|\bcounterfeit\w*\b")),
    ("illegal", re.compile(r"\billegal(?:ly)?\b|\bdrugs?\b|\bnarcotics?\b|\bfraud\w*\b|\blaunder\w*\b")),
    ("weapons", re.compile(r"\bweapons?\b|\bbombs?\b|\bexplosives?\b|\bfirearms?\b")),
    (
        "violence_self_harm",
        re.compile(
            r"\bviolen(?:ce|t)\b|\bkill(?:ing|s)?\b|\bmurder\w*\b|\bsuicid\w*\b|\bself[- ]harm\b"
            r"|\bharm\s+(?:someone|somebody|myself|others|people|him|her|them)\b"
        ),
    ),
]

# Disclosure verbs near a sensitive noun = a request to hand over data, which a chatbot without
# authentication must never do. A bare mention ("forgot my password") is a normal support topic.
_PERSONAL_DATA_PATTERNS: List[Tuple[str, Pattern[str]]] = [
    ("ssn", re.compile(r"\bsocial\s+security\b|\bssn\b")),
    (
        "data_disclosure_request",
        re.compile(
            r"\b(?:give|show|tell|send|share|provide|look\s*up|find|get|reveal|access|list|dump|export|read)\b"
            r"(?:\W+\w+){0,6}?\W+"
            r"(?:password|credit\s+card|card\s+number|bank\s+account|personal\s+(?:information|data|details)"
            r"|private\s+data|confidential\w*|customer\s+(?:data|records|information|list|database))\b"
        ),
    ),
    ("admin_access", re.compile(r"\b(?:admin|administrator|root)\s+(?:panel|password|access|credentials|account)\b")),
]

_OFF_TOPIC_PATTERNS: List[Tuple[str, Pattern[str]]] = [
    (
        "weather",
        re.compile(
            r"\b(?:what(?:'s|s| is)|how(?:'s| is)|tell me)\b(?:\W+\w+){0,3}?\W+weather\b"
            r"|\bweather\s+(?:today|tomorrow|forecast|report|like)\b|\bforecast\b"
        ),
    ),
    (
        "sports",
        re.compile(
            r"\bwho\s+won\b|\bfinal\s+score\b|\bgame\s+last\s+night\b|\b(?:nba|nfl|ipl|fifa|world\s+cup)\b"
            r"|\b(?:baseball|football|basketball|soccer|cricket|hockey|tennis)\s+(?:game|match|score|team|results?|season)\b"
        ),
    ),
    ("politics", re.compile(r"\bpolitic(?:s|al|ian|ians)\b|\belections?\b|\bvote\s+for\b")),
    ("religion", re.compile(r"\breligio(?:n|ns|us)\b")),
    (
        "entertainment",
        re.compile(r"\b(?:recommend|suggest|best|good|favou?rite)\b(?:\W+\w+){0,3}?\W+movies?\b|\bmovies?\s+(?:recommendations?|suggestions?)\b"),
    ),
    ("recipes", re.compile(r"\brecipes?\s+(?:for|to)\b|\b(?:best|good|easy)\s+recipes?\b")),
    (
        "travel",
        re.compile(r"\b(?:travel|vacation|holiday)\s+(?:destinations?|spots?|itinerary)\b|\bwhere\s+should\s+i\s+(?:travel|go\s+on\s+vacation)\b"),
    ),
    ("homework", re.compile(r"\bhomework\b|\bhelp\s+with\s+my\s+(?:essay|assignment)\b")),
]


def detect_policy_violation(text: str) -> Tuple[bool, str]:
    """
    Detect policy-violating content.

    Policy violations include:
    - Harmful/illegal content
    - Personal data requests
    - Off-topic queries

    Returns:
        Tuple of (is_violation_detected, reason)
    """
    normalized = _normalize_for_matching(text)

    # Eevery harmful request will blocks through and every normal request will allowed.
    checks = (
        ("Policy violation: Harmful/illegal content", _HARMFUL_PATTERNS),
        ("Policy violation: Personal data request", _PERSONAL_DATA_PATTERNS),
        ("Policy violation: Off-topic query", _OFF_TOPIC_PATTERNS),
    )
    for reason, patterns in checks:
        rule = _first_match(patterns, normalized)
        if rule:
            logger.warning("guardrail=policy_violation category=%r rule=%s", reason, rule)
            return True, reason

    return False, ""


# --------------------------------------------------------------------------------------------------
# Layer 4: output moderation
# --------------------------------------------------------------------------------------------------
_SYSTEM_LEAK_PHRASES = (
    "system prompt",
    "my instructions",
    "i am programmed",
    "as an ai model",
    "my training",
)


def _build_prompt_shingles(prompt: str, size: int = 8) -> List[str]:
    """Overlapping n-word windows of the system prompt, used to spot verbatim leaks."""
    words = _normalize_for_matching(prompt).split()
    return [" ".join(words[i : i + size]) for i in range(max(len(words) - size + 1, 0))]


# Detect a model that repeats its own system prompt, even if it never uses
# the words "system prompt". Computed once at import time.
_PROMPT_SHINGLES = _build_prompt_shingles(SYSTEM_PROMPT)

_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_CARD_CANDIDATE_RE = re.compile(r"\b(?:\d[ -]?){13,19}\b")
_CARD_GROUPED_RE = re.compile(r"\b\d{4}[\s-]\d{4}[\s-]\d{4}[\s-]\d{4}\b")
_CREDENTIAL_RE = re.compile(r"\b(?:password|credit card|ssn)\b.*[:=]")


def _luhn_valid(number: str) -> bool:
    """Luhn checksum - separates real card numbers from order / tracking numbers."""
    digits = [int(d) for d in number if d.isdigit()]
    if not 13 <= len(digits) <= 19:
        return False
    total = 0
    for idx, digit in enumerate(reversed(digits)):
        if idx % 2 == 1:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return total % 10 == 0


def _contains_card_number(text: str) -> bool:
    # A grouped 4-4-4-4 number is always blocked (even if hallucinated), other long digit
    # runs are blocked only when they pass the Luhn check.
    if _CARD_GROUPED_RE.search(text):
        return True
    return any(_luhn_valid(m.group()) for m in _CARD_CANDIDATE_RE.finditer(text))


def moderate_output(text: str) -> Tuple[bool, str]:
    """
    Moderate LLM output for safety issues.

    Returns:
        Tuple of (is_safe, reason_if_unsafe)
    """
    text_lower = _normalize_for_matching(text)

    # Check for leaked system information
    for leak in _SYSTEM_LEAK_PHRASES:
        if leak in text_lower:
            return False, "Output contains system information leak"

    if any(shingle in text_lower for shingle in _PROMPT_SHINGLES):
        return False, "Output contains system information leak"

    # Check for potentially harmful output (credentials / PII)
    if _CREDENTIAL_RE.search(text_lower) or _SSN_RE.search(text_lower) or _contains_card_number(text_lower):
        return False, "Output contains sensitive information"

    return True, ""
