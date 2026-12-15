"""Трейлеры из потоков Steam (HLS → mp4).

Часть пакета core (раньше — один файл core.py)."""

import hashlib
import os
import re
import struct
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlsplit

from ._base import (
    CACHE_DIR, fetch, log
)

# --- Трейлеры из потоков Steam ------------------------------------------------
# Новые трейлеры Steam отдаёт только потоком HLS: видео и звук отдельно, кусочками по 3 секунды
# во фрагментах mp4 (.m4s). Сборка FFmpeg внутри Qt такой поток не открывает («Unsupported media type»),
# поэтому скачиваем кусочки сами и склеиваем в обычный mp4 — его открывает любой проигрыватель.
TRAILERS_DIR = os.path.join(CACHE_DIR, "trailers")
TRAILER_MAX_HEIGHT = 1080
TRAILER_CACHE_FILES = 6  # столько последних трейлеров храним, более старые удаляются
TRAILER_PREVIEW_FILES = 2  # и столько «быстрых стартов» в низком качестве — они нужны, только пока качается 1080p
TRAILER_PREVIEW_MIN_HEIGHT = 360  # быстрый старт — самый лёгкий вариант потока, но не мельче этого
TRAILER_THREADS = 6  # кусочков качаем одновременно


class TrailerCancelled(Exception):
    """Трейлер закрыли, пока он скачивался."""


_previews = 0  # сколько «быстрых стартов» качается прямо сейчас
_previews_lock = threading.Lock()


def _previews_running():
    with _previews_lock:
        return _previews > 0


def _playlist_lines(url):
    text = fetch(url).text
    if not text.lstrip().startswith("#EXTM3U"):
        raise ValueError("по адресу не плейлист HLS")
    return [line.strip() for line in text.splitlines() if line.strip()]


def _hls_attributes(line):
    """Атрибуты тега HLS: '#EXT-X-MEDIA:TYPE=AUDIO,URI="a.m3u8"' → {"TYPE": "AUDIO", "URI": "a.m3u8"}."""
    return {k: v.strip('"') for k, v in re.findall(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)', line.split(":", 1)[1])}


def _hls_variant(master_url, max_height, lowest=False):
    """Высота кадра, плейлист видео и плейлист звука (или None) — лучший вариант не выше max_height,
    а с lowest — самый лёгкий не мельче TRAILER_PREVIEW_MIN_HEIGHT (для быстрого старта)."""
    lines = _playlist_lines(master_url)
    audio_groups, variants = {}, []
    for i, line in enumerate(lines):
        if line.startswith("#EXT-X-MEDIA:"):
            attrs = _hls_attributes(line)
            if attrs.get("TYPE") == "AUDIO" and attrs.get("URI"):
                audio_groups.setdefault(attrs.get("GROUP-ID"), urljoin(master_url, attrs["URI"]))
        elif line.startswith("#EXT-X-STREAM-INF:") and i + 1 < len(lines) and not lines[i + 1].startswith("#"):
            attrs = _hls_attributes(line)
            height = int(attrs.get("RESOLUTION", "0x0").lower().split("x")[-1] or 0)
            variants.append((height, int(attrs.get("BANDWIDTH") or 0), urljoin(master_url, lines[i + 1]),
                             attrs.get("AUDIO")))
    if not variants:
        raise ValueError("в плейлисте нет вариантов видео")
    if lowest:
        height, _, video_url, group = min([v for v in variants if v[0] >= TRAILER_PREVIEW_MIN_HEIGHT] or variants)
        return height, video_url, audio_groups.get(group)
    fitting = [v for v in variants if v[0] <= max_height] or [min(variants)]
    height, _, video_url, group = max(fitting)
    return height, video_url, audio_groups.get(group)


def _hls_segments(url):
    """Адрес начального фрагмента (#EXT-X-MAP) и кусочков потока по порядку."""
    init, segments = None, []
    for line in _playlist_lines(url):
        if line.startswith("#EXT-X-BYTERANGE") or (line.startswith("#EXT-X-MAP") and "BYTERANGE" in line):
            raise ValueError("кусочки заданы диапазонами байтов — такой поток не поддерживается")
        if line.startswith("#EXT-X-KEY") and "METHOD=NONE" not in line:
            raise ValueError("поток зашифрован")
        if line.startswith("#EXT-X-MAP:"):
            init = urljoin(url, _hls_attributes(line)["URI"])
        elif not line.startswith("#"):
            segments.append(urljoin(url, line))
    if not init or not segments:
        raise ValueError("в плейлисте нет фрагментов mp4")
    return init, segments


# Разбор mp4. Файл — это «боксы»: 4 байта размера, 4 буквы типа, внутри данные или другие боксы.
def _boxes(data, start=0, end=None):
    """Боксы подряд в data[start:end]: (тип, начало, длина заголовка, полный размер)."""
    end = len(data) if end is None else end
    pos = start
    while pos + 8 <= end:
        size, kind = struct.unpack_from(">I4s", data, pos)
        header = 8
        if size == 1:
            size, header = struct.unpack_from(">Q", data, pos + 8)[0], 16
        elif size == 0:
            size = end - pos
        if size < header or pos + size > end:
            raise ValueError("повреждённый фрагмент mp4")
        yield kind.decode("latin-1"), pos, header, size
        pos += size


def _find(data, start, end, *path):
    """Бокс по пути, например _find(data, 0, n, "moov", "trak"): (начало, заголовок, размер) или None."""
    found = None
    for kind in path:
        for k, pos, header, size in _boxes(data, start, end):
            if k == kind:
                start, end, found = pos + header, pos + size, (pos, header, size)
                break
        else:
            return None
    return found


def _box(kind, *parts):
    payload = b"".join(parts)
    return struct.pack(">I4s", 8 + len(payload), kind.encode("latin-1")) + payload


def _full_box(kind, version, *parts):
    return _box(kind, struct.pack(">I", version << 24), *parts)


def _box_bytes(data, found):
    pos, _, size = found
    return bytes(data[pos:pos + size])


def _timescale(data, found):
    """Единиц времени в секунде из mvhd или mdhd."""
    pos, header, _ = found
    return struct.unpack_from(">I", data, pos + header + (20 if data[pos + header] == 1 else 12))[0]


def _parse_init(data):
    """Всё нужное из начального фрагмента дорожки: описание кадров, шкала времени, значения по умолчанию."""
    end = len(data)
    trak = _find(data, 0, end, "moov", "trak")
    mvhd = _find(data, 0, end, "moov", "mvhd")
    mdhd = trak and _find(data, trak[0] + trak[1], trak[0] + trak[2], "mdia", "mdhd")
    stsd = trak and _find(data, trak[0] + trak[1], trak[0] + trak[2], "mdia", "minf", "stbl", "stsd")
    if not (trak and mvhd and mdhd and stsd):
        raise ValueError("в начальном фрагменте нет описания дорожки")
    trex = _find(data, 0, end, "moov", "mvex", "trex")
    # trex: версия и флаги, номер дорожки, описание, длительность, размер, флаги сэмпла
    defaults = struct.unpack_from(">III", data, trex[0] + trex[1] + 12) if trex else (0, 0, 0)
    return {"data": data, "trak": trak, "mvhd": mvhd, "stsd": _box_bytes(data, stsd),
            "timescale": _timescale(data, mdhd), "movie_timescale": _timescale(data, mvhd), "defaults": defaults}


def _fragment_samples(data, track):
    """Кадры (сэмплы) из кусочка потока: [(смещение, размер, длительность, ключевой, сдвиг показа)]."""
    default_duration, default_size, default_flags = track["defaults"]
    samples = []
    for kind, pos, header, size in _boxes(data):
        if kind != "moof":
            continue
        for tkind, tpos, theader, tsize in _boxes(data, pos + header, pos + size):
            if tkind != "traf":
                continue
            duration, sample_size, flags_default = default_duration, default_size, default_flags
            base, next_offset = pos, None  # смещения данных считаются от начала moof
            for bkind, bpos, bheader, _ in _boxes(data, tpos + theader, tpos + tsize):
                p = bpos + bheader
                if bkind == "tfhd":
                    flags = struct.unpack_from(">I", data, p)[0] & 0xFFFFFF
                    q = p + 8  # версия с флагами и номер дорожки
                    if flags & 0x01:
                        base = struct.unpack_from(">Q", data, q)[0]
                        q += 8
                    if flags & 0x02:
                        q += 4
                    if flags & 0x08:
                        duration = struct.unpack_from(">I", data, q)[0]
                        q += 4
                    if flags & 0x10:
                        sample_size = struct.unpack_from(">I", data, q)[0]
                        q += 4
                    if flags & 0x20:
                        flags_default = struct.unpack_from(">I", data, q)[0]
                elif bkind == "trun":
                    version_flags, count = struct.unpack_from(">II", data, p)
                    version, flags = version_flags >> 24, version_flags & 0xFFFFFF
                    q = p + 8
                    offset = base if next_offset is None else next_offset
                    if flags & 0x01:
                        offset = base + struct.unpack_from(">i", data, q)[0]
                        q += 4
                    first_flags = None
                    if flags & 0x04:
                        first_flags = struct.unpack_from(">I", data, q)[0]
                        q += 4
                    for i in range(count):
                        s_duration, s_size, s_flags, shift = duration, sample_size, flags_default, 0
                        if flags & 0x100:
                            s_duration = struct.unpack_from(">I", data, q)[0]
                            q += 4
                        if flags & 0x200:
                            s_size = struct.unpack_from(">I", data, q)[0]
                            q += 4
                        if flags & 0x400:
                            s_flags = struct.unpack_from(">I", data, q)[0]
                            q += 4
                        if i == 0 and first_flags is not None:
                            s_flags = first_flags
                        if flags & 0x800:
                            shift = struct.unpack_from(">i" if version else ">I", data, q)[0]
                            q += 4
                        if offset + s_size > len(data):
                            raise ValueError("кусочек потока обрезан")
                        # Бит 0x10000 — «не ключевой кадр»
                        samples.append((offset, s_size, s_duration, not s_flags & 0x10000, shift))
                        offset += s_size
                    next_offset = offset
    return samples


def _runs(values):
    """[5, 5, 5, 7] → [[3, 5], [1, 7]]: подряд идущие одинаковые значения."""
    runs = []
    for value in values:
        if runs and runs[-1][1] == value:
            runs[-1][0] += 1
        else:
            runs.append([1, value])
    return runs


def _sample_table(track, samples, chunk_sizes, chunk_offsets):
    """Таблица кадров обычного mp4 (stbl): длительности, размеры, ключевые кадры, где лежат куски."""
    durations = _runs([s[2] for s in samples])
    parts = [track["stsd"],
             _full_box("stts", 0, struct.pack(">I", len(durations)),
                       b"".join(struct.pack(">II", n, v) for n, v in durations))]
    shifts = [s[4] for s in samples]
    if any(shifts):
        runs = _runs(shifts)
        parts.append(_full_box("ctts", 1 if min(shifts) < 0 else 0, struct.pack(">I", len(runs)),
                               b"".join(struct.pack(">Ii", n, v) for n, v in runs)))
    if not all(s[3] for s in samples):
        keys = [i + 1 for i, s in enumerate(samples) if s[3]]
        parts.append(_full_box("stss", 0, struct.pack(">I", len(keys)), b"".join(struct.pack(">I", k) for k in keys)))
    per_chunk, first = [], 1
    for count, value in _runs(chunk_sizes):
        per_chunk.append((first, value))
        first += count
    parts.append(_full_box("stsc", 0, struct.pack(">I", len(per_chunk)),
                           b"".join(struct.pack(">III", c, n, 1) for c, n in per_chunk)))
    parts.append(_full_box("stsz", 0, struct.pack(">II", 0, len(samples)),
                           b"".join(struct.pack(">I", s[1]) for s in samples)))
    parts.append(_full_box("co64", 0, struct.pack(">I", len(chunk_offsets)),
                           b"".join(struct.pack(">Q", o) for o in chunk_offsets)))
    return _box("stbl", *parts)


def _rebuild(data, found, replace):
    """Копия бокса-контейнера, где дочерние боксы заменены: replace[тип](байты) → байты или None (убрать)."""
    pos, header, size = found
    parts = []
    for kind, p, h, s in _boxes(data, pos + header, pos + size):
        box = bytes(data[p:p + s])
        if kind in replace:
            box = replace[kind](box, (p, h, s))
        if box is not None:
            parts.append(box)
    return _box(bytes(data[pos + 4:pos + 8]).decode("latin-1"), *parts)


def _patched(box, header, fields):
    """Копия бокса с новыми числами: fields — [(смещение от начала данных, формат, значение)]."""
    box = bytearray(box)
    for offset, fmt, value in fields:
        struct.pack_into(fmt, box, header + offset, value)
    return bytes(box)


def _trak(track, track_id, media_duration, track_duration, stbl):
    data = track["data"]

    def tkhd(box, found):
        h = found[1]
        if box[h] == 1:
            return _patched(box, h, [(20, ">I", track_id), (28, ">Q", track_duration)])
        return _patched(box, h, [(12, ">I", track_id), (20, ">I", track_duration)])

    def mdhd(box, found):
        h = found[1]
        return _patched(box, h, [(24, ">Q", media_duration)] if box[h] == 1 else [(16, ">I", media_duration)])

    def mdia(box, found):
        return _rebuild(data, found, {"mdhd": mdhd, "minf": lambda b, f: _rebuild(data, f, {"stbl": lambda *_: stbl})})

    # Списки монтажа (edts) у фрагментов рассчитаны на поток — в обычном файле они не нужны
    return _rebuild(data, track["trak"], {"tkhd": tkhd, "mdia": mdia, "edts": lambda *_: None})


def _remux(tracks, path):
    """Склеивает дорожки фрагментированного mp4 (видео и звук отдельно) в обычный mp4.

    tracks — [(начальный фрагмент, [кусочки потока])]. Кусочки с одним номером у всех дорожек кладутся
    рядом — картинка и звук идут в файле вперемешку, как в обычном видео.
    """
    parsed = []
    for init, fragments in tracks:
        track = _parse_init(init)
        track["chunks"] = [(fragment, _fragment_samples(fragment, track)) for fragment in fragments]
        track["chunks"] = [(fragment, samples) for fragment, samples in track["chunks"] if samples]
        if not track["chunks"]:
            raise ValueError("в потоке нет кадров")
        parsed.append(track)
    movie_timescale = parsed[0]["movie_timescale"]
    order = [(t, i) for i in range(max(len(track["chunks"]) for track in parsed))
             for t, track in enumerate(parsed) if i < len(track["chunks"])]

    def moov(offsets):
        traks, longest = [], 0
        for t, track in enumerate(parsed):
            samples = [s for _, chunk in track["chunks"] for s in chunk]
            media_duration = sum(s[2] for s in samples)
            track_duration = media_duration * movie_timescale // track["timescale"]
            longest = max(longest, track_duration)
            stbl = _sample_table(track, samples, [len(chunk) for _, chunk in track["chunks"]],
                                 [offsets.get((t, i), 0) for i in range(len(track["chunks"]))])
            traks.append(_trak(track, t + 1, media_duration, track_duration, stbl))
        first = parsed[0]
        mvhd = _box_bytes(first["data"], first["mvhd"])
        h = first["mvhd"][1]
        mvhd = _patched(mvhd, h, [(24, ">Q", longest) if mvhd[h] == 1 else (16, ">I", longest)])
        mvhd = _patched(mvhd, 0, [(len(mvhd) - 4, ">I", len(parsed) + 1)])  # номер для следующей дорожки
        return _box("moov", mvhd, *traks)

    ftyp = _box("ftyp", b"isom", struct.pack(">I", 512), b"isomiso2avc1mp41")
    # Адреса кусков записаны 8-байтными числами, поэтому длина moov от них не зависит:
    # считаем её с нулями, потом подставляем настоящие адреса
    position = len(ftyp) + len(moov({})) + 16  # 16 — заголовок mdat с 64-битным размером
    offsets = {}
    for key in order:
        t, i = key
        offsets[key] = position
        position += sum(s[1] for s in parsed[t]["chunks"][i][1])
    header = len(ftyp) + len(moov({}))
    with open(path, "wb") as f:
        f.write(ftyp)
        f.write(moov(offsets))
        f.write(struct.pack(">I4sQ", 1, b"mdat", position - header))
        for t, i in order:
            fragment, samples = parsed[t]["chunks"][i]
            view = memoryview(fragment)
            f.write(b"".join(view[s[0]:s[0] + s[1]] for s in samples))


def _prune_trailers():
    try:
        files = [os.path.join(TRAILERS_DIR, f) for f in os.listdir(TRAILERS_DIR) if f.endswith(".mp4")]
    except FileNotFoundError:
        return
    for preview, limit in ((False, TRAILER_CACHE_FILES), (True, TRAILER_PREVIEW_FILES)):
        group = sorted((f for f in files if f.endswith("_low.mp4") == preview), key=os.path.getmtime, reverse=True)
        for path in group[limit:]:
            try:
                os.remove(path)
            except OSError:
                pass  # трейлер сейчас открыт — удалим в следующий раз


def _trailer_path(master_url, preview=False):
    key = hashlib.md5(master_url.split("?")[0].encode("utf-8")).hexdigest()[:16]
    return os.path.join(TRAILERS_DIR, key + ("_low.mp4" if preview else ".mp4"))


def cached_trailer(master_url, preview=False):
    """Путь к уже собранному трейлеру этого потока (preview — быстрый старт в низком качестве) или None."""
    path = _trailer_path(master_url, preview)
    if os.path.exists(path):
        os.utime(path)  # смотрели недавно — удалится последним
        return path
    return None


def trailer_file(master_url, progress=None, cancelled=None, preview=False):
    """Трейлер из потока HLS одним файлом mp4 в лучшем качестве до 1080p. Возвращает путь к файлу.

    preview — самый лёгкий вариант потока: качается за пару секунд, им трейлер начинается, пока
    готовится 1080p. progress(высота кадра, проценты) — по ходу загрузки; cancelled() → True — бросить.
    Готовые файлы хранятся в cache/trailers, повторный просмотр открывается сразу.
    """
    os.makedirs(TRAILERS_DIR, exist_ok=True)
    cached = cached_trailer(master_url, preview)
    if cached:
        return cached
    path = _trailer_path(master_url, preview)

    height, video_url, audio_url = _hls_variant(master_url, TRAILER_MAX_HEIGHT, lowest=preview)
    playlists = [_hls_segments(video_url)] + ([_hls_segments(audio_url)] if audio_url else [])
    urls = [url for init, segments in playlists for url in (init, *segments)]

    def download(url):
        # Пока качается быстрый старт, 1080p ждёт: вместе они делят скорость интернета, и быстрый старт
        # переставал быть быстрым — оба трейлера приходили одновременно
        while not preview and _previews_running() and not (cancelled and cancelled()):
            time.sleep(0.05)
        if cancelled and cancelled():
            raise TrailerCancelled()
        return fetch(url).content

    global _previews
    if preview:
        with _previews_lock:
            _previews += 1
    parts = {}
    pool = ThreadPoolExecutor(TRAILER_THREADS)
    try:
        futures = {pool.submit(download, url): url for url in urls}
        for future in as_completed(futures):
            parts[futures[future]] = future.result()
            if cancelled and cancelled():
                raise TrailerCancelled()
            if progress:
                progress(height, len(parts) * 100 // len(urls))
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
        if preview:
            with _previews_lock:
                _previews -= 1

    temp = path + ".tmp"
    try:
        _remux([(parts[init], [parts[s] for s in segments]) for init, segments in playlists], temp)
        os.replace(temp, path)
    except BaseException:
        if os.path.exists(temp):
            os.remove(temp)
        raise
    log.info("Трейлер собран из потока%s: %sp, %d кусочков, %.1f МБ", " (быстрый старт)" if preview else "",
             height, len(urls), os.path.getsize(path) / 1024 / 1024)
    _prune_trailers()
    return path
