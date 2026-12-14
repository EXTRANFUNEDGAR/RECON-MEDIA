"""
app.py — Interfaz gráfica (customtkinter).
Toda la lógica de descarga vive en core.py; aquí solo hay UI, hilos y cola de eventos.
"""
import os
import queue
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

import core

MODE_ANON = "Sin sesión (anónimo)"
MODE_SESSION = "Con sesión (autenticado)"

LEVEL_LABEL = {"info": "INFO", "ok": "ÉXITO", "warn": "AVISO", "error": "ERROR"}
LEVEL_COLOR = {"info": "#9ecbff", "ok": "#5fd38d", "warn": "#ffcc66", "error": "#ff6b6b"}


class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")
        self.title("Social Media Downloader — máxima calidad")
        self.geometry("920x900")
        self.minsize(840, 780)

        self.q: queue.Queue = queue.Queue()
        self.manager: core.DownloadManager | None = None
        self.worker: threading.Thread | None = None
        self.auth_verified: bool | None = None      # None = sin verificar

        self.source_var = ctk.StringVar(value="browser")
        self.browser_var = ctk.StringVar(value="chrome")
        self.cookie_var = ctk.StringVar(value="")
        self.dest_var = ctk.StringVar(value=str(Path(__file__).resolve().parent / "descargas"))

        self._build_ui()
        self._on_mode_change(MODE_ANON)
        self.after(100, self._poll_queue)
        for level, msg in core.check_dependencies():
            self._log(level, msg)

    # ------------------------------------------------------------------ UI --
    def _build_ui(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(6, weight=1)          # el área de logs se expande

        # 1) URLs
        f_url = ctk.CTkFrame(self)
        f_url.grid(row=0, column=0, sticky="ew", padx=12, pady=(12, 6))
        f_url.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(f_url, text="URLs (una por línea)", font=ctk.CTkFont(weight="bold")).grid(
            row=0, column=0, sticky="w", padx=10, pady=(8, 2))
        self.url_box = ctk.CTkTextbox(f_url, height=110)
        self.url_box.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 10))

        # 2) Autenticación
        f_auth = ctk.CTkFrame(self)
        f_auth.grid(row=1, column=0, sticky="ew", padx=12, pady=6)
        f_auth.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(f_auth, text="Modo de descarga", font=ctk.CTkFont(weight="bold")).grid(
            row=0, column=0, sticky="w", padx=10, pady=8)
        self.mode_seg = ctk.CTkSegmentedButton(f_auth, values=[MODE_ANON, MODE_SESSION],
                                               command=self._on_mode_change)
        self.mode_seg.set(MODE_ANON)
        self.mode_seg.grid(row=0, column=1, sticky="w", padx=10, pady=8)
        self.auth_label = ctk.CTkLabel(f_auth, text="", font=ctk.CTkFont(weight="bold"))
        self.auth_label.grid(row=0, column=2, sticky="e", padx=10)

        self.session_frame = ctk.CTkFrame(f_auth, fg_color="transparent")
        self.session_frame.grid(row=1, column=0, columnspan=3, sticky="ew", padx=10, pady=(0, 8))
        self.session_frame.grid_columnconfigure(1, weight=1)

        ctk.CTkRadioButton(self.session_frame, text="Importar del navegador", variable=self.source_var,
                           value="browser", command=self._on_auth_change).grid(row=0, column=0, sticky="w", pady=4)
        self.browser_menu = ctk.CTkOptionMenu(self.session_frame, values=core.BROWSERS,
                                              variable=self.browser_var, width=130,
                                              command=lambda _v: self._on_auth_change())
        self.browser_menu.grid(row=0, column=1, sticky="w", padx=10)

        ctk.CTkRadioButton(self.session_frame, text="Archivo cookies.txt", variable=self.source_var,
                           value="file", command=self._on_auth_change).grid(row=1, column=0, sticky="w", pady=4)
        self.cookie_entry = ctk.CTkEntry(self.session_frame, textvariable=self.cookie_var,
                                         placeholder_text="Ruta del archivo cookies.txt (Netscape)")
        self.cookie_entry.grid(row=1, column=1, sticky="ew", padx=10)
        self.cookie_btn = ctk.CTkButton(self.session_frame, text="Examinar…", width=100,
                                        command=self._browse_cookies)
        self.cookie_btn.grid(row=1, column=2)
        ctk.CTkButton(self.session_frame, text="Verificar sesión", width=130, fg_color="#3a6ea5",
                      command=self._verify_session).grid(row=2, column=0, sticky="w", pady=(6, 0))

        # 3) Carpeta destino
        f_dest = ctk.CTkFrame(self)
        f_dest.grid(row=2, column=0, sticky="ew", padx=12, pady=6)
        f_dest.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(f_dest, text="Carpeta destino", font=ctk.CTkFont(weight="bold")).grid(
            row=0, column=0, padx=10, pady=10)
        ctk.CTkEntry(f_dest, textvariable=self.dest_var).grid(row=0, column=1, sticky="ew", padx=6)
        ctk.CTkButton(f_dest, text="Examinar…", width=100, command=self._browse_dest).grid(row=0, column=2, padx=4)
        ctk.CTkButton(f_dest, text="Abrir carpeta", width=120, command=self._open_dest).grid(
            row=0, column=3, padx=(4, 10))

        # 4) Botones
        f_btn = ctk.CTkFrame(self, fg_color="transparent")
        f_btn.grid(row=3, column=0, sticky="ew", padx=12, pady=6)
        self.btn_start = ctk.CTkButton(f_btn, text="▶ Iniciar descarga", fg_color="#2e9e5b",
                                       hover_color="#247d48", command=self._start)
        self.btn_start.pack(side="left", padx=(0, 8))
        self.btn_cancel = ctk.CTkButton(f_btn, text="■ Cancelar", fg_color="#c0504d",
                                        hover_color="#9a3f3d", state="disabled", command=self._cancel)
        self.btn_cancel.pack(side="left", padx=8)
        ctk.CTkButton(f_btn, text="Limpiar logs", fg_color="#555", hover_color="#444",
                      command=self._clear_logs).pack(side="left", padx=8)

        # 5) Progreso
        f_prog = ctk.CTkFrame(self)
        f_prog.grid(row=4, column=0, sticky="ew", padx=12, pady=6)
        f_prog.grid_columnconfigure(0, weight=1)
        self.status_label = ctk.CTkLabel(f_prog, text="Listo", anchor="w", font=ctk.CTkFont(weight="bold"))
        self.status_label.grid(row=0, column=0, sticky="ew", padx=10, pady=(8, 2))
        self.overall_label = ctk.CTkLabel(f_prog, text="Progreso general", anchor="w")
        self.overall_label.grid(row=1, column=0, sticky="ew", padx=10)
        self.overall_bar = ctk.CTkProgressBar(f_prog)
        self.overall_bar.set(0)
        self.overall_bar.grid(row=2, column=0, sticky="ew", padx=10, pady=(0, 6))
        self.file_label = ctk.CTkLabel(f_prog, text="Archivo actual", anchor="w")
        self.file_label.grid(row=3, column=0, sticky="ew", padx=10)
        self.file_bar = ctk.CTkProgressBar(f_prog)
        self.file_bar.set(0)
        self.file_bar.grid(row=4, column=0, sticky="ew", padx=10, pady=(0, 10))

        # 6) Logs
        ctk.CTkLabel(self, text="Registro de actividad", anchor="w", font=ctk.CTkFont(weight="bold")).grid(
            row=5, column=0, sticky="ew", padx=16)
        self.log_box = ctk.CTkTextbox(self, wrap="word", state="disabled", font=("Courier", 12))
        self.log_box.grid(row=6, column=0, sticky="nsew", padx=12, pady=(2, 12))
        for level, color in LEVEL_COLOR.items():
            self.log_box.tag_config(level, foreground=color)

    # ------------------------------------------------------------- logging --
    def _log(self, level: str, msg: str):
        ts = datetime.now().strftime("%H:%M:%S")
        self.log_box.configure(state="normal")
        self.log_box.insert("end", f"[{ts}] {LEVEL_LABEL.get(level, 'INFO'):<6} {msg}\n", level)
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _clear_logs(self):
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")

    # ------------------------------------------------------ autenticación ----
    def _build_auth(self) -> core.AuthConfig:
        if self.mode_seg.get() == MODE_ANON:
            return core.AuthConfig(mode="anon")
        return core.AuthConfig(mode="session", source=self.source_var.get(),
                               browser=self.browser_var.get(), cookies_file=self.cookie_var.get().strip())

    def _on_mode_change(self, value):
        if value == MODE_SESSION:
            self.session_frame.grid()
        else:
            self.session_frame.grid_remove()
        self._on_auth_change()

    def _on_auth_change(self):
        """Cambió la configuración: invalida la verificación y refresca controles/indicador."""
        self.auth_verified = None
        from_browser = self.source_var.get() == "browser"
        self.browser_menu.configure(state="normal" if from_browser else "disabled")
        self.cookie_entry.configure(state="disabled" if from_browser else "normal")
        self.cookie_btn.configure(state="disabled" if from_browser else "normal")
        self._refresh_auth_label()

    def _refresh_auth_label(self):
        auth = self._build_auth()
        if not auth.is_session():
            text, color = "Modo: Sin sesión", "#b0b7c3"
        elif self.auth_verified is True:
            text, color = "Modo: Con sesión (cookies cargadas)", "#5fd38d"
        elif self.auth_verified is False:
            text, color = "Modo: Con sesión (cookies no válidas)", "#ff6b6b"
        elif auth.is_ready():
            text, color = "Modo: Con sesión (sin verificar)", "#ffcc66"
        else:
            text, color = "Modo: Con sesión (sin cookies)", "#ff6b6b"
        self.auth_label.configure(text=text, text_color=color)

    def _browse_cookies(self):
        path = filedialog.askopenfilename(title="Selecciona cookies.txt (Netscape)",
                                          filetypes=[("Cookies", "*.txt"), ("Todos", "*.*")])
        if path:
            self.cookie_var.set(path)
            self.source_var.set("file")
            self._on_auth_change()
            self._verify_session()

    def _verify_session(self):
        auth = self._build_auth()
        if not auth.is_session():
            self._log("info", "Modo Sin sesión: no hay nada que verificar.")
            return
        if not auth.is_ready():
            self.auth_verified = False
            self._refresh_auth_label()
            self._log("error", "Selecciona un archivo cookies.txt válido o un navegador.")
            return
        self._log("info", f"Verificando sesión: {auth.describe()}…")

        def task():
            if auth.source == "file":
                ok, msg = core.validate_cookies_file(auth.cookies_file)
            else:
                ok, msg = core.check_browser_cookies(auth.browser)
            self.q.put(("auth", ok, msg))
        threading.Thread(target=task, daemon=True).start()

    # ------------------------------------------------------ carpetas ---------
    def _browse_dest(self):
        path = filedialog.askdirectory(title="Carpeta de descargas")
        if path:
            self.dest_var.set(path)

    def _open_dest(self):
        path = Path(self.dest_var.get()).expanduser()
        path.mkdir(parents=True, exist_ok=True)
        try:
            if sys.platform.startswith("win"):
                os.startfile(path)                                  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path)])
        except Exception as exc:
            self._log("error", f"No se pudo abrir la carpeta: {exc}")

    # ------------------------------------------------------ descarga ---------
    def _make_callbacks(self) -> core.Callbacks:
        # Los callbacks se ejecutan en el hilo de trabajo: solo encolan, jamás tocan widgets.
        return core.Callbacks(
            log=lambda lvl, msg: self.q.put(("log", lvl, msg)),
            file_progress=lambda p, t: self.q.put(("file", p, t)),
            overall=lambda p, t: self.q.put(("overall", p, t)),
            status=lambda t: self.q.put(("status", t)),
        )

    def _start(self):
        if self.worker and self.worker.is_alive():
            return
        urls, invalid = core.parse_urls(self.url_box.get("1.0", "end"))
        for bad in invalid:
            self._log("warn", f"Línea ignorada (no es una URL http/https): {bad}")
        if not urls:
            messagebox.showwarning("Sin URLs", "Introduce al menos una URL válida (http/https).")
            return
        auth = self._build_auth()
        if auth.is_session() and not auth.is_ready():
            self._log("error", "Modo Con sesión sin cookies: elige un navegador o un archivo cookies.txt.")
            self._refresh_auth_label()
            return

        self.manager = core.DownloadManager(Path(self.dest_var.get()), auth, self._make_callbacks())
        self._set_running(True)
        self.overall_bar.set(0)
        self.file_bar.set(0)
        self.worker = threading.Thread(target=self._worker, args=(urls,), daemon=True)
        self.worker.start()

    def _worker(self, urls):
        summary = None
        try:
            summary = self.manager.run(urls)                        # type: ignore[union-attr]
        except Exception as exc:                                    # red de seguridad final
            self.q.put(("log", "error", f"Error inesperado: {exc}"))
        finally:
            self.q.put(("done", summary))

    def _cancel(self):
        if self.manager:
            self.manager.cancel()
            self.btn_cancel.configure(state="disabled")
            self._log("warn", "Cancelación solicitada: se detendrá al terminar la tarea en curso.")

    def _set_running(self, running: bool):
        self.btn_start.configure(state="disabled" if running else "normal")
        self.btn_cancel.configure(state="normal" if running else "disabled")

    # ------------------------------------------------------ cola de eventos --
    def _poll_queue(self):
        try:
            while True:
                kind, *data = self.q.get_nowait()
                if kind == "log":
                    self._log(data[0], data[1])
                elif kind == "file":
                    pct, text = data
                    if pct is not None:
                        self.file_bar.set(max(0.0, min(1.0, pct)))
                    self.file_label.configure(text=text or "Archivo actual")
                elif kind == "overall":
                    self.overall_bar.set(max(0.0, min(1.0, data[0])))
                    self.overall_label.configure(text=f"Progreso general — {data[1]}")
                elif kind == "status":
                    self.status_label.configure(text=data[0])
                elif kind == "auth":
                    ok, msg = data
                    self.auth_verified = ok
                    self._log("ok" if ok else "error", msg)
                    self._refresh_auth_label()
                elif kind == "done":
                    self._set_running(False)
                    summary = data[0]
                    if summary is not None and not summary.pending:
                        self.overall_bar.set(1.0)
        except queue.Empty:
            pass
        self.after(100, self._poll_queue)


if __name__ == "__main__":
    App().mainloop()