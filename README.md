<div align="center">

<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo/melomaniac-light.svg" />
    <source media="(prefers-color-scheme: light)" srcset="assets/logo/melomaniac.svg" />
    <img src="assets/logo/melomaniac.svg" alt="Melomaniac" width="36" height="36" align="absmiddle" />
  </picture>
  Melomaniac
</h1>

**Your music. Your library. Your way.**

**English** · [Español](README.es.md)

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Flet](https://img.shields.io/badge/UI-Flet-7C3AED)](https://flet.dev/)
[![YouTube Music](https://img.shields.io/badge/YouTube%20Music-Supported-FF0000?logo=youtubemusic&logoColor=white)](https://music.youtube.com/)
[![Apple Music](https://img.shields.io/badge/Apple%20Music-Supported-FA243C?logo=applemusic&logoColor=white)](https://music.apple.com/)
[![Spotify](https://img.shields.io/badge/Spotify-Supported-1DB954?logo=spotify&logoColor=white)](https://open.spotify.com/)
[![License: GPL-3.0](https://img.shields.io/badge/License-GPLv3-4c1f9e.svg)](LICENSE)

[Official site](https://melomaniac.dev/?lang=en) · [Downloads](https://github.com/Brimx/Melomaniac/releases/latest) · [Architecture](ARCHITECTURE.md) · [Design](DESIGN.md) · [Changes](CHANGELOG.md) · [Release Notes](RELEASE_NOTES.md)

<br />

<img src="assets/brand/og-en.png" alt="Melomaniac — Your music, unchained" width="840" />

</div>

<br />

Desktop and Android application to **transfer playlists between YouTube Music, Apple Music, and Spotify**, organize your library, and play it. You can also save audio for personal use.

**Performance on low-spec computers.** Between releases, Melomaniac is actively optimized to start faster, use less memory, and load libraries more quickly, so it can run well even on hardware with limited resources.

<p align="center">
  <a href="https://melomaniac.dev/#video">
    <img src="assets/screenshots/promo-video-cover.webp" alt="Watch Melomaniac v5.15 in 54 seconds" width="760" />
  </a>
</p>

<p align="center">
  <em>Watch Melomaniac v5.15 in 54 seconds on <a href="https://melomaniac.dev/#video">melomaniac.dev</a> or <a href="https://youtu.be/D4VmXur4TG4">YouTube</a>.</em>
</p>

---

> [!IMPORTANT]
> **If you use 5.11.0 on Android or Linux, you need to update.** Two serious bugs affect it:
>
> - **Android:** tapping, holding or opening ⋮ on songs inside playlists, albums and folders does nothing.
> - **Linux:** the AppImage plays no sound on Arch-based systems, even with `mpv` installed. The `.tar.gz` and the native packages share the same cause and may be affected, depending on the distribution.
>
> Both are fixed in [5.12.0](https://github.com/Brimx/Melomaniac/releases/tag/v5.12.0). On Android, install it over 5.11.0: do not uninstall, or you will lose your data. Windows and macOS are not affected by these bugs.

**5.15.1** fixes NetEase instrumental lyrics and makes Flow's Complete the album shelf aware of the songs you already own. See the [changelog](CHANGELOG.md).

**5.15.0** adds an always-on-top mini player, word-by-word synced lyrics, Discord Rich Presence, ListenBrainz and stats.fm integrations, a richer tray menu with music hibernation, and Flow variety with album completion and downloads. See the [changelog](CHANGELOG.md).

**5.14.0** adds player gestures (long-press actions with haptics and horizontal swipe on mobile, right-click on desktop), a scroll-compacting mobile dock with tap-to-top, recent radios in Library Home, subtler borders with live **High Contrast**, pill active indicators and Material 3 sliders in Round mode, adaptive loading skeletons and a full UI/concurrency stability pass. See the [changelog](CHANGELOG.md).

**5.13.0** fixes the error when creating custom themes, lets you sign out while keeping your library, asks for the language on first run and makes desktop packages smaller. See the [changelog](CHANGELOG.md).

**5.12.0** makes song lists on Android respond again and brings sound back to the Linux packages. It adds your own themes, new corner, bar and glass styles, swipe gestures on Android, a player layout for landscape and a much faster Library on phones. Songs are matched more carefully (no karaoke or covers instead of the original), and playlist files from Exportify, Soundiiz and iTunes keep artist, title and covers. See the [changelog](CHANGELOG.md).

## Why Melomaniac exists

I couldn't renew my Apple Music subscription and lost access to my main playlist. The web tools I tried capped transfers at 500 tracks or charged for splitting and organizing playlists. So I built my own: Melomaniac doesn't charge for those features or impose a track limit of its own.

I later added a local library and a built-in player. I use Linux and wanted to listen to my music without relying on yet another app that was really just a website.

## Features

- **Cross-platform transfers** — Rebuild playlists between YouTube Music, Apple Music, and Spotify from a streaming playlist, a local file (`M3U/M3U8`, `PLS`, `WPL`, `XSPF`, `CSV`, `TXT`), an audio file, or pasted text.
- **Matching engine** — Multi-stage matching with RapidFuzz, exact ISRC (Apple Music), duration, and explicit flags. Includes Cyrillic transliteration, query deduplication, and a Post-Mortem report to resolve ambiguous tracks.
- **Home and Library** — Quick actions, playback resume, recent playlists, persistent favorites, search, and filters. Playlist cards show total duration when available. Brings together synced playlists, local folders, downloads, and imported manifests without audio.
- **Flow discovery** — A local recommendation profile with nickname and avatar, source toggles, seed selection, artist exclusions kept separate from Library exclusions, and a mix slider that renews suggestions instantly. Adds related artists and expands Essentials from artist catalogs.
- **Playlist sync** — Link a source playlist to a destination across streaming services or a local download folder, then apply source changes on app open or on demand (`--sync-once`), with lightweight tray notifications. Mirror-deletions mode detaches removed tracks from local manifests without deleting audio files or entries owned by other playlists sharing the manifest.
- **Favorites and listening insights** — Import liked songs from every connected account (YouTube Music, Apple Music, Spotify) with per-source error reporting, and keep activity, listening history, and library statistics separate, including private history imports.
- **Search and playlist management** — Find songs, albums, and artists in a dedicated view; merge sources, add tracks to playlists, transfer, and export from Management or the Library.
- **Integrated player** — Optional autoplay, radio and similar tracks, preferring available local copies. Global player bar, reorderable queue, shuffle/repeat, synchronized lyrics, MPRIS on Linux, and a Now Playing scene. Plays local files and streams supported tracks without saving them as downloads; some Linux streams require FFmpeg. Includes crossfade, resume of the last local track, and a spectrum visualizer for supported local tracks.
- **Metadata and lyrics** — Edit tags, artwork, and lyrics (plain text or LRC) for local files from a track’s Library menu. You can look up lyrics on LRCLIB and save synced lyrics in `.lrc`, depending on format and settings.
- **Organization and export** — List/Dual/Preview views, sorting and grouping by artist, album, or date, manual splits into 2–5 blocks, and export to `TXT`, `CSV`, `M3U/M3U8`, or `XSPF`.
- **Downloads** — Save audio with `yt-dlp` in MP3, M4A, Opus, FLAC, or WAV, with metadata, 800 px artwork, pause and resume of the track in progress, a queue grouped by playlist, a completed section, and a saved option to skip existing files. On desktop this requires `ffmpeg`; Android can download native M4A without it when a compatible stream is available.
- **Results panel** — When a batch finishes you see what was downloaded, what already existed, what failed, and what was missing; you can re-search the track on YouTube, pick another candidate, or retry in another format.
- **Browser session** — In most cases there is nothing to configure: it detects your active Firefox/Chromium session in memory. Manual credentials are available through the built-in wizard.
- **Appearance and accessibility** — Six dark themes and the light Washi theme, with live switching, independent UI and text scaling, enhanced focus, and reduced motion.
- **Spanish and English** — Choose your interface language in **Settings → General** and restart to apply it.
- **Updates and feedback** — Verified updates for compatible packages. Send feedback with `F2` or from **Settings → About**; diagnostics are optional and reports become public GitHub issues.

## Screenshots

| Home | Management |
|---|---|
| ![Melomaniac Home](assets/screenshots/inicio.png) | ![Playlist management](assets/screenshots/gestion.png) |

| Library | Playlist details and lyrics |
|---|---|
| ![Music Library](assets/screenshots/biblioteca.png) | ![Playlist details with synchronized lyrics](assets/screenshots/detalle-playlist-letras.png) |

| Downloads | Now Playing |
|---|---|
| ![Downloads](assets/screenshots/descargas.png) | ![Now Playing scene](assets/screenshots/reproduciendo.png) |

| Organize tracks | Transfer report |
|---|---|
| ![Organize dialog sorting tracks by artist](assets/screenshots/organizar-dialog.png) | ![Transfer report showing tracks confirmed on Spotify](assets/screenshots/transfer-report.webp) |

### Android

| Home | Library | Manage |
|---|---|---|
| ![Melomaniac Home on Android](assets/screenshots/android-inicio.png) | ![Melomaniac Library on Android](assets/screenshots/android-biblioteca.png) | ![Melomaniac Manage view on Android](assets/screenshots/android-gestion.png) |

| Appearance options | Glass & backgrounds | Theme editor |
|---|---|---|
| ![Corner shape, bar layout and glass options](assets/screenshots/android-apariencia.png) | ![Glass texture and Japanese backgrounds](assets/screenshots/android-fondos.png) | ![Custom theme editor with colour picker](assets/screenshots/android-tema.png) |

| Now Playing | Lyrics | Downloads |
|---|---|---|
| ![Now Playing on Android](assets/screenshots/android-reproduciendo.png) | ![Synced lyrics on Android](assets/screenshots/android-letras.png) | ![Downloads on Android](assets/screenshots/android-descargas.png) |

[See the full feature tour and seven themes on the website](https://melomaniac.dev/?lang=en#funciones).

## Roadmap

- **Playlist sync, next:** an optional lightweight background service, two-way sync with conflict resolution and a deletion policy, and a detailed per-run transfer history.
- **Automatic downloads for new tracks:** follow a downloaded playlist to queue new tracks in the same folder without downloading existing files again.
- **Flow, next:** artist stations, Android validation, and an Essentia pilot for content-based affinity.
- **Android:** since 5.7.0 the ARM64 APK is mostly stable (native M4A downloads when a compatible stream is available), still subject to refinements and device validation, including screen-off playback.

[See the roadmap on the website](https://melomaniac.dev/?lang=en#roadmap).

---

## Code signing policy

Windows code signing has been requested from [SignPath Foundation](https://signpath.org/) and is pending approval. Current Windows builds are not signed.

- **Authors, reviewers and approver:** [Brimx](https://github.com/Brimx). Only the maintainer approves releases.
- **Privacy:** [privacy policy](https://melomaniac.dev/en/#privacidad).

---

## Legal notice and license

- **GPL-3.0 code:** Melomaniac is distributed under the GNU General Public License, version 3 only (see [`LICENSE`](LICENSE)). The license covers the software, not any music content.
- **Personal use:** the Downloads feature is for strictly personal, non-commercial use. Do not distribute, sell, publish, or make downloaded audio available to third parties, and do not use it for commercial purposes.
- **No content hosting:** Melomaniac does not host, provide, or redistribute copyrighted music content.
- **User responsibility:** you are responsible for ensuring that any content you obtain, store, or use through Melomaniac is authorized, and for complying with the Terms of YouTube, YouTube Music, Apple Music, and Spotify, as well as applicable local law (including Colombian law: Ley 23 de 1982 and Ley 1915 de 2018).
- **No affiliation:** it is not affiliated with or endorsed by Google, YouTube, Apple, Spotify, or their licensors.
- **No warranty:** the software is provided "as is", without warranty of any kind; to the maximum extent permitted by law, the authors are not liable for damages arising from its use.

---

## Installation

### Packages for Windows, Linux, macOS, and Android

Check the assets on the [GitHub release page](https://github.com/Brimx/Melomaniac/releases/latest). These packages do not require a separate Python installation, except for the source ZIP:

| Package | File |
|---|---|
| Portable source bundle | `Melomaniac-vX.Y.Z.zip` |
| Linux | `Melomaniac-vX.Y.Z-x86_64.AppImage`, `Melomaniac-vX.Y.Z-linux-x64.tar.gz` |
| Windows x64 | `Melomaniac-vX.Y.Z-windows-x64-Setup.exe`, `Melomaniac-vX.Y.Z-windows-x64.zip` |
| Debian/Ubuntu · Fedora · Arch Linux | `Melomaniac-vX.Y.Z-amd64.deb`, `Melomaniac-vX.Y.Z-x86_64.rpm`, `melomaniac-bin-X.Y.Z-1-x86_64.pkg.tar.zst` |
| macOS Apple Silicon | `Melomaniac-vX.Y.Z-macos-arm64.dmg` |
| Android 7.0+ (Beta) · `arm64-v8a` | `Melomaniac-vX.Y.Z-android-arm64.apk` |

The ARM64 Android Beta installs separately as `com.brimx.melomaniac.test`. Keep your previous installation and sign in again in the beta. Background playback depends on device restrictions.

The verifiable hash of each package is the SHA-256 `digest` GitHub shows per asset (no `.txt` hash files are published).

In the binaries, configuration is stored outside the install folder (`$XDG_CONFIG_HOME/melomaniac` on Linux, `%APPDATA%\Melomaniac` on Windows, and `~/Library/Application Support/Melomaniac` on macOS), unless portable mode is active (a writable `config/` folder or `portable.flag` alongside the launcher, outside `versions/`). If you move a portable install to another folder when upgrading, keep its `config/` folder.

### From source

**Requirements:** Python 3.10+ (desktop binaries use 3.14) and the pinned dependencies in [`requirements.txt`](requirements.txt). Saving audio requires FFmpeg. On Windows x64 and Linux x64, you can install it from the app; on macOS, install it separately.

The launchers create the `.venv` environment, install dependencies on first run, and start the app:

- **Windows:** double-click `scripts\launchers\run.bat`.
- **Linux / macOS:** `./scripts/launchers/run.sh`

<details>
<summary><b>Manual step-by-step installation</b></summary>

```bash
git clone https://github.com/Brimx/Melomaniac.git
cd Melomaniac
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

On Windows/PowerShell, if activation is blocked (`running scripts is disabled`), use `scripts\launchers\run.bat` or the direct path: `.\.venv\Scripts\python app.py`. On Ubuntu/Debian, if you see `ensurepip is not available`, install `sudo apt install python3-venv`.

</details>

### Optional native extension

Local library scans can use an optional Rust extension (`native/`) that reads tags and cover art in a single file open. Without the artifact, Melomaniac falls back to Mutagen.

```bash
python scripts/build_native.py --check
```

Requires stable Rust (`cargo`) and the active environment's Python. Published binaries include it; the source ZIP ships the crate but no compiled `.so`/`.pyd`. `MELOMANIAC_NATIVE` can point to the artifact during development. Metadata and lyrics writing stays in Mutagen.

### Updating

- **Android Beta:** check the GitHub release page and install the APK for the newer version.
- **From `4.12.0` or earlier:** install the new package from GitHub. The signed updater is introduced in `5.0.0`.
- **Compatible binaries from `5.0.0`:** open **Settings → About** to check for updates. If a delta is available for your installed version and you have `zstd`, the updater can download only the changes; otherwise it uses the full package. The Windows installer may request elevation if needed.
- **`.deb`, `.rpm`, and pacman packages:** the notification does not modify the installation; install the new package with your system package manager. The Arch package is a GitHub download, not an AUR package.
- **Source checkout** (if you used the source ZIP, download a new one):

```bash
git pull
```

Start the app again with `scripts/launchers/run.bat`/`run.sh` (they detect `requirements.txt` changes and install dependencies automatically). `config/`, downloads, and caches are git-ignored and untouched. If `ffmpeg` is not detected in Downloads, restart your terminal so the new `PATH` is loaded.

---

## Usage

1. In **Management**, choose a source (a synced playlist from your library, local file, pasted text, or URL/ID under **Advanced**).
2. Load the playlist (or search songs, albums, and artists from **Search**, or combine sources with **Merge**) and review the tracks; uncheck any you do not want.
3. Optionally: **Organize** (sort/group) or **Split** (manual blocks) from the contextual bar and switch between List, Dual, and Preview views.
4. Click **Transfer** (pick the destination and validate the session live in the dialog), **Download**, or **Export** to a file or target playlist. When finished, the Post-Mortem report lets you search for alternatives to ambiguous tracks.
5. Play local and downloaded files, or stream supported remote tracks without downloading, from the bottom bar (with side queue) or the Library.

The first run shows a guided welcome tour you can reopen from Settings.

### Credentials and configuration

The session is resolved in memory from your browser (Firefox/Chromium). If you need manual credentials, the wizard (gear icon in the side rail) stores them in `config/`:

| File | Purpose |
|---|---|
| `config/browser.json` | YouTube Music: session cookies (`Cookie`); `SAPISIDHASH` is computed on each read |
| `config/.env` | Apple Music: `APPLE_AUTH_BEARER`, `APPLE_MUSIC_USER_TOKEN` |
| `config/spotify_cookies.json` | Spotify: `sp_dc`, `sp_key` |
| `config/settings.json` | Playback, download, Library, appearance, accessibility, and browser preferences |
| `config/search_cache.json` | Cached search results |
| `config/favorites.json` | Local track and playlist favorites |
| `config/transfer_history.jsonl` | Transfer and resolution history |
| `config/library_playlists.json`, `config/local_index.json` | Local Library metadata and index |
| `config/local_thumbnails.json` | Persistent thumbnail cache for the local library |
| `config/playlist_cache/`, `config/cover_cache/`, `config/lyrics/` | Playlist, artwork, and lyrics caches |

Never share or commit `config/`: it can contain credentials and library data. The app contacts services you use and, depending on your settings, artwork providers, LRCLIB for lyrics, and GitHub for updates. If you send feedback, it goes through Cloudflare and creates a public GitHub issue; review the content and optional diagnostics before sending.

---

## Verification

```bash
python -m compileall -q app.py core engine services ui scripts
python -m unittest discover -s tests -t .
```

The Flet UI is also validated manually on desktop (view modes, Organize/Split dialogs, responsive navigation, Library, and export). The `tests/` folder contains the unit and regression suites for engine, services, and UI controllers.

## Thanks

[Flet](https://flet.dev) · [ytmusicapi](https://github.com/sigma67/ytmusicapi) · [spotapi](https://github.com/spotapi) · [RapidFuzz](https://github.com/maxbachmann/RapidFuzz) · [Mutagen](https://mutagen.readthedocs.io/)
