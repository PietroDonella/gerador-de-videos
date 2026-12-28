"""Abre o Gerador de vídeos, instalando o que faltar na primeira vez."""

from __future__ import annotations

import os
import queue
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
import zipfile
from pathlib import Path

APP_URL = "http://127.0.0.1:8501"
APP_PORT = 8501
PYTHON_VERSION = "3.12.10"
PYTHON_EMBED_URL = (
    f"https://www.python.org/ftp/python/{PYTHON_VERSION}/"
    f"python-{PYTHON_VERSION}-embed-amd64.zip"
)
GET_PIP_URL = "https://bootstrap.pypa.io/get-pip.py"
FFMPEG_URL = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200


def app_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


ROOT = app_root()
RUNTIME_DIR = ROOT / "runtime"
VENV_PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"
EMBED_PYTHON = RUNTIME_DIR / "python" / "python.exe"
FFMPEG_EXE = ROOT / "ffmpeg" / "bin" / "ffmpeg.exe"
LOG_PATH = ROOT / "output" / "launcher.log"


def log(message: str) -> None:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with LOG_PATH.open("a", encoding="utf-8") as fh:
        fh.write(message.rstrip() + "\n")


def hidden_kwargs() -> dict:
    if os.name != "nt":
        return {}
    return {"creationflags": CREATE_NO_WINDOW}


def run_checked(cmd: list[str], timeout: int | None = None) -> subprocess.CompletedProcess[str]:
    log(" ".join(cmd))
    proc = subprocess.run(
        cmd,
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=timeout,
        stdin=subprocess.DEVNULL,
        **hidden_kwargs(),
    )
    if proc.stdout:
        log(proc.stdout)
    if proc.stderr:
        log(proc.stderr)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "sem detalhes").strip()
        raise RuntimeError(detail[-1200:])
    return proc


def python_works(exe: Path | str) -> bool:
    try:
        proc = subprocess.run(
            [str(exe), "-c", "import sys; print(sys.executable)"],
            capture_output=True,
            text=True,
            timeout=20,
            stdin=subprocess.DEVNULL,
            **hidden_kwargs(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0 and bool(proc.stdout.strip())


def python_version(exe: Path | str) -> tuple[int, int] | None:
    try:
        proc = subprocess.run(
            [str(exe), "-c", "import sys; print(f'{sys.version_info[0]}.{sys.version_info[1]}')"],
            capture_output=True,
            text=True,
            timeout=20,
            stdin=subprocess.DEVNULL,
            **hidden_kwargs(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    text = proc.stdout.strip()
    try:
        major, minor = text.split(".")
        return int(major), int(minor)
    except ValueError:
        return None


def python_supported(exe: Path | str) -> bool:
    version = python_version(exe)
    # onnxruntime, usado pela transcrição, ainda não publica versão para Python 3.15.
    return version is not None and (3, 11) <= version <= (3, 14)


def deps_ready(exe: Path) -> bool:
    try:
        proc = subprocess.run(
            [
                str(exe),
                "-c",
                "import streamlit, faster_whisper, PIL, numpy, pandas",
            ],
            capture_output=True,
            text=True,
            timeout=90,
            stdin=subprocess.DEVNULL,
            **hidden_kwargs(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0


def find_system_python() -> Path | None:
    candidates: list[list[str]] = [
        ["py", "-3.12"],
        ["py", "-3.11"],
        ["py", "-3.13"],
        ["py", "-3.14"],
        ["py", "-3"],
        ["python"],
        ["python3"],
    ]
    for cmd in candidates:
        try:
            proc = subprocess.run(
                cmd + ["-c", "import sys; print(sys.executable)"],
                capture_output=True,
                text=True,
                timeout=20,
                stdin=subprocess.DEVNULL,
                **hidden_kwargs(),
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if proc.returncode != 0:
            continue
        exe = Path(proc.stdout.strip().strip('"'))
        if exe.is_file() and python_works(exe) and python_supported(exe):
            return exe
    return None


def download(url: str, dest: Path, status, label: str) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    status(f"{label}…")

    def hook(block: int, block_size: int, total: int) -> None:
        if total <= 0:
            return
        done = min(100, int(block * block_size * 100 / total))
        status(f"{label}… {done}%")

    urllib.request.urlretrieve(url, tmp, reporthook=hook)
    tmp.replace(dest)


def ensure_embed_python(status) -> Path:
    if EMBED_PYTHON.is_file() and python_works(EMBED_PYTHON):
        return EMBED_PYTHON
    status("Baixando o Python necessário…")
    zip_path = RUNTIME_DIR / "python-embed.zip"
    download(PYTHON_EMBED_URL, zip_path, status, "Baixando o Python")
    target = RUNTIME_DIR / "python"
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(target)
    zip_path.unlink(missing_ok=True)
    pth_files = list(target.glob("python*._pth"))
    if not pth_files:
        raise RuntimeError("O Python baixado veio incompleto.")
    pth = pth_files[0]
    text = pth.read_text(encoding="utf-8")
    text = text.replace("#import site", "import site")
    if "import site" not in text:
        text += "\nimport site\n"
    pth.write_text(text, encoding="utf-8")
    get_pip = RUNTIME_DIR / "get-pip.py"
    download(GET_PIP_URL, get_pip, status, "Preparando o instalador")
    run_checked([str(EMBED_PYTHON), str(get_pip)])
    get_pip.unlink(missing_ok=True)
    return EMBED_PYTHON


def ensure_python(status) -> Path:
    if VENV_PYTHON.is_file() and python_works(VENV_PYTHON) and python_supported(VENV_PYTHON):
        return VENV_PYTHON
    if EMBED_PYTHON.is_file() and python_works(EMBED_PYTHON) and python_supported(EMBED_PYTHON):
        return EMBED_PYTHON

    system_python = find_system_python()
    if system_python is not None:
        status("Preparando o ambiente do aplicativo…")
        try:
            if (ROOT / ".venv").exists():
                shutil.rmtree(ROOT / ".venv", ignore_errors=True)
            run_checked([str(system_python), "-m", "venv", str(ROOT / ".venv")], timeout=180)
            if VENV_PYTHON.is_file() and python_works(VENV_PYTHON) and python_supported(VENV_PYTHON):
                return VENV_PYTHON
        except Exception as exc:
            log(f"venv falhou: {exc}")

    return ensure_embed_python(status)


def install_packages(python_exe: Path, status) -> None:
    status("Instalando as dependências. Isso pode levar alguns minutos…")
    run_checked([str(python_exe), "-m", "pip", "install", "--upgrade", "pip"], timeout=300)
    run_checked(
        [str(python_exe), "-m", "pip", "install", "-r", str(ROOT / "requirements.txt")],
        timeout=1800,
    )
    if not deps_ready(python_exe):
        raise RuntimeError("As dependências foram instaladas, mas o aplicativo ainda não abre.")


def ensure_packages(python_exe: Path, status) -> Path:
    log(f"python {python_version(python_exe)} {python_exe}")
    if deps_ready(python_exe):
        return python_exe
    try:
        install_packages(python_exe, status)
        return python_exe
    except Exception as exc:
        log(f"instalação falhou: {exc}")
        if Path(python_exe).resolve() == EMBED_PYTHON.resolve() and EMBED_PYTHON.is_file():
            raise RuntimeError(
                "Não foi possível instalar as bibliotecas da transcrição. "
                "Confira a internet e abra o aplicativo de novo."
            ) from exc
        status("Tentando de novo com o Python compatível…")
        embed = ensure_embed_python(status)
        install_packages(embed, status)
        return embed


def ffmpeg_ready() -> bool:
    if FFMPEG_EXE.is_file():
        return True
    return shutil.which("ffmpeg") is not None


def ensure_ffmpeg(status) -> None:
    if ffmpeg_ready():
        return
    status("Baixando o conversor de vídeo…")
    zip_path = RUNTIME_DIR / "ffmpeg.zip"
    download(FFMPEG_URL, zip_path, status, "Baixando o conversor de vídeo")
    extract_dir = RUNTIME_DIR / "ffmpeg-extract"
    if extract_dir.exists():
        shutil.rmtree(extract_dir)
    extract_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(extract_dir)
    found = next(extract_dir.rglob("ffmpeg.exe"), None)
    if found is None:
        raise RuntimeError("O conversor de vídeo baixado veio incompleto.")
    dest_dir = ROOT / "ffmpeg" / "bin"
    dest_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(found, dest_dir / "ffmpeg.exe")
    probe = found.with_name("ffprobe.exe")
    if probe.is_file():
        shutil.copy2(probe, dest_dir / "ffprobe.exe")
    zip_path.unlink(missing_ok=True)
    shutil.rmtree(extract_dir, ignore_errors=True)
    if not FFMPEG_EXE.is_file():
        raise RuntimeError("Não foi possível preparar o conversor de vídeo.")


def port_open() -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.4)
        return sock.connect_ex(("127.0.0.1", APP_PORT)) == 0


def app_responds() -> bool:
    try:
        with urllib.request.urlopen(APP_URL, timeout=1.5) as response:
            return 200 <= response.status < 500
    except Exception:
        return False


def start_app(python_exe: Path) -> subprocess.Popen[str] | None:
    if app_responds():
        return None
    if port_open():
        raise RuntimeError("A porta 8501 já está em uso por outro programa.")
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    log_file = LOG_PATH.open("a", encoding="utf-8")
    env = os.environ.copy()
    ffmpeg_bin = str(ROOT / "ffmpeg" / "bin")
    env["PATH"] = ffmpeg_bin + os.pathsep + env.get("PATH", "")
    flags = CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    proc = subprocess.Popen(
        [
            str(python_exe),
            "-m",
            "streamlit",
            "run",
            str(ROOT / "app.py"),
            "--server.headless",
            "true",
            "--server.port",
            str(APP_PORT),
            "--server.address",
            "127.0.0.1",
            "--browser.gatherUsageStats",
            "false",
        ],
        cwd=str(ROOT),
        stdout=log_file,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        env=env,
        creationflags=flags,
    )
    proc._log_file = log_file  # type: ignore[attr-defined]
    return proc


def wait_until_ready(proc: subprocess.Popen[str] | None, status) -> None:
    status("Abrindo o aplicativo…")
    deadline = time.time() + 90
    while time.time() < deadline:
        if app_responds():
            return
        if proc is not None and proc.poll() is not None:
            raise RuntimeError("O aplicativo fechou antes de abrir. Veja output/launcher.log.")
        time.sleep(0.4)
    raise RuntimeError("O aplicativo demorou demais para abrir.")


def friendly_error(exc: Exception) -> str:
    text = str(exc)
    if "onnxruntime" in text or "No matching distribution" in text:
        return (
            "A instalação falhou porque este Python não serve para a transcrição. "
            "Feche esta janela e abra o aplicativo de novo."
        )
    if len(text) > 280:
        return text[:280] + "…"
    return text


def prepare(status) -> tuple[Path, subprocess.Popen[str] | None]:
    status("Conferindo o aplicativo…")
    python_exe = ensure_python(status)
    python_exe = ensure_packages(python_exe, status)
    ensure_ffmpeg(status)
    proc = start_app(python_exe)
    wait_until_ready(proc, status)
    return python_exe, proc


def stop_process(proc: subprocess.Popen[str] | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=8)
    except subprocess.TimeoutExpired:
        proc.kill()
    log_file = getattr(proc, "_log_file", None)
    if log_file:
        log_file.close()


def run_gui() -> None:
    import tkinter as tk
    from tkinter import ttk

    updates: queue.Queue[tuple[str, str]] = queue.Queue()
    state: dict[str, subprocess.Popen[str] | None] = {"proc": None}

    root = tk.Tk()
    root.title("Gerador de vídeos")
    root.geometry("520x280")
    root.resizable(False, False)
    root.configure(bg="#f6f1e8")

    title = tk.Label(
        root,
        text="Gerador de vídeos",
        font=("Segoe UI", 16, "bold"),
        bg="#f6f1e8",
        fg="#3c342e",
    )
    title.pack(pady=(22, 6))
    message = tk.Label(
        root,
        text="Preparando o aplicativo…",
        font=("Segoe UI", 10),
        bg="#f6f1e8",
        fg="#5c5148",
        wraplength=460,
        justify="center",
    )
    message.pack(pady=8)
    bar = ttk.Progressbar(root, mode="indeterminate", length=320)
    bar.pack(pady=8)
    bar.start(12)

    def set_status(text: str) -> None:
        updates.put(("status", text))

    def worker() -> None:
        try:
            _python, proc = prepare(set_status)
            state["proc"] = proc
            updates.put(("ready", "O aplicativo abriu no navegador."))
        except Exception as exc:
            log(f"erro: {exc}")
            updates.put(("error", friendly_error(exc)))

    def poll() -> None:
        try:
            while True:
                kind, text = updates.get_nowait()
                message.config(text=text)
                if kind == "ready":
                    bar.stop()
                    bar.pack_forget()
                    webbrowser.open(APP_URL)
                    close_btn.config(state="normal")
                elif kind == "error":
                    bar.stop()
                    message.config(fg="#8a2b2b")
                    close_btn.config(state="normal")
        except queue.Empty:
            pass
        root.after(150, poll)

    def on_close() -> None:
        stop_process(state["proc"])
        root.destroy()

    close_btn = tk.Button(
        root,
        text="Fechar aplicativo",
        command=on_close,
        state="disabled",
        font=("Segoe UI", 10),
        padx=12,
        pady=4,
    )
    close_btn.pack(pady=12)
    root.protocol("WM_DELETE_WINDOW", on_close)
    threading.Thread(target=worker, daemon=True).start()
    root.after(150, poll)
    root.mainloop()


if __name__ == "__main__":
    run_gui()
