"""Custom Kitty hints marker for paths (CJK/em-dash safe + space-path aware).

Defines only `mark()`, leaving Kitty's built-in `--type path` and `--program`
dispatch untouched.
"""

from itertools import product
import os
import re

CJK_EXCL = r"，。、：；！？（）【】《》「」『』〔〕〈〉“”‘’—–―…～"
QMARK_IN_PATH = r"？(?=\.[A-Za-z0-9]|/)"
WEB_URL_RE = re.compile(rf"(?:https?|ftp|mailto)://[^\s\)\]>'\"`{CJK_EXCL}]+")
FILE_URL_RE = re.compile(rf"file://(?:[^\s\)\]>'\"`{CJK_EXCL}]|{QMARK_IN_PATH})+")

# Absolute or home-prefixed path start (used for space-containing / wrapped path detection).
ABS_START_RE = re.compile(
    r"(?:(?<=^)|(?<=[\s(\[{'\"`*│┃|：，。、—–―（【《「『“‘]))"
    r"(~?/[^\s\)\]>'\"`,;（）【】《》「」『』—–―…\n]+)"
)
LEFT_GUTTER_RE = re.compile(r"^(?:[ \t│┃┆┇┊┋|]+|[-•·>](?=[ \t]))+")
RIGHT_GUTTER_RE = re.compile(r"[ \t│┃┆┇┊┋|]+$")
BOX_DIVIDER_RE = re.compile(r"[│┃┆┇┊┋]")
LINE_STOP_RE = re.compile(r"(?:  |\t|[`'\")\]>）】》」』]|(?=[（【《「『—–―…]))")
MAX_WRAP_LINES = 4

# Main path matcher: excludes CJK punctuation, em/en dashes, ellipsis, and quotes,
# while allowing fullwidth `？` immediately before an extension or `/` (e.g. `问题？.md`).
EXTS = (
    "md|markdown|mmd|html|htm|svg|png|jpg|jpeg|gif|webp|avif|txt|toml|yaml|yml|"
    "json|lua|sh|py|go|rs|ts|tsx|js|jsx|conf|log|csv|sql|css|scss|vue|svelte|"
    "c|cc|cpp|h|hpp|java|kt|rb|php|xml|ini|env|lock|diff|patch"
)
LINE_OPT = r"(?::\d+(?::\d+|-\d+)?)?(?:#L?\d+(?:-L?\d+)?)?"
PATH_RE = re.compile(
    "|".join(
        [
            rf"(?<![A-Za-z0-9_.<-])(?:~|\.{1,2})?/[A-Za-z0-9_.@-](?:[^\s\)\]>'\"`,;{CJK_EXCL}]|{QMARK_IN_PATH})*",
            rf"(?<![A-Za-z0-9_.<\u4e00-\u9fff-])(?:~|\.{1,2})?/(?:[^\s\)\]>'\"`,;{CJK_EXCL}/]|{QMARK_IN_PATH})(?:[^\s\)\]>'\"`,;{CJK_EXCL}]|{QMARK_IN_PATH})*",
            rf"(?<![A-Za-z0-9_./@-])[A-Za-z0-9_.@-][A-Za-z0-9_.@\u4e00-\u9fff-]*(?:/(?:[A-Za-z0-9_.@\u4e00-\u9fff-]|{QMARK_IN_PATH})+)+{LINE_OPT}",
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
    """Strip Kitty soft-wrap markers (\\0 and \\r) while keeping a map back to original indices.

    Also collapses extra padding spaces straddling a soft-wrap boundary (e.g. `AI   \\r可`
    or `AI \\r 可`) down to a single space so space-path detection is not cut early.
    """
    chars = []
    idx_map = []
    just_wrapped = False
    for i, ch in enumerate(text):
        if ch in ("\0", "\r"):
            while len(chars) >= 2 and chars[-1] == " " and chars[-2] == " ":
                chars.pop()
                idx_map.pop()
            just_wrapped = True
            continue
        if just_wrapped and ch == " " and chars and chars[-1] == " ":
            continue
        just_wrapped = False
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


def _collect_wrapped_pieces(flat, s):
    """Collect up to MAX_WRAP_LINES line segments starting at flat[s] across hard wraps."""
    pieces = []
    pos = s
    n = len(flat)
    for line_idx in range(MAX_WRAP_LINES):
        nl = flat.find("\n", pos)
        line_end = nl if nl != -1 else n
        raw_line = flat[pos:line_end]

        if line_idx > 0:
            gm = LEFT_GUTTER_RE.match(raw_line)
            if gm:
                pos += gm.end()
                raw_line = flat[pos:line_end]
            if not raw_line:
                break

        bm = BOX_DIVIDER_RE.search(raw_line)
        content = raw_line[: bm.start()] if bm else raw_line
        trimmed = RIGHT_GUTTER_RE.sub("", content)
        if not trimmed:
            break

        stop = LINE_STOP_RE.search(trimmed)
        if stop:
            seg = trimmed[: stop.start()].rstrip(" ")
            if seg:
                pieces.append((seg, pos, pos + len(seg)))
            break

        pieces.append((trimmed, pos, pos + len(trimmed)))
        if nl == -1:
            break
        pos = nl + 1
    return pieces


def _match_joined_pieces(pieces, seps, claimed, exists, min_end_idx=0):
    """Test space-delimited prefixes of joined line pieces against existing disk paths."""
    joined_parts = []
    jmap = []
    piece_j_ranges = []
    cur_j = 0
    for i, (seg, pfs, pfe) in enumerate(pieces):
        if i > 0 and seps[i - 1]:
            joined_parts.append(seps[i - 1])
            jmap.append(pieces[i - 1][2] - 1)
            cur_j += 1
        j_start = cur_j
        joined_parts.append(seg)
        jmap.extend(range(pfs, pfe))
        cur_j += len(seg)
        piece_j_ranges.append((j_start, cur_j, pfs, pfe))
    joined = "".join(joined_parts)

    tokens = joined.split(" ")[:24]
    token_ends = []
    pos = 0
    for tok in tokens:
        pos += len(tok)
        token_ends.append(pos)
        pos += 1

    for k in range(len(tokens), 0, -1):
        end_j = token_ends[k - 1]
        if end_j <= min_end_idx:
            break
        ts_j, te_j = _trim_span(joined, 0, end_j, exists)
        if te_j <= ts_j or te_j <= min_end_idx:
            continue
        matched_text = None
        matched_end_j = te_j
        if _existing_abs_path(joined[ts_j:te_j], exists):
            matched_text = joined[ts_j:te_j]
        else:
            te_cjk = te_j
            while te_cjk > ts_j and joined[te_cjk - 1] in TRAILING_CJK_PUNCT:
                te_cjk -= 1
            if (
                te_cjk < te_j
                and te_cjk > min_end_idx
                and _existing_abs_path(joined[ts_j:te_cjk], exists)
            ):
                matched_text = joined[ts_j:te_cjk]
                matched_end_j = te_cjk
        if matched_text is not None:
            seg_claims = []
            for js, je, pfs, _pfe in piece_j_ranges:
                a = max(ts_j, js)
                b = min(matched_end_j, je)
                if a < b:
                    seg_claims.append((pfs + (a - js), pfs + (b - js)))
            if not seg_claims or any(_overlaps(claimed, cs, ce) for cs, ce in seg_claims):
                continue
            return jmap[ts_j], jmap[matched_end_j - 1] + 1, matched_text, seg_claims
    return None


def _match_abs_wrapped_or_space(flat, s, claimed, exists):
    """Resolve an existing absolute/home path across hard wraps or spaces."""
    pieces = _collect_wrapped_pieces(flat, s)
    if not pieces:
        return None
    # Try longest multi-line wrap first so a wrapped file beats its parent directory on line 1.
    for line_count in range(len(pieces), 1, -1):
        sub = pieces[:line_count]
        for seps in product((" ", ""), repeat=line_count - 1):
            min_end_idx = sum(len(seg) for seg, _, _ in sub[:-1]) + sum(len(x) for x in seps)
            hit = _match_joined_pieces(sub, seps, claimed, exists, min_end_idx=min_end_idx)
            if hit:
                return hit
    # Single-line fallback: only needed for space-containing paths or fullwidth `？` paths.
    seg0 = pieces[0][0]
    if " " in seg0 or "？" in seg0:
        return _match_joined_pieces(pieces[:1], (), claimed, exists, min_end_idx=0)
    return None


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
            spans.append((s, e, flat[s:e]))

    # 2. Existing space-containing or hard-wrapped absolute/home paths (e.g. Google Drive + CJK).
    for m in ABS_START_RE.finditer(flat):
        s = m.start(1)
        if _overlaps(claimed, s, m.end(1)):
            continue
        # Fast-reject if the parent directory of the first token does not exist.
        first_parent = os.path.dirname(os.path.expanduser(m.group(1)))
        if not first_parent or not exists(first_parent):
            continue
        hit = _match_abs_wrapped_or_space(flat, s, claimed, exists)
        if hit:
            fs, fe, mark_text, seg_claims = hit
            claimed.extend(seg_claims)
            spans.append((fs, fe, mark_text))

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
        spans.append((s, e, tok))

    spans.sort(key=lambda x: x[0])
    for idx, (fs, fe, mark_text) in enumerate(spans):
        orig_start = idx_map[fs]
        orig_end = idx_map[fe - 1] + 1
        yield Mark(idx, orig_start, orig_end, mark_text, {})
