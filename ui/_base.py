"""Общее: заплатки qfluentwidgets, встроенный браузер, версия, Worker, Timing, память картинок.

Часть пакета ui (раньше — один файл MySteamRandomApp.py)."""

import os
import sys
import threading
import time
from collections import OrderedDict
from PySide6.QtCore import QEvent, QObject, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from qfluentwidgets import RoundMenu, Theme, TransparentPushButton, isDarkTheme, themeColor
import core

LAUNCHED = getattr(sys.modules.get("__main__"), "LAUNCHED", None) or time.monotonic()  # для замера запуска: отсюда начинается загрузка Qt и библиотек

try:  # полосы прокрутки Fluent для обычных списков Qt (плитка на вкладке «Игры»)
    from qfluentwidgets import SmoothScrollDelegate
except ImportError:
    SmoothScrollDelegate = None

try:  # как сейчас показано боковое меню: полоской значков, раскрытым поверх страницы и т. д.
    from qfluentwidgets import NavigationDisplayMode
except ImportError:
    NavigationDisplayMode = None

try:  # точка «есть обновление» на значке «Настройки» в боковом меню
    from qfluentwidgets import DotInfoBadge, InfoBadgePosition
except ImportError:
    DotInfoBadge = InfoBadgePosition = None

# Прозрачные кнопки Fluent («Удалить с ПК», «К портам», «Другая папка…») без рамки: на размытой подложке
# альбома или игры их не видно, пока не наведёшь мышь. Поэтому вокруг них — тонкая рамка, как у плашек
# на странице игры; под мышью она цвета темы.
_paint_transparent_button = TransparentPushButton.paintEvent


def _paint_outlined_button(self, event):
    _paint_transparent_button(self, event)
    painter = QPainter(self)
    painter.setRenderHint(QPainter.Antialiasing)
    dark = isDarkTheme()
    if not self.isEnabled():
        color = QColor(255, 255, 255, 20) if dark else QColor(0, 0, 0, 16)
    elif getattr(self, "isHover", False) or self.underMouse():
        color = themeColor()
    else:
        color = QColor(255, 255, 255, 40) if dark else QColor(0, 0, 0, 30)
    painter.setPen(QPen(color, 1))
    painter.setBrush(Qt.NoBrush)
    painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 5, 5)
    painter.end()


TransparentPushButton.paintEvent = _paint_outlined_button

# Значки Fluent (на кнопках, в меню, в боковой панели) библиотека при каждой перерисовке заново читает и разбирает
# из SVG-файла — замер: ~15 тыс. раз за полминуты. Разобранный значок запоминаем и только рисуем: вид тот же
# (рисуется так же, векторно), а работы при прокрутке и открытии меню — в разы меньше
try:
    from PySide6.QtSvg import QSvgRenderer
    from qfluentwidgets.common import icon as _fluent_icon_module

    _svg_renderers = OrderedDict()

    def _draw_svg_icon_cached(icon, painter, rect):
        try:
            renderer = _svg_renderers.get(icon)
        except TypeError:  # QByteArray и другие нехэшируемые — без запоминания, как в библиотеке
            QSvgRenderer(icon).render(painter, QRectF(rect))
            return
        if renderer is None:
            renderer = QSvgRenderer(icon)
            _svg_renderers[icon] = renderer
            if len(_svg_renderers) > 512:  # разных значков в программе меньше сотни; запас — на цвета и темы
                _svg_renderers.popitem(last=False)
        renderer.render(painter, QRectF(rect))

    if callable(getattr(_fluent_icon_module, "drawSvgIcon", None)):
        _fluent_icon_module.drawSvgIcon = _draw_svg_icon_cached

    # Перекрашенный значок (цвет, заливка) библиотека каждый раз заново собирает из XML — замер: ~1,4 мс на значок,
    # почти 3 с за минуту. Готовый текст SVG для того же файла и цвета запоминаем
    _orig_write_svg = getattr(_fluent_icon_module, "writeSvg", None)
    _written_svgs = OrderedDict()

    def _write_svg_cached(iconPath, indexes=None, **attributes):
        try:
            key = (iconPath, tuple(indexes) if indexes else None, tuple(sorted(attributes.items())))
            hash(key)
        except TypeError:
            return _orig_write_svg(iconPath, indexes, **attributes)
        svg = _written_svgs.get(key)
        if svg is None:
            svg = _orig_write_svg(iconPath, indexes, **attributes)
            _written_svgs[key] = svg
            if len(_written_svgs) > 512:
                _written_svgs.popitem(last=False)
        return svg

    if callable(_orig_write_svg):
        _fluent_icon_module.writeSvg = _write_svg_cached

    # QIcon из значка Fluent (пункты меню, кнопки) — тоже каждый раз заново из файла; одинаковый — один на всех
    from qfluentwidgets import Theme as _Theme

    _FluentIconBase = getattr(_fluent_icon_module, "FluentIconBase", None)
    _orig_fluent_icon = getattr(_FluentIconBase, "icon", None)
    _fluent_qicons = OrderedDict()

    def _fluent_icon_cached(self, theme=_Theme.AUTO, color=None):
        try:
            key = (self.path(theme), QColor(color).name(QColor.HexArgb) if color is not None else None)
        except Exception:  # чужой значок со своим path — как в библиотеке
            return _orig_fluent_icon(self, theme, color)
        icon = _fluent_qicons.get(key)
        if icon is None:
            icon = _orig_fluent_icon(self, theme, color)
            _fluent_qicons[key] = icon
            if len(_fluent_qicons) > 512:
                _fluent_qicons.popitem(last=False)
        return icon

    if callable(_orig_fluent_icon):
        _FluentIconBase.icon = _fluent_icon_cached
except ImportError:
    pass

# Контекстные меню открываются сразу, без анимации выезда: Fluent «выдвигает» меню кадр за кадром, и поверх
# окна с акриловым фоном каждый кадр дорогой — меню появлялось рывком. Вид меню (скругление, тень) тот же.
# В новых версиях библиотеки выезд задаёт aniType, а не ani, — выключаем оба
try:
    from qfluentwidgets import MenuAnimationType as _MenuAnimationType
    _MENU_NO_ANIMATION = _MenuAnimationType.NONE
except (ImportError, AttributeError):
    _MENU_NO_ANIMATION = None
_round_menu_exec = RoundMenu.exec


def _round_menu_exec_instant(self, pos, ani=True, aniType=None, *args, **kwargs):
    if _MENU_NO_ANIMATION is None:
        return _round_menu_exec(self, pos, False, *args, **kwargs)
    return _round_menu_exec(self, pos, False, _MENU_NO_ANIMATION, *args, **kwargs)


RoundMenu.exec = _round_menu_exec_instant


def _artwork_with_image(game, kind, key):
    """Фон или логотип игры (см. core.get_artwork) — сразу распакованный из файла, в фоновом потоке.
    QImage можно создавать вне главного потока; в главном из него только делается QPixmap — это быстро."""
    path = core.get_artwork(game, kind, key)
    image = _art_image(path) if path else QImage()
    if path and not image.isNull():
        with _art_lock:
            _art_last[_art_game_key(game, kind)] = path
    return path, image


# Фоны и логотипы последних открытых игр — в памяти: открыли игру снова — картинка на месте сразу, без серого
# кадра, пока она распаковывается. Ключ — файл и время его изменения: сменили картинку — распакуется заново
ART_MEMORY = 24
_art_lock = threading.Lock()
_art_images = OrderedDict()   # (путь, mtime) → QImage
_art_last = {}                # (игра, вид) → путь к последней показанной картинке
_backdrops = OrderedDict()    # (путь, mtime) → готовая подложка окна (core.make_backdrop)


def _art_game_key(game, kind):
    return kind, game.get("name"), game.get("appid"), game.get("ms_id")


def _file_stamp(path):
    try:
        return path, os.path.getmtime(path)
    except OSError:
        return None


def _remember(cache, key, value):
    cache[key] = value
    cache.move_to_end(key)
    while len(cache) > ART_MEMORY:
        cache.popitem(last=False)


def _art_image(path):
    stamp = _file_stamp(path)
    if stamp is None:
        return QImage()
    with _art_lock:
        image = _art_images.get(stamp)
        if image is not None:
            _art_images.move_to_end(stamp)
            return image
    image = QImage(path)
    if not image.isNull():
        with _art_lock:
            _remember(_art_images, stamp, image)
    return image


def _remembered_art(game, kind):
    """(путь, QImage) фона или логотипа, уже распакованного в этот запуск, — или None."""
    with _art_lock:
        path = _art_last.get(_art_game_key(game, kind))
    stamp = _file_stamp(path) if path else None
    if stamp is None:
        return None
    with _art_lock:
        image = _art_images.get(stamp)
    return (path, image) if image is not None else None


def _backdrop_remembering(path):
    result = core.make_backdrop(path)
    stamp = _file_stamp(path) if path else None
    if stamp is not None and result is not None:
        with _art_lock:
            _remember(_backdrops, stamp, result)
    return result


def _remembered_backdrop(path):
    stamp = _file_stamp(path) if path else None
    if stamp is None:
        return None
    with _art_lock:
        return _backdrops.get(stamp)

# Окна поверх программы (подключение к Steam, импорт, вопросы) — это затемнение на всё окно, и оно закрывает
# заголовок с крестиком. Поэтому заголовок поднимается над затемнением, а окно программы можно таскать и за само
# затемнение — например, чтобы перенести его на второй экран, не закрывая окна.
try:
    from qfluentwidgets.components.dialog_box.mask_dialog_base import MaskDialogBase

    try:
        from qframelesswindow.utils import startSystemMove as _start_system_move
    except ImportError:
        _start_system_move = None

    class _MaskDrag(QObject):
        def eventFilter(self, obj, event):
            if event.type() == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                window = obj.window()
                if _start_system_move:
                    _start_system_move(window, event.globalPosition().toPoint())
                elif window.windowHandle():
                    window.windowHandle().startSystemMove()
                return True
            return False

    _mask_dialog_init = MaskDialogBase.__init__

    class _TitleBarAbove(QObject):
        """Заголовок окна с кнопками «свернуть», «развернуть» и крестиком — поверх затемнения: окно
        поверх программы (например, мастер подключения к Steam) не мешает закрыть её крестиком."""

        def __init__(self, dialog, title_bar):
            super().__init__(dialog)
            self.title_bar = title_bar

        def eventFilter(self, obj, event):
            if event.type() == QEvent.Show:
                QTimer.singleShot(0, self._raise)  # после показа: окно поднимается при открытии
            return False

        def _raise(self):
            try:
                self.title_bar.raise_()
            except RuntimeError:
                pass  # окно программы уже закрыто

    def _draggable_mask_init(self, *args, **kwargs):
        _mask_dialog_init(self, *args, **kwargs)
        mask = getattr(self, "windowMask", None)
        if mask is not None:
            self._mask_drag = _MaskDrag(self)  # держим ссылку, иначе фильтр удалится вместе с обёрткой Python
            mask.installEventFilter(self._mask_drag)
        title_bar = getattr(self.window(), "titleBar", None)
        if title_bar is not None:
            self._title_above = _TitleBarAbove(self, title_bar)
            self.installEventFilter(self._title_above)
            title_bar.raise_()

    MaskDialogBase.__init__ = _draggable_mask_init
except (ImportError, AttributeError):
    pass

# Встроенный браузер. Движок нужно загрузить до создания QApplication. Нет его — ссылки
# открываются во внешнем браузере, как раньше.
try:
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
    from PySide6.QtWebEngineWidgets import QWebEngineView
except ImportError:
    QWebEngineView = None

__version__ = "2.8.2"
APP_NAME = "Backlog Roulette"
APP_ID = "byRedFox.BacklogRoulette"  # для Windows: своя иконка и группа на панели задач
AUTHOR = "Sergey Tsepa"
AUTHOR_NICK = "byRedFox"
COPYRIGHT = f"© 2026 {AUTHOR}"
REPO_URL = "https://github.com/byRedFox/BacklogRoulette"
LICENSE_NAME = "GNU GPL v3"  # как у PySide6-Fluent-Widgets, на котором построен интерфейс

THEMES = {"auto": Theme.AUTO, "light": Theme.LIGHT, "dark": Theme.DARK}
THEME_KEYS = ["auto", "light", "dark"]
THEME_TITLES = ["Как в системе", "Светлая", "Тёмная"]

# Сколько новых игр без обложек должно появиться (например, после импорта),
# чтобы снова показать экран загрузки вместо барабана
LOADING_THRESHOLD = 5


# --- Вспомогательное --------------------------------------------------------
class Worker(QObject):
    """Выполняет функцию в фоновом потоке, чтобы окно не зависало на сетевых запросах.

    Сигналы доходят до слотов виджетов в главном потоке через очередь Qt.
    """

    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, fn, *args, parent=None):
        super().__init__(parent)  # родитель держит объект живым, пока идёт работа
        self.fn, self.args = fn, args

    def start(self):
        self.finished.connect(self.deleteLater)
        self.failed.connect(self.deleteLater)
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        try:
            result = self.fn(*self.args)
        except (core.ServiceBusy, core.CardsUnavailable) as e:  # сайт не ответил — обычное дело, простыня не нужна
            core.log.warning("%s: %s", getattr(self.fn, "__name__", self.fn), core.mask_secrets(e))
            self.failed.emit(core.mask_secrets(f"{type(e).__name__}: {e}"))
        except Exception as e:  # noqa: BLE001 — показываем любую ошибку пользователю
            core.log.exception("Ошибка в фоновой задаче %s", getattr(self.fn, "__name__", self.fn))
            self.failed.emit(core.mask_secrets(f"{type(e).__name__}: {e}"))
        else:
            self.finished.emit(result)


class Timing:
    """Замер для лога: сколько секунд прошло от начала операции до каждого её этапа.

    В лог уходит одна строка: «Замер: запуск — 2.41 с (модули 1.10, окно собрано 2.05, …)».
    По этим строкам видно, где программа на самом деле ждёт, — их и стоит ускорять.
    """

    def __init__(self, name, start=None):
        self.name = name
        self.start = time.monotonic() if start is None else start
        self.marks = []
        self.finished = False

    def mark(self, label):
        self.marks.append(f"{label} {time.monotonic() - self.start:.2f}")

    def done(self, label=None):
        if self.finished:
            return
        if label:
            self.mark(label)
        self.finished = True
        core.log.info("Замер: %s — %.2f с (%s)", self.name, time.monotonic() - self.start, ", ".join(self.marks))


try:
    from qfluentwidgets import InfoBarIcon  # цветные значки «успех / сведения / внимание / ошибка»

    NOTICE_ICONS = {"success": InfoBarIcon.SUCCESS, "info": InfoBarIcon.INFORMATION,
                    "warning": InfoBarIcon.WARNING, "error": InfoBarIcon.ERROR}
except (ImportError, AttributeError):
    NOTICE_ICONS = {}
