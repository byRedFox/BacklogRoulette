"""Вход через Steam (OpenID) и проверка ключей.

Часть пакета core (раньше — один файл core.py)."""

import hmac
import html
import http.cookiejar
import http.server
import re
import secrets
import time
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlsplit
import requests

from ._base import (
    REQUEST_TIMEOUT, STEAMGRIDDB_API_URL, STEAM_OWNED_GAMES_URL, fetch, log, mask_secrets
)

# --- Вход через Steam -------------------------------------------------------
# Вход идёт через официальный вход Steam (OpenID) в обычном браузере пользователя — не во встроенном:
# программа, внутри которой открыта страница входа, технически может прочитать всё, что туда вводят.
# Во внешнем браузере пароль, коды Steam Guard и сессия программе недоступны вовсе. Она получает
# только SteamID, а чтобы его нельзя было подделать, ответ перепроверяется прямым запросом к Steam.
STEAM_OPENID_URL = "https://steamcommunity.com/openid/login"
STEAM_OPENID_ID_RE = re.compile(r"https://steamcommunity\.com/openid/id/(\d{17})")
OPENID_NS = "http://specs.openid.net/auth/2.0"
OPENID_SELECT = "http://specs.openid.net/auth/2.0/identifier_select"
STEAM_API_KEY_PAGE = "https://steamcommunity.com/dev/apikey"
STEAM_PRIVACY_PAGE = "https://steamcommunity.com/my/edit/settings"
STEAM_PLAYER_SUMMARIES_URL = "https://api.steampowered.com/ISteamUser/GetPlayerSummaries/v2/"
STEAM_KEY_RE = re.compile(r"[0-9A-Fa-f]{32}")
LOGIN_TIMEOUT = 300  # секунд на вход в браузере


class SteamLoginError(Exception):
    pass


def short_steam_id(steam_id):
    """SteamID для логов: только последние цифры — логи пользователи присылают другим людям."""
    return f"…{str(steam_id)[-4:]}" if steam_id else "нет"


_LOGIN_PAGE = """<!doctype html><html lang="ru"><meta charset="utf-8"><title>Backlog Roulette</title>
<body style="font-family:Segoe UI,sans-serif;background:#202020;color:#fff;display:flex;align-items:center;
justify-content:center;height:100vh;margin:0"><div style="text-align:center;max-width:460px">
<h2>{title}</h2><p style="color:#ccc">{text}</p></div></body></html>"""


class SteamLogin:
    """Один вход через Steam. Создаётся в главном потоке, wait() ждёт ответа в фоновом.

    Steam возвращает пользователя на адрес программы на этом же ПК: маленький сервер слушает только
    127.0.0.1 (из сети к нему не подключиться) на случайном порту и принимает ответ, только если в нём
    случайная метка этого входа. Затем ответ проверяется у самого Steam (check_authentication).
    """

    def __init__(self):
        self.state = secrets.token_urlsafe(24)
        self.steam_id = None
        self.error = None
        login = self

        class Handler(http.server.BaseHTTPRequestHandler):
            timeout = 5  # браузер может открыть соединение заранее и молчать — не ждём его вечно

            def do_GET(self):
                login._on_request(self)

            def log_message(self, *args):
                pass  # адреса с ответом Steam в лог не пишем

        self.server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.server.timeout = 0.5
        self.return_to = f"http://127.0.0.1:{self.server.server_address[1]}/steam-login?state={self.state}"

    def url(self):
        params = {
            "openid.ns": OPENID_NS,
            "openid.mode": "checkid_setup",
            "openid.return_to": self.return_to,
            "openid.realm": f"http://127.0.0.1:{self.server.server_address[1]}/",
            "openid.identity": OPENID_SELECT,
            "openid.claimed_id": OPENID_SELECT,
        }
        return f"{STEAM_OPENID_URL}?{urlencode(params)}"

    def wait(self, cancelled):
        """SteamID после входа; None — окно закрыли. Не вошли за LOGIN_TIMEOUT или Steam не подтвердил — ошибка."""
        deadline = time.monotonic() + LOGIN_TIMEOUT
        try:
            while self.steam_id is None and self.error is None:
                if cancelled():
                    return None
                if time.monotonic() > deadline:
                    raise SteamLoginError("вход не завершён за 5 минут. Нажмите «Войти через Steam» ещё раз")
                self.server.handle_request()
        finally:
            self.server.server_close()
        if self.error:
            raise SteamLoginError(self.error)
        log.info("Вход через Steam: подтверждён, SteamID %s", short_steam_id(self.steam_id))
        return self.steam_id

    def _on_request(self, request):
        parts = urlsplit(request.path)
        query = {k: v[0] for k, v in parse_qs(parts.query, keep_blank_values=True).items()}
        if parts.path != "/steam-login" or not hmac.compare_digest(query.get("state", ""), self.state):
            self._reply(request, 404, "Страница не найдена", "")
            return
        if query.get("openid.mode") == "cancel":
            self.error = "вход отменён на странице Steam"
            self._reply(request, 200, "Вход отменён", "Вернитесь в Backlog Roulette.")
            return
        try:
            self.steam_id = verify_steam_login(query, self.return_to)
        except (SteamLoginError, requests.RequestException) as e:
            self.error = mask_secrets(e) if isinstance(e, SteamLoginError) else f"Steam не ответил: {mask_secrets(e)}"
            log.warning("Вход через Steam не подтверждён: %s", self.error)
            self._reply(request, 200, "Вход не удался", "Вернитесь в Backlog Roulette и попробуйте ещё раз.")
            return
        self._reply(request, 200, "Готово!", "Вход подтверждён. Эту вкладку можно закрыть и вернуться в Backlog Roulette.")

    @staticmethod
    def _reply(request, status, title, text):
        body = _LOGIN_PAGE.format(title=html.escape(title), text=html.escape(text)).encode("utf-8")
        request.send_response(status)
        request.send_header("Content-Type", "text/html; charset=utf-8")
        request.send_header("Content-Length", str(len(body)))
        request.send_header("Cache-Control", "no-store")
        request.end_headers()
        request.wfile.write(body)


def verify_steam_login(params, return_to):
    """SteamID из ответа Steam — только если ответ наш, пришёл от Steam и Steam его подтвердил."""
    if params.get("openid.ns") != OPENID_NS or params.get("openid.mode") != "id_res":
        raise SteamLoginError("Steam прислал непонятный ответ")
    if params.get("openid.op_endpoint") != STEAM_OPENID_URL or params.get("openid.return_to") != return_to:
        raise SteamLoginError("ответ пришёл не от Steam или не на этот вход")
    match = STEAM_OPENID_ID_RE.fullmatch(params.get("openid.claimed_id", ""))
    if not match or params.get("openid.identity") != params.get("openid.claimed_id"):
        raise SteamLoginError("в ответе Steam нет номера аккаунта")
    # Главная проверка: спрашиваем сам Steam, выдавал ли он этот ответ. Подделку он не подтвердит
    check = dict(params, **{"openid.mode": "check_authentication"})
    check.pop("state", None)
    response = requests.post(STEAM_OPENID_URL, data=check, timeout=REQUEST_TIMEOUT)
    response.raise_for_status()
    if "is_valid:true" not in response.text.splitlines():
        raise SteamLoginError("Steam не подтвердил вход")
    return match.group(1)


def check_steam_key(api_key, steam_id):
    """Проверка ключа одним запросом: {"name": имя в Steam, "games": сколько игр, "private": игры скрыты}."""
    if not STEAM_KEY_RE.fullmatch(api_key or ""):
        raise SteamLoginError("ключ — это 32 знака из цифр и букв A–F. Скопируйте его со страницы целиком")
    try:
        response = requests.get(STEAM_OWNED_GAMES_URL, timeout=REQUEST_TIMEOUT,
                                params={"key": api_key, "steamid": steam_id, "format": "json",
                                        "include_played_free_games": 1})  # считаем так же, как импорт
    except requests.RequestException as e:
        raise SteamLoginError(f"Steam не ответил: {mask_secrets(e)}") from None
    if response.status_code in (401, 403):
        raise SteamLoginError("Steam не принял ключ. Проверьте, что скопировали его целиком")
    if not response.ok:
        raise SteamLoginError(f"Steam ответил ошибкой {response.status_code}, попробуйте через минуту")
    data = (response.json() or {}).get("response") or {}
    name = ""
    try:
        players = fetch(STEAM_PLAYER_SUMMARIES_URL, params={"key": api_key, "steamids": steam_id}).json()
        name = ((players.get("response") or {}).get("players") or [{}])[0].get("personaname", "")
    except (requests.RequestException, ValueError, IndexError, AttributeError):
        pass  # имя только для красоты
    private = "game_count" not in data  # игры скрыты в приватности профиля — Steam присылает пустой ответ
    log.info("Ключ Steam Web API проверен: SteamID %s, игр %s", short_steam_id(steam_id),
             "скрыты" if private else data.get("game_count", 0))
    return {"name": name, "games": data.get("game_count", 0), "private": private}


STEAMGRIDDB_KEY_PAGE = "https://www.steamgriddb.com/profile/preferences/api"
STEAMGRIDDB_KEY_RE = re.compile(r"[0-9A-Za-z]{20,64}")


def check_griddb_key(api_key):
    """Проверка ключа SteamGridDB одним поиском. Ошибка — SteamLoginError с понятной причиной."""
    key = (api_key or "").strip()
    if not STEAMGRIDDB_KEY_RE.fullmatch(key):
        raise SteamLoginError("ключ SteamGridDB — строка из латинских букв и цифр без пробелов. "
                              "Скопируйте его со страницы целиком")
    try:
        response = requests.get(f"{STEAMGRIDDB_API_URL}/search/autocomplete/portal",
                                headers={"Authorization": f"Bearer {key}"}, timeout=REQUEST_TIMEOUT)
    except requests.RequestException as e:
        raise SteamLoginError(f"SteamGridDB не ответил: {mask_secrets(e)}") from None
    if response.status_code in (401, 403):
        raise SteamLoginError("SteamGridDB не принял ключ. Проверьте, что скопировали его целиком")
    if not response.ok:
        raise SteamLoginError(f"SteamGridDB ответил ошибкой {response.status_code}, попробуйте через минуту")
    log.info("Ключ SteamGridDB проверен")
    return key
