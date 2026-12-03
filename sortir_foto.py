#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Sortir Foto — aplikasi desktop untuk menyeleksi foto.

Alur kerja:
    Foto asli ada di Folder A.  Foto yang kamu pilih akan DIPINDAHKAN
    (cut, bukan copy) ke Folder B.  Foto yang dilewati tetap berada di A.

Jalankan:
    python3 sortir_foto.py [folder_A] [folder_B]

Kebutuhan:
    Python 3.9+ dan Pillow (pip install pillow).  Tkinter sudah bawaan Python.
"""

from __future__ import annotations

import base64
import io
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any, Optional

try:
    import tkinter as tk
    import tkinter.font as tkfont
    from tkinter import filedialog, messagebox, ttk
except ImportError:  # pragma: no cover - tergantung paket sistem
    print(
        "Tkinter tidak tersedia. Di Debian/Ubuntu jalankan:\n"
        "    sudo apt install python3-tk",
        file=sys.stderr,
    )
    sys.exit(1)

try:
    from PIL import Image, ImageOps
except ImportError:  # pragma: no cover
    Image = None  # type: ignore[assignment]
    ImageOps = None  # type: ignore[assignment]
    ImageTk = None  # type: ignore[assignment]
else:
    # ImageTk kadang tidak ikut terpasang (mis. paket python3-pil di Debian
    # tanpa python3-pil.imagetk). Ada fallback lewat PNG + tk.PhotoImage.
    try:
        from PIL import ImageTk
    except ImportError:  # pragma: no cover
        ImageTk = None  # type: ignore[assignment]


# ---------------------------------------------------------------------------
# Konstanta
# ---------------------------------------------------------------------------

# Ekstensi yang dianggap foto. Format yang tidak bisa dibuka Pillow tetap
# ditampilkan (tanpa pratinjau) dan tetap bisa dipindahkan.
IMAGE_EXTS = {
    ".jpg", ".jpeg", ".jpe", ".jfif", ".png", ".gif", ".bmp", ".webp",
    ".tif", ".tiff", ".ico", ".heic", ".heif", ".avif", ".jxl",
    ".cr2", ".cr3", ".nef", ".arw", ".dng", ".raf", ".orf", ".rw2",
    ".srw", ".pef",
}

BG = "#14161a"
PANEL = "#1c1f26"
CANVAS_BG = "#0a0b0d"
TEXT = "#e8eaed"
MUTED = "#8b93a1"
ACCENT = "#3b82f6"
ACCENT_HOVER = "#2563eb"
BORDER = "#2a2f3a"

# Jumlah pratinjau siap pakai yang disimpan di memori, dan seberapa jauh
# worker menyiapkan foto di depan/belakang posisi saat ini.
PREVIEW_CACHE_MAX = 12
PRELOAD_AHEAD = 5
PRELOAD_BEHIND = 2

CONFIG_PATH = Path.home() / ".config" / "sortirfoto" / "config.json"


# ---------------------------------------------------------------------------
# Fungsi bantu
# ---------------------------------------------------------------------------

def natural_key(path: Path) -> list[tuple[int, Any]]:
    """Kunci urutan alami: foto2.jpg sebelum foto10.jpg."""
    parts = re.split(r"(\d+)", str(path))
    return [(0, int(p)) if p.isdigit() else (1, p.lower()) for p in parts]


def human_size(num_bytes: int) -> str:
    """Ubah ukuran byte menjadi teks yang mudah dibaca."""
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            if unit == "B":
                return f"{size:.0f} B"
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def unique_path(path: Path) -> Path:
    """Kembalikan path yang belum dipakai, mis. 'foto (1).jpg'."""
    if not path.exists():
        return path
    index = 1
    while True:
        candidate = path.with_name(f"{path.stem} ({index}){path.suffix}")
        if not candidate.exists():
            return candidate
        index += 1


def shorten_text(text: str, limit: int) -> str:
    """Potong teks panjang dengan elipsis."""
    if len(text) <= limit:
        return text
    return text[: max(1, limit - 1)].rstrip() + "…"


def shorten_name(name: str, limit: int = 46) -> str:
    """Potong nama file tetapi tetap pertahankan ekstensinya."""
    if len(name) <= limit:
        return name
    suffix = Path(name).suffix
    keep = max(6, limit - len(suffix) - 1)
    return name[:keep].rstrip() + "…" + suffix


def folder_label(folder_text: str, limit: int = 22) -> str:
    """Nama folder ringkas untuk bar atas."""
    if not folder_text.strip():
        return "belum dipilih"
    path = Path(folder_text).expanduser()
    name = path.name or str(path)
    return shorten_text(name, limit)


def is_inside(child: Path, parent: Path) -> bool:
    """True jika child berada di dalam parent."""
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except (ValueError, OSError):
        return False


def scan_images(folder: Path, recursive: bool, exclude: Optional[Path] = None) -> list[Path]:
    """Kumpulkan semua file foto di folder, terurut secara alami."""
    if not folder.is_dir():
        return []
    try:
        entries = folder.rglob("*") if recursive else folder.iterdir()
        files: list[Path] = []
        for path in entries:
            try:
                if not path.is_file():
                    continue
            except OSError:
                continue
            if path.suffix.lower() not in IMAGE_EXTS:
                continue
            if exclude is not None and is_inside(path, exclude):
                continue
            files.append(path)
    except OSError:
        return []
    files.sort(key=natural_key)
    return files


def load_config() -> dict[str, Any]:
    try:
        with open(CONFIG_PATH, encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_config(data: dict[str, Any]) -> None:
    try:
        CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(CONFIG_PATH, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, ensure_ascii=False)
    except OSError:
        pass


def open_in_system(path: Path) -> None:
    """Buka file/folder dengan aplikasi bawaan sistem."""
    if os.name == "nt":
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(
            ["xdg-open", str(path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


# ---------------------------------------------------------------------------
# Aplikasi
# ---------------------------------------------------------------------------

class SortirFotoApp(tk.Tk):
    """Jendela utama: pratinjau satu foto + tombol pindah / lewati."""

    def __init__(self, source: Optional[str] = None, dest: Optional[str] = None) -> None:
        super().__init__()

        self.title("Sortir Foto — pindahkan pilihan dari A ke B")
        self.geometry("1200x820")
        self.minsize(800, 560)
        self.configure(bg=BG)

        # --- state -----------------------------------------------------
        self.files: list[Path] = []
        self.index = 0
        self.total = 0
        self.undo_stack: list[dict[str, Any]] = []

        # Pratinjau disimpan per (path, lebar, tinggi) sehingga tombol panah
        # tidak perlu membaca/mengecilkan foto dari disk lagi.
        self._previews: OrderedDict[tuple[Path, int, int], dict[str, Any]] = (
            OrderedDict()
        )
        self._current_key: Optional[tuple[Path, int, int]] = None
        self._current_tk: Any = None
        self._nav_dir = 1
        self._preload_gen = 0
        self._queued: set[tuple[Path, int, int]] = set()
        self._preload_queue: queue.Queue[Any] = queue.Queue()
        self._preload_done: queue.Queue[Any] = queue.Queue()
        self._poll_job: Optional[str] = None
        self._preload_thread = threading.Thread(
            target=self._preload_worker, name="preview-preload", daemon=True
        )
        self._preload_thread.start()
        self._resize_job: Optional[str] = None
        self._status_job: Optional[str] = None

        self._arg_source = source
        self._arg_dest = dest

        self.src_var = tk.StringVar()
        self.dst_var = tk.StringVar()
        self.recursive_var = tk.BooleanVar(value=False)
        self._settings_visible = False

        self.src_var.trace_add("write", lambda *_args: self._update_folder_summary())
        self.dst_var.trace_add("write", lambda *_args: self._update_folder_summary())

        # --- tampilan --------------------------------------------------
        self._setup_fonts()
        self._setup_styles()
        self._build_ui()
        self._bind_keys()

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._load_initial_state()
        self.after(60, self.canvas.focus_set)

    # ------------------------------------------------------------------
    # Statistik sesi
    # ------------------------------------------------------------------

    @property
    def moved(self) -> int:
        """Jumlah foto yang sudah dipindahkan pada sesi ini."""
        return max(0, self.total - len(self.files))

    @property
    def reviewed(self) -> int:
        """Perkiraan foto yang sudah ditinjau (posisi dalam antrean)."""
        return min(self.total, self.moved + self.index)

    # ------------------------------------------------------------------
    # Tampilan
    # ------------------------------------------------------------------

    def _setup_fonts(self) -> None:
        base = tkfont.nametofont("TkDefaultFont")
        size = base.cget("size")
        if size <= 0:  # nilai negatif berarti ukuran piksel
            size = 10
        self.f_base = base.copy()
        self.f_name = base.copy()
        self.f_name.configure(size=size + 1, weight="bold")
        self.f_big = base.copy()
        self.f_big.configure(size=size + 9, weight="bold")
        self.f_small = base.copy()
        self.f_small.configure(size=max(size - 1, 7))

    def _setup_styles(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        style.configure(
            ".",
            background=BG,
            foreground=TEXT,
            fieldbackground=PANEL,
            bordercolor=BORDER,
            lightcolor=PANEL,
            darkcolor=PANEL,
            troughcolor=PANEL,
            focuscolor=ACCENT,
        )
        style.configure("TFrame", background=BG)
        style.configure("TLabel", background=BG, foreground=TEXT)
        style.configure("Muted.TLabel", background=BG, foreground=MUTED)
        style.configure("Small.TLabel", background=BG, foreground=MUTED, font=self.f_small)
        style.configure(
            "TEntry",
            fieldbackground=PANEL,
            foreground=TEXT,
            insertcolor=TEXT,
            padding=5,
            bordercolor=BORDER,
        )
        style.map("TEntry", bordercolor=[("focus", ACCENT)])

        style.configure(
            "TButton",
            background=PANEL,
            foreground=TEXT,
            padding=(9, 4),
            borderwidth=0,
            focusthickness=0,
            relief="flat",
        )
        style.map(
            "TButton",
            background=[("pressed", "#2b303b"), ("active", "#252a33")],
            foreground=[("disabled", MUTED)],
        )
        style.configure(
            "Accent.TButton",
            background=ACCENT,
            foreground="#ffffff",
            font=self.f_name,
            padding=(16, 7),
        )
        style.map(
            "Accent.TButton",
            background=[("pressed", "#1d4ed8"), ("active", ACCENT_HOVER)],
            foreground=[("disabled", "#9db8ee")],
        )
        style.configure("TCheckbutton", background=BG, foreground=MUTED, focuscolor=BG)
        style.map(
            "TCheckbutton",
            background=[("active", BG)],
            foreground=[("active", TEXT)],
        )
        style.configure(
            "TProgressbar",
            background=ACCENT,
            troughcolor=PANEL,
            borderwidth=0,
            thickness=4,
        )

    def _build_ui(self) -> None:
        # ---- bar atas ringkas -----------------------------------------
        self._topbar = ttk.Frame(self, padding=(14, 8, 14, 6))
        self._topbar.pack(fill="x")
        self._topbar.columnconfigure(0, weight=1)

        self.folder_summary = ttk.Label(
            self._topbar, text="", style="Small.TLabel", anchor="w"
        )
        self.folder_summary.grid(row=0, column=0, sticky="w")

        self.settings_btn = ttk.Button(
            self._topbar,
            text="Atur folder",
            command=self.toggle_settings,
            takefocus=False,
        )
        self.settings_btn.grid(row=0, column=1, padx=(10, 0))
        ttk.Button(
            self._topbar, text="Muat ulang  (R)", command=self.rescan, takefocus=False
        ).grid(row=0, column=2, padx=(8, 0))

        # ---- panel folder (bisa disembunyikan) ------------------------
        self.settings_frame = ttk.Frame(self, padding=(14, 0, 14, 6))
        settings = self.settings_frame
        settings.columnconfigure(1, weight=1)
        settings.columnconfigure(5, weight=1)

        ttk.Label(settings, text="A · asal").grid(row=0, column=0, padx=(0, 8), pady=3)
        src_entry = ttk.Entry(settings, textvariable=self.src_var)
        src_entry.grid(row=0, column=1, sticky="ew", pady=3)
        src_entry.bind("<Return>", lambda _event: self._commit_source())
        src_entry.bind("<FocusOut>", lambda _event: self._save_state())
        ttk.Button(settings, text="Pilih", command=self.pick_source, takefocus=False).grid(
            row=0, column=2, padx=(6, 10), pady=3
        )

        ttk.Label(settings, text="→", style="Muted.TLabel").grid(
            row=0, column=3, padx=(0, 10), pady=3
        )

        ttk.Label(settings, text="B · tujuan").grid(
            row=0, column=4, padx=(0, 8), pady=3
        )
        dst_entry = ttk.Entry(settings, textvariable=self.dst_var)
        dst_entry.grid(row=0, column=5, sticky="ew", pady=3)
        dst_entry.bind("<Return>", lambda _event: self._commit_dest())
        dst_entry.bind("<FocusOut>", lambda _event: self._save_state())
        ttk.Button(settings, text="Pilih", command=self.pick_dest, takefocus=False).grid(
            row=0, column=6, padx=(6, 0), pady=3
        )

        options = ttk.Frame(settings)
        options.grid(row=1, column=0, columnspan=7, sticky="ew", pady=(4, 0))
        ttk.Checkbutton(
            options,
            text="Sertakan subfolder di folder A",
            variable=self.recursive_var,
            command=self.rescan,
            takefocus=False,
        ).pack(side="left")
        ttk.Button(
            options, text="Buka folder B", command=self.open_dest_folder, takefocus=False
        ).pack(side="right")

        # ---- footer (progress + tombol) -------------------------------
        footer = ttk.Frame(self, padding=(14, 0, 14, 8))
        footer.pack(side="bottom", fill="x")

        self.progress = ttk.Progressbar(footer, mode="determinate", maximum=1, value=0)
        self.progress.pack(fill="x", pady=(5, 7))

        actions = ttk.Frame(footer)
        actions.pack(fill="x")
        self.prev_btn = ttk.Button(
            actions, text="◀  Sebelumnya", command=self.prev_photo, takefocus=False
        )
        self.prev_btn.pack(side="left")
        self.skip_btn = ttk.Button(
            actions, text="Lewati  ▶", command=self.next_photo, takefocus=False
        )
        self.skip_btn.pack(side="left", padx=8)
        self.move_btn = ttk.Button(
            actions,
            text="Pindahkan ke B  (Spasi)",
            style="Accent.TButton",
            command=self.move_current,
            takefocus=False,
        )
        self.move_btn.pack(side="left", padx=(0, 8))
        self.undo_btn = ttk.Button(
            actions, text="Undo  (Ctrl+Z)", command=self.undo, takefocus=False
        )
        self.undo_btn.pack(side="right")
        self.open_btn = ttk.Button(
            actions, text="Buka  (O)", command=self.open_current, takefocus=False
        )
        self.open_btn.pack(side="right", padx=8)

        # ---- area pratinjau (seluas mungkin) --------------------------
        self.canvas = tk.Canvas(self, bg=CANVAS_BG, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True, padx=14, pady=(2, 6))
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.canvas.bind("<Button-1>", lambda _event: self.canvas.focus_set())

    def _bind_keys(self) -> None:
        # Panah kiri/kanan = navigasi foto; Spasi/Enter/D = pindahkan.
        for sequence in ("<Right>", "s", "S"):
            self.bind(sequence, self._on_next_key)
        for sequence in ("<Left>", "p", "P"):
            self.bind(sequence, self._on_prev_key)
        for sequence in ("<space>", "<Return>", "<KP_Enter>", "d", "D"):
            self.bind(sequence, self._on_move_key)
        for sequence in ("<Control-z>", "<Control-Z>"):
            self.bind(sequence, self._on_undo_key)
        for sequence in ("o", "O"):
            self.bind(sequence, self._on_open_key)
        for sequence in ("r", "R"):
            self.bind(sequence, self._on_reload_key)

    # ------------------------------------------------------------------
    # Keyboard
    # ------------------------------------------------------------------

    def _focus_is_entry(self) -> bool:
        return isinstance(self.focus_get(), (tk.Entry, ttk.Entry, ttk.Combobox))

    def _on_move_key(self, event: tk.Event) -> Optional[str]:
        if self._focus_is_entry():
            return None
        # Biarkan tombol/checkbox yang sedang fokus menangani Spasi/Enter.
        if event.keysym in ("space", "Return", "KP_Enter") and isinstance(
            self.focus_get(), (ttk.Button, tk.Button, ttk.Checkbutton)
        ):
            return None
        self.move_current()
        return "break"

    def _on_next_key(self, _event: tk.Event) -> Optional[str]:
        if self._focus_is_entry():
            return None
        self.next_photo()
        return "break"

    def _on_prev_key(self, _event: tk.Event) -> Optional[str]:
        if self._focus_is_entry():
            return None
        self.prev_photo()
        return "break"

    def _on_undo_key(self, _event: tk.Event) -> Optional[str]:
        if self._focus_is_entry():
            return None
        self.undo()
        return "break"

    def _on_open_key(self, _event: tk.Event) -> Optional[str]:
        if self._focus_is_entry():
            return None
        self.open_current()
        return "break"

    def _on_reload_key(self, _event: tk.Event) -> Optional[str]:
        if self._focus_is_entry():
            return None
        self.rescan()
        return "break"

    # ------------------------------------------------------------------
    # Folder & pemindaian
    # ------------------------------------------------------------------

    def toggle_settings(self) -> None:
        self._show_settings(not self._settings_visible)

    def _show_settings(self, visible: bool) -> None:
        self._settings_visible = visible
        if visible:
            if not self.settings_frame.winfo_manager():
                self.settings_frame.pack(fill="x", after=self._topbar)
            self.settings_btn.configure(text="Tutup panel")
        else:
            self.settings_frame.pack_forget()
            self.settings_btn.configure(text="Atur folder")

    def _update_folder_summary(self) -> None:
        source = self.src_var.get().strip()
        dest = self.dst_var.get().strip()
        if source and dest:
            text = f"A: {folder_label(source)}    →    B: {folder_label(dest)}"
        elif source:
            text = f"A: {folder_label(source)}    →    B: belum dipilih"
        elif dest:
            text = f"A: belum dipilih    →    B: {folder_label(dest)}"
        else:
            text = "Folder A dan B belum dipilih — klik “Atur folder”."
        self.folder_summary.configure(text=text, foreground=MUTED)

    def _commit_source(self) -> None:
        self.rescan()
        if self.src_var.get().strip() and self.dst_var.get().strip():
            if Path(self.src_var.get().strip()).expanduser().is_dir():
                self._show_settings(False)

    def _commit_dest(self) -> None:
        self._save_state()
        self._update_folder_summary()
        if self.src_var.get().strip() and self.dst_var.get().strip():
            self._show_settings(False)

    def _load_initial_state(self) -> None:
        config = load_config()
        source = self._arg_source or config.get("source", "")
        dest = self._arg_dest or config.get("dest", "")
        self.src_var.set(source)
        self.dst_var.set(dest)
        self.recursive_var.set(bool(config.get("recursive", False)))
        self._update_folder_summary()
        if source:
            self.rescan()
        else:
            self._refresh()
        if not (source and dest):
            self._show_settings(True)

    def pick_source(self) -> None:
        initial = self.src_var.get().strip() or str(Path.home())
        folder = filedialog.askdirectory(
            title="Pilih folder A (sumber foto)", initialdir=initial, mustexist=True
        )
        if folder:
            self.src_var.set(folder)
            self.rescan()
            if self.dst_var.get().strip():
                self._show_settings(False)

    def pick_dest(self) -> None:
        initial = (
            self.dst_var.get().strip()
            or self.src_var.get().strip()
            or str(Path.home())
        )
        folder = filedialog.askdirectory(
            title="Pilih folder B (tujuan)", initialdir=initial, mustexist=True
        )
        if folder:
            self.dst_var.set(folder)
            if self.src_var.get().strip():
                try:
                    same = Path(folder).resolve() == Path(
                        self.src_var.get().strip()
                    ).expanduser().resolve()
                except OSError:
                    same = False
                if same:
                    self.set_status("Folder B tidak boleh sama dengan folder A.")
                    return
            self.set_status(f"Folder tujuan: {folder}")
            self._save_state()
            self._refresh()
            if self.src_var.get().strip():
                self._show_settings(False)

    def rescan(self) -> None:
        """Pindai ulang folder A dan mulai sesi sortir baru."""
        current = self.current_path()
        source_text = self.src_var.get().strip()
        dest_text = self.dst_var.get().strip()

        self.undo_stack.clear()
        self._clear_preview_cache()

        if not source_text:
            self.files = []
            self.total = 0
            self.index = 0
            self.set_status("Pilih folder A terlebih dahulu.")
            self._refresh()
            return

        source = Path(source_text).expanduser()
        dest = Path(dest_text).expanduser() if dest_text else None

        if not source.is_dir():
            self.files = []
            self.total = 0
            self.index = 0
            self.set_status(f"Folder A tidak ditemukan: {source}")
            self._refresh()
            return

        if dest is not None:
            try:
                same = source.resolve() == dest.resolve()
            except OSError:
                same = False
            if same:
                self.files = []
                self.total = 0
                self.index = 0
                self.set_status("Folder A dan folder B tidak boleh sama.")
                self._refresh()
                return

        exclude = dest if (dest is not None and is_inside(dest, source)) else None
        self.files = scan_images(source, self.recursive_var.get(), exclude)
        self.total = len(self.files)

        if current is not None and current in self.files:
            self.index = self.files.index(current)
        else:
            self.index = 0

        if self.total == 0:
            self.set_status("Tidak ada file foto di folder A.")
        else:
            self.set_status(f"{self.total} foto ditemukan di folder A.")
        self._refresh()
        self._save_state()

    def _save_state(self) -> None:
        save_config(
            {
                "source": self.src_var.get().strip(),
                "dest": self.dst_var.get().strip(),
                "recursive": bool(self.recursive_var.get()),
            }
        )

    def _on_close(self) -> None:
        self._stop_preload()
        self._save_state()
        self.destroy()

    def _stop_preload(self) -> None:
        self._preload_gen += 1
        self._queued.clear()
        self._preload_queue.put(None)
        if self._poll_job is not None:
            try:
                self.after_cancel(self._poll_job)
            except tk.TclError:
                pass
            self._poll_job = None

    # ------------------------------------------------------------------
    # Aksi
    # ------------------------------------------------------------------

    def current_path(self) -> Optional[Path]:
        if 0 <= self.index < len(self.files):
            return self.files[self.index]
        return None

    def move_current(self) -> None:
        """Pindahkan (cut) foto yang sedang tampil ke folder B."""
        path = self.current_path()
        if path is None:
            return

        dest_text = self.dst_var.get().strip()
        if not dest_text:
            messagebox.showwarning(
                "Folder B belum dipilih",
                "Pilih folder tujuan (B) terlebih dahulu.",
            )
            return

        dest_dir = Path(dest_text).expanduser()
        try:
            if dest_dir.resolve() == path.parent.resolve():
                messagebox.showwarning(
                    "Folder sama",
                    "Folder A dan folder B sama. Pilih folder B yang berbeda.",
                )
                return
            dest_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            messagebox.showerror(
                "Folder tujuan bermasalah", f"{dest_dir}\n\n{exc}"
            )
            return

        dest = unique_path(dest_dir / path.name)
        self.set_status(f"Memindahkan {path.name}…")
        self.update_idletasks()

        try:
            shutil.move(str(path), str(dest))
        except FileNotFoundError:
            del self.files[self.index]
            self._drop_preview(path)
            self._bump_preload()
            self.set_status(f"File sudah tidak ada: {path.name}")
            self._refresh()
            return
        except Exception as exc:  # noqa: BLE001 - tampilkan apa pun ke pengguna
            self.set_status(f"Gagal memindahkan {path.name}.")
            messagebox.showerror("Gagal memindahkan", f"{path}\n\n{exc}")
            return

        self.undo_stack.append(
            {"orig": path, "dest": dest, "index": self.index}
        )
        del self.files[self.index]
        self._drop_preview(path)
        self._bump_preload()
        self.set_status(f"Dipindahkan ke B: {dest.name}")
        self._refresh()
        self._save_state()
        self.canvas.focus_set()

    def next_photo(self) -> None:
        """Maju ke foto berikutnya; foto ini tetap di folder A."""
        path = self.current_path()
        if path is None:
            return
        self.index += 1
        self._nav_dir = 1
        self.set_status(f"Dilewati: {path.name} (tetap di folder A)")
        self._refresh()
        self.canvas.focus_set()

    def prev_photo(self) -> None:
        """Kembali ke foto sebelumnya dalam daftar."""
        if self.index <= 0:
            return
        self.index -= 1
        self._nav_dir = -1
        self.set_status(f"Kembali ke: {self.files[self.index].name}")
        self._refresh()
        self.canvas.focus_set()

    def undo(self) -> None:
        """Batalkan pemindahan terakhir: kembalikan foto dari B ke A."""
        if not self.undo_stack:
            self.set_status("Tidak ada pemindahan untuk dibatalkan.")
            return

        entry = self.undo_stack[-1]
        orig: Path = entry["orig"]
        dest: Path = entry["dest"]

        if not dest.exists():
            self.undo_stack.pop()
            self._drop_preview(dest)
            self._bump_preload()
            messagebox.showwarning(
                "Undo gagal",
                f"File tidak ditemukan di folder B:\n{dest.name}",
            )
            self._refresh()
            return

        try:
            orig.parent.mkdir(parents=True, exist_ok=True)
            target = unique_path(orig)
            shutil.move(str(dest), str(target))
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Undo gagal", str(exc))
            return

        self.undo_stack.pop()
        insert_at = min(int(entry["index"]), len(self.files))
        self.files.insert(insert_at, target)
        self.index = insert_at
        self._drop_preview(dest)
        self._drop_preview(target)
        self._bump_preload()
        self.set_status(f"Dikembalikan ke A: {target.name}")
        self._refresh()
        self._save_state()
        self.canvas.focus_set()

    def open_current(self) -> None:
        path = self.current_path()
        if path is None:
            return
        try:
            open_in_system(path)
        except Exception as exc:  # noqa: BLE001
            self.set_status(f"Gagal membuka foto: {exc}")

    def open_dest_folder(self) -> None:
        dest_text = self.dst_var.get().strip()
        if not dest_text:
            self.set_status("Folder B belum dipilih.")
            return
        dest = Path(dest_text).expanduser()
        if not dest.is_dir():
            self.set_status(f"Folder B belum ada: {dest}")
            return
        try:
            open_in_system(dest)
        except Exception as exc:  # noqa: BLE001
            self.set_status(f"Gagal membuka folder: {exc}")

    # ------------------------------------------------------------------
    # Tampilan pratinjau
    # ------------------------------------------------------------------

    def _on_canvas_configure(self, _event: tk.Event) -> None:
        if self._resize_job is not None:
            try:
                self.after_cancel(self._resize_job)
            except tk.TclError:
                pass
        self._resize_job = self.after(120, self._after_resize)

    def _after_resize(self) -> None:
        self._resize_job = None
        # Ukuran canvas berubah -> semua pratinjau lama tidak relevan.
        self._clear_preview_cache()
        self._refresh()

    # ------------------------------------------------------------------
    # Cache pratinjau ringan
    # ------------------------------------------------------------------

    def _preview_size(self) -> tuple[int, int]:
        """Ukuran gambar yang benar-benar dibutuhkan canvas saat ini."""
        return (
            max(64, self.canvas.winfo_width() - 24),
            max(64, self.canvas.winfo_height() - 24),
        )

    @staticmethod
    def _preview_key(path: Path, width: int, height: int) -> tuple[Path, int, int]:
        return path, width, height

    def _bump_preload(self) -> None:
        """Batalkan pratinjau latar yang sudah tidak relevan."""
        self._preload_gen += 1
        self._queued.clear()
        if self._poll_job is not None:
            try:
                self.after_cancel(self._poll_job)
            except tk.TclError:
                pass
            self._poll_job = None
        while True:
            try:
                self._preload_done.get_nowait()
            except queue.Empty:
                break

    def _clear_preview_cache(self) -> None:
        self._previews.clear()
        self._current_key = None
        self._current_tk = None
        self._bump_preload()

    def _drop_preview(self, path: Path) -> None:
        for key in [key for key in self._previews if key[0] == path]:
            del self._previews[key]

    def _get_preview(self, path: Path, width: int, height: int) -> dict[str, Any]:
        """Ambil pratinjau dari cache; buat hanya jika belum ada."""
        key = self._preview_key(path, width, height)
        entry = self._previews.get(key)
        if entry is not None:
            self._previews.move_to_end(key)
            return entry

        entry = self._decode_preview(path, width, height)
        self._previews[key] = entry
        while len(self._previews) > PREVIEW_CACHE_MAX:
            old_key, old_entry = self._previews.popitem(last=False)
            if old_key == self._current_key:
                self._previews[old_key] = old_entry
                break
        return entry

    def _decode_payload(
        self, path: Path, width: int, height: int, fast: bool = False
    ) -> dict[str, Any]:
        """Baca foto pada ukuran pratinjau. Aman dipanggil dari thread latar."""
        result: dict[str, Any] = {"payload": None, "size": (0, 0), "error": None}
        if Image is None:
            result["error"] = "Pillow belum terpasang"
            return result

        try:
            with Image.open(path) as raw:
                raw_w, raw_h = raw.size
                try:
                    orientation = raw.getexif().get(274, 1)
                except Exception:
                    orientation = 1
                if orientation in (5, 6, 7, 8):
                    raw_w, raw_h = raw_h, raw_w
                result["size"] = (raw_w, raw_h)

                # JPEG: decoder cukup menghasilkan sekitar ukuran layar.
                # Jauh lebih cepat daripada mendekode foto 6000x4000 penuh.
                max_dim = max(width, height)
                try:
                    raw.draft("RGB", (max_dim, max_dim))
                except Exception:
                    pass

                image = ImageOps.exif_transpose(raw)
                # Preload memakai BILINEAR agar cepat; foto yang sedang
                # ditampilkan tetap memakai LANCZOS untuk ketajaman penuh.
                resample = (
                    Image.Resampling.BILINEAR if fast else Image.Resampling.LANCZOS
                )
                image.thumbnail((width, height), resample)
                if image.mode in ("RGBA", "LA") or (
                    image.mode == "P" and "transparency" in image.info
                ):
                    rgba = image.convert("RGBA")
                    background = Image.new("RGB", rgba.size, CANVAS_BG)
                    background.paste(rgba, mask=rgba.getchannel("A"))
                    image = background
                elif image.mode != "RGB":
                    image = image.convert("RGB")

                if ImageTk is not None:
                    result["payload"] = image.copy()
                else:
                    # Encode PNG di thread latar; thread UI tinggal memuatnya.
                    buffer = io.BytesIO()
                    image.save(buffer, format="PNG")
                    result["payload"] = base64.b64encode(buffer.getvalue()).decode(
                        "ascii"
                    )
        except Exception as exc:  # noqa: BLE001 - format tak dikenal / file rusak
            result["error"] = str(exc) or exc.__class__.__name__
            result["payload"] = None
        return result

    @staticmethod
    def _payload_to_photo(payload: Any) -> Any:
        """Buat PhotoImage di thread UI (tidak boleh dari worker thread)."""
        if payload is None:
            return None
        if ImageTk is not None:
            return ImageTk.PhotoImage(payload)
        return tk.PhotoImage(data=payload)

    def _decode_preview(self, path: Path, width: int, height: int) -> dict[str, Any]:
        """Versi sinkron untuk foto yang sedang ditampilkan."""
        result = self._decode_payload(path, width, height)
        return {
            "tk": self._payload_to_photo(result["payload"]),
            "size": result["size"],
            "error": result["error"],
        }

    def _schedule_preload(self) -> None:
        """Antrikan foto sebelum/sesudah ke worker thread."""
        if len(self.files) < 2:
            return
        width, height = self._preview_size()
        if width < 10 or height < 10:
            return

        gen = self._preload_gen
        step = self._nav_dir or 1
        indices: list[int] = []
        for distance in range(1, PRELOAD_AHEAD + 1):
            indices.append(self.index + step * distance)
        for distance in range(1, PRELOAD_BEHIND + 1):
            indices.append(self.index - step * distance)
        for i in indices:
            if not 0 <= i < len(self.files):
                continue
            path = self.files[i]
            key = self._preview_key(path, width, height)
            if key in self._previews or key in self._queued:
                continue
            self._queued.add(key)
            self._preload_queue.put((gen, key, path, width, height))

        if self._queued and self._poll_job is None:
            self._poll_job = self.after(25, self._collect_preloads)

    def _preload_worker(self) -> None:
        """Satu worker saja: decode foto latar tanpa menghentikan UI."""
        while True:
            task = self._preload_queue.get()
            if task is None:
                return
            gen, key, path, width, height = task
            result = self._decode_payload(path, width, height, fast=True)
            self._preload_done.put((gen, key, result))

    def _collect_preloads(self) -> None:
        """Ambil hasil worker dan pasang PhotoImage di thread UI."""
        self._poll_job = None
        current_size = self._preview_size()
        while True:
            try:
                gen, key, result = self._preload_done.get_nowait()
            except queue.Empty:
                break
            self._queued.discard(key)
            if gen != self._preload_gen or key[1:] != current_size:
                continue
            if key in self._previews:
                continue
            entry = {
                "tk": self._payload_to_photo(result["payload"]),
                "size": result["size"],
                "error": result["error"],
            }
            self._previews[key] = entry
            while len(self._previews) > PREVIEW_CACHE_MAX:
                old_key, old_entry = self._previews.popitem(last=False)
                if old_key == self._current_key:
                    self._previews[old_key] = old_entry
                    break

        if self._queued and self._poll_job is None:
            self._poll_job = self.after(25, self._collect_preloads)

    def _meta_text(self, path: Path, entry: Optional[dict[str, Any]] = None) -> str:
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        parts: list[str] = []
        if entry is not None:
            if entry["tk"] is not None and entry["size"] != (0, 0):
                width, height = entry["size"]
                parts.append(f"{width} × {height} px")
            elif entry["error"]:
                parts.append("pratinjau tidak tersedia")
        parts.append(human_size(size))
        parts.append(path.suffix.upper().lstrip(".") or "FOTO")
        return "  ·  ".join(parts)

    def render_current(self) -> None:
        canvas = self.canvas
        width = canvas.winfo_width()
        height = canvas.winfo_height()
        if width < 10 or height < 10:
            return

        canvas.delete("all")
        if not self.files or self.index >= len(self.files):
            self._current_key = None
            self._current_tk = None
            self._render_empty(width, height)
            return

        path = self.files[self.index]
        preview_w, preview_h = self._preview_size()
        key = self._preview_key(path, preview_w, preview_h)
        entry = self._get_preview(path, preview_w, preview_h)
        self._current_key = key
        # Tahan referensi PhotoImage agar tidak dihapus saat cache bergilir.
        self._current_tk = entry["tk"]

        if entry["tk"] is None:
            error = entry["error"]
            canvas.create_text(
                width / 2,
                height / 2 - 30,
                text="Pratinjau tidak tersedia",
                fill=TEXT,
                font=self.f_big,
            )
            canvas.create_text(
                width / 2,
                height / 2 + 8,
                text=path.name,
                fill=MUTED,
                font=self.f_base,
                width=max(width - 80, 100),
            )
            canvas.create_text(
                width / 2,
                height / 2 + 40,
                text="Format ini belum didukung untuk pratinjau — foto tetap bisa dipindahkan.",
                fill=MUTED,
                font=self.f_small,
                width=max(width - 80, 100),
            )
            if error:
                canvas.create_text(
                    width / 2,
                    height / 2 + 70,
                    text=error[:160],
                    fill=MUTED,
                    font=self.f_small,
                    width=max(width - 80, 100),
                )
            self._schedule_preload()
            return

        canvas.create_image(
            width / 2, height / 2, image=entry["tk"], anchor="center"
        )

        # Info foto sebagai overlay agar area pratinjau tetap luas.
        name_limit = max(16, min(60, (width - 260) // 16))
        self._draw_overlay_text(
            14, 12, shorten_name(path.name, name_limit), TEXT, self.f_name
        )
        self._draw_overlay_text(
            14,
            12 + self.f_name.metrics("linespace") + 2,
            self._meta_text(path, entry),
            MUTED,
            self.f_small,
        )
        self._draw_overlay_text(
            width - 14,
            12,
            f"{self.index + 1} / {len(self.files)}",
            MUTED,
            self.f_small,
            anchor="ne",
        )
        self._schedule_preload()

    def _draw_overlay_text(
        self,
        x: float,
        y: float,
        text: str,
        fill: str,
        font: Any,
        anchor: str = "nw",
    ) -> None:
        """Teks di atas foto, dengan bayangan tipis agar tetap terbaca."""
        self.canvas.create_text(
            x + 1, y + 1, text=text, fill="#000000", font=font, anchor=anchor
        )
        self.canvas.create_text(x, y, text=text, fill=fill, font=font, anchor=anchor)

    def _render_empty(self, width: int, height: int) -> None:
        canvas = self.canvas
        source_text = self.src_var.get().strip()

        if self.total == 0:
            if not source_text:
                message = "Pilih folder A (sumber foto) untuk mulai."
            elif not Path(source_text).expanduser().is_dir():
                message = "Folder A tidak ditemukan."
            else:
                message = "Tidak ada file foto di folder A."
            canvas.create_text(
                width / 2,
                height / 2,
                text=message,
                fill=MUTED,
                font=self.f_big,
                justify="center",
                width=max(width - 80, 100),
            )
            return

        message = (
            "Selesai meninjau semua foto.\n\n"
            f"{self.moved} foto dipindahkan ke folder B\n"
            f"{len(self.files)} foto masih di folder A"
        )
        canvas.create_text(
            width / 2,
            height / 2,
            text=message,
            fill=TEXT,
            font=self.f_big,
            justify="center",
            width=max(width - 80, 100),
        )
        hint = (
            "Tekan ← untuk melihat foto terakhir, atau R untuk memuat ulang folder A."
            if self.files
            else "Tekan R untuk memuat ulang folder A."
        )
        canvas.create_text(
            width / 2,
            height / 2 + 120,
            text=hint,
            fill=MUTED,
            font=self.f_base,
            width=max(width - 80, 100),
        )

    # ------------------------------------------------------------------
    # Info & status
    # ------------------------------------------------------------------

    def _refresh(self) -> None:
        self.render_current()
        self._update_info()

    def _update_info(self) -> None:
        if self.total == 0:
            self.progress.configure(maximum=1, value=0)
        else:
            self.progress.configure(
                maximum=max(self.total, 1), value=min(self.reviewed, self.total)
            )

        active = bool(self.files) and self.index < len(self.files)
        state = "normal" if active else "disabled"
        self.move_btn.configure(state=state)
        self.skip_btn.configure(state=state)
        self.open_btn.configure(state=state)
        self.prev_btn.configure(
            state="normal" if self.files and self.index > 0 else "disabled"
        )
        self.undo_btn.configure(state="normal" if self.undo_stack else "disabled")

    def set_status(self, text: str) -> None:
        """Tampilkan pesan singkat di bar atas, lalu pulihkan info folder."""
        self.folder_summary.configure(
            text=shorten_text(text, 90), foreground=ACCENT
        )
        if self._status_job is not None:
            try:
                self.after_cancel(self._status_job)
            except tk.TclError:
                pass
        self._status_job = self.after(4000, self._restore_summary)

    def _restore_summary(self) -> None:
        self._status_job = None
        self._update_folder_summary()


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> int:
    if Image is None:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(
            "Pillow belum terpasang",
            "Program ini membutuhkan Pillow untuk menampilkan pratinjau foto.\n\n"
            "Pasang dengan:\n    pip install pillow",
        )
        root.destroy()
        return 1

    source = sys.argv[1] if len(sys.argv) > 1 else None
    dest = sys.argv[2] if len(sys.argv) > 2 else None

    try:
        app = SortirFotoApp(source=source, dest=dest)
    except tk.TclError as exc:
        print(f"Tidak bisa membuka jendela aplikasi: {exc}", file=sys.stderr)
        return 1

    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
