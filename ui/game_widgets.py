"""Части страницы игры: трейлер поверх страницы, плашки, спойлеры, достижения.

Часть пакета ui (раньше — один файл MySteamRandomApp.py)."""

from typing import TYPE_CHECKING
import math
import threading
import time
from PySide6.QtCore import QEvent, QObject, QPointF, QRect, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QColor, QFont, QFontMetrics, QImage, QLinearGradient, QPainter, QPen, QPixmap, QRadialGradient
)
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLayout, QVBoxLayout, QWidget
from qfluentwidgets import (
    CaptionLabel, FluentIcon as FIF, Slider, StrongBodyLabel, TransparentPushButton, TransparentToolButton,
    isDarkTheme, themeColor
)
import core

# --- Страница игры ----------------------------------------------------------
def format_ms(ms):
    seconds = max(ms, 0) // 1000
    return f"{seconds // 60}:{seconds % 60:02d}"


WHITE = QColor(255, 255, 255)


class OverlayBar(QWidget):
    """Полоса управления поверх видео: затемнение плавно уходит в прозрачность к середине кадра."""

    def __init__(self, parent, from_top):
        super().__init__(parent)
        self.from_top = from_top

    def paintEvent(self, event):
        painter = QPainter(self)
        gradient = QLinearGradient(0, 0, 0, self.height())
        dark, clear = QColor(0, 0, 0, 190), QColor(0, 0, 0, 0)
        gradient.setColorAt(0.0, dark if self.from_top else clear)
        gradient.setColorAt(1.0, clear if self.from_top else dark)
        painter.fillRect(self.rect(), gradient)


class StreamRelay(QObject):
    """Сигналы загрузки потока трейлера из фонового потока в окно. Первое число — номер загрузки."""

    progress = Signal(int, int, int)  # номер, высота кадра, проценты
    ready = Signal(int, str)  # номер, путь к готовому mp4
    failed = Signal(int, str)  # номер, причина
    preview = Signal(int, str)  # номер, путь к быстрому старту в низком качестве (пусто — не собрался)


class VideoOverlay(QWidget):
    """Трейлер на всю рабочую область окна (под заголовком окна), кнопки — поверх видео.

    Видео заполняет область целиком, лишние края кадра обрезаются — чёрных полос нет.
    Кнопки прячутся через пару секунд без движения мыши и появляются снова, если её сдвинуть.
    Esc или ✕ — закрыть, пробел — пауза, ← → — на 5 секунд. Адреса трейлера пробуются по очереди.
    """

    failed = Signal()  # ни один адрес не открылся
    closed = Signal()
    HIDE_CONTROLS_MS = 2500
    TOP_H, BOTTOM_H = 64, 84

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.sources, self.index, self.title = [], 0, ""
        self._drag_value = None  # куда тянут ползунок; перематываем, когда тянуть перестали
        self.stream_token = 0  # меняется при каждом новом адресе и закрытии — старая загрузка потока бросается
        self.on_hd, self.waiting_hd = False, False
        # 1080p, который готовится вторым проигрывателем, пока играет обычный mp4:
        # {"player", "audio", "item", "target" — с какого места он встанет, "ready", "tries"}
        self.hd = None
        # Быстрый старт: если обычных mp4 у трейлера нет, сначала качается самый лёгкий вариант потока —
        # за пару секунд, — и трейлер идёт им, пока готовится 1080p
        self.preview_state, self.on_preview = None, False
        self.hd_url, self.hd_state, self.hd_height, self.hd_percent = None, None, 0, 0
        self.group_len = 0
        self.relay = StreamRelay(self)
        self.relay.progress.connect(self._on_stream_progress)
        self.relay.ready.connect(self._on_stream_ready)
        self.relay.failed.connect(self._on_stream_failed)
        self.relay.preview.connect(self._on_preview)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.hide()

        # Экран загрузки: размытая картинка из шапки игры и полоса прогресса по центру.
        # load_target — сколько процентов скачано (None — сколько ждать, неизвестно, полоса «бегает»),
        # load_shown — сколько сейчас нарисовано: полоса догоняет цель плавно, а не скачками
        self.poster = QPixmap()
        self.loading = False
        self.load_text = ""
        self.load_target = None
        self.load_shown = 0.0
        self.load_started = 0.0
        self.load_timer = QTimer(self)
        self.load_timer.setInterval(16)
        self.load_timer.timeout.connect(self._tick_loading)
        self._size_logged = False

        self.view = VideoView(self)
        self.view.clicked.connect(self.toggle)
        self.view.moved.connect(self.show_controls)
        self.player, self.audio = self._make_player(self.view.item)

        # Под кнопками всегда тёмное видео, поэтому текст и значки — белые
        self.top_bar = OverlayBar(self, from_top=True)
        self.bottom_bar = OverlayBar(self, from_top=False)
        self.title_label = StrongBodyLabel("", self.top_bar)
        self.title_label.setTextColor(WHITE, WHITE)
        self.status_label = CaptionLabel("", self.top_bar)
        self.status_label.setTextColor(WHITE, WHITE)
        close_button = TransparentToolButton(FIF.CLOSE.icon(color=WHITE), self.top_bar)
        close_button.setToolTip("Закрыть (Esc). Пробел — пауза, ← → — на 5 секунд")
        close_button.clicked.connect(self.close_video)
        self.pause_button = TransparentToolButton(FIF.PAUSE.icon(color=WHITE), self.bottom_bar)
        self.pause_button.clicked.connect(self.toggle)
        self.slider = Slider(Qt.Horizontal, self.bottom_bar)
        self.time_label = CaptionLabel("0:00 / 0:00", self.bottom_bar)
        self.time_label.setTextColor(WHITE, WHITE)

        # Перемотка. Клик по полосе — сразу. Перетаскивание: пока тянут, двигаем только ползунок и время,
        # а перематываем через четверть секунды после последнего движения. Так перемотка срабатывает,
        # даже если Slider из Fluent-Widgets не присылает sliderReleased.
        if hasattr(self.slider, "clicked"):
            self.slider.clicked.connect(self.seek)
        self.slider.sliderMoved.connect(self._on_drag)
        self.slider.sliderReleased.connect(self._finish_drag)
        self.drag_timer = QTimer(self)
        self.drag_timer.setSingleShot(True)
        self.drag_timer.setInterval(250)
        self.drag_timer.timeout.connect(self._finish_drag)

        top = QHBoxLayout(self.top_bar)
        top.setContentsMargins(24, 10, 16, 0)
        top.addWidget(self.title_label, 1, Qt.AlignTop)
        top.addWidget(self.status_label, 0, Qt.AlignTop)
        top.addWidget(close_button, 0, Qt.AlignTop)
        bottom = QHBoxLayout(self.bottom_bar)
        bottom.setContentsMargins(24, 0, 24, 14)
        bottom.addWidget(self.pause_button, 0, Qt.AlignBottom)
        bottom.addWidget(self.slider, 1, Qt.AlignBottom)
        bottom.addWidget(self.time_label, 0, Qt.AlignBottom)

        self.hide_timer = QTimer(self)
        self.hide_timer.setSingleShot(True)
        self.hide_timer.setInterval(self.HIDE_CONTROLS_MS)
        self.hide_timer.timeout.connect(self._auto_hide_controls)

        win.installEventFilter(self)  # растягиваемся вместе с окном

    # --- Кнопки поверх видео ---
    def resizeEvent(self, event):
        super().resizeEvent(event)
        w, h = self.width(), self.height()
        self.view.setGeometry(0, 0, w, h)
        self.top_bar.setGeometry(0, 0, w, self.TOP_H)
        self.bottom_bar.setGeometry(0, h - self.BOTTOM_H, w, self.BOTTOM_H)
        self.top_bar.raise_()
        self.bottom_bar.raise_()

    def show_controls(self):
        self.top_bar.show()
        self.bottom_bar.show()
        self.view.viewport().unsetCursor()
        self.hide_timer.start()

    def _auto_hide_controls(self):
        # На паузе, во время загрузки и пока тянут ползунок кнопки не прячем
        bars_hovered = self.top_bar.underMouse() or self.bottom_bar.underMouse()
        if (self.player.playbackState() != QMediaPlayer.PlayingState or self.loading
                or bars_hovered or self._drag_value is not None):
            self.hide_timer.start()
            return
        self.top_bar.hide()
        self.bottom_bar.hide()
        self.view.viewport().setCursor(Qt.BlankCursor)

    def mouseMoveEvent(self, event):
        self.show_controls()
        super().mouseMoveEvent(event)

    # --- Проигрыватели ---
    def _make_player(self, item):
        """Проигрыватель для картинки item. Его сигналы слушаем, только пока он играет на экране
        (или, если это готовящийся 1080p, — своими обработчиками)."""
        player = QMediaPlayer(self)
        audio = QAudioOutput(self)
        audio.setVolume(0.8)
        player.setAudioOutput(audio)
        player.setVideoOutput(item)
        item.nativeSizeChanged.connect(lambda size: item is self.view.item and self._on_native_size(size))
        player.playbackStateChanged.connect(lambda state: player is self.player and self._on_state(state))
        player.mediaStatusChanged.connect(
            lambda status: self._route(player, self._on_status, self._on_hd_status, status))
        player.positionChanged.connect(
            lambda position: self._route(player, self._on_position, self._on_hd_position, position))
        player.durationChanged.connect(
            lambda duration: player is self.player and self.slider.setRange(0, max(duration, 0)))
        player.errorOccurred.connect(
            lambda error, message="": self._route(player, self._on_error, self._on_hd_error, error, message))
        return player, audio

    def _route(self, player, main_handler, hd_handler, *args):
        if player is self.player:
            main_handler(*args)
        elif self.hd and player is self.hd["player"]:
            hd_handler(*args)

    @staticmethod
    def _release(player, audio, item):
        """Остановить и удалить проигрыватель, который больше не показывается."""
        player.stop()
        player.setSource(QUrl())
        player.deleteLater()
        audio.deleteLater()
        item.deleteLater()

    def _drop_hd(self):
        """Бросить готовящийся 1080p (закрыли трейлер, открыли другой или файл не открылся)."""
        hd, self.hd = self.hd, None
        if hd:
            self.view.remove_item(hd["item"])
            QTimer.singleShot(0, lambda: self._release(hd["player"], hd["audio"], hd["item"]))

    def play(self, sources, title, poster=None):
        """Трейлер начинается сразу — обычным mp4 из Steam (он открывается за секунду-две, но мельче).

        Параллельно в фоне качается поток HLS в 1080p. Как только он собран в файл, второй проигрыватель
        невидимо открывает его чуть впереди текущего места, и в тот момент, когда трейлер туда доходит,
        картинка и звук переключаются на 1080p — без паузы. Уже скачанный 1080p открывается сразу.
        """
        sources = list(sources)
        self.title = title
        self.poster = poster if poster and not poster.isNull() else QPixmap()
        self.title_label.setText(f"Трейлер — {title}")
        self.status_label.setText("")
        self.stream_token += 1
        self._drop_hd()
        self.on_hd = False  # сейчас играет собранный 1080p
        self.preview_state, self.on_preview = None, False
        self.hd_url, self.hd_state, self.hd_height, self.hd_percent = None, None, 0, 0
        self.waiting_hd = False  # обычные mp4 не открылись — ждём 1080p на экране загрузки

        # Адреса идут трейлер за трейлером, у каждого HLS — перед его mp4 (см. core._movie_sources).
        # Если перед первым HLS стоит mp4 — Steam отдал этому трейлеру полноценный файл, поток не нужен.
        streams = [i for i, url in enumerate(sources) if self._is_stream(url)]
        if streams and streams[0] == 0:
            self.hd_url = sources[0]
            end = streams[1] if len(streams) > 1 else len(sources)
            group = sources[1:end]  # mp4 этого же трейлера — им и начинаем
            others = [url for url in sources[end:] if not self._is_stream(url)]  # другие трейлеры — на крайний случай
            self.sources, self.group_len = group + others, len(group)
        else:
            self.sources = [url for url in sources if not self._is_stream(url)]
            self.group_len = len(self.sources)
        self.index = 0

        self._fit()
        self._set_loading("Открываю трейлер…")
        self.show()
        self.raise_()
        self.setFocus()
        self.show_controls()
        self.win.music.set_ducked(True)

        cached = core.cached_trailer(self.hd_url) if self.hd_url else None
        if cached:
            self.hd_state = "ready"
            self._open_hd(cached)
            return
        if self.hd_url:
            self._fetch_stream(self.hd_url)
        self._try_current()

    @staticmethod
    def _is_stream(url):
        return ".m3u8" in url.split("?")[0]

    # --- Экран загрузки ---
    def _set_loading(self, text, percent=None):
        if not self.loading:
            self.loading = True
            self.load_shown = 0.0
            self.load_started = time.monotonic()
            self.view.hide()  # пока кадров нет, вместо чёрного окна — картинка игры
            self.load_timer.start()
        self.load_text = text
        if percent is not None and self.load_target is not None:
            percent = max(percent, self.load_target)  # полоса не откатывается назад
        self.load_target = percent
        self.update()

    def _stop_loading(self):
        if not self.loading:
            return
        self.loading = False
        self.load_target = None
        self.load_timer.stop()
        self.view.show()
        self.top_bar.raise_()
        self.bottom_bar.raise_()

    def _tick_loading(self):
        if self.load_target is not None:
            self.load_shown += (self.load_target - self.load_shown) * 0.12
        self.update()

    def _try_current(self):
        """Следующий обычный mp4. Кончились mp4 этого трейлера — ждём 1080p, а если и он не вышел — другие."""
        if self.index >= self.group_len and self.hd_state == "loading":
            self.waiting_hd = True
            self.on_preview = False
            self._set_loading(f"Загружаю трейлер {self.hd_height}p" if self.hd_height else "Загружаю трейлер",
                              self.hd_percent)
            if self.preview_state is None:
                self._fetch_preview(self.hd_url)  # обычных mp4 нет — начнём с лёгкого варианта потока
            return
        if self.index >= len(self.sources):
            self.close_video()
            self.failed.emit()
            return
        url = self.sources[self.index]
        core.log.info("Трейлер «%s», вариант %d из %d: %s", self.title, self.index + 1, len(self.sources), url)
        self._size_logged = False
        self.player.setSource(QUrl(url))
        self.player.play()

    def _fetch_stream(self, url):
        """Поток HLS Qt не открывает: скачиваем кусочки и склеиваем в mp4 в фоне, потом играем файл."""
        token = self.stream_token
        self.hd_state = "loading"
        core.log.info("Трейлер «%s»: в фоне качается 1080p: %s", self.title, url)

        def run():
            try:
                path = core.trailer_file(url, progress=lambda h, p: self.relay.progress.emit(token, h, p),
                                         cancelled=lambda: token != self.stream_token)
            except core.TrailerCancelled:
                return
            except Exception as e:  # noqa: BLE001 — не вышло с потоком, остаёмся на обычном mp4
                core.log.exception("Трейлер «%s»: поток не собрался", self.title)
                self.relay.failed.emit(token, str(e) or type(e).__name__)
                return
            self.relay.ready.emit(token, path)

        threading.Thread(target=run, daemon=True).start()

    def _fetch_preview(self, url):
        """Самый лёгкий вариант того же потока — им трейлер начнётся, пока качается 1080p."""
        token = self.stream_token
        self.preview_state = "loading"
        core.log.info("Трейлер «%s»: качаю быстрый старт в низком качестве", self.title)

        def run():
            try:
                path = core.trailer_file(url, cancelled=lambda: token != self.stream_token, preview=True)
            except core.TrailerCancelled:
                return
            except Exception:  # noqa: BLE001 — без быстрого старта просто ждём 1080p
                core.log.exception("Трейлер «%s»: быстрый старт не собрался", self.title)
                path = ""
            self.relay.preview.emit(token, path)

        threading.Thread(target=run, daemon=True).start()

    def _on_preview(self, token, path):
        if token != self.stream_token or not self.isVisible():
            return
        self.preview_state = "ready" if path else "failed"
        if not path or not self.waiting_hd or self.hd_state != "loading":
            return  # не собрался или 1080p уже готов — быстрый старт не нужен
        self.waiting_hd, self.on_preview = False, True
        self._size_logged = False
        core.log.info("Трейлер «%s»: начинаю с быстрого старта, 1080p подменит его без паузы", self.title)
        self.player.setSource(QUrl.fromLocalFile(path))
        self.player.play()

    def _on_stream_progress(self, token, height, percent):
        if token != self.stream_token or not self.isVisible():
            return
        self.hd_height, self.hd_percent = height, percent
        if self.waiting_hd:
            self._set_loading(f"Загружаю трейлер {height}p", percent)
        else:
            self.status_label.setText(f"{height}p загружается · {percent}%")  # видео уже идёт

    def _on_stream_ready(self, token, path):
        if token != self.stream_token or not self.isVisible():
            return
        self.hd_state = "ready"
        self.status_label.setText("")
        if not self.loading and not self.waiting_hd:
            self._prepare_hd(path)  # обычный mp4 уже идёт — подменяем его незаметно
        else:
            self._open_hd(path)  # на экране загрузки — сразу открываем 1080p

    def _open_hd(self, path):
        """Открыть собранный 1080p с начала, пока на экране загрузка."""
        self.on_hd, self.waiting_hd, self.on_preview = True, False, False
        self._size_logged = False
        core.log.info("Трейлер «%s»: открываю 1080p", self.title)
        self.player.setSource(QUrl.fromLocalFile(path))
        self.player.play()

    # --- Незаметное переключение на 1080p ---
    HD_LEAD_MS = 1200  # 1080p встаёт чуть впереди текущего места — успевает перемотаться

    def _prepare_hd(self, path):
        self._drop_hd()
        item = self.view.add_item(hidden=True)
        player, audio = self._make_player(item)
        self.hd = {"player": player, "audio": audio, "item": item, "target": None, "ready": False, "tries": 0}
        core.log.info("Трейлер «%s»: 1080p готов, готовлю переключение с %s", self.title,
                      format_ms(self.player.position()))
        player.setSource(QUrl.fromLocalFile(path))
        player.pause()  # открыть и показать кадр, но не играть

    def _aim_hd(self, playing=None):
        """Перемотать готовящийся 1080p туда, где трейлер окажется через мгновение (на паузе — туда, где он стоит)."""
        hd = self.hd
        if playing is None:
            playing = self.player.playbackState() == QMediaPlayer.PlayingState
        target = self.player.position() + (self.HD_LEAD_MS * (1 + hd["tries"]) if playing else 0)
        duration = hd["player"].duration()
        if duration > 0 and target > duration - 1000:
            core.log.info("Трейлер «%s»: почти досмотрен — остаюсь на обычном качестве", self.title)
            self._drop_hd()
            return
        hd["target"], hd["ready"] = target, False
        hd["player"].setPosition(target)
        hd["player"].pause()

    def _on_hd_status(self, status):
        if status in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia) and self.hd["target"] is None:
            self._aim_hd()

    def _on_hd_position(self, position):
        hd = self.hd
        if hd["target"] is None or abs(position - hd["target"]) > 1000:
            return
        hd["ready"] = True  # 1080p перемотался и ждёт на нужном кадре
        if self.player.playbackState() != QMediaPlayer.PlayingState:
            self._switch_to_hd()  # на паузе — переключаем сразу, кадр тот же

    def _check_hd_switch(self, position):
        """Трейлер дошёл до места, где ждёт 1080p, — переключаемся. Не успел перемотаться — целимся дальше."""
        hd = self.hd
        if not hd or hd["target"] is None or position < hd["target"]:
            return
        if hd["ready"] or hd["tries"] >= 3:
            self._switch_to_hd()
        else:
            hd["tries"] += 1
            self._aim_hd(playing=True)

    def _switch_to_hd(self):
        hd, self.hd = self.hd, None
        old = (self.player, self.audio, self.view.item)
        playing = self.player.playbackState() == QMediaPlayer.PlayingState
        old[1].setVolume(0.0)  # старый звук смолкает в тот же миг, когда вступает новый
        self.player, self.audio = hd["player"], hd["audio"]
        if playing:
            self.player.play()
        self.view.set_current(hd["item"])
        self.on_hd, self.on_preview = True, False
        self.slider.setRange(0, max(self.player.duration(), 0))
        self._on_state(self.player.playbackState())
        core.log.info("Трейлер «%s»: переключился на 1080p на %s", self.title, format_ms(self.player.position()))
        QTimer.singleShot(0, lambda: self._release(*old))  # не останавливаем проигрыватель внутри его сигнала

    def _on_hd_error(self, error, message=""):
        core.log.warning("Трейлер «%s»: 1080p не открылся: %s — остаюсь на обычном качестве",
                         self.title, message or error)
        self.hd_state = "failed"
        self._drop_hd()

    def _on_stream_failed(self, token, message):
        if token != self.stream_token or not self.isVisible():
            return
        self.hd_state = "failed"
        self.status_label.setText("")
        if self.waiting_hd:  # обычные mp4 этого трейлера тоже не открылись — пробуем остальные
            self.waiting_hd = False
            self._try_current()

    def _on_error(self, error, message=""):
        if not self.isVisible():
            return
        if self.on_hd:
            # Собранный файл не открылся — возвращаемся к обычным mp4
            core.log.warning("Трейлер «%s»: 1080p не открылся: %s", self.title, message or error)
            self.on_hd, self.hd_state = False, "failed"
        elif self.on_preview:
            # Быстрый старт не открылся — просто ждём 1080p на экране загрузки
            core.log.warning("Трейлер «%s»: быстрый старт не открылся: %s", self.title, message or error)
            self.on_preview, self.preview_state = False, "failed"
        else:
            core.log.warning("Трейлер, вариант %d не открылся: %s", self.index + 1, message or error)
            self.index += 1
        QTimer.singleShot(0, self._try_current)  # не меняем источник прямо внутри сигнала плеера

    def _on_status(self, status):
        if status in (QMediaPlayer.BufferedMedia, QMediaPlayer.LoadedMedia):
            if self.loading:
                core.log.info("Трейлер «%s» открылся (%s) за %.1f с", self.title,
                              "1080p" if self.on_hd else "быстрый старт" if self.on_preview
                              else f"вариант {self.index + 1}",
                              time.monotonic() - self.load_started)
            self._stop_loading()
        elif status == QMediaPlayer.EndOfMedia:
            self.close_video()  # досмотрели — возвращаемся на страницу игры

    def _on_native_size(self, size):
        # Размер кадра известен только после первого кадра — пишем его в лог один раз на трейлер
        if not self._size_logged and not size.isEmpty():
            self._size_logged = True
            core.log.info("Трейлер «%s»: кадр %d×%d", self.title, round(size.width()), round(size.height()))
        full_hd = size.width() >= 1920 or size.height() >= 1080
        if full_hd and not self.on_hd and not self.on_preview and self.hd_state in ("loading", "ready"):
            # Обычный mp4 уже в 1080p — качать и подменять его тем же качеством из потока незачем
            core.log.info("Трейлер «%s»: mp4 уже в 1080p, загрузку потока отменяю", self.title)
            self.stream_token += 1  # фоновая загрузка увидит это и остановится
            self.hd_state = "skipped"
            self.status_label.setText("")
            self._drop_hd()

    def _on_state(self, state):
        icon = FIF.PAUSE if state == QMediaPlayer.PlayingState else FIF.PLAY
        self.pause_button.setIcon(icon.icon(color=WHITE))
        if state != QMediaPlayer.PlayingState:
            self.show_controls()  # на паузе кнопки видны всегда

    def _on_position(self, position):
        self._check_hd_switch(position)
        position = self.player.position()  # если только что переключились на 1080p — уже его время
        if self._drag_value is not None or self.slider.isSliderDown():
            return  # ползунок сейчас тянут — не перебиваем его
        self.slider.setValue(position)
        self.time_label.setText(f"{format_ms(position)} / {format_ms(self.player.duration())}")

    def _on_drag(self, value):
        self._drag_value = value
        self.time_label.setText(f"{format_ms(value)} / {format_ms(self.player.duration())}")
        self.drag_timer.start()  # перезапуск: перемотаем, когда ползунок замрёт
        self.show_controls()

    def _finish_drag(self):
        self.drag_timer.stop()
        if self._drag_value is None:
            return
        value, self._drag_value = self._drag_value, None
        self.seek(value)

    def toggle(self):
        playing = self.player.playbackState() == QMediaPlayer.PlayingState
        if playing:
            self.player.pause()
        else:
            self.player.play()
        if self.hd and self.hd["target"] is not None:
            self._aim_hd(playing=not playing)  # 1080p ждёт там, где трейлер теперь окажется

    def seek(self, position):
        duration = self.player.duration()
        if duration <= 0:
            return
        position = max(0, min(int(position), duration - 500))
        if not self.player.isSeekable():
            core.log.warning("Трейлер «%s»: проигрыватель говорит, что перемотка недоступна, пробую всё равно",
                             self.title)
        self.player.setPosition(position)
        self.slider.setValue(position)
        if self.hd and self.hd["target"] is not None:
            self.hd["tries"] = 0
            self._aim_hd()  # перемотали — 1080p перематывается следом
        self.setFocus()  # после клика по полосе Esc и пробел снова работают

    def close_video(self):
        if not self.isVisible():
            return
        self.stream_token += 1  # бросаем загрузку потока, если она ещё идёт
        self._drop_hd()
        self._stop_loading()
        self.hide_timer.stop()
        self.drag_timer.stop()
        self._drag_value = None
        self.player.stop()
        self.player.setSource(QUrl())  # отпускаем видеопоток
        self.view.viewport().unsetCursor()
        self.hide()
        self.win.music.set_ducked(False)
        self.closed.emit()

    def _fit(self):
        top = self.win.titleBar.height()  # заголовок окна оставляем: им двигают и закрывают окно
        self.setGeometry(0, top, self.win.width(), self.win.height() - top)

    def eventFilter(self, obj, event):
        if obj is self.win and event.type() == QEvent.Resize and self.isVisible():
            self._fit()
        return False

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.close_video()
        elif event.key() == Qt.Key_Space:
            self.toggle()
        elif event.key() in (Qt.Key_Left, Qt.Key_Right):
            step = 5000 if event.key() == Qt.Key_Right else -5000
            self.seek(self.player.position() + step)
            self.show_controls()
        else:
            super().keyPressEvent(event)

    LOAD_BAR_W, LOAD_BAR_H = 420, 6
    LOAD_FROM, LOAD_TO = QColor(124, 77, 255), QColor(0, 150, 255)  # цвета значка программы

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(0, 0, 0))
        if not self.loading:
            return  # дальше рисует само видео
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        w, h = self.width(), self.height()
        t = time.monotonic() - self.load_started

        # Размытая картинка игры на всё окно, медленно и едва заметно приближается
        if not self.poster.isNull():
            zoom = 1.0 + min(t, 30) * 0.002
            scale = max(w / self.poster.width(), h / self.poster.height()) * zoom
            pw, ph = self.poster.width() * scale, self.poster.height() * scale
            painter.setOpacity(min(1.0, t / 0.4))  # мягко проявляется
            painter.drawPixmap(QRectF((w - pw) / 2, (h - ph) / 2, pw, ph), self.poster, QRectF(self.poster.rect()))
            painter.setOpacity(1.0)
        # Затемнение: в центре плотнее, чтобы надпись и полоса читались на любой картинке
        shade = QRadialGradient(QPointF(w / 2, h / 2), max(w, h) * 0.7)
        shade.setColorAt(0, QColor(0, 0, 0, 150))
        shade.setColorAt(1, QColor(0, 0, 0, 90))
        painter.fillRect(self.rect(), shade)

        bar_w = min(self.LOAD_BAR_W, w * 0.6)
        x, y = (w - bar_w) / 2, h / 2

        title_font = resized_font(self.font(), 10)
        title_font.setWeight(QFont.DemiBold)
        painter.setFont(title_font)
        painter.setPen(WHITE)
        painter.drawText(QRectF(0, y - 64, w, 40), Qt.AlignHCenter | Qt.AlignBottom,
                         QFontMetrics(title_font).elidedText(self.title, Qt.ElideRight, round(w * 0.8)))

        # Дорожка полосы и заполненная часть
        track = QRectF(x, y, bar_w, self.LOAD_BAR_H)
        radius = self.LOAD_BAR_H / 2
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(255, 255, 255, 45))
        painter.drawRoundedRect(track, radius, radius)
        if self.load_target is None:
            # Сколько ждать, неизвестно: по дорожке туда-сюда ходит отрезок
            seg = bar_w * 0.28
            phase = (math.sin(t * 2.6) + 1) / 2
            fill = QRectF(x + (bar_w - seg) * phase, y, seg, self.LOAD_BAR_H)
        else:
            fill = QRectF(x, y, max(self.LOAD_BAR_H, bar_w * self.load_shown / 100), self.LOAD_BAR_H)
        gradient = QLinearGradient(x, 0, x + bar_w, 0)
        gradient.setColorAt(0, self.LOAD_FROM)
        gradient.setColorAt(1, self.LOAD_TO)
        # Мягкое свечение под полосой
        glow = QColor(self.LOAD_TO)
        glow.setAlpha(60)
        painter.setBrush(glow)
        painter.drawRoundedRect(fill.adjusted(-2, -3, 2, 3), radius + 3, radius + 3)
        painter.setBrush(gradient)
        painter.drawRoundedRect(fill, radius, radius)

        caption_font = resized_font(self.font(), 0)
        painter.setFont(caption_font)
        painter.setPen(QColor(255, 255, 255, 200))
        caption = self.load_text
        if self.load_target is not None:
            caption += f" · {round(self.load_shown)}%"
        painter.drawText(QRectF(0, y + 18, w, 24), Qt.AlignHCenter | Qt.AlignTop, caption)


def resized_font(font, delta_px):
    """Шрифт крупнее или мельче на delta_px пикселей. Fluent задаёт размеры в пикселях, Qt по умолчанию — в пунктах."""
    font = QFont(font)
    if font.pixelSize() > 0:
        font.setPixelSize(max(font.pixelSize() + delta_px, 9))
    else:
        font.setPointSizeF(max(font.pointSizeF() + delta_px * 0.75, 7))
    return font


def clear_layout(layout):
    while layout.count():
        item = layout.takeAt(0)
        if item.widget():
            item.widget().deleteLater()


class CenteredFlowLayout(QLayout):
    """Элементы в ряд по центру; не помещаются по ширине — переносятся на следующую строку,
    и каждая строка тоже выравнивается по центру (center=False — по левому краю). Скрытые элементы пропускаются."""

    def __init__(self, parent=None, spacing=10, center=True):
        super().__init__(parent)
        self._items = []
        self._spacing = spacing
        self._center = center
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientations()

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._arrange(QRect(0, 0, width, 0), apply=False)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._arrange(rect, apply=True)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        size = QSize()
        for item in self._items:
            if not item.isEmpty():
                size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        return size + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _arrange(self, rect, apply):
        m = self.contentsMargins()
        area = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        rows, row, row_width = [], [], 0
        for item in self._items:
            if item.isEmpty():
                continue
            w = min(item.sizeHint().width(), area.width())
            needed = w if not row else row_width + self._spacing + w
            if row and needed > area.width():
                rows.append((row, row_width))
                row, row_width = [], 0
                needed = w
            row.append((item, w))
            row_width = needed
        if row:
            rows.append((row, row_width))

        y = area.y()
        for i, (row, row_width) in enumerate(rows):
            height = max(item.sizeHint().height() for item, _ in row)
            x = area.x() + ((area.width() - row_width) // 2 if self._center else 0)
            if apply:
                for item, w in row:
                    h = item.sizeHint().height()
                    item.setGeometry(QRect(x, y + (height - h) // 2, w, h))
                    x += w + self._spacing
            y += height + (self._spacing if i < len(rows) - 1 else 0)
        return y - rect.y() + m.bottom()


def centered(widget, max_width):
    """Строка, в которой виджет не шире max_width и стоит по центру; в узком окне — на всю ширину."""
    widget.setMaximumWidth(max_width)
    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    row.addStretch(1)
    row.addWidget(widget, 100)
    row.addStretch(1)
    return row


class InfoChip(QWidget):
    """Плашка с подписью и значением: «Жанры / Экшен, Приключения».
    Со ссылкой — нажимается, подсвечивается при наведении и помечена стрелкой ↗.
    Куда открыть ссылку, решает страница: сигнал linkClicked."""

    linkClicked = Signal(str)
    MAX_WIDTH = 380
    PAD_X, PAD_Y = 16, 9

    def __init__(self, caption, value, url=None, parent=None):
        super().__init__(parent)
        self.caption, self.value, self.url = caption, value, url
        self.hover = False
        self.caption_font = resized_font(self.font(), -2)
        self.value_font = QFont(self.font())
        self.value_font.setBold(True)
        if url:
            self.setCursor(Qt.PointingHandCursor)
            self.setToolTip(url if len(url) < 120 else url[:117] + "…")

    def _value_text(self):
        return self.value + ("  ↗" if self.url else "")

    def sizeHint(self):
        cap, val = QFontMetrics(self.caption_font), QFontMetrics(self.value_font)
        width = max(cap.horizontalAdvance(self.caption), val.horizontalAdvance(self._value_text())) + 2 * self.PAD_X
        return QSize(min(width + 2, self.MAX_WIDTH), cap.height() + val.height() + 2 * self.PAD_Y + 2)

    def minimumSizeHint(self):
        return QSize(80, self.sizeHint().height())

    def enterEvent(self, event):
        self.hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.hover = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if self.url and event.button() == Qt.LeftButton:
            self.linkClicked.emit(self.url)
            return
        super().mousePressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        dark = isDarkTheme()
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        active = bool(self.url) and self.hover
        fill = QColor(255, 255, 255, 30 if active else 18) if dark else QColor(255, 255, 255, 200 if active else 150)
        border = themeColor() if active else (QColor(255, 255, 255, 40) if dark else QColor(0, 0, 0, 30))
        painter.setPen(QPen(border, 1))
        painter.setBrush(fill)
        painter.drawRoundedRect(rect, 10, 10)

        width = self.width() - 2 * self.PAD_X
        cap, val = QFontMetrics(self.caption_font), QFontMetrics(self.value_font)
        painter.setFont(self.caption_font)
        painter.setPen(QColor(255, 255, 255, 150) if dark else QColor(0, 0, 0, 140))
        painter.drawText(self.PAD_X, self.PAD_Y + cap.ascent(), cap.elidedText(self.caption, Qt.ElideRight, width))
        painter.setFont(self.value_font)
        painter.setPen(themeColor() if self.url else (WHITE if dark else QColor(0, 0, 0)))
        text = val.elidedText(self._value_text(), Qt.ElideRight, width)
        if text != self._value_text() and not self.toolTip():
            self.setToolTip(self.value)  # не влезло — полное значение во всплывающей подсказке
        painter.drawText(self.PAD_X, self.PAD_Y + cap.height() + 2 + val.ascent(), text)


class Spoiler(QWidget):
    """Раскрывающийся блок: заголовок-кнопка «▸ Название», по клику показывает содержимое."""

    toggled = Signal(bool)

    def __init__(self, title, parent=None, align=Qt.AlignLeft):
        super().__init__(parent)
        self.title = title
        self.expanded = False
        self.button = TransparentPushButton("", self)
        self.button.clicked.connect(self.toggle)
        self.body = QWidget(self)
        self.body.hide()
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(0, 4, 0, 4)
        self.body_layout.setSpacing(8)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(self.button, 0, align)
        layout.addWidget(self.body)
        self._update_button()

    def set_title(self, title):
        self.title = title
        self._update_button()

    def set_expanded(self, expanded):
        if expanded == self.expanded:
            return
        self.expanded = expanded
        self.body.setVisible(expanded)
        self._update_button()
        self.toggled.emit(expanded)

    def toggle(self):
        self.set_expanded(not self.expanded)

    def _update_button(self):
        self.button.setText(("▾  " if self.expanded else "▸  ") + self.title)


class AchievementRow(QWidget):
    """Одно достижение: значок, название, описание, доля игроков и отметка, если получено."""

    ICON = 48

    def __init__(self, item, parent=None):
        super().__init__(parent)
        self.icon = QLabel(self)
        self.icon.setFixedSize(self.ICON, self.ICON)
        self.icon.setStyleSheet("background: rgba(128,128,128,40); border-radius: 6px")
        name = StrongBodyLabel(item["name"], self)
        if item["description"]:
            text = item["description"]
        elif item["hidden"]:
            text = "Скрытое достижение — описание откроется, когда вы его получите"
        else:
            text = ""
        description = CaptionLabel(text, self)
        description.setWordWrap(True)

        status = []
        if item["unlocked"]:
            status.append("✓ Получено" + (f" {time.strftime('%d.%m.%Y', time.localtime(item['unlocked_at']))}"
                                          if item["unlocked_at"] else ""))
        if item["percent"] is not None:
            status.append(f"есть у {item['percent']:.1f}% игроков".replace(".", ","))
        status_label = CaptionLabel(" · ".join(status), self)
        if item["unlocked"]:
            status_label.setTextColor(themeColor(), themeColor())

        text_column = QVBoxLayout()
        text_column.setSpacing(0)
        text_column.addWidget(name)
        if text:
            text_column.addWidget(description)
        text_column.addWidget(status_label)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        layout.addWidget(self.icon, 0, Qt.AlignTop)
        layout.addLayout(text_column, 1)

    def set_pixmap(self, pixmap):
        self.icon.setStyleSheet("")
        self.icon.setPixmap(pixmap.scaled(self.ICON, self.ICON, Qt.KeepAspectRatio, Qt.SmoothTransformation))


# Русские издания с обзорами: прямой адрес обзора узнать нельзя, поэтому ищем его поиском по сайту
REVIEW_SITES = (("StopGame", "stopgame.ru"), ("Игромания", "igromania.ru"), ("Zone of Games", "zoneofgames.ru"))

# Игра уже есть на аккаунте Steam (по последней синхронизации покупок) — в магазин идут за подарком или DLC
OWNED_STORE_TEXT = "Подарить или DLC"
OWNED_STORE_TIP = ("Игра уже есть на вашем аккаунте Steam. На её странице в магазине можно купить её в подарок "
                   "или докупить дополнения (DLC)")


def step_art(page, game, kind, step=1):
    """Значки «Фон» и «Логотип» в шапке страницы игры (Steam, порта или дисковой): другой вариант из SteamGridDB,
    step — вперёд (+1) или назад (-1). Он сохраняется вместо прежнего — при следующем открытии страницы будет он."""
    page.header.set_art_busy(kind, True)
    page._run(core.next_griddb_art, (dict(game), kind, core.griddb_key(), step),
              lambda result: _on_art_step(page, kind, result),
              lambda message: _on_art_step_failed(page, kind, message))


def _on_art_step(page, kind, result):
    page.header.set_art_busy(kind, False)
    if not result:
        notify("info", page.win, "В SteamGridDB вариантов нет",
               ("Фона" if kind == "hero" else "Логотипа") + " для этой игры там пока не выложили.", 5000)
        return
    page.header.set_art_counter(kind, result["index"], result["count"])
    pixmap = QPixmap.fromImage(QImage(result["path"]))
    if pixmap.isNull():
        return
    if kind == "hero":
        page.header.replace_hero(pixmap)
        page._run(core.make_backdrop, (result["path"],), page._on_backdrop)  # подложка страницы — из нового фона
    else:
        page.header.set_logo(pixmap)


def _on_art_step_failed(page, kind, message):
    page.header.set_art_busy(kind, False)
    notify("warning", page.win, "SteamGridDB не ответил", message.split(": ", 1)[-1], 6000)


def card_steam_id(win):
    return core.load_settings().get("steam_id") or getattr(win, "session_steam_id", "") or ""


def html_escape(text):
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# Имена из других частей ui: их подставляет ui/__init__.py, когда загружены все части (части
# ссылаются друг на друга). Импорт ниже — только для подсказок редактора
if TYPE_CHECKING:
    from .common import notify
    from .media import VideoView
