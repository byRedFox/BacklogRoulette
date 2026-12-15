"""Живой поиск названия и обложка из SteamGridDB.

Часть пакета ui (раньше — один файл MySteamRandomApp.py)."""

from typing import TYPE_CHECKING
from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QListWidgetItem, QVBoxLayout, QWidget
from qfluentwidgets import (
    FluentIcon as FIF, ListWidget, MessageBoxBase, StrongBodyLabel, SubtitleLabel, TransparentToolButton
)
import core

from ._base import Worker

# --- Живой поиск названия ---------------------------------------------------------------
class LiveSuggestions(QWidget):
    """Подсказки под полем названия: пока пишете, ниже появляются подходящие игры (из Steam или SteamGridDB).
    Ищет после паузы в наборе; ответ на устаревший запрос не показывает. Выбрали строку — сигнал picked.
    Строки set_fixed (например, название, прочитанное с диска игры) стоят первыми всегда."""

    picked = Signal(object)
    DELAY = 450  # мс после последней буквы
    MIN_CHARS = 2
    ROWS = 5

    def __init__(self, parent, edit, search, host, label):
        super().__init__(parent)
        self.edit, self.search, self.host, self.label = edit, search, host, label
        self._token = 0
        self._fixed, self._found, self._rows = [], [], []
        self._searched = False
        self.status = plain_label("", self, caption=True)
        self.status.hide()
        self.list = ListWidget(self)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.itemClicked.connect(self._on_click)
        self.list.hide()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(self.list)
        layout.addWidget(self.status)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(self.DELAY)
        self.timer.timeout.connect(self._search)
        edit.textEdited.connect(lambda _text: self.timer.start())

    def set_fixed(self, items):
        self._fixed = list(items)
        self._fill()

    def clear_found(self):
        """Выбрали строку — подсказки по набранному больше не нужны (пока снова не начнут писать)."""
        self.timer.stop()
        self._token += 1
        self._found, self._searched = [], False
        self._fill()

    def _search(self):
        term = self.edit.text().strip()
        self._token += 1
        if len(term) < self.MIN_CHARS:
            self._found, self._searched = [], False
            self._fill()
            return
        token = self._token
        self.status.setText("Ищу…")
        self.status.show()
        # Фон — от окна программы: окно с подсказками могут закрыть раньше, чем придёт ответ
        worker = Worker(self.search, term, parent=self.host)
        worker.finished.connect(lambda found: self._deliver(token, found))
        worker.failed.connect(lambda _message: self._deliver(token, []))
        worker.start()

    def _deliver(self, token, found):
        try:
            if token != self._token:
                return
            self._found, self._searched = list(found or []), True
            self._fill()
        except RuntimeError:
            pass  # окно уже закрыли

    def _fill(self):
        self.list.clear()
        self._rows = self._fixed + [item for item in self._found
                                    if all(item.get("name") != f.get("name") for f in self._fixed)]
        for item in self._rows:
            self.list.addItem(QListWidgetItem(self.label(item)))
        if self._rows:
            row = self.list.sizeHintForRow(0) if self.list.count() else 36
            self.list.setFixedHeight(max(row, 30) * min(len(self._rows), self.ROWS) + 6)
        self.list.setVisible(bool(self._rows))
        nothing = self._searched and not self._found
        self.status.setText("Ничего не нашлось — можно оставить своё название." if nothing else "")
        self.status.setVisible(nothing)

    def _on_click(self, item):
        row = self.list.row(item)
        if 0 <= row < len(self._rows):
            self.picked.emit(self._rows[row])


# --- Обложка из SteamGridDB ---------------------------------------------------------
class GriddbCoverDialog(MessageBoxBase):
    """«Обложка из SteamGridDB»: варианты обложки со стрелками и счётчиком «N / M» — как фоны и логотипы в шапке
    страницы игры. Каждый вариант сразу ставится на место обложки (его видно и на плитке за окном). «Оставить» —
    так и остаётся; «Отмена» — возвращается прежняя обложка, как была до окна (core.restore_cover).
    Пока вариант качается, окно не закрывается: иначе он лёг бы поверх уже возвращённой обложки."""

    PREVIEW = QSize(200, 300)
    changed = Signal(str)  # обложка игры сменилась — перерисовать плитки

    def __init__(self, parent, game):
        super().__init__(parent)
        self.game = dict(game)
        self.name = game["name"]
        self.key = core.griddb_key()
        self.snapshot = core.cover_snapshot(self.game)
        self.touched = False  # вариант уже ставили — по «Отмене» вернуть прежнюю обложку
        self.busy = False
        self.index = self.count = None
        self._first = True
        self._pending = None  # окно закрыли, пока качался вариант, — закроется, когда он придёт

        self.viewLayout.addWidget(SubtitleLabel("Обложка из SteamGridDB", self))
        self.viewLayout.addWidget(plain_label(f"«{self.name}»", self, caption=True))
        self.preview = QLabel(self)
        self.preview.setFixedSize(self.PREVIEW)
        self.preview.setAlignment(Qt.AlignCenter)
        self.prev_button = TransparentToolButton(FIF.LEFT_ARROW, self)
        self.prev_button.setToolTip("Предыдущий вариант (←)")
        self.prev_button.clicked.connect(lambda: self.step(-1))
        self.next_button = TransparentToolButton(FIF.RIGHT_ARROW, self)
        self.next_button.setToolTip("Следующий вариант (→)")
        self.next_button.clicked.connect(lambda: self.step(1))
        row = QHBoxLayout()
        row.setSpacing(12)
        row.addStretch(1)
        row.addWidget(self.prev_button, 0, Qt.AlignVCenter)
        row.addWidget(self.preview)
        row.addWidget(self.next_button, 0, Qt.AlignVCenter)
        row.addStretch(1)
        self.viewLayout.addLayout(row)
        self.counter = StrongBodyLabel("", self)
        self.counter.setAlignment(Qt.AlignCenter)
        self.viewLayout.addWidget(self.counter, 0, Qt.AlignHCenter)
        self.status = plain_label("", self, caption=True)
        self.viewLayout.addWidget(self.status)

        self.widget.setMinimumWidth(440)
        self.widget.setMaximumWidth(440)
        self.yesButton.setText("Оставить")
        self.cancelButton.setText("Отмена")
        self._show_cover(core.find_cover(self.name))
        QTimer.singleShot(0, lambda: self.step(1))  # сразу первый вариант — как раньше по нажатию в меню

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Left, Qt.Key_Right):
            self.step(-1 if event.key() == Qt.Key_Left else 1)
            return
        super().keyPressEvent(event)

    def _show_cover(self, path):
        image = QImage(path) if path else QImage()  # не QPixmap(path): тот же файл с новой картинкой он берёт из кэша
        if image.isNull():
            self.preview.setPixmap(QPixmap())
            self.preview.setText("Обложки нет")
            return
        ratio = self.devicePixelRatioF()
        pixmap = QPixmap.fromImage(image.scaled(self.PREVIEW * ratio, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        pixmap.setDevicePixelRatio(ratio)
        self.preview.setPixmap(pixmap)

    def _set_busy(self, busy):
        self.busy = busy
        # Вариант один — листать нечего; первый не пришёл (сайт не ответил) — стрелкой можно попробовать ещё раз
        can_step = not busy and (self.count is None or self.count > 1)
        self.prev_button.setEnabled(can_step)
        self.next_button.setEnabled(can_step)
        self.yesButton.setEnabled(not busy)
        if busy:
            self.status.setText("Загружаю вариант из SteamGridDB…")

    def step(self, step):
        if self.busy or (self.count is not None and self.count < 2 and not self._first):
            return
        self._set_busy(True)
        if self._first:  # первый раз — с записью в лог, как выглядела прежняя обложка (core.cover_from_griddb)
            worker = Worker(core.cover_from_griddb, dict(self.game), self.key, parent=self)
        else:
            worker = Worker(core.next_griddb_art, dict(self.game), "cover", self.key, step, parent=self)
        worker.finished.connect(self._on_variant)
        worker.failed.connect(self._on_failed)
        worker.start()

    def _on_variant(self, result):
        self._first = False
        if not result:
            self.count = 0
            self.counter.setText("0 / 0")
            self._set_busy(False)
            self.status.setText("В SteamGridDB вертикальной обложки для этой игры пока нет. Можно поставить свою: "
                                "правый клик по игре → «Своя обложка…».")
        else:
            self.touched = True
            self.index, self.count = result["index"], result["count"]
            self.counter.setText(f"{self.index + 1} / {self.count}")
            self._show_cover(result["path"])
            self._set_busy(False)
            self.status.setText("Других вариантов там нет." if self.count == 1 else
                                "Стрелками — другие варианты. «Оставить» — эта обложка, «Отмена» — прежняя.")
            self.changed.emit(self.name)
        self._close_pending()

    def _on_failed(self, message):
        self._set_busy(False)
        self.status.setText(message.split(": ", 1)[-1])
        self._close_pending()

    def _close_pending(self):
        if self._pending is not None:
            code, self._pending = self._pending, None
            self.done(code)

    def done(self, code):
        if self.busy:
            self._pending = code
            self.status.setText("Дожидаюсь картинки и закрою окно…")
            return
        if not code and self.touched:
            self.touched = False
            try:
                core.restore_cover(self.snapshot)
            except OSError as e:
                core.log.warning("Прежняя обложка «%s» не вернулась: %s", self.name, e)
                notify("error", self.parent(), "Прежняя обложка не вернулась", str(e))
            self.changed.emit(self.name)
        super().done(code)


# Имена из других частей ui: их подставляет ui/__init__.py, когда загружены все части (части
# ссылаются друг на друга). Импорт ниже — только для подсказок редактора
if TYPE_CHECKING:
    from .common import notify
    from .port_widgets import plain_label
