import os
import re
import sys
import traceback
from pathlib import Path

import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk, messagebox

from PIL import Image, ImageOps, ImageTk

from .theme import (
    BG, PANEL, BORDER, TEXT, MUTED, ACCENT, ACCENT_HOVER, WM_SELECT_COLOR,
)
from .buttons import RoundedButton
from .engine import EXTENSIONS, RESAMPLE
from .config import save_config


class ResultsBrowser(tk.Toplevel):

    THUMB = 120
    THUMB_GAP = 8

    def __init__(self, app, root_folder):

        super().__init__(app.root)
        self.app = app
        self.root_folder = Path(root_folder)

        # папка панели, к которой привязан донор (может быть None)
        self._panel_folder = app._selected_folder()

        self.title(f"Aevum — результаты: {self.root_folder.name}")
        self.geometry("1200x760")
        self.minsize(900, 600)
        self.configure(bg=BG)

        # иконка окна — та же, что у основного
        try:
            if getattr(app.root, "_app_icon_photo", None) is not None:
                self.iconphoto(True, app.root._app_icon_photo)
        except Exception:
            pass

        self._current_folder = self.root_folder
        self._files = []
        self._selected = set()
        self._rects = []
        self._thumbs = []
        self._cache = {}
        self._drag_start = None
        self._drag_mode = None
        self._drag_moved = False
        self._drag_base = set()
        self._marquee_id = None

        self._build_ui()
        self._refresh_tree()
        self._load_folder(self.root_folder)

        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_ui(self):

        # --- верхняя панель ---
        top = tk.Frame(self, bg=PANEL)
        top.pack(fill="x", padx=0, pady=0)

        self._path_label = tk.Label(
            top, text=str(self.root_folder), bg=PANEL, fg=TEXT,
            font=("Segoe UI", 9, "bold"), anchor="w"
        )
        self._path_label.pack(side="left", padx=(12, 8), pady=10)

        self._rename_btn = RoundedButton(
            top, "Переименовать выделенные", self._rename_selected,
            primary=True, height=28, pad=14
        )
        self._rename_btn.pack(side="right", padx=(8, 12), pady=8)

        self._series_label = tk.Label(
            top, text="", bg=PANEL, fg=MUTED,
            font=("Segoe UI", 8), anchor="e"
        )
        self._series_label.pack(side="right", padx=(0, 8), pady=10)

        tk.Frame(self, bg=BORDER, height=1).pack(fill="x")

        # --- основная область ---
        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True, padx=8, pady=8)
        body.columnconfigure(0, weight=0)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        # --- дерево папок ---
        tree_wrap = tk.Frame(body, bg=BG, width=260)
        tree_wrap.grid(row=0, column=0, sticky="nsw", padx=(0, 6))
        tree_wrap.grid_propagate(False)
        tree_wrap.rowconfigure(0, weight=1)
        tree_wrap.columnconfigure(0, weight=1)

        self._tree = ttk.Treeview(
            tree_wrap, show="tree", selectmode="browse"
        )
        self._tree.grid(row=0, column=0, sticky="nsew")

        tree_scroll = ttk.Scrollbar(
            tree_wrap, orient="vertical", command=self._tree.yview,
            style="Vertical.TScrollbar"
        )
        tree_scroll.grid(row=0, column=1, sticky="ns")
        self._tree.configure(yscrollcommand=tree_scroll.set)

        self._tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self._tree.bind("<Button-3>", self._on_tree_context)

        # --- сетка превью ---
        grid_wrap = tk.Frame(body, bg=BG)
        grid_wrap.grid(row=0, column=1, sticky="nsew")
        grid_wrap.rowconfigure(0, weight=1)
        grid_wrap.columnconfigure(0, weight=1)

        self._canvas = tk.Canvas(
            grid_wrap, bg="#ffffff", highlightthickness=1,
            highlightbackground=BORDER
        )
        self._canvas.grid(row=0, column=0, sticky="nsew")

        canvas_scroll = ttk.Scrollbar(
            grid_wrap, orient="vertical", command=self._canvas.yview,
            style="Vertical.TScrollbar"
        )
        canvas_scroll.grid(row=0, column=1, sticky="ns")
        self._canvas.configure(yscrollcommand=canvas_scroll.set)

        self._canvas.bind("<ButtonPress-1>", self._on_press)
        self._canvas.bind("<B1-Motion>", self._on_motion)
        self._canvas.bind("<ButtonRelease-1>", self._on_release)
        self._canvas.bind("<Button-3>", self._on_canvas_context)
        self._canvas.bind("<Double-Button-1>", self._on_double_click)
        self._canvas.bind("<Configure>", lambda e: self._draw_grid())
        self._canvas.bind("<MouseWheel>", self._on_wheel)

        # --- нижняя панель ---
        bottom = tk.Frame(self, bg=PANEL)
        bottom.pack(fill="x", side="bottom")

        self._status = tk.Label(
            bottom, text="", bg=PANEL, fg=MUTED,
            font=("Segoe UI", 8), anchor="w"
        )
        self._status.pack(side="left", padx=(12, 0), pady=6)

        self._update_series_label()

    def _refresh_tree(self):

        for item in self._tree.get_children():
            self._tree.delete(item)

        root_id = self._tree.insert(
            "", "end",
            text=self.root_folder.name or str(self.root_folder),
            open=True,
            tags=("root",)
        )
        self._tree.item(root_id, values=(str(self.root_folder),))
        self._tree_map = {root_id: self.root_folder}

        self._fill_tree(root_id, self.root_folder)
        self._highlight_series_folder()

    def _fill_tree(self, parent_id, path):

        try:
            subdirs = sorted(
                [p for p in path.iterdir() if p.is_dir()],
                key=lambda p: p.name.lower()
            )
        except Exception:
            return

        for sub in subdirs:
            node_id = self._tree.insert(
                parent_id, "end",
                text=sub.name,
                open=False,
                values=(str(sub),)
            )
            self._tree_map[node_id] = sub
            self._fill_tree(node_id, sub)

    def _highlight_series_folder(self):

        for item_id, path in getattr(self, "_tree_map", {}).items():
            try:
                self._tree.item(item_id, tags=())
            except Exception:
                pass

        sf = Path(self.app._series_folder) if self.app._series_folder else None

        if sf is None:
            return

        for item_id, path in self._tree_map.items():
            if path == sf:
                try:
                    self._tree.item(item_id, tags=("series",))
                except Exception:
                    pass
                self._tree.see(item_id)
                break

        try:
            self._tree.tag_configure("series", background="#e8f4ec")
        except Exception:
            pass

    def _on_tree_select(self, _event=None):

        sel = self._tree.selection()

        if not sel:
            return

        item_id = sel[0]
        path = self._tree_map.get(item_id)

        if path is None:
            return

        self._load_folder(path)

    def _on_tree_context(self, event):

        item_id = self._tree.identify_row(event.y)

        if not item_id:
            return

        path = self._tree_map.get(item_id)

        if path is None:
            return

        menu = tk.Menu(
            self, tearoff=0, bg="#ffffff", fg=TEXT,
            activebackground=ACCENT, activeforeground="#ffffff",
            bd=1, relief="solid"
        )

        menu.add_command(
            label="📂 Открыть папку",
            command=lambda: self._load_folder(path)
        )
        menu.add_separator()
        menu.add_command(
            label="👁 Считать нумерацию",
            command=lambda: self._set_series_folder(path)
        )
        menu.add_command(
            label="📂 Открыть в проводнике",
            command=lambda: self.app._open_explorer_path(path)
        )

        menu.tk_popup(event.x_root, event.y_root)

    # ---------- нумерация ----------

    def _set_series_folder(self, folder):

        folder = Path(folder)

        if not folder.is_dir():
            messagebox.showwarning("Папка недоступна", str(folder), parent=self)
            return

        pattern = re.compile(r"^(.*?)\s*\((\d+)\)\.(?:png|jpg|jpeg|webp)$", re.IGNORECASE)

        max_n = 0
        series_name = ""

        try:
            for p in folder.iterdir():
                if not p.is_file():
                    continue
                m = pattern.match(p.name)
                if not m:
                    continue
                name, num = m.group(1).strip(), int(m.group(2))
                if num > max_n:
                    max_n = num
                    series_name = name
        except Exception as e:
            messagebox.showerror("Ошибка", f"Не удалось прочитать папку:\n{e}", parent=self)
            return

        if max_n == 0:
            messagebox.showinfo(
                "Нет файлов",
                "В этой папке не найдено файлов вида «имя (N).png».",
                parent=self
            )
            return

        panel_folder = self._panel_folder

        if panel_folder is None:
            messagebox.showwarning(
                "Папка панели не выбрана",
                "Откройте окно результатов из папки на панели — "
                "донор привязывается к ней.",
                parent=self
            )
            return

        _, _, prev_last = self.app._series_for_folder(panel_folder)

        new_last = max(max_n, prev_last)

        panel_folder["series_folder"] = str(folder)
        panel_folder["series_name"] = series_name
        panel_folder["series_last_number"] = new_last

        if self.app._selected_folder() is panel_folder:
            self.app._series_folder = str(folder)
            self.app._series_name = series_name
            self.app._series_last_number = new_last

        try:
            save_config(self.app.config)
        except Exception:
            pass

        self.app._redraw_panel()

        self._highlight_series_folder()
        self._update_series_label()

        messagebox.showinfo(
            "Готово",
            f"Источник нумерации выбран.\n\n"
            f"Префикс: «{series_name}»\n"
            f"Следующий номер: {self.app._series_last_number + 1}",
            parent=self
        )

    def _update_series_label(self):

        folder = self._panel_folder

        if not folder:
            self._series_label.configure(text="Папка панели не выбрана")
            return

        sf, name, remembered = self.app._series_for_folder(folder)

        if not sf:
            self._series_label.configure(text="Донор нумерации не выбран")
            return

        try:
            donor_max = self._compute_max_n(Path(sf))
            next_num = max(donor_max, remembered) + 1
            self._series_label.configure(
                text=f"Донор: {name} • след. № {next_num}"
            )
        except Exception:
            self._series_label.configure(text=f"Донор: {name}")

    def _compute_max_n(self, folder):

        pattern = re.compile(r"^(.*?)\s*\((\d+)\)\.(?:png|jpg|jpeg|webp)$", re.IGNORECASE)
        max_n = 0

        try:
            for p in folder.iterdir():
                if not p.is_file():
                    continue
                m = pattern.match(p.name)
                if m:
                    n = int(m.group(2))
                    if n > max_n:
                        max_n = n
        except Exception:
            return 0

        return max_n

    def _rename_selected(self):

        if not self._selected:
            messagebox.showinfo(
                "Переименование",
                "Не выбрано ни одного файла.\nКликните по файлам (можно с резинкой) для выбора.",
                parent=self
            )
            return

        panel_folder = self._panel_folder

        if panel_folder is None:
            messagebox.showwarning(
                "Папка панели не выбрана",
                "Откройте окно результатов из папки на панели — "
                "донор привязывается к ней.",
                parent=self
            )
            return

        sf, series_name, remembered = self.app._series_for_folder(panel_folder)

        if not sf or not Path(sf).is_dir():
            messagebox.showwarning(
                "Не выбрана папка-донор",
                "Сначала выберите папку-донор: ПКМ по папке в дереве слева → 👁 Считать нумерацию.",
                parent=self
            )
            return

        base_folder = Path(sf)
        donor_max = self._compute_max_n(base_folder)
        max_n = max(donor_max, remembered)

        if max_n == 0:
            messagebox.showwarning(
                "Папка-донор пуста",
                f"В папке {base_folder} не найдено файлов вида «имя (N).png».\n"
                f"ПКМ по папке → 👁 чтобы выбрать заново.",
                parent=self
            )
            return

        series_name = series_name or "file"
        next_num = max_n + 1

        files = [
            self._files[i] for i in sorted(self._selected)
            if 0 <= i < len(self._files)
        ]

        if not files:
            return

        preview_names = "\n".join(
            f"{p.name} → {series_name} ({next_num + i}).png"
            for i, p in enumerate(files[:5])
        )
        if len(files) > 5:
            preview_names += f"\n… и ещё {len(files) - 5}"

        if not messagebox.askokcancel(
            "Переименовать?",
            f"Будет переименовано {len(files)} файл(ов):\n\n{preview_names}",
            parent=self
        ):
            return

        renamed = 0
        failed = 0

        for i, src in enumerate(files):
            try:
                suffix = src.suffix or ".png"
                new_name = f"{series_name} ({next_num + i}){suffix}"
                dst = src.parent / new_name

                counter = 0
                while dst.exists() and counter < 1000:
                    counter += 1
                    new_name = f"{series_name} ({next_num + i + counter}){suffix}"
                    dst = src.parent / new_name

                src.rename(dst)
                renamed += 1
            except Exception as e:
                failed += 1
                self.app.log(f"Не удалось переименовать {src.name}: {e}", "err")

        self._selected.clear()
        self._load_folder(self._current_folder)

        # запоминаем последний выданный номер — в папку панели
        if renamed > 0:
            last_issued = next_num + renamed - 1
            prev = panel_folder.get("series_last_number", 0) or 0
            panel_folder["series_last_number"] = max(prev, last_issued)

            if self.app._selected_folder() is panel_folder:
                self.app._series_last_number = panel_folder["series_last_number"]

            try:
                save_config(self.app.config)
            except Exception:
                pass

            self.app._redraw_panel()

        self._update_series_label()

        messagebox.showinfo(
            "Готово",
            f"Переименовано: {renamed}"
            + (f"\nОшибок: {failed}" if failed else ""),
            parent=self
        )

    # ---------- загрузка папки в сетку ----------

    def _load_folder(self, folder):

        folder = Path(folder)
        self._current_folder = folder
        self._selected = set()
        self._thumbs = []
        self._rects = []
        # кэш превью НЕ сбрасываем — ключуется полным путём,
        # так что превью разных папок не конфликтуют

        self._path_label.configure(text=str(folder))

        try:
            files = [
                p for p in folder.iterdir()
                if p.is_file() and p.suffix.lower() in EXTENSIONS
            ]
        except Exception:
            files = []

        files.sort(key=lambda p: p.name.lower())
        self._files = files

        self._draw_grid()

        self._status.configure(
            text=f"Файлов: {len(files)} • Выбрано: 0"
        )
    # ---------- сетка превью ----------

    def _thumb_for(self, path):

        key = str(path)

        try:
            mtime = path.stat().st_mtime_ns
        except OSError:
            return None

        cached = self._cache.get(key)

        if cached is not None and cached[0] == mtime:
            return cached[1], cached[2], cached[3]

        try:
            with Image.open(path) as img:
                img = ImageOps.exif_transpose(img)
                if img.mode not in ("RGB", "RGBA"):
                    img = img.convert("RGB")
                img.thumbnail((self.THUMB, self.THUMB), RESAMPLE)
                photo = ImageTk.PhotoImage(img)
                w, h = img.size
        except Exception:
            return None

        self._cache[key] = (mtime, photo, w, h)
        return photo, w, h

    def _draw_grid(self):

        canvas = self._canvas
        canvas.delete("all")
        self._rects = []
        self._thumbs = []

        width = max(canvas.winfo_width(), 200)
        gap = self.THUMB_GAP

        if not self._files:
            canvas.create_text(
                width // 2, 60,
                text="В этой папке нет изображений",
                fill=MUTED, font=("Segoe UI", 9), justify="center"
            )
            canvas.configure(scrollregion=(0, 0, width, 120))
            return

        cell = self.THUMB + gap
        cols = max(1, (width - gap) // cell)

        y = gap

        for row_start in range(0, len(self._files), cols):

            row_files = self._files[row_start:row_start + cols]

            for i, path in enumerate(row_files):

                index = row_start + i
                col = i % cols

                x = gap + col * cell
                entry = self._thumb_for(path)

                if entry is None:
                    canvas.create_rectangle(
                        x, y, x + self.THUMB, y + self.THUMB,
                        fill="#f5f5f5", outline=BORDER
                    )
                    canvas.create_text(
                        x + self.THUMB // 2, y + self.THUMB // 2,
                        text="?", fill=MUTED, font=("Segoe UI", 12, "bold")
                    )
                    self._rects.append(
                        (x, y, x + self.THUMB, y + self.THUMB, path, index)
                    )
                    continue

                photo, w, h = entry

                px = x + (self.THUMB - w) // 2
                py = y + (self.THUMB - h) // 2

                selected = index in self._selected

                if selected:
                    canvas.create_rectangle(
                        x - 2, y - 2, x + self.THUMB + 2, y + self.THUMB + 2,
                        fill=WM_SELECT_COLOR, outline=WM_SELECT_COLOR, width=2
                    )

                canvas.create_image(px, py, image=photo, anchor="nw")
                self._thumbs.append(photo)

                canvas.create_text(
                    x + self.THUMB // 2, y + self.THUMB + 4,
                    text=path.name[:40], fill=TEXT if selected else MUTED,
                    font=("Segoe UI", 8), anchor="n",
                    width=self.THUMB + 4, justify="center"
                )

                self._rects.append(
                    (x, y, x + self.THUMB, y + self.THUMB, path, index)
                )

            y += self.THUMB + 22 + gap

        height = max(y, canvas.winfo_height())
        canvas.configure(scrollregion=(0, 0, width, height))

    def _redraw_selection_only(self):

        canvas = self._canvas

        # удаляем старые подсветки
        canvas.delete("sel")

        for (x1, y1, x2, y2, path, index) in self._rects:

            if index not in self._selected:
                continue

            canvas.create_rectangle(
                x1 - 2, y1 - 2, x2 + 2, y2 + 2,
                fill=WM_SELECT_COLOR, outline=WM_SELECT_COLOR, width=2,
                tags=("sel",)
            )

        # подсветка должна быть ПОД картинками
        try:
            canvas.tag_lower("sel")
        except Exception:
            pass

    # ---------- выбор ----------

    def _index_at(self, cx, cy):

        for (x1, y1, x2, y2, path, index) in self._rects:
            if x1 - 2 <= cx <= x2 + 2 and y1 - 2 <= cy <= y2 + 2:
                return index

        return None

    def _on_press(self, event):

        cx = self._canvas.canvasx(event.x)
        cy = self._canvas.canvasy(event.y)

        index = self._index_at(cx, cy)

        self._drag_start = (cx, cy)
        self._drag_moved = False
        self._drag_base = set(self._selected)

        if index is None:
            self._drag_mode = "clear"
        else:
            self._drag_mode = "remove" if index in self._selected else "add"

    def _on_motion(self, event):

        if self._drag_start is None:
            return

        cx = self._canvas.canvasx(event.x)
        cy = self._canvas.canvasy(event.y)

        sx, sy = self._drag_start

        if not self._drag_moved:
            if abs(cx - sx) < 6 and abs(cy - sy) < 6:
                return
            self._drag_moved = True

        if self._marquee_id is not None:
            try:
                self._canvas.delete(self._marquee_id)
            except Exception:
                pass
            self._marquee_id = None

        x1, x2 = sorted((sx, cx))
        y1, y2 = sorted((sy, cy))

        self._marquee_id = self._canvas.create_rectangle(
            x1, y1, x2, y2,
            outline=ACCENT, width=1, dash=(3, 2)
        )

        base = self._drag_base
        mode = self._drag_mode

        new_selected = set(base)

        for (rx1, ry1, rx2, ry2, path, index) in self._rects:

            if x1 < rx2 and x2 > rx1 and y1 < ry2 and y2 > ry1:
                if mode == "remove":
                    new_selected.discard(index)
                else:
                    new_selected.add(index)

        self._selected = new_selected

        # вместо полной перерисовки — только подсветка
        self._redraw_selection_only()

        self._marquee_id = self._canvas.create_rectangle(
            x1, y1, x2, y2,
            outline=ACCENT, width=1, dash=(3, 2)
        )

    def _on_release(self, event):

        started = self._drag_start is not None
        moved = self._drag_moved

        if self._marquee_id is not None:
            try:
                self._canvas.delete(self._marquee_id)
            except Exception:
                pass
            self._marquee_id = None

        self._drag_start = None
        self._drag_mode = None
        self._drag_moved = False
        self._drag_base = set()

        if not started:
            return

        if moved:
            self._draw_grid()
            self._update_status()
            return

        cx = self._canvas.canvasx(event.x)
        cy = self._canvas.canvasy(event.y)
        index = self._index_at(cx, cy)

        if index is None:
            if self._selected:
                self._selected.clear()
                self._draw_grid()
                self._update_status()
            return

        if index in self._selected:
            self._selected.discard(index)
        else:
            self._selected.add(index)

        self._draw_grid()
        self._update_status()

    def _update_status(self):

        self._status.configure(
            text=f"Файлов: {len(self._files)} • Выбрано: {len(self._selected)}"
        )

    def _on_double_click(self, event):

        cx = self._canvas.canvasx(event.x)
        cy = self._canvas.canvasy(event.y)
        index = self._index_at(cx, cy)

        if index is None:
            return

        path = self._files[index]

        try:
            if os.name == "nt":
                os.startfile(str(path))
            elif sys.platform == "darwin":
                os.system(f'open "{path}"')
            else:
                os.system(f'xdg-open "{path}"')
        except Exception:
            pass

    def _on_canvas_context(self, event):

        cx = self._canvas.canvasx(event.x)
        cy = self._canvas.canvasy(event.y)
        index = self._index_at(cx, cy)

        if index is None:
            return

        if index not in self._selected:
            self._selected = {index}
            self._draw_grid()

        count = len(self._selected)

        menu = tk.Menu(
            self, tearoff=0, bg="#ffffff", fg=TEXT,
            activebackground=ACCENT, activeforeground="#ffffff",
            bd=1, relief="solid"
        )

        menu.add_command(
            label=f"Переименовать выделенные ({count})" if count > 1 else "Переименовать",
            command=self._rename_selected
        )
        menu.add_command(
            label="Снять выделение",
            command=self._clear_selection
        )
        menu.add_separator()
        menu.add_command(
            label="Открыть в проводнике",
            command=lambda: self.app._open_explorer_path(self._files[index].parent)
        )
        menu.add_command(
            label="Открыть файл",
            command=lambda: self._open_file(self._files[index])
        )

        menu.tk_popup(event.x_root, event.y_root)

    def _open_file(self, path):

        try:
            if os.name == "nt":
                os.startfile(str(path))
            elif sys.platform == "darwin":
                os.system(f'open "{path}"')
            else:
                os.system(f'xdg-open "{path}"')
        except Exception:
            pass

    def _clear_selection(self):

        self._selected.clear()
        self._draw_grid()
        self._update_status()

    def _on_wheel(self, event):

        self._canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

    def _on_close(self):

        try:
            self.app._results_window = None
        except Exception:
            pass
        self.destroy()