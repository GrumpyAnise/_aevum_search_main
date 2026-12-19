import os
import csv
import time
import shutil
from pathlib import Path

from PIL import Image, ImageOps
import imagehash


EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
CSV_FIELDS = ["filename", "folder", "width", "height", "hash_left"]

RESAMPLE = getattr(Image, "Resampling", Image).LANCZOS


def _fmt_time(seconds):

    seconds = int(max(0, seconds))
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)

    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"

    return f"{minutes:02d}:{seconds:02d}"


def prepare_image(path):

    with Image.open(path) as source:

        img = ImageOps.exif_transpose(source)
        width, height = img.size

        if img.mode in ("RGBA", "LA") or "transparency" in img.info:

            img = img.convert("RGBA")
            background = Image.new("RGBA", img.size, (255, 255, 255, 255))
            img = Image.alpha_composite(background, img)

        img = img.convert("RGB")
        img.thumbnail((512, 512), RESAMPLE)

        return img.copy(), width, height


def left_half(img):

    width, height = img.size
    return img.crop((0, 0, max(1, width // 2), height))


def calculate_hash(img):

    return str(imagehash.phash(left_half(img)))


def normalize_path(path):

    return os.path.normcase(os.path.abspath(str(path)))


class Engine:

    def __init__(self, settings, emit):

        self.wm_folder = Path(settings["watermark_folder"])
        self.db_path = Path(settings["database_path"])

        self.max_score = float(settings["max_score"])
        self.review_max_score = float(settings["review_max_score"])
        self.min_margin = float(settings["min_margin"])
        self.aspect_weight = float(settings["aspect_weight"])

        self.emit = emit
        self.cancelled = False
        self.last_summary = {}
        self.last_moved_matches = []

    def log(self, text, tag="info"):
        self.emit("log", (text, tag))

    def prog(self, phase, current, total, counters, current_file=""):
        self.emit("progress", (phase, current, total, dict(counters), current_file))

    def stop(self):
        self.cancelled = True

    # ---------- база ----------

    def load_database(self, source_folder):

        database = []

        if not self.db_path.exists():
            self.log("Существующая база не найдена. Создаём новую.", "dim")
            return database

        with open(self.db_path, "r", newline="", encoding="utf-8-sig") as file:

            reader = csv.DictReader(file)
            fieldnames = reader.fieldnames or []

            if "hash_left" not in fieldnames:
                self.log(
                    f"База старого формата ({len(fieldnames)} колонок). "
                    f"Пересчёт левых хэшей...",
                    "warn"
                )

            if "folder" not in fieldnames:
                self.log(
                    "В базе нет колонки folder — она будет добавлена "
                    "и заполнена автоматически при следующем сохранении.",
                    "dim"
                )

            rows = list(reader)

        total = len(rows)
        migrated = 0
        failed = 0
        counters = {"готово": 0, "без хэша": 0}

        for index, row in enumerate(rows, 1):

            if self.cancelled:
                break

            try:

                stored_path = Path(row["filename"])

                if not stored_path.is_absolute():
                    stored_path = source_folder / stored_path

                full_path = normalize_path(stored_path)

                hash_left = (row.get("hash_left") or "").strip()

                if not hash_left and Path(full_path).is_file():
                    img, _, _ = prepare_image(full_path)
                    hash_left = calculate_hash(img)
                    migrated += 1

                if hash_left:
                    counters["готово"] += 1
                else:
                    counters["без хэша"] += 1
                    failed += 1

                folder_value = (row.get("folder") or "").strip()
                if not folder_value:
                    folder_value = normalize_path(Path(full_path).parent)

                database.append({
                    "filename": full_path,
                    "folder": folder_value,
                    "width": int(row["width"]),
                    "height": int(row["height"]),
                    "hash_left": hash_left
                })

            except Exception as e:

                failed += 1
                counters["без хэша"] += 1
                self.log(f"Ошибка чтения записи базы: {e}", "err")

            self.prog(
                "Загрузка базы", index, total, counters,
                Path(row.get("filename", "")).name
            )

        if migrated:
            self.log(f"Пересчитано хэшей: {migrated}, без хэша: {failed}", "dim")

        return database

    def save_database(self, database):

        self.log(f"Сохранение базы: {len(database)} записей...", "dim")
        temp = self.db_path.with_suffix(".tmp")

        with open(temp, "w", newline="", encoding="utf-8-sig") as file:

            writer = csv.DictWriter(file, fieldnames=CSV_FIELDS)
            writer.writeheader()

            for row in database:
                writer.writerow({
                    "filename": row["filename"],
                    "folder": row.get(
                        "folder",
                        normalize_path(Path(row["filename"]).parent)
                    ),
                    "width": row["width"],
                    "height": row["height"],
                    "hash_left": row["hash_left"]
                })

        os.replace(temp, self.db_path)
        self.log("База сохранена.", "dim")

    # ---------- индексация ----------

    def update_database(self, source_folder, database):

        existing = {normalize_path(row["filename"]) for row in database}

        image_files = [
            path for path in source_folder.iterdir()
            if path.is_file() and path.suffix.lower() in EXTENSIONS
        ]

        new_files = [
            path for path in image_files
            if normalize_path(path) not in existing
        ]

        self.log(
            f"Файлов в папке: {len(image_files)}. Новых оригиналов: {len(new_files)}",
            "head"
        )

        if not new_files:
            self.log("Новых файлов нет, индексация не требуется.", "dim")
            return database

        start = time.time()
        added = 0
        errors = 0
        counters = {"добавлено": 0, "ошибки": 0}

        for index, path in enumerate(new_files, 1):

            if self.cancelled:
                break

            try:

                img, width, height = prepare_image(path)
                database.append({
                    "filename": normalize_path(path),
                    "folder": normalize_path(path.parent),
                    "width": width,
                    "height": height,
                    "hash_left": calculate_hash(img)
                })

                added += 1
                counters["добавлено"] += 1

            except Exception as e:

                errors += 1
                counters["ошибки"] += 1
                self.log(f"Ошибка индексации: {path.name} — {e}", "err")

            self.prog("Индексация", index, len(new_files), counters, path.name)

        self.save_database(database)

        elapsed = time.time() - start

        self.last_summary["index"] = {
            "total": len(new_files),
            "added": added,
            "errors": errors,
            "elapsed": elapsed
        }

        self.log(
            f"Индексация: обработано {len(new_files)}, добавлено {added}, "
            f"ошибок {errors}, {elapsed:.1f} сек.",
            "ok" if not errors else "warn"
        )

        return database

    # ---------- сравнение ----------

    def calculate_score(self, watermark, original):

        if not watermark["hash_left"] or not original["hash_left"]:
            return float("inf")

        hash_a = imagehash.hex_to_hash(watermark["hash_left"])
        hash_b = imagehash.hex_to_hash(original["hash_left"])

        hash_score = (hash_a - hash_b) / 64

        ratio_a = watermark["width"] / watermark["height"]
        ratio_b = original["width"] / original["height"]

        aspect = abs(ratio_a - ratio_b) / ratio_b
        penalty = min(aspect * self.aspect_weight, self.aspect_weight)

        return hash_score + penalty

    def move_original(self, original, review=False):

        original_path = Path(original["filename"])
        destination_folder = original_path.parent / "zzz. picks"
        destination_folder.mkdir(parents=True, exist_ok=True)

        filename = f"0_{original_path.name}" if review else original_path.name
        destination = destination_folder / filename

        if destination.exists():

            stem = Path(filename).stem
            suffix = Path(filename).suffix
            counter = 1

            while destination.exists():
                destination = destination_folder / f"{stem}_{counter}{suffix}"
                counter += 1

        shutil.move(str(original_path), str(destination))
        return destination

    # ---------- поиск ----------

    def find_matches(self, source_folder, database, watermarks_subset=None):

        self.last_moved_matches = []

        if not self.wm_folder.is_dir():
            self.log(f"Папка с вотермарками не найдена: {self.wm_folder}", "err")
            return database

        if watermarks_subset is None:
            watermark_files = [
                path for path in self.wm_folder.iterdir()
                if path.is_file() and path.suffix.lower() in EXTENSIONS
            ]
        else:
            # используем только переданные файлы (список Path), отбрасывая несуществующие
            watermark_files = [
                Path(p) for p in watermarks_subset
                if Path(p).is_file() and Path(p).suffix.lower() in EXTENSIONS
            ]

        source_normalized = normalize_path(source_folder)

        self.log(
            f"Подготовка списка оригиналов: фильтрация {len(database)} записей...",
            "dim"
        )

        candidates = []
        total_records = len(database)

        for index, row in enumerate(database, 1):

            if self.cancelled:
                break

            if index % 5000 == 0 or index == total_records:
                self.prog(
                    "Подготовка", index, max(total_records, 1),
                    {"кандидатов": len(candidates)}, ""
                )

            if not row["hash_left"]:
                continue

            folder_value = row.get("folder") or ""
            if folder_value != source_normalized:
                continue

            candidates.append(row)

        available = []
        total_candidates = len(candidates)

        for index, row in enumerate(candidates, 1):

            if self.cancelled:
                break

            if total_candidates and (
                index % 50 == 0 or index == total_candidates
            ):
                self.prog(
                    "Подготовка", index, total_candidates,
                    {"проверено": index, "доступно": len(available)}, ""
                )

            if not Path(row["filename"]).is_file():
                continue

            available.append(row)

        self.log(
            f"Вотермарок: {len(watermark_files)}. Оригиналов в папке: {len(available)}",
            "head"
        )

        if not watermark_files or not available:
            self.log("Недостаточно файлов для поиска.", "dim")
            return database

        removed_records = []
        start = time.time()

        confirmed = review_moved = ambiguous = not_found = errors = 0
        counters = {"найдено": 0, "спорно": 0, "неоднозн.": 0, "нет": 0, "ошибки": 0}

        for index, watermark_path in enumerate(watermark_files, 1):

            if self.cancelled:
                break

            try:

                img, width, height = prepare_image(watermark_path)

                watermark_data = {
                    "width": width,
                    "height": height,
                    "hash_left": calculate_hash(img)
                }

                candidates2 = sorted(
                    (
                        (self.calculate_score(watermark_data, original), original)
                        for original in available
                    ),
                    key=lambda item: item[0]
                )

                if not candidates2:

                    not_found += 1
                    counters["нет"] += 1
                    self.log(f"{watermark_path.name} — нет кандидатов", "dim")
                    self.prog("Поиск", index, len(watermark_files), counters, watermark_path.name)
                    continue

                best_score, best_match = candidates2[0]
                second_score = candidates2[1][0] if len(candidates2) > 1 else float("inf")
                margin = second_score - best_score

                if best_score > self.review_max_score:

                    not_found += 1
                    counters["нет"] += 1
                    self.log(
                        f"{watermark_path.name} — лучший {best_score:.4f} "
                        f"> {self.review_max_score:.2f}, не найдено",
                        "dim"
                    )
                    self.prog("Поиск", index, len(watermark_files), counters, watermark_path.name)
                    continue

                if best_score > self.max_score:

                    try:
                        destination = self.move_original(best_match, review=True)

                    except Exception as e:
                        errors += 1
                        counters["ошибки"] += 1
                        self.log(f"Ошибка перемещения: {e}", "err")
                        self.prog("Поиск", index, len(watermark_files), counters, watermark_path.name)
                        continue

                    review_moved += 1
                    counters["спорно"] += 1
                    removed_records.append(best_match)
                    available.remove(best_match)
                    self.last_moved_matches.append(
                        (watermark_path, destination, "review", best_score)
                    )

                    self.log(f"НА ПРОВЕРКУ ({best_score:.4f}): {destination.name}", "warn")
                    self.prog("Поиск", index, len(watermark_files), counters, watermark_path.name)
                    continue

                if margin < self.min_margin:

                    moved = 0

                    for candidate in (candidates2[0][1], candidates2[1][1]):

                        try:

                            destination = self.move_original(candidate, review=True)

                            removed_records.append(candidate)
                            available.remove(candidate)
                            moved += 1
                            self.last_moved_matches.append(
                                (watermark_path, destination, "ambiguous", margin)
                            )

                            self.log(
                                f"НЕОДНОЗНАЧНО ({margin:.4f}): {destination.name}",
                                "warn"
                            )

                        except Exception as e:

                            errors += 1
                            counters["ошибки"] += 1
                            self.log(
                                f"Ошибка перемещения "
                                f"{Path(candidate['filename']).name}: {e}",
                                "err"
                            )

                    if moved:
                        ambiguous += 1
                        counters["неоднозн."] += 1
                        review_moved += moved

                    self.prog("Поиск", index, len(watermark_files), counters, watermark_path.name)
                    continue

                try:
                    destination = self.move_original(best_match, review=False)

                except Exception as e:
                    errors += 1
                    counters["ошибки"] += 1
                    self.log(f"Ошибка перемещения: {e}", "err")
                    self.prog("Поиск", index, len(watermark_files), counters, watermark_path.name)
                    continue

                confirmed += 1
                counters["найдено"] += 1
                removed_records.append(best_match)
                available.remove(best_match)
                self.last_moved_matches.append(
                    (watermark_path, destination, "confirmed", best_score)
                )

                self.log(f"НАЙДЕНО ({best_score:.4f}): {destination.name}", "ok")
                self.prog("Поиск", index, len(watermark_files), counters, watermark_path.name)

            except Exception as e:

                errors += 1
                counters["ошибки"] += 1
                self.log(f"Ошибка обработки {watermark_path.name}: {e}", "err")
                self.prog("Поиск", index, len(watermark_files), counters, watermark_path.name)

        removed_ids = {id(row) for row in removed_records}

        database = [row for row in database if id(row) not in removed_ids]

        elapsed = time.time() - start

        self.last_summary["search"] = {
            "confirmed": confirmed,
            "review": review_moved,
            "ambiguous": ambiguous,
            "not_found": not_found,
            "errors": errors,
            "removed": len(removed_records),
            "elapsed": elapsed
        }

        self.log(
            f"Поиск завершён: найдено {confirmed}, на проверку {review_moved}, "
            f"неоднозначных {ambiguous}, не найдено {not_found}, "
            f"ошибок {errors}, время {_fmt_time(elapsed)}",
            "ok" if not errors else "warn"
        )

        return database

    # ---------- очистка ----------

    def cleanup_database(self, source_folder, database):

        source_normalized = normalize_path(source_folder)

        cleaned = []
        removed = 0

        for row in database:

            file_path = Path(row["filename"])

            belongs = normalize_path(file_path.parent) == source_normalized

            if belongs and not file_path.is_file():
                removed += 1
                continue

            cleaned.append(row)

        if removed:
            self.log(f"Удалено устаревших записей: {removed}", "dim")
        else:
            self.log("Устаревших записей не обнаружено.", "dim")

        self.save_database(cleaned)
        return cleaned