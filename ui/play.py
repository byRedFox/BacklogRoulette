"""Запуск игр: снимки экрана, кнопка Share геймпада, время в игре.

Часть пакета ui (раньше — один файл MySteamRandomApp.py)."""

from typing import TYPE_CHECKING
import sys
import time
from PySide6.QtCore import QAbstractNativeEventFilter, QEvent, QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtMultimedia import QSoundEffect
from PySide6.QtWidgets import QApplication
from qfluentwidgets import FluentIcon as FIF, PushButton
import core

from ._base import Worker

class HotkeyButton(PushButton):
    """Кнопка выбора клавиши снимка: нажали — «Нажмите клавишу…», следующая клавиша или сочетание с Ctrl, Alt,
    Shift и есть выбор. Esc — отмена. Код клавиши берётся у Windows (nativeVirtualKey) — его и регистрируем."""

    picked = Signal(dict)  # {"vk", "mods", "text"}
    rejected = Signal(str)
    MODIFIER_KEYS = (Qt.Key_Control, Qt.Key_Shift, Qt.Key_Alt, Qt.Key_Meta, Qt.Key_AltGr)

    def __init__(self, text="", parent=None):
        # Кнопки библиотеки, созданные с текстом и значком, заново зовут __init__ только с parent — поэтому
        # создаём кнопку с одним parent, а текст и значок ставим потом
        super().__init__(parent=parent)
        self.capturing = False
        self.swallow_release = False
        self.shown = text
        self.setText(text)
        self.setIcon(fluent_icon("KEYBOARD", FIF.EDIT))
        self.setToolTip("Нажмите и затем — клавишу или сочетание для снимка")
        self.setMinimumWidth(200)
        self.clicked.connect(self.start)

    def setText(self, text):
        if not getattr(self, "capturing", False):
            self.shown = text
        super().setText(text)

    def start(self):
        self.capturing = True
        super().setText("Нажмите клавишу… (Esc — отмена)")
        self.setFocus()
        self.grabKeyboard()

    def stop(self):
        if self.capturing:
            self.capturing = False
            self.releaseKeyboard()
            super().setText(self.shown)

    def focusOutEvent(self, event):
        self.stop()
        super().focusOutEvent(event)

    def keyPressEvent(self, event):
        if not self.capturing:
            return super().keyPressEvent(event)
        if event.key() in self.MODIFIER_KEYS or event.key() == Qt.Key_Print:
            return  # ждём основную клавишу; Print Screen Windows присылает только при отпускании
        if event.key() == Qt.Key_Escape and not event.modifiers():
            self.stop()
            return
        self._pick(event)

    def keyReleaseEvent(self, event):
        if self.capturing and event.key() == Qt.Key_Print:
            self._pick(event)
            return
        if self.swallow_release:  # отпустили выбранную клавишу (пробел, Enter) — это не новое нажатие кнопки
            self.swallow_release = False
            return
        super().keyReleaseEvent(event)

    def _pick(self, event):
        self.stop()
        self.swallow_release = event.type() == QEvent.KeyPress
        modifiers = event.modifiers()
        if modifiers & Qt.MetaModifier:
            self.rejected.emit("Сочетания с клавишей Win заняты самой Windows — возьмите Ctrl, Alt или Shift.")
            return
        mods, names = 0, []
        for flag, mod, name in ((Qt.ControlModifier, core.MOD_CONTROL, "Ctrl"), (Qt.AltModifier, core.MOD_ALT, "Alt"),
                                (Qt.ShiftModifier, core.MOD_SHIFT, "Shift")):
            if modifiers & flag:
                mods |= mod
                names.append(name)
        vk = int(event.nativeVirtualKey())
        if 0x30 <= vk <= 0x39 or 0x41 <= vk <= 0x5A:
            name = chr(vk)  # цифры и латинские буквы — по самой клавише, а не по знаку с Shift или раскладкой
        else:
            name = (core.HOTKEY_NAMES.get(vk) or QKeySequence(event.key()).toString(QKeySequence.NativeText)
                    or f"код {vk}")
        self.picked.emit({"vk": vk, "mods": mods, "text": "+".join(names + [name])})


class HotkeyFilter(QAbstractNativeEventFilter):
    """Ловит сообщение Windows «нажата клавиша снимка» (WM_HOTKEY) — и только его, остальные идут дальше как были."""

    WM_HOTKEY = 0x0312

    def __init__(self, hotkey_id, callback):
        super().__init__()
        self.hotkey_id, self.callback = hotkey_id, callback
        self.warned = False

    def nativeEventFilter(self, event_type, message):
        try:
            kind = event_type.data() if hasattr(event_type, "data") else event_type
            if kind in (b"windows_generic_MSG", "windows_generic_MSG"):
                from ctypes import wintypes
                msg = wintypes.MSG.from_address(int(message))
                if msg.message == self.WM_HOTKEY and msg.wParam == self.hotkey_id:
                    QTimer.singleShot(0, self.callback)  # снимаем после — не внутри обработки сообщения Windows
                    return True, 0
        except Exception as e:  # повторилась бы на каждом сообщении Windows — в журнал только один раз
            if not self.warned:
                self.warned = True
                core.log.warning("Клавиша снимка: сообщение Windows не разобралось: %s", e)
        return False, 0


class Screenshots(QObject):
    """Снимки экрана в портах и дисковых играх. Клавиша зарегистрирована, только пока идёт игра, запущенная из
    программы (PlayTracker), и снимается только окно этой игры — если оно впереди. Снимок — PNG в папку
    screenshots/<игра> и в запись сессии в «Заметках и Скриншотах» (одна запись на запуск игры). Поверх игры ничего
    не показывается: снимок получился — щелчок затвора, не получился — два низких «бип».

    Кнопка Share геймпада Xbox: пока идёт игра, её нажатие ловит фоновый поток SDL (core.GamepadShareWatcher) —
    и делается тот же снимок, что по клавише (Share программам Windows не отдаёт, а SDL читает её у геймпада сам)."""

    HOTKEY_ID = 0x5B01
    FRAMES_KEPT = 50  # со сколькими прошлыми снимками запуска сверяется новый

    def __init__(self, window, tracker):
        super().__init__(window)
        self.win, self.tracker = window, tracker
        self.registered = None  # (vk, mods) — какое сочетание сейчас за программой
        self.hwnd = None
        self.failed = ""  # сочетание, которое Windows не дала (занято другой программой)
        self.filter = None
        self.saving = 0
        self.effects = {}
        self.gamepad = None  # поток SDL, который ждёт кнопку Share, — пока идёт игра
        self.gamepad_warned = False
        self.relay = GamepadRelay(self)  # из потока SDL — в окно программы
        self.relay.pressed.connect(self._on_gamepad_pressed)
        self.relay.status.connect(self._on_gamepad_status)

    # --- Клавиша ---
    def sync(self):
        """Клавиша — за программой, только если снимки включены и идёт хотя бы одна игра."""
        settings = core.load_settings()
        self._sync_gamepad(settings)
        hotkey = core.screenshot_hotkey(settings)
        want = (sys.platform == "win32" and bool(settings.get("screenshots_enabled", True))
                and bool(self.tracker.sessions))
        key = (hotkey["vk"], hotkey["mods"]) if want else None
        if key == self.registered and (key or not self.failed):
            return
        self._unregister()
        self.failed = ""
        if key:
            self._register(key, hotkey["text"])

    def _register(self, key, text):
        if self.filter is None:
            self.filter = HotkeyFilter(self.HOTKEY_ID, self.take)
            QApplication.instance().installNativeEventFilter(self.filter)
        self.hwnd = int(self.win.winId())
        if core.register_hotkey(self.hwnd, self.HOTKEY_ID, key[0], key[1]):
            self.registered = key
            for name in ("shot", "shot_fail"):  # звуки — заранее: первый щелчок прозвучит сразу
                self._effect(name)
            core.log.info("Снимки экрана: клавиша %s — за программой, пока идёт игра", text)
            return
        self.failed = text
        core.log.warning("Снимки экрана: %s занято другой программой", text)
        notify("warning", self.win, "Клавиша снимка занята",
               f"{text} уже забрала другая программа — снимков в этой игре не будет. Выберите другое сочетание: "
               "«Настройки» → «Снимки экрана».", 8000)

    def _unregister(self):
        if self.registered:
            core.unregister_hotkey(self.hwnd, self.HOTKEY_ID)
            core.log.info("Снимки экрана: клавиша отпущена — игр не идёт")
        self.registered = None

    def check_free(self, vk, mods):
        """Свободно ли сочетание (для настроек): занимаем его на миг и сразу отпускаем. Своё — свободно."""
        if self.registered == (vk, mods):
            return True
        hwnd = int(self.win.winId())
        if not core.register_hotkey(hwnd, self.HOTKEY_ID + 1, vk, mods):
            return False
        core.unregister_hotkey(hwnd, self.HOTKEY_ID + 1)
        return True

    # --- Снимок ---
    def _effect(self, name):
        effect = self.effects.get(name)
        if effect is None:
            path = core.generate_sounds().get(name)
            if not path:
                return None
            effect = QSoundEffect(self)
            effect.setSource(QUrl.fromLocalFile(path))
            effect.setVolume(0.8)
            self.effects[name] = effect
        return effect

    def play(self, name):
        if not core.load_settings().get("screenshot_sound", True):
            return
        effect = self._effect(name)
        if effect is not None:
            effect.play()

    def take(self):
        hwnd, program = core.foreground_window()
        session = next((s for s in self.tracker.sessions.values()
                        if program and core.folder_running(s["port"]["folder"], [program])), None)
        if session is None:
            self.play("shot_fail")
            core.log.info("Снимок не сделан: впереди не окно запущенной игры")
            return
        port = session["port"]
        if self.saving >= core.SCREENSHOT_SAVING_MAX:
            self.play("shot_fail")
            core.log.info("Снимок «%s» не сделан: прошлые ещё записываются на диск", port["name"])
            return
        try:
            frames = session.setdefault("frames", [])  # миниатюры снимков этого запуска игры

            def seen(sample):
                return any(core.frames_alike(sample, frame) for frame in frames)

            width, height, data = core.capture_window(hwnd)
            sample = core.frame_sample(width, height, data)
            if seen(sample):
                # Тот же кадр, что уже снимали, — экран отдал застывшую картинку (игра в исключительном
                # полноэкранном режиме рисует мимо Windows). Пробуем снять само окно
                width, height, data = core.capture_window(hwnd, window_first=True)
                sample = core.frame_sample(width, height, data)
                if seen(sample):
                    raise core.ScreenshotError(
                        "кадр не обновился — снимок получился бы таким же, как прошлый. Так бывает у игр в "
                        "исключительном полноэкранном режиме: Windows видит только старую картинку. Включите в "
                        "настройках игры оконный режим (в старых играх на движке Quake 3 — консоль, r_fullscreen 0)")
            path = core.new_screenshot_path(port)
        except (core.ScreenshotError, OSError) as e:
            self.play("shot_fail")
            core.log.warning("Снимок «%s» не получился: %s", port["name"], e)
            notify("warning", self.win, "Снимок не получился", f"«{port['name']}»: {e}.", 8000)
            return
        frames.append(sample)
        del frames[:-self.FRAMES_KEPT]
        self.play("shot")
        self.saving += 1
        worker = Worker(core.save_screenshot, path, width, height, data, parent=self)
        worker.finished.connect(lambda image: self._on_saved(session, port, image))
        worker.failed.connect(lambda message: self._on_failed(port, message))
        worker.start()

    def _on_failed(self, port, message):
        self.saving -= 1
        core.log.warning("Снимок «%s» не записался: %s", port["name"], message)
        notify("error", self.win, "Снимок не записался", f"«{port['name']}»: {message.split(': ', 1)[-1]}", 8000)

    def _on_saved(self, session, port, image):
        self.saving -= 1
        dialog = getattr(self.win, "notes_dialog", None)
        try:
            if dialog is not None and dialog.game is port:
                session["note_session"] = dialog.add_screenshot(session.get("note_session"), image)
            else:
                note = core.load_note(port)
                session["note_session"] = core.attach_screenshot(note, session.get("note_session"), image)
                core.save_note(port, note)
        except OSError as e:
            core.log.warning("Снимок «%s» сохранён, но в заметку не попал: %s", port["name"], e)
            notify("warning", self.win, "Снимок не попал в заметку",
                   f"Файл сохранён в папке screenshots, а заметка «{port['name']}» не записалась: {e}", 8000)
            return
        page = getattr(session.get("page"), "page", None)  # страница игры на вкладке портов или дисковых
        if page is not None and getattr(page, "port", None) is port and hasattr(page, "notes_button"):
            show_notes_count(page.notes_button, port)  # на открытой странице игры — новое число записей

    # --- Кнопка Share геймпада Xbox (через SDL) ---
    def _sync_gamepad(self, settings):
        want = (sys.platform == "win32" and bool(settings.get("screenshots_enabled", True))
                and bool(settings.get("screenshot_gamepad", True)) and bool(self.tracker.sessions))
        if want == (self.gamepad is not None):
            return
        if not want:
            self.gamepad.stop()  # поток сам отпустит геймпады и SDL — окно его не ждёт
            self.gamepad = None
            core.log.info("Кнопка Share геймпада: не слушаю — игр не идёт")
            return
        if self.relay.watcher is not None and self.relay.watcher.alive():
            self.relay.watcher.stop(1.0)  # прошлый поток ещё закрывает SDL — двум сразу нельзя
        for name in ("shot", "shot_fail"):
            self._effect(name)
        relay = self.relay
        self.gamepad = core.GamepadShareWatcher(relay.pressed.emit, relay.status.emit)
        relay.watcher = self.gamepad
        self.gamepad.start()

    def _on_gamepad_pressed(self, name):
        if self.gamepad is None:
            return  # нажали, пока поток закрывался
        core.log.info("Снимок кнопкой Share геймпада (%s)", name)
        self.take()

    def _on_gamepad_status(self, status):
        if status == "ready" or self.gamepad_warned:
            return
        self.gamepad_warned = True  # один раз за запуск программы — не в каждой игре
        if status == "no_sdl":
            text = ("Для кнопки Share нужна библиотека SDL, а её нет рядом с программой. Снимки по клавише "
                    "работают как обычно.")
        else:
            text = "Чтение геймпада через SDL прервалось — подробности в журнале. Снимки по клавише работают."
        notify("warning", self.win, "Кнопка Share геймпада не работает", text, 8000)


class GamepadRelay(QObject):
    """Нажатия Share и состояние SDL — из фонового потока в окно программы: сигнал объекта, который живёт в потоке
    окна, Qt доставит туда сам, в очередь."""

    pressed = Signal(str)
    status = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.watcher = None  # последний запущенный поток SDL


class PlayTracker(QObject):
    """Время в портах и дисковых играх: после запуска программа раз в несколько секунд смотрит, работает ли
    что-нибудь из папки игры. Так считается и игра, которую запустил её лаунчер (Call of Duty: Launcher.exe →
    CoDSP.exe), и запущенная с правами администратора. Найденный процесс игры программа помнит по номеру и
    считает, пока он жив, — даже если Windows на время перестала отдавать его путь. Закрылась — время сессии
    прибавляется к игре.

    Программа только читает список запущенных программ Windows — ничего в них не трогает."""

    POLL_MS = 5000
    START_WAIT = 120  # с: столько ждём, пока игра появится (окно прав администратора, долгий лаунчер)
    GAP = 20  # с: из папки игры ничего не видно дольше — сессия закончилась (лаунчер передал запуск не мгновенно)
    MIN_SESSION = 10  # с: короче — это не игра, а, например, лаунчер, который сразу закрыли

    def __init__(self, window):
        super().__init__(window)
        self.win = window
        self.sessions = {}  # id игры → {"port", "page", "launched", "started", "last_seen", "seen"}
        self._polling = False
        self.timer = QTimer(self)
        self.timer.setInterval(self.POLL_MS)
        self.timer.timeout.connect(self._poll)
        self.shots = Screenshots(window, self)  # снимки экрана — пока идёт игра

    def playing(self, port):
        session = self.sessions.get(port["id"])
        return bool(session and session["seen"])

    def start(self, port, page):
        if port["id"] in self.sessions:
            return  # эту игру уже считаем: второй запуск — то же время
        now = time.time()
        self.sessions[port["id"]] = {"port": port, "page": page, "launched": now, "started": now,
                                     "last_seen": now, "seen": False}
        if not self.timer.isActive():
            self.timer.start()
        self.shots.sync()
        QTimer.singleShot(2000, self._poll)

    def _poll(self):
        if self._polling or not self.sessions:
            return
        self._polling = True
        worker = Worker(core.running_processes, parent=self)
        worker.finished.connect(self._on_programs)
        worker.failed.connect(self._on_failed)
        worker.start()

    def _on_failed(self, message):
        self._polling = False
        # Сессии не закрываем: игра, скорее всего, идёт — просто в этот раз список не прочитался
        core.log.warning("Время в игре: список запущенных программ не прочитался: %s", message)
        for session in self.sessions.values():
            if session["seen"]:
                session["last_seen"] = time.time()

    def _on_programs(self, programs):
        self._polling = False
        now, changed = time.time(), False
        for port_id, session in list(self.sessions.items()):
            port = session["port"]
            name = port["name"]
            tracked = core.track_game_processes(port["folder"], port.get("exe"), programs,
                                                session.setdefault("pids", {}))
            running = sorted(set(tracked.values()))
            if running:
                if not session["seen"]:
                    session["seen"], session["started"] = True, now
                    changed = True  # на плитке и странице — «играете сейчас»
                    core.log.info("Время в «%s»: игра запущена — считаю (%s)", name, ", ".join(running))
                    self.win.hide_for_game(name)
                elif running != session.get("running"):
                    # Лаунчер передал запуск игре и т. п. — по журналу видно, что программа считала игрой
                    core.log.info("Время в «%s»: процессы игры — %s", name, ", ".join(running))
                session["running"] = running
                session["last_seen"] = now
            elif session["seen"] and now - session["last_seen"] > self.GAP:
                core.log.info("Время в «%s»: процессов игры нет уже %d с (были: %s)", name,
                              int(now - session["last_seen"]), ", ".join(session.get("running") or []) or "—")
                self._finish(port_id)
            elif not session["seen"] and now - session["launched"] > self.START_WAIT:
                del self.sessions[port_id]
                core.log.info("Время в «%s» не считается: игра так и не появилась среди запущенных программ "
                              "(возможно, её лаунчер запускает программу из другой папки)", name)
        if not self.sessions:
            self.timer.stop()
            self.shots.sync()  # игр не идёт — клавиша снимка снова свободна для других программ
        if changed:
            self.win.portsChanged.emit()

    def any_playing(self):
        return any(session["seen"] for session in self.sessions.values())

    def _finish(self, port_id, closing=False):
        session = self.sessions.pop(port_id)
        port = session["port"]
        seconds = session["last_seen"] - session["started"]
        if seconds < self.MIN_SESSION:
            core.log.info("Время в «%s»: игра закрылась через %d с — слишком коротко, не засчитано",
                          port["name"], int(seconds))
            if not closing:
                self.win.portsChanged.emit()
                self.win.return_after_game("Игра закрылась сразу",
                                           f"«{port['name']}» проработала {int(seconds)} с — время не засчитано.")
            return
        port["playtime"] = int((port.get("playtime") or 0) + seconds)
        port["last_played"] = int(session["started"])
        port["sessions"] = int(port.get("sessions") or 0) + 1
        session["page"].save()
        core.log.info("Время в «%s»: сессия %s, всего %s", port["name"], core.playtime_text(seconds),
                      core.playtime_text(port["playtime"]))
        if not closing:
            self.win.portsChanged.emit()
            title = "Игра закрыта"
            text = (f"«{port['name']}»: сыграно {core.playtime_text(seconds)}. "
                    f"Всего — {core.playtime_text(port['playtime'])}.")
            if not self.win.return_after_game(title, text):
                notify("info", self.win, title, text, 5000)

    def flush(self):
        """Программу закрывают, а игра ещё идёт — время до этой минуты всё равно засчитывается."""
        now = time.time()
        for port_id, session in list(self.sessions.items()):
            if session["seen"]:
                session["last_seen"] = now
                self._finish(port_id, closing=True)
        self.sessions.clear()
        self.timer.stop()
        self.shots.sync()


# Имена из других частей ui: их подставляет ui/__init__.py, когда загружены все части (части
# ссылаются друг на друга). Импорт ниже — только для подсказок редактора
if TYPE_CHECKING:
    from .common import notify
    from .player import fluent_icon
    from .notes import show_notes_count
