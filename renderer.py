"""Compositor de vídeo vertical (audiograma 1080x1920) via Pillow + ffmpeg."""

from __future__ import annotations

import copy
import math
import subprocess
import tempfile
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from transcriber import TranscriptSegment, find_ffmpeg, convert_audio_to_wav

ProgressFn = Callable[[float, str], None] | None

WIDTH = 1080
HEIGHT = 1920
FPS = 30
END_CARD_SECONDS = 4.0
INTRO_FADE_SECONDS = 1.0

# Posições iniciais. No editor, a onda e a legenda também podem ser movidas.
WAVE_BOX = {"x": 160, "y": 1080, "w": 760, "h": 80}
SUBTITLE_BOX = {"x": 80, "y": 1440, "w": 920, "h": 160}
WAVE_BOX_PLAIN = {"x": 160, "y": 1400, "w": 760, "h": 80}
SUBTITLE_BOX_PLAIN = {"x": 80, "y": 1200, "w": 920, "h": 160}
N_BARS = 72

# Quantos quadros de áudio cada barra representa. A direita continua sendo o agora.
WAVE_SPEEDS = {"Lenta": 4, "Normal": 2, "Rápida": 1}

TEXT_KEYS = ("title", "highlight", "credit", "footer_name", "footer_handle")
BOX_KEYS = ("photo", "background", "wave", "subtitle")


def layout_boxes(has_photo: bool) -> dict:
    if has_photo:
        return {"wave": dict(WAVE_BOX), "subtitle": dict(SUBTITLE_BOX)}
    return {"wave": dict(WAVE_BOX_PLAIN), "subtitle": dict(SUBTITLE_BOX_PLAIN)}


def default_layout(has_photo: bool = True) -> dict:
    layout = _photo_layout()
    if has_photo:
        return layout
    layout["title"].update({"x": 120, "y": 960, "align": "left"})
    layout["highlight"].update({"x": 120, "y": 1040, "align": "left"})
    layout["credit"].update({"x": 120, "y": 1120, "align": "left"})
    layout["footer_name"].update({"x": 120, "y": 1520, "align": "left"})
    layout["footer_handle"].update({"x": 120, "y": 1560, "align": "left"})
    layout["wave"] = dict(WAVE_BOX_PLAIN)
    layout["subtitle"] = dict(SUBTITLE_BOX_PLAIN)
    return layout


def _photo_layout() -> dict:
    return {
        "background": {"x": 0, "y": 0, "w": WIDTH, "h": HEIGHT},
        "photo": {"x": 120, "y": 120, "w": 840, "h": 880},
        "wave": dict(WAVE_BOX),
        "subtitle": dict(SUBTITLE_BOX),
        "title": {
            "text": "Mergulhos da Alma",
            "x": 120,
            "y": 1200,
            "font_size": 34,
            "color": "#8D7F70",
            "align": "left",
            "bold": False,
        },
        "highlight": {
            "text": "Testemunho",
            "x": 120,
            "y": 1280,
            "font_size": 64,
            "color": "#3C342E",
            "align": "left",
            "bold": True,
        },
        "credit": {
            "text": "",
            "x": 120,
            "y": 1360,
            "font_size": 32,
            "color": "#8D7F70",
            "align": "left",
            "bold": False,
        },
        "footer_name": {
            "text": "Cleusa Donella",
            "x": 120,
            "y": 1800,
            "font_size": 36,
            "color": "#3C342E",
            "align": "left",
            "bold": True,
        },
        "footer_handle": {
            "text": "@cleumariah_luzestelar",
            "x": 120,
            "y": 1840,
            "font_size": 30,
            "color": "#6B5644",
            "align": "left",
            "bold": False,
        },
    }


@dataclass
class RenderConfig:
    bg_color: str = "#F3E6C8"
    accent_color: str = "#6B5644"
    title_top: str = "Mergulhos da Alma"
    highlight: str = "Testemunho"
    credit: str = ""
    end_card_enabled: bool = True
    end_title: str = "Mergulhos da Alma"
    end_subtitle: str = "Instagram, YouTube e TikTok"
    end_cta: str = "@cleumariah_luzestelar"
    wave_speed: str = "Normal"
    layout: dict = field(default_factory=default_layout)


def hex_to_rgb(color: str) -> tuple[int, int, int]:
    c = (color or "").lstrip("#")
    if len(c) != 6:
        return (60, 50, 45)
    try:
        return tuple(int(c[i : i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return (60, 50, 45)


def wave_step(speed: str) -> int:
    return int(WAVE_SPEEDS.get(speed, WAVE_SPEEDS["Normal"]))


def get_fonts() -> dict[str, Path]:
    root = Path(__file__).parent / "assets" / "fonts"
    regular = root / "Inter-Regular.ttf"
    bold = root / "Inter-Bold.ttf"
    if not regular.is_file():
        regular = Path("C:/Windows/Fonts/segoeui.ttf")
    if not bold.is_file():
        bold = Path("C:/Windows/Fonts/segoeuib.ttf")
    return {"regular": regular, "bold": bold}


_FONT_CACHE: dict[tuple[str, int], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}


def load_font(path: Path, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    key = (str(path), max(8, int(size)))
    cached = _FONT_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        font = ImageFont.truetype(key[0], size=key[1])
    except OSError:
        font = ImageFont.load_default()
    _FONT_CACHE[key] = font
    return font


def read_wav_mono(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as wf:
        sr = wf.getframerate()
        frames = wf.readframes(wf.getnframes())
        sw = wf.getsampwidth()
        ch = wf.getnchannels()
    if sw == 2:
        data = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    elif sw == 4:
        data = np.frombuffer(frames, dtype=np.int32).astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"Largura de amostra não suportada: {sw}")
    if ch > 1:
        data = data.reshape(-1, ch).mean(axis=1)
    return data, sr


def write_wav_mono(path: Path, audio: np.ndarray, sr: int) -> None:
    clipped = np.clip(audio, -1.0, 1.0)
    pcm = (clipped * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def compute_rms_envelope(audio: np.ndarray, sr: int, fps: int) -> np.ndarray:
    """Um nível por quadro de vídeo. O quadro i corresponde ao instante i/fps."""
    spf = max(1, int(round(sr / fps)))
    if len(audio) == 0:
        return np.zeros(1, dtype=np.float32)
    n_frames = int(math.ceil(len(audio) / spf))
    padded = np.zeros(n_frames * spf, dtype=np.float32)
    padded[: len(audio)] = audio
    chunks = padded.reshape(n_frames, spf)
    env = np.sqrt(np.mean(chunks * chunks, axis=1)).astype(np.float32)
    peak = float(np.percentile(env, 98) or env.max() or 1.0)
    env = np.clip(env / peak, 0, 1)
    smooth = env.copy()
    for i in range(1, len(smooth)):
        smooth[i] = 0.72 * env[i] + 0.28 * smooth[i - 1]
    return smooth


def waveform_levels(
    envelope: np.ndarray,
    frame_idx: int,
    n_bars: int = N_BARS,
    step: int = 1,
) -> list[float]:
    """Histórico que entra pela direita: a barra da direita é o instante atual."""
    levels: list[float] = []
    env_len = len(envelope)
    step = max(1, int(step))
    for i in range(n_bars):
        age = (n_bars - 1 - i) * step
        src = frame_idx - age
        if src < 0 or src >= env_len:
            levels.append(0.0)
        else:
            levels.append(float(envelope[src]))
    return levels


def _cover_crop(img: Image.Image, target_w: int, target_h: int, top_bias: float = 0.0) -> Image.Image:
    iw, ih = img.size
    scale = max(target_w / max(1, iw), target_h / max(1, ih))
    nw, nh = max(1, int(iw * scale)), max(1, int(ih * scale))
    img = img.resize((nw, nh), Image.Resampling.LANCZOS)
    left = (nw - target_w) // 2
    top = max(0, (nh - target_h) // 2 - int(target_h * top_bias))
    top = min(top, max(0, nh - target_h))
    return img.crop((left, top, left + target_w, top + target_h))


def prepare_portrait_photo(image_path: Path, target_w: int, target_h: int) -> Image.Image:
    target_w = max(40, int(target_w))
    target_h = max(40, int(target_h))
    img = ImageOps.exif_transpose(Image.open(image_path)).convert("RGBA")
    img = _cover_crop(img, target_w, target_h, top_bias=0.04)

    radius = max(18, int(min(target_w, target_h) * 0.045))
    mask = Image.new("L", (target_w, target_h), 0)
    mdraw = ImageDraw.Draw(mask)
    mdraw.rounded_rectangle((0, 0, target_w - 1, target_h - 1), radius=radius, fill=255)

    fade = Image.new("L", (target_w, target_h), 255)
    fdraw = ImageDraw.Draw(fade)
    fade_h = max(24, int(target_h * 0.12))
    for i in range(fade_h):
        alpha = int(255 * (1 - (i / fade_h) ** 1.15))
        y = target_h - fade_h + i
        fdraw.line([(0, y), (target_w, y)], fill=alpha)
    mask = Image.fromarray(
        np.minimum(np.asarray(mask), np.asarray(fade)).astype(np.uint8), mode="L"
    )
    mask = mask.filter(ImageFilter.GaussianBlur(radius=1.2))
    img.putalpha(mask)
    return img


def prepare_background_photo(image_path: Path, target_w: int, target_h: int) -> Image.Image:
    target_w = max(40, int(target_w))
    target_h = max(40, int(target_h))
    img = ImageOps.exif_transpose(Image.open(image_path)).convert("RGB")
    return _cover_crop(img, target_w, target_h)


def make_background(cfg: RenderConfig) -> Image.Image:
    return Image.new("RGB", (WIDTH, HEIGHT), hex_to_rgb(cfg.bg_color))


def wrap_text(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> list[str]:
    words = text.split()
    if not words:
        return [""]
    lines: list[str] = []
    cur = words[0]
    for w in words[1:]:
        test = f"{cur} {w}"
        if draw.textlength(test, font=font) <= max_width:
            cur = test
        else:
            lines.append(cur)
            cur = w
    lines.append(cur)
    return lines


def _layout_of(cfg: RenderConfig, has_photo: bool = True) -> dict:
    layout = copy.deepcopy(default_layout(has_photo))
    incoming = cfg.layout or {}
    for key in BOX_KEYS + TEXT_KEYS:
        if isinstance(incoming.get(key), dict):
            layout[key].update(incoming[key])
    if cfg.title_top:
        layout["title"]["text"] = cfg.title_top
    if cfg.highlight:
        layout["highlight"]["text"] = cfg.highlight
    layout["credit"]["text"] = cfg.credit
    return layout


def background_tone(image_path: Path | None, box: dict, bg_color: str) -> str:
    """Sem foto de fundo, mantém as cores padrão. Com foto, escolhe texto claro ou escuro."""
    if not image_path or not Path(image_path).is_file():
        return "default"
    canvas = Image.new("RGB", (WIDTH, HEIGHT), hex_to_rgb(bg_color))
    draw_background_photo(canvas, Path(image_path), box)
    sample = canvas.resize((64, 114), Image.Resampling.BILINEAR)
    arr = np.asarray(sample).astype(np.float32)
    lum = 0.2126 * arr[:, :, 0] + 0.7152 * arr[:, :, 1] + 0.0722 * arr[:, :, 2]
    return "dark" if float(lum.mean()) < 140 else "light"


def contrast_colors(tone: str) -> dict[str, str] | None:
    if tone == "dark":
        return {
            "title": "#F3E6D4",
            "highlight": "#FFF8F0",
            "credit": "#F3E6D4",
            "footer_name": "#FFF8F0",
            "footer_handle": "#F3E6D4",
            "subtitle": "#FFF8F0",
            "wave": "#F3E6D4",
        }
    if tone == "light":
        return {
            "title": "#4A3F36",
            "highlight": "#2C241E",
            "credit": "#4A3F36",
            "footer_name": "#2C241E",
            "footer_handle": "#4A3F36",
            "subtitle": "#2C241E",
            "wave": "#3C342E",
        }
    return None


def apply_contrast(layout: dict, palette: dict | None, defaults: dict) -> None:
    """Troca só as cores padrão. Uma cor escolhida pela pessoa permanece."""
    if not palette:
        return
    for key in TEXT_KEYS:
        current = str(layout[key].get("color") or "").upper()
        base = str(defaults[key].get("color") or "").upper()
        if current == base:
            layout[key]["color"] = palette[key]


def draw_background_photo(base: Image.Image, image_path: Path, box: dict) -> None:
    x, y = int(box["x"]), int(box["y"])
    w, h = max(40, int(box["w"])), max(40, int(box["h"]))
    framed = prepare_background_photo(image_path, w, h)
    base.paste(framed, (x, y))


def draw_photo(base: Image.Image, image_path: Path, photo: dict, bg_color: str) -> None:
    x, y = int(photo["x"]), int(photo["y"])
    w, h = int(photo["w"]), int(photo["h"])
    framed = prepare_portrait_photo(image_path, w, h)
    base.paste(framed, (x, y), framed)
    radius = max(18, int(min(w, h) * 0.045))
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)
    border = hex_to_rgb(bg_color)
    border = tuple(max(0, c - 28) for c in border) + (180,)
    odraw.rounded_rectangle((x, y, x + w - 1, y + h - 1), radius=radius, outline=border, width=3)
    composed = Image.alpha_composite(base.convert("RGBA"), overlay)
    base.paste(composed.convert("RGB"))


def draw_styled_text(base: Image.Image, item: dict, fonts: dict[str, Path]) -> None:
    text = str(item.get("text") or "").strip()
    if not text:
        return
    draw = ImageDraw.Draw(base)
    bold = bool(item.get("bold"))
    font = load_font(fonts["bold"] if bold else fonts["regular"], int(item.get("font_size") or 32))
    align = item.get("align") or "left"
    anchor = {"left": "la", "center": "ma", "right": "ra"}.get(align, "la")
    x = float(item.get("x") or 0)
    draw.text(
        (x, float(item.get("y") or 0)),
        text,
        font=font,
        fill=hex_to_rgb(str(item.get("color") or "#3C342E")),
        anchor=anchor,
    )


def draw_waveform(
    base: Image.Image,
    frame_idx: int,
    envelope: np.ndarray,
    accent: tuple[int, int, int],
    step: int = 1,
    box: dict | None = None,
) -> None:
    draw = ImageDraw.Draw(base)
    box = box or WAVE_BOX
    n_bars = N_BARS
    gap = 4
    bar_w = max(3, int((box["w"] - gap * (n_bars - 1)) / n_bars))
    total_w = n_bars * bar_w + (n_bars - 1) * gap
    x0 = box["x"] + (box["w"] - total_w) // 2
    y_center = box["y"] + box["h"] // 2
    max_h = box["h"] - 8
    levels = waveform_levels(envelope, frame_idx, n_bars, step)
    for i, level in enumerate(levels):
        h = int(max(6, 8 + level * (max_h - 8)))
        x = x0 + i * (bar_w + gap)
        draw.rounded_rectangle(
            (x, y_center - h // 2, x + bar_w, y_center + h // 2),
            radius=max(1, bar_w // 2),
            fill=accent,
        )


def draw_subtitles(
    base: Image.Image,
    segments: list[TranscriptSegment],
    time_s: float,
    fonts: dict[str, Path],
    text_color: tuple[int, int, int] = (55, 46, 40),
    box: dict | None = None,
) -> None:
    box = box or SUBTITLE_BOX
    if time_s < 0:
        return
    active = None
    for seg in segments:
        if seg.start <= time_s < seg.end:
            active = seg
            break
    if active is None:
        return
    text = active.text.strip()
    if not text:
        return
    draw = ImageDraw.Draw(base)
    font = load_font(fonts["bold"], 46)
    max_w = box["w"]
    lines = wrap_text(draw, text, font, max_w)[:3]
    line_h = 58
    block_h = len(lines) * line_h
    y = box["y"] + max(0, (box["h"] - block_h) // 2)
    cx = box["x"] + box["w"] / 2
    for line in lines:
        draw.text((cx, y), line, font=font, fill=text_color, anchor="ma")
        y += line_h


def draw_end_card(
    base: Image.Image,
    cfg: RenderConfig,
    alpha: float,
    fonts: dict[str, Path],
    background_path: Path | None = None,
) -> None:
    tone = "default"
    if background_path and background_path.is_file():
        layout = _layout_of(cfg)
        tone = background_tone(background_path, layout["background"], cfg.bg_color)
        card = make_background(cfg)
        draw_background_photo(card, background_path, layout["background"])
        veil_rgb = (18, 16, 14) if tone == "dark" else hex_to_rgb(cfg.bg_color)
        veil = Image.new("RGBA", (WIDTH, HEIGHT), (*veil_rgb, 150))
        card = Image.alpha_composite(card.convert("RGBA"), veil).convert("RGB")
    else:
        card = make_background(cfg)
    accent = hex_to_rgb(cfg.accent_color)
    if alpha < 0.99:
        blended = Image.blend(base.convert("RGB"), card, alpha)
    else:
        blended = card
    draw = ImageDraw.Draw(blended)
    title_f = load_font(fonts["bold"], 64)
    sub_f = load_font(fonts["regular"], 40)
    cta_f = load_font(fonts["bold"], 36)
    y = HEIGHT // 2 - 120
    palette = contrast_colors(tone)
    ink = hex_to_rgb(palette["highlight"]) if palette else (40, 35, 32)
    sub_ink = hex_to_rgb(palette["title"]) if palette else (90, 80, 70)
    if cfg.end_title:
        draw.text((WIDTH // 2, y), cfg.end_title, font=title_f, fill=ink, anchor="ma")
        y += 80
    if cfg.end_subtitle:
        draw.text((WIDTH // 2, y), cfg.end_subtitle, font=sub_f, fill=sub_ink, anchor="ma")
        y += 100
    if cfg.end_cta:
        text = cfg.end_cta
        tw = draw.textlength(text, font=cta_f)
        px, py = 36, 18
        bw = int(tw) + px * 2
        bh = 56 + py
        bx = (WIDTH - bw) // 2
        by = y
        draw.rounded_rectangle((bx, by, bx + bw, by + bh), radius=bh // 2, fill=accent)
        draw.text((WIDTH // 2, by + bh // 2), text, font=cta_f, fill=(255, 255, 255), anchor="mm")
    base.paste(blended.convert("RGB"))


def apply_intro_fade(frame: Image.Image, time_s: float) -> Image.Image:
    if time_s >= INTRO_FADE_SECONDS:
        return frame
    alpha = max(0.0, min(1.0, time_s / INTRO_FADE_SECONDS))
    black = Image.new("RGB", frame.size, (0, 0, 0))
    return Image.blend(black, frame, alpha)


def convert_audio_for_video(source: Path, dest: Path) -> Path:
    """Áudio do vídeo em 48 kHz, sem reduzir para a taxa da transcrição."""
    ffmpeg = find_ffmpeg()
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
            ffmpeg,
            "-y",
            "-nostdin",
            "-i",
            str(source),
            "-ar",
            "48000",
        "-c:a",
        "pcm_s16le",
        str(dest),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    if proc.returncode != 0:
        raise RuntimeError(
            "Falha ao preparar o áudio do vídeo.\n" + (proc.stderr or proc.stdout or "")
        )
    return dest


def read_wav(path: Path) -> tuple[np.ndarray, int, int]:
    with wave.open(str(path), "rb") as wf:
        sr = wf.getframerate()
        channels = wf.getnchannels()
        frames = wf.readframes(wf.getnframes())
        sw = wf.getsampwidth()
    if sw != 2:
        raise ValueError(f"Largura de amostra não suportada: {sw}")
    data = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        data = data.reshape(-1, channels)
    return data, sr, channels


def write_wav(path: Path, audio: np.ndarray, sr: int, channels: int) -> None:
    clipped = np.clip(audio, -1.0, 1.0)
    pcm = (clipped * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def build_static_base(
    cfg: RenderConfig,
    image_path: Path | None,
    fonts: dict[str, Path],
    background_path: Path | None,
) -> tuple[Image.Image, dict, dict | None, tuple[int, int, int], tuple[int, int, int]]:
    has_photo = bool(image_path and Path(image_path).is_file())
    layout = _layout_of(cfg, has_photo)
    boxes = {
        "wave": layout.get("wave") or layout_boxes(has_photo)["wave"],
        "subtitle": layout.get("subtitle") or layout_boxes(has_photo)["subtitle"],
    }
    frame = make_background(cfg)
    if background_path and Path(background_path).is_file():
        draw_background_photo(frame, Path(background_path), layout["background"])
    tone = background_tone(background_path, layout["background"], cfg.bg_color)
    palette = contrast_colors(tone)
    apply_contrast(layout, palette, default_layout(has_photo))
    if has_photo:
        draw_photo(frame, Path(image_path), layout["photo"], cfg.bg_color)
    for key in TEXT_KEYS:
        draw_styled_text(frame, layout[key], fonts)
    wave_color = hex_to_rgb(palette["wave"]) if palette else hex_to_rgb(cfg.accent_color)
    subtitle_rgb = hex_to_rgb(palette["subtitle"]) if palette else (55, 46, 40)
    return frame, boxes, palette, wave_color, subtitle_rgb


def compose_frame(
    cfg: RenderConfig,
    image_path: Path | None,
    fonts: dict[str, Path],
    envelope: np.ndarray | None,
    frame_idx: int,
    segments: list[TranscriptSegment],
    time_s: float,
    show_motion: bool = True,
    background_path: Path | None = None,
) -> Image.Image:
    has_photo = bool(image_path and Path(image_path).is_file())
    layout = _layout_of(cfg, has_photo)
    boxes = {
        "wave": layout.get("wave") or layout_boxes(has_photo)["wave"],
        "subtitle": layout.get("subtitle") or layout_boxes(has_photo)["subtitle"],
    }
    frame = make_background(cfg)
    if background_path and Path(background_path).is_file():
        draw_background_photo(frame, Path(background_path), layout["background"])
    tone = background_tone(background_path, layout["background"], cfg.bg_color)
    palette = contrast_colors(tone)
    apply_contrast(layout, palette, default_layout(has_photo))
    if has_photo:
        draw_photo(frame, Path(image_path), layout["photo"], cfg.bg_color)
    wave_color = hex_to_rgb(palette["wave"]) if palette else hex_to_rgb(cfg.accent_color)
    if show_motion and envelope is not None:
        draw_waveform(
            frame,
            frame_idx,
            envelope,
            wave_color,
            wave_step(cfg.wave_speed),
            boxes["wave"],
        )
    for key in TEXT_KEYS:
        draw_styled_text(frame, layout[key], fonts)
    if show_motion:
        subtitle_rgb = hex_to_rgb(palette["subtitle"]) if palette else (55, 46, 40)
        draw_subtitles(frame, segments, time_s, fonts, subtitle_rgb, boxes["subtitle"])
    return frame


def render_still(
    image_path: Path | None,
    cfg: RenderConfig,
    segments: list[TranscriptSegment] | None = None,
    dest: Path | None = None,
    background_path: Path | None = None,
) -> Image.Image:
    fonts = get_fonts()
    demo = np.linspace(0.15, 1.0, N_BARS).astype(np.float32)
    demo = np.clip(demo * (0.55 + 0.45 * np.sin(np.linspace(0, 6, N_BARS))), 0.08, 1)
    frame = compose_frame(
        cfg,
        image_path,
        fonts,
        demo,
        N_BARS - 1,
        segments or [],
        0.0,
        show_motion=True,
        background_path=background_path,
    )
    if dest:
        dest.parent.mkdir(parents=True, exist_ok=True)
        frame.save(dest)
    return frame


def envelope_from_audio(audio_path: Path) -> list[float]:
    with tempfile.TemporaryDirectory() as tmp:
        wav_path = Path(tmp) / "audio.wav"
        convert_audio_to_wav(audio_path, wav_path)
        audio, sr = read_wav_mono(wav_path)
    return [round(float(v), 4) for v in compute_rms_envelope(audio, sr, FPS)]


def background_slot(
    time_s: float,
    intro: float,
    duration: float,
    count: int,
    fade: float = 0.4,
) -> tuple[int, int, float]:
    """Escolhe o fundo da fala e, no fim de cada trecho, a transição para o próximo."""
    if count <= 1 or duration <= 0:
        return 0, 0, 0.0
    local = min(max(time_s - intro, 0.0), max(0.0, duration - 1e-4))
    slot = duration / count
    idx = min(count - 1, int(local / slot))
    into = local - idx * slot
    if idx < count - 1 and into > slot - fade:
        alpha = min(1.0, (into - (slot - fade)) / fade)
        return idx, idx + 1, alpha
    return idx, idx, 0.0


def build_video(
    audio_path: Path,
    image_path: Path | None,
    segments: list[TranscriptSegment],
    output_path: Path,
    cfg: RenderConfig,
    progress: ProgressFn = None,
    background_path: Path | None = None,
    background_paths: list[Path] | None = None,
) -> Path:
    ffmpeg = find_ffmpeg()
    fonts = get_fonts()

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        wav_path = tmp_path / "audio.wav"
        convert_audio_to_wav(audio_path, wav_path)
        audio, sr = read_wav_mono(wav_path)
        duration = len(audio) / sr if sr else 0.0
        intro = INTRO_FADE_SECONDS
        end_extra = END_CARD_SECONDS if cfg.end_card_enabled else 0.0
        silence = np.zeros(int(round(sr * intro)), dtype=np.float32)
        padded = np.concatenate([silence, audio]) if silence.size else audio

        hq_path = tmp_path / "audio_hq.wav"
        convert_audio_for_video(audio_path, hq_path)
        hq_audio, hq_sr, hq_channels = read_wav(hq_path)
        hq_silence_shape = (int(round(hq_sr * intro)),) if hq_channels == 1 else (int(round(hq_sr * intro)), hq_channels)
        hq_silence = np.zeros(hq_silence_shape, dtype=np.float32)
        hq_padded = np.concatenate([hq_silence, hq_audio]) if hq_silence.size else hq_audio
        mux_path = tmp_path / "audio_mux.wav"
        write_wav(mux_path, hq_padded, hq_sr, hq_channels)
        if hq_sr:
            duration = len(hq_audio) / hq_sr

        total_duration = intro + duration + end_extra
        total_frames = max(1, int(round(total_duration * FPS)))
        envelope = compute_rms_envelope(padded, sr, FPS)
        speech_end = intro + duration
        last_speech_frame = max(0, int(round(speech_end * FPS)) - 1)

        bg_list = [Path(p) for p in (background_paths or []) if p and Path(p).is_file()]
        if not bg_list and background_path and Path(background_path).is_file():
            bg_list = [Path(background_path)]
        scenes = [
            build_static_base(cfg, image_path, fonts, path if bg_list else None)
            for path in (bg_list or [None])
        ]
        boxes = scenes[0][1]
        end_bg = bg_list[-1] if bg_list else None
        end_card = None
        if end_extra > 0:
            last_base, _boxes, _palette, last_wave, last_sub = scenes[-1]
            end_card = last_base.copy()
            draw_waveform(end_card, last_speech_frame, envelope, last_wave, wave_step(cfg.wave_speed), boxes["wave"])
            draw_subtitles(end_card, segments, duration, fonts, last_sub, boxes["subtitle"])
            draw_end_card(end_card, cfg, 1.0, fonts, end_bg)

        frames_dir = tmp_path / "frames"
        frames_dir.mkdir()
        for fi in range(total_frames):
            if progress and fi % 15 == 0:
                progress(min(0.95, fi / total_frames), f"Gerando quadros… {fi}/{total_frames}")
            t = fi / FPS
            scene_i, scene_j, bg_alpha = background_slot(t, intro, duration, len(scenes))
            base_i, _b, _p, wave_color, subtitle_rgb = scenes[scene_i]
            if t < speech_end:
                frame = base_i.copy()
                if bg_alpha > 0:
                    frame = Image.blend(frame, scenes[scene_j][0], bg_alpha)
                    if bg_alpha >= 0.5:
                        wave_color = scenes[scene_j][3]
                        subtitle_rgb = scenes[scene_j][4]
                draw_waveform(
                    frame,
                    fi,
                    envelope,
                    wave_color,
                    wave_step(cfg.wave_speed),
                    boxes["wave"],
                )
                draw_subtitles(frame, segments, t - intro, fonts, subtitle_rgb, boxes["subtitle"])
                frame = apply_intro_fade(frame, t)
            else:
                last_base, _b, _p, wave_color, subtitle_rgb = scenes[-1]
                frame = last_base.copy()
                draw_waveform(
                    frame,
                    last_speech_frame,
                    envelope,
                    wave_color,
                    wave_step(cfg.wave_speed),
                    boxes["wave"],
                )
                draw_subtitles(frame, segments, duration, fonts, subtitle_rgb, boxes["subtitle"])
                fade_t = (t - speech_end) / max(0.001, END_CARD_SECONDS)
                alpha = min(1.0, max(0.0, fade_t / 0.35))
                if end_card is not None and alpha >= 0.99:
                    frame = end_card
                elif end_card is not None:
                    frame = Image.blend(frame, end_card, alpha)
            frame.save(frames_dir / f"frame_{fi:06d}.jpg", quality=90, subsampling=0)

        if progress:
            progress(0.96, "Codificando vídeo com ffmpeg…")

        output_path.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            ffmpeg,
            "-y",
            "-nostdin",
            "-framerate",
            str(FPS),
            "-i",
            str(frames_dir / "frame_%06d.jpg"),
            "-i",
            str(mux_path),
        ]
        if end_extra > 0:
            cmd += [
                "-filter_complex",
                f"[1:a]apad=pad_dur={end_extra:.3f}[aout]",
                "-map",
                "0:v",
                "-map",
                "[aout]",
            ]
        else:
            cmd += ["-map", "0:v", "-map", "1:a"]
        cmd += [
            "-t",
            f"{total_frames / FPS:.3f}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-preset",
            "veryfast",
            "-crf",
            "20",
            "-c:a",
            "aac",
            "-r",
            str(FPS),
            "-movflags",
            "+faststart",
            str(output_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        if proc.returncode != 0:
            raise RuntimeError(
                "ffmpeg falhou ao gerar o MP4.\n" + (proc.stderr or proc.stdout or "")
            )

    if progress:
        progress(1.0, "Vídeo pronto!")
    return output_path


def config_from_dict(d: dict) -> RenderConfig:
    data = {k: v for k, v in d.items() if k in RenderConfig.__dataclass_fields__}
    if "layout" not in data or not data["layout"]:
        data["layout"] = default_layout()
    if data.get("wave_speed") not in WAVE_SPEEDS:
        data["wave_speed"] = "Normal"
    return RenderConfig(**data)


def config_to_dict(cfg: RenderConfig) -> dict:
    from dataclasses import asdict

    return asdict(cfg)
