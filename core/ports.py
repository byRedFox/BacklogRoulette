"""Порты, дисковые игры и XBOX: списки, поиск в папках, запуск, время в игре, GitHub.

Часть пакета core (раньше — один файл core.py)."""

import hashlib
import hmac
import html
import json
import os
import re
import secrets
import subprocess
import sys
import time
import requests

from ._base import (
    BASE_DIR, REQUEST_TIMEOUT, RESOURCE_DIR, ServiceBusy, clean_name, log, natural_key, same_path, save_json,
    title_name
)

# --- Игры Native Port's -------------------------------------------------------
# Native Port's — игры, которые уже установлены на этом ПК и запускаются своей программой, чаще всего фанатские
# порты с GitHub (Ship of Harkinian, OpenMW и т. п.). Программа их только находит и запускает: ничего не качает
# и не ставит. Список — в ports.json рядом с программой (как games.json, в репозиторий не попадает).
#
# Безопасность запуска: запускается только тот .exe, который выбрал пользователь, только изнутри папки порта,
# без параметров и без командной строки Windows. При добавлении запоминается контрольная сумма SHA-256 файла:
# поменялся файл (порт обновили — или подменили) — программа спросит, прежде чем запускать.
# Обновления: программа читает открытые сведения о релизах на GitHub (без ключа и без входа) и только сообщает
# о новой версии. Скачивает и ставит обновление сам пользователь — со страницы релиза в браузере.
PORTS_FILE = os.path.join(BASE_DIR, "ports.json")
# «Дисковые игры» — игры с дисков (и любые другие), установленные в свою папку. Устроены как порты, только без
# GitHub: список в discs.json, запуск — тот же, с той же проверкой файла.
DISCS_FILE = os.path.join(BASE_DIR, "discs.json")
# «Эмуляторы» — игры для консолей, которые запускает эмулятор на этом ПК, сразу в игру (см. EMULATORS ниже).
# «Игры XBOX» — купленные на консоли: на ПК их не запустить, список — для рулетки, коллекций и заметок
EMULATORS_FILE = os.path.join(BASE_DIR, "emulators.json")
XBOX_FILE = os.path.join(BASE_DIR, "xbox.json")
PORT_SCAN_DEPTH = 2  # насколько глубоко в папке порта искать .exe: сама папка, bin\, build\Release\
PORT_SCAN_FILES = 20000  # больше файлов в одной папке не просматриваем — это уже не папка порта
PORT_EXES_LIMIT = 15
# Явно не запуск игры: удаление, установщики, библиотеки Microsoft, отчёты о сбоях
PORT_JUNK_EXE_RE = re.compile(r"unins\d*|setup|vc_?redist|vcredist|dxsetup|dxwebsetup|dotnet|ndp\d|"
                              r"crash_?(handler|report|pad)|unitycrashhandler|crashpad_handler", re.IGNORECASE)
# Похоже на служебную программу порта — в списке вариантов запуска такие идут последними
PORT_MINOR_EXE_RE = re.compile(r"editor|server|config|benchmark|test|tool|helper|update|wizard|[-_]cs$",
                               re.IGNORECASE)
PORT_SKIP_DIRS = {"__pycache__", "redist", "_commonredist", "directx", "vcredist", "dotnet"}
PORT_LAUNCHER_EXE_RE = re.compile(r"launch", re.IGNORECASE)
# Слова в названии папки, которые не часть названия игры: версии, платформы, сборки. Одиночное число — не версия,
# а номер части («Max Payne 2»): версия — с «v» или с точкой («v8», «1.0.4»)
PORT_NAME_JUNK_RE = re.compile(r"^(v\d+([._]\d+)*[a-z]?|\d+([._]\d+)+[a-z]?|win(dows)?(32|64)?|x(86|64)|amd64|arm64|"
                               r"portable|release|build|nightly|latest)$", re.IGNORECASE)
PORT_README_RE = re.compile(r"^(readme|read_me|about|info).*|.*\.(md|txt|url)$", re.IGNORECASE)
PORT_README_MAX = 256 * 1024
GITHUB_REPO_RE = re.compile(r"(?:https?://)?(?:www\.)?github\.com/([A-Za-z0-9-]{1,39})/([A-Za-z0-9._-]{1,100})",
                            re.IGNORECASE)
GITHUB_NOT_OWNERS = {"orgs", "sponsors", "settings", "features", "topics", "marketplace", "about", "login",
                     "apps", "collections", "search", "site", "pricing", "users"}
GITHUB_API_URL = "https://api.github.com"
GITHUB_HEADERS = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                  "User-Agent": "BacklogRoulette"}
PORT_CHECK_EVERY = 6 * 3600  # обновления портов — не чаще раза в 6 часов (без входа GitHub даёт 60 запросов в час)
PORT_NOTES_MAX = 3000  # описание релиза длиннее — обрезаем


class GitHubLimit(ServiceBusy):
    """GitHub исчерпал лимит проверок без входа (60 в час)."""


def port_name_from_folder(folder):
    """Название игры из имени папки: «Ship_of_Harkinian-v8.0.4-Win64» → «Ship of Harkinian»,
    «Half-Life 2 [GOG]» → «Half-Life 2». Отбрасываются версии (v8, 1.0.4), платформы и пометки в квадратных
    скобках; номер части игры («2») и дефис в названии («Half-Life») остаются."""
    raw = os.path.basename(os.path.normpath(folder))
    raw = re.sub(r"\s*\[[^\]]*\]\s*", " ", raw).strip() or raw
    kept = []
    for token in (t for t in re.split(r"[\s_]+", raw) if t):
        parts = token.split("-")
        if len(parts) > 1 and any(PORT_NAME_JUNK_RE.match(p) for p in parts if p):
            kept += [p for p in parts if p and not PORT_NAME_JUNK_RE.match(p)]  # «Harkinian-v8.0.4-Win64»
        elif not PORT_NAME_JUNK_RE.match(token.strip("-.")):
            kept.append(token)
    return clean_name(" ".join(kept)) or clean_name(raw)


def parse_github_repo(text):
    """«автор/проект» из ссылки на GitHub (страница проекта, релизы, файл) или из «автор/проект». None — не ссылка."""
    text = (text or "").strip()
    match = GITHUB_REPO_RE.search(text) or re.fullmatch(r"([A-Za-z0-9-]{1,39})/([A-Za-z0-9._-]{1,100})", text)
    if not match:
        return None
    # Точка в конце — обычно конец предложения в README («…на github.com/автор/проект.»), а не часть имени
    owner, repo = match.group(1), re.sub(r"\.git$", "", match.group(2).rstrip("."), flags=re.IGNORECASE)
    if owner.lower() in GITHUB_NOT_OWNERS or repo in ("", ".", ".."):
        return None
    return f"{owner}/{repo}"


def _port_repo_hint(folder, exes=()):
    """Ссылка на GitHub для порта — как подсказка; файлы только читаются, ничего не запускается.

    Где искать: README и подобные файлы в самой папке порта, текстовые файлы в подпапках (настройки, списки
    изменений) и основной файл запуска — многие порты держат в .exe адрес своего проекта, чтобы проверять
    обновления. Подходит только ссылка, похожая на сам порт: в имени проекта есть слово из названия папки или
    основного .exe. Остальные ссылки — на то, из чего порт собран (движок Aurora, SDL, Real-ESRGAN в соседнем
    .exe): лучше не подставить ничего, чем подставить чужой проект."""
    words = _port_words(folder, exes[:1])
    if not words:
        return None  # название из одних коротких слов («P.T») — узнать свой проект не по чему
    counts = {}

    def take(repos, weight):
        for repo in repos:
            if _repo_matches(repo, words):
                counts[repo.lower()] = (counts.get(repo.lower(), (0, repo))[0] + weight, repo)

    try:
        names = sorted(os.listdir(folder))[:200]
    except OSError:
        return None
    for name in names:
        path = os.path.join(folder, name)
        if PORT_README_RE.match(name) and os.path.isfile(path):
            take(_repos_in_text(_read_small_text(path)), 3)  # README в самой папке — вернее всего
    for path in _port_text_files(folder):
        take(_repos_in_text(_read_small_text(path)), 1)
    if exes:
        take(_repos_in_binary(os.path.join(folder, exes[0])), 2)
    if not counts:
        return None
    repo = max(counts.values())[1]
    log.info("Папка порта «%s»: ссылка на GitHub найдена в файлах порта — %s",
             os.path.basename(os.path.normpath(folder)), repo)
    return repo


PORT_TEXT_RE = re.compile(r".*\.(md|txt|url|json|ini|cfg|toml|ya?ml|xml|nfo|html?)$|^(license|changelog|authors)",
                          re.IGNORECASE)
PORT_TEXT_FILES = 300  # столько текстовых файлов в подпапках порта смотрим, не больше
PORT_EXE_SCAN_MAX = 96 * 1024 * 1024  # файлы запуска больше — не читаем: долго, а ссылка обычно в начале
_GITHUB_BYTES_RE = re.compile(rb"github\.com/([A-Za-z0-9-]{1,39})/([A-Za-z0-9._-]{1,100})", re.IGNORECASE)
_GITHUB_WIDE_RE = re.compile(rb"g\x00i\x00t\x00h\x00u\x00b\x00\.\x00c\x00o\x00m\x00/\x00((?:[A-Za-z0-9._/-]\x00){3,140})",
                             re.IGNORECASE)


def _read_small_text(path):
    try:
        if os.path.getsize(path) > PORT_README_MAX:
            return ""
        with open(path, encoding="utf-8", errors="ignore") as f:
            return f.read()
    except OSError:
        return ""


def _repos_in_text(text):
    repos = []
    for match in GITHUB_REPO_RE.finditer(text):
        repo = parse_github_repo(match.group(0))
        if repo:
            repos.append(repo)
    return repos


def _port_text_files(folder):
    """Текстовые файлы в подпапках порта (не глубже PORT_SCAN_DEPTH) — там бывают настройки со ссылкой на проект."""
    files = []
    for root, dirs, names in os.walk(folder):
        rel = os.path.relpath(root, folder)
        depth = 0 if rel == "." else rel.count(os.sep) + 1
        dirs[:] = [] if depth >= PORT_SCAN_DEPTH else sorted(
            d for d in dirs if not d.startswith(".") and d.lower() not in PORT_SKIP_DIRS)
        if depth:
            files += [os.path.join(root, n) for n in sorted(names) if PORT_TEXT_RE.match(n)]
        if len(files) >= PORT_TEXT_FILES:
            break
    return files[:PORT_TEXT_FILES]


def _repos_in_binary(path):
    """Адреса проектов GitHub, записанные внутри файла запуска (обычными буквами и в UTF-16 Windows)."""
    try:
        if os.path.getsize(path) > PORT_EXE_SCAN_MAX:
            return []
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return []
    found = [f"{m.group(1).decode()}/{m.group(2).decode()}" for m in _GITHUB_BYTES_RE.finditer(data)]
    found += ["/".join(m.group(1).replace(b"\x00", b"").decode().split("/")[:2]) for m in _GITHUB_WIDE_RE.finditer(data)]
    return [repo for repo in (parse_github_repo(text) for text in found) if repo]


PORT_WORD_SKIP = {"game", "games", "port", "recomp", "recompiled", "decomp", "launcher", "win64", "win32",
                  "native", "edition", "remastered", "collection", "the"}


def _port_words(folder, exes=()):
    """Слова, по которым ссылку на GitHub можно узнать как ссылку на сам порт: из названия папки и .exe."""
    texts = [port_name_from_folder(folder)] + [os.path.splitext(os.path.basename(e))[0] for e in exes]
    words = set()
    for text in texts:
        for word in re.split(r"[^0-9a-zа-яё]+", text.casefold()):
            if len(word) >= 4 and not word.isdigit() and word not in PORT_WORD_SKIP:
                words.add(word)
    return words


def _repo_matches(repo, words):
    name = re.sub(r"[^0-9a-z]+", "", repo.split("/", 1)[1].casefold())
    return any(word in name for word in words)


def _port_exes(folder):
    """Файлы .exe в папке порта, которые могут запускать игру, — лучшие первыми (пути относительно папки)."""
    found, seen = [], 0
    for root, dirs, names in os.walk(folder):
        rel = os.path.relpath(root, folder)
        depth = 0 if rel == "." else rel.count(os.sep) + 1
        dirs[:] = [] if depth >= PORT_SCAN_DEPTH else sorted(
            d for d in dirs if not d.startswith(".") and d.lower() not in PORT_SKIP_DIRS)
        seen += len(names)
        for name in names:
            if name.lower().endswith(".exe") and not PORT_JUNK_EXE_RE.search(name):
                found.append((depth, os.path.normpath(os.path.join(rel, name)) if depth else name))
        if seen > PORT_SCAN_FILES:
            break
    words = [w.casefold() for w in re.split(r"\W+", port_name_from_folder(folder)) if len(w) >= 3]

    def rank(item):
        # Лаунчер — первым: у игр с дисков он обычно сам предлагает одиночную игру, сеть и дополнения
        # (Call of Duty: CoDSP, CoDMP, CoDUOSP… и Launcher.exe над ними)
        depth, path = item
        stem = os.path.splitext(os.path.basename(path))[0].casefold()
        minor = bool(PORT_MINOR_EXE_RE.search(stem))
        return (minor, not (PORT_LAUNCHER_EXE_RE.search(stem) and not minor), depth, -sum(w in stem for w in words),
                path.casefold())

    return [path for _, path in sorted(found, key=rank)][:PORT_EXES_LIMIT]


def scan_port_folder(folder, hint=True):
    """Одна папка порта: {"name", "folder", "exes": [пути .exe относительно папки], "repo": подсказка или None}.
    None — запускать в ней нечего. Ничего не запускается: только список файлов и чтение файлов порта.
    hint=False — без поиска ссылки на GitHub (он читает и сами .exe — это для фонового потока)."""
    folder = os.path.normpath(folder)
    exes = _port_exes(folder)
    if not exes:
        return None
    return {"name": port_name_from_folder(folder), "folder": folder, "exes": exes,
            "repo": _port_repo_hint(folder, exes) if hint else None}


def scan_ports_root(root, known_folders=(), hint=True):
    """Папка, в которой у каждой игры своя папка: {"found": [игры], "empty": [имена папок без .exe],
    "known": сколько уже в списке}. Сама папка тоже считается игрой, если .exe лежат прямо в ней.
    hint=False — без поиска ссылки на GitHub (для дисковых игр он не нужен)."""
    root = os.path.normpath(root)
    known = {os.path.normcase(os.path.normpath(f)) for f in known_folders}
    found, empty, already = [], [], 0
    try:
        entries = sorted(os.listdir(root), key=natural_key)
    except OSError as e:
        raise OSError(f"папка не открылась: {e}") from None
    folders = [os.path.join(root, e) for e in entries if os.path.isdir(os.path.join(root, e)) and not e.startswith(".")]
    if any(name.lower().endswith(".exe") and not PORT_JUNK_EXE_RE.search(name) for name in entries):
        folders.insert(0, root)
    for folder in folders:
        if os.path.normcase(folder) in known:
            already += 1
            continue
        port = scan_port_folder(folder, hint=hint)
        if port:
            found.append(port)
        else:
            empty.append(os.path.basename(folder))
    log.info("Папка с играми: найдено %d, без файлов запуска %d, уже в списке %d", len(found), len(empty), already)
    return {"found": found, "empty": empty, "known": already}


ERROR_ELEVATION_REQUIRED = 740  # Windows: «Запрошенная операция требует повышения»


def _file_fingerprint(path):
    """Размер, время изменения и SHA-256 файла — по ним видно, что файл запуска порта поменялся."""
    stat = os.stat(path)
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return {"size": stat.st_size, "mtime": int(stat.st_mtime), "sha256": digest.hexdigest()}


def port_exe_path(port):
    """Полный путь к файлу запуска порта. OSError — файл указывает за пределы папки порта (так не запускаем)."""
    folder = os.path.normpath(port["folder"])
    path = os.path.normpath(os.path.join(folder, port["exe"]))
    try:
        inside = os.path.commonpath([os.path.normcase(folder), os.path.normcase(path)]) == os.path.normcase(folder)
    except ValueError:  # разные диски
        inside = False
    if not inside or not path.lower().endswith(".exe"):
        raise OSError("файл запуска лежит не в папке порта — такой файл программа не запускает")
    return path


def port_fingerprint(port):
    """Отпечаток файла запуска (при добавлении порта). Вызывается в фоновом потоке."""
    return _file_fingerprint(port_exe_path(port))


def check_port_exe(port):
    """Можно ли запускать порт: {"state": ok | changed | missing, "fingerprint": новый отпечаток или None}.
    changed — файл запуска не тот, что был при добавлении (обновили или подменили). Вызывается в фоновом потоке."""
    path = port_exe_path(port)
    if not os.path.isfile(path):
        return {"state": "missing", "fingerprint": None}
    old = port.get("fingerprint") or {}
    stat = os.stat(path)
    if old.get("sha256") and old.get("size") == stat.st_size and old.get("mtime") == int(stat.st_mtime):
        return {"state": "ok", "fingerprint": old}
    new = _file_fingerprint(path)
    same = bool(old.get("sha256")) and hmac.compare_digest(new["sha256"], old["sha256"])
    return {"state": "ok" if same else "changed", "fingerprint": new}


def launch_port(port):
    """Запустить порт или дисковую игру: выбранный .exe из её папки, без параметров и без командной строки
    Windows. Просит игра права администратора — Windows спросит пользователя, как при обычном запуске.

    Игра для эмулятора — тот же запуск эмулятора, только с параметрами: образ игры и ключи «сразу в игру»
    (emulator_args). Параметры передаются самой программе списком, без командной строки Windows: никакая
    строка в них не станет второй командой."""
    import subprocess

    path = port_exe_path(port)
    if not os.path.isfile(path):
        raise OSError("файла запуска больше нет — порт перенесли или удалили" if not is_emu(port) else
                      "эмулятора больше нет на месте — его перенесли или удалили. Укажите новый: «Изменить…»")
    args = emulator_args(port) if is_emu(port) else []
    env = dict(os.environ)
    for name in list(env):  # настройки Qt и сборки программы порту не нужны — у него могут быть свои
        if name.startswith(("QT_", "QML", "_PYI", "_MEI", "PYTHON")):
            env.pop(name)
    if getattr(sys, "frozen", False):
        env["PATH"] = os.pathsep.join(p for p in env.get("PATH", "").split(os.pathsep)
                                      if not same_path(p, RESOURCE_DIR))
    kernel32, old_dir = None, None
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        # Собранная программа ищет свои библиотеки в своей папке (SetDllDirectory), и запущенная игра это
        # унаследовала бы — на время запуска возвращаем обычный поиск библиотек Windows
        import ctypes
        kernel32 = ctypes.windll.kernel32
        buffer = ctypes.create_unicode_buffer(32768)
        old_dir = buffer.value if kernel32.GetDllDirectoryW(32768, buffer) else None
        kernel32.SetDllDirectoryW(None)
    elevated = False
    try:
        subprocess.Popen([path] + args, cwd=os.path.dirname(path), env=env, close_fds=True,
                         creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    except OSError as e:
        if getattr(e, "winerror", None) != ERROR_ELEVATION_REQUIRED:
            raise
        # Игре нужны права администратора (так часто у старых игр с дисков) — просим их у Windows: она сама
        # покажет окно подтверждения, и без «Да» пользователя ничего не запустится. Параметры — те же
        os.startfile(path, "runas", subprocess.list2cmdline(args), os.path.dirname(path))
        elevated = True
    finally:
        if kernel32 is not None:
            kernel32.SetDllDirectoryW(old_dir)
    if is_emu(port):  # полный путь с именем пользователя — нет, только имена файлов
        discs = game_discs(port)
        disc = next((f", диск {i} из {len(discs)}" for i, d in enumerate(discs, 1)
                     if len(discs) > 1 and same_path(d, port.get("rom"))), "")
        log.info("Запуск «%s»: %s, образ %s%s%s", port["name"], os.path.basename(path),
                 os.path.basename(port.get("rom") or ""), disc, " — с правами администратора" if elevated else "")
        return
    log.info("Запуск «%s»: %s%s", port["name"], os.path.basename(path),  # полный путь с именем пользователя — нет
             " — с правами администратора, по запросу самой игры" if elevated else "")


def running_programs():
    """Полные пути запущенных программ (в нижнем регистре) — чтобы считать время в портах и дисковых играх.

    Только читает список процессов Windows: ничего не открывает на запись и ничем не управляет. Программы,
    путь которых Windows не отдаёт (системные), пропускаются. Не Windows — пустой список."""
    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.windll.kernel32
    query_limited = 0x1000  # PROCESS_QUERY_LIMITED_INFORMATION: только сведения, без доступа к памяти процесса
    count = 1024
    while True:
        pids = (wintypes.DWORD * count)()
        got = wintypes.DWORD()
        if not kernel32.K32EnumProcesses(pids, ctypes.sizeof(pids), ctypes.byref(got)):
            return []
        if got.value < ctypes.sizeof(pids):
            break
        count *= 2
    paths = []
    buffer = ctypes.create_unicode_buffer(32768)
    for pid in pids[:got.value // ctypes.sizeof(wintypes.DWORD)]:
        if not pid:
            continue
        handle = kernel32.OpenProcess(query_limited, False, pid)
        if not handle:
            continue
        try:
            size = wintypes.DWORD(len(buffer))
            if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                paths.append(os.path.normcase(buffer.value[:size.value]))
        finally:
            kernel32.CloseHandle(handle)
    return paths


def folder_running(folder, programs):
    """Запущена ли какая-нибудь программа из папки игры (сама игра, её лаунчер или то, что он запустил)."""
    return bool(folder_programs(folder, programs))


_PROC_API = None


def _proc_api():
    """Функции Windows для списка процессов — в своей копии kernel32, чтобы не задеть настройки ctypes
    в остальной программе."""
    global _PROC_API
    if _PROC_API is not None:
        return _PROC_API
    import ctypes
    from ctypes import wintypes

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", wintypes.LONG), ("dwFlags", wintypes.DWORD),
                    ("szExeFile", wintypes.WCHAR * 260)]

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    HANDLE, DWORD, BOOL = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL
    entry_ptr = ctypes.POINTER(PROCESSENTRY32W)
    for func, args, res in ((k.CreateToolhelp32Snapshot, [DWORD, DWORD], HANDLE),
                            (k.Process32FirstW, [HANDLE, entry_ptr], BOOL),
                            (k.Process32NextW, [HANDLE, entry_ptr], BOOL),
                            (k.OpenProcess, [DWORD, BOOL, DWORD], HANDLE),
                            (k.QueryFullProcessImageNameW, [HANDLE, DWORD, wintypes.LPWSTR, ctypes.POINTER(DWORD)],
                             BOOL),
                            (k.CloseHandle, [HANDLE], BOOL)):
        func.argtypes, func.restype = args, res
    _PROC_API = {"ctypes": ctypes, "wintypes": wintypes, "kernel32": k, "PROCESSENTRY32W": PROCESSENTRY32W}
    return _PROC_API


def running_processes():
    """Все запущенные процессы: [(номер, номер родителя, имя файла, полный путь или "")] — имя и путь в нижнем
    регистре. Чтобы считать время в портах и дисковых играх.

    Список — снимок Windows (CreateToolhelp32Snapshot): в нём есть все процессы, даже те, чей путь Windows не
    отдаёт, — у них путь "". Только читает сведения: ничего не открывает на запись и ничем не управляет.
    Список не прочитался — OSError (а не пустой список: по пустому все игры сочлись бы закрытыми)."""
    if sys.platform != "win32":
        return []
    api = _proc_api()
    ctypes, wintypes, kernel32 = api["ctypes"], api["wintypes"], api["kernel32"]
    snapshot = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
    if not snapshot or snapshot == wintypes.HANDLE(-1).value:
        raise OSError(f"Windows не отдала список процессов (код {ctypes.get_last_error()})")
    entries = []
    try:
        entry = api["PROCESSENTRY32W"]()
        entry.dwSize = ctypes.sizeof(entry)
        ok = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            entries.append((int(entry.th32ProcessID), int(entry.th32ParentProcessID), entry.szExeFile.lower()))
            ok = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    if not entries:
        raise OSError("Windows отдала пустой список процессов")
    query_limited = 0x1000  # PROCESS_QUERY_LIMITED_INFORMATION: только сведения, без доступа к памяти процесса
    buffer = ctypes.create_unicode_buffer(32768)
    result = []
    for pid, ppid, name in entries:
        path = ""
        handle = kernel32.OpenProcess(query_limited, False, pid) if pid else None
        if handle:
            try:
                size = wintypes.DWORD(len(buffer))
                if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                    path = os.path.normcase(buffer.value[:size.value])
            finally:
                kernel32.CloseHandle(handle)
        result.append((pid, ppid, name, path))
    return result


def track_game_processes(folder, exe, processes, tracked):
    """Процессы игры для подсчёта времени: обновляет и возвращает tracked {номер процесса: имя файла}.

    Процесс игры — программа из папки игры, а ещё (если Windows не отдаёт её путь) программа с тем же именем, что
    файл запуска. Найденный процесс считается, пока он жив — под тем же номером и с тем же именем, — даже если
    Windows вдруг перестала отдавать его путь. Программа с тем же именем, но из другой папки игрой считается,
    только если это тот же самый файл (другой путь к той же папке). По номеру родителя не ищем: Windows его не
    обновляет, и давно запущенная программа, чей родитель закрылся, «становилась» ребёнком игры, получившей
    тот же номер (так в игру попадали python.exe и сама эта программа). Себя не считаем никогда."""
    prefix = os.path.normcase(os.path.normpath(folder)).rstrip(os.sep) + os.sep
    alive = {pid: name for pid, _, name, _ in processes}
    own = os.getpid()
    for pid, name in list(tracked.items()):
        if alive.get(pid) != name:  # закрылся (номер мог достаться другой программе — сверяем и имя)
            del tracked[pid]
    exe_name = os.path.basename(exe or "").lower()
    exe_path = os.path.join(folder, exe or "")
    for pid, _, name, path in processes:
        if pid in tracked or not pid or pid == own:
            continue
        if path:
            if path.startswith(prefix):
                tracked[pid] = name
            elif exe_name and name == exe_name:
                try:
                    if os.path.samefile(path, exe_path):
                        tracked[pid] = name
                except OSError:
                    pass
        elif exe_name and name == exe_name:
            tracked[pid] = name
    return tracked


def folder_programs(folder, programs):
    """Имена запущенных программ из папки игры (только имена файлов, без пути с именем пользователя) — для журнала:
    по ним видно, что именно программа считала игрой."""
    prefix = os.path.normcase(os.path.normpath(folder)).rstrip(os.sep) + os.sep
    return sorted({os.path.basename(path) for path in programs if path.startswith(prefix)})


def playtime_text(seconds):
    """«2 ч 15 мин», «45 мин», «меньше минуты»."""
    minutes = int(seconds // 60)
    if minutes < 1:
        return "меньше минуты"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} ч {minutes} мин" if hours and minutes else f"{hours} ч" if hours else f"{minutes} мин"


class PortLibrary:
    """Порты в ports.json (или дисковые игры в discs.json, игры для эмуляторов в emulators.json, игры XBOX
    в xbox.json): [{"id", "name", "folder", "exe" (путь относительно папки), "repo" («автор/проект» или ""),
    "fingerprint", "installed_tag", "latest", "checked", "about", "added", "kind" (port | disc | emu | xbox)}, ...]

    У игры для эмулятора folder и exe — папка и файл запуска эмулятора, а ещё "rom" (образ игры), "args"
    (параметры запуска, {rom} — место образа), "system" и "emulator" (ключи EMU_SYSTEMS и EMULATORS).
    У игры XBOX запускать на ПК нечего: folder и exe пустые, зато есть "game_pass"."""

    def __init__(self, path=PORTS_FILE, kind="port"):
        self.path = path
        self.kind = kind
        self.ports = []

    def load(self):
        """Загружает список. Возвращает сообщение для пользователя или None."""
        name = os.path.basename(self.path)
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            return None
        except (json.JSONDecodeError, OSError) as e:
            broken = self.path + ".broken"
            try:
                os.replace(self.path, broken)
            except OSError:
                pass
            return f"Файл {name} повреждён ({e}). Он сохранён как {os.path.basename(broken)}, список начат заново."
        launchable = self.kind != "xbox"
        self.ports = [p for p in data if isinstance(p, dict) and p.get("id") and p.get("name")
                      and (not launchable or (p.get("folder") and p.get("exe")))] if isinstance(data, list) else []
        for port in self.ports:
            port["kind"] = self.kind  # по kind рулетка знает, на какой вкладке открыть выпавшую игру
            if not launchable:
                port["folder"], port["exe"] = "", ""  # у игры XBOX нечего запускать на ПК — и чужое не запустится
            elif self.kind == "emu":
                _clean_emu_game(port)
        return None

    def save(self):
        save_json(self.path, self.ports)

    def find(self, port_id):
        return next((p for p in self.ports if p["id"] == port_id), None)

    def unique_name(self, name, skip=None):
        """Название, которого ещё нет в этом списке: обложки хранятся по названию (без знаков, как имя файла),
        поэтому «A: B» и «A B» — одно и то же название."""
        base, n = title_name(name) or "Игра", 1
        taken = {clean_name(p["name"]).casefold() for p in self.ports if p is not skip}
        result = base
        while clean_name(result).casefold() in taken:
            n += 1
            result = f"{base} ({n})"
        return result

    def folders(self):
        return [p["folder"] for p in self.ports]

    def add(self, name, folder, exe, repo="", fingerprint=None, **extra):
        """extra — поля игры для эмулятора (rom, args, system, emulator) или XBOX (game_pass, appid)."""
        port = {"id": secrets.token_hex(8), "name": self.unique_name(name),
                "folder": os.path.normpath(folder) if folder else "",
                "exe": exe, "repo": repo or "", "fingerprint": fingerprint or {}, "installed_tag": "",
                "latest": None, "checked": 0, "about": None, "added": int(time.time()), "kind": self.kind}
        port.update(extra)
        self.ports.append(port)
        return port

    def remove(self, port):
        self.ports.remove(port)


def is_port(game):
    """Игра из своих списков — «Нативные ИИ порты», «Дисковые игры», «Эмуляторы», «Игры XBOX» (у игр Steam поля
    exe нет; у игр XBOX оно пустое: запускать на ПК нечего)."""
    return bool(game) and "exe" in game


def is_disc(game):
    """Игра из «Дисковых игр»."""
    return is_port(game) and game.get("kind") == "disc"


def is_emu(game):
    """Игра из «Эмуляторов»: запускается эмулятором, сразу в игру."""
    return is_port(game) and game.get("kind") == "emu"


def is_xbox(game):
    """Игра из «Игр XBOX»: куплена на консоли, на ПК её не запустить."""
    return is_port(game) and game.get("kind") == "xbox"


def port_has_update(port):
    latest = (port.get("latest") or {}).get("tag")
    return bool(latest and port.get("installed_tag") and latest != port["installed_tag"])


def markdown_to_text(text):
    """Описание релиза с GitHub (Markdown) — обычным текстом: без картинок, ссылок-разметки и HTML."""
    text = re.sub(r"<!--.*?-->", "", text or "", flags=re.DOTALL)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"^\s{0,3}#{1,6}\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*[-*+]\s+", "• ", text, flags=re.MULTILINE)
    text = re.sub(r"\*\*|__|~~|`{1,3}", "", html.unescape(text))
    return re.sub(r"\n{3,}", "\n\n", text.replace("\r", "")).strip()


def _github(path, **params):
    """Ответ открытого API GitHub или None — нет такого (404). Лимит без входа исчерпан — GitHubLimit."""
    response = requests.get(GITHUB_API_URL + path, headers=GITHUB_HEADERS, params=params or None,
                            timeout=REQUEST_TIMEOUT)
    if response.status_code == 404:
        return None
    if response.status_code in (403, 429) and response.headers.get("X-RateLimit-Remaining") == "0":
        reset = int(response.headers.get("X-RateLimit-Reset") or 0)
        minutes = max(1, round((reset - time.time()) / 60)) if reset else 60
        raise GitHubLimit(f"GitHub без входа отвечает не больше чем на 60 проверок в час — следующая "
                          f"примерно через {minutes} мин.")
    response.raise_for_status()
    return response.json()


def _release_page(repo, url, fallback):
    """Адрес страницы релиза — только на github.com, иначе страница релизов проекта."""
    return url if isinstance(url, str) and url.startswith(f"https://github.com/{repo}/") else \
        f"https://github.com/{repo}/{fallback}"


class GitHubMissing(ServiceBusy):
    """Такого проекта на GitHub нет (или он закрыт). Текст — для пользователя."""


PORT_HISTORY_FETCH = 15  # сколько последних релизов берём одним запросом
PORT_HISTORY_MAX = 40  # и сколько храним в ports.json — старые релизы с GitHub могут и удалить


def _release_item(repo, data):
    return {"tag": str(data.get("tag_name") or ""), "title": clean_name(data.get("name") or "")[:120],
            "url": _release_page(repo, data.get("html_url"), "releases"),
            "published": str(data.get("published_at") or data.get("created_at") or "")[:10],
            "notes": markdown_to_text(data.get("body"))[:PORT_NOTES_MAX], "prerelease": bool(data.get("prerelease"))}


def fetch_port_releases(repo):
    """Версии порта на GitHub одним запросом: {"latest": релиз или None, "history": [релизы, новые первыми]}.
    Релиз — {"tag", "title", "url", "published", "notes", "prerelease"}. Последней считается свежая обычная
    версия; если есть только предварительные — свежая из них. Релизов нет — берём метку (tag). Проекта нет —
    GitHubMissing. Вызывается в фоновом потоке."""
    items = _github(f"/repos/{repo}/releases", per_page=PORT_HISTORY_FETCH)
    if items is None:
        raise GitHubMissing(f"проекта {repo} на GitHub нет — проверьте ссылку")
    history = [_release_item(repo, data) for data in items
               if isinstance(data, dict) and not data.get("draft") and data.get("tag_name")]
    latest = next((r for r in history if not r["prerelease"]), history[0] if history else None)
    if latest is None:
        tags = _github(f"/repos/{repo}/tags", per_page=1) or []
        if tags and tags[0].get("name"):
            latest = {"tag": str(tags[0]["name"]), "title": "", "url": f"https://github.com/{repo}/tags",
                      "published": "", "notes": "", "prerelease": False}
    return {"latest": latest, "history": history}


def merge_port_history(old, new):
    """История версий порта: новые сведения с GitHub поверх сохранённых — так в ней остаются и версии, которые
    уже ушли из последних PORT_HISTORY_FETCH. Новые версии первыми, не больше PORT_HISTORY_MAX."""
    by_tag = {item["tag"]: item for item in old or [] if isinstance(item, dict) and item.get("tag")}
    for item in new or []:
        by_tag[item["tag"]] = dict(item)
    history = sorted(by_tag.values(), key=lambda r: (r.get("published") or "", natural_key(r["tag"])), reverse=True)
    return history[:PORT_HISTORY_MAX]


def fetch_port_about(repo):
    """Описание проекта порта на GitHub: {"repo" — как он записан на GitHub, "description", "homepage", "stars",
    "fetched"}. Проекта нет — GitHubMissing. Вызывается в фоновом потоке; им же проверяется ссылка в «Изменить…»."""
    data = _github(f"/repos/{repo}")
    if data is None:
        raise GitHubMissing(f"проекта {repo} на GitHub нет — проверьте ссылку")
    homepage = data.get("homepage") or ""
    return {"repo": parse_github_repo(str(data.get("full_name") or "")) or repo,
            "description": clean_name(data.get("description") or "")[:500],
            "homepage": homepage if homepage.startswith("https://") else "",
            "stars": int(data.get("stargazers_count") or 0), "fetched": int(time.time())}


PORT_SEARCH_RESULTS = 8
# По этим словам в имени или описании проекта видно, что это порт игры, а не программа с похожим названием
PORT_PROJECT_RE = re.compile(r"\b(ports?|pc[ -]?port|native|recomp\w*|decomp\w*|reimplementation|source port|"
                             r"engine|remake|reverse[- ]engineer\w*)\b", re.IGNORECASE)


def search_port_repos(name):
    """Проекты на GitHub, похожие на порт, — для кнопки «Найти на GitHub»: [{"repo", "description", "stars"}].
    Сначала проекты, по имени и описанию похожие на порт игры («native PC port», «recompiled»), потом остальные.
    Программа ничего не выбирает сама — выбирает пользователь."""
    words = [w for w in re.split(r"[^0-9A-Za-zА-Яа-яЁё]+", name or "") if w]
    if not words:
        return []
    if all(len(w) <= 2 for w in words):
        words = ["".join(words)]  # «P T» → «PT»: однобуквенные слова GitHub не ищет
    terms = " ".join(words)
    seen, found = set(), []
    # Два запроса: с «port» — находит порты, без — проекты, которые так себя не называют
    for query in (f"{terms} port in:name,description", f"{terms} in:name,description"):
        data = _github("/search/repositories", q=query, per_page=PORT_SEARCH_RESULTS * 2) or {}
        for item in data.get("items") or []:
            repo = parse_github_repo(str(item.get("full_name") or ""))
            if not repo or repo.lower() in seen:
                continue
            seen.add(repo.lower())
            found.append({"repo": repo, "description": clean_name(item.get("description") or "")[:160],
                          "stars": int(item.get("stargazers_count") or 0), "fork": bool(item.get("fork"))})
    name_words = [w.casefold() for w in words if len(w) >= 2]

    def rank(item):
        text = f"{item['repo'].split('/', 1)[1]} {item['description']}"
        named = re.sub(r"[^0-9a-z]+", "", item["repo"].split("/", 1)[1].casefold())
        return (not PORT_PROJECT_RE.search(text.replace("-", " ").replace("_", " ")),
                not any(w in named for w in name_words), item["fork"], -item["stars"])

    found.sort(key=rank)
    log.info("Поиск порта на GitHub «%s»: найдено %d", terms, len(found))
    return [{k: v for k, v in item.items() if k != "fork"} for item in found[:PORT_SEARCH_RESULTS]]


def needs_russian(text):
    """Текст не на русском — его стоит перевести."""
    return bool(text) and not _is_russian(text)


def translate_port_text(text):
    """Описание с GitHub на русском или None — уже русское, перевод выключен или не получился."""
    if not text or not translation_enabled():
        return None
    translated, done = _to_russian(text)
    return translated if done else None


def check_ports_updates(ports, force=False):
    """Новые версии портов на GitHub: {"results": {id порта: {"latest", "history"} или {"error": текст}},
    "limit": текст или None}. Без force — только порты, которые не проверялись PORT_CHECK_EVERY.
    Вызывается в фоновом потоке."""
    results, limit, now = {}, None, time.time()
    for port in ports:
        repo = port.get("repo")
        if not repo or (not force and now - (port.get("checked") or 0) < PORT_CHECK_EVERY):
            continue
        try:
            results[port["id"]] = fetch_port_releases(repo)
        except GitHubLimit as e:
            limit = str(e)
            break
        except (GitHubMissing, requests.RequestException, ValueError, TypeError, KeyError, IndexError) as e:
            results[port["id"]] = {"error": str(e).split("?", 1)[0][:200]}
    log.info("Обновления портов: проверено %d%s", len(results), f" — {limit}" if limit else "")
    return {"results": results, "limit": limit}


# Имена из других частей core — в конце модуля: функции берут их только при вызове, а так части
# могут ссылаться друг на друга
from .emulators import (
    _clean_emu_game, emulator_args, game_discs
)  # noqa: E402
from .translate import (
    _is_russian, _to_russian, translation_enabled
)  # noqa: E402
