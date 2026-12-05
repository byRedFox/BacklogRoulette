"""Снимки экрана: клавиша, кнопка Share геймпада, захват окна.

Часть пакета core (раньше — один файл core.py)."""

import os
import subprocess
import sys
import threading
import time
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps

from ._base import (
    BASE_DIR, DEFAULT_SETTINGS, RESOURCE_DIR, load_settings, log
)

# --- Снимки экрана в портах и дисковых играх ------------------------------------
# По клавише (её выбирают в настройках) — снимок окна игры: PNG в папке screenshots рядом с программой, по папке
# на игру, и строка в записи сессии в «Заметках и Скриншотах» (там же их можно удалить — вместе с файлами).
# Клавиша регистрируется в Windows (RegisterHotKey) только
# пока идёт игра, запущенная из программы: программа узнаёт лишь о нажатии этой одной клавиши — остальные она не
# видит. Снимается только окно, которое сейчас впереди, и только если это окно запущенной игры. Поверх игры ничего
# не рисуется: о снимке говорит свой щелчок затвора.
SCREENSHOTS_DIR = os.path.join(BASE_DIR, "screenshots")
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x4000
VK_TAB, VK_ESCAPE, VK_F4, VK_F12, VK_SNAPSHOT, VK_PAUSE, VK_SCROLL = 0x09, 0x1B, 0x73, 0x7B, 0x2C, 0x13, 0x91
# Одной клавишей без Ctrl/Alt можно назначить только такие — иначе, пока идёт игра, клавиша перестала бы
# печатать во всех программах. F12 одна — нельзя: Windows бережёт её для отладчика
SOLO_HOTKEYS = (set(range(0x70, 0x88)) - {VK_F12}) | {VK_SNAPSHOT, VK_PAUSE, VK_SCROLL}
HOTKEY_NAMES = {VK_SNAPSHOT: "Print Screen", VK_PAUSE: "Pause", VK_SCROLL: "Scroll Lock"}
SCREENSHOT_SAVING_MAX = 3  # столько снимков сразу может ждать записи на диск (4K-кадр в памяти — 33 МБ)


class ScreenshotError(Exception):
    """Снимок не получился. Текст — для пользователя."""


def screenshot_hotkey(settings=None):
    """Выбранная клавиша снимка: {"vk", "mods", "text"}. Испорченная запись в settings.json — по умолчанию."""
    hotkey = (settings if settings is not None else load_settings()).get("screenshot_hotkey")
    default = DEFAULT_SETTINGS["screenshot_hotkey"]
    if not isinstance(hotkey, dict):
        return dict(default)
    vk, mods, text = hotkey.get("vk"), hotkey.get("mods"), hotkey.get("text")
    if not (isinstance(vk, int) and isinstance(mods, int) and isinstance(text, str)) or hotkey_problem(vk, mods):
        return dict(default)
    return {"vk": vk, "mods": mods & (MOD_ALT | MOD_CONTROL | MOD_SHIFT), "text": text[:40]}


def hotkey_problem(vk, mods):
    """Почему клавишу нельзя назначить на снимок, или "" — можно."""
    if not 0 < vk < 0xFF:
        return "эту клавишу Windows не различает — выберите другую"
    if vk == VK_F12 and not mods:
        return "F12 одну Windows бережёт для отладчика — возьмите её с Ctrl, Alt или Shift"
    if vk in (VK_TAB, VK_ESCAPE) or (vk == VK_F4 and mods & MOD_ALT):
        return "это сочетание занято самой Windows"
    if not mods and vk not in SOLO_HOTKEYS:
        return ("одной клавишей можно назначить только F1–F11, F13–F24, Print Screen, Pause или Scroll Lock: "
                "иначе, пока идёт игра, клавиша перестанет печатать во всех программах. Добавьте Ctrl или Alt")
    if mods == MOD_SHIFT and vk not in SOLO_HOTKEYS:
        return "Shift с буквой или цифрой — это просто заглавный знак. Добавьте Ctrl или Alt"
    return ""


def screenshot_file(image):
    """Полный путь снимка из заметки — только PNG внутри папки screenshots, иначе None. Записанное в файл заметки
    программа открывает только так: чужой путь (например, к программе) из испорченного файла не откроется."""
    if not isinstance(image, str) or not image:
        return None
    path = os.path.normpath(os.path.join(BASE_DIR, image))
    root = os.path.normcase(os.path.normpath(SCREENSHOTS_DIR)) + os.sep
    if not os.path.normcase(path).startswith(root) or not path.lower().endswith(".png"):
        return None
    return path


def screenshot_folder(game):
    """Папка снимков игры — по тому же имени, что и файл её заметки."""
    return os.path.join(SCREENSHOTS_DIR, note_keys(game)[0])


def delete_screenshot(image):
    """Удалить файл снимка из заметки — по просьбе пользователя («Удалить скриншоты», Del в просмотре). Удаляется
    только то, что пропускает screenshot_file: PNG внутри папки screenshots; чужой путь из испорченного файла
    заметки не трогается. Файла уже нет — ничего страшного. Не удалился (открыт в другой программе) — OSError."""
    path = screenshot_file(image)
    if not path:
        log.warning("Снимок не удалён: путь в заметке не из папки screenshots")
        return
    try:
        os.remove(path)
    except FileNotFoundError:
        return
    log.info("Снимок удалён: %s", os.path.relpath(path, BASE_DIR))


def new_screenshot_path(game):
    """Имя для нового снимка — дата и время; файл сразу занимается, чтобы два снимка за секунду не совпали."""
    folder = screenshot_folder(game)
    os.makedirs(folder, exist_ok=True)
    base = time.strftime("%Y-%m-%d %H-%M-%S")
    for i in range(1, 100):
        path = os.path.join(folder, f"{base}.png" if i == 1 else f"{base} ({i}).png")
        try:
            with open(path, "xb"):
                return path
        except FileExistsError:
            continue
    raise OSError("не получилось придумать имя файла для снимка")


def save_screenshot(path, width, height, data):
    """Кадр (BGRA из capture_window) — в PNG. В фоновом потоке. Возвращает путь для заметки: screenshots/…/….png."""
    try:
        Image.frombuffer("RGB", (width, height), data, "raw", "BGRX", 0, 1).save(path, "PNG", compress_level=3)
    except BaseException:
        try:
            os.remove(path)  # занятый пустой файл не оставляем
        except OSError:
            pass
        raise
    log.info("Снимок %dx%d: %s (%.1f МБ)", width, height, os.path.relpath(path, BASE_DIR),
             os.path.getsize(path) / 1024 / 1024)
    return os.path.relpath(path, BASE_DIR).replace(os.sep, "/")


def attach_screenshot(note, session_id, image):
    """Снимок — в запись сессии session_id; её нет (первый снимок за игру или запись удалили) — в новую запись
    с сегодняшней датой. Возвращает номер записи — следующие снимки этой игры пойдут туда же."""
    session = next((s for s in note["sessions"] if s["id"] == session_id), None) if session_id else None
    if session is None:
        session = new_session()
        note["sessions"].append(session)
    session["images"].append(image)
    return session["id"]


# --- Снимки кнопкой Share геймпада Xbox -------------------------------------------
# Кнопку Share штатный способ Windows (XInput) программам не отдаёт. Её видит библиотека SDL (на ней работают
# Steam и многие эмуляторы) через Raw Input Windows. Пока идёт игра, запущенная из программы, кнопку читает
# отдельный маленький процесс (gamepad_share.py): внутри окна программы Raw Input делить с Qt и браузером, и нажатия
# до SDL не доходили. Процесс — это сама программа (в сборке — BacklogRoulette.exe --gamepad-share, из исходников —
# python -I gamepad_share.py), без оболочки, только читает геймпад и сообщает о нажатиях строками; программа делает
# тот же снимок, что по клавише, со своим щелчком затвора. Вибрацию, подсветку, настройки Windows и Game Bar никто
# не трогает. SDL2.dll — только своя: из папки программы (в сборке) или из пакета pysdl2-dll.
GAMEPAD_LINE_MAX = 400  # строка от процесса длиннее — обрезается (в журнал — не больше)


def sdl_library():
    """Папка со своей SDL2.dll или "" — её нет. В сборке — _sdl2 внутри программы, из исходников — пакет pysdl2-dll."""
    if sys.platform != "win32":
        return ""
    if getattr(sys, "frozen", False):
        folder = os.path.join(RESOURCE_DIR, "_sdl2")
    else:
        try:
            import sdl2dll
            folder = sdl2dll.get_dllpath()
        except (ImportError, AttributeError, OSError):
            return ""
    return folder if folder and os.path.isfile(os.path.join(folder, "SDL2.dll")) else ""


def gamepad_share_command():
    """Чем запустить процесс чтения геймпада: сама сборка с ключом или python -I gamepad_share.py в папке программы."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--gamepad-share"]
    # gamepad_share.py лежит в папке программы — на уровень выше пакета core/
    script = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "gamepad_share.py")
    return [sys.executable, "-I", script] if os.path.isfile(script) else []


class GamepadShareWatcher:
    """Процесс, который ждёт нажатия Share на геймпадах Xbox, и поток, который его слушает. on_press(имя геймпада)
    и on_status(состояние) вызываются из этого потока: "ready" — SDL работает, "no_sdl" — SDL нет или
    не запустилась, "failed" — сбой."""

    def __init__(self, on_press, on_status):
        self.on_press, self.on_status = on_press, on_status
        self._stop = threading.Event()
        self._process = None
        self._thread = threading.Thread(target=self._run, name="gamepad-share", daemon=True)

    def start(self):
        self._thread.start()

    def stop(self, wait=0.0):
        """Закрыть процесс: сначала просьбой (закрыть его stdin), не послушался за секунду — завершить."""
        self._stop.set()
        process = self._process
        if process is not None and process.poll() is None:
            try:
                process.stdin.close()
            except OSError:
                pass
            threading.Thread(target=self._finish, args=(process,), name="gamepad-share-stop", daemon=True).start()
        if wait and self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(wait)

    @staticmethod
    def _finish(process):
        try:
            process.wait(1.5)
        except Exception:  # noqa: BLE001 — subprocess.TimeoutExpired
            process.kill()
            log.info("Кнопка Share геймпада: процесс не закрылся сам — завершён")

    def alive(self):
        return self._thread.is_alive()

    def _run(self):
        folder, command = sdl_library(), gamepad_share_command()
        if not folder or not command:
            log.info("Кнопка Share геймпада: библиотеки SDL нет (pip install pysdl2 pysdl2-dll) — только клавиша")
            self.on_status("no_sdl")
            return
        env = dict(os.environ, PYSDL2_DLL_PATH=folder, PYTHONIOENCODING="utf-8")
        try:
            self._process = subprocess.Popen(
                command + ["--parent", str(os.getpid())], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, env=env, cwd=os.path.dirname(command[-1]) if len(command) > 2 else None,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), close_fds=True)
        except OSError as e:
            log.warning("Кнопка Share геймпада: процесс не запустился (%s) — только клавиша", e)
            self.on_status("failed")
            return
        if self._stop.is_set():  # игру закрыли, пока процесс запускался
            self.stop()
        statuses = 0
        for raw in self._process.stdout:
            kind, _, text = raw.decode("utf-8", "replace").rstrip("\r\n").partition("\t")
            text = "".join(c if c.isprintable() else " " for c in text)[:GAMEPAD_LINE_MAX]
            if kind == "press":
                if not self._stop.is_set():
                    self.on_press(text)
            elif kind == "log":
                log.info("Кнопка Share геймпада: %s", text)
            elif kind == "ready":
                statuses += 1
                log.info("Кнопка Share геймпада: SDL %s слушает геймпады Xbox (отдельный процесс)", text)
                self.on_status("ready")
            elif kind in ("no_sdl", "failed"):
                statuses += 1
                log.warning("Кнопка Share геймпада: %s — только клавиша", text)
                self.on_status(kind)
        code = self._process.wait()
        if not self._stop.is_set():
            log.warning("Кнопка Share геймпада: процесс закрылся сам (код %s) — только клавиша", code)
            if not statuses:
                self.on_status("failed")


_WIN_API = None


def _win_api():
    """Функции Windows для клавиши и снимка — со своими описаниями аргументов (дескрипторы окон и картинок
    64-битные: без описаний ctypes обрезал бы их до 32 бит)."""
    global _WIN_API
    if _WIN_API is not None:
        return _WIN_API
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    HWND, HDC, INT, UINT, DWORD, BOOL = (wintypes.HWND, wintypes.HDC, ctypes.c_int, wintypes.UINT, wintypes.DWORD,
                                         wintypes.BOOL)
    for func, args, result in (
            (user32.GetForegroundWindow, [], HWND),
            (user32.GetWindowThreadProcessId, [HWND, ctypes.POINTER(DWORD)], DWORD),
            (user32.IsIconic, [HWND], BOOL),
            (user32.GetClientRect, [HWND, ctypes.POINTER(wintypes.RECT)], BOOL),
            (user32.GetWindowRect, [HWND, ctypes.POINTER(wintypes.RECT)], BOOL),
            (user32.GetClassNameW, [HWND, wintypes.LPWSTR, INT], INT),
            (user32.MonitorFromWindow, [HWND, DWORD], wintypes.HMONITOR),
            (user32.GetMonitorInfoW, [wintypes.HMONITOR, ctypes.c_void_p], BOOL),
            (user32.ClientToScreen, [HWND, ctypes.POINTER(wintypes.POINT)], BOOL),
            (user32.GetDC, [HWND], HDC),
            (user32.ReleaseDC, [HWND, HDC], INT),
            (user32.PrintWindow, [HWND, HDC, UINT], BOOL),
            (user32.RegisterHotKey, [HWND, INT, UINT, UINT], BOOL),
            (user32.UnregisterHotKey, [HWND, INT], BOOL),
            (gdi32.CreateCompatibleDC, [HDC], HDC),
            (gdi32.CreateCompatibleBitmap, [HDC, INT, INT], wintypes.HBITMAP),
            (gdi32.SelectObject, [HDC, wintypes.HGDIOBJ], wintypes.HGDIOBJ),
            (gdi32.BitBlt, [HDC, INT, INT, INT, INT, HDC, INT, INT, DWORD], BOOL),
            (gdi32.GetDIBits, [HDC, wintypes.HBITMAP, UINT, UINT, ctypes.c_void_p, ctypes.c_void_p, UINT], INT),
            (gdi32.DeleteObject, [wintypes.HGDIOBJ], BOOL),
            (gdi32.DeleteDC, [HDC], BOOL),
            (kernel32.OpenProcess, [DWORD, BOOL, DWORD], wintypes.HANDLE),
            (kernel32.QueryFullProcessImageNameW, [wintypes.HANDLE, DWORD, wintypes.LPWSTR, ctypes.POINTER(DWORD)],
             BOOL),
            (kernel32.CloseHandle, [wintypes.HANDLE], BOOL)):
        func.argtypes, func.restype = args, result

    class BITMAPINFO(ctypes.Structure):
        _fields_ = [("biSize", DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                    ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", DWORD),
                    ("biSizeImage", DWORD), ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                    ("biClrUsed", DWORD), ("biClrImportant", DWORD), ("bmiColors", DWORD * 4)]

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT), ("dwFlags", DWORD)]

    _WIN_API = {"ctypes": ctypes, "wintypes": wintypes, "user32": user32, "gdi32": gdi32, "kernel32": kernel32,
                "BITMAPINFO": BITMAPINFO, "MONITORINFO": MONITORINFO}
    return _WIN_API


def register_hotkey(hwnd, hotkey_id, vk, mods):
    """Клавиша снимка — Windows пришлёт окну hwnd сообщение WM_HOTKEY. False — занята другой программой."""
    if sys.platform != "win32":
        return False
    return bool(_win_api()["user32"].RegisterHotKey(hwnd, hotkey_id, mods | MOD_NOREPEAT, vk))


def unregister_hotkey(hwnd, hotkey_id):
    if sys.platform == "win32":
        _win_api()["user32"].UnregisterHotKey(hwnd, hotkey_id)


def foreground_window():
    """Окно, которое сейчас впереди, и полный путь его программы (в нижнем регистре): (окно, путь) или (None, "").
    Как и подсчёт времени, только читает сведения Windows о процессе — без доступа к его памяти."""
    if sys.platform != "win32":
        return None, ""
    api = _win_api()
    ctypes, wintypes, user32, kernel32 = api["ctypes"], api["wintypes"], api["user32"], api["kernel32"]
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None, ""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    handle = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return hwnd, ""
    try:
        buffer = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(buffer))
        if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return hwnd, os.path.normcase(buffer.value[:size.value])
        return hwnd, ""
    finally:
        kernel32.CloseHandle(handle)


def foreground_fullscreen():
    """Впереди окно другой программы во весь экран — игра в полноэкранном или «безрамочном» режиме, фильм. Тогда
    окно программы не выскакивает поверх. Только читает у Windows размер окна и экрана; рабочий стол не считается."""
    if sys.platform != "win32":
        return False
    api = _win_api()
    ctypes, wintypes, user32 = api["ctypes"], api["wintypes"], api["user32"]
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return False
    name = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(hwnd, name, 64)
    if name.value in ("Progman", "WorkerW", "Shell_TrayWnd"):
        return False  # рабочий стол и панель задач
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if pid.value == os.getpid():
        return False
    rect, info = wintypes.RECT(), api["MONITORINFO"]()
    info.cbSize = ctypes.sizeof(info)
    monitor = user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)) or not monitor \
            or not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
        return False
    screen = info.rcMonitor
    return (rect.left <= screen.left and rect.top <= screen.top and rect.right >= screen.right
            and rect.bottom >= screen.bottom)


def _grab(api, screen, width, height, draw):
    """Нарисовать кадр функцией draw(контекст) в картинку width×height и забрать её пиксели (BGRA сверху вниз)."""
    ctypes, gdi32 = api["ctypes"], api["gdi32"]
    memory = gdi32.CreateCompatibleDC(screen)
    bitmap = gdi32.CreateCompatibleBitmap(screen, width, height)
    if not memory or not bitmap:
        if bitmap:
            gdi32.DeleteObject(bitmap)
        if memory:
            gdi32.DeleteDC(memory)
        raise ScreenshotError("Windows не дала памяти под снимок")
    try:
        old = gdi32.SelectObject(memory, bitmap)
        drawn = draw(memory)
        gdi32.SelectObject(memory, old)
        if not drawn:
            return None
        info = api["BITMAPINFO"]()
        info.biSize = 40  # только заголовок, без таблицы цветов
        info.biWidth, info.biHeight = width, -height  # минус — строки сверху вниз, как у PNG
        info.biPlanes, info.biBitCount, info.biCompression = 1, 32, 0  # BI_RGB
        buffer = ctypes.create_string_buffer(width * height * 4)
        if gdi32.GetDIBits(screen, bitmap, 0, height, buffer, ctypes.byref(info), 0) != height:
            return None
        return buffer.raw
    finally:
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(memory)


def _is_black(data):
    """Кадр почти целиком чёрный — так выходит у игр в исключительном полноэкранном режиме."""
    return max(data[::997], default=0) < 12


FRAME_GRID = (64, 36)  # по скольким точкам сравниваются кадры
FRAME_ALIKE = 3.0  # средняя разница яркости (из 255), меньше которой кадры — один и тот же


def frame_sample(width, height, data):
    """Кадр в миниатюре — яркость в сетке 64×36 точек. По ней видно, что снимок тот же, что и прошлый (кадр
    «застыл»), даже если два способа съёмки отдали эту картинку чуть по-разному."""
    columns, rows = FRAME_GRID
    sample = bytearray()
    for row in range(rows):
        line = (row * height // rows + height // rows // 2) * width
        for column in range(columns):
            offset = (line + column * width // columns + width // columns // 2) * 4
            sample.append(data[offset + 1])  # зелёный — ближе всего к яркости
    return bytes(sample)


def frames_alike(first, second):
    return len(first) == len(second) and sum(abs(a - b) for a, b in zip(first, second)) / len(first) < FRAME_ALIKE


def capture_window(hwnd, window_first=False):
    """Снимок окна hwnd без рамки и заголовка — то, что видно на экране. Чёрный кадр — ещё раз через PrintWindow
    (так снимаются окна, которые рисует видеокарта). window_first — сразу через PrintWindow: экран отдал старый
    кадр. Возвращает (ширина, высота, пиксели BGRA)."""
    if sys.platform != "win32":
        raise ScreenshotError("снимки работают только в Windows")
    api = _win_api()
    ctypes, wintypes, user32 = api["ctypes"], api["wintypes"], api["user32"]
    if user32.IsIconic(hwnd):
        raise ScreenshotError("окно игры свёрнуто")
    rect = wintypes.RECT()
    if not user32.GetClientRect(hwnd, ctypes.byref(rect)):
        raise ScreenshotError("окно игры не отвечает на вопрос о размере")
    width, height = rect.right - rect.left, rect.bottom - rect.top
    if width < 16 or height < 16 or width * height > 8192 * 8192:
        raise ScreenshotError(f"странный размер окна игры: {width}×{height}")
    origin = wintypes.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(origin))
    screen = user32.GetDC(None)
    if not screen:
        raise ScreenshotError("Windows не дала снять экран")
    try:
        gdi32 = api["gdi32"]
        from_screen = (lambda dc: gdi32.BitBlt(dc, 0, 0, width, height, screen, origin.x, origin.y, 0x00CC0020))
        from_window = (lambda dc: user32.PrintWindow(hwnd, dc, 0x1 | 0x2))  # PW_CLIENTONLY | PW_RENDERFULLCONTENT
        first, second = (from_window, from_screen) if window_first else (from_screen, from_window)
        data = _grab(api, screen, width, height, first)
        if data is None or _is_black(data):
            again = _grab(api, screen, width, height, second)
            if again is not None and not _is_black(again):
                data = again
            elif data is not None:
                raise ScreenshotError("кадр получился чёрным — так бывает в исключительном полноэкранном режиме. "
                                      "Включите в настройках игры оконный или «безрамочный» режим")
        if data is None:
            raise ScreenshotError("Windows не отдала кадр окна игры")
        return width, height, data
    finally:
        user32.ReleaseDC(None, screen)


# Имена из других частей core — в конце модуля: функции берут их только при вызове, а так части
# могут ссылаться друг на друга
from .notes import (
    new_session, note_keys
)  # noqa: E402
