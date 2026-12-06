"""Custom Kitty hints marker for paths (CJK/em-dash safe + space-path aware).

Defines only `mark()`, leaving Kitty's built-in `--type path` and `--program`
dispatch untouched.
"""

import os
import re

CJK_EXCL = r"，。、：；！？（）【】《》「」『』〔〕〈〉“”‘’—–―…～"
WEB_URL_RE = re.compile(rf"(?:https?|ftp|mailto)://[^\s\)\]>'\"`{CJK_EXCL}]+")
FILE_URL_RE = re.compile(rf"file://[^\s\)\]>'\"`{CJK_EXCL}]+")

# Absolute or home-prefixed path start (used for space-containing path detection).
ABS_START_RE = re.compile(
    r"(?:(?<=^)|(?<=[\s(\[{'\"`*│┃|：，。、—–―（【《「『“‘]))"
    r"(~?/[^\s\)\]>'\"`,;（）【】《》「」『』—–―…\n]+)"
)
SPACE_STOP_RE = re.compile(r"(?:  |\t|\n|[`'\")\]>）】》」』]|(?=[（【《「『—–―…]))")

# Main path matcher: excludes CJK punctuation, em/en dashes, ellipsis, and quotes.
EXTS = (
    "md|markdown|mmd|html|htm|svg|png|jpg|jpeg|gif|webp|avif|txt|toml|yaml|yml|"
    "json|lua|sh|py|go|rs|ts|tsx|js|jsx|conf|log|csv|sql|css|scss|vue|svelte|"
    "c|cc|cpp|h|hpp|java|kt|rb|php|xml|ini|env|lock|diff|patch"
)
LINE_OPT = r"(?::\d+(?::\d+|-\d+)?)?(?:#L?\d+(?:-L?\d+)?)?"
PATH_RE = re.compile(
    "|".join(
        [
            rf"(?<![A-Za-z0-9_.<-])(?:~|\.{1,2})?/[A-Za-z0-9_.@-][^\s\)\]>'\"`,;{CJK_EXCL}]*",
            rf"(?<![A-Za-z0-9_.<\u4e00-\u9fff-])(?:~|\.{1,2})?/[^\s\)\]>'\"`,;{CJK_EXCL}/][^\s\)\]>'\"`,;{CJK_EXCL}]*",
            rf"(?<![A-Za-z0-9_./@-])[A-Za-z0-9_.@-][A-Za-z0-9_.@\u4e00-\u9fff-]*(?:/[A-Za-z0-9_.@\u4e00-\u9fff-]+)+{LINE_OPT}",
            rf"(?<![A-Za-z0-9_./@-])([A-Za-z0-9_.-]+\.(?:{EXTS})){LINE_OPT}(?![A-Za-z0-9_]|\.[A-Za-z0-9_])",
        ]
    )
)

LINE_SUFFIX_RE = re.compile(r"(?:#L?\d+(?:-L?\d+)?|:\d+(?::\d+|-\d+)?)$")
ASCII_EXT_THEN_CJK_RE = re.compile(
    rf"^(.+\.(?:{EXTS}){LINE_OPT})([\u4e00-\u9fff，。、：；！？].*|--[^\x00-\x7f].*)$"
)
TRAILING_DASH_NONASCII_RE = re.compile(r"--[^\x00-\x7f][^/]*$")
TRAILING_TRIM_CHARS = ".,;:*`'\""
TRAILING_CJK_PUNCT = "，。、：；！？"


def _flatten_soft_wraps(text):
    """Strip Kitty soft-wrap markers (\\0 and \\r) while keeping a map back to original indices."""
    chars = []
    idx_map = []
    for i, ch in enumerate(text):
        if ch in ("\0", "\r"):
            continue
        chars.append(ch)
        idx_map.append(i)
    return "".join(chars), idx_map


def _overlaps(claimed, s, e):
    for cs, ce in claimed:
        if s < ce and e > cs:
            return True
    return False


def _make_exists_cache():
    cache = {}

    def exists(path):
        if path in cache:
            return cache[path]
        res = os.path.exists(path)
        cache[path] = res
        return res

    return exists


def _trim_span(flat, s, e, exists):
    """Trim trailing prose punctuation or glued CJK prose after ASCII extensions."""
    while e > s and flat[e - 1] in TRAILING_TRIM_CHARS:
        e -= 1
    while s < e and flat[s] in "*`'\"":
        s += 1
    tok = flat[s:e]
    # Trim glued `--中文` or `SKILL.md能直接看到` when the untrimmed path does not exist on disk.
    m = ASCII_EXT_THEN_CJK_RE.match(tok)
    if m:
        expanded = os.path.expanduser(LINE_SUFFIX_RE.sub("", tok))
        if not exists(expanded):
            e = s + len(m.group(1))
            tok = flat[s:e]
    # Trim trailing `--<non-ASCII>` (without crossing '/') when not part of an existing path.
    m2 = TRAILING_DASH_NONASCII_RE.search(tok)
    if m2:
        expanded = os.path.expanduser(LINE_SUFFIX_RE.sub("", tok))
        if not exists(expanded):
            e = s + m2.start()
    return s, e


def _existing_abs_path(candidate, exists):
    stripped = LINE_SUFFIX_RE.sub("", candidate).rstrip(TRAILING_TRIM_CHARS)
    if not stripped:
        return False
    exp = os.path.expanduser(stripped)
    if not os.path.isabs(exp):
        return False
    return exists(exp)


def mark(text, args, Mark, extra_cli_args, *a):
    flat, idx_map = _flatten_soft_wraps(text)
    if not flat:
        return

    min_len = getattr(args, "minimum_match_length", 3) or 3
    exists = _make_exists_cache()
    claimed = []
    spans = []

    # 0. Exclude web URLs so domains/paths inside https://... aren't partially marked as file paths.
    for m in WEB_URL_RE.finditer(flat):
        claimed.append((m.start(), m.end()))

    # 1. file:// URLs
    for m in FILE_URL_RE.finditer(flat):
        s, e = _trim_span(flat, m.start(), m.end(), exists)
        if e - s >= min_len and not _overlaps(claimed, s, e):
            claimed.append((s, e))
            spans.append((s, e))

    # 2. Existing space-containing absolute/home paths (e.g. Google Drive / My Drive + CJK spaces).
    for m in ABS_START_RE.finditer(flat):
        s = m.start(1)
        if _overlaps(claimed, s, m.end(1)):
            continue
        rest = flat[s:]
        stop = SPACE_STOP_RE.search(rest)
        segment = rest[: stop.start()] if stop else rest
        if " " not in segment:
            continue
        tokens = segment.split(" ")[:16]
        # Fast-reject if the parent directory of the first token does not exist.
        first_parent = os.path.dirname(os.path.expanduser(tokens[0]))
        if not first_parent or not exists(first_parent):
            continue
        for k in range(len(tokens), 1, -1):
            trial = " ".join(tokens[:k])
            e = s + len(trial)
            ts, te = _trim_span(flat, s, e, exists)
            if te <= ts or _overlaps(claimed, ts, te):
                continue
            if _existing_abs_path(flat[ts:te], exists):
                claimed.append((ts, te))
                spans.append((ts, te))
                break
            # Fallback: strip trailing CJK sentence punctuation (e.g. `.../doc.md。`).
            te_cjk = te
            while te_cjk > ts and flat[te_cjk - 1] in TRAILING_CJK_PUNCT:
                te_cjk -= 1
            if te_cjk < te and not _overlaps(claimed, ts, te_cjk) and _existing_abs_path(flat[ts:te_cjk], exists):
                claimed.append((ts, te_cjk))
                spans.append((ts, te_cjk))
                break

    # 3. Standard paths (absolute/home, ASCII-initial relative with '/', and bare filenames).
    for m in PATH_RE.finditer(flat):
        s, e = _trim_span(flat, m.start(), m.end(), exists)
        if e - s < min_len:
            continue
        tok = flat[s:e]
        if tok.strip("/~.") == "":
            continue
        if _overlaps(claimed, s, e):
            continue
        claimed.append((s, e))
        spans.append((s, e))

    spans.sort(key=lambda x: x[0])
    for idx, (fs, fe) in enumerate(spans):
        orig_start = idx_map[fs]
        orig_end = idx_map[fe - 1] + 1
        mark_text = flat[fs:fe]
        yield Mark(idx, orig_start, orig_end, mark_text, {})
