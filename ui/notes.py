"""Заметки и Скриншоты; Enter подтверждает окна с вопросами.

Часть пакета ui (раньше — один файл MySteamRandomApp.py)."""

from typing import TYPE_CHECKING
import os
import re
import time
from PySide6.QtCore import QFileSystemWatcher, QPointF, QRect, QRectF, QSize, QSizeF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QColor, QDesktopServices, QFont, QFontMetrics, QImageReader, QKeySequence, QPainter, QPixmap, QShortcut,
    QTextCharFormat, QTextCursor, QTextFormat, QTextListFormat
)
from PySide6.QtWidgets import QApplication, QFileDialog, QHBoxLayout, QLabel, QListWidgetItem, QVBoxLayout, QWidget
from qfluentwidgets import (
    CaptionLabel, FluentIcon as FIF, ListWidget, MessageBox, MessageBoxBase, PrimaryPushButton, PushButton,
    ScrollArea, StrongBodyLabel, SubtitleLabel, TextEdit, TransparentPushButton, TransparentToolButton
)
import core

class ShotThumb(QLabel):
    """Миниатюра снимка экрана в ленте записи. Файла нет (удалили из папки) — подпись вместо картинки."""

    SIZE = QSize(160, 90)
    clicked = Signal()

    def __init__(self, path, parent):
        super().__init__(parent)
        self.path = path
        self.setFixedSize(self.SIZE)
        self.setAlignment(Qt.AlignCenter)
        self.setStyleSheet("QLabel {background: rgba(128, 128, 128, 40); border-radius: 6px; color: gray}")
        if path:
            self.setText("…")
            self.setCursor(Qt.PointingHandCursor)
            self.setToolTip(f"{os.path.basename(path)} — открыть (в просмотре Del — удалить)")
        else:
            self.setText("файла нет")
            self.setToolTip("Снимок удалили из папки screenshots")

    def load(self):
        reader = QImageReader(self.path)
        size = reader.size()
        if size.isValid():
            reader.setScaledSize(size.scaled(self.SIZE, Qt.KeepAspectRatio))  # читается сразу маленьким
        image = reader.read()
        if image.isNull():
            self.setText("не открылся")
            return
        self.setPixmap(QPixmap.fromImage(image))

    def mouseReleaseEvent(self, event):
        if self.path and event.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class ShotViewer(QWidget):
    """Снимки записи во весь экран: ← → (и колесо мыши) — листать, Esc или щелчок мимо снимка — закрыть,
    кнопка вверху — открыть файл в программе просмотра Windows. Картинка читается сразу под размер экрана —
    4K-снимок не занимает лишней памяти.

    Del — удалить снимок, который на экране: по центру окно «Удалить?» (Да / Нет). Удаляет его on_delete(путь) —
    окно заметок: файл и строку в записи; ответ "" — удалён, иначе — почему нет. Потом на экране следующий снимок,
    удалили последний — просмотр закрывается."""

    BUTTON = 44

    def __init__(self, parent, paths, index, on_delete=None):
        super().__init__(parent, Qt.Window | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowModality(Qt.ApplicationModal)  # стрелки и Esc — просмотру, а не окну заметок под ним
        self.setWindowTitle("Снимки экрана")
        self.setFocusPolicy(Qt.StrongFocus)
        self.paths, self.index = list(paths), max(0, min(index, len(paths) - 1))
        self.on_delete = on_delete
        self.notice = ""  # снимок не удалился — почему; видно вместо подписи, пока не перелистнули
        self.pixmap, self._loaded = QPixmap(), None
        self.image_rect = QRectF()
        self.prev_button = self._button(FIF.LEFT_ARROW, "Предыдущий снимок (←)", lambda: self.step(-1))
        self.next_button = self._button(FIF.RIGHT_ARROW, "Следующий снимок (→)", lambda: self.step(1))
        self.close_button = self._button(FIF.CLOSE, "Закрыть (Esc)", self.close)
        self.open_button = self._button(FIF.PHOTO, "Открыть в программе просмотра Windows", self.open_external)
        for button in (self.prev_button, self.next_button):
            button.setVisible(len(self.paths) > 1)
        screen = parent.screen() if parent is not None else QApplication.primaryScreen()
        self.setGeometry(screen.geometry())
        self.showFullScreen()
        self.activateWindow()
        self.setFocus()

    def _button(self, icon, tip, handler):
        button = TransparentToolButton(icon.icon(color=WHITE), self)
        button.setFixedSize(self.BUTTON, self.BUTTON)
        button.setIconSize(QSize(20, 20))
        button.setToolTip(tip)
        button.setFocusPolicy(Qt.NoFocus)  # стрелки не должны уходить кнопкам
        button.clicked.connect(handler)
        return button

    def _load(self):
        """Снимок под размер окна; уже прочитан для этого размера — заново не читаем."""
        key = (self.index, self.width(), self.height())
        if key == self._loaded or not self.paths:
            return
        self._loaded = key
        ratio = self.devicePixelRatioF()
        reader = QImageReader(self.paths[self.index])
        reader.setAutoTransform(True)
        size = reader.size()
        room = QSize(int((self.width() - 2 * self.BUTTON - 48) * ratio), int((self.height() - 80) * ratio))
        if size.isValid() and (size.width() > room.width() or size.height() > room.height()):
            reader.setScaledSize(size.scaled(room, Qt.KeepAspectRatio))
        image = reader.read()
        self.pixmap = QPixmap.fromImage(image) if not image.isNull() else QPixmap()
        self.pixmap.setDevicePixelRatio(ratio)
        self.update()

    def step(self, step):
        if len(self.paths) > 1:
            self.index = (self.index + step) % len(self.paths)  # по кругу: после последнего — первый
            self.notice = ""
            self._load()

    def delete_current(self):
        """Del: удалить снимок на экране — после «Да» в окне по центру экрана."""
        if not self.paths or self.on_delete is None:
            return
        path = self.paths[self.index]
        name = os.path.splitext(os.path.basename(path))[0]
        if not confirm(self, "Удалить?", f"Снимок «{name}» удалится вместе с файлом.", "Да", "Нет"):
            self.setFocus()
            return
        problem = self.on_delete(path)
        self.setFocus()
        if problem:
            self.notice = f"Снимок не удалился: {problem}"
            self.update()
            return
        del self.paths[self.index]
        if not self.paths:
            self.close()  # снимков в записи больше нет
            return
        self.index %= len(self.paths)  # на его месте — следующий; удалили последний — снова первый
        self.notice, self._loaded = "", None
        for button in (self.prev_button, self.next_button):
            button.setVisible(len(self.paths) > 1)
        self._load()

    def drop_missing(self):
        """Файлы снимков удалили из папки, пока открыт просмотр, — их больше не листаем. Снимка на экране нет —
        на его месте следующий; не осталось ни одного — просмотр закрывается."""
        current = self.paths[self.index] if self.paths else None
        paths = [p for p in self.paths if os.path.isfile(p)]
        if paths == self.paths:
            return
        if not paths:
            self.close()
            return
        if current in paths:
            self.index = paths.index(current)
        else:  # на месте пропавшего — следующий из оставшихся
            self.index = sum(1 for p in self.paths[:self.index] if p in paths) % len(paths)
        self.paths = paths
        self.notice, self._loaded = "", None
        for button in (self.prev_button, self.next_button):
            button.setVisible(len(self.paths) > 1)
        self._load()
        self.update()

    def open_external(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(self.paths[self.index]))
        self.close()

    def keyPressEvent(self, event):
        key = event.key()
        if key in (Qt.Key_Left, Qt.Key_Up, Qt.Key_PageUp, Qt.Key_Backspace):
            self.step(-1)
        elif key in (Qt.Key_Right, Qt.Key_Down, Qt.Key_PageDown, Qt.Key_Space):
            self.step(1)
        elif key == Qt.Key_Home and self.paths:
            self.index = 0
            self._load()
        elif key == Qt.Key_End and self.paths:
            self.index = len(self.paths) - 1
            self._load()
        elif key == Qt.Key_Delete:
            self.delete_current()
        elif key == Qt.Key_Escape:
            self.close()
        else:
            super().keyPressEvent(event)

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta:
            self.step(-1 if delta > 0 else 1)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and not self.image_rect.contains(QPointF(event.position())):
            self.close()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        side, margin = self.BUTTON, 16
        middle = (self.height() - side) // 2
        self.prev_button.move(margin, middle)
        self.next_button.move(self.width() - side - margin, middle)
        self.close_button.move(self.width() - side - margin, margin)
        self.open_button.move(self.width() - 2 * side - margin - 8, margin)
        self._load()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(12, 12, 14))
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        if not self.pixmap.isNull():
            size = QSizeF(self.pixmap.size()) / self.pixmap.devicePixelRatio()
            self.image_rect = QRectF((self.width() - size.width()) / 2, (self.height() - 40 - size.height()) / 2,
                                     size.width(), size.height())
            painter.drawPixmap(self.image_rect, self.pixmap, QRectF(self.pixmap.rect()))
        else:
            self.image_rect = QRectF()
            painter.setPen(QColor(255, 255, 255, 170))
            painter.drawText(self.rect(), Qt.AlignCenter, "Снимок не открылся")
        if self.paths:
            caption = os.path.splitext(os.path.basename(self.paths[self.index]))[0]
            if len(self.paths) > 1:
                caption = f"{self.index + 1} / {len(self.paths)}   ·   {caption}"
            painter.setPen(QColor(255, 140, 120) if self.notice else QColor(255, 255, 255, 200))
            painter.drawText(QRect(0, self.height() - 52, self.width(), 40), Qt.AlignCenter, self.notice or caption)
        painter.end()


class NotesDialog(MessageBoxBase):
    """«Заметки и Скриншоты» игры: общий текст об игре и записи по сессиям с датой — мысли после игры, наброски
    обзора или статьи, снимки экрана. Слева — «Об игре» и записи, новые сверху; справа — редактор с простым
    оформлением и лента снимков записи.

    Всё сохраняется само (core.save_note): через секунду после правки, при переходе к другой записи и при закрытии
    окна. Пустые записи не сохраняются — нажали «Новая запись» и ничего не написали, после закрытия её не будет.
    «Удалить запись» и «Удалить скриншоты» срабатывают со второго нажатия: кнопка сначала краснеет."""

    SAVE_DELAY_MS = 1000
    DELETE_CONFIRM_MS = 3000
    LIST_WIDTH = 230
    PREVIEW_CHARS = 30
    # «Точно удалить?» — красная кнопка, одинаково заметная в светлой и тёмной теме
    DELETE_ARMED_QSS = """
        PushButton { background-color: #C42B1C; color: white; border: 1px solid #A32317; }
        PushButton:hover { background-color: #D13438; }
        PushButton:pressed { background-color: #A32317; color: rgba(255, 255, 255, 0.85); }
    """

    def __init__(self, parent, game):
        super().__init__(parent)
        self.win, self.game = parent, game
        self.note = core.load_note(game)
        self.current = None  # что в редакторе: None — «Об игре», иначе запись (словарь из note["sessions"])
        self.rows = []  # что в каждой строке списка: None — «Об игре», иначе запись
        self._opened = False  # в редакторе уже текст из заметки — можно забирать его обратно
        self.dirty = False
        self.save_failed = ""
        self._delete_armed = False
        self._shots_armed = False
        self.save_timer = QTimer(self)
        self.save_timer.setSingleShot(True)
        self.save_timer.setInterval(self.SAVE_DELAY_MS)
        self.save_timer.timeout.connect(self.save)
        self.delete_timer = QTimer(self)
        self.delete_timer.setSingleShot(True)
        self.delete_timer.setInterval(self.DELETE_CONFIRM_MS)
        self.delete_timer.timeout.connect(self._reset_delete)
        self.shots_timer = QTimer(self)
        self.shots_timer.setSingleShot(True)
        self.shots_timer.setInterval(self.DELETE_CONFIRM_MS)
        self.shots_timer.timeout.connect(self._reset_shots_delete)
        # Снимки удалили из папки screenshots, пока окно открыто, — они сразу пропадают из записей и ленты.
        # Следим только за папкой снимков этой игры (и за самой screenshots — вдруг удалили всю папку игры);
        # проводник удаляет файлы по одному — проверяем один раз, когда он закончит
        self.viewer = None
        self.shots_sync_timer = QTimer(self)
        self.shots_sync_timer.setSingleShot(True)
        self.shots_sync_timer.setInterval(300)
        self.shots_sync_timer.timeout.connect(self._sync_shots)
        self.shots_watcher = QFileSystemWatcher(self)
        self.shots_watcher.directoryChanged.connect(lambda _path: self.shots_sync_timer.start())
        self._watch_shots()

        title = SubtitleLabel(f"Заметки и Скриншоты — {game['name']}", self)
        title.setWordWrap(True)
        hint = CaptionLabel("Хранятся только на этом ПК, в папке notes рядом с программой, и сохраняются сами.", self)
        hint.setWordWrap(True)

        new_button = PrimaryPushButton("Новая запись", self, FIF.ADD)
        new_button.setToolTip("Запись с сегодняшней датой — например, мысли после игровой сессии")
        new_button.clicked.connect(self.add_session)
        self.entries = ListWidget(self)
        self.entries.setFixedWidth(self.LIST_WIDTH)
        self.entries.currentRowChanged.connect(self._on_row)
        self.delete_button = PushButton("Удалить запись", self, FIF.DELETE)
        self.delete_button.clicked.connect(self.delete_session)
        self._delete_style = self.delete_button.styleSheet()  # обычный вид кнопки — вернуть после «Точно удалить?»
        self.shots_delete_button = PushButton("Удалить скриншоты", self, FIF.DELETE)
        self.shots_delete_button.setToolTip("Снимки экрана этой записи — вместе с файлами в папке screenshots. "
                                            "Текст записи останется")
        self.shots_delete_button.clicked.connect(self.delete_shots)
        export_button = PushButton("Экспорт в .md", self, FIF.SAVE)
        export_button.setToolTip("Вся заметка одним файлом Markdown: его открывает любой редактор, "
                                 "текст легко перенести в обзор или статью")
        export_button.clicked.connect(self.export)
        left = QVBoxLayout()
        left.setSpacing(8)
        left.addWidget(new_button)
        left.addWidget(self.entries, 1)
        left.addWidget(self.delete_button)
        left.addWidget(self.shots_delete_button)
        left.addWidget(export_button)

        self.entry_title = StrongBodyLabel("", self)
        tools = QHBoxLayout()
        tools.setSpacing(6)
        for text, tip, handler, style in (
                ("Заголовок", "Заголовок раздела — ещё раз, чтобы убрать", self._heading, None),
                ("Ж", "Жирный (Ctrl+B)", self._bold, "bold"),
                ("К", "Курсив (Ctrl+I)", self._italic, "italic"),
                ("• Список", "Список с точками", lambda: self._list(QTextListFormat.ListDisc), None),
                ("1. Список", "Нумерованный список", lambda: self._list(QTextListFormat.ListDecimal), None)):
            button = TransparentPushButton(text, self)
            button.setToolTip(tip)
            button.clicked.connect(handler)
            if style:
                font = QFont(button.font())
                font.setBold(style == "bold")
                font.setItalic(style == "italic")
                button.setFont(font)
            tools.addWidget(button)
        tools.addStretch(1)
        self.editor = TextEdit(self)
        self._fit_editor(False)
        self.editor.textChanged.connect(self._on_changed)
        for keys, handler in (("Ctrl+B", self._bold), ("Ctrl+I", self._italic)):
            shortcut = QShortcut(QKeySequence(keys), self.editor)
            shortcut.setContext(Qt.WidgetShortcut)
            shortcut.activated.connect(handler)
        self.status = CaptionLabel("", self)
        self.status.setWordWrap(True)
        # Снимки экрана записи — лентой под текстом. Щелчок — просмотр во весь экран, ← → листают снимки записи
        self.shots_title = CaptionLabel("", self)
        self.shots_folder = TransparentPushButton("Папка снимков", self, FIF.FOLDER)
        self.shots_folder.setToolTip("Все снимки этой игры — в папке screenshots рядом с программой")
        self.shots_folder.clicked.connect(self.open_shots_folder)
        shots_head = QHBoxLayout()
        shots_head.addWidget(self.shots_title)
        shots_head.addStretch(1)
        shots_head.addWidget(self.shots_folder)
        self.shots_strip = QWidget()
        self.shots_strip.setStyleSheet("background: transparent")
        self.shots_layout = QHBoxLayout(self.shots_strip)
        self.shots_layout.setContentsMargins(0, 0, 0, 0)
        self.shots_layout.setSpacing(8)
        self.shots_layout.addStretch(1)
        self.shots_scroll = ScrollArea(self)
        self.shots_scroll.setWidget(self.shots_strip)
        self.shots_scroll.setWidgetResizable(True)
        self.shots_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.shots_scroll.setFixedHeight(ShotThumb.SIZE.height() + 18)  # и место под полосу прокрутки
        self.shots_scroll.setStyleSheet("QScrollArea {background: transparent; border: none}")
        self._shot_queue = []
        right = QVBoxLayout()
        right.setSpacing(8)
        right.addWidget(self.entry_title)
        right.addLayout(tools)
        right.addWidget(self.editor, 1)
        right.addLayout(shots_head)
        right.addWidget(self.shots_scroll)
        right.addWidget(self.status)

        row = QHBoxLayout()
        row.setSpacing(16)
        row.addLayout(left)
        row.addLayout(right, 1)
        self.viewLayout.addWidget(title)
        self.viewLayout.addWidget(hint)
        self.viewLayout.addLayout(row)
        width = max(640, min(1000, parent.width() - 160))
        self.widget.setMinimumWidth(width)
        self.widget.setMaximumWidth(width)
        self.yesButton.setText("Закрыть")  # всё сохраняется само — кнопка только закрывает окно
        self.cancelButton.hide()

        self._fill_list()
        if self.note.get("broken"):
            self._set_status(f"Прежний файл заметки был повреждён — он отложен как {self.note['broken']} в папке "
                             "notes, заметка начата заново.", warning=True)
        QTimer.singleShot(0, self.editor.setFocus)

    # --- Список записей ---
    def _sessions(self):
        return sorted(self.note["sessions"], key=lambda s: (s["date"], s["created"]), reverse=True)

    def _preview(self, text):
        """Первая строка записи без разметки Markdown — подпись в списке."""
        for line in text.splitlines():
            line = re.sub(r"^\s*(#+|[-*+]|\d+[.)]|>)\s*", "", line).replace("**", "").replace("*", "").strip()
            if line:
                return line[:self.PREVIEW_CHARS] + ("…" if len(line) > self.PREVIEW_CHARS else "")
        return ""

    def _entry_text(self, entry):
        if entry is None:
            return "Об игре\n" + (self._preview(self.note["text"]) or "пока пусто")
        preview = self._preview(entry["text"])
        if not preview and entry.get("images"):
            preview = f"снимков: {len(entry['images'])}"
        return f"{core.russian_date(entry['date'])}\n{preview or 'пустая запись'}"

    def _fill_list(self, select=None):
        """Список заново; открыть в редакторе select (None — «Об игре»)."""
        self.entries.blockSignals(True)
        self.entries.clear()
        self.rows = [None] + self._sessions()
        height = QFontMetrics(self.entries.font()).height() * 2 + 16  # две строки: дата и начало текста
        for entry in self.rows:
            item = QListWidgetItem(self._entry_text(entry))
            item.setSizeHint(QSize(0, height))
            self.entries.addItem(item)
        self.entries.blockSignals(False)
        self.entries.setCurrentRow(next((i for i, e in enumerate(self.rows) if e is select), 0))

    def _refresh_row(self):
        row = next((i for i, e in enumerate(self.rows) if e is self.current), -1)
        item = self.entries.item(row) if row >= 0 else None
        if item:
            item.setText(self._entry_text(self.current))

    def _on_row(self, row):
        if 0 <= row < len(self.rows):
            self._store()
            self._open(self.rows[row])

    def _open(self, entry):
        self.current = entry
        self.editor.blockSignals(True)
        self.editor.setMarkdown(self.note["text"] if entry is None else entry["text"])
        self.editor.blockSignals(False)
        self._opened = True
        if entry is None:
            self.entry_title.setText("Об игре")
            self.editor.setPlaceholderText("Общие впечатления, что нравится и что нет, план обзора или статьи…")
        else:
            self.entry_title.setText(f"Запись от {core.russian_date(entry['date'])}")
            self.editor.setPlaceholderText("Что было в этой сессии: где остановились, что запомнилось, мысли…")
        self.delete_button.setEnabled(entry is not None)
        self._reset_delete()
        self._reset_shots_delete()
        self._show_shots(entry)

    # --- Снимки записи ---
    SHOTS_RESERVE = ShotThumb.SIZE.height() + 18 + 40  # лента снимков, её заголовок и отступы

    def _fit_editor(self, with_shots):
        """Высота редактора — чтобы окно целиком влезало в программу. Есть снимки — редактор ниже на высоту их
        ленты: иначе окну не хватает места, и лента наезжает на поле ввода."""
        room = self.win.height() - 380 - (self.SHOTS_RESERVE if with_shots else 0)
        self.editor.setMinimumHeight(max(140, min(460, room)))

    def _show_shots(self, entry):
        while self.shots_layout.count() > 1:  # последней стоит растяжка
            widget = self.shots_layout.takeAt(0).widget()
            if widget:
                widget.deleteLater()
        images = (entry or {}).get("images") or []
        # Только снимки, чьи файлы на месте: удалённые из папки не показываются вовсе — без заглушки
        paths = [p for p in (core.screenshot_file(i) for i in images) if p and os.path.isfile(p)]
        for widget in (self.shots_title, self.shots_folder, self.shots_scroll):
            widget.setVisible(bool(paths))
        self.shots_delete_button.setEnabled(bool(images))
        self._fit_editor(bool(paths))
        self._shot_queue = []
        if not paths:
            return
        thumbs = []
        for path in paths:
            thumb = ShotThumb(path, self.shots_strip)
            thumbs.append(thumb)
            self._shot_queue.append(thumb)
            self.shots_layout.insertWidget(self.shots_layout.count() - 1, thumb)
        self.shots_title.setText(f"Снимки экрана: {len(thumbs)}")
        for i, thumb in enumerate(thumbs):
            thumb.clicked.connect(lambda i=i: self._open_viewer(entry, paths, i))
        QTimer.singleShot(0, self._load_next_shot)

    def _open_viewer(self, entry, paths, index):
        self.viewer = ShotViewer(self.win, paths, index, lambda path: self._delete_shot(entry, path))
        self.viewer.destroyed.connect(lambda *_: setattr(self, "viewer", None))

    def _watch_shots(self):
        """Следить за папкой снимков игры и за папкой screenshots — те, что уже есть (новые добавятся со снимком)."""
        watched = {os.path.normcase(os.path.normpath(d)) for d in self.shots_watcher.directories()}
        folders = [f for f in (core.SCREENSHOTS_DIR, core.screenshot_folder(self.game)) if os.path.isdir(f)]
        folders = [f for f in folders if os.path.normcase(os.path.normpath(f)) not in watched]
        if folders:
            self.shots_watcher.addPaths(folders)

    def _sync_shots(self):
        """Убрать из заметки снимки, чьих файлов больше нет в папке, — и из ленты, и из открытого просмотра."""
        self._watch_shots()  # папку игры удалили и создали снова — следить заново
        missing, emptied = 0, []
        for entry in self.note["sessions"]:
            images = entry.get("images") or []
            kept = [i for i in images if core.screenshot_file(i) and os.path.isfile(core.screenshot_file(i))]
            if len(kept) != len(images):
                missing += len(images) - len(kept)
                entry["images"] = kept
                if entry is not self.current and not kept and not entry["text"].strip():
                    emptied.append(entry)  # в записи были только эти снимки — она пустая
        if self.viewer is not None:
            try:
                self.viewer.drop_missing()
            except RuntimeError:  # просмотр уже закрыт
                self.viewer = None
        if not missing:
            return
        core.log.info("Заметка «%s»: снимков нет в папке screenshots — убраны из заметки: %d",
                      self.game["name"], missing)
        self.dirty = True
        self.save()
        if emptied:
            self._store()
            self.note["sessions"] = [s for s in self.note["sessions"] if not any(s is e for e in emptied)]
            self._fill_list(select=self.current)
        else:
            for row, entry in enumerate(self.rows):
                item = self.entries.item(row)
                if item:
                    item.setText(self._entry_text(entry))
            self._show_shots(self.current)

    def _load_next_shot(self):
        """Миниатюры — по одной за проход: два десятка снимков 4K не подвешивают окно."""
        if not self._shot_queue:
            return
        thumb = self._shot_queue.pop(0)
        try:
            thumb.load()
        except RuntimeError:  # запись уже сменили — миниатюра удалена
            pass
        QTimer.singleShot(0, self._load_next_shot)

    def open_shots_folder(self):
        folder = core.screenshot_folder(self.game)
        if os.path.isdir(folder):
            QDesktopServices.openUrl(QUrl.fromLocalFile(folder))
        else:
            self._set_status("Папки со снимками этой игры ещё нет.", warning=True)

    def add_screenshot(self, session_id, image):
        """Снимок, сделанный, пока окно открыто, — сразу в заметку окна: иначе окно, сохраняясь, затёрло бы его."""
        self._store()
        session_id = core.attach_screenshot(self.note, session_id, image)
        self._watch_shots()  # первый снимок игры — папка для неё только что появилась
        self.dirty = True
        entry = next(s for s in self.note["sessions"] if s["id"] == session_id)
        if entry is self.current:
            self._show_shots(entry)
            self._refresh_row()
        else:
            self._fill_list(select=self.current)
        self.save()
        return session_id

    def _store(self):
        """Текст из редактора — в заметку (в «Об игре» или в открытую запись)."""
        if not self._opened:
            return
        text = self.editor.toMarkdown().strip()
        if self.current is None:
            self.note["text"] = text
        else:
            self.current["text"] = text

    # --- Записи ---
    def add_session(self):
        self._store()
        session = core.new_session()
        self.note["sessions"].append(session)
        self._fill_list(select=session)
        self.editor.setFocus()

    def delete_session(self):
        entry = self.current
        if entry is None:
            return
        self._store()
        if (entry["text"].strip() or entry.get("images")) and not self._delete_armed:
            # Запись с текстом или снимками удаляется вторым нажатием — случайно не потерять. Кнопка на это время красная
            self._delete_armed = True
            self._arm(self.delete_button)
            self.delete_timer.start()
            return
        self._reset_delete()
        self.note["sessions"] = [s for s in self.note["sessions"] if s is not entry]
        self._opened = False  # в редакторе ещё текст удалённой записи — обратно его не забираем
        self.dirty = True
        self._fill_list()
        if self.save() and entry.get("images"):
            # Сами файлы программа здесь не удаляет: снимок мог пригодиться и без записи
            self._set_status(f"Запись удалена. Её снимки ({len(entry['images'])}) остались в папке screenshots "
                             "рядом с программой. Удалить и их — «Удалить скриншоты», пока запись ещё есть.")

    def _arm(self, button):
        """Первое нажатие «Удалить…»: кнопка красная, на ней «Точно удалить?»."""
        button.setText("Точно удалить?")
        button.setIcon(FIF.DELETE.icon(color=QColor("white")))
        button.setStyleSheet(self._delete_style + self.DELETE_ARMED_QSS)

    def _disarm(self, button, text):
        button.setText(text)
        button.setIcon(FIF.DELETE)
        button.setStyleSheet(self._delete_style)

    def _reset_delete(self):
        self.delete_timer.stop()
        self._delete_armed = False
        self._disarm(self.delete_button, "Удалить запись")

    def _reset_shots_delete(self):
        self.shots_timer.stop()
        self._shots_armed = False
        self._disarm(self.shots_delete_button, "Удалить скриншоты")

    # --- Удаление снимков ---
    def delete_shots(self):
        """«Удалить скриншоты»: снимки открытой записи — вместе с файлами; текст записи остаётся. Со второго
        нажатия, как «Удалить запись». Файлы — только PNG из папки screenshots (core.delete_screenshot)."""
        entry = self.current
        if entry is None or not entry.get("images"):
            return
        if not self._shots_armed:
            self._shots_armed = True
            self._arm(self.shots_delete_button)
            self.shots_timer.start()
            return
        self._reset_shots_delete()
        self._store()
        kept, removed = [], 0
        for image in entry["images"]:
            try:
                core.delete_screenshot(image)
                removed += 1
            except OSError as e:
                kept.append(image)  # файл открыт в другой программе — строка в записи остаётся
                core.log.warning("Снимок %s не удалился: %s", os.path.basename(image), e.strerror or type(e).__name__)
        entry["images"] = kept
        self.dirty = True
        self._show_shots(entry)
        saved = self.save()
        self._refresh_row()
        core.log.info("Заметка «%s»: удалено снимков %d, не удалилось %d", self.game["name"], removed, len(kept))
        if kept:
            self._set_status(f"Удалено снимков: {removed}. Не удалились: {len(kept)} — возможно, файл открыт "
                             "в другой программе. Закройте её и нажмите ещё раз.", warning=True)
        elif saved:
            self._set_status(f"Удалено снимков: {removed} — вместе с файлами.")

    def _delete_shot(self, entry, path):
        """Del в просмотре снимков: файл снимка удаляется, из записи он убирается. "" — удалён, иначе — почему нет."""
        image = next((i for i in entry.get("images") or [] if core.screenshot_file(i) == path), None)
        if image is None:
            return "этого снимка уже нет в записи"
        try:
            core.delete_screenshot(image)
        except OSError as e:
            reason = e.strerror or type(e).__name__
            core.log.warning("Снимок %s не удалился: %s", os.path.basename(image), reason)
            return f"{reason}. Возможно, файл открыт в другой программе"
        entry["images"] = [i for i in entry["images"] if i != image]
        self.dirty = True
        self.save()
        if entry is self.current:
            self._show_shots(entry)
            self._refresh_row()
        core.log.info("Заметка «%s»: снимок удалён из просмотра", self.game["name"])
        return ""

    # --- Оформление ---
    def _bold(self):
        fmt = QTextCharFormat()
        fmt.setFontWeight(QFont.Normal if self.editor.currentCharFormat().font().bold() else QFont.Bold)
        self.editor.mergeCurrentCharFormat(fmt)

    def _italic(self):
        fmt = QTextCharFormat()
        fmt.setFontItalic(not self.editor.currentCharFormat().fontItalic())
        self.editor.mergeCurrentCharFormat(fmt)

    def _heading(self):
        cursor = self.editor.textCursor()
        block = cursor.blockFormat()
        level = 0 if block.headingLevel() else 2
        block.setHeadingLevel(level)
        cursor.beginEditBlock()
        cursor.setBlockFormat(block)
        cursor.movePosition(QTextCursor.StartOfBlock)
        cursor.movePosition(QTextCursor.EndOfBlock, QTextCursor.KeepAnchor)
        fmt = QTextCharFormat()
        fmt.setProperty(QTextFormat.FontSizeAdjustment, 2 if level else 0)
        cursor.mergeCharFormat(fmt)
        cursor.endEditBlock()

    def _list(self, style):
        cursor = self.editor.textCursor()
        current = cursor.currentList()
        if current is None:
            cursor.createList(style)
        elif current.format().style() == style:  # тот же список ещё раз — строка снова обычная
            current.remove(cursor.block())
            block = cursor.blockFormat()
            block.setIndent(0)
            cursor.setBlockFormat(block)
        else:
            fmt = current.format()
            fmt.setStyle(style)
            current.setFormat(fmt)

    # --- Сохранение ---
    def _on_changed(self):
        self.dirty = True
        self.save_timer.start()

    def _set_status(self, text, warning=False):
        self.status.setText(text)
        self.status.setTextColor(*(WARNING_TEXT if warning else (QColor(0, 0, 0, 160), QColor(255, 255, 255, 170))))

    def save(self):
        self.save_timer.stop()
        if not self.dirty:
            return True
        self._store()
        try:
            core.save_note(self.game, self.note)
        except OSError as e:
            self.save_failed = str(e)
            core.log.warning("Заметка «%s» не сохранилась: %s", self.game["name"], e)
            self._set_status(f"Не сохранилось: {e}", warning=True)
            return False
        self.dirty, self.save_failed = False, ""
        self._set_status("Сохранено в " + time.strftime("%H:%M"))
        self._refresh_row()
        return True

    def export(self):
        self._store()
        self.save()
        name = core.clean_name(self.game["name"]) or "Игра"
        path, _ = QFileDialog.getSaveFileName(self, "Экспорт заметки",
                                              os.path.join(os.path.expanduser("~"), f"{name} — заметки.md"),
                                              "Markdown (*.md);;Текст (*.txt)")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(core.note_markdown(self.game, self.note))
        except OSError as e:
            self._set_status(f"Файл не сохранился: {e}", warning=True)
            return
        core.log.info("Заметка «%s» выгружена в файл %s", self.game["name"], os.path.basename(path))
        self._set_status(f"Выгружено в файл {os.path.basename(path)}")

    def done(self, code):
        self.save()
        self.delete_timer.stop()
        self.shots_timer.stop()
        self.shots_sync_timer.stop()
        dirs = self.shots_watcher.directories()
        if dirs:
            self.shots_watcher.removePaths(dirs)  # окно закрыто — за папками больше не следим
        super().done(code)


def open_notes(win, game, button):
    """«Заметки и Скриншоты» — окном поверх программы; после закрытия на кнопке видно, сколько в заметке записей."""
    dialog = NotesDialog(win, game)
    core.log.info("Открыты заметки «%s»", game["name"])
    win.notes_dialog = dialog  # снимок экрана, сделанный сейчас, пойдёт прямо в это окно
    try:
        dialog.exec()
    finally:
        win.notes_dialog = None
    failed = dialog.save_failed
    dialog.deleteLater()
    if failed:
        notify("error", win, "Заметка не сохранилась", f"{failed}. Подробности — на вкладке «Логи».", 8000)
    show_notes_count(button, game)


def show_notes_count(button, game):
    count = core.note_count(game)
    button.setText(f"Заметки и Скриншоты · {count}" if count else "Заметки и Скриншоты")
    button.setToolTip("Общая заметка об игре, записи по сессиям и снимки экрана — хранятся только на этом ПК" +
                      (f". Сейчас частей: {count}" if count else ""))


# Enter в окнах поверх программы — как главная кнопка окна («ОК», «Применить», «Сохранить», «Далее»). В окнах
# библиотеки интерфейса главная кнопка не назначена кнопкой по умолчанию, и Enter в поле ввода ничего не делал.
# Поле с несколькими строками (заметки) Enter забирает себе — там он, как и положено, начинает новую строку
def _enter_confirms(cls):
    original = cls.__init__

    def init(self, *args, **kwargs):
        original(self, *args, **kwargs)
        button = getattr(self, "yesButton", None)
        if hasattr(button, "setDefault"):
            button.setAutoDefault(True)
            button.setDefault(True)

    cls.__init__ = init


for _dialog_class in (MessageBoxBase, MessageBox):
    _enter_confirms(_dialog_class)


# Имена из других частей ui: их подставляет ui/__init__.py, когда загружены все части (части
# ссылаются друг на друга). Импорт ниже — только для подсказок редактора
if TYPE_CHECKING:
    from .common import confirm, notify
    from .dialogs import WARNING_TEXT
    from .game_widgets import WHITE
