"""Встроенный браузер.

Часть пакета ui (раньше — один файл MySteamRandomApp.py)."""

from typing import TYPE_CHECKING
import os
from urllib.parse import quote_plus
from PySide6.QtCore import QStandardPaths, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFontMetrics
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel, CheckBox, FluentIcon as FIF, LineEdit, MessageBoxBase, PrimaryPushButton, ProgressBar, PushButton,
    StrongBodyLabel, SubtitleLabel, TransparentPushButton, TransparentToolButton
)
import core

from ._base import QWebEnginePage, QWebEngineProfile, QWebEngineView, Timing

# --- Страница «Рулетка» -----------------------------------------------------
class LinkDialog(MessageBoxBase):
    """Куда открыть ссылку: во встроенном браузере программы или во внешнем."""

    def __init__(self, parent, url):
        super().__init__(parent)
        self.choice = None  # "inside" | "outside"
        self.viewLayout.addWidget(SubtitleLabel("Открыть ссылку", self))
        host = QUrl(url).host().removeprefix("www.") or url
        text = BodyLabel(f"Страница {host} может открыться прямо в программе — вернуться к карточке "
                         f"можно одной кнопкой. Или во внешнем браузере.", self)
        text.setWordWrap(True)
        self.viewLayout.addWidget(text)
        self.remember_box = CheckBox("Больше не спрашивать", self)
        self.remember_box.setToolTip("Поменять выбор можно в «Настройках» → «Встроенный браузер»")
        self.viewLayout.addSpacing(4)
        self.viewLayout.addWidget(self.remember_box)
        self.widget.setMinimumWidth(460)

        self.yesButton.setText("Открыть в программе")
        self.yesButton.clicked.disconnect()
        self.yesButton.clicked.connect(lambda: self._choose("inside"))
        outside = PushButton("Во внешнем браузере", self.buttonGroup)
        outside.clicked.connect(lambda: self._choose("outside"))
        self.buttonLayout.insertWidget(1, outside, 1, Qt.AlignVCenter)
        self.cancelButton.setText("Отмена")

    def _choose(self, choice):
        self.choice = choice
        self.accept()


class WebView(QWebEngineView if QWebEngineView else QWidget):
    """Ссылки «в новом окне» открываем здесь же — других окон у встроенного браузера нет."""

    def createWindow(self, kind):
        return self


if QWebEngineView:
    class StorePage(QWebEnginePage):
        """Страница встроенного браузера. Ссылки steam:// («Установить» в магазине) Qt сам отдаёт Windows прямо
        в потоке окна — пока Steam откликается, окно висит до 15–30 секунд. Поэтому такие ссылки перехватываем:
        программа сама передаёт их в Steam в фоне — и только безопасные команды (MainWindow.open_steam_link)."""

        steamLink = Signal(QUrl)

        def acceptNavigationRequest(self, url, nav_type, is_main_frame):
            if url.scheme().lower() == "steam":
                self.steamLink.emit(QUrl(url))
                return False
            return super().acceptNavigationRequest(url, nav_type, is_main_frame)


_web_profile = None


def web_profile(widget):
    """Общий профиль встроенного браузера: куки и кэш сайтов в cache/web.

    Через него же программа узнаёт, что куплено в Steam, — вход в магазин запоминается в куках.
    Профиль принадлежит главному окну и создаётся позже его вкладок. При выходе Qt удаляет детей по порядку,
    так что страницы исчезают раньше своего профиля — иначе Qt ругается в консоль.
    """
    global _web_profile
    if _web_profile is None:
        _web_profile = QWebEngineProfile("BacklogRoulette", widget.window())
        storage = os.path.join(core.CACHE_DIR, "web")
        _web_profile.setPersistentStoragePath(storage)
        _web_profile.setCachePath(os.path.join(storage, "cache"))
        # Вход в магазин Steam — «сессионная» кука; без этого он забывался бы при каждом закрытии программы
        _web_profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
        window = widget.window()
        _web_profile.downloadRequested.connect(lambda request: _save_web_image(window, request))
    return _web_profile


WEB_IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp")


def _save_web_image(window, request):
    """«Сохранить картинку» во встроенном браузере (правый щелчок по картинке). Сохраняются только картинки и только
    туда, куда вы сами укажете в окне «Сохранить как». Остальные скачивания встроенный браузер не принимает —
    файлы программ и архивы качайте в обычном браузере."""
    name = os.path.basename(request.downloadFileName() or "") or "картинка.jpg"
    mime = (request.mimeType() or "").lower()
    image = mime.startswith("image/") or os.path.splitext(name)[1].lower() in WEB_IMAGE_EXTENSIONS
    if not image or mime in ("image/svg+xml",):
        core.log.info("Встроенный браузер: скачивание «%s» (%s) не принято — сохраняются только картинки",
                      name, mime or "тип не указан")
        request.cancel()
        notify("info", window, "Скачать здесь можно только картинку",
               "Встроенный браузер сохраняет только картинки. Другие файлы откройте «Во внешнем браузере».", 7000)
        return
    if not os.path.splitext(name)[1]:
        name += {"image/png": ".png", "image/gif": ".gif", "image/webp": ".webp"}.get(mime, ".jpg")
    folder = QStandardPaths.writableLocation(QStandardPaths.PicturesLocation) or os.path.expanduser("~")
    path, _ = QFileDialog.getSaveFileName(window, "Сохранить картинку", os.path.join(folder, name),
                                          "Изображения (" + " ".join("*" + e for e in WEB_IMAGE_EXTENSIONS) + ")")
    if not path:
        request.cancel()
        return
    request.setDownloadDirectory(os.path.dirname(path))
    request.setDownloadFileName(os.path.basename(path))
    core.log.info("Встроенный браузер: сохраняю картинку «%s»", os.path.basename(path))

    def finished():
        if not request.isFinished():
            return
        if request.state() == request.DownloadState.DownloadCompleted:
            notify("success", window, "Картинка сохранена", path, 5000)
        else:
            notify("warning", window, "Картинка не сохранилась", request.interruptReasonString() or "", 6000)

    if hasattr(request, "isFinishedChanged"):
        request.isFinishedChanged.connect(finished)
    request.accept()


class BrowserPage(QWidget):
    """Встроенный браузер на всю рабочую область: третий экран после рулетки и карточки игры,
    а с standalone — отдельная вкладка «Браузер» со строкой адреса и поиска.

    Движок браузера создаётся при запуске программы (см. preload). Куки и кэш сайтов хранятся
    в cache/web — второй раз страницы открываются быстрее, согласие на куки не спрашивают заново.
    """

    backRequested = Signal()
    MUSIC_SPACE = 286  # справа поверх лежит мини-плеер
    HOME_URL = "https://store.steampowered.com/"

    def __init__(self, parent=None, standalone=False):
        super().__init__(parent)
        self.view = None
        self.standalone = standalone
        self._checkout_warned = False

        self.return_button = PrimaryPushButton("К карточке", self, FIF.RETURN)
        self.return_button.clicked.connect(self.backRequested)
        self.return_button.setVisible(not standalone)
        outside = TransparentPushButton("Во внешнем браузере", self, FIF.GLOBE)
        outside.clicked.connect(self.open_outside)
        self.back_button = TransparentToolButton(FIF.LEFT_ARROW, self)
        self.back_button.setToolTip("Назад")
        self.forward_button = TransparentToolButton(FIF.RIGHT_ARROW, self)
        self.forward_button.setToolTip("Вперёд")
        reload = TransparentToolButton(FIF.SYNC, self)
        reload.setToolTip("Обновить")
        home = TransparentToolButton(FIF.HOME, self)
        home.setToolTip("Магазин Steam")
        home.clicked.connect(lambda: self.open(self.HOME_URL))
        home.setVisible(standalone)
        self.title_label = StrongBodyLabel("", self)
        self.title_label.setMinimumWidth(80)
        # Строка адреса и поиска — только на вкладке «Браузер»: со страницы игры открываются её ссылки
        self.address = LineEdit(self)
        self.address.setClearButtonEnabled(True)
        self.address.setPlaceholderText("Адрес сайта или поиск в Google — и Enter")
        self.address.returnPressed.connect(self._go)
        self.address.setVisible(standalone)
        self.title_label.setVisible(not standalone)
        self.bar = ProgressBar(self)
        self.bar.setFixedHeight(3)
        self.bar.hide()

        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(20, 12, self.MUSIC_SPACE, 8)
        toolbar.setSpacing(6)
        toolbar.addWidget(self.return_button)
        if not standalone:  # у карточки — как раньше: возврат и внешний браузер слева
            toolbar.addWidget(outside)
            toolbar.addSpacing(8)
        toolbar.addWidget(self.back_button)
        toolbar.addWidget(self.forward_button)
        toolbar.addWidget(reload)
        toolbar.addWidget(home)
        toolbar.addSpacing(8)
        toolbar.addWidget(self.title_label, 1)
        toolbar.addWidget(self.address, 1)
        if standalone:  # на вкладке слева навигация, по центру адрес, справа внешний браузер
            toolbar.addSpacing(8)
            toolbar.addWidget(outside)

        self.page_box = QVBoxLayout(self)
        self.page_box.setContentsMargins(0, 0, 0, 0)
        self.page_box.setSpacing(0)
        self.page_box.addLayout(toolbar)
        self.page_box.addWidget(self.bar)
        self._reload = reload

    def preload(self, host):
        """Движок браузера — сразу при запуске: крошечный и невидимый, прямо в главном окне.

        Когда браузер впервые появляется в окне, Windows пересоздаёт окно под видео-ускорение — видно,
        как оно закрывается и открывается снова. Если это случилось ещё до показа окна, потом браузер
        открывается без мигания. При первой ссылке тот же движок переезжает на свою страницу.
        """
        self._ensure_view(host)
        self.view.setGeometry(0, 0, 1, 1)
        self.view.lower()  # под всеми страницами окна
        self.view.setUrl(QUrl("about:blank"))

    def _ensure_view(self, parent=None):
        if self.view:
            return
        self.view = WebView(parent or self)
        page = StorePage(web_profile(self), self.view)
        page.steamLink.connect(self._on_steam_link)
        self.view.setPage(page)
        self.view.titleChanged.connect(self._on_title)
        self.view.urlChanged.connect(self._update_nav)
        self.view.loadStarted.connect(lambda: (self.bar.setValue(0), self.bar.show()))
        self.view.loadProgress.connect(self.bar.setValue)
        self.view.loadFinished.connect(self._on_loaded)
        self.back_button.clicked.connect(self.view.back)
        self.forward_button.clicked.connect(self.view.forward)
        self._reload.clicked.connect(self.view.reload)

    def _on_steam_link(self, url):
        window = self.window()
        if hasattr(window, "open_steam_link"):
            window.open_steam_link(url)

    def open(self, url, back_text="К карточке"):
        self._ensure_view()
        if self.page_box.indexOf(self.view) < 0:  # заготовка с запуска или новый движок — ставим на страницу
            self.page_box.addWidget(self.view, 1)
            self.view.show()
        self.return_button.setText(back_text)
        self._timing = Timing(f"браузер, {QUrl(url).host() or url}")  # до конца загрузки страницы
        self.title_label.setText(QUrl(url).host())
        self.view.setUrl(QUrl(url))
        self._update_nav()

    def _on_loaded(self, ok):
        self.bar.hide()
        timing, self._timing = getattr(self, "_timing", None), None
        if timing:
            timing.done("страница загружена" if ok else "страница не открылась")

    def open_outside(self):
        if self.view:
            QDesktopServices.openUrl(self.view.url())

    def _on_title(self, title):
        fm = QFontMetrics(self.title_label.font())
        self.title_label.setText(fm.elidedText(title, Qt.ElideRight, max(80, self.title_label.width())))
        self.title_label.setToolTip(title)

    def _update_nav(self, *_):
        history = self.view.history() if self.view else None
        self.back_button.setEnabled(bool(history and history.canGoBack()))
        self.forward_button.setEnabled(bool(history and history.canGoForward()))
        url = self.view.url() if self.view else QUrl()
        if self.standalone and not self.address.hasFocus() and url.scheme() in ("http", "https"):
            self.address.setText(url.toString())
            self.address.setCursorPosition(0)
        self._warn_checkout(url)

    def _warn_checkout(self, url):
        """Дошли до оплаты в магазине Steam — советуем платить не во встроенном браузере.

        Встроенный браузер — часть программы, а программа с открытым кодом может оказаться чужой
        изменённой копией. Данные карты безопаснее вводить там, где программа их точно не видит.
        """
        if self._checkout_warned or not url.host().endswith("steampowered.com"):
            return
        if not url.path().startswith("/checkout"):
            return
        self._checkout_warned = True
        core.log.info("Встроенный браузер: открыта оплата в магазине Steam — советую клиент Steam или внешний браузер")
        notify("warning", self.window(), "Оплату лучше завершить вне программы",
               "Данные карты безопаснее вводить в клиенте Steam или в обычном браузере — нажмите "
               "«Во внешнем браузере». При оплате кошельком Steam данные карты не нужны.", 12000)

    def _go(self):
        """Адрес из строки: похож на сайт — открываем его, иначе ищем в Google."""
        text = self.address.text().strip()
        if not text:
            return
        if " " not in text and "." in text:
            url = QUrl.fromUserInput(text)
        else:
            url = QUrl(f"https://www.google.com/search?q={quote_plus(text)}")
        self.address.clearFocus()
        self.open(url.toString())

    def hideEvent(self, event):
        super().hideEvent(event)
        if self.view:
            # Ушли к карточке — видео и звук на странице не должны играть в фоне
            self.view.page().setAudioMuted(True)

    def showEvent(self, event):
        super().showEvent(event)
        if self.view:
            self.view.page().setAudioMuted(False)


class WebPage(QWidget):
    """Вкладка «Браузер»: встроенный браузер со строкой адреса, чтобы быстро что-то найти, не открывая
    карточку игры. Профиль браузера общий с карточкой: вход в магазин Steam один на оба.

    Свой движок создаётся при первом открытии вкладки — окно к этому времени уже работает через видеокарту
    (браузер карточки создан при запуске), поэтому мигания нет.
    """

    def __init__(self, window):
        super().__init__()
        self.setObjectName("webPage")
        self.win = window
        self.browser = BrowserPage(self, standalone=True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.browser)
        # Мини-плеер поверх, в правом верхнем углу — как на рулетке и в браузере карточки
        self.mini_player = MiniPlayer(window, self)
        self.mini_player.sizeChanged.connect(self._place_music_buttons)
        window.music.trackChanged.connect(lambda: QTimer.singleShot(0, self._place_music_buttons))

    def open(self, url):
        self.browser.open(url)

    def showEvent(self, event):
        super().showEvent(event)
        if not self.browser.view:
            self.browser.open(BrowserPage.HOME_URL)
        QTimer.singleShot(0, self._place_music_buttons)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_music_buttons()

    def _place_music_buttons(self):
        right = HomePage.MARGINS[2]
        size = self.mini_player.sizeHint()
        y = 12 + max(0, (self.browser.address.sizeHint().height() - size.height()) // 2)  # на линии строки адреса
        self.mini_player.setGeometry(self.width() - right - size.width(), y, size.width(), size.height())
        self.mini_player.raise_()


# Имена из других частей ui: их подставляет ui/__init__.py, когда загружены все части (части
# ссылаются друг на друга). Импорт ниже — только для подсказок редактора
if TYPE_CHECKING:
    from .common import notify
    from .player import MiniPlayer
    from .home import HomePage
