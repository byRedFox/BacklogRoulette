"""Подложки: коллаж выделенных игр, плитки коллекций, «фотоплёнка» рулетки.

Часть пакета core (раньше — один файл core.py)."""

import math
import os
import random
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps

from ._base import (
    COVERS_DIR, IMAGE_EXTENSIONS, log
)

# --- Подложка из выделенных игр ---------------------------------------------------
# Выделили игру на вкладке — за списком её обложка под матовым стеклом; несколько — коллаж из их обложек.
# Собирается в фоновом потоке, маленькой (растягивается на окно — она и так размыта), в памяти, на диск не пишется.
SELECTION_MAX = 12
SELECTION_SIZE = (960, 540)
SELECTION_BLUR = 16


def _fit_cover(path, width, height):
    """Обложка, вписанная в прямоугольник целиком: лишнее по краям обрезается."""
    with Image.open(path) as image:
        return ImageOps.fit(image.convert("RGB"), (max(1, width), max(1, height)), Image.Resampling.LANCZOS)


def _collage(paths, width, height, rows):
    """Коллаж: обложки рядами (rows), в каждом ряду — поровну; в последнем ряду обложки шире, если их меньше."""
    canvas = Image.new("RGB", (width, height), FILM_COLOR)
    per_row = math.ceil(len(paths) / rows)
    for row in range(rows):
        part = paths[row * per_row:(row + 1) * per_row]
        if not part:
            break
        top, bottom = round(row * height / rows), round((row + 1) * height / rows)
        for i, path in enumerate(part):
            left, right = round(i * width / len(part)), round((i + 1) * width / len(part))
            try:
                canvas.paste(_fit_cover(path, right - left, bottom - top), (left, top))
            except (OSError, ValueError):
                continue  # битая обложка — на её месте просто фон
    return canvas


def selection_backdrop(paths):
    """Подложка вкладки из обложек выделенных игр: одна — во весь фон, несколько — коллаж, всё размыто.
    PIL Image или None — обложек нет. Вызывается в фоновом потоке."""
    paths = [p for p in paths if p][:SELECTION_MAX]
    if not paths:
        return None
    width, height = SELECTION_SIZE
    rows = 1 if len(paths) <= 5 else 2
    image = _collage(paths, width, height, rows)
    return image.filter(ImageFilter.GaussianBlur(SELECTION_BLUR))


COLLECTION_COVER_SIZE = (264, 396)  # плитка коллекции — как обложка 2:3, вдвое крупнее для чётких экранов
COLLECTION_COVER_BLUR = 5


def collection_cover(paths):
    """Картинка плитки коллекции в виде «Стекло»: до четырёх обложек её игр (одна — целиком,
    две-три — рядом, четыре — 2×2), чуть размытых — поверх ляжет название. PIL Image или None. В фоновом потоке."""
    paths = [p for p in paths if p][:4]
    if not paths:
        return None
    width, height = COLLECTION_COVER_SIZE
    image = _collage(paths, width, height, 1 if len(paths) < 4 else 2)
    return image.filter(ImageFilter.GaussianBlur(COLLECTION_COVER_BLUR))


# --- Фон рулетки: обложки на «фотоплёнке» -----------------------------------
# Размеры — в пикселях уменьшенной копии фона: на экране она растягивается втрое
FILM_FRAME = (52, 78)  # кадр с обложкой
FILM_BORDER = 11  # поле с перфорацией по бокам ленты
FILM_GAP = 6  # перемычка между кадрами
FILM_HOLES = 4  # отверстий перфорации на кадр с каждой стороны
FILM_BLUR = 2.5
FILM_COLOR = (16, 16, 19)
FILM_HOLE_COLOR = (92, 92, 100)
FILM_FRAMES = 12  # обложек на одной ленте


def film_strips(count):
    """Ленты «фотоплёнки» для фона рулетки из уже скачанных обложек.

    Каждая лента — вертикальная полоса тёмной плёнки с перфорацией, в кадрах — обложки в случайном порядке.
    Лента уже размыта и зациклена по высоте: низ без шва переходит в верх. [] — обложек ещё нет.
    """
    try:
        paths = [os.path.join(COVERS_DIR, f) for f in os.listdir(COVERS_DIR) if f.lower().endswith(IMAGE_EXTENSIONS)]
    except FileNotFoundError:
        return []
    random.shuffle(paths)
    paths = paths[:count * FILM_FRAMES]  # больше одновременно не видно — остальные не читаем
    fw, fh = FILM_FRAME
    thumbs = []
    for path in paths:
        try:
            with Image.open(path) as image:
                thumbs.append(ImageOps.fit(image.convert("RGB"), (fw, fh), Image.Resampling.LANCZOS))
        except (OSError, ValueError) as e:
            log.warning("Обложка %s не открылась для фона: %s", os.path.basename(path), e)
    if not thumbs:
        return []

    width, step = fw + 2 * FILM_BORDER, fh + FILM_GAP
    hole_w, hole_h = round(FILM_BORDER * 0.4), 4
    hole_x = (round(FILM_BORDER * 0.3), width - round(FILM_BORDER * 0.3) - hole_w)
    strips = []
    for s in range(count):
        # Обложек мало — ленты повторяют их, но каждая в своём порядке
        frames = thumbs[s * FILM_FRAMES:(s + 1) * FILM_FRAMES] or random.sample(thumbs, min(FILM_FRAMES, len(thumbs)))
        height = step * len(frames)
        strip = Image.new("RGB", (width, height), FILM_COLOR)
        draw = ImageDraw.Draw(strip)
        for i, thumb in enumerate(frames):
            top = i * step
            strip.paste(thumb, (FILM_BORDER, top + FILM_GAP // 2))
            for j in range(FILM_HOLES):
                y = round(top + (j + 0.5) * step / FILM_HOLES - hole_h / 2)
                for x in hole_x:
                    draw.rounded_rectangle([x, y, x + hole_w, y + hole_h], radius=1, fill=FILM_HOLE_COLOR)
        # Размываем три копии подряд и берём среднюю — так на стыке витков ленты нет шва
        tall = Image.new("RGB", (width, height * 3))
        for k in range(3):
            tall.paste(strip, (0, k * height))
        tall = tall.filter(ImageFilter.GaussianBlur(FILM_BLUR))
        strips.append(tall.crop((0, height, width, height * 2)))
    return strips
