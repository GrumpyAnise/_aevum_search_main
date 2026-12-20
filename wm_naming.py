import re
from pathlib import Path


# Известные префиксы — сопоставление "сырой префикс в нижнем регистре" → "красивое имя группы".
# Ключ должен быть в нижнем регистре, без завершающего подчёркивания.
KNOWN_PREFIXES = {
    "neuro_anise_the_library_of_frozen_dreams": "Neuro Anise",
}


# ID арта — длинная последовательность цифр (8+), возможно с ведущим минусом,
# окружённая подчёркиваниями. Встречается в именах с Boosty/Patreon-выгрузок.
_ART_ID_RE = re.compile(r"[_-](\d{8,})[_-]")


def normalize_prefix(prefix: str) -> str:
    """Нормализует 'человеческий' префикс имени файла.

    Правила:
      - '_' заменяется на пробел;
      - буква, стоящая сразу после '_' (или в самом начале) → заглавная;
      - буква после любого другого небуквенного (апостроф, дефис, пробел)
        остаётся как есть (строчной, если была строчной);
      - остальные буквы — как есть.

    Примеры:
      'addison_'kennet    → "'addison 'kennet"
      tob oe_dantalion    → "Toboe Dantalion"
      евгений_росси       → "Евгений Росси"
    """

    if not prefix:
        return prefix

    result = []
    prev = ""            # предыдущий символ (или "" в начале строки)

    for ch in prefix:
        if ch == "_":
            result.append(" ")
        else:
            if ch.isalpha() and (prev == "" or prev == "_"):
                result.append(ch.upper())
            else:
                result.append(ch)
        prev = ch

    # схлопываем возможные двойные пробелы (например, если были "__")
    out = "".join(result)
    out = " ".join(out.split())
    return out

def group_sort_key(group_name: str):
    """Ключ сортировки групп.

    Порядок:
      1. Именные группы (кроме «Без имени» и «Neuro Anise») — по алфавиту.
      2. «Без имени» — предпоследняя.
      3. «Neuro Anise» — самая последняя.
    """

    if group_name == "Neuro Anise":
        return (2, group_name.lower())

    if group_name == "Без имени":
        return (1, group_name.lower())

    return (0, group_name.lower())

def group_key_for_filename(filename: str) -> str:
    """Возвращает название 'подгруппы' для файла.

    1. Если имя начинается с известного префикса — это имя группы.
    2. Если в имени есть ID арта (8+ цифр в _..._) — берём всё до него
       как имя человека/группы и нормализуем по правилам выше.
    3. Иначе — «Без имени».
    """

    stem = Path(filename).stem
    low = stem.lower()

    # 1. Известные префиксы
    for known, label in KNOWN_PREFIXES.items():
        if low.startswith(known + "_") or low == known:
            return label

    # 2. Ищем ID арта
    m = _ART_ID_RE.search(stem)
    if m:
        prefix = stem[:m.start()]
        if prefix:
            return normalize_prefix(prefix)

    # 3. Всё остальное — «Без имени»
    return "Без имени"