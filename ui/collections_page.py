"""Коллекции.

Часть пакета ui (раньше — один файл MySteamRandomApp.py)."""

from typing import TYPE_CHECKING
import math
import random
from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import (
    QColor, QFont, QFontMetrics, QKeySequence, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QShortcut
)
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QListView, QListWidget, QListWidgetItem, QStyle, QStyledItemDelegate,
    QStackedWidget, QVBoxLayout, QWidget
)
from qfluentwidgets import (
    Action, CaptionLabel, FluentIcon as FIF, LineEdit, MessageBoxBase, PrimaryPushButton, PushButton, RoundMenu,
    SubtitleLabel, TitleLabel, TransparentPushButton, isDarkTheme, themeColor
)
import core

from ._base import SmoothScrollDelegate, Worker
from .player import fluent_icon
from .library import CoverTileDelegate

# --- Коллекции ------------------------------------------------------------------
COLLECTION_ICON = fluent_icon("ALBUM", FIF.FOLDER)
GAME_KIND_NAMES = {"steam": "Игра Steam", "port": "Порт", "disc": "Дисковая игра", "emu": "Игра для эмулятора",
                   "xbox": "Игра XBOX"}


def game_word(n):
    """«1 игра», «3 игры», «12 игр»."""
    if n % 10 == 1 and n % 100 != 11:
        word = "игра"
    elif 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        word = "игры"
    else:
        word = "игр"
    return f"{n} {word}"


def game_kind(game):
    if not core.is_port(game):
        return "steam"
    kind = game.get("kind")
    return kind if kind in core.OWN_KINDS else "port"


def add_collection_menu(win, menu, games):
    """«Добавить в коллекцию» в меню игры на любой вкладке. Коллекций нет — сразу окно с названием новой;
    есть — подменю со списком (где игры уже есть — галочка, выбрать — убрать оттуда) и «Новая коллекция…»."""
    games = [g for g in games if g]
    page = getattr(win, "collections_page", None)
    if not games or page is None:
        return
    refs = [core.collection_ref(g) for g in games]
    collections = win.collections.collections
    if not collections:
        action = Action(COLLECTION_ICON, "Добавить в коллекцию…", menu)
        action.setToolTip("Коллекций пока нет — назовите первую, и " + ("игра попадёт" if len(games) == 1
                                                                        else "игры попадут") + " в неё")
        action.triggered.connect(lambda: page.new_collection(games))
        menu.addAction(action)
        return
    sub = RoundMenu("Добавить в коллекцию", menu)
    if hasattr(sub, "setIcon"):
        sub.setIcon(COLLECTION_ICON)
    for collection in collections:
        inside = all(win.collections.has(collection, ref) for ref in refs)
        action = Action(FIF.ACCEPT if inside else COLLECTION_ICON, collection["name"], sub)
        action.setToolTip("Уже в этой коллекции — выберите, чтобы убрать оттуда" if inside else
                          f"В коллекции: {game_word(len(win.collection_games(collection)))}")
        action.triggered.connect(lambda _=False, c=collection, i=inside: page.toggle_games(c, games, remove=i))
        sub.addAction(action)
    sub.addSeparator()
    new = Action(FIF.ADD, "Новая коллекция…", sub)
    new.triggered.connect(lambda: page.new_collection(games))
    sub.addAction(new)
    menu.addMenu(sub)


class CollectionNameDialog(MessageBoxBase):
    """Название новой коллекции или новое название для старой."""

    def __init__(self, parent, title, name="", skip=None):
        super().__init__(parent)
        self.win, self.skip = parent, skip
        self.viewLayout.addWidget(SubtitleLabel(title, self))
        self.edit = LineEdit(self)
        self.edit.setText(name)
        self.edit.setPlaceholderText("Например: «На выходные», «Хорроры», «С друзьями»")
        self.edit.setMaxLength(core.COLLECTION_NAME_MAX)
        self.viewLayout.addWidget(self.edit)
        self.error = CaptionLabel("", self)
        self.error.setTextColor(*WARNING_TEXT)
        self.error.hide()
        self.viewLayout.addWidget(self.error)
        self.yesButton.setText("Сохранить")
        self.cancelButton.setText("Отмена")
        self.widget.setMinimumWidth(440)
        QTimer.singleShot(0, self.edit.setFocus)

    def name(self):
        return core.title_name(self.edit.text())

    def validate(self):
        name = self.name()
        message = ("Введите название коллекции." if not name else
                   "Коллекция с таким названием уже есть." if self.win.collections.name_taken(name, self.skip) else "")
        self.error.setText(message)
        self.error.setVisible(bool(message))
        return not message


class CollectionTileDelegate(QStyledItemDelegate):
    """Плитка коллекции — размером с обложку игры, вид на выбор («Вид плиток» на вкладке):

    - «Стекло» — коллаж из обложек её игр под матовым стеклом с бликом, название по центру на стеклянной плашке;
    - «Коробка от диска» — пластиковая коробка с корешком: на лицевой стороне обложки игр, на корешке и на
      ленте снизу — название.

    Под плиткой — сколько в ней игр."""

    COVER, PAD, TEXT_H = CoverTileDelegate.COVER, CoverTileDelegate.PAD, CoverTileDelegate.TEXT_H
    SPINE = 16  # ширина корешка коробки

    def __init__(self, page, parent=None):
        super().__init__(parent)
        self.page = page

    def sizeHint(self, option, index):
        return QSize(self.COVER.width() + 2 * self.PAD, self.COVER.height() + self.TEXT_H + 2 * self.PAD)

    def paint(self, painter, option, index):
        collection = self.page.win.collections.find(index.data(Qt.UserRole))
        if collection is None:
            return
        dark = isDarkTheme()
        selected = bool(option.state & QStyle.State_Selected)
        hover = bool(option.state & QStyle.State_MouseOver)
        rect = QRectF(option.rect)
        games = self.page.win.collection_games(collection)
        tile = QRectF(rect.x() + (rect.width() - self.COVER.width()) / 2, rect.y() + self.PAD,
                      self.COVER.width(), self.COVER.height())
        painter.save()
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
        style = self.page.tile_style()
        if style == "case":
            self._paint_case(painter, option, collection, games, tile, dark, selected, hover)
        else:
            self._paint_collage(painter, option, collection, tile, dark, selected, hover)
        # Под плиткой — только сколько игр
        text_rect = QRectF(rect.x() + 4, tile.bottom() + 6, rect.width() - 8, self.TEXT_H - 6)
        painter.setFont(option.font)
        painter.setPen(QColor(255, 255, 255, 190) if dark else QColor(0, 0, 0, 170))
        painter.drawText(text_rect, Qt.AlignHCenter | Qt.AlignTop, game_word(len(games)) if games else "Пока пусто")
        painter.restore()

    @staticmethod
    def _border(dark):
        return QColor(255, 255, 255, 46) if dark else QColor(0, 0, 0, 30)

    def _hover_back(self, painter, tile, dark, selected, hover):
        if selected or hover:
            painter.setPen(Qt.NoPen)
            alpha = (22 if selected else 12) if dark else (14 if selected else 8)
            painter.setBrush(QColor(255, 255, 255, alpha) if dark else QColor(0, 0, 0, alpha))
            painter.drawRoundedRect(tile.adjusted(-6, -6, 6, 6), 12, 12)

    def _name_plate(self, painter, option, name, area, dark, lines=4):
        """Название по центру area — на стеклянной плашке, до lines строк."""
        font = QFont(option.font)
        font.setPixelSize(15)
        font.setBold(True)
        painter.setFont(font)
        flags = Qt.AlignCenter | Qt.TextWordWrap
        used = painter.boundingRect(QRectF(0, 0, area.width() - 32, 1000), flags, name)
        height = min(used.height(), QFontMetrics(font).lineSpacing() * lines)
        band = QRectF(area.x() + 8, area.center().y() - height / 2 - 10, area.width() - 16, height + 20)
        painter.setPen(QPen(QColor(255, 255, 255, 50) if dark else QColor(0, 0, 0, 25), 1))
        painter.setBrush(QColor(22, 22, 26, 165) if dark else QColor(255, 255, 255, 190))
        painter.drawRoundedRect(band, 8, 8)
        painter.setPen(WHITE if dark else QColor(0, 0, 0, 225))
        painter.drawText(band.adjusted(8, 10, -8, -10), flags, name)

    def _paint_collage(self, painter, option, collection, tile, dark, selected, hover):
        """«Стекло»: коллаж из обложек под матовым стеклом с бликом сверху, название по центру."""
        self._hover_back(painter, tile, dark, selected, hover)
        cover = QRectF(tile)
        radius = 12
        path = QPainterPath()
        path.addRoundedRect(cover, radius, radius)
        painter.save()
        painter.setClipPath(path)
        pixmap = self.page.tile_pixmap(collection["id"])
        if pixmap is not None:
            painter.drawPixmap(cover, pixmap, QRectF(pixmap.rect()))
        else:  # обложек пока нет — стекло цвета темы
            gradient = QLinearGradient(cover.topLeft(), cover.bottomRight())
            accent = QColor(themeColor())
            accent.setAlpha(90)
            gradient.setColorAt(0, accent)
            gradient.setColorAt(1, QColor(255, 255, 255, 20) if dark else QColor(0, 0, 0, 12))
            painter.fillRect(cover, gradient)
        painter.fillRect(cover, QColor(16, 16, 20, 70) if dark else QColor(255, 255, 255, 60))  # матовое стекло
        shine = QLinearGradient(cover.topLeft(), cover.center())  # блик сверху, как на стекле
        shine.setColorAt(0, QColor(255, 255, 255, 46))
        shine.setColorAt(1, QColor(255, 255, 255, 0))
        painter.fillRect(cover, shine)
        self._name_plate(painter, option, collection["name"], cover, dark)
        painter.restore()
        painter.setBrush(Qt.NoBrush)
        if selected:
            painter.setPen(QPen(themeColor(), 3))
            painter.drawRoundedRect(cover.adjusted(-1.5, -1.5, 1.5, 1.5), radius + 1, radius + 1)
        else:
            painter.setPen(QPen(self._border(dark), 1))
            painter.drawPath(path)

    def _paint_case(self, painter, option, collection, games, tile, dark, selected, hover):
        """«Коробка от диска»: тёмный пластик, корешок слева с названием, на лицевой стороне — до четырёх обложек
        за прозрачной плёнкой, снизу — лента с названием."""
        self._hover_back(painter, tile, dark, selected, hover)
        box = tile.adjusted(4, 2, -4, -2)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, 80))
        painter.drawRoundedRect(box.translated(2, 4), 6, 6)  # тень
        plastic = QLinearGradient(box.topLeft(), box.topRight())
        plastic.setColorAt(0, QColor(28, 28, 32))
        plastic.setColorAt(1, QColor(46, 46, 52))
        painter.setPen(QPen(themeColor() if selected else QColor(255, 255, 255, 40), 3 if selected else 1))
        painter.setBrush(plastic)
        painter.drawRoundedRect(box, 6, 6)

        # Корешок: рёбра и название сверху вниз
        spine = QRectF(box.x(), box.y(), self.SPINE, box.height())
        painter.setPen(QPen(QColor(255, 255, 255, 30), 1))
        for x in (spine.right() - 3, spine.right()):
            painter.drawLine(QPointF(x, box.y() + 6), QPointF(x, box.bottom() - 6))
        painter.save()
        painter.translate(spine.center())
        painter.rotate(90)
        spine_font = QFont(option.font)
        spine_font.setPixelSize(10)
        spine_font.setBold(True)
        painter.setFont(spine_font)
        painter.setPen(QColor(255, 255, 255, 200))
        length = spine.height() - 20
        spine_text = QFontMetrics(spine_font).elidedText(collection["name"], Qt.ElideRight, round(length))
        painter.drawText(QRectF(-length / 2, -spine.width() / 2, length, spine.width()), Qt.AlignCenter, spine_text)
        painter.restore()

        # Лицевая сторона — обложки игр (одна целиком, две-три рядом, четыре — 2×2)
        front = QRectF(spine.right() + 3, box.y() + 5, box.right() - spine.right() - 8, box.height() - 10)
        path = QPainterPath()
        path.addRoundedRect(front, 3, 3)
        painter.save()
        painter.setClipPath(path)
        names = [g["name"] for g in games[:4]]
        if names:
            rows = 2 if len(names) == 4 else 1
            per_row = math.ceil(len(names) / rows)
            for i, name in enumerate(names):
                row, col = divmod(i, per_row)
                cell = QRectF(front.x() + col * front.width() / per_row, front.y() + row * front.height() / rows,
                              front.width() / per_row, front.height() / rows)
                pixmap = self.page.thumbs.get(name)
                if isinstance(pixmap, QPixmap):
                    scale = max(cell.width() / pixmap.width(), cell.height() / pixmap.height())
                    source = QRectF(0, 0, cell.width() / scale, cell.height() / scale)
                    source.moveCenter(QPointF(pixmap.rect().center()))
                    painter.drawPixmap(cell, pixmap, source)
                else:
                    painter.fillRect(cell, QColor(60, 60, 68))
        else:
            accent = QColor(themeColor())
            accent.setAlpha(70)
            painter.fillRect(front, accent)
        # Прозрачная плёнка: блик по диагонали
        shine = QLinearGradient(front.topLeft(), front.bottomRight())
        shine.setColorAt(0, QColor(255, 255, 255, 60))
        shine.setColorAt(0.35, QColor(255, 255, 255, 8))
        shine.setColorAt(1, QColor(255, 255, 255, 0))
        painter.fillRect(front, shine)
        # Лента с названием снизу
        font = QFont(option.font)
        font.setBold(True)
        painter.setFont(font)
        metrics = QFontMetrics(font)
        text = two_lines(collection["name"], metrics, round(front.width() - 16))
        band_h = metrics.lineSpacing() * (text.count("\n") + 1) + 12
        band = QRectF(front.x(), front.bottom() - band_h, front.width(), band_h)
        painter.fillRect(band, QColor(12, 12, 16, 200))
        painter.setPen(WHITE)
        painter.drawText(band.adjusted(8, 0, -8, 0), Qt.AlignCenter, text)
        painter.restore()


class CollectionGameDelegate(CoverTileDelegate):
    """Игра в открытой коллекции — как на других вкладках. Пока обложки «раздаются» (DealOverlay), плитки
    не рисуются: на их места как раз ложатся летящие обложки."""

    def __init__(self, thumbs, parent=None):
        super().__init__(thumbs, parent)
        self.hidden = False

    def paint(self, painter, option, index):
        if not self.hidden:
            super().paint(painter, option, index)


class DealOverlay(QWidget):
    """Открытие коллекции: обложки её игр «раздаются» из плитки коллекции, как карты из колоды, — одна за другой
    слетают со стопки, на лету выпрямляются и ложатся на свои места в сетке."""

    finished = Signal()
    CARD_MS, STAGGER_MS, MAX_CARDS = 440, 30, 24

    def __init__(self, host, thumbs, start, cards):
        super().__init__(host)
        self.thumbs, self.start = thumbs, start
        self.cards = [(name, end, random.uniform(-10, 10), i * self.STAGGER_MS)
                      for i, (name, end) in enumerate(cards[:self.MAX_CARDS])]
        self.elapsed = 0.0
        self.setGeometry(host.rect())
        self.show()
        self.raise_()
        total = self.CARD_MS + self.STAGGER_MS * max(0, len(self.cards) - 1)
        self.anim = QVariantAnimation(self)
        self.anim.setDuration(total)
        self.anim.setStartValue(0.0)
        self.anim.setEndValue(float(total))
        self.anim.valueChanged.connect(self._set_elapsed)
        self.anim.finished.connect(self._done)
        self.anim.start()

    def mousePressEvent(self, event):
        event.accept()  # пока раздаются — щелчки не проходят к сетке под ними

    def _set_elapsed(self, value):
        self.elapsed = float(value)
        self.update()

    def _done(self):
        self.finished.emit()
        self.deleteLater()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        waiting = [card for card in self.cards if self.elapsed < card[3]]
        for name, _end, angle, _delay in waiting[:4][::-1]:  # колода: верхние карты чуть веером
            self._card(painter, name, self.start, angle * 0.5)
        for name, end, angle, delay in self.cards:
            if self.elapsed < delay:
                continue
            t = min(1.0, (self.elapsed - delay) / self.CARD_MS)
            e = 1 - (1 - t) ** 3
            rect = QRectF(self.start.x() + (end.x() - self.start.x()) * e,
                          self.start.y() + (end.y() - self.start.y()) * e - math.sin(math.pi * t) * 28,  # дуга
                          self.start.width() + (end.width() - self.start.width()) * e,
                          self.start.height() + (end.height() - self.start.height()) * e)
            self._card(painter, name, rect, angle * (1 - e))

    def _card(self, painter, name, rect, angle):
        dark = isDarkTheme()
        painter.save()
        painter.translate(rect.center())
        painter.rotate(angle)
        card = QRectF(-rect.width() / 2, -rect.height() / 2, rect.width(), rect.height())
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, 60))
        painter.drawRoundedRect(card.translated(0, 4), 8, 8)  # тень
        path = QPainterPath()
        path.addRoundedRect(card, 8, 8)
        painter.setClipPath(path)
        pixmap = self.thumbs.get(name)
        if isinstance(pixmap, QPixmap):
            painter.drawPixmap(card, pixmap, QRectF(pixmap.rect()))
        else:
            painter.fillRect(card, QColor(60, 60, 66) if dark else QColor(225, 225, 230))
        painter.setClipping(False)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 50) if dark else QColor(0, 0, 0, 35), 1))
        painter.drawPath(path)
        painter.restore()


class CollectionsPage(QWidget):
    """Вкладка «Коллекции»: свои подборки игр из Steam, портов и дисковых. Вид плиток — на выбор (STYLES).
    Двойной щелчок — коллекция открывается: обложки «раздаются» из её плитки по местам. Добавить игру —
    правый клик по ней на любой вкладке → «Добавить в коллекцию». Коллекцию можно крутить в рулетке."""

    TILE_DELAY_MS = 600  # скачиваются обложки — коллажи плиток пересобираются не на каждую

    def __init__(self, window):
        super().__init__()
        self.setObjectName("collectionsPage")
        self.win = window
        self.current = None  # открытая коллекция
        self.detail_games = []
        self._overlay = None
        self.tiles = {}  # номер коллекции → (обложки, из которых собран коллаж, QPixmap или None)
        self._tile_pending = {}  # номер коллекции → обложки, из которых коллаж собирается сейчас
        self._dirty = set()
        self.tile_timer = QTimer(self)
        self.tile_timer.setSingleShot(True)
        self.tile_timer.setInterval(self.TILE_DELAY_MS)
        self.tile_timer.timeout.connect(self._update_tiles)
        # Обложки — и для вееров на плитках, и для игр внутри коллекции
        self.thumbs = CoverThumbs(CoverTileDelegate.COVER, self)

        # Список коллекций
        self.list_view = QWidget(self)
        self.title = TitleLabel("Коллекции", self.list_view)
        self.count_label = CaptionLabel("", self.list_view)
        self.grid = self._make_grid(self.list_view)
        self.grid.setItemDelegate(CollectionTileDelegate(self, self.grid))
        self.grid.setSelectionMode(QAbstractItemView.SingleSelection)
        self.grid.itemDoubleClicked.connect(lambda item: self.open_collection(self._collection_of(item), item))
        self.grid.customContextMenuRequested.connect(self._tile_menu)
        self.grid.itemSelectionChanged.connect(self._on_tile_selection)

        self.empty_box = QWidget(self.list_view)
        empty = QVBoxLayout(self.empty_box)
        empty.addStretch(1)
        empty.addWidget(SubtitleLabel("Свои подборки игр", self.empty_box), 0, Qt.AlignHCenter)
        self.empty_text = plain_label(
            "Соберите игры из Steam, портов, дисковых, эмуляторов и XBOX в свои коллекции: «На выходные», «Хорроры», "
            "«С друзьями». "
            "Добавить игру — правый клик по ней на любой вкладке с играми → «Добавить в коллекцию». Любую "
            "коллекцию можно крутить в рулетке.", self.empty_box)
        self.empty_text.setAlignment(Qt.AlignCenter)
        empty.addWidget(self.empty_text, 0, Qt.AlignHCenter)
        empty.addStretch(1)

        new_button = PrimaryPushButton("Новая коллекция", self.list_view, FIF.ADD)
        new_button.clicked.connect(lambda: self.new_collection([]))
        list_buttons_box = QWidget(self.list_view)
        list_buttons = CenteredFlowLayout(list_buttons_box, spacing=12, center=False)
        list_buttons.addWidget(new_button)
        self.style_button = PushButton("Вид плиток", self.list_view, fluent_icon("PALETTE", FIF.VIEW))
        self.style_button.setToolTip("Как выглядят плитки коллекций: стекло или коробка от диска")
        self.style_button.clicked.connect(self._style_menu)
        list_buttons.addWidget(self.style_button)

        list_layout = QVBoxLayout(self.list_view)
        list_layout.setContentsMargins(36, 20, 36, 28)
        list_layout.setSpacing(12)
        list_layout.addWidget(self.title)
        list_layout.addWidget(self.count_label)
        list_layout.addWidget(self.grid, 1)
        list_layout.addWidget(self.empty_box, 1)
        list_layout.addWidget(list_buttons_box)
        self.list_backdrop = SelectionBackdrop(self.list_view)  # выделили коллекцию — за ней обложки её игр

        # Открытая коллекция
        self.detail_view = QWidget(self)
        back_button = TransparentPushButton("К коллекциям", self.detail_view, FIF.LEFT_ARROW)
        back_button.clicked.connect(self.show_list)
        self.detail_title = TitleLabel("", self.detail_view)
        self.detail_count = CaptionLabel("", self.detail_view)
        self.games = self._make_grid(self.detail_view)
        self.games_delegate = CollectionGameDelegate(self.thumbs, self.games)
        self.games.setItemDelegate(self.games_delegate)
        self.thumbs.updated = lambda: (self.games.viewport().update(), self.grid.viewport().update())
        self.games.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.games.itemDoubleClicked.connect(lambda item: self.open_game(self._game_of(item)))
        self.games.customContextMenuRequested.connect(self._game_menu)
        self.games.itemSelectionChanged.connect(self._on_game_selection)
        self.detail_empty = plain_label("В коллекции пока нет игр. Добавить — правый клик по игре на любой вкладке "
                                        "с играми → «Добавить в коллекцию».", self.detail_view, caption=True)
        self.spin_button = PrimaryPushButton("Крутить эту коллекцию", self.detail_view, FIF.SYNC)
        self.spin_button.setToolTip("Рулетка будет крутить только игры этой коллекции. Вернуть — «Что крутить» "
                                    "рядом с кнопкой «Крутить»")
        self.spin_button.clicked.connect(lambda: self.spin_collection(self.current))
        rename_button = PushButton("Переименовать…", self.detail_view, fluent_icon("EDIT", FIF.SETTING))
        rename_button.clicked.connect(lambda: self.rename(self.current))
        self.remove_button = PushButton("Убрать выбранные", self.detail_view, fluent_icon("REMOVE", FIF.DELETE))
        self.remove_button.setToolTip("Убрать из коллекции — сами игры останутся в своих списках")
        self.remove_button.clicked.connect(self.remove_selected)
        detail_buttons_box = QWidget(self.detail_view)
        detail_buttons = CenteredFlowLayout(detail_buttons_box, spacing=12, center=False)
        for button in (self.spin_button, rename_button, self.remove_button, back_button):
            detail_buttons.addWidget(button)
        self.detail_buttons = detail_buttons

        detail_layout = QVBoxLayout(self.detail_view)
        detail_layout.setContentsMargins(36, 20, 36, 28)
        detail_layout.setSpacing(12)
        detail_layout.addWidget(self.detail_title)
        detail_layout.addWidget(self.detail_count)
        detail_layout.addWidget(self.games, 1)
        detail_layout.addWidget(self.detail_empty)
        detail_layout.addWidget(detail_buttons_box)
        self.detail_backdrop = SelectionBackdrop(self.detail_view)

        self.stack = QStackedWidget(self)
        self.stack.addWidget(self.list_view)
        self.stack.addWidget(self.detail_view)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.stack)
        self.mini = MiniPlayerSpot(self, self.title)

        escape = QShortcut(QKeySequence(Qt.Key_Escape), self)
        escape.setContext(Qt.WidgetWithChildrenShortcut)
        escape.activated.connect(self._on_escape)
        for signal in (self.win.libraryChanged, self.win.portsChanged, self.win.collectionsChanged):
            signal.connect(self.refresh)
        self.win.covers.coverReady.connect(self.cover_changed)
        self.refresh()

    @staticmethod
    def _make_grid(parent):
        grid = QListWidget(parent)
        grid.setViewMode(QListView.IconMode)
        grid.setResizeMode(QListView.Adjust)
        grid.setMovement(QListView.Static)
        grid.setUniformItemSizes(True)
        grid.setSpacing(4)
        grid.setFrameShape(QFrame.NoFrame)
        grid.setMouseTracking(True)
        grid.viewport().setMouseTracking(True)
        grid.viewport().setAttribute(Qt.WA_Hover)
        grid.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        grid.verticalScrollBar().setSingleStep(30)
        grid.setStyleSheet("QListWidget {background: transparent; border: none; outline: none}")
        grid.setContextMenuPolicy(Qt.CustomContextMenu)
        if SmoothScrollDelegate:
            grid._smooth_scroll = SmoothScrollDelegate(grid)
        return grid

    @staticmethod
    def _tile_size():
        cover = CoverTileDelegate.COVER
        return QSize(cover.width() + 2 * CoverTileDelegate.PAD,
                     cover.height() + CoverTileDelegate.TEXT_H + 2 * CoverTileDelegate.PAD)

    # --- Список коллекций ---
    def refresh(self):
        collections = self.win.collections.collections
        selected = {item.data(Qt.UserRole) for item in self.grid.selectedItems()}
        self.grid.clear()
        for collection in collections:
            item = QListWidgetItem("")
            item.setData(Qt.UserRole, collection["id"])
            item.setToolTip(f"{collection['name']}\n{game_word(len(self.win.collection_games(collection)))}"
                            " · двойной щелчок — открыть")
            item.setSizeHint(self._tile_size())
            self.grid.addItem(item)
            item.setSelected(collection["id"] in selected)
        self.count_label.setText(f"Коллекций: {len(collections)}" if collections else "Коллекций пока нет")
        self.grid.setVisible(bool(collections))
        self.empty_box.setVisible(not collections)
        self.style_button.setVisible(bool(collections))
        self._update_tiles()
        self.grid.viewport().update()
        if self.current is not None:
            if any(c is self.current for c in collections):
                self.refresh_detail()
            else:
                self.current = None
                self.show_list()  # коллекцию удалили

    def _collection_of(self, item):
        return self.win.collections.find(item.data(Qt.UserRole)) if item else None

    def _on_tile_selection(self):
        names = []
        for item in self.grid.selectedItems():
            collection = self._collection_of(item)
            if collection:
                names += [g["name"] for g in self.win.collection_games(collection)]
        self.list_backdrop.set_names(names)

    def cover_changed(self, name):
        self.thumbs.forget(name)
        self.games.viewport().update()
        self.grid.viewport().update()  # обложка могла быть на плитке
        self.detail_backdrop.refresh(name)
        self.list_backdrop.refresh(name)
        for collection in self.win.collections.collections:
            if any(g["name"] == name for g in self.win.collection_games(collection)):
                self._dirty.add(collection["id"])
        if self._dirty:
            self.tile_timer.start()

    # --- Вид плиток ---
    STYLES = (("glass", "Стекло", "Коллаж из обложек под матовым стеклом, название по центру"),
              ("case", "Коробка от диска", "Пластиковая коробка с корешком, на лицевой стороне — обложки игр"))

    def tile_style(self):
        style = self.win.settings.get("collections_style", "glass")
        return style if style in dict((k, t) for k, t, _ in self.STYLES) else "glass"  # «Колоды» и «Веера» больше нет

    def _style_menu(self):
        menu = RoundMenu(parent=self)
        current = self.tile_style()
        for key, title, tip in self.STYLES:
            action = Action(FIF.ACCEPT if key == current else COLLECTION_ICON, title, menu)
            action.setToolTip(tip)
            action.triggered.connect(lambda _=False, k=key: self.set_tile_style(k))
            menu.addAction(action)
        button = self.style_button
        menu.exec(button.mapToGlobal(button.rect().bottomLeft()))

    def set_tile_style(self, style):
        self.win.settings["collections_style"] = style
        core.save_settings(collections_style=style)
        core.log.info("Вид плиток коллекций: %s", dict((k, t) for k, t, _ in self.STYLES)[style])
        self._update_tiles()
        self.grid.viewport().update()

    # --- Картинки плиток «Колода» и «Стекло»: коллаж из обложек, собирается в фоне ---
    def tile_pixmap(self, collection_id):
        tile = self.tiles.get(collection_id)
        return tile[1] if tile else None

    def _tile_paths(self, collection):
        paths = []
        for game in self.win.collection_games(collection):
            path = core.find_cover(game["name"])
            if path:
                paths.append(path)
                if len(paths) == 4:
                    break
        return tuple(paths)

    def _update_tiles(self):
        if self.tile_style() != "glass":
            return  # коробке коллаж не нужен — обложки рисуются как есть
        for collection in self.win.collections.collections:
            cid, paths = collection["id"], self._tile_paths(collection)
            tile = self.tiles.get(cid)
            fresh = tile is not None and tile[0] == paths and cid not in self._dirty
            if fresh or self._tile_pending.get(cid) == paths:
                continue
            self._dirty.discard(cid)
            if not paths:
                self.tiles[cid] = (paths, None)
                self._tile_pending.pop(cid, None)
                continue
            self._tile_pending[cid] = paths
            worker = Worker(core.collection_cover, list(paths), parent=self)
            worker.finished.connect(lambda image, c=cid, p=paths: self._on_tile(c, p, image))
            worker.failed.connect(lambda message, c=cid: (self._tile_pending.pop(c, None), core.log.warning(
                "Картинка коллекции не собралась: %s", message)))
            worker.start()
        self.grid.viewport().update()

    def _on_tile(self, cid, paths, image):
        if self._tile_pending.get(cid) != paths:
            return  # пока собиралась, обложки сменились — соберётся заново
        self._tile_pending.pop(cid, None)
        self.tiles[cid] = (paths, pil_pixmap(image))
        self.grid.viewport().update()

    # --- Открытая коллекция ---
    def open_collection(self, collection, item=None):
        if collection is None:
            return
        start = None
        if item is not None:  # обложки полетят из этой плитки
            cover = CoverTileDelegate.COVER
            rect = self.grid.visualItemRect(item)
            corner = self.grid.viewport().mapTo(self, QPoint(rect.x() + (rect.width() - cover.width()) // 2,
                                                             rect.y() + CoverTileDelegate.PAD))
            start = QRectF(corner.x(), corner.y(), cover.width(), cover.height())
        self.current = collection
        self.games.clearSelection()
        self.refresh_detail()
        self.stack.setCurrentWidget(self.detail_view)
        core.log.info("Коллекция «%s» открыта: %s", collection["name"], game_word(len(self.detail_games)))
        if start is not None and self.detail_games:
            self.games_delegate.hidden = True
            QTimer.singleShot(0, lambda: self._deal(start))

    def _deal(self, start):
        self.games.doItemsLayout()  # сетка раскладывается с задержкой — места обложек нужны сейчас
        viewport, cover = self.games.viewport(), CoverTileDelegate.COVER
        cards = []
        for row in range(self.games.count()):
            item = self.games.item(row)
            rect = self.games.visualItemRect(item)
            if rect.top() > viewport.height():
                break
            corner = viewport.mapTo(self, QPoint(rect.x() + (rect.width() - cover.width()) // 2,
                                                 rect.y() + CoverTileDelegate.PAD))
            cards.append((item.data(Qt.UserRole), QRectF(corner.x(), corner.y(), cover.width(), cover.height())))
            if len(cards) >= DealOverlay.MAX_CARDS:
                break
        for name, _rect in cards:
            self.thumbs.get(name)  # обложки читаются, пока карты летят
        if not cards or self.stack.currentWidget() is not self.detail_view:
            self._dealt()
            return
        self._overlay = DealOverlay(self, self.thumbs, start, cards)
        self._overlay.finished.connect(self._dealt)

    def _dealt(self):
        self._overlay = None
        self.games_delegate.hidden = False
        self.games.viewport().update()

    def refresh_detail(self):
        collection = self.current
        if collection is None:
            return
        games = self.win.collection_games(collection)
        selected = {id(g) for g in (self._game_of(item) for item in self.games.selectedItems()) if g}
        self.detail_games = games
        self.games.clear()
        for row, game in enumerate(games):
            item = QListWidgetItem("")
            item.setData(Qt.UserRole, game["name"])
            item.setData(Qt.UserRole + 1, row)
            item.setToolTip(f"{game['name']}\n{GAME_KIND_NAMES[game_kind(game)]}")
            item.setData(CoverTileDelegate.FRAME_ROLE, cover_frame(game))
            item.setSizeHint(self._tile_size())
            self.games.addItem(item)
            item.setSelected(id(game) in selected)
        self.detail_title.setText(collection["name"])
        kinds = dict.fromkeys(GAME_KIND_NAMES, 0)
        for game in games:
            kinds[game_kind(game)] += 1
        parts = [f"{title} {kinds[k]}" for k, title in (("steam", "Steam"), ("port", "порты"), ("disc", "дисковые"),
                                                         ("emu", "эмуляторы"), ("xbox", "XBOX"))
                 if kinds[k]]
        missing = len(collection["items"]) - len(games)
        text = game_word(len(games)) + (f" · {', '.join(parts)}" if len(parts) > 1 else "")
        if missing:
            text += f" · ещё {game_word(missing)} сейчас нет в списках — вернутся, если их добавить снова"
        self.detail_count.setText(text)
        self.games.setVisible(bool(games))
        self.detail_empty.setVisible(not games)
        self.spin_button.setEnabled(bool(games))
        self.remove_button.setVisible(bool(games))
        self.detail_buttons.invalidate()

    def _game_of(self, item):
        row = item.data(Qt.UserRole + 1) if item else None
        return self.detail_games[row] if isinstance(row, int) and 0 <= row < len(self.detail_games) else None

    def reveal(self, game):
        """Вернулись со страницы игры — она выделена в открытой коллекции."""
        if not game:
            return
        for row in range(self.games.count()):
            item = self.games.item(row)
            if self._game_of(item) is game:
                self.games.clearSelection()
                item.setSelected(True)
                self.games.scrollToItem(item, QAbstractItemView.PositionAtCenter)
                break

    def _on_game_selection(self):
        self.detail_backdrop.set_names([item.data(Qt.UserRole) for item in self.games.selectedItems()])

    def show_list(self):
        if self._overlay is not None:
            self._overlay.deleteLater()
            self._dealt()
        self.stack.setCurrentWidget(self.list_view)
        if self.current is not None:
            for row in range(self.grid.count()):
                item = self.grid.item(row)
                if item.data(Qt.UserRole) == self.current["id"]:
                    self.grid.clearSelection()
                    item.setSelected(True)
                    self.grid.scrollToItem(item)
                    break
        self.current = None

    def open_game(self, game):
        """Страница игры: Steam — на «Рулетке», порт и дисковая — на своей вкладке. С неё можно вернуться сюда."""
        if not game:
            return
        self.win.game_origin = self.current
        self.win.switchTo(self.win.home_page)
        self.win.home_page.open_game(game)
        self.win.game_origin = None  # страница запомнила, откуда её открыли; дальше — обычный путь

    def play(self, game):
        if not game:
            return
        if core.is_port(game):
            self.win.page_for(game).launch(game)
        else:
            self.win.launch_game(game)

    # --- Меню ---
    def _tile_menu(self, pos):
        item = self.grid.itemAt(pos)
        collection = self._collection_of(item)
        if not collection:
            return
        self.grid.clearSelection()
        item.setSelected(True)
        has_games = bool(self.win.collection_games(collection))
        menu = RoundMenu(parent=self)
        open_action = Action(COLLECTION_ICON, "Открыть", menu)
        open_action.triggered.connect(lambda: self.open_collection(collection, item))
        spin = Action(FIF.SYNC, "Крутить в рулетке", menu)
        spin.setEnabled(has_games)
        spin.triggered.connect(lambda: self.spin_collection(collection))
        rename = Action(fluent_icon("EDIT", FIF.SETTING), "Переименовать…", menu)
        rename.triggered.connect(lambda: self.rename(collection))
        delete = Action(FIF.DELETE, "Удалить коллекцию", menu)
        delete.setToolTip("Сами игры останутся в своих списках")
        delete.triggered.connect(lambda: self.delete(collection))
        menu.addActions([open_action, spin, rename])
        menu.addSeparator()
        menu.addAction(delete)
        menu.exec(self.grid.viewport().mapToGlobal(pos))

    def _game_menu(self, pos):
        item = self.games.itemAt(pos)
        game = self._game_of(item)
        if not game:
            return
        if not item.isSelected():
            self.games.clearSelection()
            item.setSelected(True)
        menu = RoundMenu(parent=self)
        if not core.is_xbox(game) and (core.is_port(game) or game.get("appid")):  # игру XBOX на ПК не запустить
            installed = core.is_port(game) or core.is_installed(game["appid"])
            play = Action(FIF.PLAY if installed else FIF.DOWNLOAD, "Играть" if installed else "Установить", menu)
            play.triggered.connect(lambda: self.play(game))
            menu.addAction(play)
        page = Action(FIF.GAME, "Открыть страницу игры", menu)
        page.triggered.connect(lambda: self.open_game(game))
        menu.addAction(page)
        menu.addSeparator()
        selected = [self._game_of(i) for i in self.games.selectedItems()]
        add_collection_menu(self.win, menu, selected)
        menu.addSeparator()
        count = len([g for g in selected if g])
        remove = Action(fluent_icon("REMOVE", FIF.DELETE),
                        "Убрать из коллекции" if count == 1 else f"Убрать из коллекции ({count})", menu)
        remove.setToolTip("Сама игра останется в своём списке")
        remove.triggered.connect(self.remove_selected)
        menu.addAction(remove)
        menu.exec(self.games.viewport().mapToGlobal(pos))

    def _on_escape(self):
        if self.stack.currentWidget() is self.detail_view:
            self.show_list()
        else:
            self.grid.clearSelection()

    # --- Изменения ---
    def _save(self):
        if not self.win.save_collections():
            return False
        self.win.collectionsChanged.emit()
        return True

    def new_collection(self, games):
        dialog = CollectionNameDialog(self.win, "Новая коллекция")
        core.log.info("Открыто окно «Новая коллекция»")
        accepted = dialog.exec()
        name = dialog.name()
        dialog.deleteLater()
        if not accepted or not name:
            return
        collection = self.win.collections.create(name)
        added = self.win.collections.add(collection, [core.collection_ref(g) for g in games if g])
        if not self.win.save_collections():
            self.win.collections.delete(collection)
            return
        core.log.info("Коллекция «%s» создана: %s", name, game_word(added))
        self.win.collectionsChanged.emit()
        notify("success", self.win, "Коллекция создана", f"«{name}»: {game_word(added)}." if added else
               f"«{name}». Добавить игры — правый клик по игре на любой вкладке → «Добавить в коллекцию».", 6000)

    def toggle_games(self, collection, games, remove=False):
        refs = [core.collection_ref(g) for g in games if g]
        lib = self.win.collections
        count = lib.remove(collection, refs) if remove else lib.add(collection, refs)
        if not count:
            notify("info", self.win, "Уже в коллекции", f"«{collection['name']}»: эти игры уже там.")
            return
        if not self._save():
            return
        core.log.info("Коллекция «%s»: %s %s", collection["name"], "убрано" if remove else "добавлено",
                      game_word(count))
        notify("success", self.win, ("Убрано из коллекции" if remove else "Добавлено в коллекцию"),
               f"«{collection['name']}»: {game_word(count)}.", 3500)

    def remove_selected(self):
        games = [g for g in (self._game_of(i) for i in self.games.selectedItems()) if g]
        if not games or self.current is None:
            notify("info", self.win, "Ничего не выбрано", "Выделите игры в коллекции (Ctrl или Shift — несколько).")
            return
        self.toggle_games(self.current, games, remove=True)

    def rename(self, collection):
        if collection is None:
            return
        dialog = CollectionNameDialog(self.win, "Переименовать коллекцию", collection["name"], skip=collection)
        accepted = dialog.exec()
        name = dialog.name()
        dialog.deleteLater()
        if not accepted or not name or name == collection["name"]:
            return
        old, collection["name"] = collection["name"], name
        if not self._save():
            collection["name"] = old
            return
        core.log.info("Коллекция «%s» переименована в «%s»", old, name)

    def delete(self, collection):
        if not confirm(self.win, "Удалить коллекцию?", f"«{collection['name']}» — сами игры останутся в своих "
                                                         "списках, удалится только подборка.", "Удалить"):
            return
        self.win.collections.delete(collection)
        if not self.win.save_collections():
            self.win.collections.collections.append(collection)
            return
        self.tiles.pop(collection["id"], None)
        core.log.info("Коллекция «%s» удалена", collection["name"])
        self.win.collectionsChanged.emit()
        notify("success", self.win, "Коллекция удалена", f"«{collection['name']}». Игры остались на своих местах.")

    def spin_collection(self, collection):
        """«Крутить эту коллекцию»: рулетка крутит только её игры — и сразу запускается."""
        if collection is None:
            return
        if not self.win.collection_games(collection):
            notify("info", self.win, "Крутить нечего", f"В «{collection['name']}» пока нет игр.")
            return
        pool = f"col:{collection['id']}"
        self.win.settings["roulette_pool"] = pool
        core.save_settings(roulette_pool=pool)
        core.log.info("Рулетка крутит: коллекция «%s»", collection["name"])
        home = self.win.home_page
        home.current = None
        home.name_label.setText("")
        home.on_library_changed()
        self.win.switchTo(home)
        home.show_reel()
        QTimer.singleShot(350, home.spin)

    # --- Окно ---
    def _fit_empty_text(self):
        label = self.empty_text
        width = max(240, min(560, self.width() - 2 * 36 - 24))
        rect = QFontMetrics(label.font()).boundingRect(QRect(0, 0, width, 10000),
                                                       int(Qt.AlignCenter | Qt.TextWordWrap), label.text())
        label.setFixedSize(width, rect.height() + 6)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.mini.place()
        self._fit_empty_text()
        if self._overlay is not None:
            self._overlay.deleteLater()  # сетка переложилась — места карт уже другие
            self._dealt()

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self.mini.place)
        self._fit_empty_text()
        ratio = self.devicePixelRatioF()
        if ratio != self.thumbs.ratio:
            self.thumbs.ratio = ratio
            self.thumbs.clear()


# Имена из других частей ui: их подставляет ui/__init__.py, когда загружены все части (части
# ссылаются друг на друга). Импорт ниже — только для подсказок редактора
if TYPE_CHECKING:
    from .common import confirm, notify
    from .dialogs import WARNING_TEXT
    from .game_widgets import CenteredFlowLayout, WHITE
    from .backdrops import SelectionBackdrop, pil_pixmap
    from .library import CoverThumbs, MiniPlayerSpot, cover_frame, two_lines
    from .port_widgets import plain_label
