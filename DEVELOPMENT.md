# Backlog Roulette — как идёт разработка

Файл для продолжения работы в новом чате: что за проект, как мы работаем, какие правила нельзя нарушать, что уже
сделано и на чём остановились. Пользователям — `README.md`, порядок выпуска — `RELEASING.md`.

**Обновлено:** 04.12.2026, выпуск 2.8.0.

## Проект

- **Backlog Roulette** — «во что сыграть дальше»: рулетка с обложками по библиотеке Steam, портам, дисковым играм,
  эмуляторам и играм Xbox, со страницами игр, заметками, снимками экрана, музыкой и встроенным браузером.
- Автор — Sergey Tsepa ([byRedFox](https://github.com/byRedFox)), лицензия GNU GPL v3.
- Репозиторий: https://github.com/byRedFox/BacklogRoulette
  - ветка `master` — ПК-версия (Python, PySide6 + PySide6-Fluent-Widgets). **exe собирается только из `master`**;
  - ветка `android` — Android-версия (Kotlin, Jetpack Compose).
- Папка проекта на ПК: `D:\Projects\BacklogRoulette` (venv — `.venv`). До 2.0.6 программа называлась My Steam Random.

## Как мы работаем

- Общение — на русском.
- Ассистент правит файлы у себя и отдаёт их целиком. Пользователь копирует их в `D:\Projects\BacklogRoulette`,
  запускает, присылает журнал (`logs\app.log`) и коммитит сам. Ассистент код не запускает — поэтому всё новое
  проверяется у пользователя, а в журнал пишутся подробности для разбора.
- Каждый ответ с изменениями заканчивается тремя частями: **что скопировать**, **что проверить**, **команды git**
  для PowerShell 7 (можно в терминале VS Code), начиная с
  ```powershell
  cd D:\Projects\BacklogRoulette
  .\.venv\Scripts\Activate.ps1
  ```
- В `git add` перечисляются конкретные файлы, перед этим — `git status`.
- Ветки: `git push origin master`, затем `git checkout android`, `git merge master --no-edit`,
  `git push origin android`, `git checkout master`. Слияние — **только `master` → `android`**.
- Релизы — через GitHub CLI (`gh`), по шагам из `RELEASING.md`. Тег и релиз — только после проверки собранного exe.
- Предупреждения `LF will be replaced by CRLF` безобидны. Если файл «изменён», но
  `git diff --ignore-cr-at-eol --stat -- <файл>` пуст — поменялись только окончания строк: `git restore <файл>`.

## Правила безопасности (обязательны всегда)

- «Чем безопаснее, тем лучше»; всё важное — либо с разрешения пользователя, либо с высокой степенью безопасности.
- В git никогда не попадают: `api_key.txt`, `settings.json`, `covers/`, `games.json`, `cache/`, `logs/`, `ports.json`,
  `discs.json`, `emulators.json`, `xbox.json`, `collections.json`, `roulette.json`, `steam_meta.json`, `notes/`,
  `screenshots/`.
- `git push --force` — никогда.
- Логин и пароль Steam программа (и ассистент) не спрашивает и не принимает. Вход — только на сайте Steam.
- Ключи — в `settings.json`, зашифрованы DPAPI. В журнале ключи и токены — `***`, SteamID — последние 4 цифры.
- Запуск игр: только выбранный пользователем файл, без командной строки (shell), со сверкой SHA-256.
- Программа не меняет настройки Windows (и Game Bar, и геймпада).
- Ключ подписи Android — только в GitHub Secrets.
- Обновление программы: только `BacklogRoulette.exe` со страницы релиза этого репозитория, со сверкой SHA-256,
  которую посчитал GitHub. Поэтому файл в релизе всегда называется ровно `BacklogRoulette.exe`, релиз — Latest.
- Сторонние DLL — только свои (пример: SDL2.dll только из своей папки или из пакета, не из PATH).
- Токены, куки и текст страниц Steam (там имя аккаунта, ник, кошелёк) в журнал не пишутся никогда.

## Устройство ПК-версии

| Файл | Что внутри |
| --- | --- |
| `MySteamRandomApp.py` | Интерфейс (~18,7 тыс. строк): окно, страницы, диалоги. `__version__` — здесь |
| `core.py` | Логика без интерфейса (~8 тыс. строк): данные, Steam, SteamGridDB, магазин Microsoft, обложки, настройки (`DEFAULT_SETTINGS`), запуск игр, снимки экрана |
| `gamepad_share.py` | Отдельный процесс чтения кнопки Share геймпада Xbox через SDL (с 2.7.1) |
| `MySteamRandomApp.spec` | Сборка PyInstaller (один exe): FFmpeg для трейлеров, CTranslate2/SentencePiece, SDL2.dll → `_sdl2` |
| `build.bat` | Ставит зависимости, рисует значок, собирает `dist\BacklogRoulette.exe` |
| `version_info.txt` | Версия и автор в свойствах exe |
| `.gitattributes` | Окончания строк (с 2.8.0): в репозитории LF, `.bat`/`.ps1` — CRLF, картинки и exe — двоичные |
| `requirements.txt` | PySide6, Fluent-Widgets, pillow, requests, ctranslate2, sentencepiece, pysdl2, pysdl2-dll, openpyxl |
| `RELEASING.md` | Порядок выпуска |
| `README.md` / `README.ru.md` | Описание на английском и русском (оформлено отдельно, с 04.12.2026); подробная история версий — в `README.ru.md` |
| `docs/` | Лендинг проекта на GitHub Pages (byredfox.github.io/BacklogRoulette): `index.html`, скриншоты, демо рулетки |

Полезное в коде:
- `Worker` — фоновая задача с сигналами `finished`/`failed`; сигналы QObject из Python-потоков Qt сам ставит
  в очередь окна (так сделаны `ImageLoader` и `GamepadRelay`).
- `notify(kind, window, title, text, ms)` — уведомление в стиле программы.
- `Screenshots` (в `MySteamRandomApp.py`) — клавиша снимка и кнопка Share; `PlayTracker` — время в играх,
  вызывает `shots.sync()` при старте и конце игр.
- `NotesDialog` — «Заметки и Скриншоты» (до 2.7.2 — «Свои заметки»), `ShotThumb` — превью снимка, `ShotViewer` —
  просмотр снимков во весь экран (Del — удалить). Файлы снимков удаляет только `core.delete_screenshot`: PNG
  внутри `screenshots`, проверка — `core.screenshot_file`. Снимки, удалённые из папки без программы, убирает из
  заметки `core.load_note` (при открытии), а пока окно открыто — `NotesDialog._sync_shots` по `QFileSystemWatcher`
  (с 2.8.0).
- Семейная группа Steam (с 2.8.0): `SteamWebToken` (в `MySteamRandomApp.py`, имя историческое) открывает невидимую
  страницу `store.steampowered.com/account/familymanagement` и оттуда синхронным XHR зовёт
  `/um/FamilyGroups/GetFamilyGroupForUser` и `/um/FamilyGroups/GetSharedLibraryApps` (protobuf в
  `input_protobuf_encoded`, ответ — base64). Кодирование и разбор protobuf — в `core` (`family_group_request`,
  `parse_family_group`, `family_apps_request`, `parse_family_apps`, `family_games_from_apps`). Куки не читаются.
- Пройденные игры (`completed_at`) — во всех разделах, с 2.8.0 и у Steam: `CompletedDialog` / `ask_completed`
  (сегодня или своя дата). `roulette_games`: общая рулетка пропускает пройденные, коллекции — нет.
- Магазин Microsoft для «Игр XBOX» (с 2.8.0): `core.msstore_search` / `msstore_match` / `msstore_details`
  (`displaycatalog.mp.microsoft.com`, рынок US, языки ru-RU,en-US; ссылка xbox.com → `msstore_id_from_text`),
  картинки — только с `store-images.s-microsoft.com`, видео выключены. Окно — `MsStoreDialog`, у игры поле `ms_id`.
  «Комбо» `ms_id` + `appid`: описание и скриншоты — Microsoft, трейлер/отзывы/Metacritic/обзоры — Steam;
  `core.art_identity` убирает `appid` для оформления, поэтому обложка и фон — по своему названию.
- `GriddbCoverDialog` — выбор обложки из SteamGridDB со стрелками; `core.cover_snapshot` / `core.restore_cover`.
- Окно ведёт `logs\app.log` (кнопка «Начать заново» → `app.log.1`), зависания — `logs\hang.log`.

## История версий (кратко)

Подробно — в `README.ru.md`, «Что нового» и «История версий».

- **2.0** — полная переработка: PySide6 + Fluent, барабан с обложками, импорт из Steam Web API с коллекциями
  и семейной библиотекой, `games.json`, логика в `core.py`.
- **2.0.5** — «Играть» в Steam, звуки барабана, синхронизация, своя музыка с кроссфейдом, вкладка «Логи».
- **2.0.6** — новое имя Backlog Roulette, новый значок (`make_icon.py`), `BacklogRoulette.exe`.
- **2.1** — страница игры (шапка, скриншоты, плашки, описание с переводом, отзывы, достижения), трейлеры 1080p,
  встроенный браузер, фон-«фотоплёнка», сторож зависаний.
- **2.2** — вкладка «Саундтреки» Steam и мини-плеер, живые фоны SteamGridDB, быстрый старт трейлеров.
- **2.3** — мастер подключения к Steam, ключи под DPAPI, семейная группа по данным Steam, перевод на ПК
  (Argos/CTranslate2), плитка обложек.
- **2.4** — «Коллекции», «Игры Native Port's» (порты с GitHub: версии, обновления, история), «Дисковые игры»,
  время в играх, новое боковое меню, «Что крутить».
- **2.4.5–2.4.7** — «Убрать из рулетки», фильтры рулетки (жанры, год, отзывы), обновление программы из неё самой
  (SHA-256), разделы «Настроек» карточками.
- **2.5** — «Свои заметки», поиск на Plati.Market. **2.5.0.1** — пройденные игры. **2.5.5** — снимки экрана в портах
  и дисковых играх по клавише.
- **2.6** — значки и карточки Steam. **2.6.1** — экспорт для телефона (файл для Android-версии без ключей,
  SteamID и путей). **2.6.2** — трей, автозапуск, одна копия, раздел назван «Нативные ИИ порты».
  **2.6.3–2.6.4** — исправления трея, времени в играх, снимков.
- **2.7** — раздел «Эмуляторы» (узнаёт эмулятор и консоль, коды дисков, многодисковые игры), вкладка «Игры XBOX»
  с Game Pass.
- **2.7.1** (26.11.2026, первый релиз через `gh`) — выбор обложки SteamGridDB со стрелками, снимок кнопкой Share
  геймпада Xbox, просмотр снимков в заметках со стрелками, исправлены зависания при смене звукового устройства.
- **2.7.2** (27.11.2026) — «Свои заметки» → «Заметки и Скриншоты»; удаление снимков («Удалить скриншоты» в окне
  заметок и Del в просмотре); у пройденной игры XBOX снова видна неактивная кнопка «Пройдена».
- **2.8.0** (04.12.2026) — семейная группа Steam снова работает (запросы `/um/FamilyGroups` со страницы
  «Управление семьёй»); кубок «Пройдена» у игр Steam и выбор даты прохождения во всех разделах; рулетка коллекций
  крутит все игры; «Игры XBOX» берут описание и скриншоты из магазина Microsoft (поиск по названию и по ссылке
  xbox.com), «комбо» с Steam; уведомления раздела XBOX; удалённые вручную снимки пропадают из заметок сразу;
  `.gitattributes`.

## Уроки, которые стоит помнить

- **Семейная группа Steam (2.8.0).** Получить `webapi_token` из сессии магазина так и не вышло: `ajaxgetasyncconfig`
  отдавал HTML, куки из страницы не видны, `clientjstoken` — не тот токен, а JSON-запрос к `/um/` даёт 400.
  Работает protobuf: тот же адрес `/um/FamilyGroups/...` с `input_protobuf_encoded` из самой страницы магазина
  (запрос идёт с её куками, программа их не видит).
- **Магазин Microsoft (2.8.0).** Поиск `autosuggest` знает мало игр (Gollum не нашёлся) — поэтому есть ввод ссылки
  xbox.com. Видео переехали в CMSVideos, а их CDN отвечает 403 даже с заголовками браузера — видео выключены.
- **Комбо XBOX + Steam.** Связь со Steam не должна менять оформление: `art_identity` без `appid` при `ms_id`,
  `covers.forget` при связывании не вызывается.

- **Кнопка Share геймпада Xbox (2.7.1).** XInput её не отдаёт. Путь через Xbox Game Bar отпал: у пользователя
  снимки Game Bar выключены. Через SDL:
  - драйвер HIDAPI в SDL на Windows Bluetooth-геймпады Xbox не видит — нужен Raw Input (`SDL_JOYSTICK_RAWINPUT=1`);
  - без видео-подсистемы SDL не разбирает сообщения Windows: нажатия Raw Input (WM_INPUT) приходят в её скрытое окно,
    и их надо забирать самим (`PeekMessage`/`DispatchMessage` в потоке, где вызван `SDL_Init`) — иначе кнопки
    всегда «отпущены»;
  - чтение идёт в отдельном процессе (`gamepad_share.py`; в сборке — `BacklogRoulette.exe --gamepad-share`), процесс
    закрывается вместе с игрой и с программой;
  - у Xbox Series X (PID 0B13) по Bluetooth через Raw Input Share — **кнопка 11** (SDL не называет её MISC1).
- **Зависания со звуком (2.7.1).** Windows шлёт пачку событий при смене устройства — ждём, пока список успокоится,
  и не трогаем проигрыватель, если устройство то же.
- Grep/Glob/PowerShell у ассистента в этом окружении не работают — код ищется чтением файлов по частям.
- При `git merge` без `--no-edit` открывается Vim: Esc, `:wq`, Enter.

## Android-версия (ветка `android`)

- Проект — в папке `android/` (Kotlin + Jetpack Compose, minSdk 26, targetSdk 36), пакет
  `io.github.byredfox.backlogroulette`. Версия — `versionCode`/`versionName` в `android/app/build.gradle.kts`
  (`versionCode` растёт с каждой сборкой).
- Сборка — GitHub Actions (`.github/workflows/android.yml`) при push в `android`, если менялась папка `android/`.
  Подпись — ключом из Secrets `BR_KEYSTORE_BASE64` / `BR_KEYSTORE_PASSWORD`. Результат — артефакт
  `BacklogRoulette-android` (`BacklogRoulette-android.apk` + `SHA256SUMS.txt`).
- Устройство: `MainActivity` → `ui/App.kt` (нижняя панель «Рулетка» / «Игры Steam», боковое меню — `Page`),
  данные — `data/LibraryStore`, журнал — `data/AppLog` (`files/logs/app.log`), тема — `ui/Theme.kt`, обложки — Coil.
- Данные берёт из файла «Экспорт для телефона» ПК-версии (с 2.6.1).
- **0.6.0–0.6.1** — был раздел «Нативные ИИ порты» (каталог портов с GitHub, установка APK со сверкой SHA-256,
  «Играть»). Цепочка установки работала, но сам порт Ship of Harkinian на деле неудобен (долгая распаковка, образ
  не подошёл) — **в 0.6.2 раздел убран целиком**: `Ports.kt`, `PortsScreen.kt`, `port_files.xml`, разрешения
  на установку и удаление приложений, `<queries>` порта и FileProvider. `BacklogApp.removePortLeftovers()` при
  запуске удаляет скачанный APK из `cache/ports` и настройки `ports`. Встроенного браузера на телефоне тоже нет.
- **Сейчас Android-версия** — рулетка по библиотеке Steam и коллекции (данные — из «Экспорта для телефона» ПК).
  Дальше — улучшения именно этого.
- Релизы — общие с ПК (вариант А): `BacklogRoulette.exe` и `BacklogRoulette-android.apk` в одном релизе. Если
  менялась только Android-версия — APK докладывается в текущий Latest-релиз (`gh release upload`, см. `RELEASING.md`).

## На чём остановились и идеи

- **Сейчас:** 2.8.0 (ПК) — семейная группа, пройденные игры Steam с датой, магазин Microsoft и «комбо» для XBOX,
  живое удаление снимков. Android 0.6.2 без изменений; в релиз 2.8.0 кладётся тот же APK 0.6.2.
- **`.gitattributes` добавлен в 2.8.0** (с отдельным коммитом `git add --renormalize .`). Если git снова покажет
  «изменённым» файл без правок — проверить `git diff --ignore-cr-at-eol --stat`, как раньше.
- **Можно прибрать потом (не к спеху):** старый путь через `webapi_token` в `core.fetch_family_games`, если он больше
  не вызывается; переименовать `SteamWebToken` (теперь он читает семейную группу, а не токен).
- **Если вернёмся к портам:** установка APK со сверкой работала (код — в истории ветки `android`, коммит
  `1ec1431`). Из Android 11+ писать в папки другого приложения нельзя: игру порт должен брать сам. Ship of
  Harkinian (linkzenic) при первом запуске 5–10 минут раскладывает ~7 тыс. файлов в `/sdcard/SOH`.
- **Дальше по портам:** сверить у Ship of Harkinian имя пакета и записать отпечаток подписи автора (`signer`)
  из журнала; затем добавить порты с играми других платформ (кандидаты проверять: APK в релизах GitHub, `digest`,
  как порт получает игру). Sonic Robo Blast 2 (`SRB2-Mobile/SRB2-Android`) не годится — репозиторий в архиве,
  релизов нет. Из Android 11+ писать в папки другого приложения нельзя: игру порт должен брать сам.
