"""Страница «Саундтреки».

Часть пакета ui (раньше — один файл MySteamRandomApp.py)."""

from typing import TYPE_CHECKING
import os
import re
import time
from PySide6.QtCore import QEasingCurve, QEvent, QRect, QSize, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QFontMetrics, QIcon, QImage, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QListWidgetItem, QSizePolicy, QVBoxLayout, QWidget
from qfluentwidgets import (
    Action, BodyLabel, CaptionLabel, FluentIcon as FIF, ListWidget, MessageBoxBase, PrimaryPushButton,
    PrimaryToolButton, PushButton, RoundMenu, Slider, StrongBodyLabel, SubtitleLabel, TitleLabel,
    TransparentPushButton, TransparentToolButton, isDarkTheme
)
import core

from ._base import QWebEngineView, Timing, Worker

class AlbumBackdrop(QWidget):
    """Размытая обложка играющего альбома за списком его треков.

    К списку альбомов слева и к плееру снизу картинка плавно растворяется, при смене альбома —
    плавно перетекает в новую. Сам виджет лежит под остальными и не мешает кликам.
    """

    LEFT_FADE = 160  # ширина перехода к списку альбомов
    BOTTOM_FADE = 90  # и к плееру
    FADE_MS = 450

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.path = None
        self._source = QImage()  # размытая картинка, ещё не растянутая под размер
        self._frame = self._previous = QPixmap()
        self._previous_opacity = 0.0
        self.opacity = 0.0
        self.animation = QVariantAnimation(self)
        self.animation.setDuration(self.FADE_MS)
        self.animation.setEasingCurve(QEasingCurve.OutCubic)
        self.animation.valueChanged.connect(self._on_step)

    def set_image(self, path):
        """Показать обложку path (None — спрятать)."""
        if path == self.path:
            return
        self._previous, self._previous_opacity = self._frame, self.opacity
        self.path = path
        self._source = self._blurred(path) if path else QImage()
        self._frame = self._compose()
        self.animation.stop()
        self.animation.setStartValue(0.0)
        self.animation.setEndValue(1.0 if not self._frame.isNull() else 0.0)
        self.opacity = 0.0
        self.animation.start()

    @staticmethod
    def _blurred(path):
        blurred = core.blurred_cover(path)
        if not blurred:
            return QImage()
        width, height, data = blurred
        return QImage(data, width, height, width * 3, QImage.Format_RGB888).copy()  # copy — данные не наши

    def _on_step(self, value):
        self.opacity = value
        self.update()

    def _compose(self):
        """Картинка под нынешний размер: размытие, затемнение под тему и плавные края."""
        if self._source.isNull() or self.width() < 2 or self.height() < 2:
            return QPixmap()
        ratio = self.devicePixelRatioF()
        size = QSize(round(self.width() * ratio), round(self.height() * ratio))
        image = self._source.scaled(size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        frame = QPixmap(size)
        frame.fill(Qt.transparent)
        painter = QPainter(frame)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.drawImage(QRect(0, 0, size.width(), size.height()), image,
                          QRect((image.width() - size.width()) // 2, (image.height() - size.height()) // 3,
                                size.width(), size.height()))
        # Подложка не должна спорить с текстом: в тёмной теме притемняем, в светлой — высветляем
        painter.fillRect(frame.rect(), QColor(0, 0, 0, 120) if isDarkTheme() else QColor(255, 255, 255, 150))
        painter.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        left = QLinearGradient(0, 0, self.LEFT_FADE * ratio, 0)
        left.setColorAt(0, QColor(0, 0, 0, 0))
        left.setColorAt(1, QColor(0, 0, 0, 255))
        painter.fillRect(frame.rect(), left)
        bottom = QLinearGradient(0, size.height() - self.BOTTOM_FADE * ratio, 0, size.height())
        bottom.setColorAt(0, QColor(0, 0, 0, 255))
        bottom.setColorAt(1, QColor(0, 0, 0, 0))
        painter.fillRect(frame.rect(), bottom)
        painter.end()
        frame.setDevicePixelRatio(ratio)
        return frame

    def refresh(self):
        """Размер или тема поменялись — перерисовать."""
        self._frame = self._compose()
        self._previous = QPixmap()
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.refresh()

    def paintEvent(self, event):
        painter = QPainter(self)
        if not self._previous.isNull() and self.opacity < 1:
            painter.setOpacity(self._previous_opacity * (1 - self.opacity))
            painter.drawPixmap(0, 0, self._previous)
        if not self._frame.isNull():
            painter.setOpacity(self.opacity)
            painter.drawPixmap(0, 0, self._frame)


def disk_size_text(size):
    """Размер на диске по-русски: «1,4 ГБ», «230 МБ»."""
    return (f"{size / 1024 ** 3:.1f} ГБ" if size >= 1024 ** 3 else f"{size / 1024 ** 2:.0f} МБ").replace(".", ",")


class RemoveAlbumDialog(MessageBoxBase):
    """«Удалить с ПК» для скачанного саундтрека. Steam запущен — удаляет сам Steam (он спросит и уберёт всё),
    закрыт — программа кладёт папку альбома в Корзину. choice: "steam" | "trash"."""

    def __init__(self, parent, album, owner_name=None):
        super().__init__(parent)
        self.choice = None
        steam_on = core.steam_running()
        can_steam = bool(album.get("appid")) and bool(core.find_steam_dir())
        self.viewLayout.addWidget(SubtitleLabel("Удалить саундтрек с ПК?", self))
        size = core.folder_size(album["folder"])
        name = BodyLabel(f"«{album['name']}» — треков: {len(album['tracks'])}, освободится {disk_size_text(size)}.", self)
        name.setWordWrap(True)
        self.viewLayout.addWidget(name)
        lines = []
        if owner_name is not None:
            lines.append((f"Этот альбом скачал аккаунт {owner_name}. Вернуть его сможет только этот аккаунт "
                          "(бесплатные саундтреки — любой).", True))
        elif album.get("appid"):
            lines.append(("Он останется в вашей библиотеке Steam: скачать заново можно в любой момент — "
                          "он появится в «Куплены, но не скачаны».", False))
        if steam_on and can_steam:
            lines.append(("Steam запущен — удалит сам Steam: он спросит ещё раз и уберёт и файлы, и свою запись "
                          "об альбоме.", False))
        else:
            lines.append(("Программа переложит папку альбома в Корзину Windows — передумаете, восстановите оттуда. "
                          "Steam для этого не нужен.", False))
        for text, warning in lines:
            label = CaptionLabel(text, self)
            label.setWordWrap(True)
            if warning:
                label.setTextColor(*WARNING_TEXT)
            self.viewLayout.addWidget(label)
        self.widget.setMinimumWidth(480)

        self.yesButton.clicked.disconnect()
        if steam_on and can_steam:
            self.yesButton.setText("Удалить через Steam")
            self.yesButton.clicked.connect(lambda: self._choose("steam"))
        else:
            self.yesButton.setText("Удалить в Корзину")
            self.yesButton.clicked.connect(lambda: self._choose("trash"))
            if can_steam:  # Steam есть, но закрыт — можно и через него: он запустится
                via_steam = PushButton("Через Steam", self.buttonGroup)
                via_steam.setToolTip("Steam запустится и сам удалит альбом")
                via_steam.clicked.connect(lambda: self._choose("steam"))
                self.buttonLayout.insertWidget(1, via_steam, 1, Qt.AlignVCenter)
        self.cancelButton.setText("Отмена")

    def _choose(self, choice):
        self.choice = choice
        self.accept()


class MusicPage(QWidget):
    """Вкладка «Саундтреки»: слева — скачанные и купленные саундтреки Steam,
    справа — треки выбранного альбома, внизу — плеер. Встроенная тема и своя музыка — в «Настройках».

    Двойной клик по альбому или треку — слушать. Скачанные саундтреки ищутся в фоне при запуске,
    а «Синхронизировать со Steam» показывает и купленные, но не скачанные — их можно скачать отсюда.
    """

    LIST_ICON = 44  # картинки альбомов в списке слева
    ALBUM_COVER = 128
    BAR_COVER = 56
    WATCH_MS = 15000  # пока Steam качает альбом, раз в 15 секунд смотрим, не появился ли он
    WATCH_LIMIT = 3600  # и бросаем через час
    RESCAN_AFTER = 10  # секунд: при открытии вкладки скачанные альбомы ищутся заново, но не чаще
    TRACK_WORDS = ("original", "soundtrack", "ost", "official", "music", "саундтрек")

    def __init__(self, window):
        super().__init__()
        self.setObjectName("musicPage")
        self.win = window
        self.music = window.music
        self.albums = []  # скачанные саундтреки Steam
        self.owned = core.cached_owned_soundtracks()  # купленные саундтреки — с прошлой синхронизации
        self._synced = core.soundtracks_synced()
        self.sources = []  # {"kind": album | store, "key", "path", "name", "caption", "image"}
        self.row_sources = []  # источник каждой строки списка слева (None — заголовок раздела)
        self.shown = None  # чьи треки показаны справа
        self.shown_tracks, self.shown_titles = [], []
        self._pixmaps = {}
        self._scanning = False
        self._scan_quiet = False
        self._last_scan = 0.0
        self._syncing = False
        self._awaiting_login = False
        # Синхронизацию может попросить и другая вкладка («Добавить игру», мастер): куда вернуться и что сделать потом
        self._after_sync = None
        self._return_page = None
        self._back_text = "К саундтрекам"
        self._ask_login = True
        self._watch = {}  # appid альбома, который попросили скачать → когда
        self._mix_started = False  # «вперемешку» с прошлого запуска уже собрано
        self._drag_value = None

        settings = window.settings
        self.backdrop = AlbumBackdrop(self)  # создаётся первым — лежит под остальными виджетами

        # Слева — саундтреки
        self.source_list = ListWidget(self)
        self.source_list.setIconSize(QSize(self.LIST_ICON, self.LIST_ICON))
        self.source_list.setFixedWidth(300)
        self.source_list.currentRowChanged.connect(self._on_source_row)
        self.source_list.itemDoubleClicked.connect(
            lambda item: self.play_source(self._source_of_row(self.source_list.row(item))))
        self.source_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.source_list.customContextMenuRequested.connect(self._show_source_menu)
        self.sync_button = PushButton("Синхронизировать со Steam", self, FIF.SYNC)
        self.sync_button.setToolTip("Найти скачанные саундтреки и узнать, какие куплены, но ещё не скачаны")
        self.sync_button.clicked.connect(lambda: self.sync_steam())
        self.buy_button = PushButton("Купить саундтреки", self, FIF.SHOPPING_CART)
        self.buy_button.setToolTip("Раздел саундтреков в магазине Steam — на вкладке «Браузер»")
        self.buy_button.clicked.connect(lambda: self.win.open_web(STEAM_SOUNDTRACKS_URL))
        self.watch_timer = QTimer(self)
        self.watch_timer.setInterval(self.WATCH_MS)
        self.watch_timer.timeout.connect(self._check_downloads)

        # Справа — альбом и его треки
        self.album_cover = QLabel(self)
        self.album_cover.setFixedSize(self.ALBUM_COVER, self.ALBUM_COVER)
        self.album_cover.setAlignment(Qt.AlignCenter)
        self.album_title = SubtitleLabel("", self)
        self.album_title.setWordWrap(True)
        self.album_caption = CaptionLabel("", self)
        self.album_caption.setWordWrap(True)
        self.listen_button = PrimaryPushButton("Слушать", self, FIF.PLAY)
        self.listen_button.clicked.connect(lambda: self.play_source(self.shown))
        self.game_button = PushButton("Страница игры", self, FIF.GAME)
        self.game_button.clicked.connect(self.open_game)
        self.remove_button = TransparentPushButton("Удалить с ПК", self, FIF.DELETE)
        self.remove_button.setToolTip("Удалить скачанный альбом с этого компьютера — через Steam или в Корзину")
        self.remove_button.clicked.connect(lambda: self.remove_album(self.shown))
        self.track_list = ListWidget(self)
        self.track_list.itemDoubleClicked.connect(self._on_track_double_clicked)

        # Внизу — плеер
        self.bar_cover = QLabel(self)
        self.bar_cover.setFixedSize(self.BAR_COVER, self.BAR_COVER)
        self.bar_cover.setAlignment(Qt.AlignCenter)
        self.bar_title = StrongBodyLabel("", self)
        self.bar_album = CaptionLabel("", self)
        for label in (self.bar_title, self.bar_album):
            label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)  # длинное название не раздвигает плеер
        self.shuffle_button = make_shuffle_button(self.win, self)
        self.prev_button = TransparentToolButton(PREV_ICON, self)
        self.prev_button.setToolTip("Предыдущий трек (после трёх секунд — к началу трека)")
        self.prev_button.clicked.connect(self.music.prev_track)
        self.play_button = PrimaryToolButton(FIF.PLAY, self)
        self.play_button.clicked.connect(self.win.play_pause)
        self.next_button = TransparentToolButton(NEXT_ICON, self)
        self.next_button.setToolTip("Следующий трек")
        self.next_button.clicked.connect(lambda: self.music.next_track())
        self.repeat_button = make_repeat_button(self.win, self)
        self.position_label = CaptionLabel("0:00", self)
        self.seek_slider = Slider(Qt.Horizontal, self)
        self.duration_label = CaptionLabel("0:00", self)
        self.mute_button = TransparentToolButton(FIF.VOLUME, self)
        self.mute_button.clicked.connect(self.win.toggle_music)
        self.volume_slider = Slider(Qt.Horizontal, self)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(int(settings["music_volume"]))
        self.volume_slider.setFixedWidth(120)
        self.volume_slider.valueChanged.connect(self._on_volume)
        self.volume_timer = QTimer(self)  # громкость сохраняем, когда ползунок замер
        self.volume_timer.setSingleShot(True)
        self.volume_timer.setInterval(600)
        self.volume_timer.timeout.connect(lambda: core.save_settings(music_volume=self.volume_slider.value()))

        # Перемотка как у трейлера: клик — сразу, перетаскивание — когда ползунок замер
        if hasattr(self.seek_slider, "clicked"):
            self.seek_slider.clicked.connect(self.music.seek)
        self.seek_slider.sliderMoved.connect(self._on_drag)
        self.seek_slider.sliderReleased.connect(self._finish_drag)
        self.drag_timer = QTimer(self)
        self.drag_timer.setSingleShot(True)
        self.drag_timer.setInterval(250)
        self.drag_timer.timeout.connect(self._finish_drag)

        left = QVBoxLayout()
        left.setSpacing(8)
        left.addWidget(self.source_list, 1)
        left.addWidget(self.sync_button)
        left.addWidget(self.buy_button)

        # В узком окне кнопки альбома переносятся на вторую строку, а не сжимаются
        actions_box = QWidget(self)
        actions = CenteredFlowLayout(actions_box, spacing=8, center=False)
        for button in (self.listen_button, self.game_button, self.remove_button):
            actions.addWidget(button)
        self.album_actions = actions
        info = QVBoxLayout()
        info.setSpacing(4)
        info.addWidget(self.album_title)
        info.addWidget(self.album_caption)
        info.addStretch(1)
        info.addWidget(actions_box)
        header = QHBoxLayout()
        header.setSpacing(18)
        header.addWidget(self.album_cover, 0, Qt.AlignTop)
        header.addLayout(info, 1)
        right = QVBoxLayout()
        right.setSpacing(12)
        right.addLayout(header)
        right.addWidget(self.track_list, 1)

        body = QHBoxLayout()
        body.setSpacing(24)
        body.addLayout(left)
        body.addLayout(right, 1)

        now_text = QVBoxLayout()
        now_text.setSpacing(0)
        now_text.addStretch(1)
        now_text.addWidget(self.bar_title)
        now_text.addWidget(self.bar_album)
        now_text.addStretch(1)
        now = QHBoxLayout()
        now.setSpacing(12)
        now.addWidget(self.bar_cover)
        now.addLayout(now_text, 1)
        controls = QHBoxLayout()
        controls.setSpacing(4)
        controls.addStretch(1)
        for button in (self.shuffle_button, self.prev_button, self.play_button, self.next_button, self.repeat_button):
            controls.addWidget(button)
        controls.addStretch(1)
        seek = QHBoxLayout()
        seek.setSpacing(8)
        seek.addWidget(self.position_label)
        seek.addWidget(self.seek_slider, 1)
        seek.addWidget(self.duration_label)
        center = QVBoxLayout()
        center.setSpacing(2)
        center.addLayout(controls)
        center.addLayout(seek)
        volume = QHBoxLayout()
        volume.setSpacing(4)
        volume.addStretch(1)
        volume.addWidget(self.mute_button)
        volume.addWidget(self.volume_slider)
        bar = QHBoxLayout()
        bar.setSpacing(24)
        bar.addLayout(now, 3)
        bar.addLayout(center, 4)
        bar.addLayout(volume, 2)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(36, 20, 36, 20)
        layout.setSpacing(12)
        layout.addWidget(TitleLabel("Саундтреки", self))
        layout.addLayout(body, 1)
        layout.addSpacing(4)
        layout.addLayout(bar)

        self.music.trackChanged.connect(self._on_track)
        self.music.stateChanged.connect(self._on_state)
        self.music.positionChanged.connect(self._on_position)
        self.music.durationChanged.connect(self._on_duration)
        self.build_sources()
        self._on_track()
        self._on_state()

    # --- Список слева ---
    def build_sources(self):
        albums = [{"kind": "album", "key": "album:" + os.path.normcase(a["folder"]), "path": a["folder"],
                   "name": a["name"],
                   "caption": (f"Саундтрек к «{a['game_name']}»" if a.get("game_name")
                               else f"Треков: {len(a['tracks'])}"),
                   "image": a.get("image"), "album": a} for a in self.albums]
        downloaded = {a["appid"] for a in self.albums if a["appid"]}
        store = [{"kind": "store", "key": f"store:{item['appid']}", "path": "", "name": item["name"],
                  "caption": (f"Не скачан · к «{item['game_name']}»" if item.get("game_name") else "Не скачан"),
                  "image": item.get("image"), "item": item}
                 for item in self.owned if item["appid"] not in downloaded]
        self.sources = albums + store

        previous = self.shown
        self.source_list.blockSignals(True)
        self.source_list.clear()
        self.row_sources = []
        for title, group in self._album_groups(albums):
            self._add_header(title)
            for source in group:
                self._add_source_row(source)
        if not albums:
            self._add_header("   Ищу…" if self._scanning else "   Скачанных саундтреков нет")
        if store:
            self._add_header(f"Куплены, но не скачаны — {len(store)}")
            for source in store:
                self._add_source_row(source)
        self.source_list.blockSignals(False)
        # Справа остаётся тот же альбом, что был открыт, а при первом показе — тот, что играет
        target = next((s for s in self.sources if previous and s["key"] == previous["key"]), None)
        self.select_source(target or self.playing_source() or (self.sources[0] if self.sources else None))

    def _add_source_row(self, source):
        item = QListWidgetItem(f"{source['name']}\n{source['caption']}")
        pixmap = self._square(source.get("image"), self.LIST_ICON)
        if not pixmap.isNull():
            item.setIcon(QIcon(pixmap))
        else:
            item.setIcon((FIF.DOWNLOAD if source["kind"] == "store" else FIF.MUSIC).icon())
        item.setSizeHint(QSize(0, self.LIST_ICON + 14))
        if source["kind"] == "store":
            item.setToolTip("Двойной клик — скачать в Steam")
        elif self.foreign(source["album"]):
            item.setToolTip("Этот альбом скачал на этот ПК другой аккаунт Steam, не тот, что подключён к программе. "
                            "Файлы лежат на диске, поэтому слушать его можно.\n" + source["path"])
        else:
            item.setToolTip(source["path"])
        self.source_list.addItem(item)
        self.row_sources.append(source)

    def foreign(self, album):
        """Альбом скачан на этот ПК другим аккаунтом Steam (по LastOwner в его appmanifest)."""
        steam_id = self.win.my_steam_id()
        return bool(album.get("owner") and steam_id and album["owner"] != steam_id)

    def _album_groups(self, albums):
        """Скачанные — разделами по аккаунтам Steam, которые их скачали: сначала ваш, потом остальные.
        Имена аккаунтов — из клиента Steam на этом ПК; SteamID неизвестен или чужих нет — один раздел."""
        steam_id = self.win.my_steam_id()
        if not albums or not any(self.foreign(s["album"]) for s in albums):
            return [("Скачанные", albums)]
        names = core.steam_account_names()
        groups = []
        mine = [s for s in albums if not self.foreign(s["album"])]
        if mine:
            groups.append((f"Ваш аккаунт — {names.get(steam_id) or core.short_steam_id(steam_id)}", mine))
        owners = sorted({s["album"]["owner"] for s in albums if self.foreign(s["album"])},
                        key=lambda owner: (names.get(owner) or owner).casefold())
        for owner in owners:
            groups.append((f"Скачаны аккаунтом {names.get(owner) or core.short_steam_id(owner)}",
                           [s for s in albums if s["album"].get("owner") == owner]))
        return groups

    def _add_header(self, text):
        item = QListWidgetItem(text)
        item.setFlags(Qt.NoItemFlags)
        self.source_list.addItem(item)
        self.row_sources.append(None)

    def _source_of_row(self, row):
        return self.row_sources[row] if 0 <= row < len(self.row_sources) else None

    def _find_source(self, path):
        if not path:
            return None
        return next((s for s in self.sources if s["kind"] == "album" and core.same_path(s["path"], path)), None)

    def _is_current(self, source):
        """Из этого ли альбома сейчас играет трек."""
        return bool(source) and source["kind"] == "album" and core.same_path(source["path"], self.music.folder)

    def playing_source(self):
        return self._find_source(self.music.folder)

    def _square(self, path, size):
        """Квадратная картинка для списка и плеера. Широкие шапки Steam вписываем целиком, остальное обрезаем."""
        key = (path, size)
        if key not in self._pixmaps:
            pixmap = QPixmap.fromImage(QImage(path)) if path else QPixmap()  # файл мог смениться под тем же именем
            if not pixmap.isNull():
                ratio = self.devicePixelRatioF()
                side = round(size * ratio)
                if pixmap.width() > pixmap.height() * 1.3:
                    pixmap = pixmap.scaled(side, side, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                else:
                    pixmap = pixmap.scaled(side, side, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
                    pixmap = pixmap.copy((pixmap.width() - side) // 2, (pixmap.height() - side) // 2, side, side)
                pixmap.setDevicePixelRatio(ratio)
            self._pixmaps[key] = pixmap
        return self._pixmaps[key]

    def _placeholder(self, size):
        return fluent_icon("ALBUM", FIF.MUSIC).icon().pixmap(size // 2, size // 2)

    # --- Треки справа ---
    def select_source(self, source):
        row = next((i for i, s in enumerate(self.row_sources) if s is source), -1)
        self.source_list.blockSignals(True)
        self.source_list.setCurrentRow(row)
        self.source_list.blockSignals(False)
        self.show_source(source)

    def _on_source_row(self, row):
        source = self._source_of_row(row)
        if source:
            self.show_source(source)

    def show_source(self, source):
        self.shown = source
        if not source:  # саундтреков нет совсем
            self.shown_tracks, self.shown_titles = [], []
            self.track_list.clear()
            self.album_cover.hide()  # пустой значок рядом с надписью ничего не говорит
            self.album_title.setText("Саундтреков пока нет")
            self.album_caption.setText("Скачайте саундтрек в Steam или нажмите «Синхронизировать со Steam» — "
                                       "появятся и купленные, но не скачанные. Встроенная тема и своя музыка — "
                                       "в «Настройках».")
            self.listen_button.hide()
            self.game_button.hide()
            self.remove_button.hide()
            self._update_backdrop()
            return
        self.listen_button.show()
        self.album_cover.show()
        store = source["kind"] == "store"
        self.remove_button.setVisible(not store)
        if store:
            tracks, titles = [], []
        else:
            tracks = source["album"]["tracks"]
            titles = core.track_titles(tracks)
        self.shown_tracks, self.shown_titles = list(tracks), list(titles)
        self.track_list.clear()
        for _ in titles:
            self.track_list.addItem(QListWidgetItem(""))
        if store:
            hint = QListWidgetItem("Треки появятся здесь, когда Steam скачает альбом")
            hint.setFlags(Qt.NoItemFlags)
            self.track_list.addItem(hint)

        cover = self._square(source.get("image"), self.ALBUM_COVER)
        self.album_cover.setPixmap(cover if not cover.isNull() else self._placeholder(self.ALBUM_COVER))
        self.album_title.setText(source["name"])
        parts = ["Куплен в Steam, но не скачан на этот ПК"] if store else [f"Треков: {len(tracks)}"]
        album = source.get("album") or source.get("item") or {}
        if album.get("game_name"):
            parts.append(f"саундтрек к игре «{album['game_name']}»")
        self.album_caption.setText(" · ".join(parts))
        self.game_button.setVisible(bool(self._library_game(source)))
        self.listen_button.setText("Скачать в Steam" if store else "Слушать")
        self.listen_button.setIcon(FIF.DOWNLOAD if store else FIF.PLAY)
        self.listen_button.setEnabled(store or bool(tracks))
        self.album_actions.invalidate()  # кнопки появились или спрятались — перенос по строкам заново
        self._mark_tracks()
        self._update_backdrop()

    def _update_backdrop(self):
        """Размытая обложка — когда справа открыт тот альбом, что играет."""
        self.backdrop.set_image(self.shown.get("image") if self._is_current(self.shown) else None)

    def _place_backdrop(self):
        """От правого края списка альбомов до края окна и от верха до конца списка треков."""
        x = self.source_list.geometry().right() + 1
        bottom = self.track_list.geometry().bottom() + 12
        self.backdrop.setGeometry(x, 0, max(0, self.width() - x), max(0, bottom))
        self.backdrop.lower()

    def _mark_tracks(self):
        """Играющий трек — жирным и со значком ▶. Ищем по файлу: «вперемешку» номера треков другие."""
        playing = self.music.path if self._is_current(self.shown) else None
        for i, title in enumerate(self.shown_titles):
            item = self.track_list.item(i)
            if not item:
                break
            current = playing is not None and self.shown_tracks[i] == playing
            font = item.font()
            font.setBold(current)
            item.setFont(font)
            item.setText(("▶   " if current else f"{i + 1}.   ") + title)

    def _on_track_double_clicked(self, item):
        track = self.track_list.row(item)
        if 0 <= track < len(self.shown_tracks):
            self.play_source(self.shown, start=self.shown_tracks[track])

    def _library_game(self, source):
        appid = (source.get("album") or source.get("item") or {}).get("game")
        return next((g for g in self.win.library.games if g.get("appid") == appid), None) if appid else None

    def open_game(self):
        game = self._library_game(self.shown) if self.shown else None
        if game:
            self.win.library_page.open_page(game)

    # --- Удаление скачанного альбома ---
    REMOVE_RECHECKS = (5, 15, 30, 60)  # секунд: Steam удаляет альбом после своего вопроса — смотрим, когда исчезнет

    def _show_source_menu(self, pos):
        item = self.source_list.itemAt(pos)
        source = self._source_of_row(self.source_list.row(item)) if item else None
        if not source:
            return
        self.select_source(source)
        menu = RoundMenu(parent=self)
        store = source["kind"] == "store"
        listen = Action(FIF.DOWNLOAD if store else FIF.PLAY, "Скачать в Steam" if store else "Слушать", menu)
        listen.triggered.connect(lambda: self.play_source(source))
        menu.addAction(listen)
        if self._library_game(source):
            game = Action(FIF.GAME, "Страница игры", menu)
            game.triggered.connect(self.open_game)
            menu.addAction(game)
        if not store:
            menu.addSeparator()
            remove = Action(FIF.DELETE, "Удалить с ПК", menu)
            remove.triggered.connect(lambda: self.remove_album(source))
            menu.addAction(remove)
        menu.exec(self.source_list.viewport().mapToGlobal(pos))

    def remove_album(self, source):
        """«Удалить с ПК»: через Steam (он запущен) или в Корзину (Steam закрыт). Купленный альбом остаётся
        на аккаунте — после удаления он появится в «Куплены, но не скачаны»."""
        if not source or source["kind"] != "album":
            return
        album = source["album"]
        owner = None
        if self.foreign(album):
            owner = core.steam_account_names().get(album["owner"]) or core.short_steam_id(album["owner"])
        dialog = RemoveAlbumDialog(self.win, album, owner)
        core.log.info("Открыто окно «Удалить саундтрек» для «%s»", album["name"])
        accepted = dialog.exec()
        choice = dialog.choice
        dialog.deleteLater()
        if not accepted or not choice:
            return
        if choice == "steam":
            self._remove_via_steam(album)
            return
        if core.steam_running() and album.get("appid"):  # Steam успели запустить, пока было открыто окно
            notify("warning", self.win, "Steam запущен",
                   "Пока Steam работает, удалять альбом в обход него нельзя — он может скачать его заново. "
                   "Нажмите «Удалить с ПК» ещё раз: удалит сам Steam.", 7000)
            return
        self._release_album(album)
        worker = Worker(core.remove_soundtrack, dict(album), parent=self)
        worker.finished.connect(lambda _: self._on_album_removed(album))
        worker.failed.connect(lambda message: self._on_remove_failed(album, message))
        worker.start()

    def _release_album(self, album):
        """Играет трек из этого альбома — переключаемся на встроенную тему, иначе Windows не отдаст файл."""
        if self.music.release(album["folder"]):
            if core.same_path(core.load_settings()["music_path"], album["folder"]):
                core.save_settings(music_path="")
            notify("info", self.win, "Музыка переключена на встроенную тему",
                   f"Играл трек из «{album['name']}», а его удаляют.")

    def _remove_via_steam(self, album):
        url = f"steam://uninstall/{album['appid']}"
        core.log.info("Удалить саундтрек «%s» через Steam: %s", album["name"], url)
        self._release_album(album)
        Worker(core.open_url, url, parent=self).start()  # Steam может отвечать несколько секунд
        for seconds in self.REMOVE_RECHECKS:
            QTimer.singleShot(seconds * 1000, lambda: self.reload_soundtracks(quiet=True))
        notify("info", self.win, "Steam спросит, удалить ли альбом",
               f"«{album['name']}». Когда Steam его удалит, альбом сам пропадёт из списка.", 7000)

    def _on_album_removed(self, album):
        self.reload_soundtracks()
        text = "Вернуть его можно из Корзины Windows."
        if album.get("appid") in {item["appid"] for item in self.owned}:
            text += " Он остался на аккаунте — теперь он в «Куплены, но не скачаны», скачать заново можно оттуда."
        notify("success", self.win, "Саундтрек удалён в Корзину", f"«{album['name']}». {text}", 7000)

    def _on_remove_failed(self, album, message):
        core.log.warning("Саундтрек «%s» не удалился: %s", album["name"], message)
        notify("error", self.win, "Не удалось удалить саундтрек",
               f"«{album['name']}»: {message}\nПодробности — на вкладке «Логи».", 8000)
        self.reload_soundtracks(quiet=True)

    # --- Что играет ---
    def play_source(self, source, start=None):
        if not source:
            return
        if source["kind"] == "store":
            self.download(source["item"])
            return
        core.save_settings(music_path=source["path"])
        album = {"name": source["name"], "image": source.get("image")}
        self.music.play(source["path"], start=start, album=album,
                        entries=self.library_entries(self.music.shuffle_mode))
        if not self.music.enabled:
            self.win.set_music_enabled(True)

    def library_entries(self, mode):
        """Треки для «вперемешку»: скачанные саундтреки, а для «вся музыка» — ещё и своя музыка из «Настроек».
        Встроенная тема не входит никогда."""
        if mode == "off":
            return None
        entries = []
        folders = [(a["folder"], a["tracks"], {"name": a["name"], "image": a.get("image")}) for a in self.albums]
        custom = core.load_settings().get("music_custom", "")
        if mode == "all" and custom and os.path.exists(custom) and not any(
                core.same_path(custom, folder) for folder, _, _ in folders):
            tracks = self.music._source_tracks(custom)
            folders.append((custom, tracks, self.music._default_album(custom)))
        for folder, tracks, album in folders:
            album = dict(album, folder=folder)
            for path, title in zip(tracks, core.track_titles(tracks)):
                entries.append({"path": path, "title": title, "album": album})
        return entries

    def play_album(self, album):
        """Саундтрек с карточки игры. Уже играет — просто снимаем с паузы."""
        source = self._find_source(album["folder"])
        if not source:
            return
        if self._is_current(source) and self.music.enabled:
            self.music.set_paused(False)
        else:
            self.play_source(source)

    def album_for_game(self, game):
        """Скачанный саундтрек игры: по ссылке со страницы альбома в магазине, а без неё — по названию."""
        appid = game.get("appid")
        if appid:
            for album in self.albums:
                if album.get("game") == appid:
                    return album
        name = game["name"].casefold()
        for album in self.albums:
            if album.get("game"):
                continue  # альбом точно от другой игры
            title = album["name"].casefold()
            if title.startswith(name) and title[len(name):].lstrip(" -:–—").startswith(self.TRACK_WORDS):
                return album
        return None

    def owned_for_game(self, game):
        """Купленный, но не скачанный саундтрек игры — известен после «Синхронизировать со Steam»."""
        appid = game.get("appid")
        if not appid:
            return None
        downloaded = {a["appid"] for a in self.albums if a["appid"]}
        return next((item for item in self.owned if item.get("game") == appid and item["appid"] not in downloaded),
                    None)

    def download(self, item):
        """Окно скачивания в Steam. Пока альбом качается, проверяем папки Steam и сами показываем его."""
        url = f"steam://install/{item['appid']}"
        if not self.win.confirm_steam_account("скачает саундтрек"):
            return
        core.log.info("Скачать саундтрек «%s»: %s", item["name"], url)
        Worker(core.open_url, url, parent=self).start()  # Steam может отвечать несколько секунд
        self._watch[item["appid"]] = time.monotonic()
        self.watch_timer.start()
        notify("info", self.win, "Steam откроет окно скачивания",
               f"«{item['name']}». Когда альбом скачается, он сам появится на вкладке «Саундтреки».", 6000)

    def expect_install(self, appid):
        """Из встроенного браузера в Steam ушла установка. Саундтрек ли это, узнаём у магазина в фоне:
        если да — возвращаемся на эту вкладку и ждём альбом на диске, как при «Скачать в Steam»."""
        worker = Worker(core.store_items, [appid], parent=self)
        worker.finished.connect(lambda items: self._on_install_kind(appid, items))
        worker.start()

    def _on_install_kind(self, appid, items):
        item = items.get(appid) or {}
        if item.get("type") != core.STORE_TYPE_MUSIC:
            return  # игра или дополнение — их ждать здесь незачем
        name = item.get("name") or "Саундтрек"
        core.log.info("Из встроенного браузера скачивается саундтрек «%s» (%s) — возвращаюсь к «Саундтрекам»",
                      name, appid)
        self._watch[appid] = time.monotonic()
        self.watch_timer.start()
        self.win.switchTo(self)
        notify("info", self.win, "Саундтрек скачивается в Steam",
               f"«{name}». Когда Steam его скачает, он сам появится в этом списке.", 7000)

    def _on_track(self):
        music = self.music
        several = len(music.tracks) > 1
        for button in (self.prev_button, self.next_button, self.repeat_button):
            button.setEnabled(several)
        self.seek_slider.setValue(0)
        self.position_label.setText("0:00")
        self._on_duration(music.duration())
        self._refresh_bar()
        # Саундтрек включили с карточки игры — пусть вкладка откроется на нём
        playing = self.playing_source()
        if playing and not self.isVisible() and playing is not self.shown:
            self.select_source(playing)
        else:
            self._mark_tracks()
            self._update_backdrop()
        for row, source in enumerate(self.row_sources):
            item = self.source_list.item(row)
            if source and item:
                font = item.font()
                font.setBold(self._is_current(source))
                item.setFont(font)

    def _refresh_bar(self):
        music = self.music
        cover = self._square(music.album.get("image"), self.BAR_COVER)
        self.bar_cover.setPixmap(cover if not cover.isNull() else self._placeholder(self.BAR_COVER))
        self._elide(self.bar_title, music.title or "Музыка не выбрана")
        self._elide(self.bar_album, music.album.get("name", ""))

    @staticmethod
    def _elide(label, text):
        label.setText(QFontMetrics(label.font()).elidedText(text, Qt.ElideRight, max(60, label.width())))
        label.setToolTip(text)

    def _on_state(self):
        music = self.music
        self.play_button.setIcon(FIF.PAUSE if music.playing else FIF.PLAY)
        self.play_button.setToolTip("Пауза" if music.playing else "Слушать")
        self.mute_button.setIcon(FIF.VOLUME if music.enabled else FIF.MUTE)
        self.mute_button.setToolTip("Выключить музыку" if music.enabled else "Включить музыку")
        refresh_shuffle_button(self.shuffle_button, music.shuffle_mode)
        refresh_repeat_button(self.repeat_button, music.repeat_one)

    def _on_position(self, position):
        if self._drag_value is not None or self.seek_slider.isSliderDown():
            return  # ползунок сейчас тянут — не перебиваем его
        self.seek_slider.setValue(position)
        self.position_label.setText(format_ms(position))

    def _on_duration(self, duration):
        self.seek_slider.setRange(0, max(duration, 0))
        self.duration_label.setText(format_ms(duration))

    def _on_drag(self, value):
        self._drag_value = value
        self.position_label.setText(format_ms(value))
        self.drag_timer.start()

    def _finish_drag(self):
        self.drag_timer.stop()
        if self._drag_value is None:
            return
        value, self._drag_value = self._drag_value, None
        self.music.seek(value)

    def _on_volume(self, value):
        self.music.set_volume(value)
        self.volume_timer.start()

    # --- Саундтреки Steam ---
    def reload_soundtracks(self, quiet=False):
        """Скачанные альбомы — с диска. quiet — проверка в фоне: без надписей и без записи в лог."""
        if self._scanning:
            return
        self._scanning, self._scan_quiet = True, quiet
        self._last_scan = time.monotonic()
        self._scan_timing = None if quiet else Timing("поиск саундтреков")  # фоновые проверки не меряем
        worker = Worker(core.find_soundtracks, not quiet, parent=self)
        worker.finished.connect(self._on_soundtracks_found)
        worker.failed.connect(self._on_scan_failed)
        worker.start()

    @staticmethod
    def _albums_key(albums):
        return [(a["folder"], len(a["tracks"])) for a in albums]

    def _on_soundtracks_found(self, albums):
        if self._scan_timing:
            self._scan_timing.mark(f"на диске {len(albums)}")
        self._check_watched(albums)
        if self._scan_quiet and self._albums_key(albums) == self._albums_key(self.albums):
            self._finish_scan()  # ничего не изменилось — список не перерисовываем
            return
        # Картинки и игры уже известных альбомов сохраняем, пока магазин отвечает про новые
        known = {a["folder"]: a for a in self.albums}
        for album in albums:
            old = known.get(album["folder"], {})
            for key in ("game", "game_name", "image"):
                if key in old:
                    album[key] = old[key]
        self.albums = albums
        if not albums:
            self._finish_scan()  # до перерисовки: иначе в пустом списке так и висело бы «Ищу…»
            self.build_sources()
            self._refresh_game_page()
            return
        self.build_sources()
        self._sync_album_info()
        # Картинки и привязка к играм — из магазина Steam и кэша клиента Steam, тоже в фоне
        worker = Worker(core.soundtrack_details, [dict(a) for a in albums], parent=self)
        worker.finished.connect(self._on_soundtrack_details)
        worker.failed.connect(self._on_scan_failed)
        worker.start()

    def _on_soundtrack_details(self, albums):
        self.albums = albums
        self._finish_scan()
        self.build_sources()
        self._sync_album_info()
        self._sync_mix()
        self._refresh_game_page()

    def _sync_mix(self):
        """Саундтреки нашлись — «вперемешку» получает их. При запуске программы, если «вперемешку»
        было включено, подборка собирается здесь: до этого плеер знает только альбом из настроек."""
        mode = self.music.shuffle_mode
        if mode == "off":
            return
        entries = self.library_entries(mode)
        if self.music.mixed:
            self.music.update_mix(entries)
        elif not self._mix_started and entries:
            self._mix_started = True
            self.music.set_shuffle_mode(mode, entries)

    def _on_scan_failed(self, message):
        core.log.warning("Саундтреки Steam не прочитались: %s", message)
        self._finish_scan()
        self.build_sources()

    def _finish_scan(self):
        self._scanning = False
        timing, self._scan_timing = getattr(self, "_scan_timing", None), None
        if timing:
            timing.done("обложки и игры")

    def _refresh_game_page(self):
        game_page = self.win.home_page.game_page
        if game_page.game:
            game_page.update_buttons()  # на открытой карточке может появиться «Слушать» или «Скачать саундтрек»

    def _sync_album_info(self):
        """Название альбома и картинка в плеере — как в списке, а не просто имя папки."""
        playing = self.playing_source()
        if playing and playing["kind"] == "album":
            self.music.set_album(playing["path"], {"name": playing["name"], "image": playing.get("image")})

    # --- Купленные саундтреки ---
    def sync_steam(self, after=None, back_text=None, return_page=None, ask=True, done_text=None):
        """Скачанные альбомы — с диска, купленные — из магазина Steam (нужен вход во встроенном браузере).

        after() — что сделать, когда синхронизация закончится (как угодно: успех, отказ, ошибка); return_page —
        куда вернуться после входа в магазин; ask=False — не спрашивать «Войти?», об этом уже спросили;
        done_text — что сказать, когда вход в магазин прошёл (например, «продолжаю импорт»).
        """
        if after or return_page:
            self._after_sync, self._return_page = after, return_page
            self._back_text = back_text or "К саундтрекам"
            self._ask_login = ask
            self._login_text = done_text
        if self._syncing:
            return
        self.reload_soundtracks()
        if not QWebEngineView:
            notify("warning", self.win, "Покупки Steam не узнать",
                   "Для этого нужен встроенный браузер (PySide6 с QtWebEngine). Скачанные саундтреки видны и так.")
            self._finish_sync()
            return
        self._set_syncing(True, "Узнаю, что куплено…")
        reader = SteamOwnedApps(self)
        reader.finished.connect(self._on_owned_apps)
        reader.failed.connect(self._on_sync_failed)
        reader.start()

    def _finish_sync(self):
        """Синхронизация закончилась — возвращаем тому, кто её просил."""
        hide_busy(self.win)
        callback = self._after_sync
        self._after_sync, self._return_page, self._back_text = None, None, "К саундтрекам"
        self._ask_login = True
        self._login_text = None
        self._login_done = self._login_retried = False
        if callback:
            core.log.info("Синхронизация с магазином Steam закончена — возвращаюсь к тому, что её просило")
            QTimer.singleShot(0, callback)

    def _set_syncing(self, syncing, text=""):
        """Пока идёт синхронизация, её ход пишется на самой кнопке."""
        self._syncing = syncing
        self.sync_button.setEnabled(not syncing)
        self.sync_button.setText(text if syncing else "Синхронизировать со Steam")

    def _on_owned_apps(self, owned):
        if owned is None and getattr(self, "_login_done", False) and not getattr(self, "_login_retried", False):
            # Вход только что прошёл, а магазин ещё отвечает «не вошли» (так бывает первые секунды после входа
            # по QR-коду) — спрашиваем ещё раз, а не отправляем входить заново
            self._login_retried = True
            self._set_syncing(False)
            core.log.info("Магазин Steam: вход только что прошёл, а покупки ещё не отдаёт — спрошу через 3 с")
            QTimer.singleShot(3000, self.sync_steam)
            return
        if owned is None:
            hide_busy(self.win)  # дальше вопрос или браузер — ждать больше нечего
            self._set_syncing(False)
            core.log.info("Магазин Steam: вход не выполнен — предлагаю войти во встроенном браузере")
            if not getattr(self, "_ask_login", True):
                self._ask_login = True  # спросили заранее — второй раз только если вход не удастся
                self._await_store_login()
            elif confirm(self.win, "Войдите в магазин Steam",
                         "Что есть на вашем аккаунте — игры и саундтреки, — Steam показывает только тому, кто вошёл "
                         "в магазин. Вход в обычном браузере программе ничего не передаёт, поэтому войти нужно здесь, "
                         "во встроенном браузере.\n\n"
                         "Удобнее и безопаснее — по QR-коду: отсканируйте его в мобильном приложении Steam, и пароль "
                         "в программу не вводится вовсе. Вход запомнится только на этом ПК, выйти можно в «Настройках» "
                         "→ «Выйти из магазина Steam». Как только вход пройдёт, программа сама вернётся обратно.",
                         "Войти"):
                self._await_store_login()
            else:
                self._finish_sync()
            return
        self._set_syncing(True, "Ищу саундтреки среди покупок…")
        worker = Worker(core.owned_soundtracks, owned, parent=self)
        worker.finished.connect(self._on_owned_soundtracks)
        worker.failed.connect(self._on_sync_failed)
        worker.start()

    # --- Вход в магазин во встроенном браузере ---
    STORE_LOGIN_COOKIE = "steamLoginSecure"  # кука входа: Steam ставит её, когда вход прошёл

    def _await_store_login(self):
        hide_busy(self.win)  # снова нужен вход — браузер не должен оказаться под стеклом
        self._awaiting_login = True
        self._store_account = ""
        self._cookie_store = web_profile(self).cookieStore()
        self._cookie_store.cookieAdded.connect(self._on_store_cookie)
        self.win.switchTo(self.win.home_page)
        self.win.home_page.open_browser(STEAM_LOGIN_URL, self._back_text, self._back_from_login)

    def _stop_cookie_watch(self):
        store, self._cookie_store = getattr(self, "_cookie_store", None), None
        if store:
            try:
                store.cookieAdded.disconnect(self._on_store_cookie)
            except (RuntimeError, TypeError):
                pass

    def _on_store_cookie(self, cookie):
        """Появилась кука входа в магазин — вход прошёл, возвращаемся к саундтрекам сами.

        Из куки берём только номер аккаунта в её начале (чтобы сверить с подключённым). Саму куку
        программа не хранит, не пишет в лог и никуда не отправляет — она остаётся в браузере.
        """
        if not self._awaiting_login or cookie.name().data().decode("ascii", "ignore") != self.STORE_LOGIN_COOKIE:
            return
        if not cookie.domain().lstrip(".").endswith("steampowered.com"):
            return
        match = re.match(r"(\d{17})", cookie.value().data().decode("ascii", "ignore"))
        self._store_account = match.group(1) if match else ""
        self._login_done = True
        self._stop_cookie_watch()
        core.log.info("Магазин Steam: вход выполнен (SteamID %s) — возвращаюсь к саундтрекам",
                      core.short_steam_id(self._store_account))
        QTimer.singleShot(1200, self._finish_store_login)  # даём магазину дорисовать страницу после входа

    def _finish_store_login(self):
        home = self.win.home_page
        if home.browser and home.stack.currentWidget() is home.browser and home._browser_return == self._back_from_login:
            home._leave_browser()  # само вызовет _back_from_login
        elif self._awaiting_login:
            self._back_from_login()
        steam_id = self.win.my_steam_id()
        if self._store_account and steam_id and self._store_account != steam_id:
            notify("warning", self.win, "В магазин вошёл другой аккаунт",
                   f"В магазине Steam вы вошли аккаунтом {core.short_steam_id(self._store_account)}, а к программе "
                   f"подключён {core.short_steam_id(steam_id)}. Покупки будут показаны для аккаунта из магазина. "
                   f"Сменить — «Настройки» → «Выйти из магазина Steam».", 10000)
        elif self._after_sync:
            # Дальше Steam разбирает покупки (это до минуты), а на экране ничего бы не происходило —
            # показываем кружок ожидания под матовым стеклом, пока не вернём управление тому, кто просил
            show_busy(self.win, "Вход в магазин Steam выполнен",
                      getattr(self, "_login_text", None) or "Узнаю у Steam, что есть на вашем аккаунте. "
                                                            "Это может занять до минуты.")

    def _on_owned_soundtracks(self, items):
        self.owned = items
        self._synced = True
        self._set_syncing(False)
        self.build_sources()
        self._refresh_game_page()
        downloaded = {a["appid"] for a in self.albums if a["appid"]}
        missing = sum(item["appid"] not in downloaded for item in items)
        if not self._after_sync:  # синхронизацию попросила другая вкладка — итог покажет она сама
            notify("success", self.win, "Синхронизировано со Steam",
                   f"На аккаунте: {len(core.owned_apps())}. Купленных саундтреков: {len(items)}, "
                   f"из них не скачано: {missing}.")
        self._finish_sync()

    def _on_sync_failed(self, message):
        core.log.warning("Синхронизация саундтреков со Steam не удалась: %s", message)
        self._set_syncing(False)
        notify("warning", self.win, "Не удалось узнать покупки в Steam", message)
        self._finish_sync()

    def _back_from_login(self):
        self._stop_cookie_watch()  # вернулись кнопкой, не войдя, — больше не ждём
        self.win.switchTo(self._return_page or self)
        if self._awaiting_login:
            self._awaiting_login = False
            QTimer.singleShot(0, self.sync_steam)
        else:
            if not self._syncing:
                self._finish_sync()

    def forget_store_login(self):
        """«Выйти из магазина Steam»: стираем куки и кэш встроенного браузера и список покупок с прошлой синхронизации."""
        profile = web_profile(self)
        profile.cookieStore().deleteAllCookies()
        profile.clearHttpCache()
        core.forget_owned_soundtracks()
        self.owned, self._synced = [], False
        self.build_sources()
        self._refresh_game_page()
        core.log.info("Встроенный браузер: вход в магазин Steam и куки сайтов удалены")

    def _check_watched(self, albums):
        """Альбом, который попросили скачать, появился на диске — сообщаем."""
        for album in albums:
            if album["appid"] in self._watch:
                del self._watch[album["appid"]]
                notify("success", self.win, "Саундтрек скачан", f"«{album['name']}» — можно слушать.")
        if not self._watch:
            self.watch_timer.stop()

    def _check_downloads(self):
        now = time.monotonic()
        self._watch = {appid: since for appid, since in self._watch.items() if now - since < self.WATCH_LIMIT}
        if not self._watch:
            self.watch_timer.stop()
            return
        self.reload_soundtracks(quiet=True)

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self._refresh_bar)
        QTimer.singleShot(0, self._place_backdrop)
        if self._last_scan and time.monotonic() - self._last_scan > self.RESCAN_AFTER:
            self.reload_soundtracks(quiet=True)  # альбом могли скачать, пока программа была открыта

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.PaletteChange:
            self.backdrop.refresh()  # тема сменилась — подложка притемняется или высветляется заново

    def resizeEvent(self, event):
        super().resizeEvent(event)
        QTimer.singleShot(0, self._place_backdrop)
        QTimer.singleShot(0, self._refresh_bar)  # название трека подрезается по ширине плеера


# Имена из других частей ui: их подставляет ui/__init__.py, когда загружены все части (части
# ссылаются друг на друга). Импорт ниже — только для подсказок редактора
if TYPE_CHECKING:
    from .common import confirm, hide_busy, notify, show_busy
    from .player import (
        NEXT_ICON, PREV_ICON, fluent_icon, make_repeat_button, make_shuffle_button, refresh_repeat_button,
        refresh_shuffle_button
    )
    from .dialogs import WARNING_TEXT
    from .game_widgets import CenteredFlowLayout, format_ms
    from .browser import web_profile
    from .steam_web import STEAM_LOGIN_URL, STEAM_SOUNDTRACKS_URL, SteamOwnedApps
