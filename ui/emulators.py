"""Вкладка «Эмуляторы».

Часть пакета ui (раньше — один файл MySteamRandomApp.py)."""

from typing import TYPE_CHECKING
import os
from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QCursor, QDesktopServices
from PySide6.QtWidgets import QFileDialog, QGridLayout, QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import (
    Action, BodyLabel, CheckBox, ComboBox, FluentIcon as FIF, LineEdit, MessageBoxBase, RoundMenu, ScrollArea,
    SubtitleLabel, TransparentPushButton
)
import core

from ._base import Worker
from .ports import NativePortsPage

# --- Вкладка «Эмуляторы» ------------------------------------------------------------
def known_emulators(lib):
    """Эмуляторы, которыми уже запускаются игры из списка: [{"folder", "exe", "emulator"}] без повторов."""
    seen, result = set(), []
    for game in lib.ports:
        key = os.path.normcase(os.path.join(game["folder"], game["exe"]))
        if key not in seen:
            seen.add(key)
            result.append({"folder": game["folder"], "exe": game["exe"],
                           "emulator": game.get("emulator") or core.detect_emulator(game["exe"])})
    return result


class EmulatorPicker(QWidget):
    """Выбор эмулятора: те, что уже знакомы программе по списку «Эмуляторы», и «Другой эмулятор…» — его .exe.
    Какой это эмулятор и для каких он консолей, программа узнаёт по имени файла (core.EMULATORS)."""

    changed = Signal()

    def __init__(self, parent, known, current=None):
        super().__init__(parent)
        self.items = [dict(item) for item in known]
        if current and current.get("exe"):
            index = self._find(current["folder"], current["exe"])
            if index < 0:
                self.items.insert(0, dict(current))
        self.box = ComboBox(self)
        self.box.setMinimumWidth(300)
        self.button = TransparentPushButton("Другой эмулятор…", self, FIF.APPLICATION)
        self.button.setToolTip("Файл запуска эмулятора (.exe). Программа его не запускает — только запоминает "
                               "и сверяет контрольную сумму перед каждым запуском игры")
        self.button.clicked.connect(self._choose)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(self.box, 1)
        layout.addWidget(self.button)
        self._fill()
        if current and current.get("exe"):
            self.box.setCurrentIndex(self._find(current["folder"], current["exe"]))
        self.box.currentIndexChanged.connect(lambda *_: self.changed.emit())

    def _find(self, folder, exe):
        path = os.path.normcase(os.path.join(folder, exe))
        return next((i for i, item in enumerate(self.items)
                     if os.path.normcase(os.path.join(item["folder"], item["exe"])) == path), -1)

    @staticmethod
    def _label(item):
        return f"{core.emulator_title(item['emulator'], item['exe'])} — {os.path.basename(item['folder'])}"

    def _fill(self):
        self.box.blockSignals(True)
        self.box.clear()
        self.box.addItems([self._label(item) for item in self.items] or ["Эмулятор не выбран"])
        self.box.setEnabled(bool(self.items))
        self.box.blockSignals(False)

    def current(self):
        index = self.box.currentIndex()
        return self.items[index] if self.items and 0 <= index < len(self.items) else None

    def _choose(self):
        start = (self.current() or {}).get("folder") or ""
        path, _ = QFileDialog.getOpenFileName(self, "Файл запуска эмулятора", start, "Программы (*.exe)")
        if not path:
            return
        path = os.path.normpath(path)
        folder, exe = os.path.dirname(path), os.path.basename(path)
        index = self._find(folder, exe)
        if index < 0:
            self.items.insert(0, {"folder": folder, "exe": exe, "emulator": core.detect_emulator(exe)})
            self._fill()
            index = 0
        self.box.setCurrentIndex(index)
        self.changed.emit()


def rom_filter(emulator):
    """Фильтр окна выбора файла: образы консолей этого эмулятора и «все файлы»."""
    exts = sorted({ext for s in core.emulator_systems(emulator) for ext in core.EMU_SYSTEMS[s][2]}) \
        or list(core.EMU_ROM_EXTENSIONS)
    return f"Образы игр ({' '.join('*' + e for e in exts)});;Все файлы (*)"


class EmuEditDialog(MessageBoxBase):
    """Игра для эмулятора: название, эмулятор, файл игры (образ или ROM), консоль и параметры запуска.

    Консоль и параметры «сразу в игру» программа подставляет сама — по эмулятору и расширению образа; их видно
    и можно поправить. Сохранить нельзя без эмулятора и без файла игры, а программу или ярлык образом не взять.

    Название: подставляется из имени файла, а потом — из самого диска (код диска и база игр эмулятора, заголовок
    диска); пока пишете своё, ниже подсказки из SteamGridDB. Игра на нескольких дисках — все её диски («Диски…»
    или сами, если они лежат рядом и отличаются только номером диска)."""

    def __init__(self, parent, game, title, known):
        super().__init__(parent)
        self.win = parent
        self.result_game = None
        self.rom = game.get("rom") or ""
        self.discs = list(core.game_discs(game))
        self._custom_args = bool(game.get("args"))  # параметры поправлены вручную — смена консоли их не сбрасывает
        self._auto_name = not game.get("name")  # название подставила программа — его можно заменить найденным на диске
        self._custom_system = bool(game.get("system"))
        self._identify_token = 0
        self.disc_info = {}
        self.viewLayout.addWidget(SubtitleLabel(title, self))

        self.name_edit = LineEdit(self)
        self.name_edit.setText(game.get("name") or "")
        self.name_edit.setPlaceholderText("Подставится из имени файла игры — или начните писать")
        self.name_edit.textEdited.connect(lambda _text: setattr(self, "_auto_name", False))
        key = core.griddb_key()
        # Подсказки по набранному — из SteamGridDB (там есть и консольные игры); без ключа — только с диска
        self.suggestions = LiveSuggestions(self, self.name_edit,
                                           (lambda term: core.griddb_suggestions(term, key)) if key else (lambda term: []),
                                           parent, self._suggestion_label)
        self.suggestions.picked.connect(self._on_suggestion)
        current = {"folder": game["folder"], "exe": game["exe"], "emulator": game.get("emulator") or ""} \
            if game.get("exe") else None
        self.picker = EmulatorPicker(self, known, current)
        self.picker.changed.connect(self._on_emulator)
        self.rom_label = plain_label(self.rom or "Файл игры не выбран", self, caption=True)
        rom_button = TransparentPushButton("Выбрать файл игры…", self, FIF.FOLDER)
        rom_button.setToolTip("Образ диска или ROM: .cue, .chd, .iso, .sfc и т. п. Программа его не запускает — "
                              "только читает начало, чтобы узнать название, и передаёт эмулятору")
        rom_button.clicked.connect(self._choose_rom)
        self.discs_label = plain_label("", self, caption=True)
        discs_button = TransparentPushButton("Диски…", self, fluent_icon("ALBUM", FIF.FOLDER))
        discs_button.setToolTip("Игра на нескольких дисках: выберите сразу все её диски (Ctrl — несколько файлов). "
                                "При запуске программа спросит, с какого диска начать")
        discs_button.clicked.connect(self._choose_discs)
        self.system_box = ComboBox(self)
        self.system_box.setMinimumWidth(240)
        self.system_box.currentIndexChanged.connect(self._on_system)
        self.args_edit = LineEdit(self)
        self.args_edit.setPlaceholderText("{rom} — место файла игры")
        self.args_edit.textEdited.connect(lambda _text: setattr(self, "_custom_args", True))
        args_reset = TransparentPushButton("По умолчанию", self, FIF.CANCEL)
        args_reset.setToolTip("Параметры «сразу в игру» для этого эмулятора")
        args_reset.clicked.connect(self._reset_args)

        form = QGridLayout()
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(8)
        form.addWidget(BodyLabel("Эмулятор", self), 0, 0)
        form.addWidget(self.picker, 0, 1, 1, 2)
        form.addWidget(BodyLabel("Игра", self), 1, 0)
        form.addWidget(self.rom_label, 1, 1)
        form.addWidget(rom_button, 1, 2)
        form.addWidget(BodyLabel("Диски", self), 2, 0)
        form.addWidget(self.discs_label, 2, 1)
        form.addWidget(discs_button, 2, 2)
        form.addWidget(BodyLabel("Название", self), 3, 0)
        form.addWidget(self.name_edit, 3, 1, 1, 2)
        form.addWidget(self.suggestions, 4, 1, 1, 2)
        form.addWidget(BodyLabel("Консоль", self), 5, 0)
        form.addWidget(self.system_box, 5, 1, 1, 2, Qt.AlignLeft)
        form.addWidget(BodyLabel("Параметры", self), 6, 0)
        form.addWidget(self.args_edit, 6, 1)
        form.addWidget(args_reset, 6, 2)
        form.setColumnStretch(1, 1)
        self.viewLayout.addLayout(form)
        self.about = plain_label("", self, caption=True)
        self.viewLayout.addWidget(self.about)
        self.status = plain_label("", self, caption=True)
        self.status.setTextColor(*WARNING_TEXT)
        self.status.hide()
        self.viewLayout.addWidget(self.status)

        self.widget.setMinimumWidth(680)
        self.widget.setMaximumWidth(680)
        self.yesButton.setText("Сохранить")
        self.yesButton.clicked.disconnect()
        self.yesButton.clicked.connect(self._save)
        self.cancelButton.setText("Отмена")
        self._fill_systems(game.get("system") or "")
        if game.get("args"):
            self.args_edit.setText(core.join_emulator_args(game["args"]))
        else:
            self._reset_args()
        self._update_discs()
        self._update_about()
        if self.rom:
            self._identify()

    def _emulator_key(self):
        item = self.picker.current()
        return (item or {}).get("emulator") or ""

    def _fill_systems(self, wanted=""):
        key = self._emulator_key()
        systems = core.emulator_systems(key) + ["other"]
        if wanted and wanted not in systems:
            systems.insert(0, wanted)
        if not wanted:
            wanted = core.guess_system(key, self.rom) if self.rom else systems[0]
        self._systems = systems
        self.system_box.blockSignals(True)
        self.system_box.clear()
        self.system_box.addItems([core.emu_system_title(s) for s in systems])
        self.system_box.setCurrentIndex(systems.index(wanted) if wanted in systems else 0)
        self.system_box.blockSignals(False)

    def _system(self):
        index = self.system_box.currentIndex()
        return self._systems[index] if 0 <= index < len(self._systems) else "other"

    def _reset_args(self):
        self._custom_args = False
        self.args_edit.setText(core.join_emulator_args(core.default_emulator_args(self._emulator_key(), self._system())))

    def _on_emulator(self):
        self._fill_systems()
        self._reset_args()
        self._update_about()
        if self.rom:
            self._identify()  # база игр — в папке эмулятора: у другого эмулятора она своя

    def _on_system(self, *_):
        self._custom_system = True  # консоль выбрали вручную — прочитанная с диска её не заменит
        if not self._custom_args:
            self._reset_args()  # у RetroArch от консоли зависит ядро
        self._update_about()

    def _update_about(self):
        item = self.picker.current()
        if not item:
            text = "Выберите эмулятор — его файл запуска (.exe). Игры запускаются в нём сразу, без его меню."
        elif item["emulator"]:
            site = core.emulator_site(item["emulator"])
            text = (f"{core.emulator_title(item['emulator'])} — эмулятор: "
                    f"{', '.join(core.emu_system_title(s) for s in core.emulator_systems(item['emulator']))}."
                    + (f" Сайт: {site}." if site else "") +
                    " Параметры подставлены — с ними игра откроется сразу, без меню эмулятора.")
        else:
            text = ("Этот эмулятор программе не знаком — игра откроется параметром «файл игры». Если эмулятор "
                    "при этом показывает своё меню, впишите его параметры «сразу в игру» — они есть в его справке.")
        if self.disc_info.get("serial"):
            text += f" Код диска: {self.disc_info['serial']}."
        self.about.setText(text + " Описание, скриншоты и трейлер — из Steam («Найти в Steam»), если игра там "
                                  "есть, или из Википедии; обложки — из SteamGridDB.")

    # --- Название: с диска и подсказки ---
    @staticmethod
    def _suggestion_label(item):
        if item.get("detail"):
            return f"{item['name']}   ·   {item['detail']}"
        return f"{item['name']} ({item['year']})" if item.get("year") else item["name"]

    def _on_suggestion(self, item):
        self.name_edit.setText(item["name"])
        self._auto_name = False
        self.suggestions.clear_found()

    def _identify(self):
        """Прочитать начало образа: код диска, название из заголовка и из базы эмулятора — в фоне."""
        self._identify_token += 1
        token = self._identify_token
        self.disc_info = {}
        self.suggestions.set_fixed([])
        folder = (self.picker.current() or {}).get("folder") or ""
        worker = Worker(core.identify_rom, self.rom, folder, parent=self.win)
        worker.finished.connect(lambda info: self._on_identified(token, info))
        worker.start()

    def _on_identified(self, token, info):
        try:
            if token != self._identify_token:
                return
            self.disc_info = info or {}
            serial = self.disc_info.get("serial") or ""
            fixed = []
            if self.disc_info.get("name"):
                fixed.append({"name": self.disc_info["name"], "detail": f"по коду диска {serial}"})
            if self.disc_info.get("title") and self.disc_info["title"] != self.disc_info.get("name"):
                fixed.append({"name": self.disc_info["title"], "detail": "из заголовка диска"})
            self.suggestions.set_fixed(fixed)
            if fixed and self._auto_name:  # название из имени файла — заменяем найденным на диске
                self.name_edit.setText(fixed[0]["name"])
            system = self.disc_info.get("system")
            if system and not self._custom_system and system in self._systems and system != self._system():
                self._fill_systems(system)
                if not self._custom_args:
                    self._reset_args()
            self._update_about()
        except RuntimeError:
            pass  # окно уже закрыли

    # --- Файл игры и диски ---
    def _update_discs(self):
        if len(self.discs) > 1:
            current = next((i for i, d in enumerate(self.discs, 1) if core.same_path(d, self.rom)), 1)
            text = f"Дисков: {len(self.discs)} — " + ", ".join(
                f"{i}: {os.path.basename(d)}" for i, d in enumerate(self.discs, 1))
            text += f". Сейчас — диск {current}; при запуске программа спросит, какой вставить."
        else:
            text = "Один диск. У игры их несколько — «Диски…», выберите все сразу."
        self.discs_label.setText(text)

    def _set_rom(self, path, discs):
        self.rom = path
        self.discs = discs
        self.rom_label.setText(path)
        if not self.name_edit.text().strip() or self._auto_name:
            self.name_edit.setText(core.rom_name(path))
            self._auto_name = True
        self._custom_system = False  # другой файл — консоль снова по нему
        self._fill_systems(core.guess_system(self._emulator_key(), path))
        if not self._custom_args:
            self._reset_args()
        self._update_discs()
        self.status.hide()
        self._identify()

    def _choose_rom(self):
        start = os.path.dirname(self.rom) if self.rom else (core.load_settings().get("emus_root") or "")
        path, _ = QFileDialog.getOpenFileName(self, "Файл игры", start, rom_filter(self._emulator_key()))
        if not path:
            return
        path = os.path.normpath(path)
        problem = core.rom_problem(path)
        if problem:
            self._warn(problem[:1].upper() + problem[1:] + ".")
            return
        # Остальные диски этой игры, если они лежат рядом: «… (Disc 1)», «… (Disc 2)»
        self._set_rom(path, core.find_disc_set(path))

    def _choose_discs(self):
        start = os.path.dirname(self.rom) if self.rom else (core.load_settings().get("emus_root") or "")
        paths, _ = QFileDialog.getOpenFileNames(self, "Все диски игры", start, rom_filter(self._emulator_key()))
        if not paths:
            return
        paths = [os.path.normpath(p) for p in paths]
        for path in paths:
            problem = core.rom_problem(path)
            if problem:
                self._warn(f"{os.path.basename(path)}: {problem}.")
                return
        if len(paths) > core.EMU_DISCS_MAX:
            self._warn(f"Дисков больше {core.EMU_DISCS_MAX} — выберите только диски этой игры.")
            return
        discs = core.sort_discs(paths)
        keep = next((d for d in discs if core.same_path(d, self.rom)), None)
        self._set_rom(keep or discs[0], discs if len(discs) > 1 else [discs[0]])

    def _warn(self, text):
        self.status.setText(text)
        self.status.show()

    def _save(self):
        item = self.picker.current()
        name = core.title_name(self.name_edit.text() or core.rom_name(self.rom))
        problem = core.rom_problem(self.rom)
        try:
            args = core.split_emulator_args(self.args_edit.text())
        except ValueError as e:
            self._warn(f"Параметры: {e}.")
            return
        if not item:
            self._warn("Выберите эмулятор.")
        elif problem:
            self._warn(problem[:1].upper() + problem[1:] + ".")
        elif not name:
            self._warn("Впишите название игры.")
        elif not any("{rom" in a for a in args):
            self._warn("В параметрах нет {rom} — эмулятор не узнает, какую игру открыть. Нажмите «По умолчанию».")
        else:
            self.result_game = {"name": name, "folder": item["folder"], "exe": item["exe"],
                                "emulator": item["emulator"], "rom": self.rom, "system": self._system(),
                                "args": args}
            if len(self.discs) > 1 and any(core.same_path(d, self.rom) for d in self.discs):
                self.result_game["discs"] = list(self.discs)
            self.accept()


class EmuScanDialog(MessageBoxBase):
    """Игры, найденные в папке для эмулятора: какие добавить. Консоль у каждой угадана по расширению файла."""

    WIDTH = 620

    def __init__(self, parent, scan, emulator):
        super().__init__(parent)
        self.rows = []
        found = scan["found"]
        self.viewLayout.addWidget(SubtitleLabel("Найдены игры", self))
        parts = [f"Найдено: {len(found)}"] + ([f"уже в списке: {scan['known']}"] if scan["known"] else [])
        self.viewLayout.addWidget(plain_label(
            " · ".join(parts) + f". Запускаться будут в {core.emulator_title(emulator['emulator'], emulator['exe'])}. "
            "Программа ничего не запускала — только посмотрела, какие файлы лежат в папке.", self, caption=True))
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 14, 0)
        layout.setSpacing(4)
        for game in found:
            box = CheckBox(game["name"], body)
            box.setChecked(True)
            box.stateChanged.connect(self._update)
            layout.addWidget(box)
            caption = plain_label(f"{core.emu_system_title(game['system'])} · {os.path.basename(game['rom'])}"
                                  + (f" · дисков: {len(game['discs'])}" if game.get("discs") else ""), body,
                                  caption=True)
            caption.setContentsMargins(28, 0, 0, 8)
            layout.addWidget(caption)
            self.rows.append((game, box))
        layout.addStretch(1)
        scroll = ScrollArea(self)
        scroll.setWidget(body)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget {background: transparent; border: none}")
        scroll.setFixedHeight(min(layout.totalHeightForWidth(self.WIDTH) + 8, max(240, parent.height() - 320)))
        self.viewLayout.addWidget(scroll)
        self.viewLayout.addWidget(plain_label("Консоль, название и параметры запуска можно поправить потом: правый "
                                              "клик по игре → «Изменить…».", self, caption=True))
        self.widget.setMinimumWidth(self.WIDTH + 48)
        self.widget.setMaximumWidth(self.WIDTH + 48)
        self.cancelButton.setText("Отмена")
        self._update()

    def _update(self, *_):
        count = len(self.selected())
        self.yesButton.setText(f"Добавить ({count})" if count else "Добавить")
        self.yesButton.setEnabled(bool(count))

    def selected(self):
        return [game for game, box in self.rows if box.isChecked()]


class EmuFolderDialog(MessageBoxBase):
    """«Добавить папку с играми»: каким эмулятором их запускать и в какой папке лежат образы."""

    def __init__(self, parent, known, folder=""):
        super().__init__(parent)
        self.folder = folder
        self.viewLayout.addWidget(SubtitleLabel("Папка с играми для эмулятора", self))
        self.viewLayout.addWidget(plain_label(
            "Программа найдёт в папке (и в подпапках) образы игр для консолей этого эмулятора — .cue, .chd, .iso, "
            ".sfc и т. п. Дорожки одного диска (.bin при .cue) и диски из .m3u станут одной игрой, как и диски одной "
            "игры: «(Disc 1)», «(Disc 2)».", self,
            caption=True))
        self.picker = EmulatorPicker(self, known, known[0] if known else None)
        self.folder_label = plain_label(folder or "Папка не выбрана", self, caption=True)
        folder_button = TransparentPushButton("Выбрать папку…", self, FIF.FOLDER)
        folder_button.clicked.connect(self._choose_folder)
        form = QGridLayout()
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(8)
        form.addWidget(BodyLabel("Эмулятор", self), 0, 0)
        form.addWidget(self.picker, 0, 1, 1, 2)
        form.addWidget(BodyLabel("Папка", self), 1, 0)
        form.addWidget(self.folder_label, 1, 1)
        form.addWidget(folder_button, 1, 2)
        form.setColumnStretch(1, 1)
        self.viewLayout.addLayout(form)
        self.status = plain_label("", self, caption=True)
        self.status.setTextColor(*WARNING_TEXT)
        self.status.hide()
        self.viewLayout.addWidget(self.status)
        self.widget.setMinimumWidth(640)
        self.widget.setMaximumWidth(640)
        self.yesButton.setText("Найти игры")
        self.yesButton.clicked.disconnect()
        self.yesButton.clicked.connect(self._go)
        self.cancelButton.setText("Отмена")

    def _choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Папка с играми для эмулятора", self.folder)
        if folder:
            self.folder = os.path.normpath(folder)
            self.folder_label.setText(self.folder)
            self.status.hide()

    def _go(self):
        if not self.picker.current():
            self.status.setText("Выберите эмулятор — его файл запуска (.exe).")
        elif not self.folder or not os.path.isdir(self.folder):
            self.status.setText("Выберите папку, в которой лежат игры.")
        else:
            self.accept()
            return
        self.status.show()


class EmuGamesPage(NativePortsPage):
    """Вкладка «Эмуляторы»: игры для консолей, которые запускает эмулятор на этом ПК, — сразу в игру, без меню
    эмулятора. Добавить — по одной (эмулятор и файл игры) или папкой с образами. Какой это эмулятор и для какой
    консоли игра, программа узнаёт сама; на обложке — рамка с названием консоли.

    Страница игры — как у дисковых: описание из Steam или Википедии, скриншоты, заметки, обложки из SteamGridDB.
    Вместо GitHub — сайт эмулятора; версий и обновлений нет. Время в игре и снимки экрана — как у портов: по
    программе эмулятора. Свой список — emulators.json."""

    OBJECT_NAME = "emuGamesPage"
    LIBRARY = "emus"
    ROOT_SETTING = "emus_root"
    GITHUB = False
    KIND = "emu"
    EXTRA_FIELDS = ("rom", "args", "system", "emulator", "discs")
    T = {
        "title": "Эмуляторы",
        "empty_title": "Игры для консолей — в эмуляторе на ПК",
        "empty_text": "PlayStation, SNES, Sega Saturn и другие консоли: укажите эмулятор (DuckStation, PCSX2, Dolphin, "
                      "RetroArch…) и файл игры — программа сама узнает эмулятор и консоль и будет запускать игру "
                      "сразу, без меню эмулятора. На обложке — рамка с названием консоли. Описание — из Steam или "
                      "Википедии, обложки — из SteamGridDB.",
        "root_button": "Добавить папку с играми",
        "add_button": "Добавить игру",
        "add_title": "Добавить игру для эмулятора",
        "count": "Игр: {n}",
        "none": "Игр пока нет",
        "scan_busy": "Ищу игры…",
        "nothing_new": "Новых игр не нашлось",
        "all_known": "Все игры из этой папки уже в списке ({n}).",
        "add_busy": "Добавляю игры…",
        "added": "Добавлено игр: {n}",
        "not_added": "Игры не добавлены",
        "already": "Эта игра уже в списке",
        "no_folder": "Папки с игрой нет",
        "no_folder_text": "Файл игры перенесли или удалили. Укажите новый: «Изменить…».",
        "root_missing": "Папки с играми нет",
        "root_missing_text": "Выберите её заново: «Добавить папку с играми».",
        "saved": "Игра сохранена",
        "removed": "Убрано игр: {n}",
        "remove_confirm": "{names} — игр: {n}. Файлы игр и эмулятор на диске останутся, программа их не трогает.",
        "remove_tip": "Файл игры и эмулятор на диске останутся",
        "edit_tip": "Название, эмулятор, файл игры, консоль и параметры запуска",
        "exe_missing": "«{name}»: эмулятор {exe} не найден — его перенесли или удалили. Укажите новый: «Изменить…».",
        "exe_changed": "«{name}»: {exe} — уже не тот файл эмулятора, что был при добавлении игры. Если вы обновили "
                       "эмулятор — всё в порядке. Если нет — файл мог заменить кто-то другой, и запускать его не "
                       "стоит.\n\nЗапустить?",
        "not_launched": "Игра не запустилась",
        "back": "К эмуляторам",
        "steam_hint": "Программа найдёт игру в магазине Steam (если она там есть — например, переиздание) и возьмёт "
                      "оттуда описание, оценки, скриншоты и трейлер. Запускаться игра будет по-прежнему в эмуляторе. "
                      "Ключ и вход для поиска не нужны.",
        "steam_linked": "Описание, скриншоты и отзывы — оттуда; запускается игра по-прежнему в эмуляторе.",
    }

    def __init__(self, window):
        super().__init__(window)
        self.root_button.setToolTip("Эмулятор и папка с образами игр. Ничего не запускается — программа только "
                                    "смотрит, какие файлы там лежат")
        self.rescan_button.setToolTip("Ещё раз просмотреть папку, из которой добавляли игры в прошлый раз")

    def _known(self):
        return known_emulators(self.lib)

    def _known_roms(self, skip=None):
        """Файлы игр, которые уже в списке, — со всеми дисками."""
        return [d for g in self.lib.ports if g is not skip for d in core.game_discs(g)]

    def open_folder(self, port):
        folder = os.path.dirname(port.get("rom") or "") if port else ""
        if folder and os.path.isdir(folder):
            QDesktopServices.openUrl(QUrl.fromLocalFile(folder))
        elif port:
            notify("warning", self.win, self.T["no_folder"], self.T["no_folder_text"])

    # --- Запуск: игра на нескольких дисках ---
    def launch(self, port, disc=None):
        """У игры несколько дисков — сначала меню «с какого диска»: выбранный запоминается, в следующий раз он
        отмечен. Сменить диск посреди игры — в меню самого эмулятора (у многих — «Сменить диск»)."""
        discs = core.game_discs(port) if port else []
        if len(discs) > 1 and self.LAUNCH and not port.get("completed_at"):
            if disc is None:
                self._disc_menu(port, discs)
                return
            if not any(core.same_path(disc, d) for d in discs):
                return
            if not core.same_path(disc, port.get("rom")):
                old = port.get("rom")
                port["rom"] = disc
                if not self.save():
                    port["rom"] = old
                    return
                self.win.portsChanged.emit()
        super().launch(port)

    def _disc_menu(self, port, discs):
        menu = RoundMenu(parent=self)
        played = bool(port.get("last_played"))
        for number, disc in enumerate(discs, 1):
            current = core.same_path(disc, port.get("rom"))
            text = f"Диск {number}" + (" — в прошлый раз" if current and played else "")
            action = Action(FIF.PLAY if current else fluent_icon("ALBUM", FIF.FOLDER), text, menu)
            action.setToolTip(os.path.basename(disc))
            action.triggered.connect(lambda _=False, d=disc: self.launch(port, d))
            menu.addAction(action)
        menu.exec(QCursor.pos())

    # --- Добавление ---
    def add_root(self, folder=""):
        dialog = EmuFolderDialog(self.win, self._known(), folder or core.load_settings().get(self.ROOT_SETTING) or "")
        core.log.info("Открыто окно «Папка с играми для эмулятора»")
        accepted = dialog.exec()
        emulator, folder = dialog.picker.current(), dialog.folder
        dialog.deleteLater()
        if not accepted or not emulator:
            return
        core.save_settings(**{self.ROOT_SETTING: folder})
        show_busy(self.win, self.T["scan_busy"], "Смотрю, какие файлы игр лежат в папке. Ничего не запускаю.")
        worker = Worker(core.scan_roms, folder, emulator["emulator"], self._known_roms(), parent=self)
        worker.finished.connect(lambda scan: self._on_roms(scan, emulator))
        worker.failed.connect(lambda message: (hide_busy(self.win), notify(
            "error", self.win, "Папку не удалось просмотреть", message.split(": ", 1)[-1])))
        worker.start()

    def find_new(self):
        root = core.load_settings().get(self.ROOT_SETTING)
        if not root or not os.path.isdir(root):
            notify("warning", self.win, self.T["root_missing"], self.T["root_missing_text"])
            return
        self.add_root(root)

    def _on_roms(self, scan, emulator):
        hide_busy(self.win)
        if not scan["found"]:
            text = (self.T["all_known"].format(n=scan["known"]) if scan["known"] else
                    "В папке нет файлов игр для консолей этого эмулятора.")
            notify("info", self.win, self.T["nothing_new"], text, 6000)
            return
        dialog = EmuScanDialog(self.win, scan, emulator)
        core.log.info("Открыто окно «Найдены игры» (эмулятор): %d", len(scan["found"]))
        accepted = dialog.exec()
        games = dialog.selected()
        dialog.deleteLater()
        if accepted and games:
            self._add_ports([dict({"name": g["name"], "folder": emulator["folder"], "exe": emulator["exe"],
                                   "emulator": emulator["emulator"], "rom": g["rom"], "system": g["system"],
                                   "args": core.default_emulator_args(emulator["emulator"], g["system"])},
                                  **({"discs": g["discs"]} if g.get("discs") else {}))
                             for g in games])

    def add_one(self):
        dialog = EmuEditDialog(self.win, {"folder": "", "exe": ""}, self.T["add_title"], self._known())
        core.log.info("Открыто окно «%s»", self.T["add_title"])
        accepted = dialog.exec()
        result = dialog.result_game
        dialog.deleteLater()
        if not accepted or not result:
            return
        known = self._known_roms()
        twin = next((d for d in core.game_discs(result) if any(core.same_path(d, k) for k in known)), None)
        if twin:
            notify("info", self.win, self.T["already"], os.path.basename(twin))
            return
        core.save_settings(**{self.ROOT_SETTING: os.path.dirname(result["rom"])})
        self._add_ports([result])

    # --- Изменение ---
    def edit(self, port):
        if not port:
            return
        dialog = EmuEditDialog(self.win, port, f"«{port['name']}»", self._known())
        accepted = dialog.exec()
        result = dialog.result_game
        dialog.deleteLater()
        if not accepted or not result or not any(p is port for p in self.lib.ports):
            return
        name = self.lib.unique_name(result["name"], skip=port)
        if name != port["name"]:
            self._move_cover(port["name"], name, port)
            port["name"] = name
        exe_changed = not core.same_path(result["folder"], port["folder"]) or result["exe"] != port["exe"]
        port.update(folder=result["folder"], exe=result["exe"], emulator=result["emulator"], rom=result["rom"],
                    system=result["system"], args=result["args"])
        if result.get("discs"):
            port["discs"] = result["discs"]
        else:
            port.pop("discs", None)
        if exe_changed:
            port["fingerprint"] = {}  # пересчитаем: другой эмулятор выбрал сам пользователь
            worker = Worker(core.port_fingerprint, dict(port), parent=self)
            worker.finished.connect(lambda fingerprint: (port.update(fingerprint=fingerprint), self.save()))
            worker.start()
        if not self.save():
            return
        core.log.info("%s: «%s» изменена (%s, %s)", self.T["title"], port["name"],
                      core.emulator_title(port["emulator"], port["exe"]), core.emu_system_title(port["system"]))
        self.win.portsChanged.emit()
        if self.page.port is port:
            self.page.show_port(port, keep_origin=True)
        notify("success", self.win, self.T["saved"], f"«{port['name']}»")


# Имена из других частей ui: их подставляет ui/__init__.py, когда загружены все части (части
# ссылаются друг на друга). Импорт ниже — только для подсказок редактора
if TYPE_CHECKING:
    from .common import hide_busy, notify, show_busy
    from .player import fluent_icon
    from .dialogs import WARNING_TEXT
    from .port_widgets import plain_label
    from .suggestions import LiveSuggestions
