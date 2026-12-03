#!/usr/bin/env python3
"""Shared media classification, image sizing, fzf preview, and open/icat dispatch."""

import os
import re
import shutil
import subprocess
import sys
import termios
import tty

HTML_EXTS = {".html", ".htm"}
RASTER_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif", ".bmp", ".tif", ".tiff"}
VECTOR_IMAGE_EXTS = {".svg"}
IMAGE_EXTS = RASTER_IMAGE_EXTS | VECTOR_IMAGE_EXTS

# Directory scan extensions for md-pick (only types renderable in fzf preview).
RENDERABLE_SCAN_EXTS = ("md", "markdown", "png", "jpg", "jpeg", "gif", "webp", "svg")

# Small-image threshold tuned for 24"+ monitors; larger images default to macOS `open`.
SMALL_IMAGE_MAX_WIDTH = 1920
SMALL_IMAGE_MAX_HEIGHT = 1440


def file_ext(filepath):
    return os.path.splitext(filepath)[1].lower()


def is_html(filepath):
    return file_ext(filepath) in HTML_EXTS


def is_image(filepath):
    return file_ext(filepath) in IMAGE_EXTS


def is_raster_image(filepath):
    return file_ext(filepath) in RASTER_IMAGE_EXTS


def supports_kitty_graphics():
    return bool(
        os.environ.get("KITTY_WINDOW_ID")
        or os.environ.get("KITTY_LISTEN_ON")
        or os.environ.get("KITTY_PID")
        or os.environ.get("TERM") == "xterm-kitty"
        or os.environ.get("TERM_PROGRAM") in ("ghostty", "herdr")
        or os.environ.get("HERDR_ENV")
        or os.environ.get("HERDR_PANE_ID")
        or os.environ.get("GHOSTTY_RESOURCES_DIR")
    )


def _find_kitten():
    found = shutil.which("kitten")
    if found:
        return found
    fallback = os.path.expanduser("~/.local/bin/kitten")
    return fallback if os.path.exists(fallback) else ""


def image_dimensions(filepath):
    """Return (width, height) in pixels, or (None, None) if unavailable."""
    abs_path = os.path.abspath(filepath)
    ext = file_ext(abs_path)
    if ext in RASTER_IMAGE_EXTS and os.path.exists("/usr/bin/sips"):
        try:
            out = subprocess.check_output(
                ["/usr/bin/sips", "-g", "pixelWidth", "-g", "pixelHeight", abs_path],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=2,
            )
            mw = re.search(r"pixelWidth:\s*(\d+)", out)
            mh = re.search(r"pixelHeight:\s*(\d+)", out)
            if mw and mh:
                w, h = int(mw.group(1)), int(mh.group(1))
                if w > 0 and h > 0:
                    return w, h
        except Exception:
            pass

    magick = shutil.which("magick")
    if magick:
        try:
            out = subprocess.check_output(
                [magick, "identify", "-format", "%w %h\n", "--", abs_path],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=3,
            ).strip()
            first = out.splitlines()[0] if out else ""
            parts = first.split()
            if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                return int(parts[0]), int(parts[1])
        except Exception:
            pass

    return None, None


def is_small_image(filepath, dims=None):
    if not is_raster_image(filepath):
        return False
    w, h = dims if dims is not None else image_dimensions(filepath)
    if w is None or h is None:
        return False
    return w <= SMALL_IMAGE_MAX_WIDTH and h <= SMALL_IMAGE_MAX_HEIGHT


def resolve_action(filepath, mode="auto", dims=None, kitty_graphics=None):
    """Return one of 'nvim', 'icat', or 'open' for filepath under mode ('auto'|'open'|'terminal')."""
    can_icat = (supports_kitty_graphics() if kitty_graphics is None else bool(kitty_graphics)) and bool(_find_kitten())
    if mode == "open":
        return "open"
    if mode == "terminal":
        if is_image(filepath):
            return "icat" if can_icat else "open"
        return "nvim"

    # mode == "auto"
    ext = file_ext(filepath)
    if ext in HTML_EXTS or ext in VECTOR_IMAGE_EXTS:
        return "open"
    if ext in RASTER_IMAGE_EXTS:
        if is_small_image(filepath, dims=dims) and can_icat:
            return "icat"
        return "open"
    return "nvim"


def format_size(num_bytes):
    for unit in ("B", "KB", "MB", "GB"):
        if num_bytes < 1024 or unit == "GB":
            return f"{num_bytes:.0f} {unit}" if unit == "B" else f"{num_bytes:.1f} {unit}"
        num_bytes /= 1024.0
    return f"{num_bytes:.1f} GB"


def open_external(filepath):
    subprocess.check_call(["open", os.path.abspath(filepath)])


def _terminal_size():
    try:
        sz = os.get_terminal_size()
        return sz.columns, sz.lines
    except OSError:
        pass
    try:
        with open("/dev/tty") as tty_f:
            out = subprocess.check_output(["stty", "size"], stdin=tty_f, text=True, timeout=1).strip()
        rows, cols = out.split()
        return int(cols), int(rows)
    except Exception:
        return 100, 40


def _read_single_key():
    fd = os.open("/dev/tty", os.O_RDONLY)
    try:
        old = termios.tcgetattr(fd)
        try:
            tty.setraw(fd)
            ch = os.read(fd, 1)
            return ch.decode("utf-8", errors="ignore")
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old)
    finally:
        os.close(fd)


def view_image_in_terminal(filepath):
    """Display image via kitten icat in current terminal; press 'o' for Preview, any other key to close."""
    abs_path = os.path.abspath(filepath)
    kitten = _find_kitten()
    if not kitten or not supports_kitty_graphics():
        open_external(abs_path)
        return

    w, h = image_dimensions(abs_path)
    try:
        fsize = format_size(os.path.getsize(abs_path))
    except OSError:
        fsize = ""
    dim_txt = f"{w}×{h}" if (w and h) else "unknown"
    meta = " · ".join(p for p in (os.path.basename(abs_path), dim_txt, fsize) if p)

    cols, rows = _terminal_size()
    img_rows = max(4, rows - 2)
    place = f"{cols}x{img_rows}@0x1"

    sys.stdout.write("\x1b[2J\x1b[H")
    sys.stdout.write(f" {meta}   [o: 系统打开 · 任意键关闭]\n")
    sys.stdout.flush()

    rc = subprocess.run(
        [kitten, "icat", "--clear", "--stdin=no", "--align=center", f"--place={place}", "--", abs_path],
        check=False,
    ).returncode
    if rc != 0:
        sys.stdout.write(f"\n  kitten icat 无法渲染该图片 (exit {rc})，按 o 用系统打开，或任意键关闭\n")
        sys.stdout.flush()

    try:
        key = _read_single_key()
    except Exception:
        key = ""

    subprocess.run([kitten, "icat", "--clear", "--stdin=no"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    if key in ("o", "O"):
        open_external(abs_path)


def render_fzf_preview(filepath, line=""):
    """Render preview inside fzf preview window: image via kitten icat, text via bat."""
    if not filepath or not os.path.isfile(filepath):
        print(f"File not found: {filepath}")
        return
    abs_path = os.path.abspath(filepath)

    if is_image(abs_path):
        w, h = image_dimensions(abs_path)
        try:
            fsize = format_size(os.path.getsize(abs_path))
        except OSError:
            fsize = ""
        action = resolve_action(abs_path, "auto", dims=(w, h))
        default_hint = "Enter: 终端看图" if action == "icat" else "Enter: 系统打开"
        dim_txt = f"{w}×{h}" if (w and h) else "vector/unknown"
        print(f"{os.path.basename(abs_path)} · {dim_txt} · {fsize} · {default_hint} · Ctrl-O: open · Ctrl-T: icat")
        sys.stdout.flush()

        kitten = _find_kitten()
        cols = int(os.environ.get("FZF_PREVIEW_COLUMNS") or "0")
        rows = int(os.environ.get("FZF_PREVIEW_LINES") or "0")
        if cols <= 0 or rows <= 0:
            cols, rows = _terminal_size()
        img_rows = max(4, rows - 2)

        if supports_kitty_graphics() and kitten:
            proc = subprocess.run(
                [
                    kitten,
                    "icat",
                    "--clear",
                    "--transfer-mode=stream",
                    "--unicode-placeholder",
                    "--stdin=no",
                    f"--place={cols}x{img_rows}@0x0",
                    "--",
                    abs_path,
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout:
                sys.stdout.buffer.write(proc.stdout)
                sys.stdout.buffer.flush()
                return
        return

    if is_html(abs_path):
        print(f"{os.path.basename(abs_path)} · HTML · Enter: 浏览器打开 · Ctrl-T: nvim 看源码")
        sys.stdout.flush()

    bat = shutil.which("bat")
    if bat:
        cmd = [bat, "--style=plain", "--color=always"]
        if line and line.isdigit() and int(line) > 0:
            cmd.extend(["--highlight-line", line, "--line-range", ":160"])
        else:
            cmd.extend(["--line-range", ":120"])
        cmd.extend(["--", abs_path])
        subprocess.run(cmd, check=False)
    else:
        with open(abs_path, "r", errors="replace") as f:
            for idx, text_line in enumerate(f):
                if idx >= 120:
                    break
                sys.stdout.write(text_line)
