import os
import sys
import csv
import json
import time
import uuid
import shutil
import queue
import io
import zipfile
import threading
import traceback
from pathlib import Path

import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk, filedialog, messagebox

from PIL import Image, ImageOps, ImageTk
import imagehash

from .paths import APP_DIR, CONFIG_PATH, COVERS_PATH, LEGACY_ICONS_DIR
from .config import load_config, save_config
from .engine import (
    Engine, EXTENSIONS, prepare_image, calculate_hash, normalize_path,
)
from .theme import (
    BG, PANEL, BORDER, TILE, TILE_HOVER, TILE_SELECT,
    ACCENT, ACCENT_HOVER, WM_SELECT_COLOR, TEXT, MUTED, DANGER, CONSOLE_BG,
    TILE_W, TILE_H, PAD, ICON,
    TILE_INNER_PAD_TOP, ICON_SLOT_H, LABEL_GAP, LABEL_BOTTOM,
    WM_THUMB_MIN, WM_THUMB_MAX, WM_THUMB_STEP, WM_GAP_BASE,
)
from .buttons import RoundedButton
from .results_browser import ResultsBrowser

try:
    from tkinterdnd2 import DND_FILES
    HAS_DND = True
except Exception:
    HAS_DND = False

from .covers import (
    _covers_read_all, _covers_write_all, _make_cover_bytes,
    _migrate_legacy_icons, RESAMPLE,
)

class App:

    def __init__(self, root):

        self.root = root
        self.root.title("Aevum")
        self.root.geometry("1560x820")
        self.root.minsize(1100, 620)
        self.root.configure(bg=BG)

        _migrate_legacy_icons()

        self.config = load_config()
        self.settings = self.config

        self.queue = queue.Queue()
        self.engine = None
        self.worker = None
        self.running = False

        self.selected_id = self.config.get("last_selected")
        self.selected_ids = set()
        self._anchor = None

        # для переименования результатов поиска по нумерации
        self._series_folder = self.config.get("series_number_folder") or ""
        self._series_name = self.config.get("series_name") or ""
        try:
            self._series_last_number = int(self.config.get("series_last_number", 0))
        except (TypeError, ValueError):
            self._series_last_number = 0
        self._series_next_num = None
        self._series_lock = threading.Lock()
        self._results_window = None
        self._last_results_folder = None

        if self.selected_id:
            self.selected_ids.add(self.selected_id)

        self._photos = {}
        self._tile_geo = []
        self._icon_cache = {}
        self._covers_cache = {}
        self._drag_ghost = None
        self._drop_highlight = None
        self._drag = None
        self._hover_id = None
        self._columns = 1
        self._resize_job = None

        self._wm_files = []
        self._wm_thumbs = []
        self._wm_rects = []
        self._wm_group_rects = []
        self._wm_selected = set()
        self._wm_header_base = "Вотермарки  (0)"
        self._wm_group_rects = []
        self._wm_drag_start = None
        self._wm_drag_mode = None
        self._wm_drag_moved = False
        self._wm_marquee_id = None
        self._wm_drag_base = set()
        self._wm_last_results = []
        self._wm_highlight = {}
        self._wm_cache = {}
        self._wm_columns = 1
        self._wm_canvas = None

        self._wm_thumb_size = int(self.settings.get("wm_thumb_size", 54))
        self._wm_thumb_size = max(WM_THUMB_MIN, min(WM_THUMB_MAX, self._wm_thumb_size))
        self._wm_gap = WM_GAP_BASE

        self._wm_sort_order = None
        self._wm_justified_cache = {}

        self._build_style()
        self._build_layout()
        self._redraw_panel()
        self._refresh_watermark_panel()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(60, self._pump)

        self.root.bind("<ButtonPress>", self._lift_results_window, add="+")
        self.root.bind("<FocusIn>", self._lift_results_window, add="+")

    def _build_style(self):

        style = ttk.Style(self.root)

        try:
            style.theme_use("clam")
        except Exception:
            pass

        style.configure(
            "Vertical.TScrollbar",
            background="#e3e3e3", troughcolor=PANEL,
            bordercolor=PANEL, arrowcolor=MUTED, relief="flat"
        )
        style.configure(
            "DS.Horizontal.TProgressbar",
            troughcolor="#e2e2e2", background=ACCENT,
            bordercolor="#e2e2e2", lightcolor=ACCENT, darkcolor=ACCENT,
            thickness=8
        )

    # ---------- разметка ----------

    def _build_layout(self):

        self.root.columnconfigure(0, weight=1)
        self.root.columnconfigure(1, weight=0)
        self.root.rowconfigure(2, weight=1)

        toolbar = tk.Frame(self.root, bg=PANEL, height=52)
        toolbar.grid(row=0, column=0, columnspan=2, sticky="ew")
        toolbar.grid_propagate(False)

        left = tk.Frame(toolbar, bg=PANEL)
        left.pack(side="left", padx=12, pady=11)

        self.btn_settings = RoundedButton(left, "Настройки", self._open_settings, height=30)
        self.btn_settings.pack(side="left", padx=(0, 12))

        self.btn_index = RoundedButton(left, "Индексация", lambda: self._run(True, False), height=30)
        self.btn_index.pack(side="left", padx=(0, 6))

        self.btn_search = RoundedButton(left, "Поиск", lambda: self._run(True, True), primary=True, height=30)
        self.btn_search.pack(side="left", padx=(0, 6))

        self.btn_results = RoundedButton(left, "Результаты", self._show_results_window, height=30)
        self.btn_results.pack(side="left", padx=(0, 6))

        self.btn_stop = RoundedButton(left, "Стоп", self._stop, height=30)
        self.btn_stop.pack(side="left")
        self.btn_stop.set_enabled(False)

        right = tk.Frame(toolbar, bg=PANEL)
        right.pack(side="right", padx=12, pady=11)

        RoundedButton(
            right, "＋  Добавить папку", self._add_folder, height=30
        ).pack(side="right")

        tk.Frame(self.root, bg=BORDER, height=1).grid(row=0, column=0, columnspan=2, sticky="sew")

        bar = tk.Frame(self.root, bg=BG, height=26)
        bar.grid(row=1, column=0, columnspan=2, sticky="ew")
        bar.grid_propagate(False)

        self.title_label = tk.Label(
            bar, text="Папка не выбрана", bg=BG, fg=TEXT,
            font=("Segoe UI", 9, "bold"), anchor="w"
        )
        self.title_label.pack(side="left", padx=(14, 8))

        self.path_label = tk.Label(
            bar, text="", bg=BG, fg=MUTED,
            font=("Segoe UI", 8), anchor="w"
        )
        self.path_label.pack(side="left")

        grid_wrap = tk.Frame(self.root, bg=BG)
        grid_wrap.grid(row=2, column=0, sticky="nsew", padx=(8, 4), pady=(2, 6))
        grid_wrap.columnconfigure(0, weight=1)
        grid_wrap.rowconfigure(0, weight=1)

        self.canvas = tk.Canvas(
            grid_wrap, bg="#ffffff", highlightthickness=1,
            highlightbackground=BORDER
        )
        self.canvas.grid(row=0, column=0, sticky="nsew")

        scroll = ttk.Scrollbar(
            grid_wrap, orient="vertical", command=self.canvas.yview,
            style="Vertical.TScrollbar"
        )
        scroll.grid(row=0, column=1, sticky="ns")

        self.canvas.configure(yscrollcommand=scroll.set)

        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_motion)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Button-3>", self._on_context)
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<Motion>", self._on_hover)
        self.canvas.bind("<Configure>", self._on_configure)

        if HAS_DND:
            try:
                self.canvas.drop_target_register(DND_FILES)
                self.canvas.dnd_bind("<<Drop>>", self._on_drop)
            except Exception:
                pass

        # --- правая панель ---
        wm_wrap = tk.Frame(self.root, bg=BG)
        wm_wrap.grid(row=2, column=1, sticky="ns", padx=(4, 8), pady=(2, 6))
        wm_wrap.rowconfigure(1, weight=1)
        wm_wrap.columnconfigure(0, weight=0)

        wm_header_row = tk.Frame(wm_wrap, bg=BG)
        wm_header_row.grid(row=0, column=0, sticky="ew", pady=(0, 4))

        self.wm_header = tk.Label(
            wm_header_row, text="Вотермарки", bg=BG, fg=TEXT,
            font=("Segoe UI", 9, "bold"),
            width=44,          # фиксированная ширина — не дёргается
            anchor="w"
        )
        self.wm_header.pack(side="left")

        wm_scale_box = tk.Frame(wm_header_row, bg=BG)
        wm_scale_box.pack(side="right")

        RoundedButton(
            wm_scale_box, "−", self._wm_zoom_out, height=22, pad=10
        ).pack(side="left", padx=(0, 2))

        self._wm_size_label = tk.Label(
            wm_scale_box, text=f"{self._wm_thumb_size}px", bg=BG, fg=MUTED,
            font=("Segoe UI", 8), width=6, anchor="center"
        )
        self._wm_size_label.pack(side="left", padx=(0, 2))

        RoundedButton(
            wm_scale_box, "+", self._wm_zoom_in, height=22, pad=10
        ).pack(side="left")

        wm_body = tk.Frame(wm_wrap, bg=BG)
        wm_body.grid(row=1, column=0, sticky="nsew")
        wm_body.rowconfigure(0, weight=1)
        wm_body.columnconfigure(0, weight=1)

        self._wm_canvas = tk.Canvas(
            wm_body, bg="#ffffff", highlightthickness=1,
            highlightbackground=BORDER, width=360
        )
        self._wm_canvas.grid(row=0, column=0, sticky="nsew")

        wm_scroll = ttk.Scrollbar(
            wm_body, orient="vertical", command=self._wm_canvas.yview,
            style="Vertical.TScrollbar"
        )
        wm_scroll.grid(row=0, column=1, sticky="ns")
        self._wm_canvas.configure(yscrollcommand=wm_scroll.set)

        self._wm_canvas.bind("<ButtonPress-1>", self._wm_on_press)
        self._wm_canvas.bind("<B1-Motion>", self._wm_on_motion)
        self._wm_canvas.bind("<ButtonRelease-1>", self._wm_on_release)
        self._wm_canvas.bind("<Button-3>", self._wm_on_context)
        self._wm_canvas.bind("<MouseWheel>", self._wm_on_wheel)
        self._wm_canvas.bind("<Configure>", self._wm_on_configure)

        wm_btns = tk.Frame(wm_wrap, bg=BG)
        wm_btns.grid(row=2, column=0, sticky="ew", pady=(4, 0))

        RoundedButton(
            wm_btns, "Удалить выделенные", self._wm_delete_selected,
            height=26, pad=14
        ).pack(side="left")
        RoundedButton(
            wm_btns, "Обновить", self._refresh_watermark_panel,
            height=26, pad=14
        ).pack(side="right")

        progress_box = tk.Frame(self.root, bg=BG)
        progress_box.grid(row=3, column=0, columnspan=2, sticky="ew", padx=12, pady=(0, 4))
        progress_box.columnconfigure(0, weight=1)

        self.progress = ttk.Progressbar(
            progress_box, style="DS.Horizontal.TProgressbar",
            mode="determinate", maximum=100, value=0
        )
        self.progress.grid(row=0, column=0, sticky="ew")

        self.status_label = tk.Label(
            progress_box, text="Готово к работе", bg=BG, fg=MUTED,
            font=("Segoe UI", 8), anchor="w"
        )
        self.status_label.grid(row=1, column=0, sticky="ew")

        console = tk.Frame(self.root, bg=BG)
        console.grid(row=4, column=0, columnspan=2, sticky="ew", padx=8, pady=(0, 8))
        console.columnconfigure(0, weight=1)

        self.log_text = tk.Text(
            console, bg=CONSOLE_BG, fg=TEXT, bd=0, relief="flat",
            font=("Consolas", 7), wrap="word", state="disabled",
            height=7, padx=6, pady=4, highlightthickness=1,
            highlightbackground=BORDER
        )
        self.log_text.grid(row=0, column=0, sticky="ew")

        log_scroll = ttk.Scrollbar(
            console, orient="vertical", command=self.log_text.yview,
            style="Vertical.TScrollbar"
        )
        log_scroll.grid(row=0, column=1, sticky="ns")
        self.log_text.configure(yscrollcommand=log_scroll.set)

        for tag, color, bold in (
            ("info", "#3a4148", False),
            ("dim", "#9aa1a9", False),
            ("ok", "#2e7d43", False),
            ("warn", "#a06c12", False),
            ("err", "#b03024", False),
            ("head", "#1f4e79", True),
        ):
            self.log_text.tag_configure(
                tag, foreground=color,
                font=("Consolas", 7, "bold" if bold else "normal")
            )
    # ---------- масштаб правой панели ----------

    def _wm_apply_thumb_size(self, size):

        size = int(size)
        size = max(WM_THUMB_MIN, min(WM_THUMB_MAX, size))

        if size == self._wm_thumb_size:
            return

        self._wm_thumb_size = size
        self._wm_gap = WM_GAP_BASE

        self._wm_size_label.configure(text=f"{size}px")

        self._wm_cache = {}
        self._wm_justified_cache = {}

        self.settings["wm_thumb_size"] = size
        save_config(self.settings)

        self._draw_watermarks()

    def _wm_zoom_in(self):

        self._wm_apply_thumb_size(self._wm_thumb_size + WM_THUMB_STEP)

    def _wm_zoom_out(self):

        self._wm_apply_thumb_size(self._wm_thumb_size - WM_THUMB_STEP)

    def _wm_on_wheel(self, event):

        if event.delta > 0:
            self._wm_zoom_in()
        else:
            self._wm_zoom_out()

        return "break"

    # ---------- ПРАВАЯ ПАНЕЛЬ: вотермарки ----------

    def _wm_files_in_folder(self):
        wm_folder = Path(self.settings["watermark_folder"])

        if not wm_folder.is_dir():
            return []

        try:
            files = [
                p for p in wm_folder.iterdir()
                if p.is_file() and p.suffix.lower() in EXTENSIONS
            ]
        except Exception:
            files = []

        files.sort(key=lambda p: p.name.lower())
        return files

    def _wm_order_by_results(self, files, matches):

        wm_key = {}

        for wm_path, dest, kind, score in matches:
            try:
                dest_name = Path(dest).name.lower()
            except Exception:
                dest_name = str(dest).lower()

            prev = wm_key.get(wm_path)
            if prev is None or dest_name < prev:
                wm_key[wm_path] = dest_name

        matched = [p for p in files if p in wm_key]
        unmatched = [p for p in files if p not in wm_key]

        matched.sort(key=lambda p: wm_key[p])
        return matched + unmatched

    def _refresh_watermark_panel(self, keep_order=False):

        if self._wm_canvas is None:
            return

        files = self._wm_files_in_folder()

        if keep_order and self._wm_sort_order is not None:
            matched_sorted = [
                p for p in self._wm_sort_order if p in files
            ]
            known = set(matched_sorted)
            rest = [p for p in files if p not in known]
            rest.sort(key=self._wm_file_sort_key)
            self._wm_files = matched_sorted + rest
        else:
            self._wm_sort_order = None
            self._wm_files = sorted(files, key=self._wm_file_sort_key)

        self._wm_selected = set()
        self._wm_highlight = {}

        alive = {str(p) for p in self._wm_files}
        self._wm_cache = {
            k: v for k, v in self._wm_cache.items()
            if k in alive
        }
        self._wm_justified_cache = {}

        self._wm_header_base = f"Вотермарки  ({len(self._wm_files)})"
        self._update_wm_header()

        self._draw_watermarks()

    def _wm_file_sort_key(self, path):

        from .wm_naming import group_key_for_filename, group_sort_key

        group = group_key_for_filename(path.name)
        return (group_sort_key(group), path.name.lower())
    
    def _wm_apply_results(self, matches):

        self._wm_selected = set()

        self._wm_last_results = list(matches)

        files = self._wm_files_in_folder()
        ordered = self._wm_order_by_results(files, matches)

        self._wm_sort_order = list(ordered)
        self._wm_files = ordered

        kind_by_path = {}

        for wm_path, _dest, kind, _score in matches:
            prev = kind_by_path.get(wm_path)
            if prev == "confirmed" or kind == "confirmed":
                kind_by_path[wm_path] = "confirmed"
            elif prev is None:
                kind_by_path[wm_path] = kind

        self._wm_highlight = {}

        for path in self._wm_files:
            kind = kind_by_path.get(path)
            if kind == "confirmed":
                self._wm_highlight[path] = "ok"
            elif kind in ("review", "ambiguous"):
                self._wm_highlight[path] = "warn"

        self._wm_header_base = (
            f"Вотермарки  ({len(self._wm_files)})  — по оригиналам"
        )
        self._update_wm_header()

        self._draw_watermarks()

    def _wm_get_photo(self, path, target_h):
        """Возвращает (PhotoImage, w, h), где h == target_h, а w — по пропорции.
        Кэш — по (path, mtime, target_h)."""

        key_base = str(path)

        try:
            mtime = path.stat().st_mtime_ns
        except OSError:
            return None

        cached = self._wm_cache.get(key_base)

        if cached is not None and cached[0] == mtime:
            base_w, base_h = cached[1], cached[2]
        else:
            try:
                with Image.open(path) as img:
                    img = ImageOps.exif_transpose(img)
                    base_w, base_h = img.size
            except Exception:
                self._wm_cache.pop(key_base, None)
                return None

            self._wm_cache[key_base] = (mtime, base_w, base_h)

        if base_h <= 0 or base_w <= 0:
            return None

        target_w = max(1, int(round(base_w * target_h / base_h)))

        jkey = (key_base, mtime, target_h)
        jc = self._wm_justified_cache.get(jkey)

        if jc is not None:
            return jc

        try:
            with Image.open(path) as img:
                img = ImageOps.exif_transpose(img)
                if img.mode not in ("RGB", "RGBA"):
                    img = img.convert("RGB")
                img = img.resize((target_w, target_h), RESAMPLE)
                photo = ImageTk.PhotoImage(img)

            result = (photo, target_w, target_h)
            self._wm_justified_cache[jkey] = result
            return result

        except Exception:
            self._wm_justified_cache.pop(jkey, None)
            return None

    def _wm_aspect(self, path):
        """Возвращает (w, h) исходного изображения (из _wm_cache, иначе читает)."""

        key_base = str(path)

        try:
            mtime = path.stat().st_mtime_ns
        except OSError:
            return None

        cached = self._wm_cache.get(key_base)

        if cached is not None and cached[0] == mtime:
            return cached[1], cached[2]

        try:
            with Image.open(path) as img:
                img = ImageOps.exif_transpose(img)
                w, h = img.size
        except Exception:
            return None

        self._wm_cache[key_base] = (mtime, w, h)
        return w, h

    def _draw_watermarks(self):

        canvas = self._wm_canvas
        if canvas is None:
            return

        canvas.delete("all")
        self._wm_rects = []
        self._wm_group_rects = []
        self._wm_thumbs = []

        width = max(canvas.winfo_width(), 100)
        gap = self._wm_gap
        target_row_h = max(WM_THUMB_MIN, self._wm_thumb_size)

        if not self._wm_files:
            canvas.create_text(
                width // 2, 60,
                text="Вотермарок нет\n(или папка недоступна)",
                fill=MUTED, font=("Segoe UI", 9), justify="center"
            )
            canvas.configure(scrollregion=(0, 0, width, 120))
            return

        from .wm_naming import group_key_for_filename, group_sort_key

        # --- 1. Собираем элементы с их группами ---
        # элементы: (index, path, aspect)
        items = []

        for index, path in enumerate(self._wm_files):
            wh = self._wm_aspect(path)
            if wh is None:
                aspect = 1.0
            else:
                w, h = wh
                aspect = (w / h) if h else 1.0
            items.append((index, path, aspect))

        # --- 2. Группируем по group_key, группы сортируем по group_sort_key ---
        groups = {}         # group_name -> list of (index, path, aspect)

        for item in items:
            group_name = group_key_for_filename(item[1].name)
            groups.setdefault(group_name, []).append(item)

        sorted_groups = sorted(groups.keys(), key=group_sort_key)

        # --- 3. Для каждой группы — заголовок + сетка картинок ---
        y = gap

        for group_name in sorted_groups:

            group_items = groups[group_name]

            # --- заголовок группы (полоса) ---
            header_h = 22
            canvas.create_rectangle(
                gap, y, width - gap, y + header_h,
                fill="#e8eaf3", outline=""
            )

            label_text = f"{group_name}  ({len(group_items)})"
            label_x = gap + 8
            label_y = y + header_h // 2

            text_id = canvas.create_text(
                label_x, label_y,
                text=label_text,
                fill=TEXT, font=("Segoe UI", 8, "bold"), anchor="w"
            )

            # хитбокс — только по тексту (не по всей полосе)
            try:
                bbox = canvas.bbox(text_id)
                if bbox is not None:
                    bx1, by1, bx2, by2 = bbox
                    # небольшой запас по краям для удобства
                    self._wm_group_rects.append(
                        (bx1 - 4, by1 - 2, bx2 + 4, by2 + 2, group_name)
                    )
            except Exception:
                pass

            y += header_h + gap

            # --- собираем ряды внутри группы (та же логика, что и раньше) ---
            rows = []
            current = []
            current_w = 0.0

            for item in group_items:

                index, path, aspect = item

                add_w = aspect * target_row_h
                if current:
                    add_w += gap

                if current and current_w + add_w > width:
                    rows.append((current, False))
                    current = [item]
                    current_w = aspect * target_row_h
                else:
                    current.append(item)
                    current_w += add_w

            if current:
                rows.append((current, True))

            # --- рисуем ряды ---
            for row_items, is_last in rows:

                n = len(row_items)
                if n == 0:
                    continue

                sum_aspects = sum(a for _, _, a in row_items)
                inner_gap = gap * (n - 1)
                avail_w = width - 2 * gap - inner_gap

                if avail_w <= 0:
                    row_h = target_row_h
                elif is_last:
                    row_h = target_row_h
                else:
                    row_h = avail_w / sum_aspects

                row_h = max(20.0, min(row_h, target_row_h * 4))

                if is_last:
                    total_w = sum_aspects * row_h + inner_gap
                    if total_w > width - 2 * gap:
                        row_h = (width - 2 * gap - inner_gap) / sum_aspects
                        row_h = max(20.0, row_h)

                x = gap
                row_h_int = int(round(row_h))

                for index, path, aspect in row_items:

                    target_w = max(1, int(round(aspect * row_h)))

                    entry = self._wm_get_photo(path, row_h_int)
                    if entry is None:
                        photo = None
                        w = target_w
                        h = row_h_int
                    else:
                        photo, w, h = entry

                    x1 = x
                    y1 = y
                    x2 = x1 + w
                    y2 = y1 + h

                    selected = index in self._wm_selected
                    highlight_kind = self._wm_highlight.get(path)

                    if selected:
                        canvas.create_rectangle(
                            x1 - 2, y1 - 2, x2 + 2, y2 + 2,
                            fill=WM_SELECT_COLOR, outline=WM_SELECT_COLOR, width=2
                        )
                    elif highlight_kind == "ok":
                        canvas.create_rectangle(
                            x1, y1, x2, y2,
                            fill="#e8f4ec", outline="#2e7d43", width=2
                        )
                    elif highlight_kind in ("review", "ambiguous"):
                        canvas.create_rectangle(
                            x1, y1, x2, y2,
                            fill="#f7efd9", outline="#a06c12", width=2
                        )

                    if photo is not None:
                        canvas.create_image(x1, y1, image=photo, anchor="nw")
                        self._wm_thumbs.append(photo)
                    else:
                        canvas.create_text(
                            (x1 + x2) // 2, (y1 + y2) // 2,
                            text="?", fill=MUTED, font=("Segoe UI", 12, "bold")
                        )

                    self._wm_rects.append((x1, y1, x2, y2, path))

                    x += w + gap

                y += row_h_int + gap

            # небольшой дополнительный отступ между группами
            y += gap

        height = max(y, canvas.winfo_height())
        canvas.configure(scrollregion=(0, 0, width, height))

        self._update_wm_header()

    def _update_wm_header(self):

        total = len(self._wm_files)
        selected = len(self._wm_selected)

        base = getattr(self, "_wm_header_base", f"Вотермарки  ({total})")

        # счётчик показываем ВСЕГДА — чтобы ширина заголовка не менялась
        # и панель не «дёргалась» при выделении/снятии выделения.
        self.wm_header.configure(
            text=f"{base}  •  выделено: {selected}"
        )

    def _wm_index_at(self, cx, cy):

        for x1, y1, x2, y2, path in self._wm_rects:
            if x1 <= cx <= x2 and y1 <= cy <= y2:
                return next(
                    (i for i, p in enumerate(self._wm_files) if p == path),
                    None
                )

        return None

    def _wm_group_at(self, cx, cy):
        """Возвращает имя группы, если клик попал в её заголовок, иначе None."""

        for (x1, y1, x2, y2, group_name) in self._wm_group_rects:
            if x1 <= cx <= x2 and y1 <= cy <= y2:
                return group_name
        return None

    def _wm_toggle_group(self, group_name):
        """Выделяет все файлы группы (или снимает, если уже все выделены)."""

        from .wm_naming import group_key_for_filename

        # все индексы файлов этой группы
        group_indices = [
            i for i, p in enumerate(self._wm_files)
            if group_key_for_filename(p.name) == group_name
        ]

        if not group_indices:
            return

        # если все уже выделены — снимаем; иначе — выделяем все
        if all(i in self._wm_selected for i in group_indices):
            for i in group_indices:
                self._wm_selected.discard(i)
        else:
            for i in group_indices:
                self._wm_selected.add(i)

        self._draw_watermarks()

    def _wm_on_press(self, event):

        cx = self._wm_canvas.canvasx(event.x)
        cy = self._wm_canvas.canvasy(event.y)

        # проверяем клик по заголовку группы
        group_name = self._wm_group_at(cx, cy)
        if group_name is not None:
            self._wm_toggle_group(group_name)
            return

        index = self._wm_index_at(cx, cy)

        self._wm_drag_start = (cx, cy)
        self._wm_drag_moved = False
        self._wm_drag_base = set(self._wm_selected)

        if index is None:
            self._wm_drag_mode = "clear"
        else:
            if index in self._wm_selected:
                self._wm_drag_mode = "remove"
            else:
                self._wm_drag_mode = "add"

    def _wm_on_motion(self, event):

        if self._wm_drag_start is None:
            return

        cx = self._wm_canvas.canvasx(event.x)
        cy = self._wm_canvas.canvasy(event.y)

        sx, sy = self._wm_drag_start

        if not self._wm_drag_moved:
            if abs(cx - sx) < 6 and abs(cy - sy) < 6:
                return
            self._wm_drag_moved = True

        if self._wm_marquee_id is not None:
            try:
                self._wm_canvas.delete(self._wm_marquee_id)
            except Exception:
                pass
            self._wm_marquee_id = None

        x1, x2 = sorted((sx, cx))
        y1, y2 = sorted((sy, cy))

        self._wm_marquee_id = self._wm_canvas.create_rectangle(
            x1, y1, x2, y2,
            outline=ACCENT, width=1, dash=(3, 2)
        )

        base = self._wm_drag_base
        mode = self._wm_drag_mode

        new_selected = set(base)

        for (rx1, ry1, rx2, ry2, path) in self._wm_rects:

            if x1 < rx2 and x2 > rx1 and y1 < ry2 and y2 > ry1:
                idx = self._wm_index_for_path(path)
                if idx is None:
                    continue
                if mode == "remove":
                    new_selected.discard(idx)
                else:
                    new_selected.add(idx)

        self._wm_selected = new_selected
        self._draw_watermarks()

        self._wm_marquee_id = self._wm_canvas.create_rectangle(
            x1, y1, x2, y2,
            outline=ACCENT, width=1, dash=(3, 2)
        )

    def _wm_index_for_path(self, path):
        for i, p in enumerate(self._wm_files):
            if p == path:
                return i
        return None

    def _wm_selected_paths(self):

        if not self._wm_selected:
            return None

        paths = []
        for i in sorted(self._wm_selected):
            if 0 <= i < len(self._wm_files):
                paths.append(self._wm_files[i])

        return paths if paths else None
    
    def _wm_on_release(self, event):

        started = self._wm_drag_start is not None
        moved = self._wm_drag_moved
        mode = self._wm_drag_mode
        base = self._wm_drag_base

        if self._wm_marquee_id is not None:
            try:
                self._wm_canvas.delete(self._wm_marquee_id)
            except Exception:
                pass
            self._wm_marquee_id = None

        self._wm_drag_start = None
        self._wm_drag_mode = None
        self._wm_drag_moved = False
        self._wm_drag_base = set()

        if not started:
            return

        cx = self._wm_canvas.canvasx(event.x)
        cy = self._wm_canvas.canvasy(event.y)

        if moved:
            self._draw_watermarks()
            return

        index = self._wm_index_at(cx, cy)

        if index is None:
            if self._wm_selected:
                self._wm_selected.clear()
                self._draw_watermarks()
            return

        if index in self._wm_selected:
            self._wm_selected.discard(index)
        else:
            self._wm_selected.add(index)

        self._draw_watermarks()

    def _wm_on_context(self, event):

        cx = self._wm_canvas.canvasx(event.x)
        cy = self._wm_canvas.canvasy(event.y)

        index = self._wm_index_at(cx, cy)

        if index is None:
            return

        if index not in self._wm_selected:
            self._wm_selected = {index}
            self._draw_watermarks()

        count = len(self._wm_selected)

        menu = tk.Menu(
            self.root, tearoff=0, bg="#ffffff", fg=TEXT,
            activebackground=ACCENT, activeforeground="#ffffff",
            bd=1, relief="solid"
        )

        menu.add_command(
            label=f"Удалить выделенные ({count})" if count > 1 else "Удалить",
            command=self._wm_delete_selected
        )
        menu.add_command(
            label="Снять выделение",
            command=self._wm_clear_selection
        )
        menu.add_separator()
        menu.add_command(
            label="Показать в проводнике",
            command=lambda: self._open_explorer_path(self._wm_files[index])
        )
        menu.add_command(
            label="Открыть папку вотермарок",
            command=lambda: self._open_explorer_path(
                Path(self.settings["watermark_folder"])
            )
        )

        menu.tk_popup(event.x_root, event.y_root)

    def _wm_clear_selection(self):
        self._wm_selected.clear()
        self._draw_watermarks()

    def _wm_on_configure(self, _event):
        if self._wm_canvas is not None:
            self._wm_canvas.after(60, self._draw_watermarks)

    def _wm_delete_selected(self):

        if not self._wm_selected:
            messagebox.showinfo(
                "Удаление", "Не выбрано ни одной вотермарки.", parent=self.root
            )
            return

        files = [
            self._wm_files[i] for i in sorted(self._wm_selected)
            if 0 <= i < len(self._wm_files)
        ]

        if not files:
            return

        names = "\n".join(p.name for p in files[:5])
        if len(files) > 5:
            names += f"\n… и ещё {len(files) - 5}"

        if not messagebox.askokcancel(
            "Удалить вотермарки?",
            f"Удалить с диска {len(files)} файл(ов)?\n\n{names}\n\n"
            f"Действие необратимо.",
            parent=self.root
        ):
            return

        deleted = 0
        failed = 0

        for path in files:
            try:
                path.unlink()
                deleted += 1
            except Exception as e:
                failed += 1
                self.log(f"Не удалось удалить {path.name}: {e}", "err")

        self._wm_selected.clear()

        self._refresh_watermark_panel(keep_order=True)

        self.status_label.configure(
            text=f"Удалено вотермарок: {deleted}"
                 + (f", ошибок: {failed}" if failed else "")
        )

    # ---------- папки ----------

    def _folders(self):
        return self.config["folders"]

    def _selected_folder(self):

        for folder in self._folders():
            if folder["id"] == self.selected_id:
                return folder

        return None

    def _series_for_folder(self, folder):

        if not folder:
            return "", "", 0

        sf = folder.get("series_folder") or ""
        sn = folder.get("series_name") or ""

        try:
            sln = int(folder.get("series_last_number", 0) or 0)
        except (TypeError, ValueError):
            sln = 0

        return sf, sn, sln

    def _sync_series_from_selected(self):

        folder = self._selected_folder()
        sf, sn, sln = self._series_for_folder(folder)

        self._series_folder = sf
        self._series_name = sn
        self._series_last_number = sln

        self.config["series_number_folder"] = sf
        self.config["series_name"] = sn
        self.config["series_last_number"] = sln

    def _add_folder(self, path=None):

        if path is not None:
            self._append_folder(path)
            return

        self._open_add_dialog()

    def _append_folder(self, path):

        try:
            path = str(Path(path).resolve())
        except Exception:
            return

        if not Path(path).is_dir():
            return

        if any(folder["path"] == path for folder in self._folders()):
            return

        folder = {
            "id": uuid.uuid4().hex,
            "path": path,
            "label": Path(path).name or path,
            "icon": None,
            "series_folder": "",
            "series_name": "",
            "series_last_number": 0,
        }

        self._folders().append(folder)
        self.selected_id = folder["id"]
        self.selected_ids = {folder["id"]}
        self.config["last_selected"] = folder["id"]

    def _open_add_dialog(self):

        dialog = tk.Toplevel(self.root)
        dialog.title("Добавить папки")
        dialog.configure(bg=PANEL)
        dialog.transient(self.root)
        dialog.grab_set()
        dialog.geometry("540x480")

        top = tk.Frame(dialog, bg=PANEL)
        top.pack(fill="x", padx=12, pady=(12, 6))

        parent_var = tk.StringVar(value="")

        entry = tk.Entry(
            top, textvariable=parent_var, bg="#ffffff", fg=TEXT,
            bd=0, relief="flat", insertbackground=TEXT,
            font=("Consolas", 9), highlightthickness=1,
            highlightbackground=BORDER
        )
        entry.pack(side="left", fill="x", expand=True, ipady=4)

        body = tk.Frame(dialog, bg=PANEL)
        body.pack(fill="both", expand=True, padx=12, pady=6)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)

        listbox = tk.Listbox(
            body, bg="#ffffff", fg=TEXT, bd=0, relief="flat",
            selectmode="extended", activestyle="none",
            font=("Segoe UI", 9), highlightthickness=1,
            highlightbackground=BORDER, selectbackground=ACCENT,
            selectforeground="#ffffff"
        )
        listbox.grid(row=0, column=0, sticky="nsew")

        scroll = ttk.Scrollbar(
            body, orient="vertical", command=listbox.yview,
            style="Vertical.TScrollbar"
        )
        scroll.grid(row=0, column=1, sticky="ns")
        listbox.configure(yscrollcommand=scroll.set)

        state = {"paths": []}

        def load(parent):

            parent_var.set(parent)
            listbox.delete(0, "end")
            state["paths"] = []

            try:
                subdirs = sorted(
                    (p for p in Path(parent).iterdir() if p.is_dir()),
                    key=lambda p: p.name.lower()
                )
            except Exception:
                subdirs = []

            for sub in subdirs:
                listbox.insert("end", sub.name)
                state["paths"].append(str(sub))

        def browse():

            parent = filedialog.askdirectory(title="Папка с папками", parent=dialog)

            if parent:
                load(parent)

        def add_selected():

            chosen = [
                state["paths"][i] for i in listbox.curselection()
                if i < len(state["paths"])
            ]

            if not chosen and parent_var.get().strip():
                chosen = [parent_var.get().strip()]

            if not chosen:
                return

            for path in chosen:
                self._append_folder(path)

            save_config(self.config)
            self._redraw_panel()
            self._sync_header()
            self._scroll_to_end()
            dialog.destroy()

        RoundedButton(top, "…", browse, height=26, pad=12).pack(side="left", padx=(6, 0))

        tk.Label(
            dialog,
            text="Выберите родительскую папку, выделите нужные (Ctrl / Shift) "
                 "и нажмите «Добавить выбранные». Двойной клик добавляет одну.",
            bg=PANEL, fg=MUTED, font=("Segoe UI", 8),
            justify="left", wraplength=500
        ).pack(fill="x", padx=12)

        buttons = tk.Frame(dialog, bg=PANEL)
        buttons.pack(fill="x", padx=12, pady=12)

        RoundedButton(buttons, "Добавить выбранные", add_selected, primary=True).pack(side="right")
        RoundedButton(buttons, "Отмена", dialog.destroy).pack(side="right", padx=(0, 8))

        listbox.bind("<Double-Button-1>", lambda e: add_selected())

    def _on_drop(self, event):

        try:
            items = self.root.tk.splitlist(event.data)
        except Exception:
            items = [event.data]

        added = False

        for item in items:
            if Path(item).is_dir():
                self._append_folder(item)
                added = True

        if added:
            save_config(self.config)
            self._redraw_panel()
            self._sync_header()
            self._scroll_to_end()

    def _remove_folder(self, folder_id):

        folder = next((f for f in self._folders() if f["id"] == folder_id), None)

        if not folder:
            return

        self._folders().remove(folder)
        self.selected_ids.discard(folder_id)

        self._delete_cover_file(folder_id)

        if self.selected_id == folder_id:
            self.selected_id = self._folders()[0]["id"] if self._folders() else None
            self.selected_ids = {self.selected_id} if self.selected_id else set()
            self.config["last_selected"] = self.selected_id

        save_config(self.config)
        self._redraw_panel()
        self._sync_header()

    def _rename_folder(self, folder_id):

        folder = next((f for f in self._folders() if f["id"] == folder_id), None)

        if not folder:
            return

        dialog = tk.Toplevel(self.root)
        dialog.title("Переименовать")
        dialog.configure(bg=PANEL)
        dialog.transient(self.root)
        dialog.grab_set()
        dialog.resizable(False, False)

        tk.Label(
            dialog, text="Название на панели:", bg=PANEL, fg=TEXT,
            font=("Segoe UI", 9)
        ).pack(anchor="w", padx=14, pady=(14, 4))

        entry = tk.Entry(
            dialog, bg="#ffffff", fg=TEXT, bd=0, relief="flat",
            insertbackground=TEXT, font=("Segoe UI", 10), width=34,
            highlightthickness=1, highlightbackground=BORDER
        )
        entry.pack(padx=14, ipady=5)
        entry.insert(0, folder["label"])
        entry.select_range(0, "end")
        entry.focus_set()

        def apply(_event=None):

            value = entry.get().strip()

            if value:
                folder["label"] = value
                save_config(self.config)
                self._redraw_panel()
                self._sync_header()

            dialog.destroy()

        entry.bind("<Return>", apply)

        RoundedButton(dialog, "Сохранить", apply, primary=True).pack(pady=12)

        RoundedButton(
            dialog, "Сбросить к имени папки",
            lambda: (
                folder.update(label=Path(folder["path"]).name or folder["path"]),
                save_config(self.config),
                self._redraw_panel(),
                self._sync_header(),
                dialog.destroy()
            ),
            height=26
        ).pack(pady=(0, 12))

    # ---------- обложки ----------

    def _cover_name_for(self, folder_id):
        return f"{folder_id}.png"

    def _store_cover(self, folder_id, source_path):

        name = self._cover_name_for(folder_id)
        data = _make_cover_bytes(source_path)

        entries = _covers_read_all()
        entries[name] = data
        _covers_write_all(entries)

        self._covers_cache[name] = data

    def _delete_cover_file(self, folder_id):
        name = self._cover_name_for(folder_id)

        self._covers_cache.pop(name, None)

        entries = _covers_read_all()
        if name not in entries:
            return

        entries.pop(name, None)

        if entries:
            _covers_write_all(entries)
        else:
            try:
                if COVERS_PATH.is_file():
                    COVERS_PATH.unlink()
            except Exception:
                pass

    def _load_cover_bytes(self, folder_id):

        name = self._cover_name_for(folder_id)

        if name in self._covers_cache:
            return self._covers_cache[name]

        entries = _covers_read_all()

        if name not in entries:
            return None

        self._covers_cache[name] = entries[name]
        return entries[name]

    def _set_icon(self, folder_id):

        folder = next((f for f in self._folders() if f["id"] == folder_id), None)

        if not folder:
            return

        path = filedialog.askopenfilename(
            title="Обложка папки",
            filetypes=[
                ("Изображения", "*.png *.jpg *.jpeg *.webp *.bmp *.gif"),
                ("Все файлы", "*.*")
            ]
        )

        if not path:
            return

        try:
            self._store_cover(folder_id, path)
            folder["icon"] = self._cover_name_for(folder_id)
            save_config(self.config)
            self._redraw_panel()

        except Exception as e:
            messagebox.showerror("Ошибка", f"Не удалось установить обложку:\n{e}")

    def _reset_icon(self, folder_id):

        folder = next((f for f in self._folders() if f["id"] == folder_id), None)

        if not folder:
            return

        self._delete_cover_file(folder_id)
        folder["icon"] = None
        save_config(self.config)
        self._redraw_panel()

    def _open_explorer(self, folder_id):

        folder = next((f for f in self._folders() if f["id"] == folder_id), None)

        if not folder:
            return

        self._open_explorer_path(Path(folder["path"]))

    def _open_explorer_path(self, path):

        path = Path(path)

        if not path.is_dir():
            messagebox.showwarning("Папка недоступна", str(path))
            return

        try:
            if os.name == "nt":
                os.startfile(str(path))
            elif sys.platform == "darwin":
                os.system(f'open "{path}"')
            else:
                os.system(f'xdg-open "{path}"')
        except Exception:
            pass

    # ---------- отрисовка сетки ----------

    def _redraw_panel(self):

        self.canvas.delete("all")
        self._tile_geo = []
        self._photos = {}
        self._drag_ghost = None
        self._drop_highlight = None

        width = max(self.canvas.winfo_width(), 200)
        self._columns = max(1, (width - PAD) // (TILE_W + PAD))

        folders = self._folders()

        if not folders:

            self.canvas.create_text(
                width // 2, 80,
                text="Панель пуста.\nНажмите «Добавить папку» или перетащите папку сюда.",
                fill=MUTED, font=("Segoe UI", 10),
                justify="center", width=320
            )

            self.canvas.configure(scrollregion=(0, 0, width, 200))
            return

        for index, folder in enumerate(folders):

            row, col = divmod(index, self._columns)

            x1 = PAD + col * (TILE_W + PAD)
            y1 = PAD + row * (TILE_H + PAD)
            x2 = x1 + TILE_W
            y2 = y1 + TILE_H

            self._draw_tile(folder, x1, y1, x2, y2)
            self._tile_geo.append((x1, y1, x2, y2, folder["id"]))

        rows = (len(folders) + self._columns - 1) // self._columns
        height = PAD + rows * (TILE_H + PAD) + PAD

        self.canvas.configure(scrollregion=(0, 0, width, height))

    def _draw_tile(self, folder, x1, y1, x2, y2):

        exists = Path(folder["path"]).is_dir()
        selected = folder["id"] in self.selected_ids
        hovered = folder["id"] == self._hover_id

        if selected:
            self._round_rect(x1, y1, x2, y2, 8, fill=TILE_SELECT, outline="")
        elif hovered:
            self._round_rect(x1, y1, x2, y2, 8, fill=TILE_HOVER, outline="")

        slot_x1 = x1 + 4
        slot_y1 = y1 + TILE_INNER_PAD_TOP
        slot_x2 = x2 - 4
        slot_y2 = slot_y1 + ICON_SLOT_H

        slot_cx = (slot_x1 + slot_x2) // 2
        slot_cy = (slot_y1 + slot_y2) // 2

        icon = self._icon_photo(folder)

        if icon:

            photo, iw, ih = icon
            left = slot_cx - iw // 2
            top = slot_cy - ih // 2

            self._round_rect(
                left + 1, top + 3, left + iw + 2, top + ih + 3,
                2, fill="#CCD1E7", outline=""
            )

            self.canvas.create_image(left, top, image=photo, anchor="nw")
            self._photos[folder["id"]] = photo

        else:
            self._folder_glyph(slot_cx, slot_cy, ICON)

        label_baseline = slot_y2 + LABEL_GAP

        label = folder["label"]

        if len(label) > 40:
            label = label[:38] + "…"

        self.canvas.create_text(
            (x1 + x2) // 2, label_baseline, text=label,
            fill=TEXT if exists else DANGER,
            font=("Segoe UI", 8), anchor="n",
            width=TILE_W - 14, justify="center"
        )

        if not exists:
            self.canvas.create_oval(
                x2 - 18, y1 + 6, x2 - 6, y1 + 18,
                fill=DANGER, outline=""
            )
            self.canvas.create_text(
                x2 - 12, y1 + 12, text="!",
                fill="#ffffff", font=("Segoe UI", 8, "bold")
            )

    def _folder_glyph(self, cx, cy, size):

        w = size
        h = int(size * 0.78)
        x1 = cx - w // 2
        y1 = cy - h // 2

        tab = int(w * 0.42)
        tab_h = int(h * 0.18)

        for dx, dy, shade in ((2, 5, "#dedede"), (1, 3, "#ebebeb")):

            self.canvas.create_rectangle(
                x1 + dx, y1 + tab_h + dy, x1 + tab + dx, y1 + dy,
                fill=shade, outline=""
            )
            self._round_rect(
                x1 + dx, y1 + tab_h - 1 + dy, x1 + w + dx, y1 + h + dy,
                5, fill=shade, outline=""
            )

        self.canvas.create_rectangle(
            x1, y1 + tab_h, x1 + tab, y1, fill="#e2bb5c", outline=""
        )
        self._round_rect(
            x1, y1 + tab_h - 1, x1 + w, y1 + h, 5,
            fill="#f0cd76", outline=""
        )
        self._round_rect(
            x1 + 4, y1 + tab_h + 6, x1 + w - 4, y1 + h - 5, 4,
            fill="#f7dc9b", outline=""
        )

    def _round_rect(self, x1, y1, x2, y2, r, **kwargs):

        points = [
            x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
            x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
            x1, y2, x1, y2 - r, x1, y1 + r, x1, y1
        ]

        return self.canvas.create_polygon(points, smooth=True, **kwargs)

    def _icon_photo(self, folder):

        folder_id = folder["id"]

        if not folder.get("icon"):
            return None

        data = self._load_cover_bytes(folder_id)

        if not data:
            return None

        key = (folder_id, id(data), TILE_W, TILE_H)

        cached = self._icon_cache.get(key)
        if cached is not None:
            return cached

        for old_key in [k for k in self._icon_cache if k[0] == folder_id and k != key]:
            self._icon_cache.pop(old_key, None)

        try:
            img = Image.open(io.BytesIO(data)).convert("RGB")

            max_w = TILE_W - 12
            max_h = ICON_SLOT_H - 4

            ratio = min(max_w / img.width, max_h / img.height)
            size = (
                max(1, int(img.width * ratio)),
                max(1, int(img.height * ratio))
            )

            img = img.resize(size, RESAMPLE)
            photo = ImageTk.PhotoImage(img)

            result = (photo, size[0], size[1])
            self._icon_cache[key] = result
            return result

        except Exception:
            return None

    def _clear_drag_visuals(self):

        if self._drag_ghost is not None:
            try:
                self.canvas.delete(self._drag_ghost)
            except Exception:
                pass
            self._drag_ghost = None

        if self._drop_highlight is not None:
            try:
                self.canvas.delete(self._drop_highlight)
            except Exception:
                pass
            self._drop_highlight = None

    def _draw_drop_highlight(self, index):

        if self._drop_highlight is not None:
            try:
                self.canvas.delete(self._drop_highlight)
            except Exception:
                pass
            self._drop_highlight = None

        if index < 0 or index >= len(self._tile_geo):
            return

        x1, y1, x2, y2, _ = self._tile_geo[index]

        self._drop_highlight = self._round_rect(
            x1 - 2, y1 - 2, x2 + 2, y2 + 2, 9,
            fill="#e6eef9", outline=ACCENT, width=2
        )

        self.canvas.tag_lower(self._drop_highlight)

    def _scroll_to_end(self):

        self.canvas.update_idletasks()
        self.canvas.yview_moveto(1.0)

    def _on_configure(self, _event):

        if self._resize_job:
            self.root.after_cancel(self._resize_job)

        self._resize_job = self.root.after(120, self._redraw_panel)

    # ---------- мышь ----------

    def _hit(self, x, y):

        for x1, y1, x2, y2, folder_id in self._tile_geo:
            if x1 <= x <= x2 and y1 <= y <= y2:
                return folder_id

        return None

    def _index_at(self, x, y):

        col = int((x - PAD) // (TILE_W + PAD))
        row = int((y - PAD) // (TILE_H + PAD))

        col = max(0, min(self._columns - 1, col))
        row = max(0, row)

        index = row * self._columns + col

        return max(0, min(index, len(self._folders()) - 1))

    def _on_press(self, event):

        x = self.canvas.canvasx(event.x)
        y = self.canvas.canvasy(event.y)

        folder_id = self._hit(x, y)

        if not folder_id:
            self._drag = None
            return

        index = next(
            (i for i, item in enumerate(self._folders()) if item["id"] == folder_id),
            None
        )

        self._drag = {
            "id": folder_id,
            "index": index,
            "start": (event.x, event.y),
            "moved": False,
            "ctrl": bool(event.state & 0x0004),
            "shift": bool(event.state & 0x0001),
            "ghost": None,
        }

    def _on_motion(self, event):

        if not self._drag:
            return

        if not self._drag["moved"]:

            dx = abs(event.x - self._drag["start"][0])
            dy = abs(event.y - self._drag["start"][1])

            if dx < 6 and dy < 6:
                return

            self._drag["moved"] = True
            self.canvas.configure(cursor="fleur")

            self._clear_drag_visuals()
            src = self._tile_geo[self._drag["index"]]
            x1, y1, x2, y2, _ = src
            self._drag_ghost = self._round_rect(
                x1, y1, x2, y2, 8,
                fill="", outline=ACCENT, width=2, dash=(4, 3)
            )

        height = self.canvas.winfo_height()

        if event.y < 34:
            self.canvas.yview_scroll(-1, "units")
        elif event.y > height - 34:
            self.canvas.yview_scroll(1, "units")

        x = self.canvas.canvasx(event.x)
        y = self.canvas.canvasy(event.y)

        target = self._index_at(x, y)

        if target != self._drag["index"]:

            folders = self._folders()
            folder = folders.pop(self._drag["index"])
            folders.insert(target, folder)

            self._drag["index"] = target
            self._redraw_panel()

            self._draw_drop_highlight(target)

        else:
            self._draw_drop_highlight(target)

    def _on_release(self, event):

        drag = self._drag
        self._drag = None
        self.canvas.configure(cursor="")
        self._clear_drag_visuals()

        if not drag:
            return

        if drag["moved"]:
            self._anchor = drag["index"]
            save_config(self.config)
            return

        folder_id = drag["id"]
        index = drag["index"]

        if drag["ctrl"]:

            if folder_id in self.selected_ids:
                self.selected_ids.discard(folder_id)
                if self.selected_id == folder_id:
                    self.selected_id = next(iter(self.selected_ids), None)
            else:
                self.selected_ids.add(folder_id)
                self.selected_id = folder_id

            self._anchor = index

        elif drag["shift"] and self._anchor is not None:

            start, end = sorted((self._anchor, index))
            self.selected_ids = {
                item["id"] for item in self._folders()[start:end + 1]
            }
            self.selected_id = folder_id

        else:

            self.selected_ids = {folder_id}
            self.selected_id = folder_id
            self._anchor = index

        self.config["last_selected"] = self.selected_id
        save_config(self.config)

        self._sync_series_from_selected()

        self._redraw_panel()
        self._sync_header()

    def _on_hover(self, event):

        if self._drag:
            return

        x = self.canvas.canvasx(event.x)
        y = self.canvas.canvasy(event.y)

        folder_id = self._hit(x, y)

        if folder_id != self._hover_id:
            self._hover_id = folder_id
            self._redraw_panel()

    def _on_wheel(self, event):

        self.canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

    def _on_context(self, event):

        x = self.canvas.canvasx(event.x)
        y = self.canvas.canvasy(event.y)

        folder_id = self._hit(x, y)

        if not folder_id:
            return

        if folder_id not in self.selected_ids:

            self.selected_ids = {folder_id}
            self.selected_id = folder_id
            self.config["last_selected"] = folder_id
            save_config(self.config)

            self._redraw_panel()
            self._sync_header()

        targets = list(self.selected_ids)
        count = len(targets)

        menu = tk.Menu(
            self.root, tearoff=0, bg="#ffffff", fg=TEXT,
            activebackground=ACCENT, activeforeground="#ffffff",
            bd=1, relief="solid"
        )

        menu.add_command(label="Открыть в проводнике", command=lambda: self._open_explorer(folder_id))
        menu.add_separator()
        menu.add_command(label="Поиск", command=lambda: self._run(True, True))
        menu.add_command(label="Индексация", command=lambda: self._run(True, False))
        menu.add_separator()
        menu.add_command(
            label=f"fast preview  ({count})" if count > 1 else "fast preview",
            command=lambda: self._fast_preview(targets)
        )
        menu.add_separator()
        menu.add_command(label="Переименовать", command=lambda: self._rename_folder(folder_id))
        menu.add_command(label="Выбрать обложку", command=lambda: self._set_icon(folder_id))
        menu.add_command(label="Сбросить обложку", command=lambda: self._reset_icon(folder_id))
        menu.add_separator()
        menu.add_command(label="Убрать с панели", command=lambda: self._remove_folder(folder_id))

        menu.tk_popup(event.x_root, event.y_root)

    def _fast_preview(self, folder_ids):

        done = 0
        empty = 0
        failed = 0

        for folder_id in folder_ids:

            folder = next((f for f in self._folders() if f["id"] == folder_id), None)

            if not folder:
                continue

            try:

                candidates = [
                    path for path in Path(folder["path"]).iterdir()
                    if path.is_file() and path.suffix.lower() in EXTENSIONS
                ]

                if not candidates:
                    empty += 1
                    continue

                candidates.sort(key=lambda p: (p.stat().st_mtime, p.name.lower()))
                source = candidates[-1]

                self._store_cover(folder_id, source)
                folder["icon"] = self._cover_name_for(folder_id)
                done += 1

            except Exception:
                failed += 1

        save_config(self.config)
        self._redraw_panel()

        parts = [f"fast preview: обновлено {done}"]

        if empty:
            parts.append(f"без изображений {empty}")

        if failed:
            parts.append(f"ошибок {failed}")

        self.status_label.configure(text=", ".join(parts))

    # ---------- заголовок ----------

    def _sync_header(self):

        self._sync_series_from_selected()

        folder = self._selected_folder()

        if not folder:
            self.title_label.configure(text="Папка не выбрана")
            self.path_label.configure(text="")
            return

        if len(self.selected_ids) > 1:
            self.title_label.configure(
                text=f"Выбрано папок: {len(self.selected_ids)}"
            )
        else:
            self.title_label.configure(text=folder["label"])

        self.path_label.configure(text=folder["path"])

    # ---------- запуск ----------

    def _run(self, do_index, do_search):

        if self.running:
            return

        folder = self._selected_folder()

        if not folder:
            messagebox.showinfo("Папка не выбрана", "Выберите папку на панели.")
            return

        if not Path(folder["path"]).is_dir():
            messagebox.showerror("Папка недоступна", folder["path"])
            return

        if not Path(self.settings["watermark_folder"]).is_dir():
            messagebox.showerror(
                "Нет папки вотермарок",
                f"Папка не найдена:\n{self.settings['watermark_folder']}\n\n"
                f"Проверьте настройки."
            )
            return

        self.running = True

        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

        for button in (self.btn_index, self.btn_search):
            button.set_enabled(False)

        self.btn_stop.set_enabled(True)

        self.progress.configure(value=0, maximum=100)
        self.status_label.configure(text="Запуск...")

        self.log(f"Папка: {folder['path']}", "head")
        self.log(
            f"Порог {self.settings['max_score']:.2f} / "
            f"проверка {self.settings['review_max_score']:.2f} / "
            f"зазор {self.settings['min_margin']:.3f}",
            "dim"
        )

        wm_subset = None
        if do_search:
            wm_subset = self._wm_selected_paths()  # список Path или None

        self.worker = threading.Thread(
            target=self._worker,
            args=(Path(folder["path"]), do_index, do_search, wm_subset),
            daemon=True
        )
        self.worker.start()

    def _stop(self):

        if self.engine:
            self.engine.stop()
            self.status_label.configure(text="Останавливаемся...")

    def _worker(self, folder, do_index, do_search, wm_subset=None):

        engine = Engine(self.settings, self._emit)
        self.engine = engine

        result = {
            "cancelled": False,
            "records": 0,
            "folder": str(folder),
            "did_search": bool(do_search),
            "matches": [],
        }

        try:

            database = engine.load_database(folder)
            result["records"] = len(database)

            if do_index and not engine.cancelled:
                database = engine.update_database(folder, database)
                result["records"] = len(database)

            if do_search and not engine.cancelled:
                engine.log("Индексация завершена. Переход к поиску совпадений...", "head")
                database = engine.find_matches(folder, database, watermarks_subset=wm_subset)
                result["records"] = len(database)

            if not engine.cancelled:
                database = engine.cleanup_database(folder, database)
                result["records"] = len(database)

            result["matches"] = list(engine.last_moved_matches)

        except Exception:
            self._emit("error", traceback.format_exc())

        finally:
            result["cancelled"] = engine.cancelled
            self._emit("done", result)

    def _emit(self, kind, payload):
        self.queue.put((kind, payload))

    # ---------- очередь ----------

    def _pump(self):

        try:
            while True:

                kind, payload = self.queue.get_nowait()

                try:
                    if kind == "log":
                        text, tag = payload
                        self.log(text, tag)

                    elif kind == "progress":
                        self._on_progress(*payload)

                    elif kind == "error":
                        for line in str(payload).rstrip().splitlines():
                            self.log(line, "err")

                    elif kind == "done":
                        self._on_done(payload)

                except Exception:
                    self.log(traceback.format_exc(), "err")

        except queue.Empty:
            pass

        self.root.after(60, self._pump)

    def _on_progress(self, phase, current, total, counters, current_file):

        total = max(total, 1)
        self.progress.configure(maximum=total, value=current)

        percent = current / total * 100

        counters_text = "  ".join(
            f"{name}: {value}" for name, value in counters.items()
        )

        self.status_label.configure(
            text=f"{phase}: {current}/{total} ({percent:.1f}%)  "
                 f"{counters_text}  {current_file}"
        )

    def _on_done(self, result):

        self.running = False
        self.engine = None

        for button in (self.btn_index, self.btn_search):
            button.set_enabled(True)

        self.btn_stop.set_enabled(False)

        if result.get("cancelled"):
            self.status_label.configure(text="Остановлено пользователем")
            self.log("Остановлено пользователем.", "warn")
        else:
            self.status_label.configure(text="Готово")
            self.progress.configure(value=self.progress["maximum"])

        self.log(f"Записей в базе: {result.get('records', 0)}", "dim")

        matches = result.get("matches") or []

        if result.get("did_search") and not result.get("cancelled"):

            try:
                self._wm_apply_results(matches)
            except Exception:
                self.log(traceback.format_exc(), "err")

            if matches:
                try:
                    picks_folder = Path(result.get("folder")) / "zzz. picks"
                    if picks_folder.is_dir():
                        self._open_results_browser(picks_folder)
                except Exception:
                    self.log(traceback.format_exc(), "err")

    def _open_results_browser(self, folder):

        folder = Path(folder)

        if not folder.is_dir():
            messagebox.showwarning("Папка недоступна", str(folder))
            return

        self._last_results_folder = folder

        if self._results_window is not None:
            try:
                if self._results_window.winfo_exists():
                    self._results_window.destroy()
            except Exception:
                pass
            self._results_window = None

        try:
            win = ResultsBrowser(self, folder)
            self._results_window = win
        except Exception:
            self.log(traceback.format_exc(), "err")

    def _show_results_window(self):

        if self._results_window is not None:
            try:
                if self._results_window.winfo_exists():
                    self._results_window.deiconify()
                    self._results_window.lift()
                    self._results_window.focus_set()
                    return
            except Exception:
                pass

        folder = getattr(self, "_last_results_folder", None)

        if folder and Path(folder).is_dir():
            self._open_results_browser(folder)

    def _lift_results_window(self, _event=None):

        if self._results_window is None:
            return

        try:
            if not self._results_window.winfo_exists():
                return
        except Exception:
            return

        try:
            # поднимаем только если окно не свёрнуто
            if self._results_window.state() == "iconic":
                return

            self._results_window.lift()
        except Exception:
            pass
    
    def log(self, text, tag="info"):
        self.log_text.configure(state="normal")
        self.log_text.insert("end", text + "\n", tag)

        lines = int(self.log_text.index("end-1c").split(".")[0])

        if lines > 3000:
            self.log_text.delete("1.0", f"{lines - 3000}.0")

        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    # ---------- настройки ----------

    def _open_settings(self):

        dialog = tk.Toplevel(self.root)
        dialog.title("Настройки")
        dialog.configure(bg=PANEL)
        dialog.transient(self.root)
        dialog.grab_set()
        dialog.resizable(False, False)

        def row(label, key, browse=None):

            tk.Label(
                dialog, text=label, bg=PANEL, fg=TEXT, font=("Segoe UI", 9)
            ).pack(anchor="w", padx=14, pady=(12, 3))

            holder = tk.Frame(dialog, bg=PANEL)
            holder.pack(fill="x", padx=14)

            entry = tk.Entry(
                holder, bg="#ffffff", fg=TEXT, bd=0, relief="flat",
                insertbackground=TEXT, font=("Consolas", 9),
                highlightthickness=1, highlightbackground=BORDER
            )
            entry.pack(side="left", fill="x", expand=True, ipady=4)
            entry.insert(0, str(self.settings[key]))

            if browse:
                RoundedButton(
                    holder, "…", lambda: self._browse_into(entry, browse),
                    height=26, pad=12
                ).pack(side="left", padx=(6, 0))

            return entry

        wm_entry = row("Папка с вотермарками", "watermark_folder", "dir")
        db_entry = row("Файл базы данных", "database_path", "file")

        tk.Label(
            dialog, text="Пороги (дистанция 0.0 – 1.0)", bg=PANEL,
            fg=MUTED, font=("Segoe UI", 8, "bold")
        ).pack(anchor="w", padx=14, pady=(16, 2))

        threshold_holder = tk.Frame(dialog, bg=PANEL)
        threshold_holder.pack(fill="x", padx=14)

        entries = {}

        for key, label in (
            ("max_score", "Совпадение"),
            ("review_max_score", "Проверка"),
            ("min_margin", "Зазор"),
            ("aspect_weight", "Вес пропорций"),
        ):

            cell = tk.Frame(threshold_holder, bg=PANEL)
            cell.pack(side="left", padx=(0, 10))

            tk.Label(
                cell, text=label, bg=PANEL, fg=MUTED, font=("Segoe UI", 8)
            ).pack(anchor="w")

            entry = tk.Entry(
                cell, bg="#ffffff", fg=TEXT, bd=0, relief="flat", width=9,
                insertbackground=TEXT, font=("Consolas", 9),
                highlightthickness=1, highlightbackground=BORDER
            )
            entry.pack(ipady=4)
            entry.insert(0, str(self.settings[key]))
            entries[key] = entry

        def apply():

            wm = wm_entry.get().strip()
            db = db_entry.get().strip()

            if not wm or not db:
                messagebox.showwarning("Настройки", "Пути не должны быть пустыми.", parent=dialog)
                return

            try:
                values = {
                    key: float(entry.get().replace(",", "."))
                    for key, entry in entries.items()
                }
            except ValueError:
                messagebox.showwarning("Настройки", "Пороги должны быть числами.", parent=dialog)
                return

            old_wm = self.settings.get("watermark_folder")

            self.settings["watermark_folder"] = wm
            self.settings["database_path"] = db
            self.settings.update(values)

            save_config(self.settings)
            dialog.destroy()

            if old_wm != wm:
                self._refresh_watermark_panel()

        RoundedButton(dialog, "Сохранить", apply, primary=True).pack(pady=16)

        dialog.update_idletasks()
        dialog.geometry(
            f"+{self.root.winfo_rootx() + 160}+{self.root.winfo_rooty() + 110}"
        )

    def _browse_into(self, entry, kind):

        if kind == "dir":
            path = filedialog.askdirectory(title="Выбор папки")
        else:
            path = filedialog.asksaveasfilename(
                title="Файл базы", defaultextension=".csv",
                filetypes=[("CSV", "*.csv"), ("Все файлы", "*.*")]
            )

        if path:
            entry.delete(0, "end")
            entry.insert(0, path)

    # ---------- закрытие ----------

    def _on_close(self):

        if self.running:

            if not messagebox.askokcancel(
                "Выход", "Поиск ещё идёт. Остановить и выйти?"
            ):
                return

            if self.engine:
                self.engine.stop()

        self.config["last_selected"] = self.selected_id
        save_config(self.config)
        self.root.destroy()