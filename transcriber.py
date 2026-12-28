"""Transcrição local com faster-whisper (CPU, português)."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import wave
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

import numpy as np
from faster_whisper import WhisperModel

ProgressFn = Callable[[float, str], None] | None


@dataclass
class TranscriptSegment:
    start: float
    end: float
    text: str

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "TranscriptSegment":
        return cls(
            start=float(data["start"]),
            end=float(data["end"]),
            text=str(data["text"]).strip(),
        )


def find_ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    roots = [Path.cwd(), Path(__file__).resolve().parent]
    for root in roots:
        win_path = root / "ffmpeg" / "bin" / "ffmpeg.exe"
        if win_path.is_file():
            return str(win_path)
    raise FileNotFoundError(
        "O conversor de vídeo ainda não está pronto. Feche o aplicativo e abra de novo pelo Abrir Gerador.exe."
    )


def convert_audio_to_wav(source: Path, dest: Path) -> Path:
    """Converte qualquer formato suportado para WAV 16 kHz mono (entrada da Whisper)."""
    ffmpeg = find_ffmpeg()
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg,
        "-y",
        "-nostdin",
        "-i",
        str(source),
        "-ar",
        "16000",
        "-ac",
        "1",
        "-c:a",
        "pcm_s16le",
        str(dest),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    if proc.returncode != 0:
        raise RuntimeError(
            "Falha ao converter áudio com ffmpeg.\n"
            + (proc.stderr or proc.stdout or "sem detalhes")
        )
    return dest


def read_wav_16k_mono(path: Path) -> np.ndarray:
    """Lê o WAV já convertido, sem passar pelo PyAV."""
    with wave.open(str(path), "rb") as wf:
        channels = wf.getnchannels()
        sample_rate = wf.getframerate()
        sample_width = wf.getsampwidth()
        frames = wf.readframes(wf.getnframes())
    if channels != 1 or sample_rate != 16000 or sample_width != 2:
        raise RuntimeError(
            "O WAV intermediário precisa ser mono, 16 kHz e 16 bits."
        )
    return np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0


_model_cache: WhisperModel | None = None


def get_model(device: str = "cpu", compute_type: str = "int8") -> WhisperModel:
    global _model_cache
    if _model_cache is None:
        _model_cache = WhisperModel("small", device=device, compute_type=compute_type)
    return _model_cache


def transcribe_audio(
    audio_path: Path,
    progress: ProgressFn = None,
    language: str = "pt",
) -> list[TranscriptSegment]:
    if progress:
        progress(0.05, "Convertendo áudio para WAV…")

    with tempfile.TemporaryDirectory() as tmp:
        wav_path = Path(tmp) / "audio_16k.wav"
        convert_audio_to_wav(audio_path, wav_path)
        # faster-whisper 1.2.1 chama av.open(..., metadata_errors=...), e o PyAV
        # instalado não aceita esse argumento. O array evita essa abertura.
        audio = read_wav_16k_mono(wav_path)

        if progress:
            progress(0.15, "Carregando modelo de transcrição (primeira vez pode demorar)…")

        model = get_model()
        if progress:
            progress(0.25, "Transcrevendo…")

        segments_iter, _info = model.transcribe(
            audio,
            language=language,
            beam_size=5,
            vad_filter=True,
            vad_parameters=dict(min_silence_duration_ms=500),
        )

        segments: list[TranscriptSegment] = []
        for seg in segments_iter:
            text = (seg.text or "").strip()
            if not text:
                continue
            segments.append(
                TranscriptSegment(start=float(seg.start), end=float(seg.end), text=text)
            )

    if progress:
        progress(1.0, "Transcrição concluída.")

    return segments


def segments_to_json(segments: list[TranscriptSegment]) -> str:
    return json.dumps([s.to_dict() for s in segments], ensure_ascii=False, indent=2)


def segments_from_json(raw: str) -> list[TranscriptSegment]:
    data = json.loads(raw)
    if not isinstance(data, list):
        raise ValueError("JSON de legendas deve ser uma lista de segmentos.")
    segments = []
    for item in data:
        if not isinstance(item, dict):
            raise ValueError("Cada legenda precisa ter início, fim e texto.")
        segments.append(TranscriptSegment.from_dict(item))
    return segments


def segments_to_srt(segments: list[TranscriptSegment]) -> str:
    lines: list[str] = []
    for i, seg in enumerate(segments, start=1):
        lines.append(str(i))
        lines.append(f"{_ts_srt(seg.start)} --> {_ts_srt(seg.end)}")
        lines.append(seg.text)
        lines.append("")
    return "\n".join(lines)


def _ts_srt(seconds: float) -> str:
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    ms = int(round((seconds - int(seconds)) * 1000))
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"