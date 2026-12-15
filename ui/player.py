"""Музыка: проигрыватель, звуки барабана, значки плеера, мини-плеер.

Часть пакета ui (раньше — один файл MySteamRandomApp.py)."""

import os
import random
import time
from PySide6.QtCore import (
    QAbstractAnimation, QEasingCurve, QObject, QPropertyAnimation, QRectF, QSize, QTimer, QUrl, QVariantAnimation,
    Signal
)
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtMultimedia import QAudioOutput, QMediaDevices, QMediaPlayer, QSoundEffect
from PySide6.QtWidgets import QWidget
from qfluentwidgets import (
    FluentIcon as FIF, Theme, TransparentToggleToolButton, TransparentToolButton, FluentIconBase, isDarkTheme
)
import core

# --- Музыка -----------------------------------------------------------------
class MusicPlayer(QObject):
    """Музыка программы с плавным появлением, затуханием и кроссфейдом между треками.

    Источник — встроенный трек, свой файл, своя папка или скачанный саундтрек Steam (это тоже папка).
    Треки папки идут по порядку, по кругу; можно повторять один трек. Один файл всегда играет по кругу.
    «Вперемешку» играет треки из многих альбомов сразу: из всей музыки, что знает программа
    (кроме встроенной темы), или только из скачанных саундтреков. Список треков для этого даёт вкладка
    «Саундтреки» — плеер получает его готовым.
    """

    trackChanged = Signal()
    stateChanged = Signal()  # музыку включили, выключили, поставили на паузу, продолжили или сменили «вперемешку»
    positionChanged = Signal(int)
    durationChanged = Signal(int)

    CROSSFADE_MS = 4000  # сколько секунд конца трека звучит вместе с началом следующего
    FADE_IN_MS = 1500  # появление музыки при запуске и ручном переключении
    PAUSE_FADE_MS = 400
    RESTART_MS = 3000  # «Предыдущий» после трёх секунд трека — к началу этого трека, раньше — к прошлому
    OUTPUTS_SETTLE_MS = 2000  # список звуковых устройств не менялся столько — можно переключаться
    BUILTIN_TITLE = "Soliloquy — Matthew Pablo"
    SHUFFLE_MODES = ("off", "all", "soundtracks")

    def __init__(self, custom_path="", shuffle_mode="off", repeat_one=False, parent=None):
        super().__init__(parent)
        self.default_path = core.find_resource(core.MUSIC_NAME)
        self.path = None
        self.source = ""  # папка или файл, который играет; пусто — встроенный трек или «вперемешку»
        self.is_custom = False
        self.mixed = False  # играет «вперемешку» из нескольких альбомов
        # Треки по порядку, их названия и альбомы ({"name", "image", "folder"}) — у каждого трека свой
        self.tracks, self.titles, self.track_albums = [], [], []
        self.order, self.index = [], 0  # порядок воспроизведения (номера треков) и место в нём
        self.shuffle_mode = shuffle_mode if shuffle_mode in self.SHUFFLE_MODES else "off"
        self.repeat_one = repeat_one
        self._errors_in_row = 0
        self.enabled = False
        self.paused = False  # пауза кнопкой плеера; в отличие от выключения в настройки не пишется
        self.ducked = False  # музыка притихла на время трейлера
        self.volume = 0.4
        self._crossfading = False  # следующий трек уже запущен поверх доигрывающего
        self._loaded_at = 0.0  # когда запущен текущий трек
        self._stopped_checks = 0
        self._stalled_checks = 0
        self._last_position = -1

        # Два проигрывателя, как деки у диджея: пока один доигрывает, второй уже начинает следующий трек
        self.decks = [self._make_deck(), self._make_deck()]
        self.current = 0

        # Звуковые устройства Windows поменялись (Steam при выходе убирает свои виртуальные колонки
        # Steam Streaming, отключили наушники и т. п.). Сам вывод звука Qt на новое устройство
        # не переходит и молчит, поэтому переводим его на устройство по умолчанию. Сигналы о смене списка
        # приходят пачками (Bluetooth-устройства подключаются и засыпают по нескольку раз) — ждём, пока стихнут
        self.devices = QMediaDevices(self)
        self._outputs_timer = QTimer(self)
        self._outputs_timer.setSingleShot(True)
        self._outputs_timer.setInterval(self.OUTPUTS_SETTLE_MS)
        self._outputs_timer.timeout.connect(self._on_outputs_settled)
        self.devices.audioOutputsChanged.connect(self._outputs_timer.start)
        self._output_id = QMediaDevices.defaultAudioOutput().id()

        # Страховка: если музыка остановилась, а сигнала о конце трека не было — включаем следующий;
        # если трек «играет», но время в нём не идёт — звук завис, пересоздаём вывод звука
        self.watchdog = QTimer(self)
        self.watchdog.timeout.connect(self._check_stopped)
        self.watchdog.start(3000)
        self.set_source(custom_path)

    def _make_deck(self):
        player = QMediaPlayer(self)
        deck = {"player": player}
        self._attach_audio(deck)
        player.mediaStatusChanged.connect(lambda status: self._on_status(deck, status))
        player.errorOccurred.connect(lambda error, message="": self._on_error(deck, error, message))
        player.positionChanged.connect(lambda position: self._on_position(deck, position))
        player.durationChanged.connect(lambda duration: deck is self.deck and self.durationChanged.emit(duration))
        return deck

    def _attach_audio(self, deck):
        """Новый вывод звука на устройстве Windows по умолчанию — громкость и затухание переносятся."""
        old = deck.get("audio")
        volume = old.volume() if old else 0.0
        if deck.get("fade"):
            deck["fade"].stop()
            deck["fade"].deleteLater()
        audio = QAudioOutput(QMediaDevices.defaultAudioOutput(), self)
        audio.setVolume(volume)
        deck["player"].setAudioOutput(audio)
        fade = QPropertyAnimation(audio, b"volume", self)
        fade.finished.connect(lambda: self._on_fade_finished(deck))
        deck["audio"], deck["fade"] = audio, fade
        if old:
            old.deleteLater()

    def _renew_output(self, reason, force=False):
        """Звук — на устройство Windows по умолчанию. Вывод звука не пересоздаётся, а переводится на другое
        устройство (QAudioOutput.setDevice): проигрыватель перестраивает звук в своём потоке, и окно не ждёт его.
        Пересоздание (setAudioOutput) ждёт поток звука — а он, если устройство как раз пропадает, может висеть
        в Windows: так окно и замирало. Пересоздаём только по force (звук завис на том же устройстве), и то
        сначала остановив проигрыватель."""
        device = QMediaDevices.defaultAudioOutput()
        core.log.info("Музыка: %s — переключаю звук на «%s»", reason, device.description())
        self._output_id = device.id()
        for deck in self.decks:
            player = deck["player"]
            state, position = player.playbackState(), player.position()
            if deck is not self.deck:
                deck["fade"].stop()
                player.stop()  # хвост кроссфейда не нужен
            same = deck["audio"].device().id() == device.id()
            if same and not force:
                continue
            playing = deck is self.deck and state == QMediaPlayer.PlayingState
            if same:
                player.stop()
                self._attach_audio(deck)
            else:
                if playing:
                    player.pause()
                deck["audio"].setDevice(device)
            if playing:
                # Плеер мог встать вместе со звуком: перезапускаем с того же места
                player.setPosition(position)
                player.play()
                if not self.ducked:
                    self._fade(deck, self.volume, self.PAUSE_FADE_MS)
        self._errors_in_row = 0
        self._stalled_checks = 0

    def _on_outputs_settled(self):
        """Список звуковых устройств поменялся и уже 2 секунды не меняется. Устройство по умолчанию то же
        и наше никуда не делось — ничего не трогаем: если звук всё же встанет, это заметит сторож."""
        default = QMediaDevices.defaultAudioOutput().id()
        present = {d.id() for d in QMediaDevices.audioOutputs()}
        lost = any(deck["audio"].device().id() not in present for deck in self.decks)
        if default == self._output_id and not lost:
            core.log.info("Музыка: список звуковых устройств поменялся, устройство то же — звук не трогаю")
            return
        self._renew_output("сменилось звуковое устройство Windows" if default != self._output_id
                           else "пропало звуковое устройство")

    @property
    def deck(self):
        return self.decks[self.current]

    @property
    def player(self):
        return self.deck["player"]

    @property
    def available(self):
        return self.path is not None

    @property
    def playing(self):
        return self.enabled and not self.paused and self.available

    @property
    def current_track(self):
        """Номер играющего трека в self.tracks (None — играть нечего)."""
        return self.order[self.index] if self.order else None

    @property
    def title(self):
        track = self.current_track
        return self.titles[track] if track is not None else ""

    @property
    def album(self):
        """Альбом играющего трека: {"name", "image", "folder"}."""
        track = self.current_track
        return self.track_albums[track] if track is not None else {}

    @property
    def folder(self):
        """Папка (или файл) альбома, из которого играет трек; пусто — встроенная тема."""
        return self.album.get("folder", "") if self.is_custom else ""

    @property
    def shuffled(self):
        return self.shuffle_mode != "off"

    def position(self):
        return self.player.position()

    def duration(self):
        return self.player.duration()

    @staticmethod
    def _source_tracks(path):
        if path and os.path.isdir(path):
            tracks = core.folder_tracks(path)
            if not tracks:
                core.log.warning("В папке с музыкой нет аудиофайлов: %s", path)
            return tracks
        return [path] if path and os.path.isfile(path) else []

    def set_source(self, path, start=None, album=None):
        """Папка, свой файл или (если пусто или файла уже нет) встроенный apptheme.mp3 — по порядку.

        start — с какого трека начать; album — {"name", "image"} для плеера.
        """
        tracks = self._source_tracks(path)
        self.is_custom = bool(tracks)
        self.mixed = False
        self.source = path if tracks else ""
        if tracks:
            titles = core.track_titles(tracks)
            album = dict(album or self._default_album(path), folder=path)
        else:
            tracks = [self.default_path] if self.default_path else []
            titles = [self.BUILTIN_TITLE] * len(tracks)
            album = {"name": "Встроенная тема", "image": core.find_resource(core.ICON_NAME), "folder": ""}
        self._load(tracks, titles, [album] * len(tracks), start)
        self._start(self.tracks[self.current_track] if self.tracks else None, crossfade=False)

    def play_mix(self, entries, start=None):
        """«Вперемешку» по многим альбомам. entries — [{"path", "title", "album"}, ...]; start — первый трек
        (по умолчанию случайный)."""
        self.is_custom, self.mixed, self.source = True, True, ""
        self._load([e["path"] for e in entries], [e["title"] for e in entries], [e["album"] for e in entries],
                   start)
        self._start(self.tracks[self.current_track], crossfade=False)

    def play(self, path, start=None, album=None, entries=None):
        """Включить альбом (с трека start). Если включено «вперемешку» и этот альбом в нём есть —
        начинаем с него, а дальше играет вся подборка вперемешку."""
        if self.shuffled and entries:
            tracks = [e["path"] for e in entries]
            if start not in tracks:
                own = [p for p in self._source_tracks(path) if p in tracks]
                start = random.choice(own) if own else None
            if start in tracks:
                self.play_mix(entries, start)
                return
        self.set_source(path, start, album)

    def set_shuffle_mode(self, mode, entries=None):
        """Сменить «вперемешку». Играющий трек не прерывается, если он есть в новой подборке."""
        self.shuffle_mode = mode
        current = self.path if self.is_custom else None
        if mode == "off":
            if self.mixed:  # возвращаемся к альбому играющего трека, по порядку
                album = self.album
                tracks = self._source_tracks(album.get("folder"))
                if current in tracks:
                    self.mixed, self.source = False, album["folder"]
                    self._load(tracks, core.track_titles(tracks), [album] * len(tracks), current)
                    self.trackChanged.emit()
            else:
                self._make_order(self.current_track)
        elif entries:
            tracks = [e["path"] for e in entries]
            if current in tracks:
                self.is_custom, self.mixed, self.source = True, True, ""
                self._load(tracks, [e["title"] for e in entries], [e["album"] for e in entries], current)
                self.trackChanged.emit()
            else:
                self.play_mix(entries)  # играла встроенная тема или альбом не из подборки
        else:
            self._make_order(self.current_track)  # подборка пуста — перемешиваем то, что играет
        self.player.setLoops(self._loops())
        self.stateChanged.emit()

    def release(self, folder):
        """Файлы папки сейчас удалят: играет трек из неё — переходим на встроенную тему, а проигрыватели
        отпускают файлы (открытый трек Windows удалить не даст). True — играло из этой папки."""
        root = os.path.normcase(os.path.normpath(folder)) + os.sep

        def inside(path):
            return bool(path) and os.path.normcase(os.path.normpath(path)).startswith(root)

        playing = inside(self.path)
        if playing:
            self.set_source("")
        for deck in self.decks:
            if deck is not self.deck:  # второй проигрыватель мог держать хвост прошлого трека
                deck["fade"].stop()
                deck["player"].stop()
                deck["player"].setSource(QUrl())
        return playing

    def update_mix(self, entries):
        """Список музыки поменялся (нашлись новые саундтреки) — обновляем подборку, не прерывая трек."""
        if self.mixed and entries:
            self.set_shuffle_mode(self.shuffle_mode, entries)

    def _load(self, tracks, titles, albums, start=None):
        self.tracks, self.titles, self.track_albums = list(tracks), list(titles), list(albums)
        self._errors_in_row = 0
        self._make_order(self.tracks.index(start) if start in self.tracks else None)

    def _default_album(self, path):
        if os.path.isdir(path):
            return {"name": os.path.basename(os.path.normpath(path)), "image": None}
        return {"name": "Свой трек", "image": None}

    def set_album(self, path, album):
        """Название и картинка альбома стали известны позже — саундтреки ищутся в фоне."""
        changed = False
        for i, old in enumerate(self.track_albums):
            if core.same_path(old.get("folder"), path) and (old.get("name"), old.get("image")) != (
                    album.get("name"), album.get("image")):
                self.track_albums[i] = dict(album, folder=old["folder"])
                changed = True
        if changed:
            self.trackChanged.emit()

    def _make_order(self, first=None):
        """Порядок треков: по номерам или вперемешку. first — какой трек встанет текущим."""
        self.order = list(range(len(self.tracks)))
        if self.shuffled:
            random.shuffle(self.order)
            if first is not None:
                self.order.remove(first)
                self.order.insert(0, first)
            self.index = 0  # без first подборка начинается со случайного трека
        else:
            self.index = first or 0

    def _loops(self):
        return -1 if len(self.tracks) < 2 or self.repeat_one else 1  # -1 = QMediaPlayer.Loops.Infinite

    def next_track(self, crossfade=False):
        if len(self.tracks) < 2:
            return
        self.index += 1
        if self.index >= len(self.order):  # круг пройден
            if self.shuffled:  # перемешиваем заново, но не начинаем с только что сыгравшего трека
                last = self.order[-1]
                random.shuffle(self.order)
                if self.order[0] == last:
                    self.order[0], self.order[-1] = self.order[-1], self.order[0]
            self.index = 0
        self._start(self.tracks[self.current_track], crossfade)

    def prev_track(self):
        if not self.tracks:
            return
        if len(self.tracks) < 2 or self.player.position() > self.RESTART_MS:
            self.seek(0)
            return
        self.index = (self.index - 1) % len(self.order)
        self._start(self.tracks[self.current_track], crossfade=False)

    def set_repeat_one(self, repeat_one):
        self.repeat_one = repeat_one
        self.player.setLoops(self._loops())
        self.stateChanged.emit()  # кнопки повтора во всех плеерах

    def seek(self, position):
        self.player.setPosition(max(0, int(position)))

    def set_paused(self, paused):
        if paused == self.paused:
            return
        self.paused = paused
        if self.enabled and self.available and not self.ducked:
            if paused:
                self._fade(self.deck, 0.0, self.PAUSE_FADE_MS)  # по окончании затухания встанет на паузу
            else:
                self.player.play()
                self._fade(self.deck, self.volume, self.PAUSE_FADE_MS)
        self.stateChanged.emit()

    def _start(self, path, crossfade):
        """Запускает трек на свободном проигрывателе. При кроссфейде старый плавно затихает параллельно."""
        old = self.deck
        if crossfade and self.enabled:
            self._fade(old, 0.0, self.CROSSFADE_MS)  # по окончании затухания он остановится сам
        else:
            old["fade"].stop()
            old["player"].stop()
        other = self.decks[1 - self.current]
        if other is not old:  # второй проигрыватель мог ещё доигрывать прошлый кроссфейд
            other["fade"].stop()
            other["player"].stop()

        self.current = 1 - self.current
        new = self.deck
        self.path = path
        self.paused = False  # выбранный трек играет, даже если до этого стояла пауза
        self._crossfading = False
        self._loaded_at = time.monotonic()
        self._stopped_checks = 0
        # Один трек (или «повтор трека») играет по кругу, папка — по очереди
        new["player"].setLoops(self._loops())
        new["player"].setSource(QUrl.fromLocalFile(path) if path else QUrl())
        if path:
            core.log.info("Музыка%s: %s", " (кроссфейд)" if crossfade else "", path)
        if self.enabled and path:
            new["audio"].setVolume(0.0)
            new["player"].play()
            self._fade(new, self.volume, self.CROSSFADE_MS if crossfade else self.FADE_IN_MS)
        self.trackChanged.emit()
        self.stateChanged.emit()

    def _on_position(self, deck, position):
        if deck is not self.deck:
            return
        self.positionChanged.emit(position)
        # За 4 секунды до конца запускаем следующий трек поверх текущего
        if (len(self.tracks) < 2 or self.repeat_one or not self.playing or self._crossfading or self.ducked):
            return
        duration = deck["player"].duration()
        if duration > self.CROSSFADE_MS * 3 and duration - position < self.CROSSFADE_MS:
            self._crossfading = True
            self._errors_in_row = 0
            self.next_track(crossfade=True)

    def _on_status(self, deck, status):
        if deck is self.deck and status == QMediaPlayer.BufferedMedia:
            self._errors_in_row = 0  # трек открылся — значит, звук и файл в порядке
        # Короткий трек (или неточная длина mp3) закончился раньше кроссфейда — просто включаем следующий
        if deck is self.deck and status == QMediaPlayer.EndOfMedia and len(self.tracks) > 1:
            self._errors_in_row = 0
            self.next_track()

    def _check_stopped(self):
        if not self.playing or self.ducked or time.monotonic() - self._loaded_at < 10:
            self._stopped_checks = self._stalled_checks = 0
            self._last_position = -1
            return
        state = self.player.playbackState()
        # Трек «играет», а время стоит три проверки подряд (9 секунд) — звук завис
        position = self.player.position()
        stalled = state == QMediaPlayer.PlayingState and position == self._last_position
        self._last_position = position
        self._stalled_checks = self._stalled_checks + 1 if stalled else 0
        if self._stalled_checks >= 3:
            self._renew_output("трек играет, но время в нём стоит", force=True)
            return
        # Срабатывает, только если текущий трек стоит две проверки подряд и прошло больше 10 секунд с его старта
        if len(self.tracks) < 2:
            self._stopped_checks = 0
            return
        stopped = state == QMediaPlayer.StoppedState
        self._stopped_checks = self._stopped_checks + 1 if stopped else 0
        if self._stopped_checks >= 2:
            core.log.info("Музыка остановилась без сигнала о конце трека — включаю следующий")
            self.next_track()

    def _on_error(self, deck, error, message=""):
        if deck is not self.deck:
            return
        core.log.warning("Не удалось воспроизвести %s: %s", self.path, message or error)
        if error == QMediaPlayer.ResourceError and os.path.exists(self.path or "") and not self._errors_in_row:
            # Файл на месте, а открыть не вышло — обычно это отвалился вывод звука, а не битый трек.
            # Пересоздаём вывод и пробуем этот же трек ещё раз (один раз, чтобы не крутиться по кругу).
            self._renew_output("ошибка вывода звука", force=True)
            self._errors_in_row = 1
            path = self.path
            QTimer.singleShot(0, lambda: self._start(path, crossfade=False))
            return
        # Битый файл в папке пропускаем, но не крутимся бесконечно, если битые все
        self._errors_in_row += 1
        if len(self.tracks) > 1 and self._errors_in_row < len(self.tracks):
            QTimer.singleShot(0, self.next_track)

    def set_volume(self, percent):
        self.volume = percent / 100
        if not self.playing or self.ducked:
            return
        fade = self.deck["fade"]
        if fade.state() == QAbstractAnimation.Running:
            fade.setEndValue(self.volume)
        else:
            self.deck["audio"].setVolume(self.volume)

    def set_enabled(self, enabled):
        self.enabled = enabled
        self.paused = False
        if self.available:
            # Доигрывающий хвост прошлого трека при выключении/включении сразу останавливаем
            other = self.decks[1 - self.current]
            other["fade"].stop()
            other["player"].stop()
            if enabled:
                if self.player.playbackState() != QMediaPlayer.PlayingState:
                    self.deck["audio"].setVolume(0.0)
                    self.player.play()
                self._fade(self.deck, self.volume, self.FADE_IN_MS)
            else:
                self._fade(self.deck, 0.0, 600)
        self.stateChanged.emit()

    def set_ducked(self, ducked):
        """На время трейлера музыка плавно затихает и встаёт на паузу, потом так же плавно возвращается."""
        if ducked == self.ducked:
            return
        self.ducked = ducked
        if not self.playing:
            return
        if ducked:
            self._fade(self.deck, 0.0, 600)
        else:
            if self.player.playbackState() != QMediaPlayer.PlayingState:
                self.player.play()
            self._fade(self.deck, self.volume, self.FADE_IN_MS)

    def _fade(self, deck, value, duration):
        fade = deck["fade"]
        fade.stop()
        fade.setDuration(duration)
        fade.setStartValue(deck["audio"].volume())
        fade.setEndValue(float(value))
        fade.start()

    def _on_fade_finished(self, deck):
        if deck is not self.deck:
            deck["player"].stop()  # прошлый трек затих после кроссфейда
        elif not self.playing or self.ducked:
            deck["player"].pause()


class ReelSounds(QObject):
    """Щелчки барабана и звук остановки. Звуки синтезируются в core.generate_sounds()."""

    TICK_POOL = 6  # щелчки идут чаще, чем длится один звук, поэтому играем по кругу из нескольких
    VOLUME = 0.5

    def __init__(self, enabled=True, parent=None):
        super().__init__(parent)
        self.enabled = enabled
        self._ticks, self._win, self._next = [], None, 0
        try:
            paths = core.generate_sounds()
        except OSError:
            return  # без звуков программа работает как обычно
        for _ in range(self.TICK_POOL):
            self._ticks.append(self._effect(paths["tick"], self.VOLUME * 0.6))
        self._win = self._effect(paths["win"], self.VOLUME)

    def _effect(self, path, volume):
        effect = QSoundEffect(self)
        effect.setSource(QUrl.fromLocalFile(path))
        effect.setVolume(volume)
        return effect

    def tick(self):
        if self.enabled and self._ticks:
            self._ticks[self._next].play()
            self._next = (self._next + 1) % len(self._ticks)

    def win(self):
        if self.enabled and self._win:
            self._win.play()


def fluent_icon(name, fallback):
    """Значок Fluent по имени: в старых версиях PySide6-Fluent-Widgets части значков нет."""
    return getattr(FIF, name, fallback)


class MediaIcon(FluentIconBase):
    """Значки плеера, которых нет среди Fluent: предыдущий и следующий трек, «вперемешку».

    Рисуются как обычные значки Fluent: чёрные в светлой теме, белые в тёмной и на нажатой кнопке.
    SVG-файлы пишутся в cache/icons при первом показе.
    """

    SHAPES = {
        "prev": '<rect x="3" y="3.5" width="1.6" height="9" rx="0.8"/>'
                '<path d="M12.4 3.9v8.2c0 .6-.6.9-1.1.6L5.6 8.6a.7.7 0 0 1 0-1.2l5.7-4.1c.5-.3 1.1 0 1.1.6z"/>',
        "next": '<rect x="11.4" y="3.5" width="1.6" height="9" rx="0.8"/>'
                '<path d="M3.6 3.9v8.2c0 .6.6.9 1.1.6l5.7-4.1a.7.7 0 0 0 0-1.2L4.7 3.3c-.5-.3-1.1 0-1.1.6z"/>',
        "shuffle": '<g fill="none" stroke="{color}" stroke-width="1.3" stroke-linecap="round" '
                   'stroke-linejoin="round">'
                   '<path d="M1.8 4.5h2.1c1.3 0 2.1.6 2.8 1.7l2.6 3.6c.7 1.1 1.5 1.7 2.8 1.7h1.9"/>'
                   '<path d="M1.8 11.5h2.1c1.3 0 2.1-.6 2.8-1.7"/><path d="M9.3 6.2c.7-1.1 1.5-1.7 2.8-1.7h1.9"/>'
                   '<path d="M12.4 2.8 14.1 4.5l-1.7 1.7"/><path d="M12.4 9.8 14.1 11.5l-1.7 1.7"/></g>',
        "repeat": '<g fill="none" stroke="{color}" stroke-width="1.3" stroke-linecap="round" '
                  'stroke-linejoin="round">'
                  '<path d="M2.6 8V6.6a2 2 0 0 1 2-2h8.6"/><path d="M11.4 2.8 13.2 4.6l-1.8 1.8"/>'
                  '<path d="M13.4 8v1.4a2 2 0 0 1-2 2H2.8"/><path d="M4.6 13.2 2.8 11.4l1.8-1.8"/></g>',
    }
    # «Только саундтреки» — те же стрелки и диск пластинки снизу
    SHAPES["shuffle_ost"] = SHAPES["shuffle"] + '<circle cx="8" cy="14.2" r="1.5"/>'
    # «Повтор трека» — та же петля с единицей внутри
    SHAPES["repeat_one"] = SHAPES["repeat"] + ('<path d="M7.2 7.1 8.3 6.4v3.4" fill="none" stroke="{color}" '
                                               'stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"/>')

    def __init__(self, name):
        self.name = name

    def path(self, theme=Theme.AUTO):
        dark = isDarkTheme() if theme == Theme.AUTO else theme == Theme.DARK
        color = "#ffffff" if dark else "#000000"
        path = os.path.join(core.CACHE_DIR, "icons", f"{self.name}_{'white' if dark else 'black'}.svg")
        if not os.path.exists(path):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(f'<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 16 16" '
                        f'fill="{color}">{self.SHAPES[self.name].format(color=color)}</svg>')
        return path


PREV_ICON = MediaIcon("prev")
NEXT_ICON = MediaIcon("next")
SHUFFLE_TIPS = {"off": "Вперемешку: выключено — альбом играет по порядку",
                "all": "Вперемешку: вся музыка — саундтреки и своя музыка из «Настроек»",
                "soundtracks": "Вперемешку: только скачанные саундтреки"}


def shuffle_tooltip(mode):
    return SHUFFLE_TIPS[mode] + "\nНажмите, чтобы переключить: выкл → вся музыка → только саундтреки"


def make_shuffle_button(win, parent):
    """Кнопка «вперемешку»: по кругу выключено → вся музыка → только саундтреки."""
    button = TransparentToggleToolButton(MediaIcon("shuffle"), parent)
    button.clicked.connect(win.cycle_shuffle)
    return button


def refresh_shuffle_button(button, mode):
    button.setChecked(mode != "off")
    button.setIcon(MediaIcon("shuffle_ost" if mode == "soundtracks" else "shuffle"))
    button.setToolTip(shuffle_tooltip(mode))


def make_repeat_button(win, parent):
    """Кнопка «повтор трека»: включена — один трек по кругу, выключена — альбом по кругу."""
    button = TransparentToggleToolButton(MediaIcon("repeat"), parent)
    button.clicked.connect(win.toggle_repeat)
    return button


def refresh_repeat_button(button, repeat_one):
    button.setChecked(repeat_one)
    button.setIcon(MediaIcon("repeat_one" if repeat_one else "repeat"))
    button.setToolTip("Повтор трека: включён — играет один трек по кругу" if repeat_one
                      else "Повтор трека: выключен — альбом играет по кругу")


class MiniPlayer(QWidget):
    """Маленький плеер в правом верхнем углу рулетки, страницы игры и браузера.

    Обычно это одна нота в кружке. Навели мышь — кружок раскрывается влево в пульт: выключить звук,
    предыдущий трек, пауза, следующий трек, вперемешку, повтор трека. Увели — через мгновение сворачивается.
    Нота — перейти на вкладку «Саундтреки» к тому, что играет. Название трека — в подсказках.
    """

    sizeChanged = Signal()  # раскрылся или свернулся — хозяин ставит его на место у правого края
    COLLAPSE_MS = 700
    ANIM_MS = 260
    PAD, GAP = 3, 2

    def __init__(self, win, parent):
        super().__init__(parent)
        self.win = win
        self.reveal = 0.0  # 0 — одна нота, 1 — весь пульт
        self.music_button = TransparentToolButton(FIF.MUSIC, self)
        self.music_button.clicked.connect(win.show_playing_music)
        self.mute_button = TransparentToolButton(FIF.VOLUME, self)
        self.mute_button.clicked.connect(win.toggle_music)
        self.prev_button = TransparentToolButton(PREV_ICON, self)
        self.prev_button.clicked.connect(win.music.prev_track)
        self.play_button = TransparentToolButton(FIF.PAUSE, self)
        self.play_button.clicked.connect(win.play_pause)
        self.next_button = TransparentToolButton(NEXT_ICON, self)
        self.next_button.clicked.connect(lambda: win.music.next_track())
        self.shuffle_button = make_shuffle_button(win, self)
        self.repeat_button = make_repeat_button(win, self)
        # Слева направо; нота — справа: пульт выезжает из-под неё влево, и она остаётся под мышью
        self.controls = (self.mute_button, self.prev_button, self.play_button, self.next_button,
                         self.shuffle_button, self.repeat_button)
        self.collapse_timer = QTimer(self)
        self.collapse_timer.setSingleShot(True)
        self.collapse_timer.setInterval(self.COLLAPSE_MS)
        self.collapse_timer.timeout.connect(self._collapse)
        self.anim = QVariantAnimation(self)
        self.anim.setDuration(self.ANIM_MS)
        self.anim.setEasingCurve(QEasingCurve.OutCubic)
        self.anim.valueChanged.connect(self._set_reveal)

        win.music.trackChanged.connect(self.refresh)
        win.music.stateChanged.connect(self.refresh)
        self.refresh()

    def refresh(self):
        music = self.win.music
        track = f"«{music.title}»" + (f" — {music.album['name']}" if music.album.get("name") else "")
        self.music_button.setToolTip(f"К «Саундтрекам»: {track}" if music.title else "К «Саундтрекам»")
        self.mute_button.setIcon(FIF.VOLUME if music.enabled else FIF.MUTE)
        self.mute_button.setToolTip("Выключить музыку" if music.enabled else "Включить музыку")
        self.play_button.setIcon(FIF.PAUSE if music.playing else FIF.PLAY)
        self.play_button.setToolTip(("Пауза: " if music.playing else "Слушать: ") + track)
        # Один трек (встроенная тема, свой файл) и так играет по кругу — листать и повторять нечего,
        # но кнопки остаются на месте, просто неактивны: пульт не «прыгает» и понятно, что они есть
        several = len(music.tracks) > 1
        for button in (self.prev_button, self.next_button, self.repeat_button):
            button.setEnabled(several)
        self.prev_button.setToolTip("Предыдущий трек" if several else "Играет один трек — он идёт по кругу")
        self.next_button.setToolTip(f"Следующий трек (сейчас {track})" if several
                                    else "Играет один трек — он идёт по кругу")
        refresh_shuffle_button(self.shuffle_button, music.shuffle_mode)
        refresh_repeat_button(self.repeat_button, music.repeat_one)
        self._set_reveal(self.reveal)

    def sizeHint(self):
        note = self.music_button.sizeHint()
        controls = sum(b.sizeHint().width() + self.GAP for b in self.controls)
        return QSize(round(2 * self.PAD + note.width() + controls * self.reveal), 2 * self.PAD + note.height())

    def _set_reveal(self, value):
        self.reveal = float(value)
        self.resize(self.sizeHint())
        self._arrange()
        self.update()
        self.sizeChanged.emit()  # хозяин ставит плеер у правого края — растёт он влево

    def _arrange(self):
        """Кнопки — от правого края: нота на месте, остальные выезжают слева из-за края «таблетки»."""
        x = self.width() - self.PAD
        for button in (self.music_button,) + self.controls[::-1]:
            size = button.sizeHint()
            x -= size.width()
            button.setGeometry(x, self.PAD, size.width(), size.height())
            x -= self.GAP
        for button in self.controls:
            button.setVisible(self.reveal > 0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange()

    def _animate(self, target):
        if self.reveal == target and self.anim.state() != QAbstractAnimation.Running:
            return
        self.anim.stop()
        self.anim.setStartValue(self.reveal)
        self.anim.setEndValue(float(target))
        self.anim.start()

    def enterEvent(self, event):
        self.collapse_timer.stop()
        if self.anim.endValue() != 1.0 or self.reveal < 1.0:
            self._animate(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.collapse_timer.start()
        super().leaveEvent(event)

    def _collapse(self):
        if self.underMouse():
            return
        self._animate(0.0)

    def paintEvent(self, event):
        # Кружок (свёрнут) или «таблетка» (раскрыт) под кнопками — как значок живого фона в шапке игры
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        dark = isDarkTheme()
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(QPen(QColor(255, 255, 255, 40) if dark else QColor(0, 0, 0, 30), 1))
        painter.setBrush(QColor(32, 32, 36, 200) if dark else QColor(255, 255, 255, 215))
        radius = rect.height() / 2
        painter.drawRoundedRect(rect, radius, radius)
