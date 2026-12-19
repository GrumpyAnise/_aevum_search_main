import tkinter as tk
import tkinter.font as tkfont

from .theme import (
    ACCENT, ACCENT_HOVER, BORDER, TEXT,
    BTN_BG, BTN_HOVER, BTN_PRESS,
)


class RoundedButton(tk.Canvas):

    def __init__(self, parent, text, command=None, primary=False,
                 font=("Segoe UI", 9), height=30, pad=22):

        self.parent_bg = parent.cget("bg")
        self.text = text
        self.command = command
        self.primary = primary
        self.font = font
        self.radius = 7
        self.enabled = True
        self.hover = False
        self.pressed = False

        measure = tkfont.Font(font=font)
        width = measure.measure(text) + pad

        super().__init__(
            parent, width=width, height=height,
            bg=self.parent_bg, highlightthickness=0, bd=0,
            cursor="hand2"
        )

        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<ButtonRelease-1>", self._release)

        self._draw()

    def _colors(self):

        if not self.enabled:
            return ("#f0f0f0", "#a8a8a8", BORDER)

        if self.primary:
            if self.pressed:
                return ("#3f6ea8", "#ffffff", "#3f6ea8")
            if self.hover:
                return (ACCENT_HOVER, "#ffffff", ACCENT_HOVER)
            return (ACCENT, "#ffffff", ACCENT)

        if self.pressed:
            return (BTN_PRESS, TEXT, "#c4c4c4")
        if self.hover:
            return (BTN_HOVER, TEXT, "#c9c9c9")
        return (BTN_BG, TEXT, BORDER)

    def _draw(self):

        self.delete("all")

        fill, fg, outline = self._colors()
        w = int(self["width"])
        h = int(self["height"])
        r = self.radius

        points = [
            r, 1, w - r, 1, w - 1, 1, w - 1, r,
            w - 1, h - r, w - 1, h - 1, w - r, h - 1, r, h - 1,
            1, h - 1, 1, h - r, 1, r, 1, 1
        ]

        self.create_polygon(points, smooth=True, fill=fill, outline=outline)

        self.create_text(
            w // 2, h // 2, text=self.text, fill=fg, font=self.font
        )

    def set_enabled(self, value):

        self.enabled = bool(value)
        self.configure(cursor="hand2" if value else "arrow")
        self._draw()

    def _enter(self, _event):
        self.hover = True
        self._draw()

    def _leave(self, _event):
        self.hover = False
        self.pressed = False
        self._draw()

    def _press(self, _event):
        if not self.enabled:
            return
        self.pressed = True
        self._draw()

    def _release(self, _event):

        was_pressed = self.pressed
        self.pressed = False
        self._draw()

        if was_pressed and self.enabled and self.command:
            self.command()