"""Страница «Рулетка»: фильтры, сбор сведений для фильтров.

Часть пакета ui (раньше — один файл MySteamRandomApp.py)."""

from typing import TYPE_CHECKING
import math
import random
import threading
import time
from PySide6.QtCore import QObject, QPropertyAnimation, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QFileDialog, QGraphicsOpacityEffect, QGridLayout, QHBoxLayout, QStackedWidget, QVBoxLayout, QWidget
)
from qfluentwidgets import (
    Action, BodyLabel, CaptionLabel, CheckBox, ComboBox, FluentIcon as FIF, MessageBoxBase, PrimaryPushButton,
    ProgressBar, RoundMenu, ScrollArea, StrongBodyLabel, SubtitleLabel, TitleLabel, TransparentPushButton,
    themeColor
)
import core

from ._base import QWebEngineView, Worker

class MetaCollector(QObject):
    """Жанры, год выхода и отзывы игр Steam для фильтров рулетки — собираются в фоне после импорта, синхронизации
    и при запуске (то, что не успели). Один сбор за раз; собранное лежит в win.steam_meta."""

    changed = Signal()  # пришла новая порция сведений или сбор закончился
    _progress = Signal(int, int)  # из фонового потока
    _done = Signal(object)

    DELAY_MS = 4000  # список игр меняется пачкой (импорт) — начинаем, когда он успокоится
    RETRY_MS = 10 * 60 * 1000  # магазин перестал отвечать — пробуем снова через 10 минут
    RELOAD_S = 3  # сведения с диска перечитываются не чаще раза в 3 с
    NOTICE_MIN = 10  # столько игр без сведений — предупреждаем, что фильтры будут позже

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.running = False
        self.state = None  # (готово, всего), пока идёт сбор
        self._again = False
        self._stop = False
        self._loaded_at = 0.0
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.start)
        self._progress.connect(self._on_progress)
        self._done.connect(self._on_done)

    def appids(self):
        return sorted({int(g["appid"]) for g in self.win.library.games if g.get("appid")})

    def missing(self, appids=None):
        meta = self.win.steam_meta
        return [a for a in (self.appids() if appids is None else appids) if not core.meta_ready(meta.get(str(a)))]

    def schedule(self, delay=None):
        self.timer.start(self.DELAY_MS if delay is None else delay)

    def stop(self):
        self._stop = True

    def start(self):
        if self.running:
            self._again = True  # список поменялся во время сбора — после него соберём и новые
            return
        appids = self.appids()
        missing = self.missing(appids)
        now = time.time()
        stale = any(now - (self.win.steam_meta.get(str(a)) or {}).get("store_fetched", 0) > core.STEAM_META_STORE_TTL
                    for a in appids)
        if not appids or not (missing or stale):
            return
        if len(missing) >= self.NOTICE_MIN:
            core.log.info("Собираю жанры, годы и оценки для фильтров рулетки: игр без сведений — %d", len(missing))
            notify("info", self.win, "Фильтры рулетки — чуть позже",
                   f"Собираю из магазина Steam жанры, год выхода и отзывы: {game_word(len(missing))}. Это идёт в фоне "
                   "и займёт какое-то время — пока сбор не закончится, фильтры знают не все игры. Ход сбора — "
                   "на «Рулетке», под заголовком.", 9000)
        self.running, self._again, self._stop = True, False, False
        self.state = (len(appids) - len(missing), len(appids))
        self.changed.emit()
        threading.Thread(target=self._run, args=(appids,), daemon=True).start()

    def _run(self, appids):
        try:
            result = core.collect_steam_meta(appids, lambda done, total: self._progress.emit(done, total),
                                             lambda: self._stop)
        except Exception:  # noqa: BLE001 — без сведений фильтры просто не знают игру, программа работает
            core.log.exception("Сбор жанров и оценок для фильтров рулетки сломался")
            result = None
        try:
            self._done.emit(result)
        except RuntimeError:
            pass  # программу закрыли

    def _on_progress(self, done, total):
        self.state = (done, total)
        # Сведения перечитываем и сообщаем о них не на каждую игру: барабан с фильтрами пересобирается по сигналу
        if time.monotonic() - self._loaded_at >= self.RELOAD_S:
            self._loaded_at = time.monotonic()
            self.win.steam_meta = core.load_steam_meta()
            self.changed.emit()

    def _on_done(self, result):
        self.running, self.state = False, None
        self.win.steam_meta = core.load_steam_meta()
        self.changed.emit()
        if self._again:
            self.schedule(1000)
        elif result and result.get("stopped"):
            self.schedule(self.RETRY_MS)


class RouletteFilterDialog(MessageBoxBase):
    """«Фильтры» рулетки: жанры, год выхода и отзывы. Только для игр Steam — по сведениям из магазина Steam;
    игры, о которых сведений ещё нет, под включённый фильтр не попадают."""

    GENRE_COLUMNS = 3
    DIALOG_WIDTH = 640
    DIALOG_PAD = 72  # поля окна по бокам и полоса прокрутки жанров
    DIALOG_SIDE = 60  # от краёв окна программы

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.dialog_width = self.DIALOG_WIDTH
        filters = win.roulette_filters()
        self.games = [g for g in win.library.games if g.get("appid") and not win.roulette.has(g)]
        self.manual = sum(1 for g in win.library.games if not g.get("appid") and not win.roulette.has(g))
        self._load_entries()
        counts = {}
        for entry in self.entries:
            for genre in entry.get("genres") or []:
                counts[genre] = counts.get(genre, 0) + 1
        for genre in filters.get("genres") or []:
            counts.setdefault(genre, 0)  # жанр выбран раньше, а игр с ним сейчас нет — галочку не теряем
        years = sorted({y for y in (core.meta_year(e) for e in self.entries) if y}
                       | {y for y in (filters.get("year_from"), filters.get("year_to")) if isinstance(y, int)})

        self.viewLayout.addWidget(SubtitleLabel("Фильтры рулетки", self))
        self.viewLayout.addWidget(plain_label(
            "Только для игр Steam. Жанры, год выхода и отзывы — из магазина Steam. Игры, о которых сведений ещё нет, "
            "под включённый фильтр не попадают, пока сведения не соберутся.", self, caption=True))

        self.viewLayout.addWidget(StrongBodyLabel("Жанры", self))
        self.genre_boxes = {}
        if counts:
            self.viewLayout.addWidget(plain_label("Подойдёт игра с любым из отмеченных жанров. Ничего не отмечено — "
                                                  "любые.", self, caption=True))
            body = QWidget()
            grid = QGridLayout(body)
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setHorizontalSpacing(16)
            grid.setVerticalSpacing(8)
            chosen = set(filters.get("genres") or [])
            for genre, count in sorted(counts.items(), key=lambda item: (-item[1], item[0])):
                box = CheckBox(f"{genre} ({count})", body)
                box.setChecked(genre in chosen)
                box.stateChanged.connect(self._update)
                self.genre_boxes[genre] = box
            # Окно — по самому длинному жанру («Многопользовательские игры (12)»), чтобы подпись не обрезалась;
            # в три колонки не влезает в окно программы — жанры встают в две
            column = max(box.sizeHint().width() for box in self.genre_boxes.values())
            room = win.width() - 2 * self.DIALOG_SIDE
            columns = self.GENRE_COLUMNS
            while columns > 2 and column * columns + 16 * (columns - 1) + self.DIALOG_PAD > room:
                columns -= 1
            self.dialog_width = max(self.DIALOG_WIDTH, min(room, column * columns + 16 * (columns - 1) +
                                                           self.DIALOG_PAD))
            for i, box in enumerate(self.genre_boxes.values()):
                grid.addWidget(box, i // columns, i % columns)
            scroll = ScrollArea(self)
            scroll.setWidget(body)
            scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget {background: transparent; border: none}")
            rows = math.ceil(len(counts) / columns)
            scroll.setFixedHeight(min(rows * 34 + 4, 240))
            self.viewLayout.addWidget(scroll)
        else:
            self.viewLayout.addWidget(plain_label("Жанры появятся, когда соберутся сведения об играх.", self,
                                                  caption=True))

        self.viewLayout.addWidget(StrongBodyLabel("Год выхода", self))
        self.years = years
        self.year_from = ComboBox(self)
        self.year_from.addItems(["любого"] + [str(y) for y in years])
        self.year_to = ComboBox(self)
        self.year_to.addItems(["любой"] + [str(y) for y in years])
        for box, value in ((self.year_from, filters.get("year_from")), (self.year_to, filters.get("year_to"))):
            box.setCurrentIndex(years.index(value) + 1 if value in years else 0)
            box.currentIndexChanged.connect(self._update)
        year_row = QHBoxLayout()
        year_row.setSpacing(10)
        year_row.addWidget(BodyLabel("с", self))
        year_row.addWidget(self.year_from)
        year_row.addWidget(BodyLabel("по", self))
        year_row.addWidget(self.year_to)
        year_row.addStretch(1)
        self.viewLayout.addLayout(year_row)

        self.viewLayout.addWidget(StrongBodyLabel("Отзывы в Steam", self))
        self.reviews_box = ComboBox(self)
        self.reviews_box.addItems([title for _, title in core.REVIEW_LEVELS])
        levels = [level for level, _ in core.REVIEW_LEVELS]
        minimum = filters.get("reviews") or 0
        self.reviews_box.setCurrentIndex(levels.index(minimum) if minimum in levels else 0)
        self.reviews_box.currentIndexChanged.connect(self._update)
        self.viewLayout.addWidget(self.reviews_box, 0, Qt.AlignLeft)

        self.status = plain_label("", self, caption=True)
        self.viewLayout.addWidget(self.status)
        reset = TransparentPushButton("Сбросить фильтры", self, FIF.CANCEL)
        reset.clicked.connect(self._reset)
        self.counter = StrongBodyLabel("", self)
        self.counter.setTextColor(themeColor(), themeColor())
        bottom = QHBoxLayout()
        bottom.addWidget(self.counter, 1)
        bottom.addWidget(reset)
        self.viewLayout.addLayout(bottom)

        self.yesButton.setText("Применить")
        self.cancelButton.setText("Отмена")
        self.widget.setMinimumWidth(self.dialog_width)
        self.widget.setMaximumWidth(self.dialog_width)
        win.meta.changed.connect(self._on_meta)  # сбор идёт — счётчики оживают прямо в окне
        self._update()

    def _load_entries(self):
        meta = self.win.steam_meta
        self.entries = [meta.get(str(int(g["appid"]))) or {} for g in self.games]

    def _on_meta(self):
        try:
            self._load_entries()
            self._update()
        except RuntimeError:
            pass  # окно уже закрыто

    def filters(self):
        """Выбор в окне — новым словарем (настройки по умолчанию общие, их не трогаем)."""
        year_from = self.years[self.year_from.currentIndex() - 1] if self.year_from.currentIndex() > 0 else None
        year_to = self.years[self.year_to.currentIndex() - 1] if self.year_to.currentIndex() > 0 else None
        if year_from and year_to and year_from > year_to:
            year_from, year_to = year_to, year_from
        return {"genres": sorted(g for g, box in self.genre_boxes.items() if box.isChecked()),
                "year_from": year_from, "year_to": year_to,
                "reviews": core.REVIEW_LEVELS[max(0, self.reviews_box.currentIndex())][0]}

    def _reset(self):
        for box in self.genre_boxes.values():
            box.setChecked(False)
        self.year_from.setCurrentIndex(0)
        self.year_to.setCurrentIndex(0)
        self.reviews_box.setCurrentIndex(0)
        self._update()

    def _update(self, *_):
        filters = self.filters()
        ready = sum(1 for e in self.entries if core.meta_ready(e))
        total = len(self.games)
        status = f"Сведения собраны: {ready} из {game_word(total)} Steam."
        if self.win.meta.running:
            status += " Сбор идёт в фоне — когда закончится, под фильтры попадут и остальные."
        elif ready < total:
            status += " Остальные соберутся позже — программа попробует сама."
        if self.manual:
            status += (f" Добавленные вручную без связи со Steam ({self.manual}) под фильтры не попадают: "
                       "сведений о них нет.")
        self.status.setText(status)
        if not core.filters_active(filters):
            self.counter.setText(f"Фильтры выключены — крутятся все игры Steam: {total + self.manual}")
            return
        matched = sum(1 for e in self.entries if core.meta_matches(e, filters))
        self.counter.setText(f"Подходит: {game_word(matched)}" if matched else "Под эти фильтры не подходит ни одна игра")


class HomePage(QWidget):
    """Вкладка «Рулетка»: барабан с одной кнопкой «Крутить», а после выбора — страница выпавшей игры."""

    OPEN_DELAY = 1200  # мс: рамка вокруг выпавшей игры успевает вспыхнуть, потом открывается её страница
    MARGINS = (36, 20, 36, 28)  # отступы барабана; страница игры идёт от края до края

    def __init__(self, window):
        super().__init__()
        self.setObjectName("homePage")
        self.win = window
        self.current = None
        self.backdrop = FilmBackdrop(self)

        # Мини-плеер не входит в раскладку, а лежит поверх в правом верхнем углу —
        # и над фоном рулетки, и над шапкой страницы игры, и над браузером
        self.title = TitleLabel("Во что сыграть дальше?", self)
        self.mini_player = MiniPlayer(self.win, self)
        self.mini_player.sizeChanged.connect(self._place_music_buttons)  # раскрылся — встаёт у правого края
        # Кнопки «назад/вперёд» появляются и прячутся — ставим плеер на место, когда он уже обновился
        self.win.music.trackChanged.connect(lambda: QTimer.singleShot(0, self._place_music_buttons))
        self.count_label = CaptionLabel("", self)

        self.top_bar = QWidget(self)  # заголовок и число игр; на странице игры прячется целиком
        top = QVBoxLayout(self.top_bar)
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(12)
        top.addWidget(self.title)
        top.addWidget(self.count_label)

        self.stack = QStackedWidget(self)
        self.loading_view = self._build_loading_view()
        self.reel_view = self._build_reel_view()
        self.game_page = GamePage(self)
        self.browser = BrowserPage(self) if QWebEngineView else None
        self.stack.addWidget(self.loading_view)
        self.stack.addWidget(self.reel_view)
        self.stack.addWidget(self.game_page)
        if self.browser:
            self.browser.backRequested.connect(self._leave_browser)
            self.stack.addWidget(self.browser)
        self._browser_return = None  # куда вернуться из браузера, если он открыт не с карточки игры

        self.page_layout = QVBoxLayout(self)
        self.page_layout.setContentsMargins(*self.MARGINS)
        self.page_layout.setSpacing(12)
        self.page_layout.addWidget(self.top_bar)
        self.page_layout.addWidget(self.stack, 1)

        self.win.libraryChanged.connect(self.on_library_changed)
        self.win.portsChanged.connect(self.on_library_changed)
        self.win.collectionsChanged.connect(self.on_library_changed)  # коллекцию могут крутить
        self.win.rouletteChanged.connect(self.on_library_changed)  # игру убрали из рулетки или сменили фильтры
        self.win.meta.changed.connect(self._on_meta_changed)
        self.win.covers.coverReady.connect(self.reel.refresh_cover)
        self.win.covers.progress.connect(self.on_cover_progress)
        self.win.covers.finished.connect(self.on_covers_finished)
        self.reel.show_idle(self.win.roulette_games())
        self.stack.setCurrentWidget(self.reel_view)
        self.update_count()
        self.update_buttons()

    NOTE_MS = 12000  # столько висит итог импорта над загрузкой обложек, потом исчезает

    def _build_loading_view(self):
        view = QWidget()
        # Итог импорта — здесь, а не всплывающим уведомлением: оно легло бы поверх этих надписей.
        # Ширина фиксированная: с переносом строк и выравниванием по центру Qt иначе даёт надписи высоту
        # одной строки, и текст обрезался («Импорт завершён. Подходит под»)
        self.loading_note = BodyLabel("", view)
        self.loading_note.setTextColor(themeColor(), themeColor())
        self.loading_note.setAlignment(Qt.AlignCenter)
        self.loading_note.setWordWrap(True)
        self.loading_note.setFixedWidth(560)
        self.loading_note.hide()
        self.note_timer = QTimer(self)
        self.note_timer.setSingleShot(True)
        self.note_timer.timeout.connect(lambda: self.set_loading_note(""))
        title = SubtitleLabel("Подготавливаем обложки", view)
        text = BodyLabel("Скачиваем картинки для ваших игр, чтобы барабан крутился красиво.\n"
                         "Это нужно один раз — дальше обложки берутся с диска.", view)
        text.setAlignment(Qt.AlignCenter)
        self.progress_bar = ProgressBar(view)
        self.progress_bar.setFixedWidth(420)
        self.progress_label = CaptionLabel("", view)
        # «Пропустить» здесь нет: без обложек барабан и плитка выглядят пустыми, а загрузка идёт один раз.
        # Карточки игр и другие вкладки открываются и во время неё

        layout = QVBoxLayout(view)
        layout.setSpacing(14)
        layout.addStretch(1)
        layout.addWidget(self.loading_note, 0, Qt.AlignHCenter)
        layout.addSpacing(10)
        for widget in (title, text, self.progress_bar, self.progress_label):
            layout.addWidget(widget, 0, Qt.AlignHCenter)
        layout.addStretch(1)
        return view

    def _build_reel_view(self):
        view = QWidget()
        self.reel = CoverReel(view)
        self.reel.spinFinished.connect(self.on_spin_finished)
        self.reel.cardPassed.connect(self.win.sounds.tick)

        self.name_label = SubtitleLabel("", view)
        self.name_label.setAlignment(Qt.AlignCenter)
        self.name_label.setWordWrap(True)
        self.name_effect = QGraphicsOpacityEffect(self.name_label)
        self.name_label.setGraphicsEffect(self.name_effect)
        self.name_anim = QPropertyAnimation(self.name_effect, b"opacity", self)
        self.name_anim.setDuration(500)

        self.spin_button = PrimaryPushButton("Крутить", view, FIF.SYNC)
        self.spin_button.setMinimumWidth(200)
        self.spin_button.clicked.connect(self.spin)
        # Что крутить — видно, когда кроме игр Steam есть порты или дисковые игры; варианты — из того, что есть
        self.pool_box = ComboBox(view)
        self.pool_box.setToolTip("Что крутит рулетка: игры Steam, порты, дисковые игры, игры для эмуляторов и XBOX — "
                                 "отдельно или вместе, или одну из ваших коллекций")
        self._pool_keys, self._pool_labels, self._pool_titles, self._pool_stored = [], [], {}, {}
        self.pool_box.currentIndexChanged.connect(self._on_pool_changed)
        # Фильтры по жанру, году и отзывам — только когда крутятся игры Steam
        self.filter_button = TransparentPushButton("Фильтры", view, FIF.FILTER)
        self.filter_button.clicked.connect(self.edit_filters)
        # Фон рулетки: ленты едут, стоят или своя картинка — если от движения укачивает
        self.backdrop_button = TransparentPushButton("Фон", view, FIF.PHOTO)
        self.backdrop_button.setToolTip("Фон рулетки: ленты из обложек (едут или стоят) или своя картинка")
        self.backdrop_button.clicked.connect(self._backdrop_menu)

        spin_row = QHBoxLayout()
        spin_row.setSpacing(12)
        spin_row.addStretch(1)
        spin_row.addWidget(self.spin_button)
        spin_row.addWidget(self.pool_box)
        spin_row.addWidget(self.filter_button)
        spin_row.addWidget(self.backdrop_button)
        spin_row.addStretch(1)

        layout = QVBoxLayout(view)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        layout.addStretch(1)
        layout.addWidget(self.reel)
        layout.addWidget(self.name_label)
        layout.addSpacing(8)
        layout.addLayout(spin_row)
        layout.addStretch(1)
        return view

    # Варианты в порядке показа; показываются те, для которых все источники не пусты. «Все игры» — все источники,
    # где есть игры (ключ all), пары — как раньше, и каждый свой список отдельно
    POOLS = (("steam", "Игры Steam"), ("all", "Все игры"), ("steam+ports", "Steam и порты"),
             ("steam+discs", "Steam и дисковые"), ("ports+discs", "Порты и дисковые"), ("ports", "Только порты"),
             ("discs", "Только дисковые"), ("emus", "Только эмуляторы"), ("xbox", "Только XBOX"))
    POOL_NAMES = {"steam": "игры Steam", "ports": "порты", "discs": "дисковые", "emus": "эмуляторы", "xbox": "XBOX"}

    def _on_pool_changed(self, index):
        if not 0 <= index < len(self._pool_keys):
            return
        pool = self._pool_keys[index]
        if pool == self.win.roulette_pool():
            return
        stored = self._pool_stored.get(pool, pool)
        self.win.settings["roulette_pool"] = stored
        core.save_settings(roulette_pool=stored)
        core.log.info("Рулетка крутит: %s", self._pool_titles.get(pool, pool))
        self.current = None
        self.name_label.setText("")
        self.on_library_changed()
        for page in self.win.own_pages():
            page.page.refresh()  # кнопка «Крутить ещё» на странице игры

    # --- Фон рулетки ---
    BACKDROP_TITLES = {"film": "Ленты из обложек — едут", "still": "Ленты из обложек — стоят",
                       "custom": "Своя картинка"}

    def _backdrop_menu(self):
        menu = RoundMenu(parent=self)
        current = self.backdrop.mode
        for mode, icon in (("film", FIF.PLAY), ("still", FIF.PAUSE)):
            action = Action(FIF.ACCEPT if mode == current else icon, self.BACKDROP_TITLES[mode], menu)
            action.triggered.connect(lambda _=False, m=mode: self._set_backdrop(m))
            menu.addAction(action)
        if core.roulette_backdrop():
            mine = Action(FIF.ACCEPT if current == "custom" else FIF.PHOTO, "Своя картинка", menu)
            mine.triggered.connect(lambda: self._set_backdrop("custom"))
            menu.addAction(mine)
        menu.addSeparator()
        pick = Action(FIF.FOLDER, "Выбрать картинку…", menu)
        pick.setToolTip("Программа сделает размытую копию — сам файл не трогается")
        pick.triggered.connect(self._pick_backdrop)
        menu.addAction(pick)
        button = self.backdrop_button
        menu.exec(button.mapToGlobal(button.rect().bottomLeft()))

    def _set_backdrop(self, mode):
        self.backdrop.set_mode(mode)
        mode = self.backdrop.mode  # своей картинки могло не оказаться
        core.save_settings(roulette_backdrop=mode)
        core.log.info("Фон рулетки: %s", self.BACKDROP_TITLES[mode])

    def _pick_backdrop(self):
        path, _ = QFileDialog.getOpenFileName(self, "Картинка для фона рулетки", "",
                                              "Изображения (*.png *.jpg *.jpeg *.webp *.bmp)")
        if not path:
            return
        show_busy(self.win, "Готовлю фон…", "Делаю размытую копию картинки. Сам файл не трогаю.")
        worker = Worker(core.save_roulette_backdrop, path, parent=self)
        worker.finished.connect(lambda _path: (hide_busy(self.win), self._set_backdrop("custom")))
        worker.failed.connect(lambda message: (hide_busy(self.win), notify(
            "error", self.win, "Фон не поставился", message.split(": ", 1)[-1], 6000)))
        worker.start()

    # --- Переходы между барабаном, загрузкой и страницей игры ---
    def _set_view(self, view):
        self.stack.setCurrentWidget(view)
        full = view is self.game_page or (self.browser is not None and view is self.browser)
        # У страницы игры и браузера свой заголовок и своя подложка, поэтому они
        # занимают всю рабочую область, без отступов и полос по краям
        self.top_bar.setVisible(not full)
        self.backdrop.setVisible(not full)
        self.page_layout.setContentsMargins(*((0, 0, 0, 0) if full else self.MARGINS))
        self._place_music_buttons()

    def _on_page(self):
        """Открыта страница игры или браузер с её ссылкой — оттуда к загрузке обложек не уводим."""
        return self.stack.currentWidget() in (self.game_page, self.browser)

    def open_link(self, url):
        """Ссылка с карточки игры: в программе или во внешнем браузере — как выбрано, иначе спрашиваем."""
        if not self.browser or external_only(url):
            QDesktopServices.openUrl(QUrl(url))
            return
        choice = link_choice(self.win, url)
        if choice == "outside":
            QDesktopServices.openUrl(QUrl(url))
        elif choice == "inside":
            self.open_browser(url)

    def open_browser(self, url, back_text="К карточке", on_back=None):
        """Встроенный браузер. on_back — что сделать по кнопке возврата (по умолчанию — к карточке игры)."""
        self._browser_return = on_back
        self.browser.open(url, back_text)
        self._set_view(self.browser)

    def _leave_browser(self):
        callback, self._browser_return = self._browser_return, None
        if self.game_page.game:
            self._set_view(self.game_page)
        else:
            self.show_reel()
        if callback:
            callback()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.backdrop.setGeometry(self.rect())
        self.backdrop.lower()
        self._place_music_buttons()

    def _place_music_buttons(self):
        """Мини-плеер — в правом верхнем углу, на одной линии с заголовком «Во что сыграть дальше?»."""
        _, top, right, _ = self.MARGINS
        size = self.mini_player.sizeHint()
        y = top + (self.title.sizeHint().height() - size.height()) // 2
        self.mini_player.setGeometry(self.width() - right - size.width(), y, size.width(), size.height())
        self.mini_player.raise_()

    def show_loading(self):
        # Со страницы игры не уводим — обложки докачаются в фоне
        if self.reel.is_spinning() or self._on_page():
            return
        self._set_view(self.loading_view)

    def set_loading_note(self, text):
        """Строка над «Подготавливаем обложки» — например, итог импорта. Сама уходит через NOTE_MS. Пусто — убрать."""
        self.note_timer.stop()
        self.loading_note.setText(text)
        self.loading_note.setVisible(bool(text))
        if text:
            self.note_timer.start(self.NOTE_MS)

    def show_reel(self):
        self.set_loading_note("")
        if self.stack.currentWidget() is self.reel_view:
            return
        if self.current is None:
            self.reel.show_idle(self.win.roulette_games())
        self._set_view(self.reel_view)
        self.reel.play_intro()

    def back_to_reel(self):
        self.show_reel()

    def back_to_library(self):
        """С карточки — на вкладку «Игры Steam», к этой игре. Карточка остаётся открытой на «Рулетке»."""
        game = self.game_page.game
        self.game_page.stop_video()
        self.win.switchTo(self.win.library_page)
        if game:
            self.win.library_page.reveal(game)

    def open_game(self, game):
        """Страница игры — после прокрутки или из списка игр. Выпал порт или дисковая игра — её страница
        на её вкладке."""
        if self.reel.is_spinning():
            return
        if core.is_port(game):
            self.current = game
            self.reel.show_idle(self.win.roulette_games(), center=game)
            self.show_name(game["name"])
            page = self.win.page_for(game)
            self.win.switchTo(page)
            page.open_port(game)
            return
        self.current = game
        # При возврате к рулетке барабан стоит на этой игре
        self.reel.show_idle(self.win.roulette_games(), center=game)
        self.show_name(game["name"])
        self.game_page.show_game(game)
        self.game_page.set_origin(self.win.game_origin)
        self._set_view(self.game_page)
        if not core.find_cover(game["name"]):
            self.win.covers.enqueue([game], front=True)

    def spin_again(self):
        self.show_reel()
        self.spin()

    def on_cover_progress(self, done, total):
        self.progress_bar.setRange(0, max(total, 1))
        self.progress_bar.setValue(done)
        self.progress_label.setText(f"{done} из {total}")
        if done >= 10:
            self.backdrop.rebuild_if_empty()  # первые обложки уже есть — фон можно показать

    def on_covers_finished(self):
        self.backdrop.rebuild()  # в ленты попадут и только что скачанные обложки
        if self.stack.currentWidget() is self.loading_view:
            # Небольшая пауза, чтобы полоса успела дойти до конца
            QTimer.singleShot(400, self.show_reel)

    # --- Барабан ---
    def update_count(self):
        pool = self.win.roulette_pool()
        removed = self.win.roulette.has
        lists = self.win.pool_lists()
        counts = {key: sum(1 for g in games if not removed(g)) for key, games in lists.items()}
        sources = pool.split("+")
        filtered = self.win.filters_on()
        # Сколько убрано из рулетки, не пишем: убранные игры в неё не возвращаются, число ни к чему
        if pool.startswith("col:"):
            collection = self.win.collections.find(pool[4:])
            text = f"Крутим коллекцию «{collection['name']}»: {game_word(len(self.win.roulette_games()))}"
        elif sources == ["steam"] and filtered:
            text = f"Подходит под фильтры: {len(self.win.roulette_games())} из {counts['steam']}"
        elif sources == ["steam"]:
            text = f"Игр в рулетке: {counts['steam']}"
        else:
            text = "Крутим: " + " + ".join(f"{self.POOL_NAMES[s]} {counts[s]}" for s in sources)
        state = self.win.meta.state
        if state and state[0] < state[1]:
            text += f" · собираю жанры, годы и отзывы для фильтров: {state[0]} из {state[1]}"
        self.count_label.setText(text)
        self._update_filter_button(pool, filtered)
        # Выбор «что крутить» — из тех вариантов, для которых есть игры, и коллекции, в которых есть игры.
        # Кроме Steam ничего нет — не показываем
        available = self.win.pool_sources()
        everything = "+".join(available)
        keys, titles, stored = [], {}, {}
        for key, title in self.POOLS:
            sources = available if key == "all" else key.split("+")
            real = everything if key == "all" else key
            if key == "all" and len(available) < 2 or not set(sources) <= set(available) or real in keys:
                continue  # «Все игры» — только когда источников больше одного; пара, совпавшая со «всеми», не нужна
            keys.append(real)
            titles[real] = title
            if key == "all":
                stored[real] = "all"  # появятся новые списки — «Все игры» возьмут и их
        for collection in self.win.collections.collections:
            if self.win.collection_games(collection):
                key = f"col:{collection['id']}"
                keys.append(key)
                titles[key] = f"Коллекция «{collection['name']}»"
        labels = [titles[key] for key in keys]
        self._pool_titles, self._pool_stored = titles, stored
        if keys != self._pool_keys or labels != self._pool_labels:
            self._pool_keys, self._pool_labels = keys, labels
            self.pool_box.blockSignals(True)
            self.pool_box.clear()
            self.pool_box.addItems(labels)
            self.pool_box.blockSignals(False)
        self.pool_box.setVisible(len(keys) > 1)
        index = keys.index(pool) if pool in keys else 0
        if self.pool_box.currentIndex() != index:
            self.pool_box.blockSignals(True)
            self.pool_box.setCurrentIndex(index)
            self.pool_box.blockSignals(False)

    # --- Фильтры для игр Steam ---
    def _update_filter_button(self, pool, filtered):
        active = core.filters_active(self.win.roulette_filters())
        self.filter_button.setVisible(any(g.get("appid") for g in self.win.library.games))
        self.filter_button.setEnabled(pool == "steam")
        filters = self.win.roulette_filters()
        parts = sum(bool(x) for x in (filters.get("genres"), filters.get("year_from") or filters.get("year_to"),
                                       filters.get("reviews")))
        self.filter_button.setText(f"Фильтры · {parts}" if active else "Фильтры")
        if pool != "steam":
            self.filter_button.setToolTip("Фильтры по жанру, году и отзывам — только для игр Steam: выберите «Игры "
                                          "Steam» в списке рядом" + (". Сейчас они не действуют" if active else ""))
        else:
            self.filter_button.setToolTip("Крутить только игры нужных жанров, лет и с хорошими отзывами"
                                          if not filtered else "Фильтры включены — нажмите, чтобы изменить или сбросить")

    def edit_filters(self):
        if self.reel.is_spinning():
            return
        dialog = RouletteFilterDialog(self.win)
        core.log.info("Открыто окно «Фильтры рулетки»")
        accepted = dialog.exec()
        filters = dialog.filters()
        dialog.deleteLater()
        if not accepted or filters == self.win.roulette_filters():
            return
        self.win.settings["roulette_filters"] = filters
        core.save_settings(roulette_filters=filters)
        core.log.info("Фильтры рулетки: %s", self.filters_text(filters) or "выключены")
        self.current = None
        self.name_label.setText("")
        self.win.rouletteChanged.emit()
        if core.filters_active(filters) and not self.win.roulette_games():
            notify("warning", self.win, "Под фильтры ничего не подходит",
                   "Ослабьте фильтры или подождите, пока соберутся сведения об играх." if self.win.meta.running else
                   "Ослабьте фильтры: «Фильтры» рядом с кнопкой «Крутить».", 6000)

    @staticmethod
    def filters_text(filters):
        parts = []
        if filters.get("genres"):
            parts.append("жанры " + ", ".join(filters["genres"]))
        if filters.get("year_from") or filters.get("year_to"):
            parts.append(f"годы {filters.get('year_from') or '…'}–{filters.get('year_to') or '…'}")
        if filters.get("reviews"):
            parts.append(f"отзывы от {filters['reviews']} %")
        return "; ".join(parts)

    def _on_meta_changed(self):
        """Пришла порция жанров и оценок. С фильтрами под них могли подойти новые игры — тогда барабан пересобираем."""
        if self.win.filters_on():
            ids = [id(g) for g in self.win.roulette_games()]
            if ids != getattr(self, "_filtered_ids", None):
                self._filtered_ids = ids
                self.on_library_changed()
                return
        self.update_count()

    def update_buttons(self):
        self.spin_button.setEnabled(not self.reel.is_spinning())

    def show_name(self, text):
        self.name_label.setText(text)
        self.name_anim.stop()
        self.name_anim.setStartValue(0.0)
        self.name_anim.setEndValue(1.0)
        self.name_anim.start()

    def on_library_changed(self):
        self.update_count()
        if self.reel.is_spinning():
            return
        games = self.win.roulette_games()
        if self.current is not None and not any(g is self.current for g in games):
            self.current = None
            self.name_label.setText("")
            if self._on_page() and not core.is_port(self.game_page.game or {}):
                game = self.game_page.game
                if not game or not any(g is game for g in self.win.library.games):
                    self.show_reel()  # игру убрали из списка — её страница больше не нужна
        if self.current is None:
            self.reel.show_idle(games)
        self.update_buttons()

    def spin(self):
        games = self.win.roulette_games()
        if self.reel.is_spinning():
            return
        if not games:
            if self.win.filters_on():
                notify("warning", self.win, "Под фильтры ничего не подходит",
                       "Сведения об играх ещё собираются — подождите немного или ослабьте фильтры."
                       if self.win.meta.running else "Ослабьте фильтры: «Фильтры» рядом с кнопкой «Крутить».", 6000)
            elif self.win.roulette.removed and not self.win.roulette_pool().startswith("col:"):
                notify("warning", self.win, "Крутить нечего",
                       "Все игры убраны из рулетки. Их можно крутить в коллекциях: «Коллекции» → «Крутить эту "
                       "коллекцию», — или добавьте новые игры.", 7000)
            else:
                notify("warning", self.win, "Список пуст", "Добавьте игры на вкладке «Игры Steam».")
            return
        # Не выдаём ту же игру два раза подряд
        candidates = [g for g in games if g is not self.current] or games
        self.current = None
        self.name_label.setText("Крутим…")
        self.reel.spin(games, random.choice(candidates))
        self.update_buttons()

    def on_spin_finished(self, game):
        self.win.sounds.win()
        self.current = game
        self.show_name(game["name"])
        self.update_buttons()
        if not core.find_cover(game["name"]):
            self.win.covers.enqueue([game], front=True)
        QTimer.singleShot(self.OPEN_DELAY, lambda: self._open_after_spin(game))

    def _open_after_spin(self, game):
        # За время паузы могли закрутить заново или уйти с барабана
        if self.current is game and not self.reel.is_spinning() and self.stack.currentWidget() is self.reel_view:
            self.win.game_origin = None  # выпала на рулетке — «назад» к рулетке, а не в коллекцию
            self.open_game(game)

    SECTION_NAMES = {"steam": "«Игры Steam»", "port": "«Игры Native Port's»", "disc": "«Дисковые игры»",
                     "emu": "«Эмуляторы»", "xbox": "«Игры XBOX»"}

    def mark_completed(self, game):
        """Кубок у игры Steam: остаётся в списке и коллекциях, из общей рулетки уходит. Дата — сегодня или своя."""
        if not game or game.get("completed_at"):
            return
        when = ask_completed(self.win, game["name"],
                             "Останется в «Играх Steam» и в коллекциях — в коллекции её можно крутить, — но из общей "
                             "рулетки уйдёт, а вместо «Играть» будет «Пройдена». В Steam ничего не меняется.\n\n"
                             "Снова сыграть — «Вернуть в игру».")
        if when is None:
            return
        game["completed_at"] = when
        if not self.win.save_library():
            game.pop("completed_at", None)
            return
        core.log.info("«%s»: отмечена пройденной (Steam, %s)", game["name"], completed_text(game))
        self._steam_completed_changed(game)
        notify("success", self.win, "Игра пройдена 🏆", f"«{game['name']}». Поздравляю!", 5000)

    def unmark_completed(self, game):
        if not game or not game.get("completed_at"):
            return
        old = game.pop("completed_at")
        if not self.win.save_library():
            game["completed_at"] = old
            return
        core.log.info("«%s»: снова в игре (Steam)", game["name"])
        self._steam_completed_changed(game)
        notify("success", self.win, "Снова в игре", f"«{game['name']}» снова крутится в рулетке.", 4000)

    def _steam_completed_changed(self, game):
        if self.current is game and game.get("completed_at"):  # выпала на барабане — там больше не стоит
            self.current = None
            self.name_label.setText("")
        self.win.libraryChanged.emit()
        self.win.rouletteChanged.emit()  # пул рулетки и кнопки страницы игры
        if self.game_page.game is game:
            self.game_page.update_buttons()

    def remove_from_roulette(self, game):
        """«Убрать из рулетки»: игра больше не выпадает на барабане, но остаётся в своём разделе и в коллекциях.
        Вернуть её в рулетку нельзя — крутить можно в коллекции."""
        if not game or self.win.roulette.has(game):
            return
        name = game["name"]
        section = self.SECTION_NAMES[game_kind(game)]
        if not confirm(self.win, "Убрать из рулетки?",
                       f"«{name}» больше не будет выпадать в рулетке. Из раздела {section} игра никуда не денется: "
                       "её можно запускать, открывать её страницу и добавлять в коллекции, как раньше.\n\n"
                       "Вернуть игру в рулетку будет нельзя. Но если захотите снова её крутануть — добавьте её "
                       "в коллекцию и нажмите «Крутить эту коллекцию»: в коллекции крутятся все её игры, "
                       "и убранные из рулетки тоже.", "Убрать из рулетки"):
            return
        self.win.roulette.add(game)
        try:
            self.win.roulette.save()
        except OSError as e:
            self.win.roulette.undo(game)
            notify("error", self.win, "Не удалось сохранить список рулетки", str(e))
            return
        core.log.info("«%s» убрана из рулетки (%s), в разделе осталась", name, GAME_KIND_NAMES[game_kind(game)])
        if self.current is game:
            self.current = None
            self.name_label.setText("")
        self.win.rouletteChanged.emit()
        notify("success", self.win, "Убрано из рулетки",
               f"«{name}» осталась в разделе {section}. Крутить её можно в коллекции.", 6000)

    def mark_done(self):
        """До 2.4.5 «Пройдена» убирала игру из списка вместе с обложкой — теперь только из рулетки."""
        self.remove_from_roulette(self.current)

    def choose_cover(self):
        if self.current:
            self.win.library_page.choose_cover(self.current)


# Имена из других частей ui: их подставляет ui/__init__.py, когда загружены все части (части
# ссылаются друг на друга). Импорт ниже — только для подсказок редактора
if TYPE_CHECKING:
    from .common import confirm, hide_busy, notify, show_busy
    from .player import MiniPlayer
    from .reel import CoverReel
    from .game_page import GamePage
    from .browser import BrowserPage
    from .backdrops import FilmBackdrop
    from .port_widgets import ask_completed, completed_text, external_only, link_choice, plain_label
    from .collections_page import GAME_KIND_NAMES, game_kind, game_word
