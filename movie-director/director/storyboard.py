"""Storyboard: framing sketches as one HTML page, PIL cards, and an ffmpeg animatic.

The sketch is deliberately simple (a sky, a ground, one blob-person per character in frame) but it
shows the things a storyboard must show: who is in frame, how big, from what angle, in what light.
`layout_figures` and `figure_geometry` are shared by the SVG page and the PIL card renderer."""

from __future__ import annotations

import html
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path

from .model import Project, fps_of

FONT_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
FONT_BOLD_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

# Figure height as a fraction of frame height (values above 1 mean the figure is clipped).
SCALE = {"EXTREME_WIDE": 0.12, "WIDE": 0.28, "FULL": 0.55, "MEDIUM": 0.95, "MEDIUM_CLOSE": 1.4,
         "CLOSE": 2.0, "EXTREME_CLOSE": 3.2, "OVER_SHOULDER": 0.95, "INSERT": 2.6}
# Horizon height by camera angle (fraction of frame height from the top).
HORIZON = {"EYE": 0.55, "LOW": 0.38, "HIGH": 0.7, "BIRDS_EYE": 0.92, "DUTCH": 0.55}
# (sky top, sky bottom, ground multiplier rgb) per lighting preset.
LIGHT = {
    "DAY": ("#6fb8ee", "#cfeaff", (1.0, 1.0, 1.0)),
    "GOLDEN_HOUR": ("#f2a65a", "#ffe0a8", (1.0, 0.85, 0.68)),
    "OVERCAST": ("#9aa7b3", "#d3dbe1", (0.82, 0.86, 0.88)),
    "NIGHT": ("#141c47", "#3a4a8c", (0.32, 0.38, 0.6)),
    "INTERIOR_WARM": ("#6b4430", "#c98f55", (0.9, 0.72, 0.55)),
    "INTERIOR_COOL": ("#2f4a66", "#7aa0c0", (0.6, 0.72, 0.85)),
    "DRAMATIC": ("#3a1f4d", "#d9603b", (0.62, 0.5, 0.58)),
}
MAX_FIGURES = 6


# ----------------------------------------------------------------------------- shared geometry
def _hex(c: str) -> tuple[int, int, int]:
    c = c.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def _to_hex(rgb) -> str:
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(round(v)))) for v in rgb)


def _shade(color: str, k: float) -> str:
    return _to_hex(tuple(v * k for v in _hex(color)))


def scene_colors(shot: dict, bible: dict) -> dict:
    """Sky and ground colors for a shot, tinted by its lighting preset and location."""
    top, bottom, mult = LIGHT.get(shot.get("lighting"), LIGHT["DAY"])
    loc = next((x for x in bible["locations"] if x["id"] == shot.get("location_id")), None)
    ground = _hex(loc["ground_color"]) if loc else (111, 174, 79)
    return {"sky_top": top, "sky_bottom": bottom,
            "ground": _to_hex(tuple(g * m for g, m in zip(ground, mult))),
            "horizon": HORIZON.get(shot.get("angle"), 0.55)}


def layout_figures(shot: dict, bible: dict) -> list[dict]:
    """Normalized frame positions for the characters in a shot.

    Each figure is {x, y, scale, color, name}: x is the horizontal center, y the feet baseline
    (both 0..1 of the frame), scale the figure height as a fraction of frame height."""
    chars = {c["id"]: c for c in bible["characters"]}
    ids = [i for i in shot.get("characters_in_frame", []) if i in chars][:MAX_FIGURES]
    size = shot.get("size")
    base = SCALE.get(size, 0.55)
    if size == "INSERT":
        ids = ids[:1]
    n = len(ids)
    gap = max(min(0.34, 0.72 / max(n, 1)), 0.3 * base if base > 0.9 else 0)
    nudge = {"LOW": 0.05, "HIGH": -0.04, "BIRDS_EYE": -0.08}.get(shot.get("angle"), 0.0)
    out = []
    for k, cid in enumerate(ids):
        c = chars[cid]
        scale = base * (0.9 if k % 2 else 1.0)            # alternate depth so a group reads as a group
        x = 0.5 + (k - (n - 1) / 2) * gap
        color = c["color"]
        if size == "OVER_SHOULDER" and k == 0:             # foreground shoulder: big, dark, at the edge
            scale, x, color = 1.9, 0.1, _shade(color, 0.45)
        elif size == "OVER_SHOULDER":
            x = 0.62 + (k - 1) * 0.12
        if size == "BIRDS_EYE":
            scale *= 0.7
        y = max(0.62 + 0.3 * scale, 0.38 + 0.78 * scale) + nudge
        out.append({"x": round(x, 4), "y": round(y, 4), "scale": round(scale, 4), "color": color, "name": c["name"]})
    return sorted(out, key=lambda f: f["y"])               # back to front


def figure_geometry(fig: dict, w: float, h: float) -> dict:
    """Pixel shapes of one blob-person: body ellipse, head circle, two eyes (all in w x h space)."""
    fh = fig["scale"] * h
    cx, feet = fig["x"] * w, fig["y"] * h
    head_r = 0.2 * fh
    head = (cx, feet - 0.78 * fh, head_r)
    body = (cx, feet - 0.28 * fh, 0.24 * fh, 0.28 * fh)    # center x, y, radius x, radius y
    eyes = [(cx + s * 0.075 * fh, head[1] - 0.02 * fh, 0.05 * fh) for s in (-1, 1)]
    return {"head": head, "body": body, "eyes": eyes, "outline": _shade(fig["color"], 0.6)}


def _lerp(a: str, b: str, t: float) -> str:
    return _to_hex(tuple(x + (y - x) * t for x, y in zip(_hex(a), _hex(b))))


# ----------------------------------------------------------------------------- HTML storyboard
def _svg(shot: dict, bible: dict) -> str:
    w, h = 160, 90
    col, figs = scene_colors(shot, bible), layout_figures(shot, bible)
    hz = col["horizon"] * h
    gid = html.escape(shot["id"], quote=True)
    parts = [f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="framing sketch of shot {gid}">',
             f'<defs><linearGradient id="g{gid}" x1="0" y1="0" x2="0" y2="1">'
             f'<stop offset="0" stop-color="{col["sky_top"]}"/><stop offset="1" stop-color="{col["sky_bottom"]}"/>'
             f'</linearGradient></defs>',
             f'<rect width="{w}" height="{h}" fill="url(#g{gid})"/>',
             f'<rect y="{hz:.1f}" width="{w}" height="{h - hz:.1f}" fill="{col["ground"]}"/>']
    for f in figs:
        g = figure_geometry(f, w, h)
        hx, hy, hr = g["head"]
        bx, by, brx, bry = g["body"]
        sw = max(0.2, f["scale"] * 0.8)
        parts.append(f'<ellipse cx="{bx:.1f}" cy="{by:.1f}" rx="{brx:.1f}" ry="{bry:.1f}" fill="{f["color"]}" '
                     f'stroke="{g["outline"]}" stroke-width="{sw:.2f}"/>')
        parts.append(f'<circle cx="{hx:.1f}" cy="{hy:.1f}" r="{hr:.1f}" fill="{f["color"]}" '
                     f'stroke="{g["outline"]}" stroke-width="{sw:.2f}"/>')
        for ex, ey, er in g["eyes"]:
            parts.append(f'<circle cx="{ex:.1f}" cy="{ey:.1f}" r="{er:.1f}" fill="#fff"/>'
                         f'<circle cx="{ex:.1f}" cy="{ey + er * 0.1:.1f}" r="{er * 0.5:.1f}" fill="#222"/>')
    parts.append("</svg>")
    return "".join(parts)


CSS = """
:root{color-scheme:light dark;--bg:#f4f1ec;--fg:#222;--card:#fff;--mut:#666;--line:#ddd}
@media (prefers-color-scheme:dark){:root{--bg:#1c1b1a;--fg:#eee;--card:#2a2928;--mut:#aaa;--line:#444}}
body{margin:0;padding:16px;background:var(--bg);color:var(--fg);font:15px/1.4 system-ui,sans-serif}
h1{margin:0 0 4px}h2{margin:32px 0 4px;border-bottom:2px solid var(--line)}h3{margin:20px 0 8px}
.sub{color:var(--mut)}.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;overflow:hidden}
.card svg{display:block;width:100%;height:auto}.body{padding:8px 10px}
.id{font:600 12px ui-monospace,monospace}.meta{font-size:12px;color:var(--mut)}
.act{margin:6px 0}.dlg{margin:4px 0;font-style:italic}.dlg b{font-style:normal}
"""


def write_storyboard_html(proj: Project) -> Path:
    """out/storyboard.html: one self-contained page, cards grouped by sequence and scene."""
    e = html.escape
    bible = proj.bible
    chars = {c["id"]: c["name"] for c in bible["characters"]}
    shots = proj.shots()
    by_scene: dict[str, list] = {}
    for s in shots:
        by_scene.setdefault(s["scene_id"], []).append(s)
    total = sum(s["duration_s"] for s in shots)
    out = [f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
           f'<meta name="viewport" content="width=device-width,initial-scale=1">'
           f'<title>{e(bible["title"])} - storyboard</title><style>{CSS}</style></head><body>',
           f'<h1>{e(bible["title"])}</h1><p class="sub">{e(bible["logline"])}<br>'
           f'{len(shots)} shots, {total / 60:.1f} minutes</p>']
    for seq in proj.sequences():
        out.append(f'<h2>{e(seq["id"])}: {e(seq["title"])}</h2>')
        if not proj.has("sequences", f"{seq['id']}.json"):
            continue
        for scene in proj.load("sequences", f"{seq['id']}.json")["scenes"]:
            out.append(f'<h3>{e(scene["title"])}</h3><div class="grid">')
            for s in by_scene.get(scene["id"], []):
                dlg = "".join(f'<div class="dlg"><b>{e(chars.get(d["character"], d["character"]))}:</b> {e(d["line"])}</div>'
                              for d in s["dialogue"])
                out.append(
                    f'<div class="card">{_svg(s, bible)}<div class="body">'
                    f'<div class="id">{e(s["id"])}</div>'
                    f'<div class="meta">{e(s["size"])} / {e(s["angle"])} / {s["lens_mm"]:g}mm / '
                    f'{e(s["movement"])} / {s["duration_s"]:g}s</div>'
                    f'<div class="act">{e(s["action"])}</div>{dlg}</div></div>')
            out.append("</div>")
    out.append("</body></html>")
    f = proj.p("out", "storyboard.html")
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("\n".join(out), encoding="utf-8")
    return f


# ----------------------------------------------------------------------------- PIL card
def _font(size: int, bold: bool = False):
    from PIL import ImageFont
    try:
        return ImageFont.truetype(FONT_BOLD_PATH if bold else FONT_PATH, size)
    except OSError:
        return ImageFont.load_default()


def _wrap(draw, text: str, font, max_w: float, max_lines: int) -> list[str]:
    """Word-wrap to max_w pixels, at most max_lines lines (last one ends with an ellipsis if cut)."""
    lines, cur = [], ""
    for word in text.split():
        trial = f"{cur} {word}".strip()
        if draw.textlength(trial, font=font) <= max_w:
            cur = trial
            continue
        if cur:
            lines.append(cur)
        while draw.textlength(word, font=font) > max_w and len(word) > 1:   # a single giant word
            cut = len(word)
            while cut > 1 and draw.textlength(word[:cut], font=font) > max_w:
                cut -= 1
            lines.append(word[:cut])
            word = word[cut:]
        cur = word
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]
        while last and draw.textlength(last + "...", font=font) > max_w:
            last = last[:-1]
        lines[-1] = last.rstrip() + "..."
    return lines


def render_card(proj: Project, shot: dict, path, size=(1280, 720)) -> None:
    """Write a PNG storyboard card: framing sketch plus scene title, shot id, action and dialogue."""
    from PIL import Image, ImageDraw
    w, h = int(size[0]), int(size[1])
    bible = proj.bible
    col, figs = scene_colors(shot, bible), layout_figures(shot, bible)
    img = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(img)
    hz = int(col["horizon"] * h)
    for y in range(hz):
        d.line([(0, y), (w, y)], fill=_lerp(col["sky_top"], col["sky_bottom"], y / max(hz, 1)))
    d.rectangle([0, hz, w, h], fill=col["ground"])
    for f in figs:
        g = figure_geometry(f, w, h)
        bx, by, rx, ry = g["body"]
        hx, hy, hr = g["head"]
        lw = max(1, int(f["scale"] * h * 0.012))
        d.ellipse([bx - rx, by - ry, bx + rx, by + ry], fill=f["color"], outline=g["outline"], width=lw)
        d.ellipse([hx - hr, hy - hr, hx + hr, hy + hr], fill=f["color"], outline=g["outline"], width=lw)
        for ex, ey, er in g["eyes"]:
            d.ellipse([ex - er, ey - er, ex + er, ey + er], fill="#ffffff")
            d.ellipse([ex - er / 2, ey - er / 2 + er * 0.1, ex + er / 2, ey + er / 2 + er * 0.1], fill="#222222")

    # text overlays on translucent bands so they stay readable on any background
    k = h / 720
    pad = int(16 * k)
    over = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(over)
    f_title, f_meta, f_text = _font(int(26 * k), True), _font(int(20 * k)), _font(int(24 * k))
    top_h = int(80 * k)
    od.rectangle([0, 0, w, top_h], fill=(0, 0, 0, 150))
    bottom_h = int(h * 0.3)
    od.rectangle([0, h - bottom_h, w, h], fill=(0, 0, 0, 170))
    img = Image.alpha_composite(img.convert("RGBA"), over).convert("RGB")
    d = ImageDraw.Draw(img)
    maxw = w - 2 * pad
    title = _wrap(d, shot.get("scene_title", ""), f_title, maxw * 0.62, 1)
    d.text((pad, int(8 * k)), title[0] if title else "", font=f_title, fill="#ffffff")
    d.text((pad, int(46 * k)), f"{shot['id']}  {shot['size']} / {shot['angle']} / {shot['lens_mm']:g}mm / "
           f"{shot['movement']} / {shot['duration_s']:g}s", font=f_meta, fill="#ffd27a")
    names = {c["id"]: c["name"] for c in bible["characters"]}
    texts = [(shot["action"], "#ffffff")] + [(f"{names.get(x['character'], x['character'])}: \"{x['line']}\"", "#9fe3ff")
                                             for x in shot["dialogue"]]
    line_h = int(30 * k)
    max_lines = max(1, (bottom_h - pad) // line_h)
    y = h - bottom_h + pad // 2
    budget = max_lines
    for i, (text, fill) in enumerate(texts):
        remaining = len(texts) - i - 1
        share = max(1, budget - remaining)                 # leave a line for each later paragraph
        for ln in _wrap(d, text, f_text, maxw, share):
            d.text((pad, y), ln, font=f_text, fill=fill)
            y += line_h
            budget -= 1
        if budget <= 0:
            break
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    img.save(path, "PNG")


# ----------------------------------------------------------------------------- animatic
AUDIO_EXTS = ("wav", "mp3", "m4a", "ogg")
RATE = 24000  # mono PCM rate for the temporary soundtrack


def _run(cmd: list[str]) -> None:
    r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    if r.returncode:
        raise RuntimeError(f"{cmd[0]} failed: {r.stderr[-800:]}")


def _run_with_progress(cmd: list[str], total_s: float, log, label: str) -> None:
    """Run ffmpeg, logging a line each time another ~10% of `total_s` of video has been encoded."""
    with tempfile.TemporaryFile("w+") as err:
        with subprocess.Popen(cmd[:1] + ["-progress", "pipe:1", "-nostats"] + cmd[1:], stdout=subprocess.PIPE,
                              stderr=err, text=True) as proc:
            last = 0
            for line in proc.stdout:
                if line.startswith("out_time_us=") and total_s > 0:
                    try:
                        pct = int(min(99, int(line.split("=")[1]) / 1e6 / total_s * 100))
                    except ValueError:
                        continue
                    if pct >= last + 10:
                        last = pct // 10 * 10
                        log(f"{label}: {last}% encoded")
        if proc.returncode:
            err.seek(0)
            raise RuntimeError(f"{Path(cmd[0]).name} failed: {err.read()[-800:]}")


def _find_audio(proj: Project, shot_id: str) -> Path | None:
    for ext in AUDIO_EXTS:
        f = proj.p("audio", f"{shot_id}.{ext}")
        if f.is_file():
            return f
    return None


def _write_soundtrack(proj: Project, shots: list[dict], wav_path: Path, ffmpeg: str) -> None:
    """Stream one mono WAV: each shot's audio (padded / cut to its duration) or silence."""
    done = 0.0
    written = 0
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(RATE)
        for s in shots:
            done += s["duration_s"]
            want = int(round(done * RATE)) - written          # cumulative target keeps total exact
            data = b""
            src = _find_audio(proj, s["id"])
            if src:
                r = subprocess.run([ffmpeg, "-v", "error", "-i", str(src), "-t", f"{want / RATE:.3f}", "-f", "s16le",
                                    "-ac", "1", "-ar", str(RATE), "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                data = r.stdout[: want * 2]
            data += b"\x00\x00" * (want - len(data) // 2)
            wf.writeframes(data)
            written += want


def write_animatic(proj: Project, log=print) -> Path:
    """out/animatic.mp4: every shot's card held for its duration, with audio if present, else silence."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found on PATH; it is needed for the animatic")
    shots = proj.shots()
    if not shots:
        raise RuntimeError("no shots yet; run the shot-list stage first")
    meta = proj.meta
    fps = fps_of(meta)
    res = meta.get("resolution") or [1920, 1080]
    w, h = int(res[0]) // 2 * 2, int(res[1]) // 2 * 2
    out = proj.p("out", "animatic.mp4")
    out.parent.mkdir(parents=True, exist_ok=True)
    for old in list(out.parent.glob("animatic_*")) + list(out.parent.glob("animatic.part.*")):   # killed earlier run
        shutil.rmtree(old, ignore_errors=True) if old.is_dir() else old.unlink(missing_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="animatic_", dir=out.parent))
    part = out.with_name("animatic.part.mp4")       # encode here, rename when whole: status never sees half a file
    try:
        lines = []
        for i, s in enumerate(shots, 1):
            card = tmp / f"card_{i:05d}.png"
            render_card(proj, s, card, (w, h))
            lines += [f"file '{card.name}'", f"duration {s['duration_s']:.3f}"]
            if i % 25 == 0 or i == len(shots):
                log(f"animatic: rendered {i}/{len(shots)} cards")
        lines.append(f"file '{(tmp / f'card_{len(shots):05d}.png').name}'")   # concat demuxer drops the last duration
        (tmp / "cards.txt").write_text("\n".join(lines) + "\n")
        total = sum(s["duration_s"] for s in shots)
        cmd = [ffmpeg, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(tmp / "cards.txt")]
        if any(_find_audio(proj, s["id"]) for s in shots):
            log("animatic: mixing shot audio")
            wav = tmp / "soundtrack.wav"
            _write_soundtrack(proj, shots, wav, ffmpeg)
            cmd += ["-i", str(wav)]
        else:
            cmd += ["-f", "lavfi", "-i", f"anullsrc=r=44100:cl=mono"]
        cmd += ["-vf", f"fps={fps},scale={w}:{h},format=yuv420p", "-c:v", "libx264", "-preset", "veryfast",
                "-crf", "20", "-c:a", "aac", "-b:a", "96k", "-ar", "44100", "-t", f"{total:.3f}",
                "-movflags", "+faststart", str(part)]
        log(f"animatic: encoding {total / 60:.1f} minutes at {w}x{h} {fps}fps")
        _run_with_progress(cmd, total, log, "animatic")
        part.replace(out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        part.unlink(missing_ok=True)
    log(f"animatic: wrote {out}")
    return out
