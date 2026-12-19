import io
import os
import shutil
import zipfile

from PIL import Image, ImageOps

from .paths import COVERS_PATH, LEGACY_ICONS_DIR

COVER_MAX_SIDE = 160
COVER_FORMAT = "PNG"
RESAMPLE = getattr(Image, "Resampling", Image).LANCZOS


def _covers_read_all():

    if not COVERS_PATH.is_file():
        return {}

    result = {}

    try:
        with zipfile.ZipFile(COVERS_PATH, "r", zipfile.ZIP_DEFLATED) as zf:
            for name in zf.namelist():
                try:
                    result[name] = zf.read(name)
                except Exception:
                    continue
    except Exception:
        pass

    return result


def _covers_write_all(entries):

    temp = COVERS_PATH.with_suffix(".tmp.zip")

    with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)

    os.replace(temp, COVERS_PATH)


def _make_cover_bytes(source_path):

    with Image.open(source_path) as img:

        img = ImageOps.exif_transpose(img)

        if img.mode in ("RGBA", "LA") or "transparency" in img.info:
            img = img.convert("RGBA")
            bg = Image.new("RGBA", img.size, (255, 255, 255, 255))
            img = Image.alpha_composite(bg, img)

        img = img.convert("RGB")

        w, h = img.size
        longest = max(w, h)

        if longest > COVER_MAX_SIDE:
            ratio = COVER_MAX_SIDE / longest
            new_size = (
                max(1, int(w * ratio)),
                max(1, int(h * ratio))
            )
            img = img.resize(new_size, RESAMPLE)

        buf = io.BytesIO()
        img.save(buf, format=COVER_FORMAT, optimize=True)
        return buf.getvalue()


def _migrate_legacy_icons():

    if not LEGACY_ICONS_DIR.is_dir():
        return

    entries = _covers_read_all()
    migrated = 0
    failed = 0

    for path in LEGACY_ICONS_DIR.iterdir():

        if not path.is_file():
            continue

        try:
            data = _make_cover_bytes(path)
            entries[path.stem + "." + COVER_FORMAT.lower()] = data
            migrated += 1
        except Exception:
            failed += 1

    if entries:
        _covers_write_all(entries)

    try:
        shutil.rmtree(LEGACY_ICONS_DIR)
    except Exception:
        pass

    if migrated or failed:
        print(f"[covers] миграция gui_icons -> _covers.zip: "
              f"перенесено {migrated}, ошибок {failed}")