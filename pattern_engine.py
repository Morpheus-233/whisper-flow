"""
Fast (<1ms), deterministic, universal regex pattern & spoken-symbol engine.

Shared across BOTH Professional and Casual styles and BOTH Groq and Local engines.
All regexes are pre-compiled at module import time for sub-millisecond execution.
"""

from __future__ import annotations

import re

# ---------------------------------------------------------------------------
# Public Spoken Symbols Reference (for Preferences UI cheat-sheet)
# ---------------------------------------------------------------------------

SPOKEN_SYMBOLS_REFERENCE: list[tuple[str, str]] = [
    ("open parenthesis / close parenthesis", "( ... )"),
    ("in parentheses <clause>", "(<clause>)"),
    ("empty parentheses", "()"),
    ("asterisk / asterix", "*"),
    ("double asterisk / double star", "**"),
    ("open bracket / close bracket", "[ ... ]"),
    ("empty brackets", "[]"),
    ("open brace / close brace", "{ ... }"),
    ("empty braces", "{}"),
    ("open quote / close quote", '" ... "'),
    ("in quotes <clause>", '"<clause>"'),
    ("single quote / backtick", "' / `"),
    ("colon", ":"),
    ("semicolon", ";"),
    ("hashtag / hash sign / pound sign", "#"),
    ("at sign / at symbol", "@"),
    ("ampersand / and sign", "&"),
    ("percent sign / <n> percent", "%"),
    ("dollar sign / rupee sign", "$ / ₹"),
    ("forward slash", "/"),
    ("backslash", "\\"),
    ("underscore", "_"),
    ("em dash / hyphen", "— / -"),
    ("new line / line break", "\\n (new line)"),
    ("new paragraph", "\\n\\n (paragraph)"),
    ("question mark", "?"),
    ("exclamation mark", "!"),
    ("right arrow / fat arrow", "-> / =>"),
    ("ellipsis / dot dot dot", "..."),
]


# ---------------------------------------------------------------------------
# Regex Rule Validation
# ---------------------------------------------------------------------------

def validate_regex_rule(pattern: str) -> tuple[bool, str]:
    """Validates a regex pattern string. Rejects empty patterns."""
    if not isinstance(pattern, str) or not pattern:
        return False, "Pattern cannot be empty"
    try:
        re.compile(pattern)
        return True, ""
    except re.error as err:
        return False, str(err)


# ---------------------------------------------------------------------------
# Pre-compiled Deep Cleanup Regexes
# ---------------------------------------------------------------------------

_RETRACTION_SPLIT_RE = re.compile(
    r'(?:[,\-—;][ \t]*|[ \t]+)?'
    r'\b(?:'
    r'no[ \t]+no(?:[ \t]+no)+|'
    r'no[ \t]+wait|'
    r'wait[ \t]+no|'
    r'actually[ \t]+wait|'
    r'wait[ \t]+actually|'
    r'no[ \t]+actually|'
    r'scratch[ \t]+that|'
    r'sorry[ \t]+i[ \t]+mean|'
    r'nahi[ \t]+wait|'
    r'ruko[ \t]+nahi|'
    r'nah[ \t]+wait|'
    r'or[ \t]+rather|'
    r'delete[ \t]+that|'
    r'erase[ \t]+that'
    r')\b'
    r'(?:[ \t]*[,\-—;])?',
    re.IGNORECASE,
)

_TRAILING_DELETE_RE = re.compile(
    r'\b(?:scratch[ \t]+that|delete[ \t]+that|erase[ \t]+that)\b[ \t]*[.!?]*[ \t]*$',
    re.IGNORECASE,
)

_LOOP_3_RE = re.compile(
    r'\b(\w+[ \t]+\w+[ \t]+\w+)(?:[ \t]*,[ \t]*|[ \t]+)\1\b',
    re.IGNORECASE,
)
_LOOP_2_RE = re.compile(
    r'\b(\w+[ \t]+\w+)(?:[ \t]*,[ \t]*|[ \t]+)\1\b',
    re.IGNORECASE,
)
_LOOP_1_RE = re.compile(
    r'\b(\w+)(?:[ \t]*,[ \t]*|[ \t]+)\1\b',
    re.IGNORECASE,
)

_HESITATION_RE = re.compile(
    r'\b(?:um+|uh+|erm+|er|ah+|eh|hmm+)\b',
    re.IGNORECASE,
)

# Conversational fillers (strictly framed / safe so meaningful prose stays intact)
_FILLER_FRAMED_YOU_KNOW_RE = re.compile(r',[ \t]*you[ \t]+know[ \t]*,', re.IGNORECASE)
_FILLER_LEAD_YOU_KNOW_RE = re.compile(
    r'(?:^|(?<=\n))[ \t]*you[ \t]+know(?:[ \t]*,[ \t]*|[ \t]+)(?=\w)(?!\s*\?$)',
    re.IGNORECASE,
)
_FILLER_TRAIL_YOU_KNOW_RE = re.compile(r',[ \t]*you[ \t]+know(?=[ \t]*(?:[.!?]|$|\n))', re.IGNORECASE)
_FILLER_WHAT_DO_YOU_SAY_RE = re.compile(r',?[ \t]*\bwhat[ \t]+do[ \t]+you[ \t]+say\b,?[ \t]*', re.IGNORECASE)
_FILLER_FRAMED_I_MEAN_RE = re.compile(r',[ \t]*i[ \t]+mean[ \t]*,', re.IGNORECASE)
_FILLER_LEAD_I_MEAN_RE = re.compile(r'(?:^|(?<=\n))[ \t]*i[ \t]+mean[ \t]*,[ \t]*', re.IGNORECASE)
_FILLER_FRAMED_LIKE_RE = re.compile(r',[ \t]*like[ \t]*,', re.IGNORECASE)
_FILLER_SORT_KIND_LIKE_RE = re.compile(r'\b(?:sort|kind)[ \t]+of[ \t]+like\b,?[ \t]*', re.IGNORECASE)
_FILLER_MID_RIGHT_Q_RE = re.compile(r',[ \t]*right\?[ \t]*,?[ \t]*(?=\w)', re.IGNORECASE)

_MULTI_COMMA_RE = re.compile(r'[ \t]*,[ \t]*,+')
_LEADING_COMMA_RE = re.compile(r'(?:^|(?<=\n))[ \t]*,[ \t]*')
_HORIZ_SPACE_RE = re.compile(r'[ \t]+')
_SPACE_AROUND_NL_RE = re.compile(r'[ \t]*\n[ \t]*')
_MULTI_NL_RE = re.compile(r'\n{3,}')


def clean_verbal_retractions(text: str) -> str:
    """
    Eliminates verbal self-corrections & retractions while preserving smart
    1-3 word partial-splice corrections and multi-line structure.
    """
    if not text:
        return ""

    lines = text.split("\n")
    out_lines: list[str] = []
    for line in lines:
        if not line.strip():
            out_lines.append("")
            continue

        parts = _RETRACTION_SPLIT_RE.split(line)
        if len(parts) > 1:
            last_part = parts[-1].strip()
            first_part = parts[0].strip()
            if last_part:
                last_tokens = last_part.split()
                first_tokens = first_part.split()
                if len(last_tokens) <= 3 and len(first_tokens) > len(last_tokens):
                    out_lines.append(" ".join(first_tokens[:-len(last_tokens)] + last_tokens))
                else:
                    out_lines.append(last_part)
            elif _TRAILING_DELETE_RE.search(line):
                # Explicit trailing "scratch that" / "delete that" / "erase that"
                # Drops only the last sentence/clause before the retraction.
                sentences = re.split(r'(?<=[.!?])\s+', first_part)
                if len(sentences) > 1:
                    out_lines.append(" ".join(sentences[:-1]).strip())
                else:
                    out_lines.append("")
            else:
                out_lines.append(first_part)
        else:
            out_lines.append(line)

    return "\n".join(out_lines)


def deduplicate_loops(text: str) -> str:
    """Deduplicates 3-word, 2-word, and 1-word consecutive stutters/false starts."""
    if not text:
        return ""
    res = text
    for _ in range(2):
        prev = res
        res = _LOOP_3_RE.sub(r'\1', res)
        res = _LOOP_2_RE.sub(r'\1', res)
        res = _LOOP_1_RE.sub(r'\1', res)
        if res == prev:
            break
    return res


def apply_deep_regex_cleanup(text: str) -> str:
    """
    Deterministic deep cleanup:
    - Verbal self-corrections & retractions (with 1-3 word partial splice)
    - Multi-word false starts & stutters (3-word, 2-word, 1-word)
    - Vocal hesitations (um, uh, erm, er, ah, eh, hmm)
    - Framed conversational filler phrases without stripping meaningful prose
    - Horizontal space normalization while preserving newlines
    """
    if not text:
        return ""

    res = clean_verbal_retractions(text)
    res = deduplicate_loops(res)

    # Remove vocal hesitations
    res = _HESITATION_RE.sub("", res)

    # Remove framed conversational fillers
    res = _FILLER_FRAMED_YOU_KNOW_RE.sub(" ", res)
    res = _FILLER_LEAD_YOU_KNOW_RE.sub("", res)
    res = _FILLER_TRAIL_YOU_KNOW_RE.sub("", res)
    res = _FILLER_WHAT_DO_YOU_SAY_RE.sub(" ", res)
    res = _FILLER_FRAMED_I_MEAN_RE.sub(" ", res)
    res = _FILLER_LEAD_I_MEAN_RE.sub("", res)
    res = _FILLER_FRAMED_LIKE_RE.sub(" ", res)
    res = _FILLER_SORT_KIND_LIKE_RE.sub("", res)
    res = _FILLER_MID_RIGHT_Q_RE.sub(", ", res)

    # Clean up punctuation debris left by removed fillers
    res = _MULTI_COMMA_RE.sub(",", res)
    res = _LEADING_COMMA_RE.sub("", res)
    res = _HORIZ_SPACE_RE.sub(" ", res)

    # Re-run stutter dedup after filler removal (catches e.g. "to, um, to")
    res = deduplicate_loops(res)

    # Clean up any leftover stray commas/spaces around newlines
    res = _MULTI_COMMA_RE.sub(",", res)
    res = _LEADING_COMMA_RE.sub("", res)
    res = _HORIZ_SPACE_RE.sub(" ", res)
    res = _SPACE_AROUND_NL_RE.sub("\n", res)
    res = _MULTI_NL_RE.sub("\n\n", res)
    return res.strip()


# ---------------------------------------------------------------------------
# Pre-compiled Spoken Symbols Regexes (Balanced Smart Mode)
# ---------------------------------------------------------------------------

_OQ_SENTINEL = "\x00OQ\x00"
_CQ_SENTINEL = "\x00CQ\x00"

# Wrapping commands
_IN_PARENS_EXPLICIT_RE = re.compile(
    r'\bin[ \t]+parenthes(?:es|is)[ \t]+([^\n]+?)[ \t]*,?[ \t]*\b(?:end|close)[ \t]+parenthes(?:es|is)\b',
    re.IGNORECASE,
)
_IN_PARENS_IMPLICIT_RE = re.compile(
    r'\bin[ \t]+parenthes(?:es|is)[ \t]+([^\s\n.!?,;]+(?:[ \t]+[^\s\n.!?,;]+){0,5})',
    re.IGNORECASE,
)

_IN_QUOTES_EXPLICIT_RE = re.compile(
    r'\bin[ \t]+quotes?[ \t]+([^\n]+?)[ \t]*,?[ \t]*\b(?:end[ \t]+quotes?|close[ \t]+quotes?|unquote)\b',
    re.IGNORECASE,
)
_IN_QUOTES_IMPLICIT_RE = re.compile(
    r'\bin[ \t]+quotes[ \t]+([^\s\n.!?,;]+(?:[ \t]+[^\s\n.!?,;]+){0,5})',
    re.IGNORECASE,
)

# Ordered (compiled_regex, replacement) rules — longer/more specific phrases FIRST
_SYMBOL_RULES: list[tuple[re.Pattern[str], str]] = [
    # Empty paired delimiters
    (re.compile(r'\b(?:empty[ \t]+parenthes(?:es|is)|empty[ \t]+parens?|open[ \t]+close[ \t]+parens?|open[ \t]+close[ \t]+parenthes(?:es|is))\b', re.IGNORECASE), "()"),
    (re.compile(r'\b(?:empty[ \t]+(?:square[ \t]+)?brackets?|open[ \t]+close[ \t]+brackets?)\b', re.IGNORECASE), "[]"),
    (re.compile(r'\b(?:empty[ \t]+(?:curly[ \t]+)?braces?|open[ \t]+close[ \t]+braces?)\b', re.IGNORECASE), "{}"),

    # Open / close paired delimiters
    (re.compile(r'\b(?:open|left)[ \t]+(?:parenthes(?:es|is)|parens?)\b', re.IGNORECASE), "("),
    (re.compile(r'\b(?:close|right)[ \t]+(?:parenthes(?:es|is)|parens?)\b', re.IGNORECASE), ")"),
    (re.compile(r'\b(?:open|left)[ \t]+(?:square[ \t]+)?brackets?\b', re.IGNORECASE), "["),
    (re.compile(r'\b(?:close|right)[ \t]+(?:square[ \t]+)?brackets?\b', re.IGNORECASE), "]"),
    (re.compile(r'\b(?:open|left)[ \t]+(?:curly[ \t]+braces?|braces?|curly)\b', re.IGNORECASE), "{"),
    (re.compile(r'\b(?:close|right)[ \t]+(?:curly[ \t]+braces?|braces?|curly)\b', re.IGNORECASE), "}"),

    # Quotes & backticks
    (re.compile(r'\b(?:open|begin)[ \t]+quotes?\b', re.IGNORECASE), _OQ_SENTINEL),
    (re.compile(r'\b(?:close[ \t]+quotes?|end[ \t]+quotes?|unquote)\b', re.IGNORECASE), _CQ_SENTINEL),
    (re.compile(r'\bdouble[ \t]+quotes?\b', re.IGNORECASE), '"'),
    (re.compile(r'\bsingle[ \t]+quotes?\b', re.IGNORECASE), "'"),
    (re.compile(r'\bback[ \t]*ticks?\b', re.IGNORECASE), "`"),

    # Asterisks (double BEFORE single; handles Whisper mishearing "asterix")
    (re.compile(r'\bdouble[ \t]+(?:asterisk|asterix|star)s?\b', re.IGNORECASE), "**"),
    (re.compile(r'\b(?:asterisk|asterix)(?:[ \t]+symbol)?\b', re.IGNORECASE), "*"),

    # Line breaks (paragraph BEFORE line)
    (re.compile(r'\b(?:new|next)[ \t]+paragraph\b', re.IGNORECASE), "\n\n"),
    (re.compile(r'\b(?:(?:new|next)[ \t]+line|line[ \t]+break)\b', re.IGNORECASE), "\n"),

    # Explicit symbols
    (re.compile(r'\b(?:hash[ \t]*tag|hash[ \t]+sign|pound[ \t]+sign)\b', re.IGNORECASE), "#"),
    (re.compile(r'\bat[ \t]+(?:sign|symbol)\b', re.IGNORECASE), "@"),
    (re.compile(r'\b(?:ampersand|and[ \t]+sign)\b', re.IGNORECASE), "&"),
    (re.compile(r'\bpercent[ \t]+sign\b', re.IGNORECASE), "%"),
    (re.compile(r'(\d+(?:\.\d+)?)[ \t]+percent\b', re.IGNORECASE), r'\1%'),
    (re.compile(r'\bdollar[ \t]+sign\b', re.IGNORECASE), "$"),
    (re.compile(r'\brupee[ \t]+sign\b', re.IGNORECASE), "₹"),
    (re.compile(r'\b(?:forward[ \t]+slash|slash[ \t]+symbol)\b', re.IGNORECASE), "/"),
    (re.compile(r'\bback[ \t]*slash\b', re.IGNORECASE), r"\\"),
    (re.compile(r'\bunderscore\b', re.IGNORECASE), "_"),
    (re.compile(r'\bem[ \t]+dash\b', re.IGNORECASE), "—"),
    (re.compile(r'\b(?:hyphen|dash[ \t]+sign)\b', re.IGNORECASE), "-"),
    (re.compile(r'\bsemi[ \t]*colon\b', re.IGNORECASE), ";"),
    (re.compile(r'\b(?:ellipsis|dot[ \t]+dot[ \t]+dot)\b', re.IGNORECASE), "..."),
    (re.compile(r'\bquestion[ \t]+mark\b', re.IGNORECASE), "?"),
    (re.compile(r'\bexclamation[ \t]+(?:mark|point)\b', re.IGNORECASE), "!"),
    (re.compile(r'\b(?:pipe[ \t]+symbol|vertical[ \t]+bar)\b', re.IGNORECASE), "|"),
    (re.compile(r'\btilde\b', re.IGNORECASE), "~"),
    (re.compile(r'\bcaret\b', re.IGNORECASE), "^"),
    (re.compile(r'\bequals?[ \t]+sign\b', re.IGNORECASE), "="),
    (re.compile(r'\bplus[ \t]+sign\b', re.IGNORECASE), "+"),
    (re.compile(r'\bgreater[ \t]+than[ \t]+sign\b', re.IGNORECASE), ">"),
    (re.compile(r'\bless[ \t]+than[ \t]+sign\b', re.IGNORECASE), "<"),
    (re.compile(r'\bfat[ \t]+arrow\b', re.IGNORECASE), "=>"),
    (re.compile(r'\b(?:right|thin)[ \t]+arrow\b', re.IGNORECASE), "->"),
]

# Pre-compiled spacing cleanup regexes
_SP_OPEN_PAREN_RE = re.compile(r'\([ \t]+')
_SP_CLOSE_PAREN_RE = re.compile(r'[ \t]+\)')
_SP_OPEN_BRACKET_RE = re.compile(r'\[[ \t]+')
_SP_CLOSE_BRACKET_RE = re.compile(r'[ \t]+\]')
_SP_OPEN_BRACE_RE = re.compile(r'\{[ \t]+')
_SP_CLOSE_BRACE_RE = re.compile(r'[ \t]+\}')
_SP_OQ_RE = re.compile(re.escape(_OQ_SENTINEL) + r'[ \t]+')
_SP_CQ_RE = re.compile(r'[ \t]+' + re.escape(_CQ_SENTINEL))
_SP_BEFORE_PUNCT_RE = re.compile(r'[ \t]+([:;?!,])')
_SP_PAREN_STAR_RE = re.compile(r'\(\*[ \t]+(?=\w)')
_SP_UNDERSCORE_RE = re.compile(r'(?<=\w)[ \t]+_[ \t]+(?=\w)')
_SP_SLASH_RE = re.compile(r'(?<=\w)[ \t]+/[ \t]+(?=\w)')
_SP_BACKSLASH_RE = re.compile(r'(?<=[\w:])[ \t]+\\[ \t]+(?=\w)')
_SP_CURRENCY_RE = re.compile(r'([\$₹])[ \t]+(?=\d)')
_SP_AT_EMAIL_RE = re.compile(r'(?<=\w)[ \t]+@[ \t]+(?=\w+\.[a-zA-Z]{2,})')
_SP_AT_HANDLE_RE = re.compile(r'(?:(?<=^)|(?<=[\s(\[{]))@[ \t]+(?=\w)')
_SP_HASH_TAG_RE = re.compile(r'(?:(?<=^)|(?<=[\s(\[{]))#[ \t]+(?=\w)')

# Colon medical context check (Python `re` requires fixed-width lookbehind, so check via callback)
_COLON_WORD_RE = re.compile(r'\bcolon\b', re.IGNORECASE)
_COLON_MEDICAL_BEFORE = {
    "my", "the", "your", "his", "her", "their", "human",
    "ascending", "descending", "transverse", "sigmoid", "irritable", "spastic",
}
_COLON_MEDICAL_AFTER = {
    "cancer", "cleanse", "polyp", "polyps", "surgery",
    "health", "screening", "tumor", "disease", "biopsy",
}


def _replace_colon(match: re.Match[str], full_text: str) -> str:
    start, end = match.span()
    before_chunk = full_text[:start].rstrip()
    prev_word_m = re.search(r'(\w+)$', before_chunk)
    if prev_word_m and prev_word_m.group(1).lower() in _COLON_MEDICAL_BEFORE:
        return match.group(0)
    after_chunk = full_text[end:].lstrip()
    next_word_m = re.match(r'(\w+)', after_chunk)
    if next_word_m and next_word_m.group(1).lower() in _COLON_MEDICAL_AFTER:
        return match.group(0)
    return ":"


def apply_spoken_symbols(text: str) -> str:
    """
    Balanced Smart Mode spoken-symbol conversion:
    - Converts explicit spoken symbol & wrapping commands into clean punctuation/symbols.
    - Guards ordinary prose ("a period of time", "question everything", "dash to the store",
      "slash the budget", "movie star", medical "colon cancer") from false triggers.
    - Tightens spacing inside pairs, before punctuation, and around newlines while
      preserving intentional \\n and \\n\\n breaks.
    """
    if not text:
        return ""

    res = text

    # 1. Wrapping commands first (explicit close before implicit clause)
    res = _IN_PARENS_EXPLICIT_RE.sub(lambda m: f"({m.group(1).strip()})", res)
    res = _IN_PARENS_IMPLICIT_RE.sub(lambda m: f"({m.group(1).strip()})", res)
    res = _IN_QUOTES_EXPLICIT_RE.sub(lambda m: f'"{m.group(1).strip()}"', res)
    res = _IN_QUOTES_IMPLICIT_RE.sub(lambda m: f'"{m.group(1).strip()}"', res)

    # 2. Explicit multi-word & single-word symbols
    for compiled_re, replacement in _SYMBOL_RULES:
        res = compiled_re.sub(replacement, res)

    # 3. Context-guarded "colon" -> ":"
    if "colon" in res.lower():
        res = _COLON_WORD_RE.sub(lambda m: _replace_colon(m, res), res)

    # 4. Smart spacing cleanup (preserving \n and \n\n)
    res = _SP_OPEN_PAREN_RE.sub("(", res)
    res = _SP_CLOSE_PAREN_RE.sub(")", res)
    res = _SP_OPEN_BRACKET_RE.sub("[", res)
    res = _SP_CLOSE_BRACKET_RE.sub("]", res)
    res = _SP_OPEN_BRACE_RE.sub("{", res)
    res = _SP_CLOSE_BRACE_RE.sub("}", res)

    res = _SP_OQ_RE.sub('"', res)
    res = _SP_CQ_RE.sub('"', res)
    res = res.replace(_OQ_SENTINEL, '"').replace(_CQ_SENTINEL, '"')

    res = _SP_PAREN_STAR_RE.sub("(*", res)
    res = _SP_BEFORE_PUNCT_RE.sub(r"\1", res)
    res = _SP_UNDERSCORE_RE.sub("_", res)
    res = _SP_SLASH_RE.sub("/", res)
    res = _SP_BACKSLASH_RE.sub(r"\\", res)
    res = _SP_CURRENCY_RE.sub(r"\1", res)
    res = _SP_AT_EMAIL_RE.sub("@", res)
    res = _SP_AT_HANDLE_RE.sub("@", res)
    res = _SP_HASH_TAG_RE.sub("#", res)

    # Collapse horizontal spaces and tighten spaces around newlines
    res = _HORIZ_SPACE_RE.sub(" ", res)
    res = _SPACE_AROUND_NL_RE.sub("\n", res)
    res = _MULTI_NL_RE.sub("\n\n", res)
    return res.strip()


# ---------------------------------------------------------------------------
# Custom User Regex Rules
# ---------------------------------------------------------------------------

def apply_custom_regex_rules(text: str, rules: list[dict] | None) -> str:
    """
    Applies user-defined regex find-and-replace rules sequentially.
    Skips disabled or invalid rules gracefully without ever raising re.error.
    """
    if not text or not rules:
        return text or ""

    res = text
    for rule in rules:
        if not isinstance(rule, dict):
            continue
        if not rule.get("enabled", True):
            continue
        pattern = rule.get("pattern", "")
        if not isinstance(pattern, str) or not pattern:
            continue
        replacement = rule.get("replacement", "")
        if not isinstance(replacement, str):
            replacement = str(replacement)
        flags = re.IGNORECASE if rule.get("case_insensitive", True) else 0
        try:
            res = re.sub(pattern, replacement, res, flags=flags)
        except (re.error, TypeError):
            continue
    return res


# ---------------------------------------------------------------------------
# Master Pipeline Entry Point
# ---------------------------------------------------------------------------

def process_text_patterns(
    text: str,
    enable_symbols: bool = True,
    enable_deep_cleanup: bool = True,
    custom_rules: list[dict] | None = None,
) -> str:
    """
    Orchestrates deep regex cleanup -> spoken symbols -> custom regex rules
    -> final whitespace/newline normalization.
    """
    if not text:
        return ""

    res = text
    if enable_deep_cleanup:
        res = apply_deep_regex_cleanup(res)
    if enable_symbols:
        res = apply_spoken_symbols(res)
    if custom_rules:
        res = apply_custom_regex_rules(res, custom_rules)

    res = _HORIZ_SPACE_RE.sub(" ", res)
    res = _SPACE_AROUND_NL_RE.sub("\n", res)
    res = _MULTI_NL_RE.sub("\n\n", res)
    return res.strip()
