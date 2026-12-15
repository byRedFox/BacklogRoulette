"""Страница «Настройки».

Часть пакета ui (раньше — один файл MySteamRandomApp.py)."""

from typing import TYPE_CHECKING
import os
import re
import sys
import time
from PySide6.QtCore import QRectF, QStandardPaths, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QGridLayout, QHBoxLayout, QLayout, QSystemTrayIcon, QVBoxLayout, QWidget
)
from qfluentwidgets import (
    BodyLabel, CaptionLabel, CheckBox, ComboBox, FluentIcon as FIF, LineEdit, PasswordLineEdit, PrimaryPushButton,
    ProgressBar, PushButton, ScrollArea, SubtitleLabel, SwitchButton, TitleLabel, TransparentPushButton,
    isDarkTheme, setTheme
)
import core

from ._base import QWebEngineView, REPO_URL, THEMES, THEME_KEYS, THEME_TITLES, Worker, __version__

# --- Страница «Настройки» ---------------------------------------------------
class SettingsSection(QWidget):
    """Раздел «Настроек» карточкой: значок и заголовок сверху, под ними — сами настройки. Так видно, где
    кончается один раздел и начинается другой."""

    PAD = 20
    ICON = 20
    GAP = 12  # между значком и заголовком
    RADIUS = 8

    def __init__(self, icon, title, parent):
        super().__init__(parent)
        self.icon = icon
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(self.PAD, self.PAD - 4, self.PAD, self.PAD)
        self.body.setSpacing(10)
        self.title_label = SubtitleLabel(title, self)
        head = QHBoxLayout()
        head.setSpacing(0)
        # Место под значок вместе с промежутком: у пустого места раскладка свой промежуток не ставит
        head.addSpacing(self.ICON + self.GAP)
        head.addWidget(self.title_label)
        head.addStretch(1)
        self.body.addLayout(head)
        self.body.addSpacing(2)

    def add(self, item, stretch=0, alignment=None):
        if isinstance(item, QLayout):
            self.body.addLayout(item, stretch)
        elif alignment is not None:
            self.body.addWidget(item, stretch, alignment)
        else:
            self.body.addWidget(item, stretch)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        dark = isDarkTheme()
        painter.setPen(QPen(QColor(255, 255, 255, 24) if dark else QColor(0, 0, 0, 20), 1))
        painter.setBrush(QColor(255, 255, 255, 13) if dark else QColor(255, 255, 255, 170))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), self.RADIUS, self.RADIUS)
        title = self.title_label.geometry()
        rect = QRectF(self.PAD, title.center().y() - self.ICON / 2 + 1, self.ICON, self.ICON)
        self.icon.render(painter, rect)


class SettingsPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.setObjectName("settingsPage")
        self.win = window
        settings = self.win.settings

        self.griddb_edit = PasswordLineEdit(self)
        self.griddb_edit.setText(settings["griddb_api_key"])
        self.steam_key_edit = PasswordLineEdit(self)
        self.steam_key_edit.setText(settings["steam_api_key"])
        self.steam_id_edit = LineEdit(self)
        self.steam_id_edit.setText(settings["steam_id"])
        self.save_button = PrimaryPushButton("Сохранить ключи", self, FIF.SAVE)
        self.save_button.clicked.connect(self.save_keys)
        login_button = PushButton("Войти через Steam", self, FIF.PEOPLE)
        login_button.setToolTip("Вход на сайте Steam в вашем браузере и ключ Steam Web API — по шагам")
        login_button.clicked.connect(self.win.run_steam_setup)
        forget_button = PushButton("Удалить ключ и выйти", self, FIF.DELETE)
        forget_button.setToolTip("Стереть ключ Steam Web API и SteamID с этого компьютера")
        forget_button.clicked.connect(self.forget_steam)
        grid_button = PushButton("Ключ SteamGridDB", self, FIF.PHOTO)
        grid_button.setToolTip("Что даёт ключ SteamGridDB и как его получить — по шагам, с проверкой ключа")
        grid_button.clicked.connect(self.win.run_griddb_setup)
        # Кнопки — с переносом строк: в окне на половину экрана они не сжимаются и не обрезают надписи
        key_buttons = QWidget(self)
        key_flow = CenteredFlowLayout(key_buttons, spacing=8, center=False)
        for button in (self.save_button, login_button, grid_button, forget_button):
            key_flow.addWidget(button)

        keys = QGridLayout()
        keys.setHorizontalSpacing(16)
        keys.setVerticalSpacing(4)
        rows = [
            ("SteamGridDB API key", self.griddb_edit,
             "Обложки, фоны и живые фоны — необязательно; как получить — кнопка «Ключ SteamGridDB». "
             "Хранится зашифрованным, только на этом ПК"),
            ("Steam Web API key", self.steam_key_edit,
             "steamcommunity.com/dev/apikey (импорт библиотеки). Хранится зашифрованным, только на этом ПК"),
            ("SteamID64", self.steam_id_edit, "17 цифр, например 7656119…; проще — «Войти через Steam»"),
        ]
        for row, (label, edit, hint) in enumerate(rows):
            edit.setMinimumWidth(260)  # шире — окно на половину экрана уже не вмещает строку
            keys.addWidget(BodyLabel(label, self), row * 2, 0)
            keys.addWidget(edit, row * 2, 1)
            keys.addWidget(CaptionLabel(hint, self), row * 2 + 1, 1, 1, 2)
        keys.setColumnStretch(2, 1)

        # Фоновая музыка: встроенная тема или своя папка/трек. Саундтреки Steam — на своей вкладке.
        # До 2.2 своя папка жила только в music_path — запоминаем её отдельно, чтобы не потерялась
        if (not settings.get("music_custom") and settings["music_path"]
                and not core.is_steam_music(settings["music_path"])):
            core.save_settings(music_custom=settings["music_path"])
        self.music_edit = LineEdit(self)
        self.music_edit.setReadOnly(True)
        self.music_edit.setMinimumWidth(260)
        builtin_button = PushButton("Встроенная тема", self, FIF.HOME)
        builtin_button.clicked.connect(self.play_builtin)
        self.custom_button = PushButton("Своя музыка", self, FIF.PLAY)
        self.custom_button.clicked.connect(self.play_custom)
        choose_file = PushButton("Файл…", self, FIF.MUSIC)
        choose_file.clicked.connect(self.choose_music_file)
        choose_folder = PushButton("Папка…", self, FIF.FOLDER)
        choose_folder.setToolTip("Все треки из папки и подпапок")
        choose_folder.clicked.connect(self.choose_music_folder)
        music_buttons = QWidget(self)
        music_flow = CenteredFlowLayout(music_buttons, spacing=8, center=False)
        for button in (builtin_button, self.custom_button, choose_file, choose_folder):
            music_flow.addWidget(button)

        self.sounds_switch = SwitchButton(self)
        self.sounds_switch.setOnText("Вкл")
        self.sounds_switch.setOffText("Выкл")
        self.sounds_switch.setChecked(settings["sounds_enabled"])
        self.sounds_switch.checkedChanged.connect(self.set_sounds_enabled)
        # Фоновая музыка целиком: включена — при запуске играет то, что играло в прошлый раз
        self.music_switch = SwitchButton(self)
        self.music_switch.setOnText("Вкл")
        self.music_switch.setOffText("Выкл")
        self.music_switch.setChecked(bool(settings["music_enabled"]))
        self.music_switch.checkedChanged.connect(self.set_music_enabled)
        self.win.music.stateChanged.connect(self._show_music_enabled)  # и кнопка динамика в мини-плеере

        sound = QGridLayout()
        sound.setHorizontalSpacing(16)
        sound.setVerticalSpacing(8)
        sound.addWidget(BodyLabel("Фоновая музыка", self), 0, 0)
        sound.addWidget(self.music_switch, 0, 1)
        music_hint = CaptionLabel("Включена — при запуске программы играет то же, что и в прошлый раз: встроенная "
                                  "тема, саундтрек Steam или своя музыка. Выключить и включить можно и кнопкой "
                                  "с динамиком в мини-плеере.", self)
        music_hint.setWordWrap(True)
        sound.addWidget(music_hint, 1, 1, 1, 2)
        sound.addWidget(BodyLabel("Музыка", self), 2, 0)
        sound.addWidget(self.music_edit, 2, 1)
        sound.addWidget(music_buttons, 3, 1, 1, 2)
        sound.addWidget(CaptionLabel("Саундтреки Steam, громкость и плеер — на вкладке «Саундтреки». "
                                     "Пауза, треки и «вперемешку» — кнопками справа вверху на рулетке.", self),
                        4, 1, 1, 2)
        sound.addWidget(BodyLabel("Звуки барабана", self), 5, 0)
        sound.addWidget(self.sounds_switch, 5, 1)
        sound.setColumnStretch(2, 1)
        self.credit_label = CaptionLabel("Встроенная тема: «Soliloquy» — Matthew Pablo (matthewpablo.com), "
                                         "лицензия CC-BY 3.0, opengameart.org/content/soliloquy", self)
        self.credit_label.setWordWrap(True)
        self.win.music.trackChanged.connect(self.update_music)
        self.update_music()

        self.theme_box = ComboBox(self)
        self.theme_box.addItems(THEME_TITLES)
        theme = settings["theme"] if settings["theme"] in THEME_KEYS else "auto"
        self.theme_box.setCurrentIndex(THEME_KEYS.index(theme))
        self.theme_box.currentIndexChanged.connect(self.change_theme)

        appearance = QHBoxLayout()
        appearance.addWidget(BodyLabel("Тема", self))
        appearance.addSpacing(16)
        appearance.addWidget(self.theme_box)
        appearance.addStretch(1)
        # Подложка из выделенных игр — кому-то она мешает, поэтому выключается
        self.selection_switch = SwitchButton(self)
        self.selection_switch.setOnText("Вкл")
        self.selection_switch.setOffText("Выкл")
        self.selection_switch.setChecked(bool(settings.get("selection_backdrop", True)))
        self.selection_switch.checkedChanged.connect(self.set_selection_backdrop)
        selection_row = QHBoxLayout()
        selection_row.addWidget(BodyLabel("Подложка из выделенных игр", self))
        selection_row.addSpacing(16)
        selection_row.addWidget(self.selection_switch)
        selection_row.addStretch(1)
        selection_hint = CaptionLabel("Выделили игру на вкладке с играми — за списком её обложка под матовым "
                                      "стеклом, несколько — коллаж из их обложек", self)
        selection_hint.setWordWrap(True)

        # Перевод описаний и отзывов: Google, а когда он не отвечает — модулем на этом ПК
        self.translate_box = ComboBox(self)
        self.translate_box.addItems(TRANSLATE_MODE_TITLES)
        self.translate_box.setCurrentIndex(core.TRANSLATE_MODES.index(core.translate_mode()))
        self.translate_box.currentIndexChanged.connect(self.change_translate_mode)
        translate_row = QHBoxLayout()
        translate_row.addWidget(BodyLabel("Переводить", self))
        translate_row.addSpacing(16)
        translate_row.addWidget(self.translate_box)
        translate_row.addStretch(1)
        self.model_button = PushButton("Скачать модуль перевода", self, FIF.DOWNLOAD)
        self.model_button.clicked.connect(self.toggle_local_model)
        self.model_bar = ProgressBar(self)
        self.model_bar.setFixedWidth(320)
        self.model_bar.hide()
        model_row = QHBoxLayout()
        model_row.setSpacing(12)
        model_row.addWidget(self.model_button)
        model_row.addWidget(self.model_bar)
        model_row.addStretch(1)
        self.model_status = CaptionLabel("", self)
        self.model_status.setWordWrap(True)
        self._model_busy = False
        self.update_translator()

        # Где открывать ссылки с карточки игры (Metacritic, отзывы, обзоры)
        self.link_box = ComboBox(self)
        self.link_box.addItems(LINK_MODE_TITLES)
        self.show_link_mode(core.load_settings().get("link_open", "ask"))
        self.link_box.currentIndexChanged.connect(self.change_link_mode)
        links = QHBoxLayout()
        links.addWidget(BodyLabel("Открывать ссылки", self))
        links.addSpacing(16)
        links.addWidget(self.link_box)
        links.addStretch(1)
        links_hint = CaptionLabel("Для ссылок с карточки игры: Metacritic, отзывы Steam, обзоры изданий", self)
        if not QWebEngineView:
            self.link_box.setEnabled(False)
            links_hint.setText("Встроенный браузер недоступен — ссылки открываются во внешнем браузере")

        # Встроенный браузер помнит вход в магазин Steam — даём его стереть
        store_logout = PushButton("Выйти из магазина Steam", self, FIF.CLOSE)
        store_logout.clicked.connect(self.forget_store_login)
        store_logout.setEnabled(bool(QWebEngineView))
        store_hint = CaptionLabel("Встроенный браузер помнит вход в магазин Steam: по нему программа узнаёт, какие "
                                  "саундтреки вы купили. Кнопка стирает этот вход и куки всех сайтов браузера.", self)
        store_hint.setWordWrap(True)

        # Обновление программы: о новой версии сообщает GitHub, ставится она только по кнопке «Обновить»
        self.update_status = BodyLabel("", self)
        self.update_status.setWordWrap(True)
        self.update_notes = CaptionLabel("", self)
        self.update_notes.setWordWrap(True)
        self.update_notes.setTextFormat(Qt.MarkdownText)  # заметка к релизу на GitHub написана в Markdown
        self.update_notes.setTextInteractionFlags(Qt.TextSelectableByMouse)  # ссылки из заметки не открываются
        self.update_button = PrimaryPushButton("Обновить", self, FIF.DOWNLOAD)
        self.update_button.clicked.connect(self.install_update)
        self.update_page_button = PushButton("Страница релиза", self, FIF.GITHUB)
        self.update_page_button.clicked.connect(self.open_release_page)
        self.update_skip_button = PushButton("Пропустить эту версию", self, FIF.CLOSE)
        self.update_skip_button.setToolTip("Точка на «Настройках» пропадёт до следующей версии. Обновиться всё "
                                           "равно можно здесь")
        self.update_skip_button.clicked.connect(self.win.updater.skip)
        self.update_check_button = PushButton("Проверить сейчас", self, FIF.SYNC)
        self.update_check_button.clicked.connect(lambda: self.win.updater.check(force=True))
        update_buttons = QWidget(self)
        update_flow = CenteredFlowLayout(update_buttons, spacing=8, center=False)
        for button in (self.update_button, self.update_page_button, self.update_skip_button, self.update_check_button):
            update_flow.addWidget(button)
        self.update_flow = update_flow
        self.update_bar = ProgressBar(self)
        self.update_bar.setFixedWidth(320)
        self.update_bar.hide()
        self.update_progress = CaptionLabel("", self)
        self.update_progress.hide()
        self.update_switch = SwitchButton(self)
        self.update_switch.setOnText("Вкл")
        self.update_switch.setOffText("Выкл")
        self.update_switch.setChecked(bool(settings.get("update_auto", True)))
        self.update_switch.checkedChanged.connect(self.win.updater.set_auto)
        update_row = QHBoxLayout()
        update_row.addWidget(BodyLabel("Проверять обновление автоматически", self))
        update_row.addSpacing(16)
        update_row.addWidget(self.update_switch)
        update_row.addStretch(1)
        update_hint = CaptionLabel(
            "При каждом запуске программа спрашивает GitHub о последнем релизе проекта — без ключа и без входа. Новая "
            "версия ставится только по кнопке «Обновить»: программа скачивает BacklogRoulette.exe со страницы "
            "релиза, сверяет его контрольную сумму SHA-256 с той, что посчитал GitHub, и только тогда заменяет "
            "себя и перезапускается. Игры, настройки и обложки остаются на месте.", self)
        update_hint.setWordWrap(True)
        self.win.updater.changed.connect(self.update_updates)
        self.update_updates()

        # Снимки экрана в портах и дисковых играх: клавиша или сочетание — своё
        settings_hotkey = core.screenshot_hotkey(settings)
        self.shots_switch = SwitchButton(self)
        self.shots_switch.setOnText("Вкл")
        self.shots_switch.setOffText("Выкл")
        self.shots_switch.setChecked(bool(settings.get("screenshots_enabled", True)))
        self.shots_switch.checkedChanged.connect(self.set_screenshots_enabled)
        shots_row = QHBoxLayout()
        shots_row.addWidget(BodyLabel("Снимки по клавише", self))
        shots_row.addSpacing(16)
        shots_row.addWidget(self.shots_switch)
        shots_row.addStretch(1)
        self.hotkey_button = HotkeyButton(settings_hotkey["text"], self)
        self.hotkey_button.picked.connect(self.set_screenshot_hotkey)
        self.hotkey_button.rejected.connect(lambda text: self._shots_status(text, warning=True))
        hotkey_default = TransparentPushButton("По умолчанию", self, FIF.CANCEL)
        hotkey_default.setToolTip(f"Вернуть {core.DEFAULT_SETTINGS['screenshot_hotkey']['text']}")
        hotkey_default.clicked.connect(lambda: self.set_screenshot_hotkey(dict(core.DEFAULT_SETTINGS["screenshot_hotkey"])))
        hotkey_row = QHBoxLayout()
        hotkey_row.addWidget(BodyLabel("Клавиша снимка", self))
        hotkey_row.addSpacing(16)
        hotkey_row.addWidget(self.hotkey_button)
        hotkey_row.addWidget(hotkey_default)
        hotkey_row.addStretch(1)
        self.shot_sound_switch = SwitchButton(self)
        self.shot_sound_switch.setOnText("Вкл")
        self.shot_sound_switch.setOffText("Выкл")
        self.shot_sound_switch.setChecked(bool(settings.get("screenshot_sound", True)))
        self.shot_sound_switch.checkedChanged.connect(lambda on: core.save_settings(screenshot_sound=on))
        listen = TransparentPushButton("Послушать", self, FIF.VOLUME)
        listen.clicked.connect(self._play_shutter)
        shot_sound_row = QHBoxLayout()
        shot_sound_row.addWidget(BodyLabel("Щелчок затвора", self))
        shot_sound_row.addSpacing(16)
        shot_sound_row.addWidget(self.shot_sound_switch)
        shot_sound_row.addWidget(listen)
        shot_sound_row.addStretch(1)
        # Кнопка Share геймпада Xbox: её читает SDL, пока идёт игра
        self.gamepad_switch = SwitchButton(self)
        self.gamepad_switch.setOnText("Вкл")
        self.gamepad_switch.setOffText("Выкл")
        self.gamepad_switch.setChecked(bool(settings.get("screenshot_gamepad", True)))
        self.gamepad_switch.checkedChanged.connect(self.set_screenshot_gamepad)
        gamepad_row = QHBoxLayout()
        gamepad_row.addWidget(BodyLabel("Кнопка Share геймпада Xbox", self))
        gamepad_row.addSpacing(16)
        gamepad_row.addWidget(self.gamepad_switch)
        gamepad_row.addStretch(1)
        gamepad_hint = CaptionLabel(
            "Геймпады Xbox One и Xbox Series — по кабелю и по Bluetooth. Кнопку Share Windows программам не отдаёт, "
            "поэтому её читает библиотека SDL (та же, что у Steam и многих эмуляторов): пока идёт игра, запущенная "
            "из программы, Share делает тот же снимок, что и клавиша. Геймпад только читается — в игре он работает "
            "как прежде, вибрацию, подсветку и настройки Windows программа не трогает. Xbox Game Bar для этого не "
            "нужен.", self)
        gamepad_hint.setWordWrap(True)
        shots_hint = CaptionLabel(
            "Работает, пока идёт порт, дисковая игра или игра в эмуляторе, запущенная из программы: снимается окно "
            "игры (без рамки), "
            "если оно сейчас впереди. Снимок — PNG в папке screenshots рядом с программой и в запись этой сессии "
            "в «Заметках и Скриншотах». Поверх игры ничего не появляется — только щелчок затвора; не получилось — два "
            "низких «бип». Клавиша нужна программе только на время игры: потом она снова свободна. Чёрные снимки — "
            "у игр в исключительном полноэкранном режиме: включите в игре оконный или «безрамочный».", self)
        shots_hint.setWordWrap(True)
        self.shots_status = CaptionLabel("", self)
        self.shots_status.setWordWrap(True)
        self.shots_status.hide()
        shots_folder = PushButton("Открыть папку снимков", self, FIF.FOLDER)
        shots_folder.clicked.connect(self.open_screenshots_folder)

        # Настройки запуска: автозапуск — запись в автозагрузке Windows только для своей учётной записи,
        # трей — значок у часов, пока окно спрятано
        tray_ok = QSystemTrayIcon.isSystemTrayAvailable()
        self.autostart_box = CheckBox("Запускать вместе с Windows", self)
        self.autostart_box.toggled.connect(self.set_autostart)
        self.autostart_hidden_box = CheckBox("При входе в Windows — сразу в трей, без окна", self)
        self.autostart_hidden_box.setChecked(bool(settings.get("autostart_hidden", True)))
        self.autostart_hidden_box.toggled.connect(self.set_autostart_hidden)
        self.tray_box = CheckBox("Крестик сворачивает программу в трей, а не закрывает её", self)
        self.tray_box.setChecked(bool(settings.get("close_to_tray", True)))
        self.tray_box.toggled.connect(self.win.set_close_to_tray)
        self.game_tray_box = CheckBox("Пока идёт порт, дисковая игра или эмулятор — окно в трее, после игры — обратно",
                                      self)
        self.game_tray_box.setChecked(bool(settings.get("hide_while_playing", True)))
        self.game_tray_box.toggled.connect(self.set_hide_while_playing)
        startup_hint = CaptionLabel(
            "Автозапуск — запись в автозагрузке Windows только для вашей учётной записи, прав администратора не "
            "нужно; выключить можно здесь или в «Диспетчере задач» → «Автозагрузка приложений». В трее программа "
            "работает дальше: музыка играет, время в портах считается. Открыть — щелчок по значку у часов, выйти — "
            "правый клик по нему → «Выход». Окно, спрятанное на время игры, вернётся, когда игра закроется, и "
            "покажет, сколько наиграно; поверх игры во весь экран оно не выскакивает — ждёт, пока вы с неё уйдёте.",
            self)
        if sys.platform != "win32":
            self.autostart_box.setEnabled(False)
            startup_hint.setText("Автозапуск есть только в Windows.")
        if not tray_ok:
            for box in (self.tray_box, self.autostart_hidden_box, self.game_tray_box):
                box.setEnabled(False)
                box.setToolTip("В этой системе нет области уведомлений (трея)")
        self._show_autostart()

        # Настроек много — кладём их в прокручиваемую область
        content = QWidget()
        scroll = ScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(content)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget {background: transparent; border: none}")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)

        layout = QVBoxLayout(content)
        layout.setContentsMargins(36, 20, 36, 28)
        layout.setSpacing(16)
        layout.addWidget(TitleLabel("Настройки", self))
        # Каждый раздел — своей карточкой со значком. Обновление — первым: на него указывает точка на «Настройках»
        update = SettingsSection(FIF.UPDATE, "Обновление программы", content)
        for item in (self.update_status, self.update_notes, update_buttons, self.update_bar, self.update_progress,
                     update_row, update_hint):
            update.add(item)
        keys_section = SettingsSection(fluent_icon("FINGERPRINT", FIF.PEOPLE), "Ключи", content)
        keys_section.add(keys)
        keys_section.add(key_buttons)
        sound_section = SettingsSection(FIF.MUSIC, "Звук", content)
        sound_section.add(sound)
        sound_section.add(self.credit_label)
        shots_section = SettingsSection(fluent_icon("CAMERA", FIF.PHOTO), "Снимки экрана в портах и дисковых играх",
                                        content)
        for item in (shots_row, hotkey_row, shot_sound_row, shots_hint, gamepad_row, gamepad_hint, self.shots_status):
            shots_section.add(item)
        shots_section.add(shots_folder, 0, Qt.AlignLeft)
        look = SettingsSection(fluent_icon("PALETTE", FIF.PHOTO), "Оформление", content)
        for item in (appearance, selection_row, selection_hint):
            look.add(item)
        startup = SettingsSection(fluent_icon("POWER_BUTTON", FIF.SETTING), "Настройки запуска", content)
        for box in (self.autostart_box, self.autostart_hidden_box, self.tray_box, self.game_tray_box):
            startup.add(box, 0, Qt.AlignLeft)
        startup.add(startup_hint)
        translate = SettingsSection(fluent_icon("LANGUAGE", FIF.GLOBE), "Перевод описаний", content)
        for item in (translate_row, model_row, self.model_status):
            translate.add(item)
        browser = SettingsSection(FIF.GLOBE, "Встроенный браузер", content)
        browser.add(links)
        browser.add(links_hint)
        browser.add(store_logout, 0, Qt.AlignLeft)
        browser.add(store_hint)
        # Файл для Backlog Roulette на Android: без ключей, SteamID и путей к папкам
        phone_button = PushButton("Экспорт для телефона…", self, FIF.SAVE)
        phone_button.clicked.connect(self.export_for_phone)
        phone_hint = CaptionLabel("Игры, порты и дисковые игры, коллекции и список рулетки — одним файлом для "
                                  "Backlog Roulette на Android. Перенесите его на телефон (Telegram, облако, кабель) "
                                  "и откройте в приложении: «Настройки» → «Импорт с ПК». Ключей, SteamID и путей к "
                                  "папкам в файле нет. Игр для эмуляторов и XBOX приложение пока не знает — их в файле "
                                  "тоже нет.", self)
        phone_hint.setWordWrap(True)
        # Раздел — на будущее: пока здесь только экспорт, потом появятся и другие настройки для телефона
        phone = SettingsSection(fluent_icon("PHONE", FIF.SHARE), "Мобильное приложение", content)
        phone.add(phone_button, 0, Qt.AlignLeft)
        phone.add(phone_hint)
        for section in (update, keys_section, sound_section, shots_section, look, startup, translate, browser, phone):
            layout.addWidget(section)
        layout.addStretch(1)
        # Подсказки — с переносом строк: без него длинная строка не даёт странице стать уже окна, и при открытии
        # программы в окне конец текста уходит за правый край (прокрутки вбок у настроек нет)
        for label in content.findChildren(CaptionLabel):
            label.setWordWrap(True)

    # --- Настройки запуска ---
    def _show_autostart(self):
        """Галочки — как есть на самом деле: запись в автозагрузке могли убрать в «Диспетчере задач»."""
        on = core.autostart_enabled()
        self.autostart_box.blockSignals(True)
        self.autostart_box.setChecked(on)
        self.autostart_box.blockSignals(False)
        # Не прячем, а гасим: показ и скрытие строки перестраивали раздел, и на миг мелькало пустое окно
        self.autostart_hidden_box.setEnabled(on and QSystemTrayIcon.isSystemTrayAvailable())

    def set_autostart(self, on):
        try:
            core.set_autostart(on)
        except OSError as e:
            core.log.warning("Автозапуск не изменился: %s", e)
            notify("error", self.win, "Автозапуск не изменился", str(e))
        self._show_autostart()

    def set_autostart_hidden(self, on):
        self.win.settings["autostart_hidden"] = on
        core.save_settings(autostart_hidden=on)
        core.log.info("Запуск с Windows: %s", "сразу в трей" if on else "с окном")

    def set_hide_while_playing(self, on):
        self.win.settings["hide_while_playing"] = on
        core.save_settings(hide_while_playing=on)
        core.log.info("На время игры: %s", "окно уходит в трей" if on else "окно остаётся")

    def showEvent(self, event):
        super().showEvent(event)
        self._show_autostart()

    def export_for_phone(self):
        folder = QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation) or core.BASE_DIR
        path, _ = QFileDialog.getSaveFileName(self.win, "Экспорт для телефона",
                                              os.path.join(folder, "BacklogRoulette-export.json"), "JSON (*.json)")
        if not path:
            return
        try:
            counts = core.save_phone_export(path, __version__)
        except OSError as e:
            notify("error", self.win, "Файл не сохранился", str(e))
            return
        notify("success", self.win, "Файл для телефона готов",
               f"Игр Steam: {counts['games']}, портов: {counts['ports']}, дисковых: {counts['discs']}, "
               f"коллекций: {counts['collections']}. Перенесите {os.path.basename(path)} на телефон.", duration=8000)

    # --- Снимки экрана ---
    def _shots_status(self, text, warning=False):
        self.shots_status.setText(text)
        self.shots_status.setTextColor(*(WARNING_TEXT if warning else (QColor(0, 0, 0, 160),
                                                                        QColor(255, 255, 255, 170))))
        self.shots_status.setVisible(bool(text))

    def set_screenshots_enabled(self, on):
        core.save_settings(screenshots_enabled=on)
        core.log.info("Снимки экрана по клавише: %s", "включены" if on else "выключены")
        self.win.play_tracker.shots.sync()

    def set_screenshot_hotkey(self, hotkey):
        problem = core.hotkey_problem(hotkey["vk"], hotkey["mods"])
        if problem:
            self._shots_status(f"{hotkey['text']}: {problem}.", warning=True)
            return
        if not self.win.play_tracker.shots.check_free(hotkey["vk"], hotkey["mods"]):
            self._shots_status(f"{hotkey['text']} уже забрала другая программа — выберите другое сочетание.",
                               warning=True)
            return
        core.save_settings(screenshot_hotkey=hotkey)
        self.hotkey_button.setText(hotkey["text"])
        core.log.info("Клавиша снимка: %s", hotkey["text"])
        self._shots_status(f"Снимок — {hotkey['text']}.")
        self.win.play_tracker.shots.sync()  # игра уже идёт — новое сочетание сразу

    def _play_shutter(self):
        shots = self.win.play_tracker.shots
        if not core.load_settings().get("screenshot_sound", True):
            self._shots_status("Щелчок затвора выключен — включите его, чтобы послушать.")
            return
        shots.play("shot")

    def open_screenshots_folder(self):
        os.makedirs(core.SCREENSHOTS_DIR, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(core.SCREENSHOTS_DIR))

    def set_screenshot_gamepad(self, on):
        core.save_settings(screenshot_gamepad=on)
        core.log.info("Снимки кнопкой Share геймпада: %s", "включены" if on else "выключены")
        self.win.play_tracker.shots.sync()  # игра уже идёт — сразу

    def forget_store_login(self):
        if not confirm(self.win, "Выйти из магазина Steam?",
                       "Встроенный браузер забудет вход в магазин Steam и куки всех сайтов. Список купленных, но "
                       "не скачанных саундтреков исчезнет до следующей синхронизации. Скачанные саундтреки, игры "
                       "и ключи останутся.", "Выйти"):
            return
        self.win.music_page.forget_store_login()
        notify("success", self.win, "Вы вышли из магазина Steam",
               "Чтобы снова увидеть покупки, нажмите «Синхронизировать со Steam» на вкладке «Саундтреки».")

    # --- Обновление программы ---
    UPDATE_NOTES_SHOWN = 1500  # длинную заметку к релизу целиком — на странице релиза

    def update_updates(self):
        updater = self.win.updater
        release = updater.release
        available = updater.available()
        version = f"Установлена версия {updater.current}" + (" (для проверки обновления)" if updater.fake else "")
        if updater.installing:
            status = version + ". Ставлю обновление…"
        elif updater.checking:
            status = version + ". Проверяю GitHub…"
        elif available:
            status = f"{version}. Вышла версия {release['tag'].lstrip('vV')}"
            if release["tag"] == self.win.settings.get("update_skip"):
                status += " — вы её пропустили, но обновиться можно и сейчас"
            status += "."
        elif release:
            status = version + " — это последняя."
        else:
            status = version + "."
        checked = self.win.settings.get("update_checked") or 0
        if checked and not updater.checking and not updater.installing:
            status += " Проверено " + time.strftime("%d.%m.%Y в %H:%M", time.localtime(checked)) + "."
        self.update_status.setText(status)
        notes = (release or {}).get("notes") or ""
        if len(notes) > self.UPDATE_NOTES_SHOWN:
            notes = notes[:self.UPDATE_NOTES_SHOWN].rsplit("\n", 1)[0] + "\n\n… целиком — на странице релиза"
        self.update_notes.setText(notes if available else "")
        self.update_notes.setVisible(available and bool(notes))
        busy = updater.checking or updater.installing
        self.update_button.setVisible(available)
        self.update_button.setEnabled(not busy)
        self.update_page_button.setVisible(available)
        self.update_skip_button.setVisible(available and release["tag"] != self.win.settings.get("update_skip"))
        self.update_check_button.setEnabled(not busy)
        self.update_flow.invalidate()

    def open_release_page(self):
        release = self.win.updater.release
        url = (release or {}).get("url") or f"{REPO_URL}/releases/latest"
        QDesktopServices.openUrl(QUrl(url))

    def install_update(self):
        updater = self.win.updater
        release = updater.release
        if not updater.available() or updater.installing:
            return
        tag = release["tag"].lstrip("vV")
        if not core.can_self_update():
            if not getattr(sys, "frozen", False):
                text = ("Программа запущена из исходников (python MySteamRandomApp.py) — она не заменяет свои файлы "
                        "сама. Заберите новую версию из репозитория: git pull — или скачайте .exe со страницы релиза.")
            else:
                text = ("Эта сборка лежит папкой (рядом с .exe есть _internal) — одним файлом её не обновить. "
                        "Скачайте новую версию со страницы релиза.")
            if confirm(self.win, f"Обновить до {tag}?", text, "Открыть страницу релиза"):
                self.open_release_page()
            return
        asset = release.get("asset")
        if not asset:
            if confirm(self.win, f"Обновить до {tag}?",
                       f"В релизе нет файла {core.UPDATE_ASSET} с контрольной суммой, поэтому программа не может "
                       "проверить его сама и ставить не будет. Скачайте обновление со страницы релиза вручную.",
                       "Открыть страницу релиза"):
                self.open_release_page()
            return
        size = f" ({disk_size_text(asset['size'])})" if asset.get("size") else ""
        if not confirm(self.win, f"Обновить до версии {tag}?",
                       f"Программа скачает {core.UPDATE_ASSET}{size} со страницы релиза {release['tag']} на GitHub "
                       "и сверит его контрольную сумму SHA-256 с той, что посчитал GitHub. Сойдётся — закроется и "
                       "откроется уже новой версией. Не сойдётся — ничего не изменится.\n\n"
                       "Игры, коллекции, настройки, ключи и обложки останутся на месте. Если играет порт или "
                       "дисковая игра, время в ней до этой минуты засчитается.", "Обновить"):
            return
        core.log.info("Обновление программы: ставлю %s (сейчас %s)", release["tag"], updater.current)
        updater.installing = True
        updater.changed.emit()
        self.update_bar.setRange(0, 0)
        self.update_bar.show()
        self.update_progress.setText("Подключаюсь к GitHub…")
        self.update_progress.show()
        relay = ProgressRelay(self)
        relay.progress.connect(self._on_update_progress)
        worker = Worker(core.download_update, release, relay.report, parent=self)
        worker.finished.connect(self._on_update_downloaded)
        worker.failed.connect(self._on_update_failed)
        worker.finished.connect(relay.deleteLater)
        worker.failed.connect(relay.deleteLater)
        worker.start()

    def _on_update_progress(self, text, percent):
        self.update_progress.setText(text)
        if percent >= 0:
            self.update_bar.setRange(0, 100)
            self.update_bar.setValue(percent)

    def _on_update_downloaded(self, new_path):
        self.update_progress.setText("Файл проверен. Перезапускаюсь…")
        try:
            exe = core.apply_update(new_path)
            core.restart_program(exe, self.win.updater.current)
        except OSError as e:
            core.log.exception("Обновление программы: новый файл не встал на место")
            self._on_update_failed(f"OSError: не удалось заменить файл программы: {e}. Ничего не изменено — "
                                   "можно скачать обновление со страницы релиза вручную")
            return
        QApplication.quit()  # новая версия дождётся, пока эта закроется (core.finish_update)

    def _on_update_failed(self, message):
        updater = self.win.updater
        updater.installing = False
        self.update_bar.hide()
        self.update_progress.hide()
        updater.changed.emit()
        text = message.split(": ", 1)[-1]
        core.log.warning("Обновление программы не поставлено: %s", text)
        notify("error", self.win, "Обновление не поставлено", text + "\nПодробности — на вкладке «Логи».", 10000)

    def set_sounds_enabled(self, enabled):
        self.win.sounds.enabled = enabled
        core.save_settings(sounds_enabled=enabled)
        if enabled:
            self.win.sounds.win()  # пример звука

    def set_music_enabled(self, enabled):
        if enabled == self.win.music.enabled:
            return
        self.win.set_music_enabled(enabled)  # сохраняется: при следующем запуске будет так же
        core.log.info("Фоновая музыка %s в «Настройках»", "включена" if enabled else "выключена")

    def _show_music_enabled(self):
        """Музыку включили или выключили кнопкой в плеере — переключатель показывает то же самое. Пока окно
        только открывается и музыка ещё не включилась, показываем то, что сохранено."""
        enabled = self.win.music.enabled or (not self.win.isVisible() and bool(self.win.settings["music_enabled"]))
        if self.music_switch.isChecked() != enabled:
            self.music_switch.blockSignals(True)
            self.music_switch.setChecked(enabled)
            self.music_switch.blockSignals(False)

    def set_selection_backdrop(self, enabled):
        self.win.settings["selection_backdrop"] = enabled
        core.save_settings(selection_backdrop=enabled)
        core.log.info("Подложка из выделенных игр: %s", "включена" if enabled else "выключена")
        for backdrop in SelectionBackdrop.instances:
            backdrop.apply_setting()

    # --- Фоновая музыка ---
    def update_music(self):
        music = self.win.music
        custom = core.load_settings().get("music_custom", "")
        if not music.is_custom:
            text = (f"Играет встроенная тема: «{MusicPlayer.BUILTIN_TITLE}»" if music.available
                    else f"Файл {core.MUSIC_NAME} не найден — выберите свой трек или папку")
        elif core.same_path(music.folder, custom):
            text = f"Играет своя музыка: {custom}" + (" (вперемешку со всей музыкой)" if music.mixed else "")
        else:
            text = (f"Играет саундтрек «{music.album.get('name', '')}»"
                    + (" (вперемешку)" if music.mixed else ""))
        self.music_edit.setText(text)
        self.music_edit.setCursorPosition(0)
        exists = bool(custom) and os.path.exists(custom)
        self.custom_button.setEnabled(exists)
        self.custom_button.setToolTip(custom if exists else "Сначала выберите файл или папку")
        self.credit_label.setVisible(not music.is_custom)  # автора указываем, пока играет встроенная тема

    def play_builtin(self):
        core.save_settings(music_path="")
        self._play("")

    def play_custom(self):
        custom = core.load_settings().get("music_custom", "")
        if custom and os.path.exists(custom):
            core.save_settings(music_path=custom)
            self._play(custom)

    def _play(self, path):
        # Своя музыка при включённом «вперемешку: вся музыка» начинает подборку; встроенная тема — всегда одна
        music = self.win.music
        music.play(path, entries=self.win.music_page.library_entries(music.shuffle_mode) if path else None)
        if not music.enabled:
            self.win.set_music_enabled(True)

    def choose_music_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Выберите музыку", "",
            "Аудио (" + " ".join("*" + ext for ext in core.AUDIO_EXTENSIONS) + ")")
        if path:
            self._use_custom(path, os.path.basename(path))

    def choose_music_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Выберите папку с музыкой")
        if not folder:
            return
        count = len(core.folder_tracks(folder))
        if not count:
            notify("warning", self.win, "В папке нет музыки",
                   "Поддерживаются " + ", ".join(core.AUDIO_EXTENSIONS) + ".")
            return
        self._use_custom(folder, f"Треков в папке: {count}.")

    def _use_custom(self, path, text):
        core.save_settings(music_custom=path)
        self.play_custom()
        notify("success", self.win, "Музыка выбрана", text)

    def save_keys(self):
        griddb_key = self.griddb_edit.text().strip()
        steam_key = self.steam_key_edit.text().strip()
        steam_id = self.steam_id_edit.text().strip()
        if steam_id and not re.fullmatch(r"\d{17}", steam_id):
            notify("warning", self.win, "Неверный SteamID64", "Он должен состоять из 17 цифр.")
            return
        if steam_key and not core.STEAM_KEY_RE.fullmatch(steam_key):
            notify("warning", self.win, "Неверный ключ Steam Web API", "Это 32 знака из цифр и букв A–F.")
            return
        changes = {"steam_api_key": steam_key, "steam_id": steam_id, "griddb_api_key": griddb_key}
        if steam_key and steam_id:
            changes["steam_setup"] = "done"  # ключи введены вручную — мастер при запуске не нужен
        grid_changed = griddb_key != core.griddb_key()
        try:
            core.save_settings(**changes)
        except OSError as e:
            notify("error", self.win, "Не удалось сохранить настройки", str(e))
            return
        self.win.settings = core.load_settings()
        notify("success", self.win, "Ключи сохранены")
        if grid_changed:
            self.win.on_griddb_key_changed()

    def show_keys(self):
        """Ключи и SteamID в полях — заново из settings.json (например, после мастера подключения)."""
        settings = core.load_settings()
        self.steam_key_edit.setText(settings["steam_api_key"])
        self.steam_id_edit.setText(settings["steam_id"])
        self.griddb_edit.setText(settings["griddb_api_key"])

    def forget_steam(self):
        if not confirm(self.win, "Удалить ключ и выйти?",
                       "Ключ Steam Web API и SteamID будут стёрты с этого компьютера. Список игр, обложки и "
                       "остальные настройки останутся. В самом Steam ключ продолжит действовать — чтобы отключить "
                       "его совсем, на странице ключа нажмите «Revoke My Steam Web API Key».", "Удалить"):
            return
        try:
            core.save_settings(steam_api_key="", steam_id="", steam_setup="")
        except OSError as e:
            notify("error", self.win, "Не удалось удалить ключ", str(e))
            return
        core.log.info("Ключ Steam Web API и SteamID удалены по кнопке «Удалить ключ и выйти»")
        self.win.session_steam_id = ""  # и тот, что помнился только до закрытия программы
        self.win.settings = core.load_settings()
        self.show_keys()
        self.win.music_page.build_sources()
        notify("success", self.win, "Ключ и SteamID удалены",
               "Подключить Steam снова — кнопка «Войти через Steam».")

    def change_theme(self, index):
        key = THEME_KEYS[index]
        setTheme(THEMES[key])
        core.save_settings(theme=key)
        self.win.home_page.reel.update()  # карточки без обложек перекрашиваются под тему
        QTimer.singleShot(0, self.win.music_page.backdrop.refresh)  # подложка альбома — тоже

    def show_link_mode(self, mode):
        """Показать выбор в списке, не сохраняя его заново (например, после «Больше не спрашивать»)."""
        self.link_box.blockSignals(True)
        self.link_box.setCurrentIndex(LINK_MODES.index(mode) if mode in LINK_MODES else 0)
        self.link_box.blockSignals(False)

    def change_link_mode(self, index):
        core.save_settings(link_open=LINK_MODES[index])

    # --- Перевод описаний ---
    def change_translate_mode(self, index):
        mode = core.TRANSLATE_MODES[index]
        core.save_settings(translate_mode=mode)
        core.log.info("Перевод описаний: %s", TRANSLATE_MODE_TITLES[index])
        self.update_translator()

    def update_translator(self):
        """Что с модулем перевода на ПК: есть ли движок в программе, скачана ли модель — и что делает кнопка."""
        if self._model_busy:
            return
        info = core.local_model_info()
        local_only = core.translate_mode() == "local"
        if not core.local_engine_available():
            self.model_button.setEnabled(False)
            text = ("Перевод на ПК недоступен: в этой сборке нет его движка (библиотек ctranslate2 и sentencepiece). "
                    "Описания переводит Google.")
            if local_only:
                text += " Пока выбрано «Только на этом ПК», описания не переводятся."
        elif info:
            self.model_button.setEnabled(True)
            self.model_button.setText("Удалить модуль перевода")
            self.model_button.setIcon(FIF.DELETE)
            text = (f"Модуль перевода скачан ({disk_size_text(info['size'])}). Он переводит прямо на этом ПК, без "
                    "интернета: текст описаний никуда не отправляется. Качество чуть ниже, чем у Google.")
        else:
            self.model_button.setEnabled(True)
            self.model_button.setText("Скачать модуль перевода")
            self.model_button.setIcon(FIF.DOWNLOAD)
            text = ("Google Переводчик иногда отказывает — тогда описание остаётся по-английски. Модуль перевода "
                    "подстрахует его: переводит с английского прямо на этом ПК, без интернета. Скачивается один "
                    "раз, около 190 МБ, с сайта открытого проекта Argos Translate.")
            if local_only:
                text += " Пока модуль не скачан, при «Только на этом ПК» описания не переводятся."
        self.model_status.setText(text)

    def toggle_local_model(self):
        if core.local_model_info():
            if not confirm(self.win, "Удалить модуль перевода?",
                           "Модель перевода удалится с этого ПК. Уже переведённые описания останутся, а новые "
                           "будет переводить только Google. Скачать модуль снова можно здесь же.", "Удалить"):
                return
            try:
                core.remove_local_model()
            except OSError as e:
                notify("error", self.win, "Не удалось удалить модуль перевода",
                       f"{e}. Закройте программу и удалите папку cache\\translate вручную.")
                return
            self.update_translator()
            notify("success", self.win, "Модуль перевода удалён")
            return
        if not confirm(self.win, "Скачать модуль перевода?",
                       "Около 190 МБ с argos-net.com — сайта открытого проекта Argos Translate. Это модель для "
                       "перевода с английского на русский: только данные, не программа. Программа сверит её "
                       "контрольную сумму, положит в папку cache\\translate рядом с собой и будет переводить "
                       "описания и отзывы без интернета.",
                       "Скачать"):
            return
        self._model_busy = True
        self.model_button.setEnabled(False)
        self.model_bar.setRange(0, 100)
        self.model_bar.setValue(0)
        self.model_bar.show()
        self.model_status.setText("Подключаюсь…")
        relay = ProgressRelay(self)
        relay.progress.connect(self._on_model_progress)
        worker = Worker(core.download_local_model, relay.report, parent=self)
        worker.finished.connect(self._on_model_installed)
        worker.failed.connect(self._on_model_failed)
        worker.finished.connect(relay.deleteLater)
        worker.failed.connect(relay.deleteLater)
        worker.start()

    def _on_model_progress(self, text, percent):
        self.model_status.setText(text)
        if percent >= 0:
            self.model_bar.setValue(percent)

    def _finish_model(self):
        self._model_busy = False
        self.model_bar.hide()
        self.update_translator()

    def _on_model_installed(self, info):
        self._finish_model()
        notify("success", self.win, "Модуль перевода установлен",
               f"Теперь описания переводятся и без Google. Пробная фраза: «{info['sample']}»", 9000)

    def _on_model_failed(self, message):
        self._finish_model()
        notify("error", self.win, "Модуль перевода не установлен",
               message.split(": ", 1)[-1] + "\nПодробности — на вкладке «Логи».", 9000)


# Перевод описаний — в том же порядке, что core.TRANSLATE_MODES
TRANSLATE_MODE_TITLES = ("Google, при сбое — на этом ПК", "Только на этом ПК, без интернета", "Не переводить")


# Где открывать ссылки с карточки игры
LINK_MODES = ("ask", "inside", "outside")
LINK_MODE_TITLES = ("Спрашивать каждый раз", "В программе", "Во внешнем браузере")


# Имена из других частей ui: их подставляет ui/__init__.py, когда загружены все части (части
# ссылаются друг на друга). Импорт ниже — только для подсказок редактора
if TYPE_CHECKING:
    from .common import confirm, notify
    from .player import MusicPlayer, fluent_icon
    from .dialogs import ProgressRelay, WARNING_TEXT
    from .game_widgets import CenteredFlowLayout
    from .backdrops import SelectionBackdrop
    from .music import disk_size_text
    from .play import HotkeyButton
