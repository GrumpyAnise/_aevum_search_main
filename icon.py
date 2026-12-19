import sys
from pathlib import Path


def _apply_window_icon(root):
    """Ставит иконку окна Tkinter из app.png рядом с программой."""

    candidates = []

    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / "app.png")

        exe_dir = Path(sys.executable).resolve().parent
        candidates.append(exe_dir / "app.png")
    else:
        # файл лежит в aevum/icon.py → app.png лежит уровнем выше
        candidates.append(Path(__file__).resolve().parent.parent / "app.png")

    icon_path = next((p for p in candidates if p.is_file()), None)

    if not icon_path:
        return

    try:
        from PIL import Image, ImageTk
        img = Image.open(icon_path)
        if img.mode not in ("RGB", "RGBA"):
            img = img.convert("RGBA")
        root._app_icon_photo = ImageTk.PhotoImage(img)
        root.iconphoto(True, root._app_icon_photo)
    except Exception:
        pass