"""Страница игры.

Часть пакета ui (раньше — один файл MySteamRandomApp.py)."""

from typing import TYPE_CHECKING
from urllib.parse import quote_plus
from PySide6.QtCore import QEasingCurve, Qt, QTimer, QUrl, QVariantAnimation
from PySide6.QtGui import QDesktopServices, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel, CaptionLabel, FluentIcon as FIF, PrimaryPushButton, ProgressBar, PushButton, ScrollArea,
    SubtitleLabel, TransparentPushButton, isDarkTheme
)
import core

from ._base import Timing, Worker, _artwork_with_image, _backdrop_remembering, _remembered_art, _remembered_backdrop

class GamePage(QWidget):
    """Страница выпавшей игры: шапка с фоном и логотипом, кнопки, скриншоты и трейлеры, описание.

    Всё, что качается из интернета, загружается в фоне. Если за это время открыли другую игру,
    опоздавшие ответы отбрасываются по номеру открытия (_token).
    """

    def set_origin(self, collection):
        """Открыли из коллекции — кнопка «К коллекции «…»» видна; из рулетки или списка — нет."""
        self.origin = collection
        self.collection_button.setVisible(collection is not None)
        if collection is not None:
            self.collection_button.setText(f"К коллекции «{collection['name']}»")
        self.buttons.invalidate()

    CHIP_ORDER = ("genres", "release", "developers", "reviews", "metacritic", "achievements")
    SIDE_MARGIN = 32  # как отступ логотипа в шапке
    CONTENT_WIDTH = 1400  # колонка страницы на очень широком экране
    TEXT_WIDTH = 900  # описание: длинные строки читать тяжело
    ACHIEVEMENT_WIDTH = 420  # ширина колонки достижений — по ней решаем, сколько колонок влезает
    MAX_ACHIEVEMENTS = 300  # у некоторых игр их тысячи — столько строк окно не потянет

    def __init__(self, home):
        super().__init__()
        self.home, self.win = home, home.win
        self.game = None
        self.origin = None  # коллекция, из которой открыли игру, — для кнопки «К коллекции»
        self.media = []  # скриншоты: [{"thumb": адрес превью, "full": адрес}]
        self.thumbs = []
        self.trailer_sources = []  # адреса трейлеров по порядку попыток
        self.achievements = None
        self.icon_rows = {}  # адрес значка достижения → строки, которые его ждут
        self.pixmaps = {}  # адрес → QPixmap
        self._token = 0
        self._wanted = None  # какой большой скриншот сейчас ждём
        self.overlay = None  # окно трейлера создаётся при первом трейлере
        self.backdrop = None  # размытый фон игры под всей страницей
        self.backdrop_opacity = 0.0
        self.backdrop_anim = QVariantAnimation(self)
        self.backdrop_anim.setDuration(900)
        self.backdrop_anim.setStartValue(0.0)
        self.backdrop_anim.setEndValue(1.0)
        self.backdrop_anim.setEasingCurve(QEasingCurve.OutCubic)
        self.backdrop_anim.valueChanged.connect(self._set_backdrop_opacity)

        self.loader = ImageLoader(self)
        self.loader.loaded.connect(self._on_image)

        self.header = HeroHeader(self)
        self.header.playClicked.connect(self.play_trailer)
        self.header.liveRequested.connect(self._download_live)
        self.header.liveKeepRequested.connect(self._keep_live)
        self.header.artRequested.connect(lambda kind, step: self.game and step_art(self, self.game, kind, step))
        self._live_urls = []  # адреса вариантов живого фона открытой игры

        self.play_button = PrimaryPushButton("Играть", self, FIF.PLAY)
        self.play_button.clicked.connect(self.play)
        self.spin_button = PushButton("Крутить ещё", self, FIF.SYNC)
        self.spin_button.clicked.connect(self.home.spin_again)
        # Убирает игру только из рулетки: в «Играх Steam» и в коллекциях она остаётся
        self.done_button = PushButton("Убрать из рулетки", self, fluent_icon("REMOVE", FIF.DELETE))
        self.done_button.setToolTip("Игра больше не будет выпадать в рулетке, но останется в «Играх Steam» "
                                    "и в коллекциях — там её можно крутить")
        self.done_button.clicked.connect(lambda: self.home.remove_from_roulette(self.game))
        self.win.rouletteChanged.connect(lambda: self.game is not None and self.update_buttons())
        # Кубок, как у портов: пройденная игра уходит из общей рулетки (в коллекциях крутится), вместо «Играть» —
        # выключенная «Пройдена». Снова поставили — «Вернуть в игру»
        self.complete_button = PushButton("Отметить пройденной", self, trophy_icon())
        self.complete_button.setToolTip("Игра уйдёт из общей рулетки, но останется в «Играх Steam» и в коллекциях. "
                                        "Дату можно указать свою — если прошли давно")
        self.complete_button.clicked.connect(lambda: self.home.mark_completed(self.game))
        self.replay_button = PushButton("Вернуть в игру", self, FIF.SYNC)
        self.replay_button.clicked.connect(lambda: self.home.unmark_completed(self.game))
        self.cover_button = PushButton("Своя обложка", self, FIF.PHOTO)
        self.cover_button.clicked.connect(self.home.choose_cover)
        self.notes_button = PushButton("Заметки и Скриншоты", self, fluent_icon("QUICK_NOTE", FIF.EDIT))
        self.notes_button.clicked.connect(lambda: self.game and open_notes(self.win, self.game, self.notes_button))
        # Коллекционные карточки (тест) — у игр, связанных со Steam
        self.cards_button = PushButton("Карточки Steam", self, PolaroidIcon())
        self.cards_button.setToolTip("Коллекционные карточки и значок игры")
        self.cards_button.clicked.connect(lambda: self.game and self.game.get("appid") and open_cards(
            self.win, self.game["appid"], self.game["name"], after=self._update_cards_button))
        self.cards_button.hide()
        self._cards_details = None  # отметка магазина «есть карточки»: None — ещё не знаем
        self.store_button = PushButton("Магазин Steam", self, FIF.SHOPPING_CART)
        self.store_button.clicked.connect(self.open_store)
        self.link_button = PrimaryPushButton("Найти в Steam", self, FIF.SEARCH)
        self.link_button.setToolTip("Игра добавлена вручную: найдите её в магазине Steam — появятся описание, "
                                    "скриншоты, трейлеры и установка")
        self.link_button.clicked.connect(lambda: self.win.library_page.link_game(self.game))
        self.soundtrack_button = PushButton("Слушать саундтрек", self, FIF.MUSIC)
        self.soundtrack_button.clicked.connect(self.listen_soundtrack)
        self.soundtrack_button.hide()
        back_button = TransparentPushButton("К рулетке", self, FIF.LEFT_ARROW)
        back_button.clicked.connect(self.home.back_to_reel)
        # Карточка одна и та же — выпала игра на рулетке или её открыли из списка, — поэтому и в список
        # можно вернуться всегда: игра в нём будет выделена
        library_button = TransparentPushButton("К играм Steam", self, FIF.LIBRARY)
        library_button.setToolTip("Вернуться на вкладку «Игры Steam» — к этой игре в списке")
        library_button.clicked.connect(self.home.back_to_library)
        # Открыли игру из коллекции — можно вернуться и туда (кнопка видна только тогда)
        self.collection_button = TransparentPushButton("К коллекции", self, fluent_icon("ALBUM", FIF.FOLDER))
        self.collection_button.clicked.connect(self.win.back_to_collection)
        self.collection_button.hide()

        # Кнопки по центру; в узком окне переносятся на вторую строку
        buttons_box = QWidget(self)
        buttons = CenteredFlowLayout(buttons_box, spacing=12)
        for button in (self.play_button, self.link_button, self.spin_button, self.done_button, self.complete_button,
                       self.replay_button, self.notes_button,
                       self.cards_button, self.cover_button, self.store_button, self.soundtrack_button,
                       self.collection_button, back_button, library_button):
            buttons.addWidget(button)
        self.buttons = buttons

        # Скриншот на всю ширину колонки; трейлер — кнопкой ▶ в шапке, поверх всего окна
        self.media_view = MediaView(self)
        self.media_view.setMinimumHeight(200)

        # Лента превью по центру; не помещается — прокручивается вбок
        self.strip = QWidget()
        self.strip_layout = QHBoxLayout(self.strip)
        self.strip_layout.setContentsMargins(0, 0, 0, 0)
        self.strip_layout.setSpacing(6)
        self.strip_layout.addStretch(1)
        self.strip_layout.addStretch(1)  # превью встают между двумя растяжками
        self.strip_scroll = ScrollArea(self)
        self.strip_scroll.setWidget(self.strip)
        self.strip_scroll.setWidgetResizable(True)
        self.strip_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.strip_scroll.setFixedHeight(Thumb.H + 6 + 14)  # превью и горизонтальная полоса прокрутки
        self.strip_scroll.setStyleSheet(
            "QScrollArea, QScrollArea > QWidget > QWidget {background: transparent; border: none}")

        # Жанры, дата, разработчик, оценки и обзоры — плашками по центру, со ссылками нажимаются
        self.chips_box = QWidget(self)
        self.chips = CenteredFlowLayout(self.chips_box, spacing=10)
        self.chip_values = {}  # ключ → (подпись, значение, ссылка)
        self.press_links = []

        # Описание: колонка по центру, не шире удобной для чтения строки
        self.about_box = QWidget(self)
        about = QVBoxLayout(self.about_box)
        about.setContentsMargins(0, 0, 0, 0)
        about.setSpacing(8)
        self.about_title = SubtitleLabel("Об игре", self.about_box)
        self.description = BodyLabel("", self.about_box)
        self.description.setWordWrap(True)
        self.description.setFont(resized_font(self.description.font(), 2))  # краткое описание — как вступление
        self.about_text = BodyLabel("", self.about_box)
        self.about_text.setWordWrap(True)
        self.about_text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.translated_note = CaptionLabel("Описание переведено автоматически", self.about_box)
        self.translated_note.hide()
        self.players_title = SubtitleLabel("Что пишут игроки", self.about_box)
        self.players_title.hide()
        self.players_box = QVBoxLayout()
        self.players_box.setSpacing(6)
        about.addWidget(self.about_title)
        about.addWidget(self.description)
        about.addWidget(self.about_text)
        about.addWidget(self.translated_note)
        about.addSpacing(12)
        about.addWidget(self.players_title)
        about.addLayout(self.players_box)

        # Достижения — по центру, под спойлером
        self.achievements_box = Spoiler("Достижения", self, align=Qt.AlignHCenter)
        self.achievements_box.toggled.connect(self._on_achievements_toggled)
        self.achievements_progress = ProgressBar(self.achievements_box.body)
        self.achievements_progress.setFixedWidth(320)
        self.achievements_note = CaptionLabel("", self.achievements_box.body)
        self.achievements_note.setWordWrap(True)
        self.achievements_note.setAlignment(Qt.AlignHCenter)
        self.privacy_button = PushButton("Открыть настройки приватности", self.achievements_box.body, FIF.LINK)
        self.privacy_button.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(core.STEAM_PRIVACY_PAGE)))
        self.privacy_button.hide()
        self.key_button = PrimaryPushButton("Добавить ключ Steam", self.achievements_box.body, FIF.PEOPLE)
        self.key_button.setToolTip("Мастер подключения к Steam — сразу на шаге ключа, если SteamID запомнен")
        self.key_button.clicked.connect(lambda: self.win.run_steam_setup())
        self.key_button.hide()
        self.achievements_list = QGridLayout()
        self.achievements_list.setHorizontalSpacing(32)
        self.achievements_list.setVerticalSpacing(14)
        self.achievement_rows = []
        self.achievement_columns = 0
        self.achievements_box.body_layout.addWidget(self.achievements_progress, 0, Qt.AlignHCenter)
        self.achievements_box.body_layout.addWidget(self.achievements_note)
        self.achievements_box.body_layout.addWidget(self.privacy_button, 0, Qt.AlignHCenter)
        self.achievements_box.body_layout.addWidget(self.key_button, 0, Qt.AlignHCenter)
        self.achievements_box.body_layout.addSpacing(6)
        self.achievements_box.body_layout.addLayout(self.achievements_list)

        # Шапка во всю ширину, всё остальное — одной колонкой по центру с отступами по бокам.
        # Колонка не шире CONTENT_WIDTH, текст — не шире TEXT_WIDTH, чтобы строки не растягивались.
        column = QWidget(self)
        inner = QVBoxLayout(column)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(16)
        inner.addWidget(buttons_box)
        inner.addWidget(self.media_view)
        inner.addWidget(self.strip_scroll)
        inner.addWidget(self.chips_box)
        inner.addSpacing(8)
        inner.addLayout(centered(self.about_box, self.TEXT_WIDTH))
        inner.addSpacing(8)
        inner.addWidget(self.achievements_box)

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 24)  # полоса прокрутки Fluent рисуется поверх, место под неё не нужно
        layout.setSpacing(16)
        layout.addWidget(self.header)
        sides = centered(column, self.CONTENT_WIDTH)
        sides.setContentsMargins(self.SIDE_MARGIN, 0, self.SIDE_MARGIN, 0)
        layout.addLayout(sides)
        layout.addStretch(1)
        self.scroll = ScrollArea(self)
        self.scroll.setWidget(content)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget {background: transparent; border: none}")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.scroll)

    # --- Открытие игры ---
    def show_game(self, game):
        self.stop_video()
        self._token += 1
        previous, self.game = self.game, game
        self._live_urls = []
        # Замер: когда страница на экране, когда пришли фон и описание (по ним видно, что ждёт пользователь)
        self.timing = Timing(f"карточка «{game['name']}»")
        self._waiting = {"фон", "описание"} if game.get("appid") else {"фон"}
        token = self._token
        QTimer.singleShot(20000, lambda: token == self._token and self.timing.done("не всё пришло за 20 с"))
        self.media, self._wanted = [], None
        self.pixmaps.clear()
        self.loader.clear()
        for thumb in self.thumbs:
            self.strip_layout.removeWidget(thumb)  # сразу, иначе новые превью встанут вперемешку со старыми
            thumb.deleteLater()
        self.thumbs = []
        self.trailer_sources = []
        self.header.set_game(game["name"])
        if previous and previous is not game:
            # Ушли с игры, не выбрав вариант живого фона, — просмотренные варианты больше не нужны.
            # Шапка уже отпустила файл, удаляем в фоне
            Worker(core.discard_animated_variants, dict(previous), parent=self).start()
        self.backdrop = None
        self.backdrop_anim.stop()
        self.update()
        self.translated_note.hide()
        self.about_text.hide()
        self.players_title.hide()
        clear_layout(self.players_box)
        self.chip_values = {}
        self._rebuild_chips()
        self._reset_achievements()
        self.update_buttons()
        show_notes_count(self.notes_button, game)
        self.scroll.verticalScrollBar().setValue(0)

        key = core.griddb_key()
        self._art_shown = {}
        for kind in core.ART_KINDS:
            # Эту игру уже открывали — фон и логотип сразу из памяти, без серого кадра; файл всё равно
            # проверяется в фоне (вдруг картинку сменили), а распаковка из файла — тоже в фоне
            cached = _remembered_art(game, kind)
            if cached:
                self._on_art(kind, *cached)
            self._run(_artwork_with_image, (dict(game), kind, key),
                      lambda result, k=kind: self._on_art(k, *result))
        self._run(core.find_animated_hero, (dict(game), key), self._on_animated_hero)

        if game.get("appid"):
            self.about_title.show()
            self.description.setText("Загружаю описание из Steam…")
            self.media_view.show_text("Загружаю скриншоты…")
            self._run(core.get_game_details, (game["appid"],), self._on_details, self._on_details_failed)
            # Отзывы — отдельно от описания: меняются каждый день и не должны задерживать страницу
            self._run(core.get_reviews, (game["appid"],), self._on_reviews,
                      lambda message: core.log.warning("Отзывы Steam не загрузились: %s", message))
            settings = core.load_settings()
            self._run(core.get_achievements, (game["appid"], settings["steam_api_key"], settings["steam_id"]),
                      self._on_achievements, self._on_achievements_failed)
            self._cards_details = None
            self._update_cards_button()
            if settings.get("steam_api_key") and card_steam_id(self.win):
                # Значки — из кэша или раз в 15 минут из Steam; пришли — кнопка и её значок обновятся
                self._run(core.load_badges, (settings["steam_api_key"], card_steam_id(self.win), False),
                          lambda _data: self._update_cards_button(), lambda _message: None)
        else:
            self.cards_button.hide()
            self._show_without_details("Игра добавлена вручную, без связи со Steam. Нажмите «Найти в Steam» — "
                                       "программа найдёт её в магазине, и здесь появятся описание, скриншоты "
                                       "и трейлеры.")
        timing = self.timing
        QTimer.singleShot(0, lambda: timing.mark("на экране"))  # сработает, когда страница нарисована

    def _timing_mark(self, label):
        """Этап карточки готов; пришло всё, чего ждали, — замер уходит в лог."""
        if label not in self._waiting:
            return
        self._waiting.discard(label)
        self.timing.mark(label)
        if not self._waiting:
            self.timing.done()

    def _run(self, fn, args, on_done, on_fail=None):
        """Фоновая задача; ответ принимается, только если за это время не открыли другую игру."""
        token = self._token
        worker = Worker(fn, *args, parent=self)
        worker.finished.connect(lambda result: token == self._token and on_done(result))
        if on_fail:
            worker.failed.connect(lambda message: token == self._token and on_fail(message))
        worker.start()

    def _on_art(self, kind, path, image=None):
        if kind == "hero":
            self._timing_mark("фон")
        if image is None:  # картинку не распаковали заранее (выбор другого фона/логотипа) — как раньше
            image = QImage(path) if path else QImage()  # файл мог смениться под тем же именем
        elif image.isNull():
            return
        else:
            shown = getattr(self, "_art_shown", None)
            if shown is not None:  # уже показали её же из памяти при открытии — второй раз не ставим
                mark = (path, image.cacheKey())
                if shown.get(kind) == mark:
                    return
                shown[kind] = mark
        pixmap = QPixmap.fromImage(image) if not image.isNull() else QPixmap()
        if pixmap.isNull():
            return
        if kind == "hero":
            self.header.set_hero(pixmap)
            backdrop = _remembered_backdrop(path)
            if backdrop is not None:
                self._on_backdrop(backdrop)
            else:
                self._run(_backdrop_remembering, (path,), self._on_backdrop)
        else:
            self.header.set_logo(pixmap)

    def _on_animated_hero(self, info):
        """У игры есть живой фон в SteamGridDB — в шапке появляется значок. Качается он по нажатию."""
        if not info:
            return
        self._live_urls = info["urls"]
        if not self.header.show_live(info["path"], len(info["urls"]), info["chosen"]):
            core.log.warning("Живой фон %s не открылся (нет поддержки WebP в Qt?) — значок не показываю",
                             info["path"])

    def _download_live(self, index):
        """Нужен вариант живого фона номер index — качаем его в фоне, ход загрузки рисуется кольцом на значке.
        Уже скачанный вариант откроется сразу."""
        token, game = self._token, dict(self.game)
        url = self._live_urls[index] if 0 <= index < len(self._live_urls) else None
        if not url:
            self.header.live_failed()
            return
        relay = ProgressRelay(self)
        relay.progress.connect(lambda _text, percent: token == self._token and self.header.set_live_progress(percent))
        worker = Worker(core.download_animated_hero, game, index, url, lambda percent: relay.report("", percent),
                        lambda: token != self._token, parent=self)
        worker.finished.connect(lambda path: token == self._token and self._on_live_downloaded(path, index))
        worker.failed.connect(lambda message: token == self._token and self._on_live_failed(message))
        worker.finished.connect(relay.deleteLater)
        worker.failed.connect(relay.deleteLater)
        worker.start()

    def _on_live_downloaded(self, path, index):
        first = self.header.live_path is None  # первый скачанный вариант сразу становится выбранным
        if not path:
            self.header.live_failed()
        elif not self.header.live_ready(path, index, chosen=index if first else None):
            core.log.warning("Живой фон %s не открылся (нет поддержки WebP в Qt?)", path)
            notify("warning", self.win, "Живой фон не открылся", "Остаётся обычный фон.")

    def _on_live_failed(self, message):
        self.header.live_failed()
        notify("warning", self.win, "Не удалось скачать живой фон", message)

    def _keep_live(self, index):
        """✓ — оставить этот вариант живого фона, остальные просмотренные удалить с диска."""
        token, game = self._token, dict(self.game)
        self.header.release_live()  # файл сейчас переименуется — Qt должен его отпустить
        worker = Worker(core.keep_animated_hero, game, index, parent=self)
        worker.finished.connect(lambda result: token == self._token and self._on_live_kept(result, index))
        worker.failed.connect(lambda message: token == self._token and self._on_keep_failed(message))
        worker.start()

    def _on_live_kept(self, result, index):
        self.header.live_ready(result["path"], index, chosen=index)
        freed = f" Освободилось {disk_size_text(result['freed'])}." if result["freed"] >= 1024 ** 2 else ""
        notify("success", self.win, "Живой фон сохранён",
               f"Вариант {index + 1} из {len(self._live_urls)}. Остальные просмотренные удалены.{freed}")

    def _on_keep_failed(self, message):
        self.header.live_ready(self.header.live_path, self.header.live_index)  # остаёмся на том же варианте
        notify("warning", self.win, "Не удалось сохранить живой фон", message)

    # --- Размытая подложка под всей страницей ---
    def _on_backdrop(self, path):
        pixmap = QPixmap.fromImage(QImage(path)) if path else QPixmap()  # файл мог смениться под тем же именем
        if pixmap.isNull():
            return
        self.backdrop = pixmap
        self.backdrop_anim.stop()
        self.backdrop_anim.start()

    def _set_backdrop_opacity(self, value):
        self.backdrop_opacity = value
        self.update()

    def paintEvent(self, event):
        if not self.backdrop:
            return
        painter = QPainter(self)
        # Подложка не прокручивается вместе со страницей и заполняет её целиком. Растянутую копию храним:
        # иначе каждый кадр живого фона в шапке заново растягивал бы картинку на всю страницу
        w, h = self.width(), self.height()
        key = (w, h, self.backdrop.cacheKey())
        if getattr(self, "_backdrop_key", None) != key:
            scale = max(w / self.backdrop.width(), h / self.backdrop.height())
            self._backdrop_scaled = self.backdrop.scaled(max(1, round(self.backdrop.width() * scale)),
                                                         max(1, round(self.backdrop.height() * scale)),
                                                         Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            self._backdrop_key = key
        scaled = self._backdrop_scaled
        painter.setOpacity(self.backdrop_opacity * (0.55 if isDarkTheme() else 0.35))
        painter.drawPixmap((w - scaled.width()) // 2, (h - scaled.height()) // 2, scaled)

    def _show_without_details(self, text):
        self.chip_values = {}
        self._rebuild_chips()
        self.about_title.hide()
        self.about_text.hide()
        self.description.setText(text)
        cover = core.find_cover(self.game["name"])
        pixmap = QPixmap(cover) if cover else QPixmap()
        if pixmap.isNull():
            self.media_view.show_text("Нет картинок")
        else:
            self.media_view.show_pixmap(pixmap)

    # --- Коллекционные карточки (тест) ---
    def _update_cards_button(self):
        """Кнопка «Карточки» — только у игр, у которых карточки есть (отметка магазина) или есть ваш значок.
        Вариант 2: картинка значка — значком на самой кнопке."""
        game = self.game
        if not game or not game.get("appid"):
            self.cards_button.hide()
            return
        steam_id = card_steam_id(self.win)
        badge = core.cached_badge(game["appid"], steam_id) if steam_id else None
        has_cards = (self._cards_details or {}).get("trading_cards")  # None — магазин ещё не ответил
        self.cards_button.setVisible(bool(badge) or has_cards is not False)

    def _on_details(self, details):
        self._cards_details = details if isinstance(details, dict) else None
        self._update_cards_button()
        self._timing_mark("описание")
        if not details:
            self._show_without_details("Магазин Steam не отдаёт страницу этой игры — возможно, её сняли с продажи.")
            return
        release = details["release_date"] + (" (ещё не вышла)" if details["coming_soon"] else "")
        release_caption = "Дата выхода"
        if not details["release_date"].strip():
            # На странице магазина даты нет — год из сведений, собранных для фильтров рулетки
            year = core.meta_year(self.win.steam_meta.get(str(int(self.game["appid"]))))
            release, release_caption = (str(year), "Год выхода") if year else ("", release_caption)
        values = {
            "genres": ("Жанры", ", ".join(details["genres"]), None),
            "release": (release_caption, release, None),
            "developers": ("Разработчик", ", ".join(details["developers"]), None),
        }
        if details["metacritic"]:
            values["metacritic"] = ("Metacritic", f"{details['metacritic']} из 100", details.get("metacritic_url"))
        self.chip_values.update({k: v for k, v in values.items() if v[1]})
        # Обзоры русских изданий: прямой адрес обзора узнать нельзя — ищем его по сайту издания
        name = self.game["name"]
        self.press_links = [(title, f"https://www.google.com/search?q={quote_plus(f'site:{site} {name} обзор')}")
                            for title, site in REVIEW_SITES]
        self._rebuild_chips()

        self.description.setText(details["description"] or "Steam не прислал описание.")
        about = details.get("about") or ""
        self.about_text.setText(about)
        self.about_text.setVisible(bool(about))
        self.translated_note.setText("Описание переведено автоматически")
        self.translated_note.setVisible(bool(details.get("translated")))
        if core.needs_translation(details) and core.translation_enabled():
            # Сначала показываем оригинал, перевод подставим, когда переводчик ответит
            self.translated_note.setText("Перевожу описание на русский…")
            self.translated_note.show()
            self._run(core.translate_details, (details,), self._on_translated,
                      lambda message: self.translated_note.hide())

        # Трейлеры — кнопкой ▶ в шапке: все адреса всех трейлеров по очереди, первый открывшийся играет
        self.trailer_sources = [url for movie in details["movies"]
                                for url in (movie.get("sources") or [movie.get("url")]) if url]
        self.header.set_trailer(bool(self.trailer_sources))

        self.media = [{"thumb": s["thumb"], "full": s["full"]} for s in details["screenshots"]]
        for i, item in enumerate(self.media):
            thumb = Thumb(False, self.strip)
            thumb.clicked.connect(lambda i=i: self.select(i))
            self.strip_layout.insertWidget(i + 1, thumb)  # после левой растяжки
            self.thumbs.append(thumb)
            if item["thumb"]:
                self.loader.request(item["thumb"])
        self.strip_scroll.setVisible(len(self.media) > 1)  # один скриншот — лента не нужна
        if self.media:
            self.select(0)
        else:
            self.media_view.show_text("У игры нет скриншотов в магазине Steam")

    def _on_translated(self, details):
        """Перевод описания пришёл — подменяем оригинал. None — переводчик не ответил, остаётся оригинал."""
        if not details:
            self.translated_note.hide()
            return
        self.description.setText(details["description"] or "Steam не прислал описание.")
        about = details.get("about") or ""
        self.about_text.setText(about)
        self.about_text.setVisible(bool(about))
        self.translated_note.setText("Описание переведено автоматически")
        self.translated_note.show()

    # --- Плашки ---
    def _rebuild_chips(self):
        clear_layout(self.chips)
        chips = []
        for key in self.CHIP_ORDER:
            if key in self.chip_values:
                caption, value, url = self.chip_values[key]
                chips.append(InfoChip(caption, value, url, self.chips_box))
        if self.chip_values:  # обзоры изданий и время прохождения — только у игр из магазина
            for title, url in self.press_links:
                chips.append(InfoChip("Обзор", title, url, self.chips_box))
            chips.append(InfoChip("How Long To Beat", "Сколько проходить", hltb_url(self.game["name"]),
                                  self.chips_box))
        for chip in chips:
            chip.linkClicked.connect(self.home.open_link)
            self.chips.addWidget(chip)
        self.chips_box.setVisible(bool(self.chip_values))
        self.chips.invalidate()

    # --- Отзывы игроков ---
    def _on_reviews(self, reviews):
        if not reviews:
            return
        core.log.info("Отзывы Steam «%s»: %s, всего %s, цитат %d", self.game["name"], reviews.get("score") or "—",
                      reviews.get("total"), len(reviews.get("excerpts") or []))
        if reviews.get("total"):
            percent = round(100 * reviews["positive"] / reviews["total"])
            count = f"{reviews['total']:,}".replace(",", " ")
            value = f"{reviews['score']} · {percent}% из {count}" if reviews.get("score") else f"{percent}% из {count}"
            url = f"https://store.steampowered.com/app/{self.game['appid']}/#app_reviews_hash"
            self.chip_values["reviews"] = ("Отзывы в Steam", value, url)
            if "genres" in self.chip_values or "release" in self.chip_values:
                self._rebuild_chips()  # иначе плашки появятся вместе с описанием
        self._show_player_reviews(reviews.get("excerpts") or [])

    def _show_player_reviews(self, excerpts):
        clear_layout(self.players_box)
        self.players_title.setVisible(bool(excerpts))
        for review in excerpts:
            verdict = "👍 Рекомендует" if review["up"] else "👎 Не рекомендует"
            meta = f"{verdict} · {review['hours']:g} ч в игре".replace(".", ",")
            if review.get("translated"):
                meta += " · переведено"
            caption = CaptionLabel(meta, self.about_box)
            text = BodyLabel(f"«{review['text']}»", self.about_box)
            text.setWordWrap(True)
            self.players_box.addWidget(caption)
            self.players_box.addWidget(text)
            self.players_box.addSpacing(10)

    # --- Достижения ---
    def _reset_achievements(self):
        self.achievements = None
        self.icon_rows = {}
        self.achievement_rows = []
        self.achievement_columns = 0
        clear_layout(self.achievements_list)
        self.privacy_button.hide()
        self.key_button.hide()
        self.achievements_box.set_expanded(False)
        self.achievements_box.hide()

    def _on_achievements(self, data):
        if not data:
            return  # у игры нет достижений — блока нет
        self.achievements_box.show()
        if data.get("error"):
            self.achievements_box.set_title("Достижения")
            self.achievements_progress.hide()
            self.achievements_note.setText(data["error"])
            self.key_button.setVisible(bool(data.get("no_key")))
            return
        self.achievements = data
        self.privacy_button.setVisible(bool(data.get("private")))
        total, unlocked = len(data["items"]), data["unlocked"]
        self.chip_values["achievements"] = ("Достижения", f"{unlocked} из {total}" if unlocked is not None
                                            else str(total), None)
        if "genres" in self.chip_values or "release" in self.chip_values:
            self._rebuild_chips()
        if unlocked is None:
            self.achievements_box.set_title(f"Достижения — {total}")
            self.achievements_progress.hide()
            self.achievements_note.setText(data.get("progress_note") or "Steam не отдал ваш прогресс в этой игре.")
        else:
            self.achievements_box.set_title(f"Достижения — получено {unlocked} из {total}")
            self.achievements_progress.show()
            self.achievements_progress.setRange(0, total)
            self.achievements_progress.setValue(unlocked)
            self.achievements_note.setText("")
        if total > self.MAX_ACHIEVEMENTS:
            self.achievements_note.setText((self.achievements_note.text() + " " if self.achievements_note.text()
                                            else "") + f"Показаны первые {self.MAX_ACHIEVEMENTS}.")
        self.achievements_note.setVisible(bool(self.achievements_note.text()))
        if self.achievements_box.expanded:
            self._build_achievements()

    def _on_achievements_failed(self, message):
        core.log.warning("Достижения для «%s» не загрузились: %s", self.game["name"], message)

    def _on_achievements_toggled(self, expanded):
        if expanded and self.achievements and not self.achievement_rows:
            self._build_achievements()

    def _build_achievements(self):
        """Строки создаются при первом раскрытии блока — так страница открывается быстрее."""
        clear_layout(self.achievements_list)
        self.icon_rows = {}
        self.achievement_rows = []
        for item in self.achievements["items"][:self.MAX_ACHIEVEMENTS]:
            row = AchievementRow(item, self.achievements_box.body)
            self.achievement_rows.append(row)
            url = item["icon"] if item["unlocked"] else item["icon_gray"]
            if url:
                self.icon_rows.setdefault(url, []).append(row)
                if url in self.pixmaps:
                    row.set_pixmap(self.pixmaps[url])
                else:
                    self.loader.request(url)
        self.achievement_columns = 0
        self._place_achievements()

    def _place_achievements(self):
        """Сколько колонок влезает в ширину блока — столько и делаем; при смене размера окна перекладываем."""
        if not self.achievement_rows:
            return
        width = self.achievements_box.width() or self.width()
        columns = max(1, min(3, width // self.ACHIEVEMENT_WIDTH))
        if columns == self.achievement_columns:
            return
        self.achievement_columns = columns
        for row in self.achievement_rows:
            self.achievements_list.removeWidget(row)
        for c in range(3):
            self.achievements_list.setColumnStretch(c, 1 if c < columns else 0)
        for i, row in enumerate(self.achievement_rows):
            self.achievements_list.addWidget(row, i // columns, i % columns)

    def _on_details_failed(self, message):
        self._timing_mark("описание")
        self._show_without_details(f"Не удалось загрузить страницу из Steam: {message}")

    # --- Скриншоты ---
    def select(self, index):
        item = self.media[index]
        for i, thumb in enumerate(self.thumbs):
            thumb.set_selected(i == index)
        self._wanted = item["full"]
        if item["full"] in self.pixmaps:
            self.media_view.show_pixmap(self.pixmaps[item["full"]])
            return
        preview = self.pixmaps.get(item["thumb"])  # пока качается большая картинка — показываем превью
        if preview:
            self.media_view.show_pixmap(preview)
        else:
            self.media_view.show_text("Загружаю…")
        self.loader.request(item["full"], front=True)

    def _on_image(self, url, content):
        pixmap = QPixmap()
        if not content or not pixmap.loadFromData(content):
            return
        self.pixmaps[url] = pixmap
        for item, thumb in zip(self.media, self.thumbs):
            if item["thumb"] == url:
                thumb.set_pixmap(pixmap)
        if url == self._wanted:
            self.media_view.show_pixmap(pixmap)
        for row in self.icon_rows.get(url, []):
            row.set_pixmap(pixmap)

    # --- Трейлер ---
    def play_trailer(self):
        if self.trailer_sources:
            self.play_video(self.trailer_sources)

    def play_video(self, sources):
        if self.overlay is None:
            self.overlay = VideoOverlay(self.win)
            self.overlay.failed.connect(self._on_video_failed)
            self.overlay.closed.connect(lambda: self.header.hold_movie(False))
        self.header.hold_movie(True)  # под трейлером живой фон не нужен — не отнимаем у видео время
        self.overlay.play(sources, self.game["name"], self.backdrop)

    def stop_video(self):
        if self.overlay:
            self.overlay.close_video()

    def _on_video_failed(self):
        notify("warning", self.win, "Трейлер не воспроизводится",
               "Проигрыватель не открыл видео из Steam. Трейлер можно посмотреть в магазине Steam.")

    # --- Кнопки ---
    def update_buttons(self):
        appid = self.game.get("appid") if self.game else None
        installed = bool(appid) and core.is_installed(appid)
        self.play_button.setVisible(bool(appid))
        self.store_button.setVisible(bool(appid))
        self.link_button.setVisible(bool(self.game) and not appid)
        owned = bool(appid) and self.win.owns(appid)
        self.store_button.setText(OWNED_STORE_TEXT if owned else "Магазин Steam")
        self.store_button.setIcon(FIF.HEART if owned else FIF.SHOPPING_CART)
        self.store_button.setToolTip(OWNED_STORE_TIP if owned else "Страница игры в магазине Steam")
        self.play_button.setText("Играть" if installed else "Установить")
        self.play_button.setIcon(FIF.PLAY if installed else FIF.DOWNLOAD)
        completed = bool(self.game and self.game.get("completed_at"))
        self.play_button.setEnabled(not completed)
        self.play_button.setToolTip("")
        if completed:  # пройденная: кнопка с кубком выключена, как у портов
            self.play_button.setVisible(True)
            self.play_button.setText("Пройдена")
            self.play_button.setIcon(trophy_icon())
            self.play_button.setToolTip(completed_text(self.game)[:1].upper() + completed_text(self.game)[1:]
                                        + ". Снова играть — «Вернуть в игру»")
        self.complete_button.setIcon(trophy_icon())  # цвет — под тему, её могли сменить
        self.complete_button.setVisible(bool(self.game) and not completed)
        self.replay_button.setVisible(completed)
        self.done_button.setVisible(bool(self.game) and not completed and not self.win.roulette.has(self.game))
        music_page = getattr(self.win, "music_page", None)
        album = music_page.album_for_game(self.game) if music_page and self.game else None
        owned = music_page.owned_for_game(self.game) if music_page and self.game and not album else None
        self.soundtrack_button.setVisible(bool(album or owned))
        if album:
            self.soundtrack_button.setText("Слушать саундтрек")
            self.soundtrack_button.setIcon(FIF.MUSIC)
            self.soundtrack_button.setToolTip(f"«{album['name']}» — скачан в Steam, треков: {len(album['tracks'])}")
        elif owned:
            self.soundtrack_button.setText("Скачать саундтрек")
            self.soundtrack_button.setIcon(FIF.DOWNLOAD)
            self.soundtrack_button.setToolTip(f"«{owned['name']}» есть в вашей библиотеке Steam, но не скачан. "
                                              "Скачается — появится на вкладке «Саундтреки».")
        self.buttons.invalidate()

    def listen_soundtrack(self):
        album = self.win.music_page.album_for_game(self.game)
        if album:
            self.win.music_page.play_album(album)
            notify("success", self.win, "Играет саундтрек",
                   f"«{album['name']}». Управлять музыкой — кнопками справа вверху или на вкладке «Саундтреки».")
            return
        owned = self.win.music_page.owned_for_game(self.game)
        if owned:
            self.win.music_page.download(owned)

    def play(self):
        self.stop_video()
        self.win.launch_game(self.game)

    def open_store(self):
        self.stop_video()
        self.win.open_in_steam(f"steam://store/{self.game['appid']}", self.game, "store")

    def showEvent(self, event):
        super().showEvent(event)
        if self.game:
            self.update_buttons()  # игру могли установить, пока мы были на другой вкладке

    def hideEvent(self, event):
        super().hideEvent(event)
        self.stop_video()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        QTimer.singleShot(0, self._fit_media)

    def _fit_media(self):
        self.header.fit_width(self.scroll.viewport().width())
        self._place_achievements()
        # 16:9 по ширине страницы, но не выше ~60% окна — чтобы под скриншотом было видно ленту и описание
        width = self.media_view.width()
        limit = max(220, round(self.scroll.viewport().height() * 0.6))
        self.media_view.setFixedHeight(max(220, min(round(width * 9 / 16), limit)))


# Имена из других частей ui: их подставляет ui/__init__.py, когда загружены все части (части
# ссылаются друг на друга). Импорт ниже — только для подсказок редактора
if TYPE_CHECKING:
    from .common import notify
    from .player import fluent_icon
    from .media import HeroHeader, ImageLoader, MediaView, Thumb
    from .dialogs import ProgressRelay
    from .game_widgets import (
        AchievementRow, CenteredFlowLayout, InfoChip, OWNED_STORE_TEXT, OWNED_STORE_TIP, REVIEW_SITES, Spoiler,
        VideoOverlay, card_steam_id, centered, clear_layout, resized_font, step_art
    )
    from .cards import open_cards
    from .notes import open_notes, show_notes_count
    from .music import disk_size_text
    from .port_widgets import PolaroidIcon, completed_text, hltb_url, trophy_icon
