"""Страница игры: картинки, видео, шапка с фоном и логотипом.

Часть пакета ui (раньше — один файл MySteamRandomApp.py)."""

from typing import TYPE_CHECKING
import threading
from PySide6.QtCore import (
    QAbstractAnimation, QEasingCurve, QObject, QPointF, QRectF, QSize, QSizeF, Qt, QTimer, QVariantAnimation,
    Signal
)
from PySide6.QtGui import (
    QColor, QFont, QFontMetrics, QLinearGradient, QMovie, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
)
from PySide6.QtMultimediaWidgets import QGraphicsVideoItem
from PySide6.QtWidgets import QFrame, QGraphicsScene, QGraphicsView, QWidget
from qfluentwidgets import CaptionLabel, FluentIcon as FIF, TransparentToolButton, isDarkTheme, themeColor
import core

# --- Страница игры: картинки и видео ------------------------------------------
class ImageLoader(QObject):
    """Скачивает картинки по очереди в одном фоновом потоке. Нужные прямо сейчас ставятся в начало."""

    loaded = Signal(str, object)  # адрес, байты (None — не скачалось)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lock = threading.Lock()
        self._queue = []
        self._running = False

    def request(self, url, front=False):
        with self._lock:
            if url in self._queue:
                self._queue.remove(url)
            if front:
                self._queue.insert(0, url)
            else:
                self._queue.append(url)
            if self._running:
                return
            self._running = True
        threading.Thread(target=self._run, daemon=True).start()

    def clear(self):
        with self._lock:
            self._queue.clear()

    def _run(self):
        while True:
            with self._lock:
                if not self._queue:
                    self._running = False
                    return
                url = self._queue.pop(0)
            content = core.fetch_image(url)
            try:
                self.loaded.emit(url, content)
            except RuntimeError:
                return  # страницу уже закрыли вместе с программой


class Thumb(QWidget):
    """Превью скриншота или трейлера в ленте под большим просмотром."""

    clicked = Signal()
    W, H = 112, 63

    def __init__(self, video, parent=None):
        super().__init__(parent)
        self.video = video
        self.pixmap = None
        self.selected = False
        self.setFixedSize(self.W + 6, self.H + 6)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Трейлер" if video else "Скриншот")

    def set_pixmap(self, pixmap):
        self.pixmap = pixmap
        self.update()

    def set_selected(self, selected):
        self.selected = selected
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        rect = QRectF(3, 3, self.W, self.H)
        path = QPainterPath()
        path.addRoundedRect(rect, 6, 6)
        painter.save()
        painter.setClipPath(path)
        if self.pixmap:
            painter.drawPixmap(rect, self.pixmap, QRectF(self.pixmap.rect()))
        else:
            painter.fillRect(rect, QColor(128, 128, 128, 40))
        painter.restore()

        if self.video:  # кнопка ▶ поверх превью трейлера
            center = rect.center()
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(0, 0, 0, 150))
            painter.drawEllipse(center, 15, 15)
            painter.setBrush(QColor(255, 255, 255))
            painter.drawPolygon(QPolygonF([QPointF(center.x() - 5, center.y() - 8),
                                           QPointF(center.x() - 5, center.y() + 8),
                                           QPointF(center.x() + 9, center.y())]))
        if self.selected:
            painter.setPen(QPen(themeColor(), 2.5))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(rect.adjusted(-1.5, -1.5, 1.5, 1.5), 7, 7)


class MediaView(QWidget):
    """Большой просмотр скриншота: скриншот целиком, по центру, со скруглёнными углами.
    Вокруг него ничего не рисуем — там видна общая размытая подложка страницы."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pixmap = None
        self.text = ""

    def show_pixmap(self, pixmap):
        self.pixmap, self.text = pixmap, ""
        self.update()

    def show_text(self, text):
        self.pixmap, self.text = None, text
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        rect = QRectF(self.rect())
        dark = isDarkTheme()
        if self.pixmap:
            scale = min(rect.width() / self.pixmap.width(), rect.height() / self.pixmap.height())
            w, h = self.pixmap.width() * scale, self.pixmap.height() * scale
            target = QRectF(rect.x() + (rect.width() - w) / 2, rect.y() + (rect.height() - h) / 2, w, h)
            path = QPainterPath()
            path.addRoundedRect(target, 10, 10)  # скругляем сам скриншот, а не пустую область вокруг
            painter.setClipPath(path)
            painter.drawPixmap(target, self.pixmap, QRectF(self.pixmap.rect()))
        elif self.text:
            path = QPainterPath()
            path.addRoundedRect(rect, 10, 10)
            painter.setClipPath(path)
            painter.fillRect(rect, QColor(255, 255, 255, 16) if dark else QColor(0, 0, 0, 16))
            painter.setPen(QColor(255, 255, 255, 170) if dark else QColor(0, 0, 0, 150))
            painter.drawText(rect.adjusted(24, 24, -24, -24), Qt.AlignCenter | Qt.TextWordWrap, self.text)


class VideoView(QGraphicsView):
    """Трейлер рисуется внутри обычного виджета, а не в отдельном системном окне, как у QVideoWidget.

    Отдельное окно ломало затемнённые диалоги Fluent: они переставали перерисовываться,
    и программа выглядела зависшей. Заодно видео честно прокручивается вместе со страницей.
    Картинок в сцене может быть две: пока одна показывает трейлер, вторая невидимо готовит 1080p.
    """

    clicked = Signal()
    moved = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self.items = []
        self.item = self.add_item()
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setBackgroundBrush(QColor(0, 0, 0))
        self.setRenderHint(QPainter.SmoothPixmapTransform)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)

    def add_item(self, hidden=False):
        item = QGraphicsVideoItem()
        item.setAspectRatioMode(Qt.KeepAspectRatioByExpanding)  # без чёрных полос, края кадра обрезаются
        item.setSize(QSizeF(self.viewport().size()))
        if hidden:
            item.setOpacity(0.0)
        self.scene().addItem(item)
        self.items.append(item)
        return item

    def set_current(self, item):
        """Показать item; остальные картинки убираются из сцены (их проигрыватели останавливает хозяин)."""
        item.setOpacity(1.0)
        for old in self.items:
            if old is not item:
                self.scene().removeItem(old)
        self.items, self.item = [item], item

    def remove_item(self, item):
        if item in self.items and item is not self.item:
            self.scene().removeItem(item)
            self.items.remove(item)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        size = QSizeF(self.viewport().size())
        for item in self.items:
            item.setSize(size)
        self.scene().setSceneRect(QRectF(QPointF(0, 0), size))

    def mouseMoveEvent(self, event):
        self.moved.emit()
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit()


class HeaderPill(QWidget):
    """Значок в шапке страницы игры — в том же стиле, что мини-плеер: кружок со значком, который при наведении
    раскрывается вправо в «таблетку» ◀ номер ▶ (у живого фона ещё ✓ — оставить этот вариант).

    Три таких значка столбиком слева сверху: живой фон (видео), фон (картинка) и логотип (Aa). Щелчок по самому
    значку: у живого фона — включить или выключить его, у фона и логотипа — следующий вариант из SteamGridDB.
    Пока вариант качается, по краю кружка бежит кольцо загрузки, а «таблетка» не сворачивается.
    Живой фон включён — значок цвета темы.
    """

    clicked = Signal()
    stepRequested = Signal(int)  # -1 — предыдущий вариант, +1 — следующий
    keepRequested = Signal()
    COLLAPSE_MS = 500
    ANIM_MS = 240
    PAD, GAP = 3, 2
    PART = 30  # значок и кнопки ◀ ▶ ✓ — квадраты такой стороны
    RING = 2.5
    SIZE = PART + 2 * PAD  # свёрнутый кружок
    opened = Signal()  # начал раскрываться — соседние значки сворачиваются, чтобы не налезать друг на друга

    def __init__(self, parent, icon, title="", keep=False):
        super().__init__(parent)
        self.icon, self.title = icon, title
        self.reveal = 0.0  # 0 — один значок, 1 — вся «таблетка»
        self.progress = None  # None — не качается, -1 — качается (сколько осталось неизвестно), 0–100 — проценты
        self.active = False
        self.expandable = False  # есть что листать — тогда при наведении раскрывается
        self._angle = 0
        self.main = TransparentToolButton(icon, self)
        self.main.clicked.connect(lambda: self.clicked.emit())
        self.prev_button = TransparentToolButton(FIF.LEFT_ARROW, self)
        self.prev_button.clicked.connect(lambda: self.stepRequested.emit(-1))
        self.label = CaptionLabel("", self)
        self.label.setAlignment(Qt.AlignCenter)
        template = f"{title} 50 / 50" if title else "50 / 50"
        self.label.setFixedWidth(QFontMetrics(self.label.font()).horizontalAdvance(template) + 12)
        self.next_button = TransparentToolButton(FIF.RIGHT_ARROW, self)
        self.next_button.clicked.connect(lambda: self.stepRequested.emit(1))
        what = title.lower() if title else "вариант живого фона"
        self.prev_button.setToolTip(f"Предыдущий {what}" + (" из SteamGridDB" if title else ""))
        self.next_button.setToolTip(f"Следующий {what}" + (" из SteamGridDB" if title else ""))
        self.controls = [self.prev_button, self.label, self.next_button]
        self.keep_button = None
        if keep:
            self.keep_button = TransparentToolButton(FIF.ACCEPT, self)
            self.keep_button.clicked.connect(lambda: self.keepRequested.emit())
            self.controls.append(self.keep_button)
        for button in (self.main, self.prev_button, self.next_button, self.keep_button):
            if button is not None:
                # Все части квадратные и одной высоты: кольцо загрузки ровно вокруг значка, как бы ни раскрылась
                # «таблетка»
                button.setFixedSize(self.PART, self.PART)
                button.setIconSize(QSize(14, 14) if button is not self.main else QSize(16, 16))
        self.collapse_timer = QTimer(self)
        self.collapse_timer.setSingleShot(True)
        self.collapse_timer.setInterval(self.COLLAPSE_MS)
        self.collapse_timer.timeout.connect(self._collapse)
        self.anim = QVariantAnimation(self)
        self.anim.setDuration(self.ANIM_MS)
        self.anim.setEasingCurve(QEasingCurve.OutCubic)
        self.anim.valueChanged.connect(self._set_reveal)
        self.spin_timer = QTimer(self)  # крутит дугу, пока размер файла неизвестен
        self.spin_timer.setInterval(30)
        self.spin_timer.timeout.connect(self._spin)
        self.set_state(0, 0)
        self._set_reveal(0.0)

    # --- Состояние ---
    def set_tip(self, text):
        self.main.setToolTip(text)

    def set_active(self, active):
        self.active = active
        self.main.setIcon(self.icon.icon(color=themeColor()) if active else self.icon)

    def set_progress(self, progress):
        self.progress = progress
        if progress is not None and progress < 0:
            self.spin_timer.start()
        else:
            self.spin_timer.stop()
        busy = progress is not None
        for button in (self.prev_button, self.next_button):
            button.setEnabled(not busy)
        if self.keep_button is not None:
            self.keep_button.setEnabled(not busy and self._keep_allowed)
        if busy and self.expandable:
            self._animate(1.0)  # пока качается — видно, какой вариант
        elif not busy:
            self.collapse_timer.start()
        self.update()

    def set_state(self, index, count, chosen=None, _busy=None):
        """Какой вариант показан (index из count) и какой сохранён (chosen — только у живого фона)."""
        number = f"{index + 1} / {count}" if count else ""
        self.label.setText(f"{self.title} {number}".strip() if self.title else number)
        self._keep_allowed = index != chosen
        if self.keep_button is not None:
            self.keep_button.setEnabled(self.progress is None and self._keep_allowed)
            self.keep_button.setToolTip("Этот вариант уже сохранён" if not self._keep_allowed else
                                        "Оставить этот вариант — остальные просмотренные удалятся с диска")

    def set_expandable(self, expandable):
        self.expandable = expandable
        if not expandable:
            self._animate(0.0)
        elif self.underMouse() or self.progress is not None:
            self._animate(1.0)

    def collapse_now(self):
        self.anim.stop()
        self._set_reveal(0.0)

    def slide(self, shown):
        """Раскрыть или свернуть «таблетку» (если есть что листать)."""
        self._animate(1.0 if shown and self.expandable else 0.0)

    # --- Раскрытие ---
    def sizeHint(self):
        controls = sum(self._part_size(w).width() + self.GAP for w in self.controls)
        return QSize(round(2 * self.PAD + self.PART + controls * self.reveal), 2 * self.PAD + self.PART)

    def _part_size(self, widget):
        return QSize(widget.width(), self.PART) if widget is self.label else QSize(self.PART, self.PART)

    def _set_reveal(self, value):
        self.reveal = float(value)
        self.resize(self.sizeHint())
        self._arrange()
        self.update()

    def _arrange(self):
        """Значок на месте слева, остальное выезжает справа из-за края «таблетки»."""
        x = self.PAD
        for widget in [self.main] + self.controls:
            size = self._part_size(widget)
            widget.setGeometry(x, self.PAD, size.width(), size.height())
            x += size.width() + self.GAP
        for widget in self.controls:
            widget.setVisible(self.reveal > 0)

    def _animate(self, target):
        if self.reveal == target and self.anim.state() != QAbstractAnimation.Running:
            return
        if self.anim.state() == QAbstractAnimation.Running and self.anim.endValue() == target:
            return
        self.anim.stop()
        self.anim.setStartValue(self.reveal)
        self.anim.setEndValue(float(target))
        self.anim.start()

    def enterEvent(self, event):
        self.collapse_timer.stop()
        if self.expandable:
            self.opened.emit()
            self._animate(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.collapse_timer.start()
        super().leaveEvent(event)

    def _collapse(self):
        if self.underMouse() or (self.progress is not None and self.expandable):
            return
        self._animate(0.0)

    def _spin(self):
        self._angle = (self._angle + 12) % 360
        self.update()

    def paintEvent(self, event):
        # Кружок (свёрнут) или «таблетка» (раскрыт) — те же цвета, что у мини-плеера
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        dark = isDarkTheme()
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(QPen(QColor(255, 255, 255, 40) if dark else QColor(0, 0, 0, 30), 1))
        painter.setBrush(QColor(32, 32, 36, 200) if dark else QColor(255, 255, 255, 215))
        radius = rect.height() / 2
        painter.drawRoundedRect(rect, radius, radius)
        if self.progress is None:
            return
        # Кольцо загрузки — ровно вокруг значка (он слева, квадратный)
        side = self.SIZE
        ring = QRectF(0, 0, side, side).adjusted(self.RING / 2 + 1, self.RING / 2 + 1,
                                                 -self.RING / 2 - 1, -self.RING / 2 - 1)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 50) if dark else QColor(0, 0, 0, 30), self.RING))
        painter.drawEllipse(ring)
        pen = QPen(themeColor(), self.RING)
        pen.setCapStyle(Qt.RoundCap)
        painter.setPen(pen)
        if self.progress < 0:
            painter.drawArc(ring, -self._angle * 16, 90 * 16)
        elif self.progress > 0:
            painter.drawArc(ring, 90 * 16, -round(360 * 16 * self.progress / 100))  # от верха по часовой


LiveButton = HeaderPill  # прежнее имя значка живого фона


class HeroHeader(QWidget):
    """Шапка страницы игры: широкий фон, который внизу растворяется в окне, логотип или название поверх
    и большая кнопка ▶ по центру, если у игры есть трейлер.

    Слева сверху — значки: «живой фон» (если он есть), а с ключом SteamGridDB — «Фон» (картинка) и «Логотип»
    («Aa»). Навели на значок — справа выезжает ◀ номер ▶; щелчок по самому значку — следующий вариант."""

    playClicked = Signal()
    artRequested = Signal(str, int)  # другой вариант фона ("hero") или логотипа ("logo"): шаг -1 или +1
    liveRequested = Signal(int)  # нужен вариант живого фона номер N, а он ещё не скачан — страница игры качает его
    liveKeepRequested = Signal(int)  # оставить вариант номер N, остальные удалить
    MIN_HEIGHT, MAX_HEIGHT = 360, 600
    PLAY_RADIUS = 40
    LOGO_MAX_UPSCALE = 2.0  # маленькие логотипы увеличиваем, но не сильнее — иначе станут мыльными

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(self.MIN_HEIGHT)
        self.setMouseTracking(True)
        self.hero = self.logo = None
        self.static = None  # обычный фон — к нему возвращаемся, выключив живой
        self.movie = None  # играющий живой фон: его кадры подменяют self.hero
        self.live_path = None  # скачанный живой фон этой игры
        self._movie_held = False  # на время трейлера живой фон стоит
        # Варианты живого фона: сколько их в SteamGridDB, какой показан и какой выбран (сохранён)
        self.live_count, self.live_index, self.live_chosen = 0, 0, None
        # Значок «живой фон» — только у игр, для которых он нашёлся; при наведении раскрывается выбор варианта
        self.live_button = HeaderPill(self, FIF.VIDEO, keep=True)
        self.live_button.clicked.connect(self._on_live_clicked)
        self.live_button.stepRequested.connect(self._step_variant)
        self.live_button.keepRequested.connect(lambda: self.liveKeepRequested.emit(self.live_index))
        self.live_button.hide()
        self.variant_bar = self.live_button  # выбор варианта теперь внутри того же значка
        # «Фон» и «Логотип» из SteamGridDB: щелчок — следующий вариант, при наведении — ◀ номер ▶
        self.art_buttons, self.art_state = {}, {}
        for kind, title, icon in (("hero", "Фон", FIF.PHOTO), ("logo", "Логотип", fluent_icon("FONT", FIF.EDIT))):
            pill = HeaderPill(self, icon, title)
            pill.set_tip(f"{title} из SteamGridDB — щелчок ставит следующий вариант, стрелки листают в обе стороны. "
                         "Выбранный остаётся")
            pill.clicked.connect(lambda k=kind: self._step_art(k, 1))
            pill.stepRequested.connect(lambda step, k=kind: self._step_art(k, step))
            pill.set_expandable(True)
            pill.hide()
            self.art_buttons[kind], self.art_state[kind] = pill, (0, 0)
        for pill in [self.live_button] + list(self.art_buttons.values()):
            pill.opened.connect(lambda p=pill: self._collapse_others(p))
        self.title = ""
        self.has_trailer = False
        self.play_hover = False
        self.intro = 1.0
        self.intro_anim = QVariantAnimation(self)
        self.intro_anim.setDuration(700)
        self.intro_anim.setStartValue(0.0)
        self.intro_anim.setEndValue(1.0)
        self.intro_anim.setEasingCurve(QEasingCurve.OutCubic)
        self.intro_anim.valueChanged.connect(self._set_intro)

    def fit_width(self, width):
        # Фоны Steam примерно 3:1; чуть выше, чтобы шапка смотрелась крупно, но не съедала всё окно
        self.setFixedHeight(max(self.MIN_HEIGHT, min(round(width * 0.38), self.MAX_HEIGHT)))

    def set_game(self, title):
        self._stop_movie()
        self.live_path = None
        self.live_count, self.live_index, self.live_chosen = 0, 0, None
        self.live_button.set_progress(None)
        self.live_button.set_active(False)
        self.live_button.set_expandable(False)
        self.live_button.collapse_now()
        self.live_button.hide()
        self.hero = self.logo = self.static = None
        self.title = title
        self.has_trailer = False
        has_key = bool(core.griddb_key())
        for kind, pill in self.art_buttons.items():
            pill.set_progress(None)
            pill.setVisible(has_key)
            self.art_state[kind] = (0, 0)
            pill.set_state(0, 0)
            pill.collapse_now()
        self._place_art_buttons()
        self.play_intro()

    # --- Другой фон и логотип из SteamGridDB ---
    def _collapse_others(self, pill):
        """Раскрывается один значок — остальные сразу сворачиваются (кроме тех, где качается вариант): провели
        мышью снизу вверх — две «таблетки» не торчат одновременно."""
        for other in [self.live_button] + list(self.art_buttons.values()):
            if other is not pill and other.progress is None and other.reveal > 0:
                other.collapse_timer.stop()
                other.collapse_now()

    def _step_art(self, kind, step):
        if self.art_buttons[kind].progress is None:  # пока качается прошлый — ждём
            self.artRequested.emit(kind, step)

    def set_art_busy(self, kind, busy):
        self.art_buttons[kind].set_progress(-1 if busy else None)

    def set_art_counter(self, kind, index, count):
        self.art_state[kind] = (index, count)
        self.art_buttons[kind].set_state(index, count)

    def replace_hero(self, pixmap):
        """Новый обычный фон из SteamGridDB — его сразу видно, даже если был включён живой."""
        if self.movie:
            self._toggle_live(False)
        self.static = self.hero = pixmap
        self.update()

    def _place_art_buttons(self):
        """Значки — столбиком слева сверху: живой фон (если есть), под ним фон и логотип. Раскрываются вправо."""
        y = 16
        for pill in [self.live_button] + list(self.art_buttons.values()):
            if pill.isHidden():
                continue
            pill.move(16, y)
            pill.raise_()
            y += pill.height() + 10

    def set_trailer(self, has_trailer):
        self.has_trailer = has_trailer
        self.update()

    def _play_center(self):
        return QPointF(self.width() / 2, self.height() * 0.36)

    def _logo_box(self):
        """Рамка под логотип: по центру, под кнопкой ▶ (или в середине нижней части, если трейлера нет)."""
        w, h = self.width(), self.height()
        box_w = min(w * 0.5, 560)
        bottom = h - 28
        top = self._play_center().y() + self.PLAY_RADIUS + 18 if self.has_trailer else h * 0.4
        box_h = min(bottom - top, h * 0.32)
        return QRectF((w - box_w) / 2, bottom - box_h, box_w, box_h)

    def _over_play(self, pos):
        if not self.has_trailer:
            return False
        d = QPointF(pos) - self._play_center()
        return d.x() ** 2 + d.y() ** 2 <= (self.PLAY_RADIUS + 6) ** 2

    def mouseMoveEvent(self, event):
        hover = self._over_play(event.position())
        if hover != self.play_hover:
            self.play_hover = hover
            self.setCursor(Qt.PointingHandCursor if hover else Qt.ArrowCursor)
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        if self.play_hover:
            self.play_hover = False
            self.unsetCursor()
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self._over_play(event.position()):
            self.playClicked.emit()
            return
        super().mousePressEvent(event)

    def set_hero(self, pixmap):
        self.static = pixmap
        if self.movie:
            return  # сейчас играет живой фон — обычный вернётся, когда его выключат
        self.hero = pixmap
        self.play_intro()

    # --- Живой фон ---
    # Сначала всегда обычный фон. В фоне только проверяется, есть ли у игры живой, — и если есть, слева
    # вверху появляется значок. Первое нажатие качает живой фон (кольцо на значке) и включает его,
    # следующие переключают шапку между живым и обычным фоном. Сам живой фон не включается и заранее
    # не качается: файлы тяжёлые, а анимация заметно нагружает страницу.
    # Вариантов в SteamGridDB несколько — пока живой фон включён, справа от значка выезжают ◀ ▶ и ✓:
    # листать варианты (каждый качается, когда до него дошли) и оставить понравившийся.
    def show_live(self, path=None, count=1, chosen=None):
        """У игры есть живой фон: count вариантов, chosen — номер выбранного, path — он уже скачан.
        False — скачанный файл Qt не открывает."""
        if path and not QMovie(path).isValid():
            return False
        self.live_path = path
        self.live_count = max(1, count)
        self.live_chosen = chosen if path else None
        self.live_index = chosen if path and chosen is not None else 0
        self.live_button.set_progress(None)
        self.live_button.set_active(False)
        self._update_live_button()
        self.live_button.show()
        self.live_button.raise_()
        self._place_art_buttons()  # фон и логотип — под значком живого фона
        return True

    def set_live_progress(self, progress):
        self.live_button.set_progress(progress)
        self.live_button.set_tip("Живой фон загружается…")
        self._update_variant_bar()

    def live_ready(self, path, index, chosen=None):
        """Вариант index скачался — сразу включаем: его для этого и качали. chosen — какой теперь выбран.
        False — Qt не может его открыть."""
        self.live_button.set_progress(None)
        if not QMovie(path).isValid():
            self._update_live_button()
            return False
        self.live_path, self.live_index = path, index
        if chosen is not None:
            self.live_chosen = chosen
        self._toggle_live(True)
        return True

    def live_failed(self):
        self.live_button.set_progress(None)
        self._update_live_button()

    def release_live(self):
        """Отпустить файл живого фона (его сейчас переименуют или удалят) — шапка пока на обычном фоне."""
        self._stop_movie()
        self.hero = self.static
        self.update()
        self.live_button.set_progress(-1)
        self._update_variant_bar()

    def _on_live_clicked(self):
        if self.live_button.progress is not None:
            return  # уже качается
        if self.live_path:
            self._toggle_live(self.movie is None)
        else:
            self.set_live_progress(-1)
            self.liveRequested.emit(self.live_index)

    def _step_variant(self, step):
        if self.live_button.progress is not None or self.live_count < 2:
            return
        self.set_live_progress(-1)
        self.liveRequested.emit((self.live_index + step) % self.live_count)

    def _toggle_live(self, on):
        self._stop_movie()
        if on and self.live_path:
            movie = QMovie(self.live_path, parent=self)  # кадры не кэшируем: заняли бы сотни мегабайт
            movie.frameChanged.connect(self._on_movie_frame)
            self.movie = movie
            movie.start()
            self._sync_movie()
        else:
            self.hero = self.static
            self.update()
        self.live_button.set_active(self.movie is not None)
        self._update_live_button()

    def _update_live_button(self):
        if self.movie:
            tip = "Вернуть обычный фон"
        elif self.live_path:
            tip = "Включить живой фон"
        else:
            tip = "Включить живой фон — он скачается из SteamGridDB"
        if self.live_count > 1:
            tip += f"\nВариантов в SteamGridDB: {self.live_count} — наведите, чтобы листать"
        self.live_button.set_tip(tip)
        self._update_variant_bar()

    def _update_variant_bar(self):
        """Выбор варианта живого фона раскрывается при наведении (и пока качается следующий вариант), когда
        живой фон включён и вариантов больше одного."""
        busy = self.live_button.progress is not None
        self.live_button.set_state(self.live_index, self.live_count, self.live_chosen)
        self.live_button.set_expandable(self.live_count > 1 and not self.live_button.isHidden() and (
            self.movie is not None or (busy and self.live_path is not None)))

    def hold_movie(self, held):
        """Поставить живой фон на паузу (трейлер поверх) или продолжить."""
        self._movie_held = held
        self._sync_movie()

    def _sync_movie(self):
        if self.movie and self.movie.state() != QMovie.NotRunning:
            self.movie.setPaused(self._movie_held or not self.isVisible())

    def _stop_movie(self):
        if self.movie:
            self.movie.stop()
            self.movie.setFileName("")  # Qt держит файл открытым — без этого Windows не даст его удалить
            self.movie.deleteLater()
            self.movie = None

    def _on_movie_frame(self, _frame):
        self.hero = self.movie.currentPixmap()
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_art_buttons()

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_movie()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._sync_movie()  # страницу игры не видно — кадры не крутим

    def set_logo(self, pixmap):
        self.logo = pixmap
        self.update()

    def play_intro(self):
        self.intro_anim.stop()
        self.intro = 0.0
        self.intro_anim.start()

    def _set_intro(self, value):
        self.intro = value
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        w, h = self.width(), self.height()
        painter.setOpacity(self.intro)

        if self.hero:
            # Рисуем фон в отдельный слой и «стираем» его низ градиентом — так он растворяется в окне
            ratio = self.devicePixelRatioF()
            layer = QPixmap(round(w * ratio), round(h * ratio))
            layer.setDevicePixelRatio(ratio)
            layer.fill(Qt.transparent)
            p = QPainter(layer)
            p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
            clip = QPainterPath()
            clip.addRoundedRect(QRectF(0, 0, w, h), 12, 12)
            p.setClipPath(clip)
            scale = max(w / self.hero.width(), h / self.hero.height())  # заполняем целиком, лишнее обрезаем
            sw, sh = self.hero.width() * scale, self.hero.height() * scale
            p.drawPixmap(QRectF((w - sw) / 2, (h - sh) / 2, sw, sh), self.hero, QRectF(self.hero.rect()))
            fade = QLinearGradient(0, 0, 0, h)
            fade.setColorAt(0.0, QColor(0, 0, 0, 255))
            fade.setColorAt(0.55, QColor(0, 0, 0, 255))
            fade.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.setCompositionMode(QPainter.CompositionMode_DestinationIn)
            p.fillRect(QRectF(0, 0, w, h), fade)
            p.end()
            painter.drawPixmap(0, 0, layer)

        # Логотип или название — по центру, под кнопкой ▶, в рамке одного размера для всех игр.
        # При появлении слегка всплывают.
        box = self._logo_box().translated(0, (1 - self.intro) * 20)
        if self.logo:
            scale = min(box.width() / self.logo.width(), box.height() / self.logo.height(), self.LOGO_MAX_UPSCALE)
            lw, lh = self.logo.width() * scale, self.logo.height() * scale
            target = QRectF(box.center().x() - lw / 2, box.center().y() - lh / 2, lw, lh)
            painter.drawPixmap(target, self.logo, QRectF(self.logo.rect()))
        elif self.title:
            font = QFont(self.font())
            font.setPixelSize(max(26, min(round(h * 0.11), 48)))
            font.setBold(True)
            painter.setFont(font)
            flags = Qt.AlignCenter | Qt.TextWordWrap
            if self.hero:
                painter.setPen(QColor(0, 0, 0, 150))
                painter.drawText(box.translated(2, 2), flags, self.title)
                painter.setPen(QColor(255, 255, 255))
            else:
                painter.setPen(QColor(255, 255, 255) if isDarkTheme() else QColor(0, 0, 0))
            painter.drawText(box, flags, self.title)

        if self.has_trailer:
            center, r = self._play_center(), self.PLAY_RADIUS * (1.08 if self.play_hover else 1.0)
            painter.setPen(QPen(QColor(255, 255, 255, 200), 2))
            painter.setBrush(themeColor() if self.play_hover else QColor(0, 0, 0, 140))
            painter.drawEllipse(center, r, r)
            painter.setPen(Qt.NoPen)
            painter.setBrush(WHITE)
            s = r * 0.42  # треугольник чуть смещён вправо — так он выглядит по центру
            painter.drawPolygon(QPolygonF([QPointF(center.x() - s * 0.7, center.y() - s),
                                           QPointF(center.x() - s * 0.7, center.y() + s),
                                           QPointF(center.x() + s, center.y())]))


# Имена из других частей ui: их подставляет ui/__init__.py, когда загружены все части (части
# ссылаются друг на друга). Импорт ниже — только для подсказок редактора
if TYPE_CHECKING:
    from .player import fluent_icon
    from .game_widgets import WHITE
