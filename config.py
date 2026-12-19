import os
import json

from .paths import APP_DIR, CONFIG_PATH
from .theme import WM_THUMB_MIN, WM_THUMB_MAX


DEFAULT_CONFIG = {
    "watermark_folder": r"F:\neuro_anise\~ characters ~\vk adopts\~ 1. themed\zzz. wms",
    "database_path": str(APP_DIR / "deep_search_list.csv"),
    "max_score": 0.22,
    "review_max_score": 0.25,
    "min_margin": 0.025,
    "aspect_weight": 0.08,
    "folders": [],
    "last_selected": None,
    "wm_thumb_size": 54,
    "series_number_folder": "",
    "series_name": "",
    "series_last_number": 0,
}


def load_config():

    config = json.loads(json.dumps(DEFAULT_CONFIG))

    if CONFIG_PATH.is_file():
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as file:
                stored = json.load(file)
            if isinstance(stored, dict):
                config.update(stored)
        except Exception:
            pass

    if not isinstance(config.get("folders"), list):
        config["folders"] = []

    try:
        config["wm_thumb_size"] = int(config.get("wm_thumb_size", 54))
    except (TypeError, ValueError):
        config["wm_thumb_size"] = 54

    config["wm_thumb_size"] = max(
        WM_THUMB_MIN, min(WM_THUMB_MAX, config["wm_thumb_size"])
    )

    return config


def save_config(config):

    temp = CONFIG_PATH.with_suffix(".tmp")

    with open(temp, "w", encoding="utf-8") as file:
        json.dump(config, file, ensure_ascii=False, indent=2)

    os.replace(temp, CONFIG_PATH)