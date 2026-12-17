"""Общее для портов, дисковых игр, эмуляторов и XBOX: диалоги, кубок, магазин Microsoft, ссылки.

Часть пакета ui (раньше — один файл MySteamRandomApp.py)."""

from typing import TYPE_CHECKING
import hashlib
import os
import time
from urllib.parse import quote_plus
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QFileDialog, QGridLayout, QHBoxLayout, QListWidgetItem, QVBoxLayout, QWidget
from qfluentwidgets import (
    Action, BodyLabel, CaptionLabel, CheckBox, ComboBox, FluentIcon as FIF, LineEdit, ListWidget, MessageBoxBase,
    RadioButton, PushButton, RoundMenu, ScrollArea, SearchLineEdit, SubtitleLabel, Theme, TransparentPushButton,
    FluentIconBase, isDarkTheme, themeColor
)
import core

from ._base import Worker
from .library import CoverTileDelegate

# --- Страница «Нативные ИИ порты» -------------------------------------------
def _port_fingerprints(items):
    """Отпечатки файлов запуска для новых портов: [отпечаток или {"error": текст}]. В фоновом потоке.
    У игр для эмулятора файл запуска — один эмулятор на всех: он считается один раз."""
    result, done = [], {}
    for item in items:
        key = os.path.normcase(os.path.join(item.get("folder") or "", item.get("exe") or ""))
        if key not in done:
            try:
                done[key] = core.port_fingerprint(item)
            except OSError as e:
                done[key] = {"error": str(e)}
        result.append(dict(done[key]))
    return result


def text_key(text):
    """Короткий ключ текста — под ним хранится его перевод."""
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


def _translate_texts(texts):
    """Перевод описаний с GitHub на русский: {"done": {ключ: перевод}, "tried": [ключи]}. В фоновом потоке."""
    done = {}
    for text in texts:
        translated = core.translate_port_text(text)
        if translated:
            done[text_key(text)] = translated
    return {"done": done, "tried": [text_key(t) for t in texts]}


def plain_label(text, parent, caption=False, selectable=False):
    """Подпись с переносом строк и только обычным текстом: тексты с GitHub — не разметка (QLabel иначе сам
    угадывает HTML и показал бы чужие ссылки и картинки)."""
    label = (CaptionLabel if caption else BodyLabel)(text, parent)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    if selectable:
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return label


class PortScanDialog(MessageBoxBase):
    """Игры, найденные в папке (порты или дисковые): какие добавить и каким файлом каждая запускается."""

    WIDTH = 620

    def __init__(self, parent, scan, title="Найдены порты", github=True):
        super().__init__(parent)
        self.rows = []
        found, empty = scan["found"], scan["empty"]
        self.viewLayout.addWidget(SubtitleLabel(title, self))
        parts = [f"Найдено: {len(found)}"]
        if scan["known"]:
            parts.append(f"уже в списке: {scan['known']}")
        if empty:
            parts.append(f"без файла запуска: {len(empty)} ({', '.join(empty[:4])}{'…' if len(empty) > 4 else ''})")
        self.viewLayout.addWidget(plain_label(
            " · ".join(parts) + ". Отметьте, какие добавить, и проверьте файл запуска. Программа ничего "
            "не запускала — только посмотрела, какие .exe лежат в папках.", self, caption=True))

        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 14, 0)  # справа — место под полосу прокрутки
        layout.setSpacing(4)
        for port in found:
            box = CheckBox(port["name"], body)
            box.setChecked(True)
            box.stateChanged.connect(self._update)
            exe = ComboBox(body)
            exe.addItems(port["exes"])
            exe.setFixedWidth(260)
            exe.setToolTip("Каким файлом запускается игра. Первым стоит самый вероятный")
            row = QHBoxLayout()
            row.setSpacing(12)
            row.addWidget(box, 1)
            row.addWidget(exe)
            layout.addLayout(row)
            note = os.path.basename(port["folder"]) + (f" · GitHub: {port['repo']}" if port["repo"] else "")
            caption = plain_label(note, body, caption=True)
            caption.setContentsMargins(28, 0, 0, 8)
            layout.addWidget(caption)
            self.rows.append((port, box, exe))
        layout.addStretch(1)
        scroll = ScrollArea(self)
        scroll.setWidget(body)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget {background: transparent; border: none}")
        scroll.setFixedHeight(min(layout.totalHeightForWidth(self.WIDTH) + 8, max(240, parent.height() - 320)))
        self.viewLayout.addWidget(scroll)
        if github:
            self.viewLayout.addWidget(plain_label(
                "Ссылку на проект порта на GitHub — для проверки обновлений — можно добавить потом: правый клик по "
                "порту → «Изменить…».", self, caption=True))
        self.widget.setMinimumWidth(self.WIDTH + 48)
        self.widget.setMaximumWidth(self.WIDTH + 48)
        self.cancelButton.setText("Отмена")
        self._update()

    def _update(self, *_):
        count = len(self.selected())
        self.yesButton.setText(f"Добавить ({count})" if count else "Добавить")
        self.yesButton.setEnabled(bool(count))

    def selected(self):
        return [{"name": port["name"], "folder": port["folder"], "exe": exe.currentText(), "repo": port["repo"] or ""}
                for port, box, exe in self.rows if box.isChecked()]


class PortEditDialog(MessageBoxBase):
    """Порт: название, папка, файл запуска и ссылка на его проект на GitHub — для проверки обновлений.

    Новую ссылку окно проверяет у GitHub, прежде чем сохранить: с опечаткой в ссылке порт потерял бы сведения
    о версиях. «Найти на GitHub» — поиск проектов по названию; выбирает из них пользователь."""

    def __init__(self, parent, port, title, find_repo=False, github=True):
        super().__init__(parent)
        self.win = parent
        self.github = github
        self.folder = port["folder"]
        self.initial_repo = port.get("repo") or ""
        self.result_port = None
        self._closed = False
        self._checking = False
        self.viewLayout.addWidget(SubtitleLabel(title, self))

        self.name_edit = LineEdit(self)
        self.name_edit.setText(port["name"])
        self.folder_label = plain_label(self.folder, self, caption=True)
        folder_button = TransparentPushButton("Другая папка…", self, FIF.FOLDER)
        folder_button.clicked.connect(self._choose_folder)
        self.exe_box = ComboBox(self)
        self.exe_box.setMinimumWidth(300)
        exes = list(port.get("exes") or [])
        if port.get("exe") and port["exe"] not in exes:
            exes.insert(0, port["exe"])
        self.exe_box.addItems(exes)
        if port.get("exe"):
            self.exe_box.setCurrentText(port["exe"])
        exe_button = TransparentPushButton("Другой файл…", self, FIF.APPLICATION)
        exe_button.clicked.connect(self._choose_exe)
        self.repo_edit = LineEdit(self)
        self.repo_edit.setPlaceholderText("github.com/автор/проект — страница проекта или его релизов")
        self.repo_edit.setClearButtonEnabled(True)
        if port.get("repo"):
            self.repo_edit.setText(f"https://github.com/{port['repo']}")
        self.search_button = TransparentPushButton("Найти на GitHub", self, FIF.SEARCH)
        self.search_button.setToolTip("Поиск проектов на GitHub по названию игры — выберите подходящий из списка")
        self.search_button.clicked.connect(self._search_github)

        form = QGridLayout()
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(8)
        form.addWidget(BodyLabel("Название", self), 0, 0)
        form.addWidget(self.name_edit, 0, 1, 1, 2)
        form.addWidget(BodyLabel("Папка", self), 1, 0)
        form.addWidget(self.folder_label, 1, 1)
        form.addWidget(folder_button, 1, 2)
        form.addWidget(BodyLabel("Запуск", self), 2, 0)
        form.addWidget(self.exe_box, 2, 1)
        form.addWidget(exe_button, 2, 2)
        if github:
            form.addWidget(BodyLabel("GitHub", self), 3, 0)
            form.addWidget(self.repo_edit, 3, 1)
            form.addWidget(self.search_button, 3, 2)
        else:  # у дисковых игр GitHub нет — поле не показываем
            self.repo_edit.hide()
            self.search_button.hide()
        form.setColumnStretch(1, 1)
        self.viewLayout.addLayout(form)
        self.viewLayout.addWidget(plain_label(
            "Обложка, фон и логотип ищутся в SteamGridDB по названию. По ссылке на GitHub программа раз в несколько "
            "часов смотрит, вышла ли новая версия, и сообщает о ней. Скачиваете и ставите обновление вы сами — "
            "программа ничего не качает и не запускает. Ссылку можно не указывать." if github else
            "Обложка, фон и логотип ищутся в SteamGridDB по названию — если игра нашлась не та, поправьте "
            "название. Запускается только выбранный файл из папки игры.", self, caption=True))
        self.status = plain_label("", self, caption=True)
        self.status.setTextColor(*WARNING_TEXT)
        self.status.hide()
        self.viewLayout.addWidget(self.status)

        self.widget.setMinimumWidth(640)
        self.widget.setMaximumWidth(640)
        self.yesButton.setText("Сохранить")
        self.yesButton.clicked.disconnect()
        self.yesButton.clicked.connect(self._save)
        self.cancelButton.setText("Отмена")
        if find_repo and not self.initial_repo and os.path.isdir(self.folder):
            # Ссылки нет — пока окно открыто, ищем её в файлах порта (настройки, сами .exe)
            self.status.setText("Ищу ссылку на GitHub в файлах порта…")
            self.status.setTextColor(QColor(0, 0, 0, 160), QColor(255, 255, 255, 170))
            self.status.show()
            worker = Worker(core.scan_port_folder, self.folder, parent=self.win)
            worker.finished.connect(self._on_repo_hint)
            worker.failed.connect(lambda _message: not self._closed and self.status.hide())
            worker.start()

    def _on_repo_hint(self, found):
        if self._closed:
            return
        self.status.setTextColor(*WARNING_TEXT)
        repo = (found or {}).get("repo")
        if repo and not self.repo_edit.text().strip():
            self.repo_edit.setText(f"https://github.com/{repo}")
            self.status.setText("Ссылка найдена в файлах порта — проверьте, что это его проект, и сохраните.")
        elif not self.repo_edit.text().strip():
            self.status.setText("В файлах порта ссылки нет. Нажмите «Найти на GitHub» или вставьте её сами.")
        else:
            self.status.hide()

    def _warn(self, text):
        self.status.setText(text)
        self.status.show()

    def done(self, code):
        self._closed = True  # опоздавшие ответы GitHub больше не нужны
        super().done(code)

    def _choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Папка порта", self.folder)
        if not folder:
            return
        found = core.scan_port_folder(folder, hint=False)
        if not found:
            self._warn("В этой папке нет файлов .exe — выберите папку, где лежит сама игра.")
            return
        self.folder = found["folder"]
        self.folder_label.setText(self.folder)
        self.exe_box.clear()
        self.exe_box.addItems(found["exes"])
        self.status.hide()

    def _choose_exe(self):
        path, _ = QFileDialog.getOpenFileName(self, "Файл запуска игры", self.folder, "Программы (*.exe)")
        if not path:
            return
        try:
            rel = os.path.relpath(os.path.normpath(path), self.folder)
        except ValueError:  # другой диск
            rel = ".."
        if rel.startswith("..") or os.path.isabs(rel):
            self._warn("Файл запуска должен лежать в папке порта (или в её подпапке).")
            return
        if self.exe_box.findText(rel) < 0:
            self.exe_box.addItem(rel)
        self.exe_box.setCurrentText(rel)
        self.status.hide()

    # --- Поиск проекта на GitHub ---
    def _search_github(self):
        name = core.clean_name(self.name_edit.text())
        if not name:
            self._warn("Сначала впишите название игры — по нему и ищем.")
            return
        self.search_button.setEnabled(False)
        self.search_button.setText("Ищу…")
        worker = Worker(core.search_port_repos, name, parent=self.win)  # окно могут закрыть раньше ответа
        worker.finished.connect(self._on_found)
        worker.failed.connect(self._on_search_failed)
        worker.start()

    def _end_search(self):
        self.search_button.setEnabled(True)
        self.search_button.setText("Найти на GitHub")

    def _on_found(self, found):
        if self._closed:
            return
        self._end_search()
        if not found:
            self._warn("На GitHub ничего похожего не нашлось. Попробуйте название по-английски или вставьте "
                       "ссылку сами.")
            return
        self.status.hide()
        menu = RoundMenu(parent=self)
        for item in found:
            text = f"{item['repo']}  ★ {item['stars']}" + (f" — {item['description'][:70]}" if item["description"] else "")
            action = Action(FIF.GITHUB, text, menu)
            action.triggered.connect(lambda _=False, repo=item["repo"]: self.repo_edit.setText(f"https://github.com/{repo}"))
            menu.addAction(action)
        menu.exec(self.search_button.mapToGlobal(self.search_button.rect().bottomLeft()))

    def _on_search_failed(self, message):
        if self._closed:
            return
        self._end_search()
        self._warn("GitHub не ответил: " + message.split(": ", 1)[-1])

    # --- Сохранение ---
    def _save(self):
        if self._checking:
            return
        name = core.title_name(self.name_edit.text())  # двоеточие и знаки остаются: по ним точнее поиск картинок
        exe = self.exe_box.currentText()
        repo_text = self.repo_edit.text().strip() if self.github else ""
        repo = core.parse_github_repo(repo_text) if repo_text else ""
        if not name:
            self._warn("Впишите название игры.")
        elif not exe:
            self._warn("Выберите файл, которым запускается игра.")
        elif repo_text and not repo:
            self._warn("Это не похоже на ссылку на проект GitHub. Нужна ссылка вида github.com/автор/проект.")
        elif repo and repo.casefold() != self.initial_repo.casefold():
            self._check_repo(name, exe, repo)  # новая ссылка — сначала спросим GitHub, есть ли такой проект
        else:
            self.result_port = {"name": name, "folder": self.folder, "exe": exe, "repo": repo}
            self.accept()

    def _check_repo(self, name, exe, repo):
        self._checking = True
        self.yesButton.setEnabled(False)
        self.yesButton.setText("Проверяю ссылку…")
        self.status.hide()
        worker = Worker(core.fetch_port_about, repo, parent=self.win)
        worker.finished.connect(lambda about: self._on_repo_checked(name, exe, about))
        worker.failed.connect(lambda message: self._on_repo_failed(name, exe, repo, message))
        worker.start()

    def _end_check(self):
        self._checking = False
        self.yesButton.setEnabled(True)
        self.yesButton.setText("Сохранить")

    def _on_repo_checked(self, name, exe, about):
        if self._closed:
            return
        self._end_check()
        self.result_port = {"name": name, "folder": self.folder, "exe": exe, "repo": about["repo"], "about": about}
        self.accept()

    def _on_repo_failed(self, name, exe, repo, message):
        if self._closed:
            return
        self._end_check()
        text = message.split(": ", 1)[-1]
        if message.startswith("GitHubMissing"):
            self._warn(f"{text[:1].upper()}{text[1:]}. Ссылка не сохранена — исправьте её или сотрите.")
            return
        # GitHub не ответил или просит подождать — ссылку сохраняем, проверка обновлений покажет, если она неверна
        core.log.info("Ссылку на GitHub для «%s» не проверить сейчас (%s) — сохраняю как есть", name, text)
        self.result_port = {"name": name, "folder": self.folder, "exe": exe, "repo": repo}
        self.accept()


TROPHY_DARK = QColor(43, 52, 64)


def draw_trophy(painter, center, size, color):
    """Кубок высотой size точек с центром в center: чаша с ручками, ножка и подставка."""
    x, y, k = center.x(), center.y(), size / 16
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    cup = QPainterPath()
    cup.moveTo(x - 5 * k, y - 8 * k)
    cup.lineTo(x + 5 * k, y - 8 * k)
    cup.cubicTo(x + 5 * k, y - 1 * k, x + 2.5 * k, y + 1.5 * k, x, y + 1.5 * k)
    cup.cubicTo(x - 2.5 * k, y + 1.5 * k, x - 5 * k, y - 1 * k, x - 5 * k, y - 8 * k)
    painter.setPen(Qt.NoPen)
    painter.setBrush(color)
    painter.drawPath(cup)
    painter.drawRect(QRectF(x - 1.1 * k, y + 1.4 * k, 2.2 * k, 3.4 * k))  # ножка
    painter.drawRoundedRect(QRectF(x - 4.5 * k, y + 4.6 * k, 9 * k, 2.6 * k), 0.8 * k, 0.8 * k)  # подставка
    painter.setPen(QPen(color, 1.5 * k))
    painter.setBrush(Qt.NoBrush)
    for side in (-1, 1):  # ручки
        painter.drawArc(QRectF(x + side * 5.2 * k - 2.6 * k, y - 7.2 * k, 5.2 * k, 5.6 * k),
                        (-90 if side > 0 else 90) * 16, 180 * 16)
    painter.restore()


def trophy_icon(color=None):
    """Значок кубка для кнопок. Без цвета — цвета текста темы: кнопка сама сделает его бледным, если выключена."""
    color = color or (WHITE if isDarkTheme() else QColor(30, 30, 30))
    icon = QIcon()
    for side in (16, 32, 48):
        pixmap = QPixmap(side, side)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        draw_trophy(painter, QPointF(side / 2, side / 2), side, color)
        painter.end()
        icon.addPixmap(pixmap)
    return icon


def completed_text(port):
    """«пройдена 07.11.2026» — для плашек и списка."""
    return "пройдена " + time.strftime("%d.%m.%Y", time.localtime(port["completed_at"]))


try:  # выбор даты в стиле Windows 11; нет его в этой версии библиотеки — обычное поле даты Qt
    from qfluentwidgets import CalendarPicker as _DatePickerWidget
except ImportError:
    from PySide6.QtWidgets import QDateEdit as _DatePickerWidget


class CompletedDialog(MessageBoxBase):
    """«Отметить пройденной?» — с датой: сегодня или своя (игру прошли давно). when() — отметка времени."""

    def __init__(self, parent, name, text):
        super().__init__(parent)
        from PySide6.QtCore import QDate
        self._today = QDate.currentDate()
        title = SubtitleLabel("Отметить пройденной?", self)
        body = BodyLabel(f"«{name}». {text}", self)
        body.setWordWrap(True)
        self.today = RadioButton("Сегодня", self)
        self.other = RadioButton("Своя дата — прошли раньше", self)
        self.today.setChecked(True)
        self.picker = _DatePickerWidget(self)
        if hasattr(self.picker, "setCalendarPopup"):  # QDateEdit
            self.picker.setCalendarPopup(True)
            self.picker.setDisplayFormat("dd.MM.yyyy")
        if hasattr(self.picker, "setDateFormat"):  # CalendarPicker
            self.picker.setDateFormat("dd.MM.yyyy")
        self.picker.setDate(self._today)
        self.picker.setEnabled(False)
        self.other.toggled.connect(self.picker.setEnabled)
        for widget in (title, body, self.today, self.other, self.picker):
            self.viewLayout.addWidget(widget)
        self.yesButton.setText("Пройдена 🏆")
        self.cancelButton.setText("Отмена")
        self.widget.setMinimumWidth(460)

    def when(self):
        """Выбранная дата — полдень того дня (чтобы часовой пояс не сдвинул день); в будущем — сегодня."""
        if not self.other.isChecked():
            return int(time.time())
        date = self.picker.getDate() if hasattr(self.picker, "getDate") else self.picker.date()
        if not date or not date.isValid() or date > self._today:
            return int(time.time())
        return int(time.mktime((date.year(), date.month(), date.day(), 12, 0, 0, 0, 0, -1)))


def ask_completed(win, name, text):
    """Окно «Отметить пройденной?»: отметка времени выбранной даты или None — отменили."""
    dialog = CompletedDialog(win, name, text)
    return dialog.when() if dialog.exec() else None


class MsStoreDialog(MessageBoxBase):
    """Поиск игры в магазине Microsoft по названию: список найденных игр, выбрали строку — chosen."""

    def __init__(self, parent, name):
        super().__init__(parent)
        self.chosen = None
        self._token = 0
        title = SubtitleLabel("Найти в магазине Microsoft", self)
        hint = BodyLabel("Выберите игру — на её странице появятся описание и скриншоты из магазина. "
                         "Поиск магазина знает не все игры: не нашлась — откройте её на xbox.com и вставьте сюда "
                         "ссылку на страницу игры. Только чтение: ничего не покупается и не скачивается.", self)
        hint.setWordWrap(True)
        self.edit = SearchLineEdit(self)
        self.edit.setText(name)
        self.edit.searchSignal.connect(lambda _text: self._search())
        self.edit.returnPressed.connect(self._search)
        # Вставили ссылку на игру — ищем сразу, без Enter
        self.edit.textChanged.connect(lambda text: core.msstore_id_from_text(text) and self._search())
        self.find_button = PushButton("Найти", self, FIF.SEARCH)
        self.find_button.clicked.connect(self._search)
        search_row = QHBoxLayout()
        search_row.addWidget(self.edit, 1)
        search_row.addWidget(self.find_button)
        self.list = ListWidget(self)
        self.list.setMinimumHeight(260)
        self.list.itemSelectionChanged.connect(self._on_select)
        self.list.itemDoubleClicked.connect(lambda _item: self.yesButton.isEnabled() and self.accept())
        self.status = CaptionLabel("", self)
        self.viewLayout.addWidget(title)
        self.viewLayout.addWidget(hint)
        self.viewLayout.addLayout(search_row)
        for widget in (self.list, self.status):
            self.viewLayout.addWidget(widget)
        self.yesButton.setText("Связать")
        self.yesButton.setEnabled(False)
        self.cancelButton.setText("Отмена")
        self.widget.setMinimumWidth(560)
        QTimer.singleShot(0, self._search)

    def _search(self):
        term = self.edit.text().strip()
        if len(term) < 2:
            return
        self._token += 1
        token = self._token
        self.status.setText("Ищу в магазине Microsoft…")
        self.list.clear()
        self.yesButton.setEnabled(False)
        worker = Worker(core.msstore_search, term, parent=self)
        worker.finished.connect(lambda found: token == self._token and self._show(found))
        worker.failed.connect(lambda message: token == self._token and (
            core.log.warning("Магазин Microsoft: поиск «%s» не удался: %s", term[:120], message),
            self.status.setText("Магазин Microsoft не ответил: " + message.split(": ", 1)[-1])))
        worker.start()

    def _show(self, found):
        self.list.clear()
        for game in found or []:
            item = QListWidgetItem(f"{game['name']}  ·  {game['id']}")
            item.setData(Qt.UserRole, game)
            self.list.addItem(item)
        self.status.setText(f"Найдено игр: {len(found)}" if found else "Ничего не нашлось. Вставьте ссылку на игру "
                            "с xbox.com — например, https://www.xbox.com/ru-RU/games/store/…/9NG557284KT1")
        if len(found or []) == 1:  # одна игра (например, по ссылке) — сразу выбрана, «Связать» доступна
            self.list.setCurrentRow(0)
            self.list.item(0).setSelected(True)
            self._on_select()

    def _on_select(self):
        item = self.list.currentItem()
        self.chosen = item.data(Qt.UserRole) if item and item.isSelected() else None
        self.yesButton.setEnabled(bool(self.chosen))


POLAROID_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16">
<g transform="rotate(-8 8 8)">
<rect x="2.8" y="1.2" width="10.4" height="13.6" rx="1.2" fill="none" stroke="{c}" stroke-width="1.2"/>
<rect x="4.6" y="3" width="6.8" height="6.8" fill="{c}" fill-opacity="0.45"/>
<polygon points="4.6,9.8 7.2,6.1 8.8,7.9 9.9,6.7 11.4,9.8" fill="{c}"/>
<circle cx="9.7" cy="4.8" r="0.9" fill="{c}"/>
</g>
</svg>"""


class PolaroidIcon(FluentIconBase):
    """Значок «коллекционная карточка» — снимок-полароид чуть наискосок. Как значки библиотеки интерфейса:
    белый в тёмной теме, чёрный в светлой, и сам перекрашивается, когда тему меняют."""

    def path(self, theme=Theme.AUTO):
        dark = isDarkTheme() if theme == Theme.AUTO else theme == Theme.DARK
        name = "polaroid_dark.svg" if dark else "polaroid_light.svg"
        path = os.path.join(core.CACHE_DIR, "icons", name)
        if not os.path.exists(path):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(POLAROID_SVG.format(c="#FFFFFF" if dark else "#000000"))
        return path


class PortTileDelegate(CoverTileDelegate):
    """Плитка порта — как у игр Steam, а если на GitHub вышла новая версия, в углу обложки кружок со стрелкой.
    Пройденная игра — с платиновым кубком в левом верхнем углу, как трофей в PlayStation."""

    UPDATE_ROLE = Qt.UserRole + 2
    COMPLETED_ROLE = Qt.UserRole + 12

    def tile_extra_key(self, index):
        return bool(index.data(self.COMPLETED_ROLE)), bool(index.data(self.UPDATE_ROLE))

    def paint_tile(self, painter, option, index, name, pixmap, dark):
        """Кубок и стрелка обновления — тоже часть готовой плитки (см. tile_extra_key)."""
        super().paint_tile(painter, option, index, name, pixmap, dark)
        if index.data(self.COMPLETED_ROLE):
            self._paint_trophy(painter, option)
        if not index.data(self.UPDATE_ROLE):
            return
        rect = QRectF(option.rect)
        right = rect.x() + (rect.width() + self.COVER.width()) / 2
        self.draw_update_badge(painter, QPointF(right - 16, rect.y() + self.PAD + 16), 12)

    @staticmethod
    def draw_update_badge(painter, center, radius):
        """Кружок цвета темы с белой стрелкой вверх — «вышла новая версия»: на обложке и у надписи над списком."""
        k = radius / 12
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(WHITE, 2 * k))
        painter.setBrush(themeColor())
        painter.drawEllipse(center, radius, radius)
        painter.setPen(Qt.NoPen)
        painter.setBrush(WHITE)
        x, y = center.x(), center.y()
        painter.drawPolygon(QPolygonF([QPointF(x, y - 7 * k), QPointF(x + 6 * k, y), QPointF(x + 2.2 * k, y),
                                       QPointF(x + 2.2 * k, y + 6 * k), QPointF(x - 2.2 * k, y + 6 * k),
                                       QPointF(x - 2.2 * k, y), QPointF(x - 6 * k, y)]))
        painter.restore()

    @classmethod
    def update_badge_pixmap(cls, side, ratio=1.0):
        """Тот же значок картинкой side×side точек — для надписи «Есть обновления»."""
        pixmap = QPixmap(round(side * ratio), round(side * ratio))
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        cls.draw_update_badge(painter, QPointF(side / 2, side / 2), side / 2 - 1)
        painter.end()
        return pixmap

    def _paint_trophy(self, painter, option):
        """Пройденная игра: медаль с кубком на левом верхнем углу обложки, как трофей в PlayStation."""
        rect = QRectF(option.rect)
        left = rect.x() + (rect.width() - self.COVER.width()) / 2
        cover = QRectF(left, rect.y() + self.PAD, self.COVER.width(), self.COVER.height())
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        # Медаль — почти в самом углу обложки, но целиком внутри плитки
        medal = 15
        shift = max(3.0, medal - self.PAD)
        center = QPointF(cover.left() + shift, cover.top() + shift)
        face = QLinearGradient(center.x() - medal, center.y() - medal, center.x() + medal, center.y() + medal)
        face.setColorAt(0, QColor(246, 249, 252))
        face.setColorAt(0.5, QColor(196, 208, 222))
        face.setColorAt(1, QColor(132, 148, 168))
        painter.setPen(QPen(QColor(0, 0, 0, 90), 1))  # тень-кромка: медаль отделяется от рамки
        painter.setBrush(face)
        painter.drawEllipse(center, medal, medal)
        painter.setPen(QPen(QColor(255, 255, 255, 230), 1.5))
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(center, medal - 2, medal - 2)
        painter.restore()
        draw_trophy(painter, center, 18, TROPHY_DARK)


def hltb_url(name):
    """Поиск игры на How Long To Beat — сколько её проходить."""
    return f"https://howlongtobeat.com/?q={quote_plus(name)}"


# Сайты, которые во встроенном браузере ломаются: How Long To Beat при прокрутке становится чёрным (из-за его
# рекламы — флаги отрисовки Chromium не помогают). Их программа всегда открывает во внешнем браузере.
EXTERNAL_ONLY_HOSTS = ("howlongtobeat.com",)


def external_only(url):
    host = QUrl(url).host().lower()
    return any(host == h or host.endswith("." + h) for h in EXTERNAL_ONLY_HOSTS)


def link_choice(win, url):
    """Где открыть ссылку: «inside» | «outside» — как выбрано в «Настройках», а если там «Спрашивать» —
    спрашиваем окном. None — окно закрыли без выбора."""
    choice = core.load_settings().get("link_open", "ask")
    if choice in ("inside", "outside"):
        return choice
    dialog = LinkDialog(win, url)
    core.log.info("Открыто окно «Открыть ссылку»: %s", url)
    dialog.exec()
    choice = dialog.choice
    core.log.info("Окно «Открыть ссылку» закрыто: %s%s", choice or "отмена",
                  ", больше не спрашивать" if choice and dialog.remember_box.isChecked() else "")
    if choice and dialog.remember_box.isChecked():
        core.save_settings(link_open=choice)
        win.settings_page.show_link_mode(choice)
    return choice


def pcgamingwiki_url(name):
    """Статья об игре на PCGamingWiki: как запустить старую игру на современной системе, патчи, широкий экран.
    Поиск по названию: если статья с таким названием есть, сайт сразу открывает её."""
    return f"https://www.pcgamingwiki.com/w/index.php?search={quote_plus(name)}&title=Special%3ASearch&go=Go"


# Имена из других частей ui: их подставляет ui/__init__.py, когда загружены все части (части
# ссылаются друг на друга). Импорт ниже — только для подсказок редактора
if TYPE_CHECKING:
    from .dialogs import WARNING_TEXT
    from .game_widgets import WHITE
    from .browser import LinkDialog
