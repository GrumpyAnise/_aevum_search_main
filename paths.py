import sys
from pathlib import Path


if getattr(sys, "frozen", False):
    APP_DIR = Path(sys.executable).resolve().parent
else:
    APP_DIR = Path(__file__).resolve().parent.parent

CONFIG_PATH = APP_DIR / "deep_search_gui.json"
COVERS_PATH = APP_DIR / "_covers.zip"
LEGACY_ICONS_DIR = APP_DIR / "gui_icons"