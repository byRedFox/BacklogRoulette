"""Страница «Игры Steam»: список и плитка обложек.

Часть пакета ui (раньше — один файл MySteamRandomApp.py)."""

from typing import TYPE_CHECKING
import threading
from collections import OrderedDict
from PySide6.QtCore import QEvent, QObject, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor, QFont, QFontMetrics, QImage, QKeySequence, QPainter, QPainterPath, QPen, QPixmap, QShortcut
)
from PySide6.QtWidgets import (
    QAbstractItemView, QFileDialog, QFrame, QHBoxLayout, QListView, QListWidget, QListWidgetItem, QStyle,
    QStyledItemDelegate, QStyleOptionViewItem, QStackedWidget, QVBoxLayout, QWidget
)
from qfluentwidgets import (
    Action, CaptionLabel, ComboBox, FluentIcon as FIF, ListWidget, PrimaryPushButton, PushButton, RoundMenu,
    SearchLineEdit, TitleLabel, TransparentToggleToolButton, isDarkTheme, themeColor
)
import core

from ._base import LOADING_THRESHOLD, QWebEngineView, SmoothScrollDelegate, Worker

# --- Страница «Игры» --------------------------------------------------------
class CoverThumbs(QObject):
    """Уменьшенные обложки для плитки на вкладке «Игры». Читаются с диска в фоновом потоке, по мере того как
    плитки появляются на экране, и хранятся в памяти не больше LIMIT штук: 800 полноразмерных обложек
    заняли бы сотни мегабайт. get() → QPixmap, None (обложки нет) или LOADING (ещё читается)."""

    LOADING = object()
    LIMIT = 500
    QUEUE_LIMIT = 120  # прокрутили далеко — старые просьбы уже не нужны
    _loaded = Signal(str, object)  # название, QImage или None — из фонового потока

    def __init__(self, size, parent=None):
        super().__init__(parent)
        self.size = size  # размер обложки на плитке в точках экрана
        self.ratio = 1.0
        self.updated = None  # что вызвать, когда обложка готова (перерисовать плитку)
        self._cache = OrderedDict()
        self._lock = threading.Lock()
        self._queue, self._queued = [], set()
        self._running = False
        self._loaded.connect(self._on_loaded)

    def get(self, name):
        if name in self._cache:
            self._cache.move_to_end(name)
            return self._cache[name]
        with self._lock:
            if name not in self._queued:
                self._queued.add(name)
                self._queue.append(name)
                for old in self._queue[:-self.QUEUE_LIMIT]:
                    self._queued.discard(old)
                del self._queue[:-self.QUEUE_LIMIT]
            if self._running:
                return self.LOADING
            self._running = True
        threading.Thread(target=self._run, daemon=True).start()
        return self.LOADING

    def forget(self, name):
        """Обложка игры сменилась — перечитать её с диска."""
        self._cache.pop(name, None)

    def clear(self):
        self._cache.clear()

    def _run(self):
        width, height = round(self.size.width() * self.ratio), round(self.size.height() * self.ratio)
        while True:
            with self._lock:
                if not self._queue:
                    self._running = False
                    return
                name = self._queue.pop()  # последние просьбы — то, что сейчас на экране
                self._queued.discard(name)
            path = core.find_cover(name)
            image = QImage(path) if path else None
            if image is not None and image.isNull():
                image = None
            if image is not None:
                image = image.scaled(width, height, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            try:
                self._loaded.emit(name, image)
            except RuntimeError:
                return  # программу закрыли

    def _on_loaded(self, name, image):
        pixmap = None
        if image is not None:
            pixmap = QPixmap.fromImage(image)
            pixmap.setDevicePixelRatio(self.ratio)
        self._cache[name] = pixmap
        while len(self._cache) > self.LIMIT:
            self._cache.popitem(last=False)
        if self.updated:
            self.updated()


class GridFit(QObject):
    """Плитки в сетке — ровно по ширине: сколько колонок влезает, на столько и делится ширина, а каждая плитка
    стоит по центру своей клетки. Без этого Qt ставит плитки с фиксированным шагом от левого края, и всё, что
    не влезло в ещё одну колонку, остаётся пустой полосой справа."""

    def __init__(self, view, tile, gap=8):
        super().__init__(view)
        self.view, self.tile, self.gap = view, QSize(tile), gap
        self._width = -1
        view.viewport().installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Resize:
            self.fit()
        return False

    def fit(self, force=False):
        if self.view.viewMode() != QListView.IconMode:
            return
        width = self.view.viewport().width()
        if width <= 0 or (width == self._width and not force):
            return
        self._width = width
        columns = max(1, width // (self.tile.width() + self.gap))
        self.view.setGridSize(QSize(width // columns, self.tile.height() + self.gap))


class CoverTileDelegate(QStyledItemDelegate):
    """Плитка игры: обложка со скруглёнными углами и название под ней. Выбранные — в рамке цвета темы.

    У игр для эмулятора и игр Game Pass обложка — в своей рамке с плашкой (FRAME_ROLE: (надпись, цвет, сверху ли)):
    снизу — для какой консоли игра, сверху — «GAME PASS»."""

    COVER = QSize(132, 198)
    PAD = 8
    TEXT_H = 38  # две строки названия
    FRAME_ROLE = Qt.UserRole + 20
    FRAME_BAND = 20  # высота плашки с надписью

    # Готовые картинки плиток (обложка со скруглением, рамка, название, значки) — в памяти не больше стольких байт.
    # Видимых плиток ~40–60, а прокрученных туда-обратно — несколько сотен: 96 МБ хватает с запасом
    TILE_BUDGET = 96 * 1024 * 1024

    def __init__(self, thumbs, parent=None):
        super().__init__(parent)
        self.thumbs = thumbs
        self._tiles = OrderedDict()  # ключ плитки → QPixmap (см. _tile_key)
        self._tiles_bytes = 0
        if isinstance(parent, QListView):  # плитки — ровно по ширине вкладки, без пустой полосы справа
            self.grid_fit = GridFit(parent, self.sizeHint(None, None))

    def sizeHint(self, option, index):
        return QSize(self.COVER.width() + 2 * self.PAD, self.COVER.height() + self.TEXT_H + 2 * self.PAD)

    def paint(self, painter, option, index):
        """Плитка рисуется один раз в готовую картинку — при прокрутке она только переносится на экран.
        Заново — лишь фон наведения и рамка выбора: они меняются от движения мыши и щелчков."""
        name = index.data(Qt.UserRole) or ""
        dark = isDarkTheme()
        selected = bool(option.state & QStyle.State_Selected)
        hover = bool(option.state & QStyle.State_MouseOver)
        rect = QRectF(option.rect)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        if selected or hover:
            painter.setPen(Qt.NoPen)
            alpha = (22 if selected else 12) if dark else (14 if selected else 8)
            painter.setBrush(QColor(255, 255, 255, alpha) if dark else QColor(0, 0, 0, alpha))
            painter.drawRoundedRect(rect.adjusted(2, 2, -2, -2), 10, 10)
        pixmap = self.thumbs.get(name)
        ratio = painter.device().devicePixelRatioF() if painter.device() else 1.0
        painter.drawPixmap(option.rect.topLeft(), self._tile(option, index, name, pixmap, dark, ratio))
        if selected:
            cover = QRectF(rect.x() + (rect.width() - self.COVER.width()) / 2, rect.y() + self.PAD,
                           self.COVER.width(), self.COVER.height())
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(themeColor(), 3))
            painter.drawRoundedRect(cover.adjusted(-1.5, -1.5, 1.5, 1.5), 9, 9)
        painter.restore()

    def tile_extra_key(self, index):
        """Что ещё (кроме обложки, рамки и названия) рисуется в готовой плитке — для ключа кэша (у портов —
        кубок и стрелка обновления)."""
        return None

    def _tile_key(self, option, index, name, pixmap, dark, ratio):
        if isinstance(pixmap, QPixmap):
            cover = pixmap.cacheKey()  # обложку сменили — у новой картинки другой ключ, плитка нарисуется заново
        else:
            cover = "none" if pixmap is None else "loading"
        return (name, cover, dark, option.rect.width(), option.rect.height(), option.font.key(), round(ratio, 3),
                repr(index.data(self.FRAME_ROLE)), themeColor().name(), repr(self.tile_extra_key(index)))

    def _tile(self, option, index, name, pixmap, dark, ratio):
        key = self._tile_key(option, index, name, pixmap, dark, ratio)
        tile = self._tiles.get(key)
        if tile is not None:
            self._tiles.move_to_end(key)
            return tile
        width, height = option.rect.width(), option.rect.height()
        tile = QPixmap(max(1, round(width * ratio)), max(1, round(height * ratio)))
        tile.setDevicePixelRatio(ratio)
        tile.fill(Qt.transparent)
        local = QStyleOptionViewItem(option)
        local.rect = QRect(0, 0, width, height)  # та же плитка, но в своих координатах — от левого верхнего угла
        tile_painter = QPainter(tile)
        try:
            self.paint_tile(tile_painter, local, index, name, pixmap, dark)
        finally:
            tile_painter.end()
        size = tile.width() * tile.height() * 4
        self._tiles[key] = tile
        self._tiles_bytes += size
        while self._tiles_bytes > self.TILE_BUDGET and len(self._tiles) > 1:
            _old_key, old = self._tiles.popitem(last=False)
            self._tiles_bytes -= old.width() * old.height() * 4
        return tile

    def paint_tile(self, painter, option, index, name, pixmap, dark):
        """Неизменная часть плитки — обложка, её рамка и название; option.rect — от (0, 0)."""
        rect = QRectF(option.rect)
        painter.save()
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        cover = QRectF(rect.x() + (rect.width() - self.COVER.width()) / 2, rect.y() + self.PAD,
                       self.COVER.width(), self.COVER.height())
        path = QPainterPath()
        path.addRoundedRect(cover, 8, 8)
        painter.save()
        painter.setClipPath(path)
        if isinstance(pixmap, QPixmap):
            painter.drawPixmap(cover, pixmap, QRectF(pixmap.rect()))
        else:
            painter.fillRect(cover, QColor(255, 255, 255, 22) if dark else QColor(0, 0, 0, 14))
            if pixmap is None:  # обложки нет — название на карточке, как на барабане
                painter.setPen(QColor(255, 255, 255, 200) if dark else QColor(0, 0, 0, 180))
                font = QFont(option.font)
                font.setBold(True)
                painter.setFont(font)
                painter.drawText(cover.adjusted(10, 10, -10, -10), Qt.AlignCenter | Qt.TextWordWrap, name)
        frame = index.data(self.FRAME_ROLE)
        if frame:
            self._paint_frame(painter, option, cover, frame)
        painter.restore()
        if not frame:  # тонкая кромка; рамку выбора paint() рисует поверх неё
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(255, 255, 255, 40) if dark else QColor(0, 0, 0, 30), 1))
            painter.drawPath(path)

        # Название — до двух строк под обложкой, не влезло — многоточие
        text_rect = QRectF(rect.x() + 4, cover.bottom() + 6, rect.width() - 8, self.TEXT_H - 6)
        painter.setFont(option.font)
        painter.setPen(QColor(255, 255, 255, 230) if dark else QColor(0, 0, 0, 220))
        painter.drawText(text_rect, Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap,
                         two_lines(name, QFontMetrics(option.font), round(text_rect.width())))
        painter.restore()

    def _paint_frame(self, painter, option, cover, frame):
        """Своя рамка обложки цвета консоли (или Game Pass) и плашка с надписью — снизу или сверху. Рисуется
        внутри обложки (painter уже обрезан по её скруглению), поэтому плитка не меняет размер."""
        label, color, top = frame
        color = QColor(color)
        band = QRectF(cover.x(), cover.top() if top else cover.bottom() - self.FRAME_BAND, cover.width(),
                      self.FRAME_BAND)
        painter.fillRect(band, color)
        painter.setPen(QPen(color, 4))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(cover.adjusted(1, 1, -1, -1), 7, 7)
        font = QFont(option.font)
        font.setPixelSize(11)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(WHITE)
        text = QFontMetrics(font).elidedText(label, Qt.ElideRight, round(band.width() - 12))
        painter.drawText(band, Qt.AlignCenter, text)


def cover_frame(game):
    """Рамка обложки игры для FRAME_ROLE: игра для эмулятора — консоль снизу, Game Pass — «GAME PASS» сверху.
    У остальных игр рамки нет (None)."""
    if core.is_emu(game):
        system = game.get("system") or "other"
        return core.emu_system_title(system), core.emu_system_color(system), False
    if core.is_xbox(game) and game.get("game_pass"):
        return "GAME PASS", GAME_PASS_COLOR, True
    return None


GAME_PASS_COLOR = "#107C10"  # зелёный Xbox


def two_lines(text, metrics, width):
    """Текст в две строки по ширине: что не влезло во вторую — многоточием."""
    words, first = text.split(), ""
    while words and metrics.horizontalAdvance((first + " " + words[0]).strip()) <= width:
        first = (first + " " + words.pop(0)).strip()
    if not first:  # первое слово длиннее строки
        return metrics.elidedText(text, Qt.ElideRight, width)
    rest = " ".join(words)
    return first + ("\n" + metrics.elidedText(rest, Qt.ElideRight, width) if rest else "")


# Порядок игр на вкладках с играми. Новые — по порядку добавления: так работает и для игр, добавленных до 2.4
SORT_TITLES = {"name": "По названию: А–Я", "name_desc": "По названию: Я–А", "new": "Сначала новые",
               "old": "Сначала давние", "played": "Больше наиграно", "recent": "Недавно запускали"}


def sort_games(games, mode):
    """Игры в выбранном порядке (SORT_TITLES). «Сначала новые» — добавленные последними сверху: после
    синхронизации со Steam сразу видно, что добавилось."""
    indexed = list(enumerate(games))

    def by_name(pair):
        return core.natural_key(pair[1]["name"])

    if mode == "name_desc":
        indexed.sort(key=by_name, reverse=True)
    elif mode == "new":
        indexed.reverse()
    elif mode == "old":
        pass
    elif mode == "played":
        indexed.sort(key=lambda p: (-(p[1].get("playtime") or 0), by_name(p)))
    elif mode == "recent":
        indexed.sort(key=lambda p: (-(p[1].get("last_played") or 0), by_name(p)))
    else:
        indexed.sort(key=by_name)
    return [game for _, game in indexed]


def make_sort_box(parent, modes, setting, on_change):
    """Выбор порядка игр; выбор запоминается в настройке setting."""
    box = ComboBox(parent)
    box.addItems([SORT_TITLES[m] for m in modes])
    current = core.load_settings().get(setting, "name")
    box.setCurrentIndex(modes.index(current) if current in modes else 0)
    box.setToolTip("Порядок игр. «Сначала новые» — добавленные последними сверху, например после синхронизации")

    def changed(index):
        if 0 <= index < len(modes):
            core.save_settings(**{setting: modes[index]})
            on_change()

    box.currentIndexChanged.connect(changed)
    box.mode = lambda: modes[box.currentIndex()] if 0 <= box.currentIndex() < len(modes) else "name"
    return box


class MiniPlayerSpot:
    """Мини-плеер в правом верхнем углу вкладки, на линии её заголовка — как на рулетке. Лежит поверх
    раскладки; вкладка зовёт place() из resizeEvent и showEvent."""

    def __init__(self, page, title, margins=(36, 20, 36, 28)):
        self.page, self.title = page, title
        self.top, self.right = margins[1], margins[2]
        self.player = MiniPlayer(page.win, page)
        self.player.sizeChanged.connect(self.place)  # раскрылся — встаёт у правого края
        page.win.music.trackChanged.connect(lambda: QTimer.singleShot(0, self.place))

    def place(self):
        size = self.player.sizeHint()
        y = self.top + max(0, (self.title.sizeHint().height() - size.height()) // 2)
        self.player.setGeometry(self.page.width() - self.right - size.width(), y, size.width(), size.height())
        self.player.raise_()


class LibraryPage(QWidget):
    """Вкладка «Игры»: список игр — строками или плиткой с обложками (выбор запоминается). Поиск, правый
    клик (запуск, магазин, обложка, удаление), выделение нескольких игр и двойной клик — страница игры — в обоих видах."""

    VIEWS = ("list", "grid")
    SORTS = ("name", "name_desc", "new", "old")

    def __init__(self, window):
        super().__init__()
        self.setObjectName("libraryPage")
        self.win = window

        self.title = TitleLabel("Мои игры", self)
        self.count_label = CaptionLabel("", self)
        self.search = SearchLineEdit(self)
        self.search.setPlaceholderText("Поиск по названию")
        self.search.textChanged.connect(self.refresh)

        self.list = ListWidget(self)
        self.thumbs = CoverThumbs(CoverTileDelegate.COVER, self)
        self.grid = QListWidget(self)
        self.grid.setViewMode(QListView.IconMode)
        self.grid.setResizeMode(QListView.Adjust)  # плитки переносятся по ширине окна
        self.grid.setMovement(QListView.Static)
        self.grid.setUniformItemSizes(True)
        self.grid.setSpacing(4)
        self.grid.setFrameShape(QFrame.NoFrame)
        self.grid.setMouseTracking(True)  # подсветка плитки под мышью
        self.grid.viewport().setMouseTracking(True)
        self.grid.viewport().setAttribute(Qt.WA_Hover)
        self.grid.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.grid.verticalScrollBar().setSingleStep(30)
        self.grid.setItemDelegate(PortTileDelegate(self.thumbs, self.grid))  # как у портов: пройденная — с кубком
        self.grid.setStyleSheet("QListWidget {background: transparent; border: none; outline: none}")
        if SmoothScrollDelegate:
            self._grid_scroll = SmoothScrollDelegate(self.grid)  # полосы прокрутки как у остальных списков
        self.thumbs.updated = self.grid.viewport().update
        for view in (self.list, self.grid):
            view.setSelectionMode(QAbstractItemView.ExtendedSelection)
            view.setContextMenuPolicy(Qt.CustomContextMenu)
            view.customContextMenuRequested.connect(lambda pos, v=view: self.show_menu(v, pos))
            # Двойной щелчок — страница игры, как в коллекциях; запуск — с неё или из меню по правому клику
            view.itemDoubleClicked.connect(lambda item: self.open_page(self.game_of(item)))
            view.viewport().installEventFilter(self)  # клик мимо игр — снять выделение
        # Esc снимает выделение (а в строке поиска — сначала стирает поиск)
        escape = QShortcut(QKeySequence(Qt.Key_Escape), self)
        escape.setContext(Qt.WidgetWithChildrenShortcut)
        escape.activated.connect(self._on_escape)
        self.views = QStackedWidget(self)
        self.views.addWidget(self.list)
        self.views.addWidget(self.grid)

        # Вид — двумя кнопками справа от поиска
        self.list_button = TransparentToggleToolButton(FIF.MENU, self)
        self.list_button.setToolTip("Списком")
        self.list_button.clicked.connect(lambda: self.set_view("list"))
        self.grid_button = TransparentToggleToolButton(FIF.PHOTO, self)
        self.grid_button.setToolTip("Плиткой с обложками — сразу видно, у каких игр обложки нет или она не та. "
                                    "Правый клик по игре → своя обложка или обложка из SteamGridDB")
        self.grid_button.clicked.connect(lambda: self.set_view("grid"))
        self.sort_box = make_sort_box(self, self.SORTS, "library_sort", self.refresh)
        search_row = QHBoxLayout()
        search_row.setSpacing(6)
        search_row.addWidget(self.search, 1)
        search_row.addSpacing(6)
        search_row.addWidget(self.sort_box)
        search_row.addSpacing(6)
        search_row.addWidget(self.list_button)
        search_row.addWidget(self.grid_button)

        self.import_button = PrimaryPushButton("Импорт из Steam", self, FIF.DOWNLOAD)
        self.import_button.clicked.connect(self.import_from_steam)
        self.sync_button = PushButton("Синхронизировать", self, FIF.UPDATE)
        self.sync_button.setToolTip("Повторить импорт с прошлым выбором коллекций — без окна настроек")
        self.sync_button.clicked.connect(self.quick_sync)
        self.add_button = PushButton("Добавить", self, FIF.ADD)
        self.add_button.clicked.connect(lambda: self.add_games())
        self.delete_button = PushButton("Удалить выбранные", self, FIF.DELETE)
        self.delete_button.clicked.connect(self.delete_selected)
        self.clear_button = PushButton("Очистить список", self, FIF.BROOM)
        self.clear_button.clicked.connect(self.clear_library)

        # В узком окне (половина экрана) кнопки переносятся на вторую строку, а не сжимаются
        buttons_box = QWidget(self)
        buttons = CenteredFlowLayout(buttons_box, spacing=12, center=False)
        for button in (self.import_button, self.sync_button, self.add_button, self.delete_button,
                       self.clear_button):
            buttons.addWidget(button)
        self._quick = False
        self._had_token = False  # при последней загрузке был вход в магазин Steam (семейная группа проверялась)
        self.set_import_busy(False)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(36, 20, 36, 28)
        layout.setSpacing(12)
        layout.addWidget(self.title)
        layout.addWidget(self.count_label)
        layout.addLayout(search_row)
        layout.addWidget(self.views, 1)
        layout.addWidget(buttons_box)
        self.mini = MiniPlayerSpot(self, self.title)
        # Выделили игры — за списком их обложки под матовым стеклом
        self.backdrop = SelectionBackdrop(self)
        for view in (self.list, self.grid):
            view.itemSelectionChanged.connect(self._on_selection)

        self.win.libraryChanged.connect(self.refresh)
        self.win.covers.coverReady.connect(self.cover_changed)
        self.refresh()
        view = core.load_settings().get("library_view", "list")
        self.set_view(view if view in self.VIEWS else "list", save=False)

    def _on_selection(self):
        self.backdrop.set_names([item.data(Qt.UserRole) for item in self.current_view().selectedItems()])

    def set_view(self, view, save=True):
        self.views.setCurrentWidget(self.grid if view == "grid" else self.list)
        self.list_button.setChecked(view == "list")
        self.grid_button.setChecked(view == "grid")
        self._on_selection()
        if save:
            core.save_settings(library_view=view)
            core.log.info("Вкладка «Игры Steam»: вид — %s", "плиткой" if view == "grid" else "списком")

    def current_view(self):
        return self.views.currentWidget()

    # --- Выделение ---
    def clear_selection(self):
        for view in (self.list, self.grid):
            view.clearSelection()

    def _on_escape(self):
        if self.search.hasFocus() and self.search.text():
            self.search.clear()
            return
        self.clear_selection()
        self.current_view().setFocus()

    def eventFilter(self, obj, event):
        # Клик левой кнопкой по пустому месту списка или плитки (без Ctrl и Shift) — выделение снимается
        if (event.type() == QEvent.MouseButtonPress and event.button() == Qt.LeftButton
                and not event.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier)):
            view = self.list if obj is self.list.viewport() else self.grid if obj is self.grid.viewport() else None
            if view is not None and view.itemAt(event.position().toPoint()) is None:
                view.clearSelection()
        return super().eventFilter(obj, event)

    def mousePressEvent(self, event):
        # Клик по самой вкладке — мимо списка, кнопок и поиска
        if event.button() == Qt.LeftButton:
            self.clear_selection()
        super().mousePressEvent(event)

    def reveal(self, game):
        """Вернулись с карточки игры — игра выделена и видна в списке, откуда её открыли."""
        view = self.current_view()
        for row in range(view.count()):
            item = view.item(row)
            if item.data(Qt.UserRole) == game["name"]:
                view.clearSelection()
                item.setSelected(True)
                view.setCurrentItem(item)
                view.scrollToItem(item, QAbstractItemView.PositionAtCenter)
                break
        view.setFocus()

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self.mini.place)
        ratio = self.devicePixelRatioF()
        if ratio != self.thumbs.ratio:  # окно перенесли на экран с другим масштабом — обложки резче
            self.thumbs.ratio = ratio
            self.thumbs.clear()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.mini.place()

    def game_of(self, item):
        return self.win.library.find(item.data(Qt.UserRole) or item.text()) if item else None

    def show_menu(self, view, pos):
        item = view.itemAt(pos)
        game = self.game_of(item)
        if not game:
            return
        if not item.isSelected():
            view.clearSelection()
            item.setSelected(True)

        menu = RoundMenu(parent=self)
        appid = game.get("appid")
        if appid:
            installed = core.is_installed(appid)
            launch = Action(FIF.PLAY if installed else FIF.DOWNLOAD, "Играть" if installed else "Установить", menu)
            launch.triggered.connect(lambda: self.win.launch_game(game))
            owned = self.win.owns(appid)
            store = Action(FIF.HEART if owned else FIF.SHOPPING_CART,
                           OWNED_STORE_TEXT if owned else "Открыть в магазине Steam", menu)
            store.setToolTip(OWNED_STORE_TIP if owned else "")
            store.triggered.connect(lambda: self.win.open_in_steam(f"steam://store/{appid}", game, "store"))
            menu.addActions([store] if game.get("completed_at") else [launch, store])  # пройденную — не запускаем
        else:
            link = Action(FIF.SEARCH, "Найти в Steam", menu)
            link.setToolTip("Добавлена вручную, без связи со Steam: найдите её в магазине, и появятся описание, "
                            "трейлеры и установка")
            link.triggered.connect(lambda: self.link_game(game))
            menu.addAction(link)

        show = Action(FIF.GAME, "Открыть страницу игры", menu)
        show.triggered.connect(lambda: self.open_page(game))
        menu.addAction(show)
        if game.get("completed_at"):
            replay = Action(FIF.SYNC, "Вернуть в игру", menu)
            replay.setToolTip(completed_text(game)[:1].upper() + completed_text(game)[1:])
            replay.triggered.connect(lambda: self.win.home_page.unmark_completed(game))
            menu.addAction(replay)
        else:
            complete = Action(trophy_icon(), "Отметить пройденной", menu)
            complete.triggered.connect(lambda: self.win.home_page.mark_completed(game))
            menu.addAction(complete)
        menu.addSeparator()
        own_cover = Action(FIF.PHOTO, "Своя обложка…", menu)
        own_cover.triggered.connect(lambda: self.choose_cover(game))
        menu.addAction(own_cover)
        if core.griddb_key():
            grid_cover = Action(FIF.DOWNLOAD, "Обложка из SteamGridDB", menu)
            grid_cover.setToolTip("Обложка из SteamGridDB — например, если Steam собрал её из горизонтальной шапки. "
                                  "Варианты листаются стрелками, «Отмена» вернёт прежнюю")
            grid_cover.triggered.connect(lambda: self.cover_from_griddb(game))
            menu.addAction(grid_cover)
        menu.addSeparator()
        add_collection_menu(self.win, menu, [self.game_of(i) for i in view.selectedItems()])
        menu.addSeparator()
        count = len(view.selectedItems())
        delete = Action(FIF.DELETE, "Удалить из списка" if count == 1 else f"Удалить выбранные ({count})", menu)
        delete.triggered.connect(self.delete_selected)
        menu.addAction(delete)
        menu.exec(view.viewport().mapToGlobal(pos))

    def open_page(self, game):
        if not game:
            return
        self.win.game_origin = None  # «назад» со страницы — на «Игры Steam», как обычно
        self.win.switchTo(self.win.home_page)
        self.win.home_page.open_game(game)

    # --- Обложки ---
    def cover_changed(self, name):
        """Обложка игры появилась или сменилась — перерисовать её на плитке, на барабане, у портов и дисковых игр."""
        self.thumbs.forget(name)
        self.grid.viewport().update()
        self.backdrop.refresh(name)
        self.win.home_page.reel.refresh_cover(name)
        for page in list(getattr(self.win, "own_pages", lambda: [])()) + [getattr(self.win, "collections_page", None)]:
            if page is not None:  # «Своя обложка» и SteamGridDB для них — те же, что у игр Steam
                page.cover_changed(name)

    def choose_cover(self, game):
        path, _ = QFileDialog.getOpenFileName(self, f"Обложка для «{game['name']}»", "",
                                              "Изображения (*.png *.jpg *.jpeg *.webp)")
        if not path:
            return
        try:
            with open(path, "rb") as f:
                core.save_cover_bytes(game["name"], f.read())
            core.mark_custom_cover(game["name"])  # выбранную вручную программа не заменит
        except OSError as e:
            notify("error", self.win, "Не удалось сохранить обложку", str(e))
            return
        core.log.info("Своя обложка для «%s»", game["name"])
        self.cover_changed(game["name"])
        notify("success", self.win, "Обложка сохранена", f"«{game['name']}»")

    def cover_from_griddb(self, game):
        """Окно с вариантами обложки из SteamGridDB: стрелки и «N / M», как у фона и логотипа в шапке страницы
        игры. Порты, дисковые игры, эмуляторы, XBOX и коллекции открывают это же окно."""
        if not game:
            return
        name = game["name"]
        dialog = GriddbCoverDialog(self.win, game)
        dialog.changed.connect(self.cover_changed)
        core.log.info("Открыто окно «Обложка из SteamGridDB» для «%s»", name)
        accepted = dialog.exec()
        touched, index, count = dialog.touched, dialog.index, dialog.count
        dialog.deleteLater()
        if accepted and touched:
            notify("success", self.win, "Обложка заменена",
                   f"«{name}» — из SteamGridDB, вариант {index + 1} из {count}.", 4000)

    def _on_griddb_cover(self, name, result):
        if not result:
            notify("info", self.win, "В SteamGridDB обложки нет",
                   f"«{name}»: вертикальной обложки там пока не выложили. Можно поставить свою.", 6000)
            return
        self.cover_changed(name)
        more = (" Не та — выберите «Обложка из SteamGridDB» ещё раз, будет следующая." if result["count"] > 1
                else " Других вариантов там нет.")
        notify("success", self.win, "Обложка заменена",
               f"«{name}» — из SteamGridDB, вариант {result['index'] + 1} из {result['count']}.{more}", 5000)

    def refresh(self):
        query = self.search.text().casefold().strip()
        self.list.clear()
        self.grid.clear()
        tile = CoverTileDelegate.COVER
        for game in sort_games(self.win.library.games, self.sort_box.mode()):
            if query and query not in game["name"].casefold():
                continue
            completed = bool(game.get("completed_at"))
            for view in (self.list, self.grid):
                text = game["name"] + (f" — {completed_text(game)}" if completed else "")
                item = QListWidgetItem(text if view is self.list else "")
                item.setData(Qt.UserRole, game["name"])
                item.setData(PortTileDelegate.COMPLETED_ROLE, completed)
                if view is self.list and completed:
                    item.setIcon(trophy_icon())
                if view is self.grid:
                    item.setToolTip(text)
                    item.setSizeHint(QSize(tile.width() + 2 * CoverTileDelegate.PAD,
                                           tile.height() + CoverTileDelegate.TEXT_H + 2 * CoverTileDelegate.PAD))
                view.addItem(item)
        text = f"Всего игр: {len(self.win.library.games)}"
        done = sum(bool(game.get("completed_at")) for game in self.win.library.games)
        if done:
            text += f" · пройдено: {done}"
        unlinked = sum(not game.get("appid") for game in self.win.library.games)
        if unlinked:
            text += f" · без связи со Steam: {unlinked} — правый клик по игре → «Найти в Steam»"
        self.count_label.setText(text)

    def add_games(self, term="", synced=False):
        dialog = AddGameDialog(self.win, term=term, synced=synced)
        core.log.info("Открыто окно «Добавить игру»")
        accepted = dialog.exec()
        choice, plain, bulk = dialog.choice, dialog.plain_name, dialog.bulk
        want_owned, term = dialog.want_owned, dialog.search.text().strip()
        dialog.deleteLater()
        if not accepted:
            return
        if want_owned:
            self._sync_owned(lambda: self.add_games(term, synced=True))
        elif bulk:
            self.add_list()
        elif choice:
            self._add_found(choice)
        elif plain:
            if self.win.library.add(plain) != "added":
                notify("info", self.win, "Игра уже в списке", f"«{plain}»")
                return
            if self.win.save_library():
                core.log.info("Добавлена игра без Steam: «%s»", plain)
                self.win.libraryChanged.emit()
                notify("success", self.win, "Игра добавлена", f"«{plain}» — без связи со Steam.")

    def _add_found(self, choice):
        """Игра из поиска Steam — с номером в Steam: у неё сразу будут описание, трейлеры и установка."""
        name, appid = choice["name"], choice["appid"]
        twin = next((g for g in self.win.library.games if g.get("appid") == appid), None)
        if twin:
            notify("info", self.win, "Игра уже в списке", f"«{twin['name']}»")
            return
        result = self.win.library.add(name, appid)
        if not result:
            notify("info", self.win, "Игра с таким названием уже в списке", f"«{name}»")
            return
        if not self.win.save_library():
            return
        core.log.info("%s игра из поиска Steam: «%s» (%s)", "Добавлена" if result == "added" else "Связана",
                      name, appid)
        self.win.covers.forget(name)
        self.win.libraryChanged.emit()
        notify("success", self.win, "Игра добавлена" if result == "added" else "Игра связана со Steam",
               f"«{name}»: описание, трейлеры и обложка — из Steam.")

    def add_list(self):
        """Несколько игр списком — только названия, без поиска в Steam."""
        dialog = AddGamesDialog(self.win)
        if not dialog.exec():
            return
        added = [core.clean_name(n) for n in dialog.names() if self.win.library.add(n) == "added"]
        if not added:
            notify("info", self.win, "Нечего добавлять", "Поле пустое или игры уже в списке.")
            return
        if self.win.save_library():
            self.win.libraryChanged.emit()
            notify("success", self.win, f"Добавлено игр: {len(added)}",
                   ", ".join(added[:5]) + ("…" if len(added) > 5 else ""))

    def _sync_owned(self, then):
        """Вход в магазин Steam (если нужен) и список того, что есть на аккаунте, — потом then(), здесь же."""
        self.win.switchTo(self)
        self.win.music_page.sync_steam(after=then, back_text="К играм", return_page=self)

    def offer_owned_games(self):
        """После входа в магазин без ключа: игры с аккаунта, которых ещё нет в списке, — предлагаем добавить.
        Без ключа коллекций Steam не видно, поэтому выбор простой: все игры аккаунта или ни одной."""
        owned = core.owned_apps()
        if not owned:
            return  # вход не прошёл или его отменили — об этом уже сказано
        listed = {g.get("appid") for g in self.win.library.games}
        new = [appid for appid in owned if appid not in listed]
        if not new:
            notify("success", self.win, "Вход в магазин Steam выполнен",
                   "Все игры с вашего аккаунта уже в списке. В «Добавить» у найденных игр видно, какие уже ваши.", 6000)
            return
        worker = Worker(core.owned_games, new, parent=self)
        worker.finished.connect(self._on_owned_games)
        worker.failed.connect(lambda message: notify("warning", self.win, "Не удалось узнать игры аккаунта",
                                                     "Магазин Steam не ответил. Игры можно добавить через «Добавить»."))
        worker.start()

    def _on_owned_games(self, games):
        listed = {g.get("appid") for g in self.win.library.games}
        games = [g for g in games if g["appid"] not in listed]
        if not games:
            notify("success", self.win, "Вход в магазин Steam выполнен",
                   "Новых игр на аккаунте нет — только дополнения, саундтреки или то, что уже в списке.", 6000)
            return
        names = ", ".join(f"«{g['name']}»" for g in games[:5]) + (f" и ещё {len(games) - 5}" if len(games) > 5 else "")
        if not confirm(self.win, "Добавить игры с аккаунта?",
                       f"На вашем аккаунте Steam есть игры, которых нет в списке: {len(games)} — {names}.\n\n"
                       "Добавить их? У каждой будут описание, трейлеры, обложка и установка через Steam. "
                       "Коллекций Steam без ключа не видно — лишнее потом можно убрать из списка.", "Добавить"):
            return
        added = sum(self.win.library.add(g["name"], g["appid"]) == "added" for g in games)
        if not self.win.save_library():
            return
        core.log.info("Игры с аккаунта без ключа: добавлено %d из %d", added, len(games))
        self.win.libraryChanged.emit()
        notify("success", self.win, f"Добавлено игр: {added}", "С вашего аккаунта Steam.", 6000)

    def link_game(self, game, term="", synced=False):
        """«Найти в Steam» для игры, добавленной вручную: найденный номер в Steam привязывается к ней."""
        dialog = AddGameDialog(self.win, game, term=term, synced=synced)
        core.log.info("Открыто окно «Найти в Steam» для «%s»", game["name"])
        accepted = dialog.exec()
        choice, want_owned, term = dialog.choice, dialog.want_owned, dialog.search.text().strip()
        dialog.deleteLater()
        if accepted and want_owned and game in self.win.library.games:
            self._sync_owned(lambda: self.link_game(game, term, synced=True))
            return
        if not accepted or not choice or game not in self.win.library.games:
            return
        twin = next((g for g in self.win.library.games if g.get("appid") == choice["appid"] and g is not game), None)
        if twin:
            notify("warning", self.win, "Эта игра уже в списке",
                   f"С этой страницей Steam уже связана «{twin['name']}».", 6000)
            return
        game["appid"] = choice["appid"]
        if not self.win.save_library():
            game["appid"] = None
            return
        core.log.info("«%s» связана со Steam: «%s» (%s)", game["name"], choice["name"], choice["appid"])
        self.win.covers.forget(game["name"])  # с номером в Steam обложка может найтись
        self.win.libraryChanged.emit()
        game_page = self.win.home_page.game_page
        if game_page.game is game:
            game_page.show_game(game)  # карточка открыта — сразу с описанием и трейлерами
        notify("success", self.win, "Игра связана со Steam",
               f"«{game['name']}» → «{choice['name']}». Теперь у неё есть описание, трейлеры и установка через Steam.",
               7000)

    def delete_selected(self):
        names = [item.data(Qt.UserRole) or item.text() for item in self.current_view().selectedItems()]
        if not names:
            notify("info", self.win, "Ничего не выбрано", "Выделите игры в списке (Ctrl или Shift — несколько).")
            return
        if not confirm(self.win, "Удалить игры?", f"Убрать из списка игр: {len(names)}?", "Удалить"):
            return
        for name in names:
            game = self.win.library.find(name)
            if game:
                self.win.library.remove(game)
        if self.win.save_library():
            self.win.libraryChanged.emit()
            notify("success", self.win, f"Удалено игр: {len(names)}")

    def clear_library(self):
        count = len(self.win.library.games)
        if not count:
            notify("info", self.win, "Список и так пуст")
            return
        dialog = ClearDialog(self.win, count)
        if not dialog.exec():
            return
        self.win.covers.clear()
        self.win.library.clear()
        if not self.win.save_library():
            return
        text = f"Удалено игр: {count}."
        if dialog.covers.isChecked():
            try:
                text += f" Удалено обложек: {core.clear_covers()}."
            except OSError as e:
                notify("error", self.win, "Не все обложки удалось удалить", str(e))
            self.win.home_page.reel.clear_cache()
            self.thumbs.clear()
        self.win.libraryChanged.emit()
        notify("success", self.win, "Список очищен", text + " Можно импортировать заново.", duration=6000)

    def import_from_steam(self):
        self._load_library(quick=False)

    def quick_sync(self):
        self._load_library(quick=True)

    def _load_library(self, quick):
        settings = core.load_settings()
        api_key, steam_id = settings["steam_api_key"], settings["steam_id"]
        if not api_key or not steam_id:
            self.win.run_steam_setup()  # ключа нет — сначала подключаем Steam, импорт мастер запустит сам
            return
        self._quick = quick
        self.set_import_busy(True)
        self._progress_dialog = ImportProgressDialog(
            self.win, "Синхронизация со Steam" if quick else "Загружаю библиотеку Steam")
        self._progress_dialog.show()
        if not QWebEngineView:
            self._start_load(api_key, steam_id, None)
            return
        # Семейную группу Steam показывает только тому, кто вошёл в магазин: спрашиваем её во встроенном браузере
        self._progress_dialog.set_progress("Проверяю семейную группу Steam…", 2)
        reader = SteamWebToken(self)
        reader.finished.connect(lambda family: self._start_load(api_key, steam_id, family))
        reader.failed.connect(lambda message: (core.log.warning("Семейная группа Steam не проверена: %s", message),
                                               self._start_load(api_key, steam_id, None)))
        reader.start()

    def _start_load(self, api_key, steam_id, token):
        self._had_token = bool(token)
        core.log.info("Загрузка библиотеки Steam: %s", "вход в магазин есть — проверяю семейную группу" if token
                      else "входа в магазин нет — семейная группа не проверяется")
        relay = ProgressRelay(self)
        relay.progress.connect(self._on_progress)
        worker = Worker(core.load_steam_library, api_key, steam_id, relay.report, token, parent=self)
        worker.finished.connect(self.on_library_loaded)
        worker.failed.connect(self.on_import_failed)
        worker.finished.connect(relay.deleteLater)
        worker.failed.connect(relay.deleteLater)
        worker.start()

    def _on_progress(self, text, percent):
        try:
            self._progress_dialog.set_progress(text, percent)
        except RuntimeError:
            pass  # окно уже удалено

    def _close_progress(self):
        try:
            self._progress_dialog.close_now()
        except RuntimeError:
            pass

    def set_import_busy(self, busy):
        self.import_button.setEnabled(not busy)
        self.import_button.setText("Загружаю библиотеку…" if busy else "Импорт из Steam")
        self.sync_button.setEnabled(not busy and core.load_settings()["import_done"])

    def on_library_loaded(self, library):
        self.set_import_busy(False)
        self._close_progress()
        if not library["games"]:
            notify("warning", self.win, "Steam не вернул ни одной игры",
                   "Проверьте SteamID64 и что «Игровая информация» в приватности профиля открыта.", duration=8000)
            return
        if library["collections_error"]:
            notify("warning", self.win, "Не удалось прочитать коллекции Steam",
                   library["collections_error"], duration=6000)

        library["store_login"] = self._had_token
        settings = core.load_settings()
        if self._quick:
            choice = {key: settings[key] for key in IMPORT_KEYS}
            # Без входа в магазин семейную группу не проверить — игры не с вашего аккаунта из списка не убираем
            self.apply_import(library, choice, keep_unverified=not library["family_checked"])
            return
        listed = {game["appid"] for game in self.win.library.games if game.get("appid")}
        dialog = ImportDialog(self.win, library, settings, listed)
        core.log.info("Открыто окно «Импорт из Steam»")
        accepted = dialog.exec()
        choice, want_login = dialog.selection(), dialog.want_login
        dialog.deleteLater()
        if want_login:
            core.save_settings(**choice)  # окно откроется заново с тем же выбором
            if library["store_login"]:
                core.log.info("Импорт: вход в магазин есть, а Steam не ответил про семейную группу — пробую ещё раз")
                self._load_library(False)
            else:
                core.log.info("Импорт: вход в магазин Steam, чтобы проверить семейную группу")
                self.win.music_page.sync_steam(after=self._after_import_login, back_text="К импорту",
                                               return_page=self, ask=False,
                                               done_text="Проверяю покупки и семейную группу Steam — это до "
                                                         "минуты. Окно импорта появится само.")
            return
        core.log.info("Окно «Импорт из Steam» закрыто: %s", "импорт" if accepted else "отмена")
        if not accepted:
            return
        core.save_settings(import_done=True, **choice)
        self.set_import_busy(False)
        self.apply_import(library, choice)

    def _after_import_login(self):
        """Вернулись из входа в магазин Steam (вошли или нет) — окно импорта открывается снова, само."""
        core.log.info("Импорт: после входа в магазин Steam открываю окно импорта заново")
        self.win.switchTo(self)
        self._load_library(False)

    def apply_import(self, library, choice, keep_unverified=False):
        """keep_unverified — не убирать по «Заменить мой список» игры не с вашего аккаунта: семейную группу
        не проверили, и неизвестно, доступны ли они ещё (так бывает при быстрой синхронизации без входа)."""
        selected, missing = core.select_games(library, choice)
        if choice["import_include"] and len(missing) == len(choice["import_include"]):
            # Ни одной выбранной коллекции больше нет — не импортируем всю библиотеку по ошибке
            notify("warning", self.win, "Выбранные коллекции не найдены",
                   "Возможно, их переименовали или удалили в Steam. Откройте «Импорт из Steam» и выберите заново.",
                   duration=8000)
            return

        added = 0
        for game in selected:
            added += self.win.library.add(game["name"], game["appid"]) == "added"

        removed = kept = kept_done = 0
        if choice["import_replace"]:
            keep = {game["appid"] for game in selected}
            own = {game["appid"] for game in library["games"] if not game["family"]}
            for game in list(self.win.library.games):
                appid = game.get("appid")
                if not appid or appid in keep:  # без appid — добавлены вручную
                    continue
                if game.get("completed_at"):  # пройденную часто прячут в Steam — отметку и игру не теряем
                    kept_done += 1
                    continue
                if keep_unverified and appid not in own:
                    kept += 1
                    continue
                self.win.library.remove(game)
                removed += 1

        if not self.win.save_library():
            return
        core.log.info("%s: выбор %s, подходит %d, добавлено %d, убрано %d, не убрано без проверки семьи %d, "
                      "не убрано пройденных %d", "Синхронизация" if self._quick else "Импорт", choice, len(selected),
                      added, removed, kept, kept_done)
        self.win.libraryChanged.emit()
        text = f"Подходит под выбор: {len(selected)}. Добавлено новых: {added}."
        if removed:
            text += f" Убрано из списка: {removed}."
        if kept:
            text += (f" Не убрано игр не с вашего аккаунта: {kept} — семейная группа не проверена "
                     "(нет входа в магазин Steam).")
        if missing:
            text += f" Не найдено коллекций из прошлого выбора: {len(missing)}."
        title = "Синхронизация завершена" if self._quick else "Импорт завершён"
        home = self.win.home_page
        if added >= LOADING_THRESHOLD and home.stack.currentWidget() is home.loading_view:
            # Идёт загрузка обложек: итог — на её экране, уведомление закрыло бы надписи
            home.set_loading_note(f"{title}. {text}")
            self.win.switchTo(home)
            return
        notify("success", self.win, title, text, duration=7000)

    def on_import_failed(self, message):
        self.set_import_busy(False)
        self._close_progress()
        notify("error", self.win, "Не удалось получить библиотеку Steam",
               message + "\nПодробности — на вкладке «Логи».", duration=8000)


# Имена из других частей ui: их подставляет ui/__init__.py, когда загружены все части (части
# ссылаются друг на друга). Импорт ниже — только для подсказок редактора
if TYPE_CHECKING:
    from .common import confirm, notify
    from .player import MiniPlayer
    from .dialogs import (
        AddGameDialog, AddGamesDialog, ClearDialog, IMPORT_KEYS, ImportDialog, ImportProgressDialog, ProgressRelay
    )
    from .game_widgets import CenteredFlowLayout, OWNED_STORE_TEXT, OWNED_STORE_TIP, WHITE
    from .backdrops import SelectionBackdrop
    from .steam_web import SteamWebToken
    from .port_widgets import PortTileDelegate, completed_text, trophy_icon
    from .suggestions import GriddbCoverDialog
    from .collections_page import add_collection_menu
