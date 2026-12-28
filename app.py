"""Interface Streamlit — Gerador de audiogramas verticais."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import tempfile
from pathlib import Path

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components
from PIL import Image, ImageOps

from renderer import (
    WAVE_SPEEDS,
    RenderConfig,
    build_video,
    config_from_dict,
    config_to_dict,
    background_tone,
    default_layout,
    envelope_from_audio,
    layout_boxes,
    wave_step,
)
from transcriber import (
    TranscriptSegment,
    find_ffmpeg,
    segments_from_json,
    segments_to_json,
    transcribe_audio,
)

ROOT = Path(__file__).parent
OUTPUT_DIR = ROOT / "output"

_EDITOR = components.declare_component(
    "audiogram_layout_editor",
    path=str(ROOT / "components" / "layout_editor"),
)
_WAVE = components.declare_component(
    "audiogram_wave_preview",
    path=str(ROOT / "components" / "wave_preview"),
)

st.set_page_config(
    page_title="Gerador de vídeos",
    page_icon="🎬",
    layout="wide",
)

st.markdown(
    """
    <style>
    [data-testid="stVideo"] {
        display: flex;
        justify-content: center;
    }
    [data-testid="stVideo"] video {
        max-height: calc(100vh - 140px);
        width: auto !important;
        max-width: min(100%, 420px);
        margin: 0 auto;
    }
    div[data-testid="stVerticalBlock"] h3 {
        margin-bottom: 0.2rem;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

st.title("Gerador de vídeos")
st.write("Monte o vídeo do depoimento em 5 passos. Só o áudio é obrigatório.")


def segments_to_dataframe(segments: list) -> pd.DataFrame:
    if not segments:
        return pd.DataFrame(columns=["início (s)", "fim (s)", "texto"])
    rows = [
        {"início (s)": round(s.start, 2), "fim (s)": round(s.end, 2), "texto": s.text}
        for s in segments
    ]
    return pd.DataFrame(rows)


def dataframe_to_segments(df: pd.DataFrame) -> list:
    out: list[TranscriptSegment] = []
    for _, row in df.iterrows():
        text = str(row.get("texto", "")).strip()
        if not text or text.lower() == "nan":
            continue
        try:
            start = float(row["início (s)"])
            end = float(row["fim (s)"])
        except (TypeError, ValueError):
            continue
        if end <= start:
            continue
        out.append(TranscriptSegment(start=start, end=end, text=text))
    return out


def photo_data_url(path: Path) -> str:
    with Image.open(path) as raw:
        img = ImageOps.exif_transpose(raw).convert("RGB")
        img.thumbnail((720, 720))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=82)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def preview_data_url(data: bytes, label: str) -> str:
    digest = hashlib.sha256(data).hexdigest()[:16]
    tmp = Path(tempfile.gettempdir()) / f"audiogram_{label}_{digest}.img"
    tmp.write_bytes(data)
    try:
        return photo_data_url(tmp)
    except Exception:
        return ""


def ensure_layout(layout: dict | None, has_photo: bool = True) -> dict:
    base = default_layout(has_photo)
    if not isinstance(layout, dict):
        return base
    for key, value in base.items():
        current = layout.get(key)
        if not isinstance(current, dict):
            layout[key] = value
        else:
            merged = dict(value)
            merged.update(current)
            layout[key] = merged
    return layout


def migrate_end_card(cfg: dict) -> None:
    if cfg.get("end_subtitle") in {"Histórias que transformam", "Instagram e YouTube"}:
        cfg["end_subtitle"] = "Instagram, YouTube e TikTok"
    if cfg.get("end_cta") == "Inscreva-se gratuitamente":
        cfg["end_cta"] = "@cleumariah_luzestelar"


def init_state() -> None:
    if "segments_json" not in st.session_state:
        st.session_state.segments_json = ""
    if "render_cfg" not in st.session_state:
        st.session_state.render_cfg = config_to_dict(RenderConfig())
    migrate_end_card(st.session_state.render_cfg)
    if "layout" not in st.session_state:
        st.session_state.layout = default_layout(False)
    if "layout_mode" not in st.session_state:
        st.session_state.layout_mode = ""
    if st.session_state.get("layout_rev") != 4:
        st.session_state.layout_mode = ""
        st.session_state.layout_rev = 4
    st.session_state.layout = ensure_layout(
        st.session_state.layout, st.session_state.layout_mode == "photo"
    )
    if "layout_sync" not in st.session_state:
        st.session_state.layout_sync = 0
    if "last_video" not in st.session_state:
        st.session_state.last_video = None
    if "wave_speed" not in st.session_state:
        st.session_state.wave_speed = "Normal"


def current_segments() -> list[TranscriptSegment]:
    raw = (st.session_state.segments_json or "").strip()
    if not raw:
        return []
    return segments_from_json(raw)


def cached_envelope(audio_bytes: bytes, audio_name: str) -> list[float]:
    digest = hashlib.sha256(audio_bytes).hexdigest()
    cached = st.session_state.get("wave_envelope")
    if isinstance(cached, dict) and cached.get("digest") == digest:
        return cached["levels"]
    suffix = Path(audio_name or "audio.ogg").suffix.lower()
    if suffix not in {".ogg", ".opus", ".mp3", ".wav", ".m4a", ".aac"}:
        suffix = ".ogg"
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / f"preview{suffix}"
        src.write_bytes(audio_bytes)
        levels = envelope_from_audio(src)
    st.session_state.wave_envelope = {"digest": digest, "levels": levels}
    return levels


init_state()

try:
    find_ffmpeg()
    ffmpeg_ready = True
except FileNotFoundError as e:
    ffmpeg_ready = False
    st.error(str(e))
    st.info("Feche esta janela e abra o aplicativo de novo pelo arquivo Abrir Gerador.exe.")

cfg_dict = st.session_state.render_cfg
migrate_end_card(cfg_dict)

st.subheader("1. Envie o áudio")
st.caption("Pode ser o áudio do WhatsApp ou um arquivo MP3, WAV ou M4A.")
audio_file = st.file_uploader(
    "Áudio do depoimento",
    type=["ogg", "opus", "mp3", "wav", "m4a", "aac"],
    label_visibility="collapsed",
)

if audio_file is not None:
    try:
        levels = cached_envelope(audio_file.getvalue(), audio_file.name or "audio.ogg")
        st.caption("Prévia da onda. O som atual entra pela direita.")
        _WAVE(
            envelope=levels,
            step=wave_step(cfg_dict.get("wave_speed", "Normal")),
            accent=cfg_dict.get("accent_color", "#6B5644"),
            key="wave_preview",
        )
    except Exception as exc:
        st.warning(f"Não foi possível montar o exemplo da onda: {exc}")

st.subheader("2. Escolha as fotos, se quiser")
st.caption("Sem foto da participante, o vídeo fica só com o fundo. Sem foto de fundo, usa a cor padrão.")
photo_col, background_col = st.columns(2)
with photo_col:
    photo_file = st.file_uploader(
        "Foto da participante (opcional)",
        type=["jpg", "jpeg", "png", "webp"],
        help="Sem foto, o vídeo fica só com o fundo.",
    )
with background_col:
    background_files = st.file_uploader(
        "Fotos de fundo (opcional)",
        type=["jpg", "jpeg", "png", "webp"],
        accept_multiple_files=True,
        help="Com várias fotos, o fundo troca ao longo do depoimento.",
    )

preview_bytes: bytes | None = None
if photo_file is not None:
    preview_bytes = photo_file.getvalue()

st.subheader("3. Monte o quadro")
st.write("Arraste os textos, a foto, a onda e a legenda. Clique em um item para mudar o texto ou a cor.")

photo_url = ""
if preview_bytes:
    photo_url = preview_data_url(preview_bytes, "photo")
    if not photo_url:
        st.warning("A foto enviada não pôde ser aberta. Envie um JPG, PNG ou WEBP válido.")

has_photo = bool(photo_url)
layout_mode = "photo" if has_photo else "plain"
prev_editor = st.session_state.get("layout_editor")
if isinstance(prev_editor, dict) and isinstance(prev_editor.get("layout"), dict):
    st.session_state.layout = ensure_layout(prev_editor["layout"], has_photo)

if st.session_state.get("layout_mode") != layout_mode:
    previous = st.session_state.layout
    fresh = default_layout(has_photo)
    for key in ("title", "highlight", "credit", "footer_name", "footer_handle"):
        old = previous.get(key) if isinstance(previous, dict) else None
        if isinstance(old, dict):
            for field in ("text", "color", "font_size", "bold"):
                if field in old:
                    fresh[key][field] = old[field]
    st.session_state.layout = fresh
    st.session_state.layout_mode = layout_mode
else:
    st.session_state.layout = ensure_layout(st.session_state.layout, has_photo)

background_urls: list[str] = []
background_payloads: list[bytes] = []
for item in background_files or []:
    payload = item.getvalue()
    url = preview_data_url(payload, "background")
    if url:
        background_urls.append(url)
        background_payloads.append(payload)
    else:
        st.warning(f"A foto de fundo {item.name} não pôde ser aberta e foi ignorada.")

preview_bg_index = 0
if len(background_urls) > 1:
    preview_bg_index = st.selectbox(
        "Fundo da prévia",
        options=list(range(len(background_urls))),
        format_func=lambda i: f"Fundo {i + 1}",
    )
background_url = background_urls[preview_bg_index] if background_urls else ""

bg_path_for_tone = None
if background_url:
    bg_path_for_tone = Path(tempfile.gettempdir()) / "audiogram_tone_background.img"
    bg_path_for_tone.write_bytes(background_payloads[preview_bg_index])
text_tone = background_tone(
    bg_path_for_tone,
    st.session_state.layout.get("background", default_layout(has_photo)["background"]),
    cfg_dict["bg_color"],
)

subtitle_preview = "A legenda aparece aqui"
try:
    segs_preview = current_segments()
    if segs_preview:
        subtitle_preview = segs_preview[0].text
except (json.JSONDecodeError, ValueError, KeyError):
    pass

editor_value = _EDITOR(
    layout=st.session_state.layout,
    defaults=default_layout(has_photo),
    locked=layout_boxes(has_photo),
    bg=cfg_dict["bg_color"],
    accent=cfg_dict["accent_color"],
    photo=photo_url,
    background=background_url,
    text_tone=text_tone,
    default_colors={
        key: default_layout(has_photo)[key]["color"]
        for key in ("title", "highlight", "credit", "footer_name", "footer_handle")
    },
    subtitle=subtitle_preview,
    sync_token=st.session_state.layout_sync,
    default=None,
    key="layout_editor",
)

if isinstance(editor_value, dict) and isinstance(editor_value.get("layout"), dict):
    st.session_state.layout = ensure_layout(editor_value["layout"], has_photo)

layout = st.session_state.layout
cfg_dict["title_top"] = layout.get("title", {}).get("text", "")
cfg_dict["highlight"] = layout.get("highlight", {}).get("text", "")
cfg_dict["credit"] = layout.get("credit", {}).get("text", "")
cfg_dict["layout"] = layout

with st.expander("Ajustes de cor, onda e tela final"):
    c1, c2, c3 = st.columns(3)
    with c1:
        cfg_dict["bg_color"] = st.color_picker("Cor de fundo", cfg_dict.get("bg_color", "#F3E6C8"))
    with c2:
        cfg_dict["accent_color"] = st.color_picker(
            "Cor da onda e do botão", cfg_dict.get("accent_color", "#6B5644")
        )
    with c3:
        cfg_dict["end_card_enabled"] = st.checkbox(
            "Incluir tela final de 4 segundos",
            value=cfg_dict.get("end_card_enabled", True),
        )

    if cfg_dict["end_card_enabled"]:
        e1, e2, e3 = st.columns(3)
        with e1:
            cfg_dict["end_title"] = st.text_input("Título final", cfg_dict.get("end_title", "Mergulhos da Alma"))
        with e2:
            cfg_dict["end_subtitle"] = st.text_input(
                "Subtítulo final", cfg_dict.get("end_subtitle", "Instagram, YouTube e TikTok")
            )
        with e3:
            cfg_dict["end_cta"] = st.text_input(
                "Texto do botão", cfg_dict.get("end_cta", "@cleumariah_luzestelar")
            )

    speed_labels = list(WAVE_SPEEDS.keys())
    current_speed = cfg_dict.get("wave_speed", st.session_state.wave_speed)
    if current_speed not in WAVE_SPEEDS:
        current_speed = "Normal"
    if "wave_speed_radio" not in st.session_state:
        st.session_state.wave_speed_radio = current_speed
    cfg_dict["wave_speed"] = st.radio(
        "Velocidade da onda",
        speed_labels,
        horizontal=True,
        help="Muda só o desenho da onda. O áudio permanece igual.",
        key="wave_speed_radio",
    )
    st.session_state.wave_speed = cfg_dict["wave_speed"]

st.session_state.render_cfg = cfg_dict

st.subheader("4. Revise as legendas")
if audio_file is None:
    st.info("Envie o áudio no passo 1 para transcrever.")
else:
    st.write("Clique para transformar a fala em texto. Depois corrija qualquer palavra na tabela.")

has_segments = bool((st.session_state.segments_json or "").strip())
transcribe_label = "Transcrever de novo" if has_segments else "Transcrever áudio"
if st.button(transcribe_label, type="primary", disabled=audio_file is None):
    with tempfile.TemporaryDirectory() as tmp:
        suffix = Path(audio_file.name or "audio.ogg").suffix.lower() or ".ogg"
        ap = Path(tmp) / f"audio{suffix}"
        ap.write_bytes(audio_file.getvalue())
        prog = st.progress(0.0, text="Ouvindo o áudio…")

        def on_prog(p: float, msg: str) -> None:
            prog.progress(min(1.0, p), text=msg)

        try:
            segs = transcribe_audio(ap, progress=on_prog)
            st.session_state.segments_json = segments_to_json(segs)
            prog.progress(1.0, text="Concluído!")
            st.success(f"{len(segs)} trechos transcritos. Confira o texto abaixo.")
        except Exception as exc:
            st.error(f"Não foi possível transcrever: {exc}")

json_before = st.session_state.segments_json
try:
    table_segments = segments_from_json(json_before) if json_before.strip() else []
except (json.JSONDecodeError, ValueError, KeyError):
    table_segments = None
    st.warning("As legendas estão em um formato inválido. Transcreva de novo ou corrija no campo avançado.")

edited_df = None
if table_segments is not None:
    edited_df = st.data_editor(
        segments_to_dataframe(table_segments),
        num_rows="dynamic",
        use_container_width=True,
        column_config={
            "início (s)": st.column_config.NumberColumn("Começa em (s)", format="%.2f"),
            "fim (s)": st.column_config.NumberColumn("Termina em (s)", format="%.2f"),
            "texto": st.column_config.TextColumn("Texto", width="large"),
        },
        hide_index=True,
    )

with st.expander("Colar legendas manualmente"):
    segments_edit = st.text_area(
        "Legendas",
        value=json_before,
        height=180,
        placeholder='[\n  {"start": 0.0, "end": 3.2, "text": "Olá, meu nome é Maria..."}\n]',
        label_visibility="collapsed",
    )

if segments_edit != json_before:
    st.session_state.segments_json = segments_edit
elif edited_df is not None:
    st.session_state.segments_json = segments_to_json(dataframe_to_segments(edited_df))

st.subheader("5. Gere e baixe o vídeo")
missing: list[str] = []
if not audio_file:
    missing.append("enviar o áudio")
if not (st.session_state.segments_json or "").strip():
    missing.append("transcrever as legendas")
if not ffmpeg_ready:
    missing.append("abrir de novo pelo Abrir Gerador.exe")

if missing:
    st.info("Para gerar o vídeo, falta: " + ", ".join(missing) + ".")
else:
    st.success("Tudo pronto. Clique em Gerar vídeo e aguarde a barra terminar.")

if st.button("Gerar vídeo", type="primary", disabled=bool(missing)):
    errors: list[str] = []
    image_path: Path | None = None
    segments: list[TranscriptSegment] = []
    raw_segments = (st.session_state.segments_json or "").strip()
    try:
        segments = segments_from_json(raw_segments)
    except (json.JSONDecodeError, ValueError, KeyError) as e:
        errors.append(f"Legendas inválidas: {e}")

    if errors:
        for err in errors:
            st.warning(err)
    else:
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            suffix = Path(audio_file.name or "audio.ogg").suffix.lower() or ".ogg"
            ap = tdir / f"audio{suffix}"
            ap.write_bytes(audio_file.getvalue())
            if photo_file is not None and photo_url:
                ip = tdir / "photo.img"
                ip.write_bytes(photo_file.getvalue())
                image_path = ip
            background_paths: list[Path] = []
            for i, payload in enumerate(background_payloads):
                path = tdir / f"background_{i}.img"
                path.write_bytes(payload)
                background_paths.append(path)

            out = OUTPUT_DIR / "audiograma.mp4"
            cfg = config_from_dict(st.session_state.render_cfg)
            bar = st.progress(0.0, text="Preparando…")

            def on_render(p: float, msg: str) -> None:
                bar.progress(min(1.0, p), text=msg)

            try:
                build_video(
                    ap,
                    image_path,
                    segments,
                    out,
                    cfg,
                    progress=on_render,
                    background_paths=background_paths,
                )
                st.session_state.last_video = str(out)
                bar.progress(1.0, text="Pronto!")
                st.success("Vídeo gerado. Assista abaixo e baixe o arquivo.")
            except Exception as exc:
                st.error(f"Erro ao gerar vídeo: {exc}")

if st.session_state.last_video and Path(st.session_state.last_video).is_file():
    st.video(st.session_state.last_video)
    with open(st.session_state.last_video, "rb") as f:
        st.download_button(
            "Baixar vídeo",
            data=f.read(),
            file_name="audiograma.mp4",
            mime="video/mp4",
            type="primary",
        )
