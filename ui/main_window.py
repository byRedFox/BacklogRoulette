"""Главное окно, обновление программы, одна копия, запуск.

Часть пакета ui (раньше — один файл MySteamRandomApp.py)."""

from typing import TYPE_CHECKING
import hashlib
import os
import re
import sys
import threading
import time
from PySide6.QtCore import (
    QAbstractAnimation, QEvent, QObject, QPoint, QPointF, QRect, QRectF, Qt, QTimer, QUrl, Signal
)
from PySide6.QtGui import (
    QColor, QCursor, QDesktopServices, QFontMetrics, QIcon, QPainter, QPainterPath, QPen, QPixmap
)
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon
from qfluentwidgets import (
    FluentIcon as FIF, FluentWindow, NavigationItemPosition, ScrollArea, Theme, FluentIconBase, isDarkTheme,
    setTheme
)
import core

from ._base import (
    APP_ID, APP_NAME, AUTHOR, COPYRIGHT, DotInfoBadge, InfoBadgePosition, LAUNCHED, LOADING_THRESHOLD,
    NavigationDisplayMode, QWebEngineView, THEMES, Timing, Worker, __version__
)

# --- Главное окно -----------------------------------------------------------
def _paint_disc(painter, rect, color):
    """Значок «компакт-диск» контуром, как значки Fluent: обод, отверстие в центре и блик на дорожках."""
    rect = QRectF(rect)
    side = min(rect.width(), rect.height())
    unit = side / 16  # значки Fluent рисуются в сетке 16×16
    center = rect.center()
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    pen = QPen(color, 1.2 * unit)
    pen.setCapStyle(Qt.RoundCap)
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)
    painter.drawEllipse(center, 6.9 * unit, 6.9 * unit)  # обод диска
    painter.drawEllipse(center, 2.0 * unit, 2.0 * unit)  # отверстие
    for radius, start in ((4.6 * unit, 100), (4.6 * unit, 280)):  # блик на дорожках — две дуги друг против друга
        arc = QRectF(center.x() - radius, center.y() - radius, 2 * radius, 2 * radius)
        painter.drawArc(arc, start * 16, 55 * 16)
    painter.restore()


class DiscIcon(FluentIconBase):
    """Значок «Дисковых игр» в боковом меню: круглый CD-диск, в цвет текста меню своей темы."""

    PAINT = staticmethod(_paint_disc)

    def path(self, theme=Theme.AUTO):
        return ""  # не из файла — рисуется в render

    def render(self, painter, rect, theme=Theme.AUTO, indexes=None, **attributes):
        dark = isDarkTheme() if theme == Theme.AUTO else theme == Theme.DARK
        self.PAINT(painter, rect, QColor(255, 255, 255) if dark else QColor(0, 0, 0, 228))

    def icon(self, theme=Theme.AUTO, color=None):
        pixmap = QPixmap(64, 64)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        self.render(painter, QRectF(0, 0, 64, 64), theme)
        painter.end()
        return QIcon(pixmap)


def _paint_gamepad(painter, rect, color):
    """Значок «Эмуляторов»: геймпад контуром — крестовина слева, две кнопки справа."""
    rect = QRectF(rect)
    unit = min(rect.width(), rect.height()) / 16
    x0, y0 = rect.center().x() - 8 * unit, rect.center().y() - 8 * unit
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    pen = QPen(color, 1.2 * unit)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)
    painter.drawRoundedRect(QRectF(x0 + 1.2 * unit, y0 + 4.2 * unit, 13.6 * unit, 7.8 * unit), 3.6 * unit, 3.6 * unit)
    painter.drawLine(QPointF(x0 + 5 * unit, y0 + 6.6 * unit), QPointF(x0 + 5 * unit, y0 + 9.6 * unit))  # крестовина
    painter.drawLine(QPointF(x0 + 3.5 * unit, y0 + 8.1 * unit), QPointF(x0 + 6.5 * unit, y0 + 8.1 * unit))
    painter.setPen(Qt.NoPen)
    painter.setBrush(color)
    for cx, cy in ((10.6, 9.0), (12.2, 7.3)):  # кнопки
        painter.drawEllipse(QPointF(x0 + cx * unit, y0 + cy * unit), 0.95 * unit, 0.95 * unit)
    painter.restore()


def _paint_xbox(painter, rect, color):
    """Значок «Игр XBOX»: круг и «X» из двух изогнутых линий, как у шара Xbox."""
    rect = QRectF(rect)
    unit = min(rect.width(), rect.height()) / 16
    c = rect.center()
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    pen = QPen(color, 1.2 * unit)
    pen.setCapStyle(Qt.RoundCap)
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)
    painter.drawEllipse(c, 6.9 * unit, 6.9 * unit)
    for side in (-1, 1):  # две дуги крест-накрест, чуть выгнутые вверх
        path = QPainterPath(QPointF(c.x() + side * 4.3 * unit, c.y() - 4.6 * unit))
        path.quadTo(QPointF(c.x() - side * 1.4 * unit, c.y() - 1.6 * unit),
                    QPointF(c.x() - side * 4.3 * unit, c.y() + 4.6 * unit))
        painter.drawPath(path)
    painter.restore()


class GamepadIcon(DiscIcon):
    """Значок «Эмуляторов» в боковом меню."""
    PAINT = staticmethod(_paint_gamepad)


class XboxIcon(DiscIcon):
    """Значок «Игр XBOX» в боковом меню."""
    PAINT = staticmethod(_paint_xbox)


DISC_ICON = DiscIcon()
GAMEPAD_ICON = GamepadIcon()
XBOX_ICON = XboxIcon()


class AppUpdater(QObject):
    """Новая версия программы на GitHub: проверка (сама — при каждом запуске, и по кнопке), точка на «Настройках»
    и установка по кнопке «Обновить» (core: скачать, сверить SHA-256, заменить .exe, перезапуститься).

    Для проверки обновления без нового релиза: $env:BR_FAKE_VERSION="2.4" — программа считает себя версией 2.4,
    и последний настоящий релиз покажется ей обновлением. Ставится он так же, со сверкой суммы."""

    changed = Signal()
    CHECK_DELAY_MS = 1500  # при каждом запуске — как только окно открылось

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.checking = False
        self.installing = False
        self._notified = None  # о какой версии уже сказали в этом запуске
        fake = os.environ.get("BR_FAKE_VERSION", "").strip()
        self.fake = bool(core.version_tuple(fake))
        self.current = fake if self.fake else __version__
        release = win.settings.get("update_release")
        self.release = release if isinstance(release, dict) and release.get("tag") else None
        if self.fake:
            core.log.info("Обновление программы: для проверки программа считает себя версией %s (BR_FAKE_VERSION)",
                          self.current)

    def available(self):
        return bool(self.release) and core.newer_version(self.release["tag"], self.current)

    def pending(self):
        """Есть обновление, которое не попросили пропустить, — для точки на «Настройках»."""
        return self.available() and self.release["tag"] != self.win.settings.get("update_skip")

    def schedule(self):
        """Проверка при запуске программы — каждый раз, если она не выключена в «Настройках»."""
        if self.win.settings.get("update_auto", True):
            QTimer.singleShot(self.CHECK_DELAY_MS, self.check)

    def check(self, force=False):
        if self.checking or self.installing:
            return
        self.checking = True
        self.changed.emit()
        worker = Worker(core.latest_release, parent=self)
        worker.finished.connect(lambda release: self._on_checked(release, force))
        worker.failed.connect(lambda message: self._on_failed(message, force))
        worker.start()

    def _on_checked(self, release, force):
        self.checking = False
        self.release = release
        self.win.settings.update(update_checked=time.time(), update_release=release)
        core.save_settings(update_checked=self.win.settings["update_checked"], update_release=release)
        self.changed.emit()
        if self.available():
            # При запуске — раз за запуск и только если версию не пропустили; по «Проверить сейчас» — всегда
            if force or (self.pending() and self._notified != release["tag"]):
                self._notified = release["tag"]
                notify("info", self.win, f"Вышла новая версия {release['tag'].lstrip('vV')}",
                       f"У вас {self.current}" + (f" — так задано для проверки (BR_FAKE_VERSION), на самом деле "
                                                  f"{__version__}" if self.fake else "")
                       + ". Что нового и кнопка «Обновить» — в «Настройках», раздел «Обновление программы».",
                       12000, action=("Посмотреть обновление", self.open_settings))
        elif force:
            notify("success", self.win, "У вас последняя версия", f"{APP_NAME} {self.current}.")

    def open_settings(self):
        """Открыть «Настройки» на разделе «Обновление программы» — он там первый, прокручиваем к началу."""
        page = self.win.settings_page
        self.win.switchTo(page)
        areas = ([page] if isinstance(page, ScrollArea) else []) + page.findChildren(ScrollArea)
        for area in areas:
            area.verticalScrollBar().setValue(0)
        core.log.info("Обновление программы: открыты «Настройки» из уведомления")

    def _on_failed(self, message, force):
        self.checking = False
        self.changed.emit()
        text = message.split(": ", 1)[-1]
        core.log.warning("Обновление программы: GitHub не ответил: %s", text)
        if force:
            notify("warning", self.win, "Не удалось проверить обновления", text, 7000)

    def skip(self):
        if not self.release:
            return
        tag = self.release["tag"]
        self.win.settings["update_skip"] = tag
        core.save_settings(update_skip=tag)
        core.log.info("Обновление программы: версию %s попросили пропустить", tag)
        self.changed.emit()

    def set_auto(self, enabled):
        self.win.settings["update_auto"] = enabled
        core.save_settings(update_auto=enabled)
        core.log.info("Обновление программы: сама проверка %s", "включена" if enabled else "выключена")
        if enabled:
            self.check()


class NavHover(QObject):
    """Боковое меню — узкая полоска значков. Навели на неё мышь — меню плавно выезжает вправо поверх страницы:
    значок и подпись в одну строку. Увели мышь или выбрали пункт — прячется обратно. Страница под ним
    не сдвигается и не сжимается.

    Выбрали пункт — меню спряталось, а мышь всё ещё на полоске значков. Чтобы оно тут же не выехало снова,
    после выбора оно ждёт, пока мышь уйдёт с полоски, и только потом снова открывается при наведении."""

    OPEN_MS, CLOSE_MS = 150, 250  # мышь просто пролетела мимо — меню не дёргается
    BLOCK_MIN_MS = 500  # после выбора пункта меню не открывается хотя бы полсекунды, даже если мышь ушла и вернулась

    def __init__(self, panel, strip):
        super().__init__(panel)
        self.panel = panel
        self.strip = strip  # место меню в окне: шириной в полоску значков, не двигается и не прячется
        self.blocked = False  # меню закрылось выбором пункта — не открывать, пока мышь не уйдёт с полоски
        self.blocked_at = 0.0
        self._closing = False  # меню закрываем мы сами, потому что мышь ушла
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._check)
        # Пока меню «ждёт ухода мыши», раз в 120 мс смотрим, где курсор: события «мышь ушла» у панели
        # приходят не всегда — она во время закрытия меняет размер и родителя
        self.unblock_timer = QTimer(self)
        self.unblock_timer.setInterval(120)
        self.unblock_timer.timeout.connect(self._try_unblock)
        panel.installEventFilter(self)
        # Пункт выбрали — панель закрывает себя сама (self.collapse()). Подменяем методы у этой панели: так
        # видно, что её закрыл щелчок, а открыть её снова, пока мышь не ушла, не получится никаким путём
        self._collapse, self._expand = panel.collapse, panel.expand
        panel.collapse, panel.expand = self._on_collapse, self._on_expand

    def block(self, *_):
        """Выбрали пункт меню (или сменилась вкладка), а мышь на меню — не открывать его снова, пока мышь
        не уйдёт с полоски значков."""
        if self._hovered():
            if not self.blocked:
                core.log.info("Меню: пункт выбран, мышь на полоске — не открываю, пока мышь не уйдёт")
            self.blocked = True
            self.blocked_at = time.monotonic()
            self.timer.stop()
            self.unblock_timer.start()

    def _try_unblock(self):
        if not self.blocked:
            self.unblock_timer.stop()
        elif time.monotonic() - self.blocked_at >= self.BLOCK_MIN_MS / 1000 and not self._hovered():
            self.blocked = False
            self.unblock_timer.stop()

    def _on_collapse(self, *args):
        if not self._closing:
            self.block()
        self._collapse(*args)

    def _on_expand(self, *args):
        if self.blocked:
            core.log.info("Меню: пункт только что выбран, мышь ещё на полоске — снова не открываю")
            return
        self._expand(*args)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Enter:
            if not self.blocked:
                self.timer.start(self.OPEN_MS)
        elif event.type() == QEvent.Leave:
            self.timer.start(self.CLOSE_MS)
        return False

    def _hovered(self):
        """Курсор над полоской значков или над раскрытым меню. Проверяем по месту на экране, а не по событиям
        мыши: панель во время закрытия ненадолго прячется и меняет родителя. Полоска с запасом в 8 точек
        влево и 4 вправо — щелчок у самого края окна тоже считается."""
        pos = QCursor.pos()
        strip = QRect(self.strip.mapToGlobal(QPoint(0, 0)), self.strip.size()).adjusted(-8, 0, 4, 0)
        if self.strip.isVisible() and strip.contains(pos):
            return True
        if not self.panel.isVisible():
            return False
        return self.panel.rect().adjusted(-8, 0, 4, 0).contains(self.panel.mapFromGlobal(pos))

    def _check(self):
        animation = getattr(self.panel, "expandAni", None)
        if animation is not None and animation.state() == QAbstractAnimation.Running:
            self.timer.start(80)  # меню ещё выезжает или уезжает — решим, когда остановится
            return
        mode = getattr(self.panel, "displayMode", None)
        if self._hovered():
            if mode == NavigationDisplayMode.COMPACT and not self.blocked:
                self.panel.expand()
            return
        self._try_unblock()
        if mode == NavigationDisplayMode.MENU:
            self._closing = True
            try:
                self.panel.collapse()
            finally:
                self._closing = False


class MainWindow(FluentWindow):
    libraryChanged = Signal()
    portsChanged = Signal()  # порты добавили, убрали, изменили или пришли сведения об их обновлениях
    collectionsChanged = Signal()  # коллекцию создали, переименовали, удалили или поменяли в ней игры
    rouletteChanged = Signal()  # игру убрали из рулетки или сменили фильтры рулетки

    def __init__(self, startup=None, updated_from="", start_hidden=False):
        super().__init__()
        startup = startup or Timing("окно")
        self.updated_from = updated_from  # программу только что обновили кнопкой «Обновить» — с этой версии
        # Запуск с Windows сразу в трей: окно не показывается, а музыка и мастер Steam ждут первого показа
        self.start_hidden = start_hidden
        self._deferred = []
        self.tray = None  # значок у часов — пока окно спрятано или крестик сворачивает в трей
        self._tray_menu = None
        self._quitting = False  # выходим по-настоящему: крестик больше не прячет окно
        self._user_close = False  # окно закрывает крестик в заголовке, а не выход из программы
        # Окно спрятала запущенная игра (а не вы): когда игры закроются, оно вернётся само
        self._hidden_for_game = False
        self._game_notice = None  # что показать, когда окно вернётся: (заголовок, текст)
        self._return_timer = QTimer(self)
        self._return_timer.setSingleShot(True)
        self._return_timer.setInterval(5000)
        self._return_timer.timeout.connect(self._try_return)
        if QWebEngineView:
            # Встроенный браузер переводит окно на отрисовку через видеокарту, и тогда прозрачные места
            # под эффектом Mica становятся чёрными: в светлой теме чернеют меню и фон страниц.
            # Поэтому с браузером окно рисует обычный сплошной фон своей темы.
            self.setMicaEffectEnabled(False)
        self.settings = core.load_settings()
        self.session_steam_id = ""  # SteamID из входа, когда запоминать его отказались: только до закрытия программы
        self.library = core.GameLibrary()
        self.load_message = self.library.load()
        self.ports = core.PortLibrary()
        self.ports_message = self.ports.load()
        self.discs = core.PortLibrary(core.DISCS_FILE, kind="disc")
        self.discs_message = self.discs.load()
        self.emus = core.PortLibrary(core.EMULATORS_FILE, kind="emu")
        self.emus_message = self.emus.load()
        self.xbox = core.PortLibrary(core.XBOX_FILE, kind="xbox")
        self.xbox_message = self.xbox.load()
        self.collections = core.CollectionLibrary()
        self.collections_message = self.collections.load()
        self.roulette = core.RouletteList()  # игры, убранные из рулетки (в своих разделах они остаются)
        self.roulette_message = self.roulette.load()
        self.steam_meta = core.load_steam_meta()  # жанры, годы и оценки игр Steam — для фильтров рулетки
        self.meta = MetaCollector(self)
        self.updater = AppUpdater(self)  # новая версия программы на GitHub
        self._update_dot = None
        self.game_origin = None  # коллекция, из которой открыли страницу игры (для кнопки «К коллекции»)

        self.music = MusicPlayer(self.settings["music_path"], self.settings["music_shuffle_mode"],
                                 self.settings["music_repeat"] == "one", self)
        self.music.set_volume(int(self.settings["music_volume"]))
        self.sounds = ReelSounds(bool(self.settings["sounds_enabled"]), self)
        self.covers = CoverPrefetcher(self)
        self.play_tracker = PlayTracker(self)  # время в портах и дисковых играх
        startup.mark("список игр и музыка")

        self.home_page = HomePage(self)
        self.library_page = LibraryPage(self)
        self.native_page = NativePortsPage(self)
        self.disc_page = DiscGamesPage(self)
        self.emu_page = EmuGamesPage(self)
        self.xbox_page = XboxGamesPage(self)
        self.collections_page = CollectionsPage(self)
        self.music_page = MusicPage(self)
        self.web_page = WebPage(self) if QWebEngineView else None
        self.shop_page = ShopPage(self)  # «Найти игры на Plati.Market»
        self.cards_page = CardsPage(self)  # значки и коллекционные карточки Steam
        self.settings_page = SettingsPage(self)
        self.logs_page = LogsPage(self)
        self.about_page = AboutPage(self)
        startup.mark("вкладки")
        self.addSubInterface(self.home_page, FIF.GAME, "Рулетка")
        self.addSubInterface(self.library_page, FIF.LIBRARY, "Игры Steam")
        self.addSubInterface(self.cards_page, PolaroidIcon(), "Значки и карточки Steam")
        self.addSubInterface(self.native_page, FIF.APPLICATION, "Нативные ИИ порты")
        self.addSubInterface(self.disc_page, DISC_ICON, "Дисковые игры")
        self.addSubInterface(self.emu_page, GAMEPAD_ICON, "Эмуляторы")
        self.addSubInterface(self.xbox_page, XBOX_ICON, "Игры XBOX")
        self.addSubInterface(self.collections_page, COLLECTION_ICON, "Коллекции")
        self.addSubInterface(self.music_page, FIF.MUSIC, "Саундтреки")
        if self.web_page:
            self.addSubInterface(self.web_page, FIF.GLOBE, "Браузер")
        self.addSubInterface(self.shop_page, FIF.SHOPPING_CART, "Найти игры на Plati.Market")
        self.addSubInterface(self.logs_page, FIF.DOCUMENT, "Логи",
                             position=NavigationItemPosition.BOTTOM)
        self.addSubInterface(self.settings_page, FIF.SETTING, "Настройки",
                             position=NavigationItemPosition.BOTTOM)
        self.addSubInterface(self.about_page, FIF.INFO, "О программе",
                             position=NavigationItemPosition.BOTTOM)
        self._fit_navigation()
        self._connect_section_clicks()
        self.updater.changed.connect(self._update_badge)
        self._update_badge()  # обновление нашли в прошлый раз и ещё не поставили — точка сразу
        if self.home_page.browser:
            self.home_page.browser.preload(self)  # до показа окна — иначе оно мигнёт при первой ссылке
            startup.mark("браузер")
        self.libraryChanged.connect(self.on_library_changed)
        self.libraryChanged.connect(lambda: self.meta.schedule())  # импорт и синхронизация: новым играм — сведения
        self.portsChanged.connect(self.on_library_changed)
        self.stackedWidget.currentChanged.connect(self._time_tab_switch)

        self.setWindowTitle(f"{APP_NAME} {__version__}")
        # Заголовок Fluent рисует значок сам и берёт его только у окна, не у приложения
        if not QApplication.windowIcon().isNull():
            self.setWindowIcon(QApplication.windowIcon())
        self.resize(980, 720)
        self.setMinimumSize(780, 640)
        screen = QApplication.primaryScreen().availableGeometry()
        self.move(screen.center().x() - self.width() // 2, screen.center().y() - self.height() // 2)
        self._hook_close_button()

        # Если обложки скачаны не все — сначала экран загрузки, барабан потом
        if self.covers.enqueue(self.all_games()):
            self.home_page.show_loading()
        self.music_page.reload_soundtracks()
        QTimer.singleShot(300, self._after_show)

    def _time_tab_switch(self, index):
        """Замер переключения вкладки: от смены до момента, когда окно снова свободно (после её showEvent)."""
        page = self.stackedWidget.widget(index)
        key = page.objectName() if page else str(index)
        panel = getattr(self.navigationInterface, "panel", self.navigationInterface)
        item = getattr(panel, "items", {}).get(key)
        widget = getattr(item, "widget", item)  # подпись в меню: «Саундтреки», …
        timing = Timing(f"вкладка «{widget.text() if hasattr(widget, 'text') else key}»")
        QTimer.singleShot(0, lambda: timing.done("показана"))

    def _fit_navigation(self):
        """Боковое меню — полоской значков; при наведении раскрывается поверх страницы (NavHover). Ширина
        раскрытого меню — по самой длинной подписи, чтобы «Найти игры на Plati.Market» помещалась в одну строку."""
        nav = self.navigationInterface
        panel = getattr(nav, "panel", None)
        if panel is None or NavigationDisplayMode is None:
            return
        if hasattr(nav, "setReturnButtonVisible"):
            nav.setReturnButtonVisible(False)  # «Назад» в меню не нужен: у страниц свои кнопки возврата
        if hasattr(nav, "setMinimumExpandWidth"):
            nav.setMinimumExpandWidth(100000)  # при любой ширине окна меню выезжает поверх, а не раздвигает страницу
        widgets = [getattr(item, "widget", None) for item in getattr(panel, "items", {}).values()]
        # Подпись в меню рисуется чуть шире шрифта самой кнопки — к ширине самой длинной подписи («Найти игры
        # на Plati.Market») запас на значок, поля и эту разницу: меньше — последняя буква уходит за край
        texts = [QFontMetrics(w.font()).horizontalAdvance(w.text()) for w in widgets if hasattr(w, "text")]
        if hasattr(nav, "setExpandWidth"):
            nav.setExpandWidth(max([150] + texts) + 94)
        if getattr(self, "_nav_hover", None) is None:  # второй раз не вешаем — иначе два «наблюдателя» спорят
            self._nav_hover = NavHover(panel, nav)
            # Сменилась вкладка щелчком по меню — оно закрывается и не выезжает снова, пока мышь на полоске
            self.stackedWidget.currentChanged.connect(self._nav_hover.block)

    def _connect_section_clicks(self):
        """Щелчок по разделу в боковом меню — его главная страница. Открыта страница игры — раздел возвращается
        к своему списку, как по кнопкам «К портам», «К коллекциям», «К рулетке». И когда раздел уже выбран."""
        for page in [self.home_page] + self.own_pages() + [self.collections_page]:
            item = self.navigationInterface.widget(page.objectName())
            if item is None or not hasattr(item, "clicked"):
                continue
            # Меню само переключает вкладку по тому же щелчку — сбрасываем раздел сразу после этого
            item.clicked.connect(lambda *_, p=page: QTimer.singleShot(0, lambda: self.show_section_main(p)))

    def show_section_main(self, page):
        if not page.isVisible():
            return  # вкладку так и не открыли (например, поверх было окно)
        if page is self.home_page:
            if page.stack.currentWidget() is page.game_page:
                page.game_page.stop_video()
                page.show_reel()
            elif page.browser is not None and page.stack.currentWidget() is page.browser \
                    and page._browser_return is None:
                page.show_reel()  # ссылка с карточки игры; вход в магазин Steam так не прерываем
            else:
                return
        elif page is self.collections_page:
            if page.stack.currentWidget() is not page.detail_view:
                return
            page.show_list()
        else:
            if page.stack.currentWidget() is not page.page:
                return
            page.show_list()
        core.log.info("Меню: «%s» — к главной странице раздела", page.objectName())

    def _update_badge(self):
        """Точка на значке «Настройки», пока есть обновление, которое не поставили и не пропустили."""
        want = self.updater.pending()
        if want == (self._update_dot is not None):
            return
        if not want:
            self._update_dot.deleteLater()
            self._update_dot = None
            return
        if DotInfoBadge is None:
            return  # в этой версии библиотеки интерфейса значков нет — обновление видно в «Настройках»
        item = self.navigationInterface.widget(self.settings_page.objectName())
        if item is None:
            return
        try:
            self._update_dot = DotInfoBadge.attension(parent=item.parent(), target=item,
                                                      position=InfoBadgePosition.NAVIGATION_ITEM)
            self._update_dot.setFixedSize(8, 8)  # родная точка в 4 точки на полоске значков почти не видна
        except (TypeError, AttributeError) as e:
            core.log.warning("Точка «есть обновление» на меню не нарисовалась: %s", e)
            self._update_dot = None

    def _after_show(self):
        if self.load_message:
            notify("info", self, "Список игр", self.load_message, duration=8000)
        if self.ports_message:
            notify("warning", self, "Список портов", self.ports_message, duration=8000)
        if self.discs_message:
            notify("warning", self, "Список дисковых игр", self.discs_message, duration=8000)
        if self.emus_message:
            notify("warning", self, "Список игр для эмуляторов", self.emus_message, duration=8000)
        if self.xbox_message:
            notify("warning", self, "Список игр XBOX", self.xbox_message, duration=8000)
        if self.collections_message:
            notify("warning", self, "Коллекции", self.collections_message, duration=8000)
        if self.roulette_message:
            notify("warning", self, "Список рулетки", self.roulette_message, duration=8000)
        # Жанры, годы и отзывы, которые не успели собрать в прошлый раз, — когда окно уже открылось и обложки пошли
        self.meta.schedule(8000)
        start_music = lambda: self.set_music_enabled(bool(self.settings["music_enabled"]), save=False)  # noqa: E731
        if self.start_hidden:
            self._deferred.append(start_music)  # запустились в трей — музыка с первым показом окна, не при входе
        else:
            start_music()
        if self.settings.get("close_to_tray"):
            self._ensure_tray()
        if self.home_page.stack.currentWidget() is self.home_page.reel_view:
            self.home_page.reel.play_intro()
        if core.griddb_key():
            self.covers.upgrade(self.library.games)  # каждая обложка проверяется один раз, потом это мгновенно
        # Новые версии портов на GitHub — не чаще раза в несколько часов, молча, если нового нет
        QTimer.singleShot(5000, lambda: self.native_page.check_updates(quiet=True))
        self.updater.schedule()  # и новая версия самой программы — при каждом запуске
        if self.updated_from:
            notify("success", self, f"Обновлено до версии {__version__}",
                   f"Было: {self.updated_from}. Что нового — на странице релиза («Настройки» → «Обновление "
                   "программы»).", 8000)
        if self.needs_steam_setup():
            if self.start_hidden:
                self._deferred.append(self.run_steam_setup)
            else:
                QTimer.singleShot(400, self.run_steam_setup)

    # --- Трей и крестик ---
    def _hook_close_button(self):
        """Крестик в заголовке закрывает окно так же, как выход из программы (close()). Чтобы отличить нажатие
        крестика — его можно свернуть в трей, — он сначала ставит отметку «закрывает пользователь»."""
        button = getattr(getattr(self, "titleBar", None), "closeBtn", None)
        if button is None:
            return
        try:
            button.clicked.disconnect()
        except (RuntimeError, TypeError):
            pass
        button.clicked.connect(self._close_by_user)

    def _close_by_user(self):
        self._user_close = True
        self.close()

    def _ensure_tray(self):
        """Значок у часов: щелчок — открыть окно, правый клик — меню с «Выход». None — трея в системе нет."""
        if self.tray is None:
            icon = self.windowIcon()
            if icon.isNull() or not QSystemTrayIcon.isSystemTrayAvailable():
                return None  # без значка в трее спрятанное окно было бы не вернуть
            tray = QSystemTrayIcon(icon, self)
            tray.setToolTip(APP_NAME)
            menu = QMenu()
            menu.addAction("Открыть Backlog Roulette").triggered.connect(self.restore_from_tray)
            menu.addSeparator()
            menu.addAction("Выход").triggered.connect(self.quit_app)
            tray.setContextMenu(menu)
            tray.activated.connect(self._on_tray_activated)
            self.tray, self._tray_menu = tray, menu  # меню держим сами: без родителя его удалил бы Python
        self.tray.show()
        return self.tray

    def _on_tray_activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.restore_from_tray()

    def set_close_to_tray(self, enabled):
        self.settings["close_to_tray"] = enabled
        core.save_settings(close_to_tray=enabled)
        core.log.info("Крестик: %s", "сворачивает в трей" if enabled else "закрывает программу")
        if enabled:
            self._ensure_tray()
        elif self.tray is not None and self.isVisible():
            self.tray.hide()

    def hide_to_tray(self, reason=""):
        game_page = self.home_page.game_page
        if game_page.isVisible():
            game_page.stop_video()  # трейлер в спрятанном окне не нужен; фоновая музыка играет дальше
        self.hide()
        core.log.info("Окно спрятано в трей%s", f" — {reason}" if reason else "")
        if not self.settings.get("tray_hint_shown"):
            self.settings["tray_hint_shown"] = True
            core.save_settings(tray_hint_shown=True)
            self.tray.showMessage(APP_NAME, "Программа работает в трее. Открыть — щелчок по значку, выйти — "
                                            "правый клик по нему → «Выход».",
                                  QSystemTrayIcon.MessageIcon.Information, 6000)

    def restore_from_tray(self):
        """Окно — снова на экран: из трея, свёрнутое на панели задач или по второму запуску программы."""
        self._hidden_for_game = False  # открыли сами — после игры возвращать уже нечего
        self._return_timer.stop()
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()
        if self.tray is not None and not self.settings.get("close_to_tray"):
            self.tray.hide()  # значок был нужен, только пока окно пряталось
        if self.start_hidden:
            self.start_hidden = False
            core.log.info("Окно показано после запуска в трей")
        deferred, self._deferred = self._deferred, []
        for action in deferred:
            QTimer.singleShot(400, action)

    def showEvent(self, event):
        super().showEvent(event)
        self._hidden_for_game = False
        self._return_timer.stop()
        if self._game_notice:  # сколько наиграно — как бы окно ни открыли: само после игры или щелчком по значку
            title, text = self._game_notice
            self._game_notice = None
            QTimer.singleShot(600, lambda: notify("success", self, title, text, 10000))
        # Ошибки и предупреждения, пришедшие, пока окно было спрятано, — как только оно на экране, как бы его ни открыли
        notices = [a for a in self._deferred if getattr(a, "is_notice", False)]
        if notices:
            self._deferred = [a for a in self._deferred if not getattr(a, "is_notice", False)]
            for action in notices:
                QTimer.singleShot(400, action)

    # --- Окно на время игры ---
    def hide_for_game(self, name):
        """Порт или дисковая игра запустилась: окно уходит в трей, пока она идёт (галочка в «Настройках запуска»).
        Окно уже спрятано или открыт вопрос поверх него — ничего не делаем."""
        if not self.settings.get("hide_while_playing", True) or not self.isVisible() \
                or QApplication.activeModalWidget() is not None or self._ensure_tray() is None:
            return
        self.hide_to_tray(f"пока идёт «{name}»")
        self._hidden_for_game = True

    def return_after_game(self, title, text):
        """Игра закрылась. Окно прятали на время игры — оно вернётся и покажет title/text (True); иначе False —
        уведомление показывает сам вызвавший, как обычно."""
        if not self._hidden_for_game:
            return False
        if self._game_notice:  # закрылись две игры подряд — в уведомлении обе
            title, text = "Игры закрыты", f"{self._game_notice[1]}\n{text}"
        self._game_notice = (title, text)
        self._try_return()
        return True

    def _try_return(self):
        """Вернуть окно после игры. Идёт ещё одна игра — ждём её. Впереди окно во весь экран (игра ещё идёт,
        фильм) — проверяем раз в несколько секунд: выскакивать поверх него нельзя."""
        if not self._hidden_for_game or self.isVisible():
            return
        if self.play_tracker.any_playing():
            return  # вернёмся, когда закроется и эта игра
        try:
            busy = core.foreground_fullscreen()
        except (OSError, AttributeError, ValueError) as e:
            core.log.warning("Окно после игры: не узнать, что впереди (%s) — возвращаю", e)
            busy = False
        if busy:
            if not self._return_timer.isActive():
                core.log.info("Окно после игры: впереди окно во весь экран — вернусь, когда его уберут")
                self._return_timer.start()
            return
        core.log.info("Игры закрыты — окно снова на экране")
        self.restore_from_tray()  # сколько наиграно — покажет showEvent

    def quit_app(self):
        """«Выход» в меню трея — программа закрывается совсем."""
        self._quitting = True
        if self.tray is not None:
            self.tray.hide()
        QApplication.quit()

    def closeEvent(self, event):
        by_user = self._user_close or event.spontaneous()  # крестик, Alt+F4, «Закрыть окно» на панели задач
        self._user_close = False
        if by_user and not self._quitting and self.settings.get("close_to_tray") and self._ensure_tray():
            event.ignore()
            self.hide_to_tray()
            return
        self._quitting = True
        super().closeEvent(event)
        if event.isAccepted():
            if self.tray is not None:
                self.tray.hide()
            # Программа не выходит сама, когда закрылось последнее окно (иначе спрятанное в трей окно её бы
            # закрыло), — выходим явно
            QTimer.singleShot(0, QApplication.quit)

    @staticmethod
    def needs_steam_setup():
        """Первый запуск: Steam ещё не подключали, не нажимали «Пропустить» и не выбрали «Без ключа».
        Кто обновился с ключом и SteamID, мастер не видит."""
        settings = core.load_settings()
        if settings["steam_api_key"] and settings["steam_id"]:
            return False
        return settings.get("steam_setup") not in ("done", "skipped", "no_key")

    def run_steam_setup(self):
        """Мастер подключения к Steam: при первом запуске, из «Настроек» и из «Импорт из Steam» без ключа."""
        dialog = SteamSetupDialog(self)
        core.log.info("Открыто окно «Подключение к Steam»")
        dialog.exec()
        connected, want_import, no_key = dialog.connected, dialog.want_import, dialog.no_key
        repeated, session_id, grid_saved = dialog.repeated, dialog.session_id, dialog.grid_saved
        skipped = dialog.skipped
        core.log.info("Окно «Подключение к Steam» закрыто: %s",
                      "подключено" if connected else "без ключа" if no_key else "«Пропустить»" if skipped
                      else "закрыто без выбора")
        dialog.deleteLater()
        self.settings = core.load_settings()
        if grid_saved:
            self.on_griddb_key_changed()
        if connected:
            self.session_steam_id = ""
        elif no_key:
            self.session_steam_id = session_id  # SteamID не запомнили — помним только до закрытия программы
        if no_key:
            if repeated:
                return  # «Без ключа» уже выбирали — всё как было, лишних уведомлений не нужно
            self.settings_page.show_keys()
            self.music_page.build_sources()  # разделы саундтреков по аккаунтам — по запомненному SteamID
            if QWebEngineView and not core.owned_apps():
                self.offer_store_login()
            else:
                notify("success", self, "Работаем без ключа",
                       "Игры добавляются на вкладке «Игры Steam» → «Добавить» — с поиском по магазину Steam.", 7000)
            return
        if not connected:
            # Отказ запоминаем только по «Пропустить». Закрыли мастер иначе — при следующем запуске он снова
            if skipped and not (self.settings["steam_api_key"] and self.settings["steam_id"]) \
                    and self.settings.get("steam_setup") != "no_key":  # «Без ключа» с прошлого раза остаётся
                core.save_settings(steam_setup="skipped")  # при следующем запуске не навязываемся
                self.show_steam_later()
            return
        self.settings_page.show_keys()
        self.library_page.set_import_busy(False)
        self.music_page.build_sources()  # пометки «скачан другим аккаунтом» — по новому SteamID
        if want_import:
            self.switchTo(self.library_page)
            self.library_page.import_from_steam()
        elif self.home_page.game_page.game and self.home_page.game_page.isVisible():
            self.home_page.game_page.show_game(self.home_page.game_page.game)  # с ключом появятся достижения

    def run_griddb_setup(self):
        """«Настройки» → «Ключ SteamGridDB»: что даёт ключ, как его получить, проверка и сохранение."""
        dialog = SteamGridDialog(self)
        core.log.info("Открыто окно «Ключ SteamGridDB»")
        dialog.exec()
        saved = dialog.saved
        dialog.deleteLater()
        core.log.info("Окно «Ключ SteamGridDB» закрыто: %s", "ключ сохранён" if saved else "без изменений")
        if saved:
            self.on_griddb_key_changed()
            notify("success", self, "Ключ SteamGridDB сохранён",
                   "Обложки, фоны и живые фоны, которых нет в Steam, программа теперь возьмёт из SteamGridDB.", 6000)

    def on_griddb_key_changed(self):
        """Ключ SteamGridDB добавили, сменили или стёрли: игры без картинок ищутся заново."""
        self.settings = core.load_settings()
        self.settings_page.show_keys()
        try:
            core.clear_artwork_misses()
            core.forget_cover_checks()  # обложки, собранные Steam из шапки, ищем в SteamGridDB заново
        except OSError as e:
            core.log.warning("Не удалось забыть ненайденные фоны и логотипы: %s", e)
        if self.covers.retry(self.library.games) >= LOADING_THRESHOLD:
            self.home_page.show_loading()
        self.covers.upgrade(self.library.games)
        game_page = self.home_page.game_page
        if game_page.game and game_page.isVisible():
            game_page.show_game(game_page.game)  # фон, логотип и живой фон — уже с новым ключом

    def offer_store_login(self):
        """После «Без ключа»: что есть на аккаунте, Steam без ключа показывает только после входа в магазин.
        Шаг необязательный — можно войти позже прямо из окна «Добавить игру»."""
        if not confirm(self, "Показать, что есть на вашем аккаунте?",
                       "Без ключа Steam показывает ваши игры и саундтреки только тому, кто вошёл в магазин Steam — "
                       "здесь, во встроенном браузере. Тогда при добавлении игр будет видно, какие уже есть на "
                       "аккаунте, а в «Саундтреках» — купленные альбомы.\n\n"
                       "Удобнее и безопаснее — по QR-коду в мобильном приложении Steam: пароль в программу не "
                       "вводится вовсе. Вход запомнится только на этом ПК, стереть — «Настройки» → «Выйти из "
                       "магазина Steam». Можно и позже: «Игры Steam» → «Добавить» → «Показать, что есть на моём аккаунте».",
                       "Войти в магазин"):
            notify("success", self, "Работаем без ключа",
                   "Игры добавляются на вкладке «Игры Steam» → «Добавить» — с поиском по магазину Steam.", 7000)
            return
        self.switchTo(self.library_page)
        self.music_page.sync_steam(after=self.library_page.offer_owned_games, back_text="К играм Steam",
                                   return_page=self.library_page, ask=False)

    def show_steam_later(self):
        """Окно после «Пропустить»: что работает без Steam. «Добавить игру» — сразу к поиску игры."""
        dialog = SteamLaterDialog(self)
        core.log.info("Открыто окно «Steam можно подключить позже»")
        add = bool(dialog.exec())
        dialog.deleteLater()
        if add:
            self.switchTo(self.library_page)
            self.library_page.add_games()

    def on_library_changed(self):
        if self.covers.enqueue(self.all_games()) >= LOADING_THRESHOLD:
            self.home_page.show_loading()

    def all_games(self):
        """Игры Steam и все свои списки — для обложек."""
        return self.library.games + [game for lib in self.own_libs() for game in lib.ports]

    # Свои списки игр: вид игры (core.OWN_KINDS) → (список на окне, вкладка, источник рулетки)
    OWN_LISTS = (("port", "ports", "native_page", "ports"), ("disc", "discs", "disc_page", "discs"),
                 ("emu", "emus", "emu_page", "emus"), ("xbox", "xbox", "xbox_page", "xbox"))

    def own_libs(self):
        return [getattr(self, lib) for _kind, lib, _page, _source in self.OWN_LISTS]

    def own_pages(self):
        """Вкладки своих списков (порты, дисковые, эмуляторы, XBOX) — те, что уже созданы."""
        pages = (getattr(self, page, None) for _kind, _lib, page, _source in self.OWN_LISTS)
        return [page for page in pages if page is not None]

    def page_for(self, game):
        """Вкладка, на которой живёт игра из своих списков."""
        kind = game.get("kind")
        page = next((page for k, _lib, page, _source in self.OWN_LISTS if k == kind), "native_page")
        return getattr(self, page)

    def name_in_use(self, name, skip=None):
        """Название есть у какой-то игры в программе (кроме skip): тогда её обложку не трогаем — она общая."""
        if self.library.find(name):
            return True
        key = name.casefold()
        return any(p is not skip and p["name"].casefold() == key for lib in self.own_libs() for p in lib.ports)

    # Что крутит рулетка: игры Steam, порты, дисковые, эмуляторы, XBOX — по отдельности и вместе. Ключ — источники
    # через «+»; all — все, где есть игры
    POOL_SOURCES = ("steam", "ports", "discs", "emus", "xbox")

    def pool_lists(self):
        lists = {"steam": self.library.games}
        lists.update({source: getattr(self, lib).ports for _kind, lib, _page, source in self.OWN_LISTS})
        return lists

    def pool_sources(self):
        """Источники, в которых есть игры, — из них и можно выбирать."""
        lists = self.pool_lists()
        return [s for s in self.POOL_SOURCES if lists[s]]

    def roulette_pool(self):
        """Что крутит рулетка сейчас: «steam», «steam+ports», «discs», «col:<номер коллекции>» и т. п. Выбранного
        источника больше нет (порты убрали, коллекцию удалили или опустошили) — остаётся то, что есть из
        выбранного, а если ничего — всё, где есть игры. «Все игры» (all) — все источники, где есть игры."""
        pool = self.settings.get("roulette_pool") or "steam"
        # «mix» — так «Steam и порты» назывались в первых сборках 2.4; «steam+ports+discs» — «Все игры» до 2.7
        pool = {"mix": "steam+ports", "steam+ports+discs": "all"}.get(pool, pool)
        if pool.startswith("col:"):
            collection = self.collections.find(pool[4:])
            if collection and self.collection_games(collection):
                return pool
            pool = "steam"
        available = self.pool_sources()
        if pool == "all":
            return "+".join(available) or "steam"
        chosen = [s for s in self.POOL_SOURCES if s in pool.split("+") and s in available]
        return "+".join(chosen or available) or "steam"

    def roulette_games(self):
        """Игры для барабана — по выбору рядом с «Крутить». В списке те же словари, что в играх и портах.
        Убранные из рулетки и пройденные (кубок — у игр всех разделов) сюда не попадают, кроме коллекций: там
        крутятся все их игры. Игры Steam — ещё и по фильтрам, если они включены."""
        pool = self.roulette_pool()
        if pool.startswith("col:"):
            return list(self.collection_games(self.collections.find(pool[4:])))
        lists = self.pool_lists()
        games = []
        for source in pool.split("+"):
            games += [g for g in lists.get(source, []) if not self.roulette.has(g) and not g.get("completed_at")]
        if self.filters_on():
            filters, meta = self.roulette_filters(), self.steam_meta
            games = [g for g in games if g.get("appid") and core.meta_matches(meta.get(str(int(g["appid"]))), filters)]
        return games

    def roulette_filters(self):
        filters = self.settings.get("roulette_filters")
        return filters if isinstance(filters, dict) else {}

    def filters_on(self):
        """Фильтры включены и действуют: они только для игр Steam — когда рулетка крутит только их."""
        return self.roulette_pool() == "steam" and core.filters_active(self.roulette_filters())

    def back_to_collection(self):
        """«К коллекции» со страницы игры: на вкладку «Коллекции», в ту коллекцию, где эта игра выделена."""
        page = self.collections_page
        home = self.home_page
        collection, game = None, None
        if home.game_page.isVisible():
            collection, game = home.game_page.origin, home.game_page.game
            home.game_page.stop_video()
        for ports_page in self.own_pages():
            if ports_page.page.isVisible():
                collection, game = ports_page.page.origin, ports_page.page.port
                ports_page.show_list()  # страница игры не остаётся висеть на её вкладке
        self.switchTo(page)
        if collection is not None and any(c is collection for c in self.collections.collections):
            page.open_collection(collection)
            page.reveal(game)
        else:
            page.show_list()

    def collection_games(self, collection):
        """Игры коллекции, которые сейчас есть в списках, — те же словари, что в играх, портах и дисковых."""
        if not collection:
            return []
        by_appid = {int(g["appid"]): g for g in self.library.games if g.get("appid")}
        libs = {kind: getattr(self, lib) for kind, lib, _page, _source in self.OWN_LISTS}
        games, seen = [], set()
        for ref in collection["items"]:
            if ref["kind"] == "steam":
                game = by_appid.get(ref["appid"]) if "appid" in ref else self.library.find(ref["name"])
            else:
                game = libs[ref["kind"]].find(ref["id"]) if ref["kind"] in libs else None
            if game is not None and id(game) not in seen:
                seen.add(id(game))
                games.append(game)
        return games

    def save_collections(self):
        try:
            self.collections.save()
            return True
        except OSError as e:
            notify("error", self, "Не удалось сохранить коллекции", str(e))
            return False

    def save_ports(self, lib=None):
        lib = lib or self.ports
        try:
            lib.save()
            return True
        except OSError as e:
            names = {"disc": "дисковых игр", "emu": "игр для эмуляторов", "xbox": "игр XBOX"}
            notify("error", self, "Не удалось сохранить список " + names.get(lib.kind, "портов"), str(e))
            return False

    def save_library(self):
        try:
            self.library.save()
            return True
        except OSError as e:
            notify("error", self, "Не удалось сохранить список игр", str(e))
            return False

    def open_in_steam(self, url, game=None, action="store"):
        """Открывает ссылку Steam в фоне и показывает окно ожидания, пока Steam не откликнется."""
        dialog = SteamActionDialog(self, game, action)
        dialog.show()
        self._steam_dialog = dialog
        worker = Worker(core.open_url, url, parent=self)
        worker.finished.connect(self._on_steam_delivered)
        worker.failed.connect(self._on_steam_failed)
        worker.start()

    def _on_steam_delivered(self, _result):
        try:
            self._steam_dialog.delivered()
        except RuntimeError:
            pass  # окно уже закрыто

    def _on_steam_failed(self, message):
        notify("error", self, "Не удалось открыть Steam", "Проверьте, что Steam установлен.")
        try:
            self._steam_dialog.fail(message)
        except RuntimeError:
            pass  # окно уже закрыто

    def launch_game(self, game):
        """Steam сам запустит игру или, если она не установлена, откроет окно установки."""
        appid = game.get("appid") if game else None
        if not appid:
            return
        installed = core.is_installed(appid)
        if not installed and not self.confirm_steam_account("установит игру"):
            return
        core.log.info("%s «%s» (%s)", "Запуск" if installed else "Установка", game["name"], appid)
        if installed:
            self.open_in_steam(f"steam://run/{appid}", game, "run")
        else:
            self.open_in_steam(f"steam://install/{appid}", game, "install")

    # Команды Steam, которые страница во встроенном браузере может передать: установка, запуск и страница
    # в магазине — только с номером приложения и без параметров. Остальное (параметры запуска, удаление,
    # прочие команды) программа не передаёт: так страница не заставит Steam сделать что-то за спиной пользователя.
    STEAM_LINK_RE = re.compile(r"steam://(install|run|store|nav/games/details)/(\d+)/?", re.IGNORECASE)

    def open_steam_link(self, url):
        """Ссылка steam:// со страницы во встроенном браузере — например, «Установить» в магазине Steam."""
        text = url.toString()
        match = self.STEAM_LINK_RE.fullmatch(text)
        if not match:
            core.log.warning("Встроенный браузер: страница попросила Steam выполнить «%s» — не передаю", text[:120])
            notify("warning", self, "Команда для Steam не передана",
                   "Страница попросила Steam выполнить необычную команду. Из встроенного браузера программа "
                   "передаёт Steam только установку, запуск и страницу в магазине. Если команда нужна — откройте "
                   "страницу «Во внешнем браузере».", 9000)
            return
        action, appid = match.group(1).lower(), int(match.group(2))
        if action == "install" and not self.confirm_steam_account("установит выбранное"):
            return
        core.log.info("Встроенный браузер: передаю в Steam %s", text)
        if action == "install":
            self.music_page.expect_install(appid)  # если это саундтрек — вернёмся к «Саундтрекам» и дождёмся его
        worker = Worker(core.open_url, text, parent=self)  # в фоне: Steam может откликаться долго
        worker.failed.connect(lambda message: notify("error", self, "Не удалось открыть Steam",
                                                     "Проверьте, что Steam установлен."))
        worker.start()

    def my_steam_id(self):
        """Ваш SteamID: запомненный в настройках или — если запоминать отказались — из входа в этом запуске."""
        return self.settings.get("steam_id") or getattr(self, "session_steam_id", "")

    def owns(self, appid):
        """Игра есть на вашем аккаунте: по последней синхронизации покупок или потому, что её установил
        на этот ПК ваш аккаунт (по файлам Steam — без ключа и без входа)."""
        if appid in core.owned_apps():
            return True
        owner, mine = core.installed_owner(appid), self.my_steam_id()
        return bool(owner and mine and owner == mine)

    def confirm_steam_account(self, what):
        """В клиент Steam на ПК вошёл не тот аккаунт, что подключён к программе, — спрашиваем, прежде чем
        передавать ему команду: он выполнит её для себя. True — продолжать."""
        other = core.other_steam_account(core.load_settings()["steam_id"] or getattr(self, "session_steam_id", ""))
        if not other:
            return True
        core.log.info("В клиенте Steam вошёл другой аккаунт (SteamID %s), чем подключён к программе",
                      core.short_steam_id(other))
        name = core.steam_account_names().get(other)
        who = f"«{name}», SteamID {core.short_steam_id(other)}" if name else f"SteamID {core.short_steam_id(other)}"
        return confirm(self, "В Steam вошёл другой аккаунт",
                       f"В Steam на этом ПК сейчас вошёл не тот аккаунт, что подключён к программе "
                       f"(в Steam — {who}). Steam {what} для него, а если "
                       f"у него этого нет — предложит купить. Чтобы получить в свой аккаунт, сначала войдите "
                       f"в Steam им.", "Всё равно открыть Steam")

    def set_music_enabled(self, enabled, save=True):
        self.music.set_enabled(enabled)  # кнопки плееров и переключатель в «Настройках» — по сигналу stateChanged
        if save:
            self.settings["music_enabled"] = enabled
            core.save_settings(music_enabled=enabled)

    def toggle_music(self):
        self.set_music_enabled(not self.music.enabled)

    def show_playing_music(self):
        """Нота в мини-плеере: вкладка «Саундтреки», открытая на альбоме, который играет."""
        playing = self.music_page.playing_source()
        if playing:
            self.music_page.select_source(playing)
        self.switchTo(self.music_page)

    def open_web(self, url):
        """Открыть адрес на вкладке «Браузер»; без встроенного браузера — во внешнем."""
        if not self.web_page or external_only(url):
            QDesktopServices.openUrl(QUrl(url))
            return
        self.web_page.open(url)
        self.switchTo(self.web_page)

    def play_pause(self):
        """Кнопка ▶/❚❚: выключенную музыку включает, иначе ставит на паузу или продолжает."""
        if not self.music.enabled:
            self.set_music_enabled(True)
        else:
            self.music.set_paused(not self.music.paused)

    def cycle_shuffle(self):
        """Кнопка «вперемешку» в любом плеере: выключено → вся музыка → только саундтреки → выключено."""
        modes = MusicPlayer.SHUFFLE_MODES
        mode = modes[(modes.index(self.music.shuffle_mode) + 1) % len(modes)]
        core.save_settings(music_shuffle_mode=mode)
        entries = self.music_page.library_entries(mode) if mode != "off" else None
        self.music.set_shuffle_mode(mode, entries)
        if mode != "off" and not entries:
            notify("info", self, "Перемешивать пока нечего",
                   "Скачанных саундтреков нет" + (" и своя музыка не выбрана" if mode == "all" else "")
                   + " — перемешиваю то, что играет.")
        if mode != "off" and not self.music.enabled:
            self.set_music_enabled(True)

    def toggle_repeat(self):
        """Кнопка «повтор трека» в любом плеере. Остальные плееры обновятся по сигналу stateChanged."""
        repeat_one = not self.music.repeat_one
        core.save_settings(music_repeat="one" if repeat_one else "all")
        self.music.set_repeat_one(repeat_one)


class SingleInstance(QObject):
    """Одна копия программы на папку: вторая (ярлык, когда первая в трее, или автозапуск) не открывается, а
    показывает окно первой — две копии писали бы в одни и те же файлы. Связь — локальный канал Windows, доступный
    только этой учётной записи; принимается одно слово «show», больше по нему ничего не передаётся."""

    activated = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        owner = f"{os.environ.get('USERNAME', '')}|{os.path.normcase(core.BASE_DIR)}"
        self.name = "BacklogRoulette-" + hashlib.sha1(owner.encode("utf-8")).hexdigest()[:16]
        self.server = None

    def forward(self):
        """Уже открыта — попросить её показать окно. True — попросили, этой копии запускаться не нужно."""
        socket = QLocalSocket(self)
        socket.connectToServer(self.name)
        if not socket.waitForConnected(500):
            return False
        if sys.platform == "win32":
            try:  # запустили мы — разрешаем первой копии вывести окно поверх остальных
                import ctypes
                ctypes.windll.user32.AllowSetForegroundWindow(-1)
            except (AttributeError, OSError):
                pass
        socket.write(b"show\n")
        socket.waitForBytesWritten(500)
        socket.disconnectFromServer()
        return True

    def listen(self):
        server = QLocalServer(self)
        server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        if not server.listen(self.name):
            QLocalServer.removeServer(self.name)  # остался от копии, которая закрылась аварийно
            if not server.listen(self.name):
                core.log.warning("Вторая копия программы не будет отдавать окно первой: %s", server.errorString())
                return
        server.newConnection.connect(self._on_connection)
        self.server = server

    def _on_connection(self):
        while self.server.hasPendingConnections():
            socket = self.server.nextPendingConnection()
            socket.readyRead.connect(lambda s=socket: self._on_read(s))
            socket.disconnected.connect(socket.deleteLater)

    def _on_read(self, socket):
        if bytes(socket.readAll()).strip()[:16] == b"show":
            core.log.info("Программу запустили ещё раз — показываю окно этой копии")
            self.activated.emit()
        socket.disconnectFromServer()


def install_error_hooks(window):
    """Любая непойманная ошибка пишется в лог, а пользователь видит уведомление вместо молчаливого сбоя.

    Уведомление само может задеть то место, где случилась ошибка (затемнение уводит мышь со списка — и снова та же
    ошибка). Поэтому пока одно уведомление об ошибке показывается, новое не открывается, а одинаковые ошибки
    подряд уведомляют не чаще раза в ERROR_NOTICE_PAUSE секунд — иначе программа зацикливается и не отвечает."""
    ERROR_NOTICE_PAUSE = 30
    state = {"busy": False, "last": "", "at": 0.0}

    def on_error(exc_type, exc, tb):
        core.log.critical("Непредвиденная ошибка", exc_info=(exc_type, exc, tb))
        if threading.current_thread() is not threading.main_thread() or state["busy"]:
            return
        text = f"{exc_type.__name__}: {core.mask_secrets(exc)}"
        now = time.monotonic()
        if text == state["last"] and now - state["at"] < ERROR_NOTICE_PAUSE:
            return
        state.update(busy=True, last=text, at=now)
        try:
            notify("error", window, "Что-то пошло не так", f"{text}\nПодробности — на вкладке «Логи».",
                   duration=10000)
        except Exception:  # уведомление не открылось — ошибка уже в логе, главное не упасть здесь
            core.log.exception("Уведомление об ошибке не показалось")
        finally:
            state["busy"] = False

    sys.excepthook = on_error
    threading.excepthook = lambda args: core.log.critical(
        "Непредвиденная ошибка в фоновом потоке",
        exc_info=(args.exc_type, args.exc_value, args.exc_traceback))


def choose_media_backend():
    """Включает проигрыватель FFmpeg, если он есть рядом с PySide6.

    В Windows у Qt два проигрывателя: встроенный в Windows и FFmpeg. Новые трейлеры Steam идут только
    потоком HLS (1080p и ниже) — его открывает лишь FFmpeg. Встроенный отвечает «Unsupported media type»,
    и остаётся только старый маленький mp4. Ставить переменную нужно до первого QMediaPlayer.
    """
    import PySide6
    folder = os.path.join(os.path.dirname(PySide6.__file__), "plugins", "multimedia")
    try:
        plugins = sorted(f for f in os.listdir(folder) if f.lower().endswith(".dll"))
    except OSError:
        plugins = []
    has_ffmpeg = any(f.lower().startswith("ffmpegmediaplugin") for f in plugins)
    if has_ffmpeg and not os.environ.get("QT_MEDIA_BACKEND"):
        os.environ["QT_MEDIA_BACKEND"] = "ffmpeg"
    core.log.info("PySide6 %s, проигрыватели: %s, выбран: %s", PySide6.__version__,
                  ", ".join(plugins) or "не найдены", os.environ.get("QT_MEDIA_BACKEND", "по умолчанию"))
    if not has_ffmpeg:
        core.log.warning("Проигрыватель FFmpeg не найден — трейлеры будут в низком качестве. "
                         "Переустановите PySide6 или пересоберите программу через build.bat")


def main():
    startup = Timing("запуск", start=LAUNCHED)
    core.setup_logging()
    startup.mark("модули")
    core.log.info("Запуск %s %s (Python %s) — %s", APP_NAME, __version__, sys.version.split()[0], COPYRIGHT)
    # После «Обновить»: ждём, пока закроется прежняя версия, и убираем её файл
    updated_from = core.finish_update()
    if updated_from:
        core.log.info("Программа обновлена: %s → %s", updated_from, __version__)
    choose_media_backend()
    if sys.platform == "win32":
        # Без этого Windows при запуске из .py показывает на панели задач значок Python
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        except (AttributeError, OSError):
            pass
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setOrganizationName(AUTHOR)
    instance = SingleInstance(app)
    if instance.forward():
        core.log.info("Программа уже открыта — показал её окно, вторая копия не запускается")
        return
    instance.listen()
    # Окно может прятаться в трей — тогда закрытие последнего окна не значит выход; выходит MainWindow сама
    app.setQuitOnLastWindowClosed(False)
    install_hang_watchdog(app)
    icon = core.find_resource(core.ICON_NAME)
    if icon:
        app.setWindowIcon(QIcon(icon))  # для главного окна и всех диалогов
    setTheme(THEMES.get(core.load_settings()["theme"], Theme.AUTO))
    startup.mark("Qt")
    autostarted = core.AUTOSTART_ARG in sys.argv[1:]
    hidden = autostarted and bool(core.load_settings().get("autostart_hidden", True))
    if autostarted:
        core.log.info("Запуск вместе с Windows%s", " — сразу в трей" if hidden else "")
    window = MainWindow(startup, updated_from, start_hidden=hidden)
    install_error_hooks(window)
    instance.activated.connect(window.restore_from_tray)
    app.commitDataRequest.connect(lambda *_: setattr(window, "_quitting", True))  # выход из Windows — не в трей
    app.aboutToQuit.connect(window.play_tracker.flush)  # игра ещё идёт — время до закрытия программы засчитывается
    if hidden and window._ensure_tray():
        QTimer.singleShot(0, lambda: startup.done("в трее"))
    else:
        window.start_hidden = False  # трея нет — без окна программу было бы не открыть
        window.show()
        QTimer.singleShot(0, lambda: startup.done("окно на экране"))  # сработает, когда окно уже нарисовано
    sys.exit(app.exec())


# Имена из других частей ui: их подставляет ui/__init__.py, когда загружены все части (части
# ссылаются друг на друга). Импорт ниже — только для подсказок редактора
if TYPE_CHECKING:
    from .common import CoverPrefetcher, confirm, install_hang_watchdog, notify
    from .player import MusicPlayer, ReelSounds
    from .dialogs import SteamActionDialog, SteamGridDialog, SteamLaterDialog, SteamSetupDialog
    from .cards import CardsPage
    from .browser import WebPage
    from .home import HomePage, MetaCollector
    from .library import LibraryPage
    from .music import MusicPage
    from .settings import SettingsPage
    from .about import AboutPage
    from .shop import ShopPage
    from .port_widgets import PolaroidIcon, external_only
    from .play import PlayTracker
    from .ports import DiscGamesPage, NativePortsPage
    from .emulators import EmuGamesPage
    from .xbox import XboxGamesPage
    from .collections_page import COLLECTION_ICON, CollectionsPage
    from .logs import LogsPage
