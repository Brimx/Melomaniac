# Release Notes — Melomaniac

**English** · [Español](RELEASE_NOTES.es.md)

The current documented stable version is `5.13.0`. See the [changelog](CHANGELOG.md) for technical details. Packages are available on GitHub Releases.

---

## v5.13.0 — Custom theme fix, sign-out options and language first (2026-12-29)

[Download Melomaniac 5.13.0](https://github.com/Brimx/Melomaniac/releases/tag/v5.13.0)

- **Songs no longer skip through the queue.** If the chosen audio output is not connected (wired or Bluetooth headphones, for instance), music plays on the system output and returns to yours when it is back. Repeated failures now stop the queue.
- **Custom themes no longer crash.** Creating or editing a theme in 5.12.0 showed `name 'app_icon_button' is not defined`.
- **Sign out without losing your library.** Signing out now asks whether to keep the local cache of that platform or clear it.
- **More actions in menus.** Remove a song from a playlist, delete downloads (one or many, with confirmation) and hide a song or album from Flow.
- **Language first.** The first run asks for the language before building the app, so no restart is needed, and Settings has a General section for it. System language detection works on Windows, Android and macOS and falls back to English.
- **Settings and mobile layout.** Settings adapts better to narrow windows; on phones the player, search and Library fit landscape better, touch areas are larger and the theme editor shows its colours in a 2×2 grid.
- **Visual alignment.** Home uses the same playlist card as Library, and floating bars, the rail, quick access and glass surfaces line up.
- **System media controls.** Windows and Android show Melomaniac by name and icon.
- **Audio.** More robust desktop buffering and a rotating diagnostic log with secrets redacted.
- **Lighter Spotify.** About 18 MB less memory on desktop and Spotify support loads in roughly half the time.
- **Smaller desktop packages and CJK on Linux.** Unused fonts are gone (about 108 MB installed). The `.deb`, `.rpm` and Arch packages now require Noto CJK; the AppImage and `.tar.gz` include it for systems that have no Japanese, Korean or Chinese fonts.

## v5.12.0 — Android and Linux fixes, custom themes and better matching (2026-12-26)

[Download Melomaniac 5.12.0](https://github.com/Brimx/Melomaniac/releases/tag/v5.12.0)

- **Song lists on Android work again.** Tapping, holding and the ⋮ menu respond in playlists, albums and folders, and tapping a song without a local file streams it. Lists have a draggable scrollbar, and swiping a song queues it or marks it as a favourite.
- **Sound on Linux.** The AppImage, `.tar.gz` and native packages use their own audio library instead of a system one that could not load.
- **Faster Library on phones.** Switching between Apple Music, Spotify and YouTube Music builds only the cards in view.
- **Your own themes.** Pick four colours with a live preview; the rest of the palette is derived and kept readable. New corner, bar and glass styles and four Japanese backgrounds.
- **Player in landscape.** Cover on the left, details and controls on the right.
- **The right song.** Karaoke, covers, tributes and versions in another language no longer replace the original; labels, Japanese names and tracks over 20 minutes are recognised better.
- **Importing playlist files.** Exportify, Soundiiz, iTunes and Windows files keep artist and title, and text imports find their covers.
- **Browser sessions on Linux.** Flatpak browsers such as Brave are read, and sessions recover after a locked keyring.

## v5.11.0 — Native Android performance, lower desktop memory, sync & grouped catalog (2026-12-26)

[Download Melomaniac 5.11.0](https://github.com/Brimx/Melomaniac/releases/tag/v5.11.0)

> [!IMPORTANT]
> **If you use 5.11.0 on Android or Linux, you need to update.** Two serious bugs affect it:
>
> - **Android:** tapping, holding or opening ⋮ on songs inside playlists, albums and folders does nothing.
> - **Linux:** the AppImage plays no sound on Arch-based systems, even with `mpv` installed. The `.tar.gz` and the native packages share the same cause and may be affected, depending on the distribution.
>
> Both are fixed in [5.12.0](https://github.com/Brimx/Melomaniac/releases/tag/v5.12.0). On Android, install it over 5.11.0: do not uninstall, or you will lose your data. Windows and macOS are not affected by these bugs.

- **Native Android navigation & track lists + Media3 1.11.2.** New native Flutter Android extensions (`flet-indexed-stack` for instant view switching without rebuilding screens and `flet-track-list` with `SliverFixedExtentList` and private disk thumbnail caching), idle-free `PcmSpectrumSink` when the visualizer is closed, and Media3 1.11.2 hardened for Motorola devices (16-bit PCM sink, lazy `Equalizer` in `STATE_READY`, background playback continuity, `data:` notification artwork, and persistent F2 crash diagnostics).
- **Lower memory use & faster startup.** Windows renders with Skia and shares TLS contexts (over 60% less RAM, down to ~412–473 MB in benchmark) and Linux trims temporary artwork memory. Across desktop and mobile, startup defers heavy libraries, hidden skeletons, and `libmpv` initialization so the window opens sooner.
- **Playlist sync fixes & background resident.** Syncing now fills songs already missing from the destination without duplicating existing tracks under alternate titles or editions (with **Add missing songs** for existing links and review indicators in the sidebar and Home), sends unobtrusive per-run notices only when something changed, adds an opt-in `--background` tray resident that waits for network and delayed tray startup, and keeps Apple Music links working across rotating tokens. Re-importing a playlist or tapping **Check for new tracks** in Library also adds only new tracks with ISRC-, album-, and version-aware deduplication (`Demo`, `Live`, `Remix`, `Radio Edit`, `Clean`, `Explicit`).
- **Grouped Library catalog & local tag repair.** Browse your Library by **Artists**, **Albums**, **Genres**, and **Years** with cached artist photos, and clean local metadata in bulk or individually with preview and ID3v2.3 / Apple Music iOS compatibility. Library → Import playlist also supports `M3U`, `M3U8`, `TXT`, `CSV`, `PLS`, `WPL`, `XSPF`, and `XML` with a conflict prompt. Local music folders also support finding missing covers and exporting playlists directly from Library.
- **Network-aware audio quality, Downloads & live streaming info.** Choose separate streaming qualities for Wi-Fi and mobile data, change download quality or jump straight to Settings from Downloads, enable Data Saver or auto-pause downloads on metered networks (`ConnectivityManager` on Android), view estimated `≈MB/h` usage, and see live format, codec, bitrate, and sample rate in the player.
- **More reliable transfers & clear reports.** Transferring to YouTube Music no longer adds wrong songs: doubtful matches go to review and classical music is matched by performers, work, and movement. Transfers, imports, and syncs finish with clear reports.
- **Lossless audio through extensions (optional).** Paste the address of a compatible addon or connect your OpenSubsonic/Navidrome server to stream and download in FLAC with YouTube as fallback. Melomaniac ships no providers.
- **System theme & 70+ stability fixes.** Real System theme detection (Sala/Washi), steady loading feedback when switching Flow mix levels, full sign-out that clears the remote platform tab from Library while keeping `Local` intact, downloads that no longer auto-pause on errors, reliable favorites, file-corruption safeguards, and parallel Spotify loading (343 tracks/page).

## v5.10.2 — Playback matching, streaming fallback & Flow Spotify fixes (2026-12-23)

[Download Melomaniac 5.10.2](https://github.com/Brimx/Melomaniac/releases/tag/v5.10.2)

- **Playback accuracy & speed.** Accent-insensitive matching, strict validation of playback exceptions, lead-artist YouTube Music queries and the `IOS_PRODUCER` Innertube client reduce wrong songs and yt-dlp fallbacks; queue prefetch now warms the next four tracks with two parallel workers.
- **Manual review.** Ambiguous tracks open a candidate picker instead of failing silently, and `remasterizado` titles are recognized as weak qualifiers.
- **Flow with Spotify.** Owned Spotify playlists and favorites feed the Flow profile, with corrected profile scope copy in Spanish and English.
- **Apple Music sessions & native dependency.** Expired public bearers in `config/.env` are ignored and refreshed from Apple's current bundle, so active sessions keep working; the Rust metadata extension now uses `pyo3` 0.29.0 (GHSA-36hh-v3qg-5jq4, #14).

## Melomaniac v5.10.0 — Flow, Playlist Sync, Home Releases & Listening Insights (2026-12-21)

[Download Melomaniac 5.10.0](https://github.com/Brimx/Melomaniac/releases/tag/v5.10.0)

- **Flow profile & discovery.** Customize your local Flow profile with a nickname and avatar, toggle discovery sources, pick seeds, exclude artists without affecting your Library, and adjust the mix slider to renew recommendations immediately alongside related artists and Essentials.
- **Home recent releases.** Discover recent albums, EPs, and singles from your profile artists directly on Home via Deezer, backed by a 24-hour release cache and a 7-day artist portrait cache.
- **Playlist sync & mirror mode.** Keep playlists synchronized across platforms or local download folders (`--sync-once` and Sync view). Mirror deletions safely removes deleted tracks from local manifests without deleting audio files from disk or disturbing tracks owned by other synced playlists sharing the manifest.
- **Multi-account favorite import.** Import liked songs across all connected accounts (YouTube Music, Apple Music, and Spotify) in one flow, with clear per-account reporting if any session fails.
- **Visual polish, What's New & playback.** Choose Seigaiha background texture intensity levels, enjoy a blurred Now Playing backdrop that pauses gently when unfocused, review highlights in the new post-update **What's New** dialog (also in Settings → About), and get smoother desktop (`libmpv`) and Android (Media3) playback.
- **Pre-release stability & i18n.** Resolved Home cover loading and Library Home repaint issues, improved Spotify session revocation handling, and unified English and Spanish translations.

## v5.9.1 — Linux AppImage rendering fix (2026-12-20)

[Download Melomaniac 5.9.1](https://github.com/Brimx/Melomaniac/releases/tag/v5.9.1)

- **Linux rendering.** Linux builds, including the AppImage, now render with Skia instead of Impeller. Impeller left the window blank in virtual machines and software-rendered environments such as the AppImage catalog test, even though the app had already started correctly. You can opt back into Impeller with `FLET_NO_IMPELLER=false`.

## v5.9.0 — Audio v2: libmpv on desktop, Media3 on Android, equalizer and effects (2026-12-19)

[Download Melomaniac 5.9.0](https://github.com/Brimx/Melomaniac/releases/tag/v5.9.0)

- **New audio engines.** Desktop playback now runs on `libmpv`, with `flet-audio` as fallback, and Android runs on AndroidX Media3/ExoPlayer through the new `flet-media3-audio` extension, including a media session, ongoing notification and lock-screen controls.
- **Equalizer and effects.** A new Audio panel offers a 10-band equalizer with presets, volume normalization, playback speed with pitch correction, balance, mono and output-device selection, saved between sessions.
- **Real-time spectrum.** The visualizer now reads live audio samples, so the spectrum follows what is playing on both desktop and Android without temporary files.
- **Lighter player.** The player mounts a single view, removes `saveLayer` overhead, suspends its UI work while the window is hidden or unfocused, and caches the vinyl disc as a GPU texture.
- **Library.** Import remote playlists and albums straight into the local library from Library cards and album details, without downloading audio.
- **Android polish.** Text scale is clamped, theme swatches survive onboarding, and Media3 controls stay in sync with the queue's metadata, artwork and previous/next buttons.

## v5.8.1 — Windows streaming playback fix (2026-12-16)

[Download Melomaniac 5.8.1](https://github.com/Brimx/Melomaniac/releases/tag/v5.8.1)

- **Windows streaming playback.** Remux direct Innertube YouTube DASH (`ftypdash`) audio streams to standard M4A via FFmpeg on Windows so tracks play normally instead of immediately skipping to the next song.
- **Managed FFmpeg at startup.** Register the managed `bin/` directory before mounting the desktop UI so playback right after launch finds FFmpeg immediately.

## v5.8.0 — Mobile feedback, bottom sheets & shuffle (2026-12-14)

[Download Melomaniac 5.8.0](https://github.com/Brimx/Melomaniac/releases/tag/v5.8.0)

- **Mobile feedback.** The form follows the app's interface and text scale. The diagnostics consent label wraps, and the actions remain accessible on narrow screens.
- **Bottom sheets.** Restore the content of menus that appeared blank while keeping actions clear of the system navigation bar.
- **Playback.** Shuffle uses the same queue logic for playlists, albums, local folders and catalog results. Re-enabling it mixes pending tracks, and Smart Shuffle varies the artists at the start of the queue.

## v5.7.0 — Library Home, Android APK & anonymous YouTube Music catalog (2026-12-14)

[Download Melomaniac 5.7.0](https://github.com/Brimx/Melomaniac/releases/tag/v5.7.0)

- **Android APK:** this release ships a mostly stable ARM64 Android APK after extensive testing (still subject to refinements and fixes as real-device feedback comes in). Every mobile `BottomSheet` respects the bottom system navigation bar via `SafeArea`, and Android `MediaSession` adds Shuffle and Repeat controls.
- **Library:** new Library Home with up to six pinned items, recents and shortcuts to playlists, liked songs, downloads and local files. Create playlists with custom local artwork, and auto-detect the downloads directory in Local.
- **Search and Manage:** browse and play the YouTube Music public catalog (songs, albums, artists) without an active account, with anonymous fallback on expired sessions. Artist and album details work without shifting the navigation rail, and appending to an existing playlist shows progress while skipping tracks already present.
- **Playback and lyrics:** clearer queue and autoplay, refined Lyrics and Queue, and Windows SMTC Shuffle/Repeat fixes. NetEase complements LRCLIB when no usable lyrics are found, filtering credit-only responses.

## v5.6.0 — Android stabilization, media controls & matching fixes (2026-12-12)

[Download Melomaniac 5.6.0](https://github.com/Brimx/Melomaniac/releases/tag/v5.6.0)

- **Android Beta:** separate ARM64 APK with SpotAPI over `requests`, persistent TLS certificates, in-app Apple account recovery and improved mobile dialogs.
- **Sessions and recovery:** credentials are saved atomically, distinguishing confirmed rejection from temporary provider failures; downloads and transfers are journaled in SQLite and never overwrite existing music without checking.
- **Media controls:** Windows SMTC and macOS Now Playing controls, and Android media sessions stay active between tracks. Linux retains MPRIS.
- **Matching and lyrics:** explicit and clean editions are kept separate in the cache, more YouTube candidates are evaluated, and transient LRCLIB failures are no longer cached as missing lyrics.

## v5.5.1 — Windows playback & desktop fixes (2026-12-12)

[Download Melomaniac 5.5.1](https://github.com/Brimx/Melomaniac/releases/tag/v5.5.1)

- **Windows playback:** fragmented DASH audio is remuxed to standard M4A so YouTube tracks no longer skip; when FFmpeg is required, the app now explains it in-app.
- **Editions and sign-in:** explicit and clean editions are preserved in YouTube playback and downloads, and Chromium-based browser sign-in on Linux retries with the system keyring (Secret Service).

## v5.5.0 — Android Beta stabilization, Radio/Autoplay, and Linux AppImage runtime (2026-12-09)

[Download Melomaniac 5.5.0](https://github.com/Brimx/Melomaniac/releases/tag/v5.5.0)

- **Android Beta:** full-screen `AuthWebView` login with popup support, deep-link blocking, live verification with rollback, and a clean mobile credentials dialog; wired compact Manage actions, Android back navigation for Library/Search/WebView, centered cover + vinyl with Neo-Ukiyo swipe-down handle, and native FFmpeg-less audio downloads with container validation.
- **Autoplay and radio:** extend the queue when it ends, start a track radio or browse similar songs; available local copies are preferred.
- **Listening and accessibility:** smart shuffle, A–B repeat, lyrics translation, explicit badge, LRCLIB false-instrumental fallback, Windows SMTC media controls, and drag-to-reorder in Manage.
- **Stability & packaging:** yt-dlp `2026.12.6`, local stream caching, Linux AppImage with bundled GStreamer + `libmpv` verified offline, and CI `unittest` gating on Python 3.14. See the [full details](CHANGELOG.md#550--2026-12-09--android-beta-stabilization-radioautoplay-and-linux-appimage-runtime).

## v5.4.0 — Desktop UI & yt-dlp fixes, GPL-3.0 license, and Android Beta (2026-12-08)

[Download Melomaniac 5.4.0](https://github.com/Brimx/Melomaniac/releases/tag/v5.4.0)

> **AppImage repackaged (2026-12-08):** the Linux AppImage first published with this release could not start because its bundled media libraries were incomplete. It has been replaced. If you downloaded it recently and it did not open, download it again from this release or from the [downloads page](https://melomaniac.dev/). The filename is unchanged, so delete the old copy first.

> **AppImage reempaquetado (2026-12-08):** el AppImage de Linux publicado inicialmente con esta versión no podía iniciarse porque le faltaban bibliotecas multimedia. Ya fue reemplazado. Si lo descargaste hace poco y no abrió, descárgalo de nuevo desde esta versión o desde la [página de descargas](https://melomaniac.dev/). El nombre del archivo no cambió: borra la copia anterior antes.

- **Desktop (Linux, Windows, macOS — Stable):** stricter audio matching (title, artist, recording version, duration) with YouTube playback fallback, Linux streaming without opening a video window when FFmpeg is missing, in-player local metadata editor, windowed queue with background prefetching, smoother CAVA visualizer, continuous multi-turn vinyl rotation, centered transport, and auto-scrolling long titles.
- **License:** Melomaniac moves from MIT to **GNU GPL v3.0** for compatibility with `spotapi` (GPL-3.0) and `mutagen` (GPL-2.0-or-later).
- **Android (Beta — `arm64-v8a`, Android 7.0+):** initial single-codebase mobile port with `MobileShell`, bottom `NavigationBar`, mini-player, `BottomSheet` queue, in-app WebView login extension (`flet_auth_webview` with native `CookieManager`), and `MELO1:` PC-to-mobile session transfer. Marked as **Beta** (subject to changes and fixes; direct `m4a`/`opus` downloads without FFmpeg, lock-screen background audio, and Android 13+ runtime permissions are under review).
- **Updating.** In compatible desktop binaries from `5.0.0`+, open **Settings → About**. For `.deb`, `.rpm`, or pacman, use your package manager.

## v5.3.1 — Python 3.14 runtime fix in standalone binaries (2026-12-04)

[Download Melomaniac 5.3.1](https://github.com/Brimx/Melomaniac/releases/tag/v5.3.1)

- **Python 3.14 bundled across all platforms.** Standalone builds for Windows, Linux, and macOS are now built and packaged with Python `3.14` instead of `3.12`, matching the tested runtime for Flet `1.1.2` and fixing regressions seen on `3.12` builds.
- **Consistent local development.** Added `.python-version` (`3.14`) to keep development environments aligned.
- **Updating.** In compatible binaries from `5.0.0`+, open **Settings → About**. For `.deb`, `.rpm`, or pacman, use your package manager.

## v5.3.0 — macOS, custom title bar, one-click FFmpeg, and critical fixes (2026-12-03)

[Download Melomaniac 5.3.0](https://github.com/Brimx/Melomaniac/releases/tag/v5.3.0)

- **Streaming without FFmpeg on Windows and macOS (#6).** Playing songs without downloading works again without FFmpeg on Windows and macOS. In *Downloads*, Melomaniac detects external dependencies and can install a SHA-256-verified LGPL build of FFmpeg in one click. Native Linux packages provide `ffmpeg` and `zstd` through package dependencies, and Windows bundles `zstd.exe` for delta updates.
- **Apple Silicon support.** The new `Melomaniac-v5.3.0-macos-arm64.dmg` package is not notarized, so Gatekeeper checks apply on first launch.
- **Custom title bar.** The window uses the active theme, with native dragging and its own window controls.
- **UI and player fixes.** Fixed blank or gray views when sending feedback or showing alerts in the metadata editor (#7), vinyl rotation after pause, resume, or reopening *Now Playing* (#4), and made onboarding status chips more compact.
- **Faster startup.** Platform clients and authentication now load outside the initial event loop.

## v5.2.0 — Faster local library (2026-11-29)

[Download Melomaniac 5.2.0](https://github.com/Brimx/Melomaniac/releases/tag/v5.2.0)

- **Smoother loading and navigation.** The local library reuses persistent thumbnails and invalidates them when the file or cover changes. With 1,000 tracks, the first row appeared after about 1.2 s in the benchmark, down from 4.6 s. Reopening the index took about 0.4 s.
- **Optional native reader.** A Rust extension reads tags and artwork in one file open. When unavailable, Melomaniac falls back to Mutagen with the same output. Mutagen still handles WAV and metadata writes.
- **Packaging.** Linux and Windows binaries include the extension. The source ZIP includes the crate and `scripts/build_native.py` to build it.
- **Updating.** In compatible binaries starting with `5.0.0`, open **Settings → About**. Delta updates require a compatible `5.1.0` install and `zstd`; other compatible channels get the full package. For `.deb`, `.rpm`, or pacman, use your package manager. From `4.12.0` or earlier, install a new package from GitHub.

## v5.1.0 — Spanish and English support and UI fixes (2026-11-28)

- **Spanish and English interface.** Choose a language in **Settings → Appearance**, then restart. Home, Search, Management, Library, Downloads, Settings, the player, onboarding, dialogs, and messages for connections, updates, and feedback are translated. Catalogs support regional variants.
- **More reliable Management.** Switching between List, Dual, and Preview or using Organize and Split no longer leaves the track area gray. The transfer report fits its content without leaving an empty gap when there are few issues.
- **Player and dialogs.** Tab underlines animate again, lyrics no longer freeze on track changes, and Now Playing opens and closes with restrained motion. Export, Transfer, and Organize use the sharp segmented control.
- **Updating.** From `5.0.1`, use **Settings → About**. If you installed `.deb`, `.rpm`, or pacman packages, use your package manager. From `5.0.0` or earlier, download and install a new package from GitHub.

## v5.0.1 — Critical fix for sessions and public playlists (2026-11-28)

- **Windows connections.** Melomaniac detects Firefox profiles, including Microsoft Store installs. If Chromium locks its cookie file or Windows prevents access, Settings shows diagnostics for the selected profile.
- **Public playlists.** Apple Music uses the country in the link and allows retrying if the public token cannot be obtained. YouTube Music can read public playlists without an account even if a previous session expired. Liked songs still require a session.
- **Updating from 5.0.0.** In compatible installs, open **Settings → About**. Use your package manager for a `.deb`, `.rpm`, or pacman install. From `4.12.0` or earlier, download and install the package from GitHub.

## v5.0.0 — Local library, new identity, and signed updates (2026-11-27)

This release collects changes since `v4.12.0`. You can favorite tracks and playlists, edit local tags, artwork, and lyrics, and follow downloads grouped by playlist. The interface introduces a new logo, light Washi, and separate scales for text and the interface.

Upgrading from `v4.12.0` requires installing a new package from GitHub. Compatible `v5.0.0` installations can verify and apply later updates from Settings. Linux adds `.deb`, `.rpm`, and pacman packages, which update through their package managers.

To send feedback, press `F2` or open **Settings → About**. Diagnostics are optional, and the report is posted as a GitHub issue. Review the details before you send it.

## v4.12.0 — Search, optional sessions, and everyday use (2026-11-20)

Search now has its own view with actions for adding tracks to playlists or the queue. Local Library and Management work without connecting a platform, and Home shows playlists you recently opened or played. This release refines Neo-Ukiyo, the queue, download storage, and streaming without a video window.

## v4.11.1 — Transfer reliability, downloads, and onboarding (2026-11-18)

**Improvements and fixes:**
- **Streaming and Library:** stream full playlists without downloading and automatically refresh Library when downloads finish.
- **More accurate transfers and matching:** blocks playlist or destination changes during an active transfer and strictly rejects uncertain matches below `85%` for local tracks. Removes false positives involving Asian-language titles, empty artist fields, and cover/karaoke/tribute terms. Handles rate limits (`429`) and session errors on YouTube, Apple Music, and Spotify without creating partial playlists or losing the link to a playlist already partially created.
- **Safer downloads:** serializes parallel downloads using the same filename, filters live streams and long videos even on direct YouTube links, respects the requested format when skipping existing files, and resumes more cleanly after a pause.
- **Onboarding and Spotify sessions:** detects active Spotify sessions even when only `sp_dc` is present, shows detected status chips in the welcome flow, shows verification progress in the wizard, and restores shortcuts when onboarding closes.
- **Settings, live lyrics, and stability:** applies changes to lyrics and providers immediately on the active track. Preferred browser works globally or per platform via **Save and apply** in the wizard; **Open and sign in** starts the chosen browser and falls back to the system browser if needed. Settings writes handle concurrency safely, failed artwork can retry within the session, and background tasks retain their references.

---

## v4.11.0 — Listening Room, Now Playing, lyrics, and streaming (2026-11-17)

**What's new:**
- **Listening Room identity and Home:** a Home view with quick actions and playback resume, collapsible side rail, region-based focus and shortcuts (`Ctrl+K`, `/`, `Q`, `M`, `Space`, `Esc`), animated vinyl/constellation onboarding, and consistent cards, buttons, and dialogs.
- **Full-screen Now Playing:** click the player thumbnail for a spinning record, cover-derived OLED tint, sharp artwork, and a hideable Queue/Lyrics panel.
- **Synced lyrics (LRCLIB):** live lyrics in the Lyrics tab and Now Playing, with a Settings option to save `.lrc` files or embed lyrics in downloads.
- **Streaming without downloads:** stream remote tracks with `yt-dlp` from the Library context menu and Management rows, with live streams filtered out and candidates verified.
- **Crossfade and resume at startup:** smooth transitions (`1–3 s`), an option to restore the last track and position, and support for persistent Library ordering.
- **Redesigned Library:** cards with *obi* spines, playlist search and song/artist/album search within playlists or folders (with `Ctrl+K` / `/`), quick filters (With tracks, 100+ tracks, Synced today), separate Local Folders and Playlists tabs, and shelf sorting shared by Library and Settings.
- **Eight Settings sections and update notices:** Connections, Playback, Downloads, Library, Accessibility, Appearance, Data, and About, with an optional check for releases on startup.
- **Playlist and artwork caches:** previously opened platform playlists load instantly and refresh in the background. Covers are cached on disk.

**Fixes and stability:**
- **Player and crossfade:** fixed overlapping audio when pausing, changing tracks, or clearing the queue during a fade, premature cutoff of the last track, a stopped ticker after automatic crossfade, and restoring position `0`. Handles corrupt settings and skips missing files without interrupting playback.
- **Download queue:** queueing while paused or after cancel starts a new session without overwriting events. Resuming and retrying preserve each track's folder and format; the manifest is written once per session.
- **Management and Post-mortem:** Merge playlists is available with no playlist loaded. The destination is locked during transfers. Post-mortem shows actual failure reasons, exports JSON, and opens directly via **View details**.

---

## v4.10.0 — Full Management tools, catalog, and cross-library detection (2026-11-13)

**What's new:**
- **Redesigned Management and contextual toolbar:** pick synced Library playlists directly (URL/ID entry stays under Advanced), select a destination and validate its session in the Transfer dialog, and use Transfer, Organize, Split, Reorganize, Download, and Export above the active playlist table.
- **Merge playlists without duplicates:** use the header's **Merge** button to combine platform playlists, local folders, or manifests with optional deduplication and a preview.
- **Search the catalog in Management:** open **Catalog** to browse songs, albums, and artists on YouTube Music, Apple Music, and Spotify, and add tracks to the current or another playlist.
- **Export and add to platforms:** send local tracks or folders directly to an existing or new playlist on a music service.
- **Import playlists without downloading:** keep platform playlists as lightweight local manifests in Library, where you can browse them, play existing matches, or recover missing tracks later.
- **Side playback queue:** Queue and Lyrics slide in from the right, pushing the layout aside without hiding the list or slowing it down.
- **Shortcuts and context menus:** unified ellipsis and right-click menus, multi-select in Library details, contextual shuffle, and keyboard shortcuts.

**Fixes and performance:**
- **Cross-library detection without duplicate downloads:** recognizes a song already downloaded in another playlist or local folder, lets you play it, and skips downloading it again without adding external paths to the playlist manifest.
- **Library platform buttons:** fixed disappearing source tabs when returning from a playlist or folder detail.
- **Flet 1.1.2 and responsiveness:** faster virtualized list scrolling and hovers, instant switching between Management, Library, Downloads, and Settings, alternative recovery without internal URLs or sources, and a Session saved indicator in the Spotify wizard.

---

## v4.9.0 — Download and artwork reliability (2026-11-08)

**What's new:**
- **Download results:** after a batch, see downloaded, existing, failed, and unattempted tracks with format, duration, path, and reason. Search YouTube again, choose from five candidates with durations, or retry another format.
- **Per-playlist downloads:** each playlist gets its own folder and a manifest that preserves original order. Library lists them as downloaded playlists in Local.
- **Real pause:** pausing stops the active track and keeps the partial file. Resuming continues from that point.
- **Refresh artwork:** Settings previews how many existing covers would change and from which source before replacing them.

**Fixes:**
- **Session validation before transfer:** the transfer button requires a checked session and gives a clear message when the destination does not respond.
- **Album artwork first:** YouTube video thumbnails are discarded when album artwork is available.
- **Border cropping:** 16:9 covers or covers with bars are cropped at the edges instead of gaining margins. Correct images are left alone.
- **Better YouTube matching:** checks the five best results and picks by title, artist, and duration, filtering out live streams and videos longer than 20 minutes.
- **Complete metadata:** derives a missing artist from the album or filename instead of writing an empty value.
- **Faster local library:** reopening a folder no longer rereads every file's tags. With 300 tracks, the second access dropped from 0.57 s to 0.014 s.

**Interface:**
- **Phosphor Icons** throughout the app, with normalized geometry and padding.
- The playback queue slides out without resizing lists, and the rail collapses without jumps.

---

## v4.8.2 — Guided welcome, standalone binaries, and updates (2026-11-06)

**What's new:**
- **First-run welcome:** a guided seven-screen tour covering Management, Library/Downloads, preferences, system and updates, and connecting platforms. It shows on first launch and can be reopened from Settings.
- **Binaries without installing Python:** releases include AppImage and `tar.gz` for Linux, `Setup.exe` and ZIP for Windows, plus the portable source ZIP.
- **Shortcuts and updates:** create an app-menu launcher (Linux) or Desktop shortcut (portable Windows) from onboarding or Settings. Settings includes a button to check GitHub for new versions. The AppImage launcher updates itself when you open a new version.

## v4.8.0 — Integrated player, browser sessions, and MPRIS (2026-10-29)

**What's new:**
- **Quick-start launchers (`run.bat` and `run.sh`):** Windows and Linux/macOS scripts create the virtual environment, install dependencies, and run the app in one step or double-click.
- **Native audio player:** interactive bottom bar for local FLAC, MP3, M4A, Opus, and WAV, with a scrubbable progress bar, volume, mute, reorderable queue, repeat, and shuffle.
- **Linux desktop integration (MPRIS):** support for desktop widgets (Caelestia, Quickshell, Waybar, KDE, GNOME, playerctl) and physical media keys, with metadata updates, live position, and artwork.
- **Browser session detection:** connects YouTube Music and Spotify by reading secure Firefox or Chromium cookies without requiring manual JSON exports.
- **Dedicated Settings:** customize the downloads folder, default audio format, online artwork, and cache cleanup.
- **Playlists from local folders:** a button in Library details sends a folder to Management so you can transfer it to Spotify, Apple Music, or YouTube Music.

## v4.7.0 — Audio downloads and Library improvements (2026-10-25)

**What's new:**
- **Audio downloads:** select playlist tracks and save them as MP3, M4A, Opus, FLAC, or WAV. The app finds a YouTube match, keeps only audio, and adds metadata and artwork.
- **Queue controls:** shows progress and results and lets you cancel pending downloads.
- **Visual accent:** restored the original blue `#4F8BFF` after trying alternatives.

**Fixes:**
- Stabilized YouTube Music authentication and recovered Library loading when responses indicate an expired session.
- Spotify playlist sync no longer fetches each detail sequentially when loading the catalog.

**Scope at this release:** Downloads does not include an integrated player or automatic cache pruning.

## v4.6.0 — More accurate search and more resilient transfers (2026-10-23)

**What's new:**
- **Deduplicated searches:** equivalent tracks searched simultaneously share one result.
- **Cyrillic catalog:** tries Latin transliteration when titles or artists use Cyrillic, with a title-only fallback as well.
- **Better matching:** uncertain results trigger more queries, and the best match is retained.
- **Batched cache writes:** saves `search_cache.json` after every 25 entries and at the end of a transfer without losing resume support.
- **Early stop:** after eight consecutive network errors, the transfer stops. Remaining tracks are marked unprocessed rather than not found.

**Also includes:** the final report with alternatives, floating rail, playlist ID/URL normalization, parallel Apple Music pagination, and Flet 1.0.1 migration documented in `4.5.2`.

**Fixes:** correct IDs when deleting Spotify playlists, caching of selected alternatives, faster Spotify inserts, and Library fixes for Spotify and Apple Music.

## v1.0 — First working release (2026-04-21) `224df51`

The project's first release: a Flet desktop app for transferring playlists among **Spotify, YouTube Music, and Apple Music**.

**Included:**
- Initial structure: `app.py`, `auth_manager.py`, `cache_handler.py`, `core`, `engine`, `services`, and `ui`.
- Basic authentication and an initial transfer workflow.
- Foundations for the matching engine and setup wizard.

> The starting point for all subsequent work.

---

## v3.0.0 — Major stabilization and SpotAPI triple matching (2026-08-29) `0c0c882`

The jump from `v1.0` to `3.0` consolidates more than 30 commits and marks the move beyond the prototype.

**What's new:**
- **Spotify through SpotAPI** as the third platform: `searchV2/tracksV2`, `Login.from_cookies`, artwork from `albumOfTrack.coverArt`, `SPOTIFY_ADD_CHUNK=50`, and three wizard tabs (YT/Apple/Spotify).
- **Optimized Hunter Recovery:** matches with a triple of title, artist, and duration in milliseconds to account for remasters and live versions.
- **Local sources and dependencies:** added `requirements.txt` using `pip freeze`.

**Improvements:**
- **Rewrote YouTube/Apple search:** moved Apple from iTunes to `api.music.apple.com`, corrected async pacing to avoid 429s on Apple transfers, and persisted the search cache.
- **Fonts:** loads static IBM Plex Sans weights (300–700) from `resources/fonts`, eliminating remote loading and synthetic weights.
- **Phase 1–3 refactors:** centralized tokens in `ui/tokens.py` to remove duplicate colors, made `core/config.py` the source for `PLATFORM_ORDER`, `NETWORK_CONCURRENCY`, and others, added `make_cache_key/unwrap` in `core/cache.py`, unified `engine/match.py:pack_search_result`, and split `ui/main_ui.py:_on_state_changed` into seven helpers.

**Fixes:**
- Migrated Spotify authentication to **PKCE** with configuration templates and cleaned up `circuit_breaker` to fix unexpected exits.
- **Flet 0.83 / 0.85 / 0.86.5** compatibility: `page.dialog` → `page.open/close` and class fixes.
- Metadata extraction now preserves `artist - title` names with hyphens using the candidate tuple instead of cutting them off.
- Merged `beta` into `main` (#1), restoring Spotify and unifying transfer speed.

**Notes:** removed `Versiones viejas/`. Last version with `MelomaniacPass v5.0` in the headers before normalizing to `v3.x`.

---

## v3.2.0 — Stable Apple Music, ISRC, and Mutagen (2026-08-30) `2218906` `78cb5a1`

**What's new:**
- **ISRC as an auxiliary ID:** exact ISRC lookup when available, batches of 25, bursts of 50, and the `amp-api.music.apple.com` endpoint.
- **Mutagen** reads ISRC and duration for local audio files via the new `utils/audio_metadata.py` module.
- **Persistent match triple and improved cache** (`duration_ms` preferred, `is_explicit`).

**Improvements:**
- More robust text and playlist parsing, with `artist - title` / `title - artist`, multiple entries, and brackets.
- Normalization cleans up remaster, live, and version terms.

**Fixes:**
- Normalized headers and docs from `v5.0` to `v3.2.0` and added `test_isrc_and_apple.py`.

---

## v3.3.1 — Playlist customization dialog and Album column (2026-09-09) `485034b` + `d68d5cc`

**What's new:**
- **Playlist customization dialog:** fetches the actual description from YouTube Music, Apple Music, or Spotify instead of using a fixed one. An animated, branded overlay lets you edit the **name and description** before creation.
- **Album column:** added to the track list with matching alignment and skeleton.

**Fixes:**
- **Dialog backdrop:** moved it under the root `Stack` as a direct child to fix glitches and positioning in Flet.

---

## v3.3.4 — Modular restructuring (2026-09-11) `fec82d3`

This release focused on architecture as well as features.

**Changes:**
- Reorganized modules: `auth_manager.py` → `ui/config_wizard.py` and `ui/auth_manager.py`; `utils/circuit_breaker.py` → `services/circuit_breaker.py`. Added `services/authentication.py` and moved `engine/audio_metadata.py`.
- Added `config/.gitkeep` and updated `CHANGELOG.md` and the bilingual docs to `v3.3.4`.

**Fixes:**
- Aligned imports and references after the split and added new structure tests.

**Improvements:**
- Updated both README and architecture docs to `v3.3.4`, explaining the match triple, ISRC, and `searchV2`.

---

## v3.3.5 — Playlist dialog polish (2026-09-13) `3db3bd6` (+`b451bde`)

**Improvements:**
- Simplified the name and description dialog from 239 lines to about 90, with better usability, validation, and dismissal.
- Updated headers and docs to `v3.3.5`.

**Notes:** `b451bde` improves the dialog; `3db3bd6` updates the version in all headers.

---

## v3.3.6 — UI reuse and removal of hardcoded values (2026-09-13) `f3bb10b`

A substantial UI refactor that improved maintainability without major visual changes.

**Improvements:**
- Removed duplicate classes and methods from `ui/*`.
- Moved hardcoded UI values to `ui/tokens.py` (15 new lines).
- Added a shared widget factory and `Option` fixes in `ui/widgets.py` (194 added lines).
- Rewrote `ui/config_wizard.py` and `ui/main_ui.py` with clearer separation and about 30% fewer lines each.
- Updated `ui/telemetry.py` and `ui/song_row.py` to use centralized font families.

**Fixes:** —

---

## v3.3.7 — Separation of responsibilities in `core` (2026-09-13) `272692c`

**What's new:**
- Extracted logic from `core/state.py` into `core/availability.py` and `core/transfer.py`, reducing `state.py` by 157 lines.
- Added `tests/test_core_helpers.py`.

**Fixes:**
- Fixed an `import` in `config_wizard.py` (`48084d8`).
- Cleaned up imports and relationships between classes.

**Improvements:** more testable state with less coupling.

---

## v3.3.8 — Critical startup fix (2026-09-16) `3830713`

**Critical fixes:**
- Fixed `kwargs` and declarations (`3ab8198`) that prevented the app from starting after the 3.3.6/3.3.7 refactors.

**Improvements:**
- Expanded `README.md` by 222 lines to describe workflows and prerequisites.
- Adjusted `engine/parsers.py` and `services/api_service.py` (20 lines).

**Notes:** updated all headers to `v3.3.8`.

---

## v4.0.0 — Ordered local export and rename to Melomaniac (2026-09-18) `1f136b0`

Major version bump.

**What's new:**
- **Export to a local file:** new `engine/exporters.py` (204 lines) using `pathlib` and `FilePicker`, with **TXT/CSV/M3U8/XSPF** and `~/Documentos/Melomaniac/Exports` as the default path.
- **Order for pasting and exporting:** `engine/parsers.py` supports `artist - title` and `title - artist` in all inputs, configurable through `SegmentedButton` when pasting, naming, or exporting.
- **Renamed the app** from `MelomaniacPass` to `Melomaniac`.

**Improvements:**
- `ui/main_ui.py` grew by 255 lines, adding the Local File (Export) destination and full export dialogs.
- `core/config/state` gained `EXPORT_DEST_LABEL` and local parsing/export order.

---

## v4.1.0 — Dual List/Preview view and scope (2026-09-18) `425e6b3` + `1e9444b`

The largest feature release in the 4.x series at this point.

**What's new:**
- **Dual List/Preview (`F6`):** two-column `Row` with dynamic reparenting and `AnimatedSwitcher`, plus List/Dual/Preview modes using the native Flet `SegmentedButton`.
- **Scope:** All, Visible, or Selected for organize/split, with multi-select `active_segment_keys`.
- **NavigationRail:** 72 px with a `VerticalDivider` and a `Stack` for Home, Library, Downloads, and Settings.

**Improvements:**
- `engine/organizer.py` gained 56 lines: allowlisted `artist/album/name/duration_ms`, multi-key sorting, normalized split labels (`trim→Desconocido`), and exclusion of `platform`.
- `ui/song_row.py` gained 57 lines: animated `SkeletonRow` (`opacity 0.45↔1.0 + scale 0.98↔1.0 600ms EASE_IN_OUT stagger 60ms`) and a responsive count (`available//64 clamp 4-24` in `on_resize`).
- Updated docs to `v4.1.0`/`v4.x.x`, updated `.gitignore`, and removed an obsolete test suite.

---

## v4.2.0 — Typography refresh (2026-09-20) `b371543`

**What's new:**
- **Stack Sans families:** `Stack Sans Notch`, `Stack Sans Headline`, and `Stack Sans Text` (five weights each), plus refined `IBM Plex Sans/Mono/JP/KR/SC/TC` families.
- Added `ui/fonts.py` (172 lines) with constants to replace hardcoded font names.

**Improvements:**
- Improved hierarchy using `Notch/Headline/Mono` where appropriate; `telemetry`, `config_wizard`, and `song_row` now use the right families.
- Fixed an undefined `BORDER_ROW` and adjusted rendering.

---

## v4.4.3 — Collapsible sidebar and separate Organize/Group actions (2026-09-22) `64b706d`

The last block documented in the original notes, not the current state of `main`. It includes four intermediate commits without version changes (`73d3914`, `f429fee`, `91beb2d`, `4044525`) and the final bump.

**What's new:**
- **Collapsible sidebar (option A):** animated `NavigationRail` (`300ms EASE_IN_OUT`) and header styling using Stack Sans by module.
- **Separate Organize and Group:** Organize chooses Original or alphabetical A–Z/Z–A. Group divides by artist or album without scope options or fine print.
- **`SOURCE|RESULT` view:** immutable `source_tracks`; multi-select `active_segment_keys` combines selections and preserves first appearance. The split selector moved next to View as an `OutlinedButton` that opens a searchable checklist dialog with `Checkbox` controls.
- **`MusicApiService` with `release_date`:** accepts multiple release date formats.

**Improvements:**
- Improved shimmer and skeletons while loading playlists and switching Organize/Split views, and refined `SkeletonRow` in the list view.
- Removed the scope option in Split and improved filtering order.
- Matched right-side artwork to the left (`Image BoxFit.COVER` with icon fallback), fixed dropdown `Option`, and kept the dual `Row` mounted.
- Updated documentation to `v4.4.3` and added the Melomaniac legal notice (`325f57f`).
- Added `ui/organize_panel.py` (391 lines) for sorting and grouping without closing the dialog.

**Fixes:**
- Corrected the use of the monospace font (`1ab7551`).

---

### How to use these notes

Copy the section starting at `## vX.Y.Z` into the corresponding GitHub release. Publish the version tag with `git push origin vX.Y.Z`.
