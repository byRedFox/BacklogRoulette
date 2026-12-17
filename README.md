<p align="center">
  <img src="icon.png" width="104" alt="Backlog Roulette icon">
</p>

<h1 align="center">Backlog Roulette</h1>

<p align="center">
  <strong>EN</strong> | <a href="README.ru.md">RU</a>
</p>

<p align="center">
  <strong>What should I play next?</strong><br>
  Spin the reel of covers and pick a game from your own collection.
</p>

<p align="center">
  <a href="https://byredfox.github.io/BacklogRoulette/"><strong>Project website</strong></a>
  ·
  <a href="https://github.com/byRedFox/BacklogRoulette/releases/latest"><strong>Download for Windows</strong></a>
  ·
  <a href="#quick-start">Quick start</a>
  ·
  <a href="#whats-new-in-290">What's new</a>
</p>

![Backlog Roulette showing a reel of Steam game covers](docs/screenshots/roulette-banishers.png)

## Your collection

| Section | How to add your games |
| --- | --- |
| **Steam** | Connect your Steam account and import your entire library or games from selected Steam collections. |
| **Native ports and disc games** | Point Backlog Roulette to the folders where your games are installed. It finds them, offers to add them to the relevant section, and lets you launch them from the catalog. |
| **Emulated games** | Select an emulator and a folder of game images. Backlog Roulette identifies the console and opens the game you pick in the emulator. |
| **Xbox** | Add your Xbox games by hand and use the reel to decide what to play on your console. |

## Quick start

1. Download `BacklogRoulette.exe` from the [latest release](https://github.com/byRedFox/BacklogRoulette/releases/latest).
2. Put it in its own folder and run it. Backlog Roulette stores its game lists, settings, covers, and logs in that folder.
3. Connect Steam in the setup wizard or select **Skip** to add games manually. Ports, disc games, emulated games, and Xbox games each have their own section.
4. Open **Roulette**, choose a game list or collection, and select **Spin**.

## Features

- **Roulette.** Choose which games go on the reel or spin a custom collection. Filter Steam games by genre, release year, or review rating. The same game won't come up twice in a row. You can take a game off the reel and keep it in your catalog.
- **Steam.** Import your whole library or selected collections. The importer skips hidden games. Sign in to the Steam store in the built-in browser to check which Steam Families games you can access. You can also add games through Steam Store search and open, launch, or install them through Steam.
- **Native ports and disc games.** Add installed games individually or from a folder. Launch them, track playtime, and get notified when a port linked to GitHub has a new release.
- **Emulators and Xbox.** Add game images individually or by folder, launch games in your chosen emulator, and pick a disc for multi-disc games. Add Xbox games manually, include them in the reel and collections, mark Game Pass titles, and open their Microsoft Store page to buy them or install them on your console.
- **Game pages.** Depending on the game and available data, see Russian-language descriptions, trailers, screenshots, ratings, player reviews, press reviews, achievements, and soundtracks. Artwork comes from Steam and SteamGridDB, and you can choose a custom cover.
- **Notes and screenshots.** Keep general notes and session entries for each game and export them to Markdown. Capture screenshots in ports, disc games, and emulators with a keyboard shortcut or the Share button on an Xbox controller.
- **Music player.** Play the built-in theme, your own music, or downloaded Steam soundtracks. Includes crossfade, shuffle, repeat, and a mini-player.
- **Steam badges and trading cards.** Browse your badge showcase, trading card sets, and card artwork.
- **Plati.Market search.** Browse listings for Steam and Xbox keys, gifts, and accounts with prices, sales counts, and seller reviews. Open listings on Plati.Market.
- **Themes and translation.** Choose a light or dark theme. Use Google Translate or download a local model for on-device translation of game descriptions.

### Game page

After a spin, Backlog Roulette opens the game page. Watch the trailer, open your notes, or launch or install the game from there.

![Banishers: Ghosts of New Eden game page with a trailer and game controls](docs/screenshots/game-page-banishers.png)

### Collections

Make a collection from games in different sections and select **Spin this collection**. Try making one for games you'd like to revisit.

![An open collection of games the player would like to revisit](docs/screenshots/collection.png)

## What's new in 2.9.0

- Dialogs now appear over frosted glass. The app behind them is blurred, and the dialog and its button bar are translucent in both light and dark themes.
- Xbox games linked to the Microsoft Store have a store button on the game page and in the right-click menu. It reads **Install on Xbox** for games you own or play through Game Pass and **Buy in Microsoft Store** for the rest. The button opens the game's xbox.com page in your regular browser.
- Mark an Xbox game as owned with the **Owned** checkbox when you add or edit it, or right-click it and select **Mark as owned**.
- Right-click an Xbox game and use the **Microsoft Store** submenu to link it to a different store game or unlink it.
- When a native port has a new release on GitHub, the Native Ports section shows **Updates available** with the same arrow icon as on the port's cover.

## Keys and settings

The setup wizard helps you configure Steam import on first launch. You can change your API keys in **Settings**. Backlog Roulette stores them encrypted in `settings.json`.

| Item | Purpose | Where to get it |
| --- | --- | --- |
| Steam Web API key | Import and sync your Steam library and fetch achievement data | Setup wizard or the [Steam Web API page](https://steamcommunity.com/dev/apikey) |
| SteamGridDB API key | Optional source of covers, backgrounds, logos, and animated backgrounds unavailable on Steam | **Settings** → **SteamGridDB Key** |
| SteamID64 | Identifies your Steam profile | The setup wizard detects it after you sign in through Steam |

Set **Game Details** to **Public** in your Steam profile privacy settings to import your library.

Backlog Roulette reads collections from `Steam\userdata\<account ID>\config\cloudstorage\cloud-storage-namespace-1.json`. If you've just changed your collections, restart Steam so it writes the changes to disk. The Steam client doesn't save filter-based dynamic collections to this file.

To check Steam Families access, select **Sign in and check** in the import dialog and sign in to the Steam store in the built-in browser. Steam doesn't report playtime for those games in this flow, so the import filter treats them as unplayed.

## Running from source and building

Requires **Python 3.10+**. From the project folder run:

```bat
python -m pip install -r requirements.txt
python MySteamRandomApp.py
```

### Building the executable

Run `build.bat`. It installs the dependencies and PyInstaller, generates `icon.ico` if needed, and builds `BacklogRoulette.exe` in the project folder. The executable includes the icon and the background music.

When updating manually, put the new executable in the same folder as your current copy. Backlog Roulette looks for game lists, covers, and settings next to the executable.

The build includes CTranslate2 and SentencePiece for local translation, which increases the size of the executable. Download the translation model separately from **Settings**. The build can still complete without those dependencies and use Google Translate for game descriptions.

## Security

- Enter your Steam password and Steam Guard codes on Steam's own website, either in your regular browser or in the built-in browser for store sign-in. Backlog Roulette doesn't read or store them. You can also scan the store sign-in QR code with the Steam mobile app.
- Backlog Roulette verifies Steam sign-in with a separate request to Steam. The sign-in response returns to the loopback address `127.0.0.1`.
- API keys are encrypted with Windows DPAPI. Copying `settings.json` to another computer does not make the keys usable there.
- Steam Families checks run inside the Steam store page in the built-in browser. The app doesn't read sign-in cookies or tokens, and doesn't write page content to logs or files.
- Logs mask keys and tokens with `***` and show only the last four digits of the Steam ID.
- From the Steam client files, the app reads the public profile display name and skips the account login name.
- The built-in browser forwards Steam commands for installation, launch, and opening store pages. At checkout, it points you to the Steam client or your regular browser.
- The translation model is downloaded on request over HTTPS from a fixed address. The app verifies the expected SHA-256 checksum and extracts only the model files.
- For native ports and disc games, the app launches the selected executable from its game folder without arguments or a shell. Windows prompts for approval if a game needs administrator rights. The app records the executable's SHA-256 hash and asks before launching a changed file.
- To check for port updates, the app reads public release information from GitHub. Download port updates manually. When looking for a project link inside an executable, it reads the file without running it. Logs show the executable filename only.
- Microsoft Store pages open only in your regular browser. The app builds the address from the game's 12-character product ID. It doesn't sign in to your Microsoft account or check your purchases: you mark owned games yourself.
- Disc game descriptions from Wikipedia are retrieved over HTTPS through its public API and displayed as plain text.

## Files

| File | Purpose |
| --- | --- |
| `MySteamRandomApp.py` | Launcher that starts the app |
| `ui/` | User interface: main window, pages, and dialogs |
| `core/` | Game lists, covers, Steam, and settings logic |
| `apptheme.mp3` | Background music |
| `icon.ico`, `icon.png` | App icons |
| `make_icon.py` | Icon generator. Run it with `python make_icon.py`. |
| `version_info.txt` | Author and version metadata embedded in the executable |
| `LICENSE` | GNU GPL v3 license text |
| `games.json` | Generated game list |
| `ports.json` | Port folders, launch files, checksums, and GitHub links |
| `discs.json` | Disc game folders, launch files, and checksums |
| `collections.json` | Collection names and references to their games |
| `roulette.json` | Games removed from the main reel |
| `steam_meta.json` | Steam genres, release years, and review data for roulette filters |
| `covers/` | Game cover images named after the games |
| `covers_checked.json` | Cover checks and manually selected covers |
| `cache/` | Artwork, trailers, screenshots, public Microsoft Store data, soundtrack images, translation model, and browser data |
| `steam_soundtracks.json` | Steam soundtrack metadata, game associations, and ownership |
| `settings.json` | Encrypted API keys, Steam ID, and preferences |

## Credits and licenses

- **Sergey Tsepa ([byRedFox](https://github.com/byRedFox)), © 2026.** Backlog Roulette is licensed under the [GNU GPL v3](LICENSE).
- Steam is a trademark of Valve Corporation. Valve is not affiliated with or an endorser of Backlog Roulette.
- The built-in track, “Soliloquy” by [Matthew Pablo](http://www.matthewpablo.com), is available on [OpenGameArt](https://opengameart.org/content/soliloquy) under [CC BY 3.0](http://creativecommons.org/licenses/by/3.0/). The audio is unchanged and the file is named `apptheme.mp3`.
- The interface uses [PySide6-Fluent-Widgets](https://github.com/zhiyiYo/PyQt-Fluent-Widgets).
- Local translation uses a separately downloaded [Argos Translate](https://github.com/argosopentech/argos-translate) model (MIT / CC0), [CTranslate2](https://github.com/OpenNMT/CTranslate2) (MIT), and [SentencePiece](https://github.com/google/sentencepiece) (Apache 2.0).

- Development assistance: **Dia**, the AI assistant built into the [Dia browser](https://www.diabrowser.com) by The Browser Company. Dia helped write and debug code, prepare releases, and keep the documentation up to date. The author tested every change, made every commit, and decided what went into the app.

## Version history

See [GitHub Releases](https://github.com/byRedFox/BacklogRoulette/releases) for release downloads and the [Russian changelog](README.ru.md#история-версий) for detailed notes on versions 2.0 through 2.8.2.
