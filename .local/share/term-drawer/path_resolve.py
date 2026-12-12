#!/usr/bin/env python3
"""Shared cross-project path parsing, base discovery, and screen recovery for term-drawer/md-pick."""

from dataclasses import dataclass
import glob
import json
import os
import re
import shutil
import subprocess
from urllib.parse import unquote, urlparse

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
OSC8_RE = re.compile(
    r"\x1b\]8;[^;\x07\x1b]*;([^\x07\x1b]+)(?:\x07|\x1b\\)(.*?)\x1b\]8;;(?:\x07|\x1b\\)",
    re.DOTALL,
)
CJK_SPLIT_RE = re.compile(r"[（【《「『〔〈“‘，。、；：！？）】》」』〕〉”’—–―…～]|--")
STRIP_WRAP_CHARS = "`'\"<>()[]│┃┆┇┊┋|•·—–―…"
TRAILING_PUNCT = ".,;:"

# Box-drawing / TUI gutter prefixes & suffixes for wrapped-line joining.
# Bullet/quote markers (-, •, ·, >) are stripped only when followed by whitespace so wrapped
# filenames starting with '-' (e.g. `fix-term\n-drawer.md`) stay intact.
LEFT_GUTTER_RE = re.compile(r"^(?:[\s│┃┆┇┊┋|]+|[-•·>](?=\s))+")
RIGHT_GUTTER_RE = re.compile(r"[\s│┃┆┇┊┋|]+$")

# Matches file:// URLs, absolute/home/dot-relative paths, relative paths (including Unicode),
# and bare filenames with common extensions.
PATH_PATTERNS = re.compile(
    "|".join(
        [
            r"file://[^\s\)\]>'\"`—–―…]+",
            r"(?:~|\.{1,2})?/(?:[^\s\)\]>'\"`,;，。、：；！？（）【】《》「」『』—–―…]|？(?=\.[A-Za-z0-9]|/))+",
            r"[A-Za-z0-9_.@\u4e00-\u9fff-]+(?:/(?:[A-Za-z0-9_.@\u4e00-\u9fff-]|？(?=\.[A-Za-z0-9]|/))+)+(?::\d+(?:-\d+)?)?(?:#L?\d+(?:-L?\d+)?)?",
            r"\b[A-Za-z0-9_.-]+\.(?:md|markdown|mmd|html|htm|svg|png|jpg|jpeg|gif|webp|avif|txt|toml|yaml|yml|json|lua|sh|py|go|rs|ts|tsx|js|jsx|conf|log|csv|sql)\b(?::\d+(?:-\d+)?)?",
        ]
    )
)
ABS_START_RE = re.compile(
    r"(?:(?<=^)|(?<=[\s(\[{'\"`*│┃|：，。、—–―（【《「『“‘]))((?:~|\.{1,2})?/[^\s\)\]>'\"`,;（）【】《》「」『』—–―…\n]+)"
)
LINE_FRAG_RE = re.compile(r"#(L?\d+(?:-L?\d+)?)$")
LINE_COLON_RE = re.compile(r":(\d+(?:-\d+)?)$")

_GIT_ROOT_CACHE = {}
_NOTEBOOK_ROOT_CACHE = None


@dataclass(frozen=True)
class ResolvedTarget:
    kind: str  # "FILE", "DIR", or "MISSING"
    path: str
    start_line: int = 0
    end_line: int = 0


def parse_line_range(spec):
    if not spec:
        return 0, 0
    m = re.match(r"^L?(\d+)(?:-L?(\d+))?$", spec.strip())
    if not m:
        return 0, 0
    start = int(m.group(1))
    end = int(m.group(2)) if m.group(2) else start
    return start, max(start, end)


def _strip_wrappers(raw):
    s = raw.strip()
    prev = None
    while s != prev:
        prev = s
        s = s.strip().strip(STRIP_WRAP_CHARS).rstrip(TRAILING_PUNCT)
    return s


def parse_raw_path(raw):
    """Parse raw text into (expanded_path, start_line, end_line)."""
    s = _strip_wrappers(raw)
    if not s or s.startswith(("http://", "https://", "ftp://", "mailto:")):
        return "", 0, 0

    if s.startswith("file://"):
        u = urlparse(s)
        path = unquote(u.path)
        start, end = parse_line_range(u.fragment)
        return os.path.expanduser(path), start, end

    start, end = 0, 0
    m = LINE_FRAG_RE.search(s)
    if m:
        start, end = parse_line_range(m.group(1))
        s = s[: m.start()]
    else:
        m = LINE_COLON_RE.search(s)
        if m:
            start, end = parse_line_range(m.group(1))
            s = s[: m.start()]

    s = _strip_wrappers(s)
    if not s:
        return "", 0, 0
    return os.path.expanduser(s), start, end


def _path_variants(path):
    """Generate unescaped/decoded variants of a parsed path."""
    if not path:
        return []
    out = [path]
    if r"\ " in path:
        v = path.replace(r"\ ", " ")
        if v not in out:
            out.append(v)
    if "%" in path:
        v = unquote(path)
        if v not in out:
            out.append(v)
    return out


def _dedup_dirs(dirs):
    seen = set()
    out = []
    for d in dirs:
        if not d:
            continue
        nd = os.path.normpath(os.path.expanduser(d))
        if nd in seen or not os.path.isdir(nd):
            continue
        seen.add(nd)
        out.append(nd)
    return out


def git_root(directory):
    if not directory:
        return ""
    nd = os.path.normpath(os.path.expanduser(directory))
    if nd in _GIT_ROOT_CACHE:
        return _GIT_ROOT_CACHE[nd]
    if not os.path.isdir(nd):
        _GIT_ROOT_CACHE[nd] = ""
        return ""
    try:
        res = subprocess.check_output(
            ["git", "-C", nd, "rev-parse", "--show-toplevel"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=1,
        ).strip()
    except Exception:
        res = ""
    _GIT_ROOT_CACHE[nd] = res
    return res


def notebook_root():
    global _NOTEBOOK_ROOT_CACHE
    if _NOTEBOOK_ROOT_CACHE is not None:
        return _NOTEBOOK_ROOT_CACHE
    env_nb = os.environ.get("NOTEBOOK_PATH", "").strip()
    if env_nb and os.path.isdir(os.path.expanduser(env_nb)):
        _NOTEBOOK_ROOT_CACHE = os.path.normpath(os.path.expanduser(env_nb))
        return _NOTEBOOK_ROOT_CACHE
    for script in (
        os.path.expanduser("~/.agents/skills/_shared/scripts/notebook-path"),
        os.path.expanduser("~/.gemini/config/skills/_shared/scripts/notebook-path"),
    ):
        if os.path.exists(script):
            try:
                out = subprocess.check_output(
                    ["bash", script], stderr=subprocess.DEVNULL, text=True, timeout=1
                ).strip()
                if out and os.path.isdir(out):
                    _NOTEBOOK_ROOT_CACHE = os.path.normpath(out)
                    return _NOTEBOOK_ROOT_CACHE
            except Exception:
                pass
    _NOTEBOOK_ROOT_CACHE = ""
    return ""


def _default_extra_roots():
    home = os.path.expanduser("~")
    roots = []
    nb = notebook_root()
    if nb:
        roots.append(nb)
        # Immediate non-hidden subdirs of notebook (e.g. 03-Wiki, 01-Inbox) for O(1) lookup.
        try:
            for entry in sorted(os.listdir(nb)):
                if entry.startswith("."):
                    continue
                sub = os.path.join(nb, entry)
                if os.path.isdir(sub):
                    roots.append(sub)
        except OSError:
            pass
    roots.extend(
        [
            os.path.join(home, ".config", "kitty"),
            os.path.join(home, ".config", "herdr"),
            os.path.join(home, ".local", "bin"),
            os.path.join(home, ".local", "share", "term-drawer"),
            os.path.join(home, "dev"),
            os.path.join(home, "mydev"),
            home,
        ]
    )
    return _dedup_dirs(roots)


def build_search_bases(
    in_herdr=False,
    kitty_cwd="",
    herdr_focused_cwd="",
    other_herdr_cwds=None,
    other_kitty_cwds=None,
    extra_roots=None,
):
    """Return (primary_bases, fallback_bases) without letting background Herdr hijack plain Kitty."""
    other_herdr_cwds = list(other_herdr_cwds or [])
    other_kitty_cwds = list(other_kitty_cwds or [])
    if extra_roots is None:
        extra_roots = _default_extra_roots()
    else:
        expanded_extra = []
        for r in extra_roots:
            if not r:
                continue
            expanded_extra.append(r)
            # If a notebook-like folder is passed explicitly in tests, include direct subdirs too.
            if os.path.isdir(r) and os.path.isfile(os.path.join(r, "INDEX.md")):
                try:
                    for entry in sorted(os.listdir(r)):
                        if not entry.startswith("."):
                            sub = os.path.join(r, entry)
                            if os.path.isdir(sub):
                                expanded_extra.append(sub)
                except OSError:
                    pass
        extra_roots = _dedup_dirs(expanded_extra)

    cwd_now = os.getcwd()
    if in_herdr:
        primary_raw = [herdr_focused_cwd, git_root(herdr_focused_cwd)]
        fallback_raw = []
        for d in other_herdr_cwds:
            fallback_raw.extend([d, git_root(d)])
        for d in other_kitty_cwds:
            fallback_raw.extend([d, git_root(d)])
        fallback_raw.extend([kitty_cwd, git_root(kitty_cwd), cwd_now, git_root(cwd_now)])
    else:
        primary_raw = [kitty_cwd, git_root(kitty_cwd), cwd_now, git_root(cwd_now)]
        fallback_raw = []
        for d in other_kitty_cwds:
            fallback_raw.extend([d, git_root(d)])
        if herdr_focused_cwd:
            fallback_raw.extend([herdr_focused_cwd, git_root(herdr_focused_cwd)])
        for d in other_herdr_cwds:
            fallback_raw.extend([d, git_root(d)])

    # Add parent directories of known git roots so `repo/path` resolves cleanly,
    # never widening to `/`, `/Users` (dirname of $HOME), or $HOME's parent when ~ is a repo.
    home_real = os.path.realpath(os.path.expanduser("~"))
    home_parent = os.path.dirname(home_real)
    repo_parents = []
    for d in primary_raw + fallback_raw:
        if d and os.path.isdir(d):
            gr = git_root(d)
            if gr:
                gr_real = os.path.realpath(gr)
                parent = os.path.dirname(gr_real)
                if gr_real != home_real and parent not in ("", "/", home_parent):
                    repo_parents.append(parent)

    primary = _dedup_dirs(primary_raw)
    primary_set = set(primary)
    fallback = [d for d in _dedup_dirs(fallback_raw + repo_parents + extra_roots) if d not in primary_set]
    return primary, fallback


def _strip_symmetric_emphasis(text):
    """Strip symmetric Markdown emphasis wrappers (*...*, **...**, _..._, __...__) only as fallback."""
    s = text.strip()
    changed = True
    while changed:
        changed = False
        for marker in ("**", "__", "*", "_"):
            if len(s) > 2 * len(marker) and s.startswith(marker) and s.endswith(marker):
                s = s[len(marker) : -len(marker)]
                changed = True
    return s


def _raw_trim_candidates(raw):
    """Yield raw first, then Markdown-emphasis / CJK-delimiter trimmed fallbacks."""
    seen = set()

    def _emit(val):
        if val and val not in seen:
            seen.add(val)
            return val
        return None

    for first in (raw, raw.strip().lstrip("（【《「『“‘`'\"<([│┃|")):
        c = _emit(first)
        if c:
            yield c
        # Symmetric Markdown emphasis fallback (e.g. `**/path/foo.md:5**` or `_foo.md_`)
        emph = _strip_symmetric_emphasis(first)
        c2 = _emit(emph)
        if c2:
            yield c2

    trimmed = raw.strip().lstrip("（【《「『“‘`'\"<([│┃|")
    # Try truncating at CJK delimiters / `--` right-to-left first, then left-to-right,
    # emitting both plain and symmetric-emphasis-stripped variants.
    positions = [m.start() for m in CJK_SPLIT_RE.finditer(trimmed)]
    for pos in list(reversed(positions)) + positions:
        cand = trimmed[:pos].strip()
        c = _emit(cand)
        if c:
            yield c
        c2 = _emit(_strip_symmetric_emphasis(cand))
        if c2:
            yield c2


def _resolve_in_bases(raw, bases, allow_dir=True):
    """Return list of unique ResolvedTarget matches for raw within bases."""
    matches = []
    seen_real = set()

    for candidate_raw in _raw_trim_candidates(raw):
        path, start, end = parse_raw_path(candidate_raw)
        if not path:
            continue
        for variant in _path_variants(path):
            if os.path.isabs(variant):
                if os.path.isfile(variant):
                    rp = os.path.realpath(variant)
                    if rp not in seen_real:
                        seen_real.add(rp)
                        matches.append(ResolvedTarget("FILE", os.path.normpath(variant), start, end))
                elif allow_dir and os.path.isdir(variant):
                    rp = os.path.realpath(variant)
                    if rp not in seen_real:
                        seen_real.add(rp)
                        matches.append(ResolvedTarget("DIR", os.path.normpath(variant), 0, 0))
            else:
                for b in bases:
                    if not b:
                        continue
                    c = os.path.normpath(os.path.join(b, variant))
                    if os.path.isfile(c):
                        rp = os.path.realpath(c)
                        if rp not in seen_real:
                            seen_real.add(rp)
                            matches.append(ResolvedTarget("FILE", c, start, end))
                if not matches and allow_dir:
                    for b in bases:
                        if not b:
                            continue
                        c = os.path.normpath(os.path.join(b, variant))
                        if os.path.isdir(c):
                            rp = os.path.realpath(c)
                            if rp not in seen_real:
                                seen_real.add(rp)
                                matches.append(ResolvedTarget("DIR", c, 0, 0))
        if matches:
            return matches
    return matches


def extract_osc8_links(text):
    """Return list of (url, clean_label) from OSC 8 sequences in text."""
    if not text or "\x1b]8;" not in text:
        return []
    links = []
    for m in OSC8_RE.finditer(text):
        url = m.group(1).strip()
        label = ANSI_RE.sub("", m.group(2)).strip()
        if url:
            links.append((url, label))
    return links


def _resolve_osc8_for_raw(raw, screen_text, allow_dir=True):
    """If raw matches an explicit OSC 8 file:// hyperlink label on screen, resolve its target."""
    if not screen_text or not raw:
        return []
    links = extract_osc8_links(screen_text)
    if not links:
        return []
    norm_raw = _strip_wrappers(raw)
    raw_no_line, raw_start, raw_end = parse_raw_path(raw)
    want_labels = {norm_raw}
    if raw_no_line:
        want_labels.add(raw_no_line)
        # Only match bare basename when caller passed a bare filename (no directory component),
        # so an older OSC 8 `README.md` cannot hijack `docs/README.md` in the current project.
        if "/" not in raw_no_line:
            want_labels.add(os.path.basename(raw_no_line))

    matches = []
    seen = set()
    for url, label in reversed(links):
        if not url.startswith("file://"):
            continue
        norm_label = _strip_wrappers(label)
        if not norm_label:
            continue
        if (
            norm_label in want_labels
            or norm_label.endswith("/" + norm_raw)
            or (raw_no_line and norm_label.endswith("/" + raw_no_line))
        ):
            res = _resolve_in_bases(url, [], allow_dir=allow_dir)
            for item in res:
                rp = os.path.realpath(item.path)
                if rp not in seen:
                    seen.add(rp)
                    if item.start_line == 0 and raw_start > 0:
                        item = ResolvedTarget(item.kind, item.path, raw_start, raw_end)
                    matches.append(item)
    return matches


def _build_joined_lines(plain_lines, max_span=4):
    """Build candidate lines combining individual lines with wrapped 2..max_span-line joins."""
    joined = []
    n = len(plain_lines)
    for i, line in enumerate(plain_lines):
        joined.append(line)
        if i + 1 >= n:
            continue
        left = RIGHT_GUTTER_RE.sub("", line)
        right = LEFT_GUTTER_RE.sub("", plain_lines[i + 1])
        if not (left and right):
            continue
        # Direct join (path wrapped mid-word/segment) and space join (wrapped at space).
        combos = [left + right, left + " " + right]
        joined.extend(combos)
        if "/" not in left:
            continue
        # Extend to 3..max_span lines when the starting line contains a path separator.
        for span in range(3, max_span + 1):
            if i + span > n:
                break
            nxt = LEFT_GUTTER_RE.sub("", plain_lines[i + span - 1])
            if not nxt:
                break
            next_combos = []
            for prefix in combos:
                trimmed_prefix = RIGHT_GUTTER_RE.sub("", prefix)
                if trimmed_prefix:
                    next_combos.append(trimmed_prefix + nxt)
                    next_combos.append(trimmed_prefix + " " + nxt)
            if not next_combos:
                break
            joined.extend(next_combos)
            combos = next_combos
    return joined


def _extract_space_abs_from_line(line, bases=None, allow_dir=False):
    """Extract space-containing absolute/home/dot-relative paths (e.g. My Drive) from a line."""
    bases = list(bases or [])
    results = []
    for m in ABS_START_RE.finditer(line):
        start_idx = m.start(1)
        # Take segment up to a hard boundary (double space, newline, quote, closing bracket, em-dash).
        # Note: keep `、` inside segment so filenames like `文档、图片.md` resolve before fallback split.
        rest = line[start_idx:]
        stop = re.search(r"(?:  |\t|\n|[`'\")\]>）】》」』]|(?=[（【《「『—–―…]))", rest)
        segment = rest[: stop.start()] if stop else rest
        if " " not in segment:
            continue
        # Backtrack word-by-word (capped at 24 tokens) from longest prefix to find existing path.
        tokens = segment.split(" ")[:24]
        for k in range(len(tokens), 1, -1):
            trial = " ".join(tokens[:k])
            found = _resolve_in_bases(trial, bases, allow_dir=allow_dir)
            if found:
                results.extend(found)
                break
    return results


def extract_paths_from_text(text, primary_bases, fallback_bases=None):
    """Extract existing FILE targets from terminal/pane text (most recent first, deduplicated)."""
    if not text:
        return []
    fallback_bases = list(fallback_bases or [])
    results = []
    seen = set()

    def _add(item):
        if item.kind != "FILE":
            return
        rp = os.path.realpath(item.path)
        if rp in seen:
            return
        seen.add(rp)
        results.append(item)

    # 1. OSC 8 file:// hyperlinks (most recent first).
    for url, _label in reversed(extract_osc8_links(text)):
        if url.startswith("file://"):
            for item in _resolve_in_bases(url, [], allow_dir=False):
                _add(item)

    plain = ANSI_RE.sub("", text)
    plain_lines = plain.splitlines()
    candidate_lines = _build_joined_lines(plain_lines)

    # 2. Scan lines most recent first.
    all_bases = list(primary_bases) + fallback_bases
    for row in reversed(candidate_lines):
        # 2a. Space-containing absolute/home/dot-relative paths (e.g. My Drive, spaces in CJK filenames).
        for item in reversed(_extract_space_abs_from_line(row, bases=all_bases, allow_dir=False)):
            _add(item)
        # 2b. Standard path tokens against primary bases first, then fallback bases.
        for m in reversed(list(PATH_PATTERNS.finditer(row))):
            tok = m.group(0)
            hits = _resolve_in_bases(tok, primary_bases, allow_dir=False)
            if not hits and fallback_bases:
                hits = _resolve_in_bases(tok, fallback_bases, allow_dir=False)
            for item in hits:
                _add(item)

    return results


def _recover_from_screen(raw, screen_text, primary_bases, fallback_bases, allow_dir=True):
    """Recover truncated (space/wrap) or bare-filename targets using the visible screen text."""
    if not screen_text or not raw:
        return []
    raw_clean = _strip_wrappers(raw)
    raw_path, raw_start, raw_end = parse_raw_path(raw)
    needles = [n for n in dict.fromkeys([raw_clean, raw_path, raw.strip()]) if n]
    if not needles:
        return []

    plain = ANSI_RE.sub("", screen_text)
    plain_lines = plain.splitlines()
    candidate_lines = _build_joined_lines(plain_lines)
    all_bases = list(primary_bases) + list(fallback_bases)

    matches = []
    seen = set()

    def _add(item):
        if not allow_dir and item.kind != "FILE":
            return
        rp = os.path.realpath(item.path)
        if rp in seen:
            return
        seen.add(rp)
        if item.start_line == 0 and raw_start > 0:
            item = ResolvedTarget(item.kind, item.path, raw_start, raw_end)
        matches.append(item)

    # 1. Check lines containing needle: expand space-containing & wrapped paths around needle.
    for row in reversed(candidate_lines):
        if not any(n in row for n in needles):
            continue
        # Check space-containing absolute/dot-relative paths on this (possibly wrapped-joined) line.
        for item in _extract_space_abs_from_line(row, bases=all_bases, allow_dir=allow_dir):
            if any(n in item.path or os.path.basename(item.path) == n for n in needles):
                _add(item)
        # Also check regular path tokens on this wrapped-joined line.
        for m in PATH_PATTERNS.finditer(row):
            tok = m.group(0)
            if any(n in tok for n in needles):
                for item in _resolve_in_bases(tok, primary_bases, allow_dir=allow_dir):
                    _add(item)
                if not matches and fallback_bases:
                    for item in _resolve_in_bases(tok, fallback_bases, allow_dir=allow_dir):
                        _add(item)
        if matches:
            return matches

    # 2. Suffix / basename recovery from any full path anywhere in screen text.
    if raw_path and not os.path.isabs(raw_path):
        extracted = extract_paths_from_text(screen_text, primary_bases, fallback_bases)
        for item in extracted:
            if item.path.endswith("/" + raw_path) or os.path.basename(item.path) == raw_path:
                _add(item)

    return matches


def _fd_fallback(raw_path, bases, start_line=0, end_line=0):
    """Bounded fast fd lookup inside local repos only (never recursive over CloudStorage/Library/HOME)."""
    if not raw_path or os.path.isabs(raw_path) or "/" in raw_path:
        return []
    fd_bin = shutil.which("fd")
    if not fd_bin:
        return []
    home = os.path.realpath(os.path.expanduser("~"))
    home_parent = os.path.dirname(home)
    home_library = os.path.join(home, "Library")
    local_roots = []
    seen_roots = set()
    for b in bases:
        if not b:
            continue
        rp = os.path.realpath(b)
        if (
            rp in ("", "/", home, home_parent)
            or rp == home_library
            or rp.startswith(home_library + "/")
            or "CloudStorage" in rp
            or "GoogleDrive" in rp
            or "Mobile Documents" in rp
        ):
            continue
        if rp not in seen_roots and os.path.isdir(rp):
            seen_roots.add(rp)
            local_roots.append(rp)
    if not local_roots:
        return []

    matches = []
    seen = set()
    for root in local_roots[:8]:
        try:
            out = subprocess.check_output(
                [
                    fd_bin,
                    "--type",
                    "f",
                    "--glob",
                    "--max-depth",
                    "4",
                    "--max-results",
                    "5",
                    "-E",
                    ".git",
                    "-E",
                    "node_modules",
                    "-E",
                    ".venv",
                    "--",
                    glob.escape(raw_path),
                    root,
                ],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=0.5,
            )
        except Exception:
            continue
        for line in out.splitlines():
            line = line.strip()
            if line and os.path.isfile(line):
                rp = os.path.realpath(line)
                if rp not in seen:
                    seen.add(rp)
                    matches.append(ResolvedTarget("FILE", os.path.normpath(line), start_line, end_line))
        if len(matches) >= 5:
            break
    return matches


def resolve_candidates(raw, primary_bases, fallback_bases=None, screen_text="", allow_dir=True, allow_fd=False):
    """Return ordered list of ResolvedTarget matches (empty if missing)."""
    fallback_bases = list(fallback_bases or [])
    if not raw or not raw.strip():
        return []

    parsed_path, start_line, end_line = parse_raw_path(raw)

    # 1. Explicit OSC 8 file:// hyperlink match on screen wins for non-absolute labels.
    if screen_text and parsed_path and not os.path.isabs(parsed_path):
        osc_hits = _resolve_osc8_for_raw(raw, screen_text, allow_dir=allow_dir)
        if osc_hits:
            return osc_hits

    # 2. Direct absolute/home path or primary project bases.
    hits = _resolve_in_bases(raw, primary_bases, allow_dir=allow_dir)
    if hits:
        return hits

    # 3. Screen recovery (space-truncated, hard-wrapped, OSC 8, screen suffix).
    if screen_text:
        osc_hits = _resolve_osc8_for_raw(raw, screen_text, allow_dir=allow_dir)
        if osc_hits:
            return osc_hits
        rec_hits = _recover_from_screen(
            raw, screen_text, primary_bases, fallback_bases, allow_dir=allow_dir
        )
        if rec_hits:
            return rec_hits

    # 4. Cross-project fallback bases.
    if fallback_bases:
        fb_hits = _resolve_in_bases(raw, fallback_bases, allow_dir=allow_dir)
        if fb_hits:
            return fb_hits

    # 5. Optional bounded local-repo fd fallback for bare filenames.
    if allow_fd and parsed_path:
        fd_hits = _fd_fallback(parsed_path, primary_bases + fallback_bases, start_line, end_line)
        if fd_hits:
            return fd_hits

    return []


def resolve_best(raw, primary_bases, fallback_bases=None, screen_text="", allow_dir=True, allow_fd=False):
    """Return highest-priority ResolvedTarget (or MISSING)."""
    cands = resolve_candidates(
        raw,
        primary_bases,
        fallback_bases=fallback_bases,
        screen_text=screen_text,
        allow_dir=allow_dir,
        allow_fd=allow_fd,
    )
    if cands:
        return cands[0]
    path, start, end = parse_raw_path(raw)
    return ResolvedTarget("MISSING", path or raw, start, end)


# ---------------------------------------------------------------------------
# Live Kitty / Herdr introspection helpers
# ---------------------------------------------------------------------------


def find_kitty_to_args():
    if os.environ.get("KITTY_LISTEN_ON"):
        return []
    socks = sorted(
        glob.glob("/tmp/kitty.sock*"),
        key=lambda p: os.path.getmtime(p) if os.path.exists(p) else 0,
        reverse=True,
    )
    if socks:
        return ["--to", f"unix:{socks[0]}"]
    return []


def kitty_pass_fds():
    lo = os.environ.get("KITTY_LISTEN_ON", "")
    if lo.startswith("fd:"):
        fd_str = lo.split(":", 1)[1]
        if fd_str.isdigit():
            return (int(fd_str),)
    return ()


def kitten_rc(args, capture=False, timeout=3):
    cmd = ["kitten", "@", *find_kitty_to_args(), *args]
    pass_fds = kitty_pass_fds()
    if capture:
        return subprocess.check_output(
            cmd, stderr=subprocess.DEVNULL, text=True, timeout=timeout, pass_fds=pass_fds
        )
    subprocess.check_call(
        cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout, pass_fds=pass_fds
    )
    return ""


def kitty_ls(match=None):
    try:
        args = ["ls"]
        if match:
            args.extend(["--match", match])
        return json.loads(kitten_rc(args, capture=True, timeout=2))
    except Exception:
        return []


def kitty_window_cwd(win):
    if not win:
        return ""
    for proc in win.get("foreground_processes", []):
        if proc.get("cwd"):
            return proc["cwd"]
    return win.get("cwd", "")


def kitty_window_is_herdr(win):
    if not win:
        return False
    for proc in win.get("foreground_processes", []):
        cmdline = proc.get("cmdline") or []
        if cmdline and os.path.basename(cmdline[0]) == "herdr":
            return True
    return False


def locate_kitty_tab_and_window(ls_data=None, prefer_overlay_parent=False):
    """Locate the source Kitty (tab, window), unwrapping overlay_parent when invoked in an overlay."""
    if prefer_overlay_parent:
        parent_data = kitty_ls(match="state:overlay_parent")
        for predicate in (lambda w: w.get("is_focused"), lambda w: w.get("is_active"), lambda _: True):
            for os_win in parent_data:
                if not predicate(os_win):
                    continue
                for tab in os_win.get("tabs", []):
                    if tab.get("is_active") and tab.get("windows"):
                        return tab, tab["windows"][0]
                for tab in os_win.get("tabs", []):
                    if tab.get("windows"):
                        return tab, tab["windows"][0]

    if ls_data is None:
        ls_data = kitty_ls()

    win_id_env = os.environ.get("KITTY_WINDOW_ID", "")
    target_wid = int(win_id_env) if win_id_env.isdigit() else None
    if target_wid is not None:
        for os_win in ls_data:
            for tab in os_win.get("tabs", []):
                for win in tab.get("windows", []):
                    if win.get("id") == target_wid:
                        return tab, win

    for predicate in (lambda w: w.get("is_focused"), lambda w: w.get("is_active"), lambda _: True):
        for os_win in ls_data:
            if not predicate(os_win):
                continue
            for tab in os_win.get("tabs", []):
                if tab.get("is_active"):
                    active_win = next(
                        (w for w in tab.get("windows", []) if w.get("is_active")),
                        tab.get("windows", [None])[0],
                    )
                    return tab, active_win
    return None, None


def all_kitty_cwds(ls_data=None, exclude_win_id=None):
    if ls_data is None:
        ls_data = kitty_ls()
    cwds = []
    for os_win in ls_data:
        for tab in os_win.get("tabs", []):
            for win in tab.get("windows", []):
                if exclude_win_id is not None and win.get("id") == exclude_win_id:
                    continue
                c = kitty_window_cwd(win)
                if c:
                    cwds.append(c)
    return cwds


def kitty_get_screen_text(win=None, prefer_overlay_parent=False):
    """Capture ANSI screen text from the source Kitty window."""
    match_expr = None
    if win and win.get("id") is not None:
        match_expr = f"id:{win['id']}"
    elif prefer_overlay_parent:
        match_expr = "state:overlay_parent"
    args = ["get-text", "--ansi", "--extent=screen"]
    if match_expr:
        args.extend(["--match", match_expr])
    try:
        return kitten_rc(args, capture=True, timeout=2)
    except Exception:
        if prefer_overlay_parent and match_expr != "state:overlay_parent":
            try:
                return kitten_rc(
                    ["get-text", "--ansi", "--extent=screen", "--match", "state:overlay_parent"],
                    capture=True,
                    timeout=2,
                )
            except Exception:
                return ""
        return ""


def herdr_panes():
    try:
        out = subprocess.check_output(
            ["herdr", "pane", "list"], stderr=subprocess.DEVNULL, text=True, timeout=2
        )
        return json.loads(out).get("result", {}).get("panes", [])
    except Exception:
        return []


def find_herdr_focused_pane(panes):
    for p in panes:
        if p.get("focused"):
            return p
    pid = os.environ.get("HERDR_PANE_ID", "")
    if pid:
        for p in panes:
            if p.get("pane_id") == pid:
                return p
    return panes[0] if panes else None


def herdr_pane_read(pane_id, lines=500, source="recent-unwrapped"):
    if not pane_id:
        return ""
    for extra in (["--ansi"], []):
        try:
            return subprocess.check_output(
                ["herdr", "pane", "read", pane_id, "--source", source, *extra, "--lines", str(lines)],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=3,
            )
        except subprocess.CalledProcessError:
            continue
        except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
            return ""
    return ""


def discover_live_context(prefer_overlay_parent=False, force_herdr=False, include_screen=True):
    """Discover live (in_herdr, primary_bases, fallback_bases, source_win, focused_pane, screen_text)."""
    kitty_env = bool(
        os.environ.get("KITTY_WINDOW_ID")
        or os.environ.get("KITTY_LISTEN_ON")
        or os.environ.get("TERM") == "xterm-kitty"
    )
    query_kitty = kitty_env or (not force_herdr and bool(glob.glob("/tmp/kitty.sock*")))
    ls_data = kitty_ls() if query_kitty else []
    _tab, source_win = (
        locate_kitty_tab_and_window(ls_data, prefer_overlay_parent=prefer_overlay_parent)
        if query_kitty
        else (None, None)
    )
    kitty_cwd = kitty_window_cwd(source_win)

    panes = herdr_panes()
    focused_pane = find_herdr_focused_pane(panes)
    herdr_focused_cwd = (
        (focused_pane.get("foreground_cwd") or focused_pane.get("cwd") or "")
        if focused_pane
        else ""
    )

    in_herdr = bool(
        force_herdr
        or os.environ.get("HERDR_PANE_ID")
        or os.environ.get("HERDR_ENV")
        or kitty_window_is_herdr(source_win)
    )

    # Order other Herdr panes: same-tab siblings first, then remaining panes.
    focused_tab = focused_pane.get("tab_id") if focused_pane else None
    focused_pid = focused_pane.get("pane_id") if focused_pane else None
    same_tab_cwds = []
    other_tab_cwds = []
    for p in panes:
        if p.get("pane_id") == focused_pid:
            continue
        c = p.get("foreground_cwd") or p.get("cwd") or ""
        if not c:
            continue
        if focused_tab and p.get("tab_id") == focused_tab:
            same_tab_cwds.append(c)
        else:
            other_tab_cwds.append(c)

    other_herdr_cwds = same_tab_cwds + other_tab_cwds
    other_kitty_cwds = (
        all_kitty_cwds(ls_data, exclude_win_id=source_win.get("id") if source_win else None)
        if query_kitty
        else []
    )

    primary, fallback = build_search_bases(
        in_herdr=in_herdr,
        kitty_cwd=kitty_cwd,
        herdr_focused_cwd=herdr_focused_cwd,
        other_herdr_cwds=other_herdr_cwds,
        other_kitty_cwds=other_kitty_cwds,
    )

    # Order screen_parts so reverse scanning checks the focused Herdr pane LAST (= highest priority).
    screen_parts = []
    if include_screen:
        if query_kitty and (source_win or prefer_overlay_parent):
            if not in_herdr or kitty_window_is_herdr(source_win):
                ktxt = kitty_get_screen_text(source_win, prefer_overlay_parent=prefer_overlay_parent)
                if ktxt:
                    screen_parts.append(ktxt)
        if in_herdr and focused_pane:
            txt = herdr_pane_read(focused_pane["pane_id"], lines=200)
            if txt:
                screen_parts.append(txt)
    screen_text = "\n".join(screen_parts)

    return {
        "in_herdr": in_herdr,
        "primary_bases": primary,
        "fallback_bases": fallback,
        "ls_data": ls_data,
        "source_win": source_win,
        "panes": panes,
        "focused_pane": focused_pane,
        "screen_text": screen_text,
    }
