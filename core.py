"""
core.py — Lógica de descarga y gestión de cookies.

No importa nada de la GUI: se comunica con ella únicamente mediante callbacks,
de modo que puede reutilizarse desde consola, tests u otra interfaz.

Motores:
  - yt-dlp     -> videos (mejor video + mejor audio, fusionados con ffmpeg).
  - gallery-dl -> imágenes y carruseles (resolución original), historias, etc.
Cada plataforma tiene un orden de motores; si el primero falla se prueba el siguiente.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urlparse

# --------------------------------------------------------------------------- #
# Constantes
# --------------------------------------------------------------------------- #
BROWSERS = ["chrome", "edge", "firefox", "brave"]

# dominio -> nombre de carpeta de plataforma
PLATFORMS = {
    "instagram.com": "instagram", "instagr.am": "instagram",
    "tiktok.com": "tiktok",
    "twitter.com": "twitter", "x.com": "twitter",
    "youtube.com": "youtube", "youtu.be": "youtube",
    "facebook.com": "facebook", "fb.watch": "facebook",
    "reddit.com": "reddit", "pinterest.com": "pinterest",
    "vimeo.com": "vimeo", "twitch.tv": "twitch", "threads.net": "threads",
}

# Orden de motores por plataforma
_ENGINE_ORDER = {
    "instagram": ["gallery-dl", "yt-dlp"],   # gallery-dl maneja mejor fotos/carruseles/historias
    "default": ["yt-dlp", "gallery-dl"],
}

# Campos de yt-dlp (en orden de prioridad) para el nombre de usuario/autor
_USER_FIELDS = {
    "instagram": "channel,uploader_id,uploader",
    "tiktok": "uploader,uploader_id,channel",
    "twitter": "uploader_id,uploader",
    "youtube": "channel,uploader,uploader_id",
    "default": "uploader,channel,uploader_id",
}

_AUTH_HINTS = (
    "login", "log in", "sign in", "cookies", "private", "401", "403",
    "rate-limit", "rate limit", "checkpoint", "not logged", "expired",
    "authentication", "age-restricted", "confirm your age", "consent",
)

_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


# --------------------------------------------------------------------------- #
# Utilidades
# --------------------------------------------------------------------------- #
def sanitize(name, default: str = "desconocido", max_len: int = 80) -> str:
    """Limpia un texto para usarlo como nombre de carpeta/archivo."""
    text = _INVALID_CHARS.sub("_", str(name or ""))
    text = re.sub(r"\s+", " ", text).strip(" ._")
    return text[:max_len].strip(" .") or default


def clean_msg(msg: str) -> str:
    """Quita códigos ANSI y el prefijo 'ERROR:' de los mensajes de las librerías."""
    msg = _ANSI.sub("", str(msg)).strip()
    return re.sub(r"^ERROR:\s*", "", msg)


def looks_like_auth_error(text: str) -> bool:
    t = text.lower()
    return any(h in t for h in _AUTH_HINTS)


def detect_platform(url: str) -> str:
    host = urlparse(url).netloc.lower().split(":")[0]
    host = host[4:] if host.startswith("www.") else host
    for domain, name in PLATFORMS.items():
        if host == domain or host.endswith("." + domain):
            return name
    parts = host.split(".")
    return sanitize(parts[-2] if len(parts) >= 2 else host, default="otros")


def parse_urls(text: str) -> tuple[list[str], list[str]]:
    """Devuelve (urls_validas_sin_duplicados, lineas_invalidas)."""
    valid, invalid, seen = [], [], set()
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parsed = urlparse(line)
        if parsed.scheme in ("http", "https") and parsed.netloc:
            if line not in seen:
                seen.add(line)
                valid.append(line)
        else:
            invalid.append(line)
    return valid, invalid


def _fmt_bytes(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def _unique_path(path: Path) -> Path:
    """Evita sobrescribir: file.jpg -> file_1.jpg, file_2.jpg..."""
    if not path.exists():
        return path
    i = 1
    while True:
        candidate = path.with_name(f"{path.stem}_{i}{path.suffix}")
        if not candidate.exists():
            return candidate
        i += 1


def check_dependencies() -> list[tuple[str, str]]:
    """Comprueba dependencias; devuelve [(nivel, mensaje)] para mostrar en los logs."""
    out: list[tuple[str, str]] = []
    try:
        from yt_dlp.version import __version__ as v
        out.append(("info", f"yt-dlp {v} disponible."))
    except ImportError:
        out.append(("error", "yt-dlp no está instalado: pip install -U yt-dlp"))
    if importlib.util.find_spec("gallery_dl"):
        try:
            from gallery_dl.version import __version__ as gv
        except Exception:
            gv = "?"
        out.append(("info", f"gallery-dl {gv} disponible."))
    else:
        out.append(("warn", "gallery-dl no está instalado (necesario para fotos/carruseles de Instagram): "
                            "pip install -U gallery-dl"))
    if shutil.which("ffmpeg"):
        out.append(("info", "ffmpeg encontrado: se fusionarán video y audio de máxima calidad."))
    else:
        out.append(("warn", "ffmpeg NO encontrado: no se podrá fusionar video+audio por separado "
                            "(se descargará el mejor archivo único)."))
    return out


# --------------------------------------------------------------------------- #
# Autenticación / cookies
# --------------------------------------------------------------------------- #
@dataclass
class AuthConfig:
    mode: str = "anon"          # "anon" | "session"
    source: str = "browser"     # "browser" | "file"
    browser: str = "chrome"
    cookies_file: str = ""

    def is_session(self) -> bool:
        return self.mode == "session"

    def is_ready(self) -> bool:
        if not self.is_session():
            return True
        if self.source == "file":
            return bool(self.cookies_file) and Path(self.cookies_file).expanduser().is_file()
        return self.browser in BROWSERS

    def describe(self) -> str:
        if not self.is_session():
            return "Sin sesión (anónimo)"
        if self.source == "file":
            return f"Con sesión (cookies.txt: {Path(self.cookies_file).name})"
        return f"Con sesión (cookies de {self.browser})"


def validate_cookies_file(path: str) -> tuple[bool, str]:
    """Valida un cookies.txt en formato Netscape (7 columnas separadas por tabulador)."""
    p = Path(path).expanduser()
    if not p.is_file():
        return False, "El archivo de cookies no existe."
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return False, f"No se pudo leer el archivo: {exc}"

    now, total, valid, domains = time.time(), 0, 0, set()
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("#HttpOnly_"):          # formato válido de cookies HttpOnly
            line = line[len("#HttpOnly_"):]
        elif not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 7:
            continue
        total += 1
        domains.add(parts[0].lstrip("."))
        try:
            expiry = int(float(parts[4]))
        except ValueError:
            expiry = 0
        if expiry == 0 or expiry > now:            # 0 = cookie de sesión
            valid += 1
    if total == 0:
        return False, "Formato no válido: se espera Netscape (7 columnas separadas por tabuladores)."
    if valid == 0:
        return False, "Todas las cookies del archivo están caducadas; expórtalas de nuevo."
    return True, f"cookies.txt válido: {valid}/{total} cookies vigentes ({len(domains)} dominios)."


def check_browser_cookies(browser: str) -> tuple[bool, str]:
    """Intenta leer las cookies del navegador usando el extractor de yt-dlp."""
    try:
        from yt_dlp.cookies import extract_cookies_from_browser
        jar = extract_cookies_from_browser(browser)
        total = len(jar)
        if total == 0:
            return False, f"No se encontraron cookies en {browser}. ¿Has iniciado sesión allí?"
        found = [name for name, key in (("Instagram", "instagram.com"), ("TikTok", "tiktok.com"),
                                        ("X/Twitter", "x.com"), ("YouTube", "youtube.com"))
                 if any(key in c.domain for c in jar)]
        extra = f" Sitios detectados: {', '.join(found)}." if found else ""
        return True, f"{total} cookies leídas de {browser}.{extra}"
    except Exception as exc:
        return False, (f"No se pudieron leer las cookies de {browser}: {clean_msg(exc)}. "
                       "Cierra el navegador o usa un archivo cookies.txt.")


# --------------------------------------------------------------------------- #
# Callbacks hacia la interfaz (todos opcionales)
# --------------------------------------------------------------------------- #
def _noop(*_a, **_k):
    return None


@dataclass
class Callbacks:
    log: Callable[[str, str], None] = field(default=_noop)                      # (nivel, mensaje)
    file_progress: Callable[[Optional[float], str], None] = field(default=_noop)  # (0..1 | None, texto)
    overall: Callable[[float, str], None] = field(default=_noop)                # (0..1, texto)
    status: Callable[[str], None] = field(default=_noop)                        # texto


@dataclass
class Summary:
    ok: int = 0
    failed: int = 0
    pending: int = 0      # no procesadas por cancelación
    files: int = 0


class _YtLogger:
    """Redirige los mensajes internos de yt-dlp a nuestros logs."""
    def __init__(self, log): self._log = log
    def debug(self, msg): pass
    def info(self, msg): pass
    def warning(self, msg): self._log("warn", clean_msg(msg))
    def error(self, msg): self._log("error", clean_msg(msg))


# --------------------------------------------------------------------------- #
# Metadatos (para organizar archivos de gallery-dl)
# --------------------------------------------------------------------------- #
def _extract_user(meta: dict) -> str:
    for key in ("username", "screen_name", "uploader", "channel"):
        v = meta.get(key)
        if isinstance(v, str) and v.strip():
            return v
    for key in ("user", "owner", "author", "poster", "uploader", "channel"):
        v = meta.get(key)
        if isinstance(v, dict):
            for k in ("username", "screen_name", "name", "nick"):
                if isinstance(v.get(k), str) and v[k].strip():
                    return v[k]
    return "desconocido"


def _extract_date(meta: dict) -> Optional[str]:
    for key in ("date", "post_date", "created_at", "upload_date", "timestamp"):
        v = meta.get(key)
        if isinstance(v, (int, float)) and v > 0:
            try:
                return datetime.fromtimestamp(v).strftime("%Y-%m-%d")
            except (OverflowError, OSError, ValueError):
                continue
        if isinstance(v, str):
            m = re.search(r"(\d{4})-(\d{2})-(\d{2})", v) or re.fullmatch(r"(\d{4})(\d{2})(\d{2})", v)
            if m:
                return "-".join(m.groups())
    return None


# --------------------------------------------------------------------------- #
# Gestor de descargas
# --------------------------------------------------------------------------- #
class DownloadManager:
    def __init__(self, dest: Path, auth: AuthConfig, callbacks: Callbacks):
        self.dest = Path(dest).expanduser().resolve()
        self.auth = auth
        self.cb = callbacks
        self._cancel = threading.Event()
        self._task = (0, 1)           # (índice actual, total) para el progreso general
        self._last_emit = 0.0
        self._files_done = 0

    # ----- control ----------------------------------------------------------
    def cancel(self) -> None:
        """Cancelación segura: se detiene al terminar la tarea en curso."""
        self._cancel.set()

    # ----- bucle principal --------------------------------------------------
    def run(self, urls: list[str]) -> Summary:
        self._cancel.clear()
        summary = Summary()
        total = len(urls)
        today = date.today().isoformat()
        self.dest.mkdir(parents=True, exist_ok=True)
        self.cb.log("info", f"Iniciando {total} URL(s) · {self.auth.describe()} · destino: {self.dest}")

        # Pre-validación de sesión: nunca caer en modo anónimo sin avisar
        if self.auth.is_session() and self.auth.source == "file":
            ok, msg = validate_cookies_file(self.auth.cookies_file)
            self.cb.log("ok" if ok else "error", msg)
            if not ok:
                self.cb.log("error", "Descarga abortada: corrige el archivo de cookies o cambia a modo Sin sesión.")
                summary.pending = total
                return summary

        for i, url in enumerate(urls):
            if self._cancel.is_set():
                summary.pending = total - i
                self.cb.log("warn", f"Cancelado por el usuario. Quedaron {summary.pending} URL(s) sin procesar.")
                break
            self._task = (i, total)
            self.cb.overall(i / total, f"URL {i + 1} de {total}")
            self.cb.status(f"Procesando {i + 1}/{total}: {url}")
            self.cb.file_progress(0.0, "Preparando…")
            try:
                n = self._process_url(url, today)
                summary.ok += 1
                summary.files += n
            except Exception as exc:  # un error nunca debe cerrar la app
                summary.failed += 1
                msg = clean_msg(exc)
                self.cb.log("error", f"Falló {url}: {msg}")
                if looks_like_auth_error(msg):
                    if self.auth.is_session():
                        self.cb.log("warn", "Posible sesión expirada o sin permisos: vuelve a iniciar sesión "
                                            "en el navegador y recarga las cookies.")
                    else:
                        self.cb.log("warn", "El contenido puede requerir sesión: prueba el modo Con sesión.")

        processed = summary.ok + summary.failed
        self.cb.overall(processed / total if total else 1.0, f"{processed}/{total} URL(s) procesadas")
        self.cb.file_progress(0.0, "")
        self.cb.status("Finalizado" if not summary.pending else "Cancelado")
        self.cb.log("info", f"Resumen: {summary.ok} correctas, {summary.failed} con error, "
                            f"{summary.files} archivo(s) guardados.")
        return summary

    # ----- una URL ----------------------------------------------------------
    def _process_url(self, url: str, today: str) -> int:
        platform = detect_platform(url)
        if platform == "instagram" and "/stories/" in url and not self.auth.is_session():
            raise RuntimeError("Las historias de Instagram requieren el modo Con sesión.")

        engines = _ENGINE_ORDER.get(platform, _ENGINE_ORDER["default"])
        errors: list[str] = []
        for idx, engine in enumerate(engines):
            if engine == "gallery-dl" and not importlib.util.find_spec("gallery_dl"):
                errors.append("gallery-dl no instalado")
                continue
            self.cb.log("info", f"[{platform}] usando {engine}: {url}")
            try:
                n = (self._download_ytdlp(url, platform, today) if engine == "yt-dlp"
                     else self._download_gallerydl(url, platform, today))
                self.cb.log("ok", f"{n} archivo(s) guardado(s) en {self.dest / platform}")
                return n
            except Exception as exc:
                msg = clean_msg(exc)
                errors.append(f"{engine}: {msg}")
                if idx < len(engines) - 1:
                    self.cb.log("warn", f"{engine} no pudo ({msg[:160]}). Probando otro motor…")
        raise RuntimeError(" | ".join(errors) or "Ningún motor pudo descargar la URL.")

    # ----- motor yt-dlp -----------------------------------------------------
    def _download_ytdlp(self, url: str, platform: str, today: str) -> int:
        import yt_dlp

        fields = _USER_FIELDS.get(platform, _USER_FIELDS["default"])
        # <plataforma>/<usuario>/<YYYY-MM-DD>/<titulo> [id].<ext>  (con valores por defecto seguros)
        outtmpl = (f"{platform}/%({fields}|desconocido)s/"
                   f"%(upload_date>%Y-%m-%d,timestamp>%Y-%m-%d,release_date>%Y-%m-%d|{today})s/"
                   f"%(title).80s [%(id)s].%(ext)s")

        has_ffmpeg = bool(shutil.which("ffmpeg"))
        saved: list[str] = []

        def pp_hook(d):
            if d.get("postprocessor") == "MoveFiles" and d.get("status") == "finished":
                path = (d.get("info_dict") or {}).get("filepath")
                if path:
                    saved.append(path)
                    self.cb.log("ok", f"Guardado: {Path(path).relative_to(self.dest) if self.dest in Path(path).parents else path}")

        opts = {
            "format": "bestvideo*+bestaudio/best" if has_ffmpeg else "best",
            "merge_output_format": "mp4" if has_ffmpeg else None,
            "outtmpl": {"default": outtmpl},
            "paths": {"home": str(self.dest)},
            "noplaylist": platform == "youtube" and ("v=" in url or "youtu.be" in url),
            "quiet": True,
            "noprogress": True,
            "logger": _YtLogger(self.cb.log),
            "progress_hooks": [self._make_progress_hook()],
            "postprocessor_hooks": [pp_hook],
            "windowsfilenames": True,
            "retries": 5,
            "fragment_retries": 5,
            "concurrent_fragment_downloads": 4,
            "updatetime": False,
        }
        if self.auth.is_session():
            if self.auth.source == "file":
                opts["cookiefile"] = str(Path(self.auth.cookies_file).expanduser())
            else:
                opts["cookiesfrombrowser"] = (self.auth.browser,)

        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([url])
        if not saved:
            raise RuntimeError("yt-dlp no produjo archivos (¿contenido sin video?).")
        return len(saved)

    def _make_progress_hook(self):
        def hook(d):
            status = d.get("status")
            info = d.get("info_dict") or {}
            name = Path(d.get("filename") or "").name
            if status == "downloading":
                now = time.monotonic()
                if now - self._last_emit < 0.15:       # limitar frecuencia de actualización
                    return
                self._last_emit = now
                done = d.get("downloaded_bytes") or 0
                total = d.get("total_bytes") or d.get("total_bytes_estimate")
                frac = (done / total) if total else None
                text = name
                if frac is not None:
                    text += f" — {frac * 100:.1f}%"
                if d.get("speed"):
                    text += f" · {_fmt_bytes(d['speed'])}/s"
                if d.get("eta"):
                    text += f" · ETA {int(d['eta'])}s"
                self.cb.file_progress(frac, text)
                self._emit_overall(frac or 0.0, info)
            elif status == "finished":
                self.cb.file_progress(1.0, f"{name} — descargado, procesando…")
        return hook

    def _emit_overall(self, frac: float, info: dict) -> None:
        i, total = self._task
        idx = info.get("playlist_index")
        n = info.get("n_entries") or info.get("playlist_count")
        inner = ((idx - 1) + frac) / n if idx and n else frac
        self.cb.overall(min((i + inner) / total, 1.0), f"URL {i + 1} de {total}")

    # ----- motor gallery-dl -------------------------------------------------
    def _download_gallerydl(self, url: str, platform: str, today: str) -> int:
        """
        Descarga a una carpeta temporal con metadatos .json y luego reorganiza
        en <plataforma>/<usuario>/<fecha>/ leyendo esos metadatos.
        """
        staging = Path(tempfile.mkdtemp(prefix=".staging_", dir=self.dest))
        cmd = [sys.executable, "-m", "gallery_dl", "-D", str(staging), "--write-metadata"]
        if self.auth.is_session():
            if self.auth.source == "file":
                cmd += ["--cookies", str(Path(self.auth.cookies_file).expanduser())]
            else:
                cmd += ["--cookies-from-browser", self.auth.browser]
        cmd.append(url)

        tail: deque[str] = deque(maxlen=12)
        try:
            proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
                env=dict(os.environ, PYTHONIOENCODING="utf-8"),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            count = 0
            for raw in proc.stdout:                      # type: ignore[union-attr]
                line = _ANSI.sub("", raw).strip()
                if not line:
                    continue
                tail.append(line)
                low = line.lower()
                if "[error]" in low:
                    self.cb.log("error", line)
                elif "[warning]" in low:
                    self.cb.log("warn", line)
                elif not line.startswith("#"):           # ruta de archivo descargado
                    count += 1
                    self.cb.file_progress(None, f"Descargado ({count}): {Path(line).name}")
            rc = proc.wait()

            moved = self._organize_staging(staging, platform, today)
            if moved == 0:
                raise RuntimeError(" | ".join(tail) or f"gallery-dl terminó con código {rc} sin archivos.")
            if rc != 0:
                self.cb.log("warn", f"gallery-dl terminó con código {rc}: algunos elementos pudieron fallar.")
            return moved
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    def _organize_staging(self, staging: Path, platform: str, today: str) -> int:
        moved = 0
        for f in sorted(staging.iterdir()):
            if not f.is_file() or f.suffix.lower() == ".json":
                continue
            meta: dict = {}
            meta_file = f.with_name(f.name + ".json")
            if meta_file.exists():
                try:
                    meta = json.loads(meta_file.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    meta = {}
            target_dir = self.dest / platform / sanitize(_extract_user(meta)) / (_extract_date(meta) or today)
            target_dir.mkdir(parents=True, exist_ok=True)
            target = _unique_path(target_dir / sanitize(f.name, default=f"archivo{f.suffix}", max_len=150))
            shutil.move(str(f), str(target))
            moved += 1
            self.cb.log("ok", f"Guardado: {target.relative_to(self.dest)}")
        return moved