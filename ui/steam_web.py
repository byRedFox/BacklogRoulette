"""Steam во встроенном браузере: покупки, семейная группа, иллюстрации карточек.

Часть пакета ui (раньше — один файл MySteamRandomApp.py)."""

from typing import TYPE_CHECKING
import json
import re
import time
from PySide6.QtCore import QObject, QTimer, QUrl, Signal
import core
import base64
from urllib.parse import quote as url_quote

from ._base import QWebEnginePage

# --- Страница «Музыка» ------------------------------------------------------
STEAM_LOGIN_URL = "https://store.steampowered.com/login/"
STEAM_SOUNDTRACKS_URL = "https://store.steampowered.com/soundtracks/"


class SteamOwnedApps(QObject):
    """Что куплено в Steam: магазин отдаёт это на странице dynamicstore/userdata, если вы вошли на сайт.

    Страницу открываем невидимой во встроенном браузере — вход в магазин хранится в его куках.
    finished(список appid) или finished(None), если вход не выполнен; failed(текст) — не удалось открыть.
    """

    finished = Signal(object)
    failed = Signal(str)

    URL = "https://store.steampowered.com/dynamicstore/userdata/"
    TIMEOUT_MS = 30000

    def __init__(self, parent):
        super().__init__(parent)
        self._done = False
        self.page = QWebEnginePage(web_profile(parent), self)
        self.page.loadFinished.connect(self._on_loaded)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(
            lambda: self._finish(error=f"магазин Steam не ответил за {self.TIMEOUT_MS // 1000} секунд"))

    def start(self):
        self.timer.start(self.TIMEOUT_MS)
        self.page.load(QUrl(f"{self.URL}?t={int(time.time())}"))  # без старой копии из кэша

    def _on_loaded(self, ok):
        if self._done:
            return
        if not ok:
            self._finish(error="не удалось открыть магазин Steam")
            return
        self.page.toPlainText(self._on_text)

    def _on_text(self, text):
        if self._done:
            return
        try:
            data = json.loads(text)
        except ValueError:
            self._finish(error="магазин Steam прислал не список покупок")
            return
        owned = [appid for appid in (data.get("rgOwnedApps") or []) if isinstance(appid, int)]
        self._finish(owned or None)  # без входа магазин присылает пустые списки

    def _finish(self, owned=None, error=None):
        if self._done:
            return
        self._done = True
        self.timer.stop()
        if error:
            self.failed.emit(error)
        else:
            self.finished.emit(owned)
        self.deleteLater()


class SteamWebToken(SteamOwnedApps):
    """Семейная группа Steam — так же, как её узнаёт страница «Семья» магазина.

    С декабря 2026 Steam не выдаёт сайту токен для api.steampowered.com: страница семьи спрашивает те же службы
    у самого магазина — store.steampowered.com/um/FamilyGroups/<метод>/ — в двоичном формате Steam (protobuf),
    а вход подтверждают куки встроенного браузера. Программа открывает эту страницу невидимой и изнутри неё
    задаёт два вопроса: в какой вы семейной группе и какие игры в её общей библиотеке. Куки программа не видит
    и не читает, ничего не нажимается и не меняется — только чтение. В лог — только числа и коды ответа.
    finished({"member": False}) — вы не в семейной группе; finished({"member": True, "apps": [...]}) — игры
    общей библиотеки; finished(None) — во встроенном браузере не выполнен вход; failed(текст) — не вышло.
    Имя класса прежнее — им пользуются окна импорта.
    """

    URL = "https://store.steampowered.com/account/familymanagement"
    TIMEOUT_MS = 30000
    # Запрос с открытой страницы: тот же сайт, его куки. Ответ двоичный — читаем его как байты (x-user-defined)
    # и отдаём программе в base64. Синхронный — чтобы ответ сразу вернулся программе
    FETCH_JS = r"""(function (path) {
        var r = {};
        try {
            var x = new XMLHttpRequest();
            x.open('GET', path, false);
            x.overrideMimeType('text/plain; charset=x-user-defined');
            x.send();
            r.status = x.status;
            r.eresult = x.getResponseHeader('X-eresult') || '';
            var t = x.responseText || '', parts = [];
            for (var i = 0; i < t.length; i += 8192) {
                var chunk = '';
                for (var j = i; j < Math.min(i + 8192, t.length); j++) {
                    chunk += String.fromCharCode(t.charCodeAt(j) & 0xff);
                }
                parts.push(chunk);
            }
            r.body = btoa(parts.join(''));
        } catch (e) {
            r.error = String(e).slice(0, 120);
        }
        return JSON.stringify(r);
    })(%s)"""

    def __init__(self, parent):
        super().__init__(parent)
        self.steam_id = str(core.load_settings().get("steam_id") or "")
        self.timer.timeout.disconnect()
        self.timer.timeout.connect(lambda: self._finish(
            error=f"страница «Семья» магазина Steam не ответила за {self.TIMEOUT_MS // 1000} секунд"))

    def start(self):
        if not re.fullmatch(r"\d{17}", self.steam_id):
            self._finish(error="программа не знает ваш SteamID")
            return
        self.timer.start(self.TIMEOUT_MS)
        self.page.load(QUrl(self.URL))

    def _on_loaded(self, ok):
        if self._done:
            return
        if "/login" in self.page.url().path():
            core.log.info("Семейная группа Steam: во встроенном браузере вход в магазин не выполнен")
            self._finish(None)
            return
        if not ok:
            self._finish(error="страница «Семья» магазина Steam не открылась")
            return
        self._ask("GetFamilyGroupForUser", core.family_group_request(self.steam_id), self._on_group)

    def _ask(self, method, request, callback):
        path = f"/um/FamilyGroups/{method}/?input_protobuf_encoded={url_quote(request, safe='')}"
        self.page.runJavaScript(self.FETCH_JS % json.dumps(path), callback)

    def _answer(self, answer, what):
        """Байты ответа Steam или None — тогда проверка уже закончена (вход не принят или ошибка)."""
        try:
            data = json.loads(answer) if isinstance(answer, str) else {}
        except ValueError:
            data = {}
        data = data if isinstance(data, dict) else {}
        if data.get("error"):
            self._finish(error=f"{what}: запрос не выполнился ({data['error']})")
            return None
        status, eresult = data.get("status"), str(data.get("eresult") or "")
        if status in (401, 403):
            core.log.info("Семейная группа Steam: магазин ответил %s — вход во встроенном браузере не принят", status)
            self._finish(None)
            return None
        if status != 200 or eresult not in ("", "1"):
            self._finish(error=f"{what}: ответ {status}, код Steam {eresult or '—'}")
            return None
        try:
            return base64.b64decode(data.get("body") or "")
        except ValueError:
            self._finish(error=f"{what}: ответ не прочитать")
            return None

    def _on_group(self, answer):
        if self._done:
            return
        body = self._answer(answer, "семейная группа")
        if body is None:
            return
        try:
            group = core.parse_family_group(body)
        except ValueError as e:
            self._finish(error=f"семейная группа: ответ Steam не разобрать ({e})")
            return
        if not group:
            core.log.info("Семейная группа Steam: вы не состоите в семейной группе")
            self._finish({"member": False})
            return
        self._ask("GetSharedLibraryApps", core.family_apps_request(group, self.steam_id), self._on_apps)

    def _on_apps(self, answer):
        if self._done:
            return
        body = self._answer(answer, "общая библиотека")
        if body is None:
            return
        try:
            apps = core.parse_family_apps(body)
        except ValueError as e:
            self._finish(error=f"общая библиотека: ответ Steam не разобрать ({e})")
            return
        core.log.info("Семейная группа Steam: общая библиотека получена через сайт магазина — приложений %d "
                      "(ответ %d КБ)", len(apps), len(body) // 1024)
        self._finish({"member": True, "apps": apps})


class SteamBadgeArtwork(SteamOwnedApps):
    """Иллюстрации карточек набора — со страницы значка игры. Steam рисует их на странице только тому, кто вошёл
    в Steam, поэтому страница открывается невидимой во встроенном браузере (вход хранится в его куках, программа
    их не читает). Со страницы берутся только адреса картинок; ничего не нажимается и не меняется.
    finished({имя карточки: адрес}) — пусто, если вход не выполнен; failed(текст) — страница не открылась."""

    TIMEOUT_MS = 30000

    def __init__(self, parent, steam_id, appid, foil):
        super().__init__(parent)
        self.appid = int(appid)
        self.url = core.STEAM_BADGE_URL.format(steam_id=steam_id, appid=self.appid) + ("?border=1" if foil else "")

    def start(self):
        self.timer.start(self.TIMEOUT_MS)
        self.page.load(QUrl(self.url))

    def _on_loaded(self, ok):
        if self._done:
            return
        if not ok:
            self._finish(error="страница значка в Steam не открылась")
            return
        if f"/gamecards/{self.appid}" not in self.page.url().toString():
            core.log.info("Страница значка игры %s во встроенном браузере увела на другую страницу", self.appid)
            self._finish({})
            return
        self.page.toHtml(self._on_text)

    def _on_text(self, text):
        if self._done:
            return
        cards, calls = core.parse_set_artwork(text, self.appid)
        core.log.info("Иллюстрации карточек игры %s со страницы значка во встроенном браузере: %d (вызовов: %d)",
                      self.appid, len(cards), calls)
        self._finish(cards)


# Имена из других частей ui: их подставляет ui/__init__.py, когда загружены все части (части
# ссылаются друг на друга). Импорт ниже — только для подсказок редактора
if TYPE_CHECKING:
    from .browser import web_profile
