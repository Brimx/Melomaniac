# Changelog

**English** · [Español](CHANGELOG.es.md)

## 5.15.1 — 2027-01-01

- **Lyrics.** NetEase instrumental placeholders such as “纯音乐，请欣赏” are now recognized as an instrumental track instead of being shown as lyrics, including entries already saved in the lyrics cache.
- **Flow, "Complete the album".** Opening an album from the shelf now shows only the songs you are missing; album details mark songs already in your library and skip them when downloading.

## 5.15.0 — 2027-01-01

- **Music in the tray (desktop).** With **Keep in the tray on close** enabled and a song loaded, closing the window now shuts down the graphics process and frees its memory while playback, queue, equalizer, system media controls, Discord and downloads carry on. The tray menu shows the current track and offers Play/Pause, Previous and Next. Opening it again brings back the same view, size and position.
- **Mini player (desktop).** The window shrinks to a pill, card or cover view, or opens into a panel with **Lyrics**, **Queue** and **Actions** tabs. Open it from the player bar or with Ctrl+Shift+M. It stays on top on Windows, macOS and X11; on Wayland the crossed pin shows how to set it up on your desktop, with a rule to copy for Hyprland, Niri, Sway, labwc and Wayfire.
- **Word-by-word lyrics.** Synced lyrics light up and lift each word as it is sung, when the song has word timings.
- **Lyrics.** The word sweep no longer stalls and words are no longer drawn twice.
- **Playback controls while a track changes.** Pause, seek and media keys are now honoured while the next track is loading.
- **Track actions.** The menu now offers **Remove from Favorites** for a song you already marked, and **Remove from queue** on the current song starts the next one.
- **Integrations (Settings → Connections).** Discord Rich Presence shows the current track, artist, album, cover and progress (desktop, off by default). ListenBrainz sends your plays to your account with opt-in consent. stats.fm imports your listening history for Statistics and Flow with separate permissions for each.
- **Flow, more variety.** At most 3 songs per artist and 2 per album while there are alternatives. Saving, downloading or hiding a recommendation only changes that slot and, when possible, brings in another artist.
- **Flow, "Complete the album" and downloads.** A new shelf gathers the albums you only have in part, and each recommendation can be downloaded from its card. Downloaded songs are no longer recommended, even before the Library has indexed them.
- **Downloads on Windows.** The default folder is now `<Music>/Melomaniac` (using the system's Music folder, localized as *Música* where applicable), so it never falls back to `Program Files\...\downloads` (`WinError 5: Access denied`). Existing downloads under Documents are preserved, and unwritable targets fall back to the user profile or a temporary folder.
- **Integration accounts in Settings.** The ListenBrainz and stats.fm rows no longer stay stuck on "Loading…": Settings now receives the app state needed to read account status.
- **Cleaner console.** yt-dlp fallback attempts no longer print red errors during playback or downloads; they are handled silently and playback keeps using the direct Innertube path first.
- **License and code signing.** Added a code signing policy and made the GPL-3.0 license detectable by tools.

## 5.14.1 — 2026-12-31

- **Transfer button on phones.** With floating bars or the glass effect, the **Transfer** and ⋮ bar in Manage was hidden behind the mini player and navigation. It now rests on top of them, follows their shape and glass style, and adjusts when nothing is playing or the dock compacts.
- **Changing bar layout on desktop.** Switching between docked, floating and glass no longer rebuilds the whole window, which could freeze the interface; appearance changes are applied in a single update.
- **New releases on Home.** Deezer errors are no longer cached as empty results, artists match without accents and in collaborations, singles and EPs beyond the first 20 are included, recommendations refresh as you listen and release cards show their date.

## 5.14.0 — 2026-12-30

- **Player gestures.** On mobile, long-pressing the mini player opens its track actions menu with haptic feedback and swiping horizontally skips to the next/previous track; on desktop, right-clicking the player bar opens the anchored context menu.
- **Scroll-compacting mobile dock & re-tap.** In floating mode, scrolling down smoothly compacts the navigation bar into a Home button (circular pill in Round mode) while shifting the mini player down; scrolling up or tapping expands it, re-tapping the active tab closes detail or scrolls to top, and the behavior can be toggled in **Settings → Appearance**.
- **Recent radio stations.** Starting a radio from a track shows a confirmation notice, marks the queue with a radio badge, and saves recent radios as quick chips in Library Home.
- **Subtle structural borders & live High Contrast.** Panel and glass dividers use lower-opacity structural borders by default, with a live **High Contrast** toggle in **Settings → Accessibility**. Active navigation items adapt to pill containers in Soft and Round presets, sliders adopt Material 3 styling in Round mode, Home covers follow `RADIUS_SM`, and loading skeletons adapt cleanly to desktop and compact screens with unified accent color and WCAG AA contrast across all 7 themes.
- **UI layout, concurrency & lifecycle hardening.** Fixed Flutter `Expanded` and non-uniform `BoxDecoration` layout traps that could render blank views in Settings, Manage, dialogs, sheets and telemetry; marshaled worker-thread network events onto the asyncio loop in downloads; released locks before sleeping in Apple Music rate limiting; fixed dynamic `disabled` states and click guards on `app_icon_button`, `AppSwitch` and `_ghost_btn`; recovered controls on write errors in the tag repair dialog; stopped animations in `will_unmount()` and respected reduced motion in What's New; guarded async onboarding updates; and removed unused `pymongo`/`redis` packages from `requirements.txt` and PyInstaller builds.
- **CI/CD & E2E verification gates.** Added automated `ci.yml` and `scripts/ci_release_gate.py` (checking `pyflakes` for undefined names, version consistency, `whats_new` presence, and full i18n parity), gated desktop/mobile release builds behind `unit-tests`, and expanded headless E2E and Flutter layout-trap tests.

## 5.13.0 — 2026-12-29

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

## 5.12.0 — 2026-12-26

- **Song list on Android.** Tapping, holding and the ⋮ menu work again in playlists, albums and folders: the list sent its events without saying which song they were for (also in 5.11.0). It now has a draggable scrollbar.
- **Sound in the Linux packages.** The AppImage, `.tar.gz`, `.deb`, `.rpm` and Arch packages use their own `libmpv`; before, they picked the system one, which could not load, and stayed silent.
- **Custom themes.** Create your own themes from four colours (background, surface, accent, text) with a live preview. The rest of the palette is derived and unreadable combinations are corrected automatically.
- **Appearance options with thumbnails.** Corner shape, docked or floating bars, glass effect, right panel beside or on top, separate or joined mobile bars, and four new Japanese patterns (Asanoha, Kikkō, Uroko, Tatewaku).
- **Glass where there is content behind it.** Real blur on bars, menus, dialogs, the mobile header in Home and the new compact playlist header; the cover fills the **Continue** card. Reduce motion turns the blur off.
- **Compact playlist header.** Scrolling a playlist, album or folder keeps its title and a play button in view.
- **Better song matching.** Streaming accepts the same recordings as transfers: `Edit`/`Remaster` labels, names in two scripts, catalogue typos and songs over 20 minutes. `Taylor's Version` is no longer confused with the original. Songs picked by hand keep a cover.
- **Android gestures and haptics.** Swipe a song right to queue it or left to favourite it. Vibration uses the device vibrator, with the previous system feedback as fallback, and the song list respects the haptics setting.
- **Browser sessions on Linux.** Brave, Chrome, Chromium, Edge, Vivaldi and Opera installed as Flatpak are read, KWallet is tried, and the session recovers after a locked keyring or rotated cookies.
- **What's New history.** Swipe or use the arrows to read previous releases; the ones you have not seen are marked.
- **Importing playlist files.** Files from Exportify, Soundiiz, iTunes and Windows now keep the right artist and title, artists that start with a number (50 Cent, 3 Doors Down) are no longer cut, `(Live)` or `(Taylor's Version)` is kept, and broken files are reported instead of imported as songs.
- **Right version of each song.** Streaming and downloads no longer take karaoke, covers, tributes or versions in another language for the original, and transfers send them to review.
- **Faster Library on Android.** Switching between Apple Music, Spotify and YouTube Music builds only the cards in view instead of the whole list three times, and changing sections with glass on no longer compares the entire app twice.
- **Smoother start on Android.** Drawing covers no longer waits while the app connects, cleans up or saves other covers, accounts are checked one at a time, and Library shows its first rows right away with every card the same size.
- **Your own themes are safe.** Creating a theme no longer overwrites the selected one, and resetting preferences keeps them.
- **Player in landscape.** Turning the phone puts the cover on the left and the details and controls on the right; before, the controls were drawn over the cover.
- **Update notices.** The welcome screens now let you turn on notices about new versions when the app opens.
- **Covers for text imports.** Playlists imported from TXT, CSV and other files without audio find their covers in the background, in Manage and in Library. Only confirmed matches are shown, and the online covers setting is respected.
- **Fixes.** Floating bars no longer cover controls or list ends, Android closes its process with the app, and theme changes repaint every view.

## 5.11.0 — 2026-12-26

> [!IMPORTANT]
> **If you use 5.11.0 on Android or Linux, you need to update.** Two serious bugs affect it:
>
> - **Android:** tapping, holding or opening ⋮ on songs inside playlists, albums and folders does nothing.
> - **Linux:** the AppImage plays no sound on Arch-based systems, even with `mpv` installed. The `.tar.gz` and the native packages share the same cause and may be affected, depending on the distribution.
>
> Both are fixed in [5.12.0](https://github.com/Brimx/Melomaniac/releases/tag/v5.12.0). On Android, install it over 5.11.0: do not uninstall, or you will lose your data. Windows and macOS are not affected by these bugs.

- **Playlist sync fixes & background resident.** Syncing a playlist link now fills songs that were already missing from the destination by comparing both lists without duplicating tracks under alternate titles or editions (existing links get **Add missing songs**; doubtful matches go to review), reports each run with unobtrusive notices (short summary when changes occur, silent when nothing changed) and review indicators in the sidebar and Home, adds an opt-in headless `--background` tray resident that waits for network and tolerates delayed tray startup, and verifies Apple Music links against the current session library across rotating tokens while keeping other accounts blocked. Re-importing a playlist or tapping **Check for new tracks** in Library also adds only new tracks with ISRC-, album-, and version-aware deduplication (`Demo`, `Live`, `Remix`, `Radio Edit`, `Clean`, `Explicit`).
- **Native Android optimization, Media3 1.11.2 & crash diagnostics.** New native Flutter Android extensions: `flet-indexed-stack` (instant module switching without rebuilding views) and `flet-track-list` (virtualized `SliverFixedExtentList` with `Image.file` over private disk thumbnail cache `cover_cache/thumbs/`, cutting 500 local tracks from 10,502 controls / 3.53 MB down to 5 controls / 56 KB). `PcmSpectrumSink` stays disabled until the visualizer is visible (zero idle DSP load) and the native boot splash shows ahead of heavy imports. Upgraded Media3 from 1.5.1 to 1.11.2 with Motorola (G22/G32) hardening: 16-bit PCM sink without float/offload, decoder fallback, `Equalizer` attached only in `STATE_READY` with active gain, `WAKE_MODE_LOCAL`, active playback preserved when Android destroys the background Activity, direct `data:` cover decoding in notifications, runtime `POST_NOTIFICATIONS` / audio storage permissions, hardware volume sync without slider flicker, and persistent Python + Android JVM/ANR/tombstone crash diagnostics (with stack trace on Android 12+ and redacted F2 feedback enabled by default).
- **Grouped Library catalog & local tag repair.** Added grouped catalog views in Library (**Artists**, **Albums**, **Genres**, and **Years**) with artist photos, and a local metadata repair tool with preview and ID3v2.3 compatibility, plus cleaner Apple Music iOS tag defaults (redundant artist prefix stripping and non-empty album fallback). Library → Import playlist also supports local playlist files (`M3U`, `M3U8`, `TXT`, `CSV`, `PLS`, `WPL`, `XSPF`, `XML`) with conflict prompt (**Add to existing** vs **Create new**).
- **Network-aware audio quality & live streaming info.** Separate Wi-Fi and mobile-data streaming quality tiers (`auto`, `high`, `medium`, `low`), Data Saver mode, unmetered-only download auto-pause/resume with native Android `ConnectivityManager` detection, estimated `≈MB/h` consumption in Now Playing, and live format/codec/bitrate/sample-rate readout (`M4A · HE-AAC · 51k`, `M4A · AAC · 131k`, `FLAC · LOSSLESS`) in the player bar and technical line below the artist (leaving the Now Playing cover art unobstructed).
- **System theme, Washi polish & UI fixes.** Real system theme detection (`system` → Sala / Washi) on Android (`UI_MODE_NIGHT_MASK`) and Linux (`gsettings`), live vinyl/logo/paper retheming in Washi, fixed view overlap when opening a recent album or artist from Home or another section (single-view mount in the module stack), MPRIS real playback position on `libmpv`, Linux memory trim after cover/catalog release, bundled `libmpv` fix on macOS, Escape closing menus/sheets, and modular UI refactoring across major views.
- **Transfers without wrong songs.** YouTube Music is now searched signed out, since signed-in results often omit the official track, and a mismatched title, artist, guest or duration goes to review instead of being added. Classical music is compared by performers, work, movement and duration (`engine/classical.py`). Playback and downloads tell acoustic, live and session takes apart.
- **Optional lossless extensions.** Paste the address of a compatible HTTP addon, add an extension repository or connect your own OpenSubsonic server (Navidrome, Gonic) to stream and download FLAC, with YouTube as fallback. Downloads are verified (format and length) before saving, and the `LOSSLESS` label only appears on lossless audio. Melomaniac does not include or recommend any provider.
- **Lower memory use & faster startup across desktop and mobile.** Windows now renders with Skia and shares TLS contexts: in the same test the app went from 1,237 to ~412–473 MB and startup uses five times less CPU. Linux returns temporary artwork and catalog memory to the system. Across all platforms, startup defers heavy imports (`yt_dlp`, `httpx`, `requests`, `ytmusicapi`, `mutagen`, `cryptography`, views and dialogs), lazy-builds hidden Manage skeletons, and warms `libmpv` off the main thread so the window opens sooner.
- **Clear reports.** Transfers, imports and added songs end with a report of what was added, what was already there and what needs review.
- **Now Playing.** The vinyl always spins while music plays, ambient lighting moves gently, artwork stays clean without overlaid quality badges, and drawing stops when the window loses focus.
- **Lighter Apple Music and Spotify.** Fewer requests to load playlists, favourites and Library, plus parallel Spotify playlist pagination (343 tracks/page, reused `BaseClient`).
- **Crash report privacy.** Addresses of personal servers and addons, and the query of any link, are hidden.
- **Your own folders in Library.** A folder with your music can repair tags, find missing artwork (only for files without it, after confirmation) and export the list to TXT, CSV, M3U and other formats without going through Manage. The list now refreshes after repairing tags.
- **Hardened extensions.** Addon answers have a size limit, cannot take the app to unencrypted HTTP or from the internet into your local network, and encrypted audio is skipped.
- **More than 70 fixes after a full audit.** Favourites work again in the player bar, the queue and **Now Playing**; creating a local playlist with an existing name no longer replaces it; a read error or damaged file no longer wipes favourites, settings or Flow preferences; signing out really signs out and stays that way; a network drop no longer locks a playlist or duplicates songs; loading two playlists in a row no longer mixes them.
- **Library, Downloads, Flow & import.** Playlists, Manage and Albums paginate on demand (with lean rows and overlays free of redundant `page.update()` calls); large queues restore without freezing startup; Downloads adds a download quality selector and direct Settings shortcut; Flow shows local results first and keeps its loading skeleton across mix-level switches until online tracks arrive; bands such as "Earth, Wind & Fire" stay whole, "AC/DC" imports correctly, fields can be cleared in FLAC, Opus and OGG, and download folders with a dot in their name are respected. Damaged files are reported and skipped during playback, downloads no longer auto-pause on errors, and signing out purges cached remote playlists and `.env` credentials to remove the platform tab from Library while keeping `Local` intact.

## 5.10.2 — 2026-12-23

- **Playback matching & streaming.** Normalize accents and recording qualifiers, validate the playback exception (title, artist, version and duration) instead of accepting covers or wrong songs, retry YouTube Music once on empty/unstable results, and search by lead artist before the full credit list. The direct Innertube path adds the `IOS_PRODUCER` client as a last resort, cutting yt-dlp fallbacks.
- **Queue prefetch & manual review.** Background prefetch now resolves matching and stream URLs for the next 4 queued tracks with 2 concurrent workers. Ambiguous tracks open a manual candidate picker instead of failing silently, and `remasterizado` titles count as weak qualifiers.
- **Flow with Spotify.** Spotify-owned playlists and favorites feed the Flow profile; fixed the `for_flow` collection condition, profile inclusion/override handling, and the Flow profile scope copy in ES/EN.
- **Apple Music sessions.** Ignore expired `WebPlayKid` public bearer values from `config/.env` and derive a fresh one from the current `music.apple.com` bundle, so active `media-user-token` sessions are no longer rejected with HTTP 401.
- **Native extension security.** Bump `pyo3` to 0.29.0 in `native/Cargo.toml` and `native/Cargo.lock` to address GHSA-36hh-v3qg-5jq4 (#14).

## 5.10.0 — 2026-12-21

- **Flow profile & discovery.** Added a customizable local Flow profile (nickname and avatar), source toggles, seed selection, artist exclusions separated from Library exclusions, and a mix slider that renews recommendations on the fly while reusing the base catalog, alongside related artists and expanded Essentials from artist catalogs.
- **Home recent releases (Deezer).** Added a recent releases shelf on Home powered by the public Deezer Web API (`services/releases.py`), using exact normalized artist matching, a 24 h releases cache and a 7-day artist image cache (`releases_cache.json`), and respecting online cover settings.
- **Playlist sync & mirror deletions.** Added automated and on-demand playlist synchronization (`SyncView`, headless `--sync-once`, and lightweight system tray notifications) across streaming destinations and local download folders, including a mirror-deletions mode for local manifests that detaches removed tracks while preserving audio files on disk and entries belonging to other links sharing the same manifest.
- **Favorites & listening insights.** Added multi-account favorite import across all connected platforms (YouTube Music, Apple Music, and Spotify) with per-source error reporting, separated activity and listening history/statistics, and private listening history imports.
- **Appearance, Now Playing & playback.** Added Seigaiha background texture intensity levels, a blurred Now Playing backdrop that pauses smoothly when the window loses focus, a version-aware **What's New** dialog (`resources/whats_new/<lang>.json`) shown once after updates and accessible from Settings → About, and `libmpv` desktop / Android Media3 playback and queue refinements.
- **Stability & i18n.** Fixed Home cover resolution and Library Home tab repainting, hardened Spotify revoked-session detection, made releases cache writes thread-safe and non-clobbering, enforced `SegmentedToggle.disabled`, and completed Spanish/English i18n catalog parity and sorting.

## 5.9.1 — 2026-12-20

- **Linux rendering (AppImage catalog).** Render with Skia on Linux by default (`FLET_NO_IMPELLER=true`) because Impeller, the default since Flet 1.1.4, leaves the window completely blank or black in virtual machines and software-rendered environments such as the Xvfb/llvmpipe setup used by the AppImage catalog test. Set `FLET_NO_IMPELLER=false` to opt back into Impeller. Added a launch-environment regression test.

## 5.9.0 — 2026-12-19

- **Audio v2 engines.** Desktop now plays through `libmpv` (`services/mpv_audio_backend.py`, `python-mpv`) by default, falling back to `flet-audio` when unavailable (`MELOMANIAC_AUDIO_BACKEND=flet` forces the old engine). Android uses the new `flet-media3-audio` extension over AndroidX Media3/ExoPlayer (`services/media3_audio_backend.py`) with a `MediaSessionService`, ongoing notification and lock-screen controls. Both implement the shared `AudioBackend` contract in `core/playback.py`.
- **Equalizer and effects.** New Audio popover (`ui/dialogs/audio_effects_dialog.py`) with a 10-band equalizer (32 Hz–16 kHz, ±12 dB), presets, automatic preamp and limiter, volume normalization (ReplayGain track/album or dynamic), speed 0.5×–2× with optional pitch correction, balance, mono and output-device selection. Settings persist in `settings_store` and the panel is only mounted while open.
- **Real-time spectrum.** The visualizer consumes live PCM: `TeeAudioProcessor` on Android Media3 and stream PCM on desktop, analyzed by the shared `LiveSpectrumAnalyzer` (`engine/audio_spectrum.py`) without temporary files or FFmpeg.
- **Player performance.** Single-view mount, zero `saveLayer` in the player, UI suspension while the window is hidden or unfocused, throttled progress labels, a GPU-cached PNG vinyl disc and marquee/ticker guards, covered by `tests/test_player_perf_guards.py`.
- **Player and Now Playing.** Three-tab audio panel, Apple-style output selector, playlist navigation from Now Playing, and queue/metadata refinements.
- **Library and Search.** Quick import of remote playlists and albums into the local library from Library cards and Search album details (`save_local_manifest`), without downloading audio.
- **Android.** Font-scale clamp, onboarding keeps theme swatches, and the Media3 transport is wired through the playback queue with synchronized state, metadata/artwork and previous/next controls.
- **Packaging.** Desktop builds use the Flet light flavor; Windows bundles `libmpv-2.dll`, macOS links Homebrew `libmpv`, and the APK bundles `flet-media3-audio`. New dependencies: `python-mpv==1.0.8` and `flet-media3-audio`.

## 5.8.1 — 2026-12-16

- **Windows streaming playback.** Remux direct Innertube YouTube DASH (`ftypdash`) M4A streams to standard `+faststart` M4A via FFmpeg on Windows instead of passing raw DASH URLs to Media Foundation (which caused tracks to immediately end with `COMPLETED` and skip to the next song), and never fall back to raw DASH URLs when FFmpeg is unavailable or remux fails. Linux, macOS and Android continue using direct streaming unchanged.
- **Startup FFmpeg discovery.** Register the managed `CONFIG_DIR/bin` directory before mounting the UI on desktop so immediate playback after launch finds managed FFmpeg without waiting for background library sync.

## 5.8.0 — 2026-12-14

- **Bottom sheets.** Restore the content of sheets that displayed a blank panel while keeping the bottom safe area.
- **Mobile feedback.** Match the app's interface and text scale, wrap the diagnostics consent label, and keep the form scrollable with consistent action sizes.
- **Shuffle.** Use the same shuffle for playlists, albums, local folders and catalog results. Re-enabling shuffle mixes the pending tracks, and Smart Shuffle spreads artists throughout the queue.
- **Packaging and documentation.** Build workflows install dependencies with `uv`, Android ARM64 builds can attach a test-signed APK when stable signing is unavailable, and project links point to `melomaniac.dev`.

## 5.7.0 — 2026-12-14

- **Android APK.** This release ships a mostly stable ARM64 Android APK after extensive testing (still subject to refinements and fixes as real-device feedback comes in). All mobile `BottomSheet`s now respect the bottom system navigation bar via `SafeArea`, and Android `MediaSession` exposes Shuffle and Repeat controls alongside Play/Pause, Next, Previous and Seek.
- **Library.** New Library Home with up to six pinned items, recents and shortcuts to playlists, liked songs, downloads and local files. Create playlists with custom local artwork, and auto-detect the downloads directory in Local.
- **Mobile and appearance.** Compact three-column Library, refreshed filters and Phosphor tabs, unified album and playlist details, and a Neo-Ukiyo artist profile. Improved Back navigation, menus, dialogs, actions, safe areas, Seigaiha texture and the Now Playing scene. Initial appearance can follow the system theme.
- **Search and Manage.** Browse and play YouTube Music public catalog (songs, albums and artists) without an active account, with anonymous fallback on expired sessions. Artist and album details and contextual actions work without shifting the navigation rail; the catalog follows the source platform, confirms replacement and preserves the destination. Playlist pickers sync libraries on demand when no cache exists.
- **Playlists and transfers.** Appending to an existing playlist shows progress and skips tracks already present, including when checking the destination under lock. Better partial-write reporting, error handling and recovery; dialog state is preserved on failure.
- **Playback.** Clearer user queue and autoplay, improved behavior when re-queueing a track, Lyrics and Queue refinements, and Windows SMTC Shuffle/Repeat fixes. Stream resolution uses Innertube with alternatives when needed.
- **Lyrics.** NetEase complements LRCLIB when no usable lyrics are found, filtering credit-only responses.
- **Matching and downloads.** Cancel paused or restored download queues directly without resuming first, clearing pending tracks and the SQLite journal. More search candidates, improved credit and edition handling, and automatic FFmpeg installation at startup on supported platforms when needed.
- **Stability and contributing.** Improvements to Library sync cancellation, filtered selection, export and metadata editing; expandable credits/licenses in About and new English and Spanish contributing guides.

## 5.6.0 — 2026-12-12

- **Android Beta.** Separate ARM64 APK with SpotAPI over requests, persistent TLS certificates, in-app Apple account recovery and improved mobile dialogs.
- **Sessions.** Save credentials atomically and distinguish confirmed rejection from temporary provider failures.
- **Recovery.** Journal downloads and transfers in SQLite, publish files without overwriting existing music and check uncertain playlist writes before retrying. Android keeps active jobs in a foreground service when allowed.
- **Playback.** Add Windows SMTC and macOS Now Playing controls and keep Android media sessions active between tracks. Linux retains MPRIS.
- **Matching and lyrics.** Separate track editions in the cache, evaluate more YouTube candidates and avoid caching transient LRCLIB failures as missing lyrics.

- **Android Beta & sign-in:** load YouTube Music translation catalogs from the APK. Keep WebView sessions when verification fails temporarily, and restore previous credentials if the platform confirms rejection.
- **Spotify & Library:** preserve explicit track labels when loading or importing playlists, and show a clearer message in English and Spanish when a playlist is unavailable.
- **Android downloads:** download and retry tracks as native M4A without FFmpeg, including entries previously queued as MP3.
- **Android navigation & compact Library:** Back closes the current screen or overlay before leaving the app. Playlist actions can wrap onto a second line, and compact track lists hide position numbers.

## 5.5.1 — 2026-12-11

- Fixed Windows playback skipping YouTube tracks by converting cached DASH audio to standard M4A with FFmpeg. The app now explains when FFmpeg is required.
- Preserved explicit and clean editions in YouTube playback and downloads.
- Added English and Spanish messages for playback errors and Android sign-in.
- Improved Chromium-based browser sign-in on Linux by bundling Secret Service support and retrying with the system keyring.
- Android APK publication remains pending device validation.

## 5.5.0 — 2026-12-09 · Android Beta stabilization, Radio/Autoplay, and Linux AppImage runtime

- **Android APK:** still being worked on and tested — not included in this publication yet; it will be added to this release when device validation is complete.
- **Android Spotify:** use the requests transport, improve error details and reject invalid playlist responses; show a privacy-preserving CA diagnostic when WebView session verification encounters a missing TLS bundle.
- **Library:** prevent empty playlist imports from creating local manifests.
- **Linux packaging:** declare desktop, multimedia and CA dependencies, use host libraries for native Flet launches, locate the system CA bundle, omit bundled readline and include libbsd/libmd in the AppImage runtime.
- **CI and tests:** add Linux native, tar and offline AppImage startup checks, macOS DMG checks, a standalone AppImage smoke workflow, and synthetic mobile API and TLS diagnostic tests.
- **Maintenance:** stop tracking IDE settings.

- **Android Beta & WebView auth:** full-screen `AuthWebView` overlay with `SafeArea`, popup/multi-window support, deep-link blocking, Android back-button handling, live session verification before closing, and a redesigned mobile credentials dialog; fixed `ConfigWizard` overwriting WebView/`MELO1:` sessions on save.
- **Android UI & navigation:** wired all compact Manage actions and `Transfer` via `page.run_task`, fixed Android back navigation for Library and Search details, updated external links to `ft.UrlLauncher`, centered the mobile cover + vinyl unit with a Neo-Ukiyo swipe-down handle, and cleaned up overlay `BottomSheet`s.
- **Player, audio & lyrics:** optional autoplay at the end of the queue, track radio and on-demand similar songs (reusing matching local audio), smart shuffle, A–B repeat, lyrics translation, explicit-content badge, LRCLIB fallback when `/api/get` falsely marks a song as instrumental, paused-state preservation on previous-track restart, active stream cache protection, and real container detection for FFmpeg-less downloads.
- **Search & streaming:** updated yt-dlp (`2026.12.6`), bundled `yt-dlp-ejs`, local stream caching, duplicated/bilingual dash-title matching, 20% duration tolerance for exact YouTube Music catalog matches, and fixed skipping freezes.
- **Manage, accessibility & desktop:** drag-to-reorder, four-digit track positions, improved semantics, Windows SMTC media controls, diagnostics, autostart, live accent propagation, and `0600` POSIX permissions on credential files.
- **Linux packaging & CI:** Linux AppImage bundles GStreamer and `libmpv` (verified offline on Ubuntu 22.04), native packages declare `GPL-3.0-only`, and GitHub Actions runs `compileall` + the full `unittest` suite on Python 3.14 alongside optional Android-only dispatch builds.
- **Dependencies:** Flet 1.1.4, yt-dlp 2026.12.6, yt-dlp-ejs 0.9.0, ytmusicapi 1.12.4, httpx 0.29.0, and RapidFuzz `>=3.14.6` (aligned with Android `cp314` wheels); obsolete Windows patch removed.

## 5.4.0 — 2026-12-08 · Desktop UI & yt-dlp fixes, GPL-3.0 license, and Android Beta

- **License:** the project moves from MIT to GNU GPL v3.0, required by the GPL-3.0 dependency `spotapi` (and `mutagen`, GPL-2.0-or-later).
- **Android (initial version, subject to changes and fixes):** shared single-codebase Android support via `core/platform.py` (`is_android`, `is_compact`, `--mobile` desktop preview), `FLET_APP_STORAGE_DATA`/`CACHE` storage paths, Android no-ops for desktop-only services, optional `spotapi` dependency stubs, `MELO1:` PC-to-mobile session transfer, local Flutter `flet_auth_webview` extension (`flutter_inappwebview` + native `CookieManager` for `HttpOnly` cookies), `MobileShell` (`SafeArea`, bottom `NavigationBar`, `on_back` priority, 1-line mini-player, `BottomSheet` queue, responsive compact views), `pyproject.toml`, `scripts/run_android_avd.py`, and `build-android` (`arm64-v8a`) CI workflow.
- **Player visualizer and vinyl:** smoother CAVA cadence reusing canvas rectangles (`f743bca`), and continuous multi-turn vinyl rotation removing the per-turn gap (`0f923ea`).
- **Startup connections:** YouTube Music, Apple Music, and Spotify are checked after the window mounts so Home can show their session status.
- **Player layout:** the desktop window has a 960 × 640 minimum; transport controls stay centered, long titles scroll horizontally, and the local format badge fits beside the artist.
- **Metadata and lyrics:** the editor fits the active tab, the lyrics field uses the full width, and looking up lyrics no longer fails during tag validation.
- **Audio matching:** verify the song title, artist, recording version, and available duration before using a search result. If a verified YouTube Music result cannot be played, try another match from YouTube.
- **Linux streaming:** if FFmpeg cannot extract the audio from a video stream, try another playback source instead of opening a video window.
- **Local metadata editor:** the pencil next to Favorites opens the editor for the current local track. Saving refreshes the player and invalidates the local library index entry.
- **Player title:** long names scroll automatically in the bar instead of waiting for a manual drag.
- **Now Playing:** the album sleeve uses the shared paper edge and shadow, with space around the cover so the frame stays visible.
- **Now Playing on narrow windows:** the queue/lyrics panel takes the full width (one column, like mobile) instead of being cut off.
- **Now Playing panel:** on a narrow window the panel adds a back arrow that returns to the cover and transport.
- **Now Playing queue:** rows render in a window around the current track with generation-unique keys, and upcoming remote tracks are prefetched in the background.

## 5.3.1 — 2026-12-04 · Python 3.14 runtime in standalone binaries

### Packaging and build

- **Python 3.14 in CI and standalone binaries:** updated `build-linux`, `build-windows`, and `build-macos` in `.github/workflows/build-binaries.yml` from Python `3.12` to `3.14`, aligning release builds with the development runtime where Flet `1.1.2` and dependencies run smoothly.
- **Pinned development version:** added `.python-version` (`3.14`) so local environments stay aligned across Windows, Linux, and macOS.

## 5.3.0 — 2026-12-03 · macOS, custom title bar, automatic FFmpeg, and critical fixes

### Packaging and platforms

- **macOS Apple Silicon (`.app` / `.dmg`):** the new `build-macos` job in GitHub Actions compiles the native Rust extension (`melomaniac_native.so` with `dynamic_lookup`), builds `Melomaniac.app`, and publishes `Melomaniac-v5.3.0-macos-arm64.dmg`. Settings persist in `~/Library/Application Support/Melomaniac`, and `latest.json` includes a `macos-arm64` entry.
- **Automatic external dependencies:** install the SHA-256-verified LGPL FFmpeg build (`services/ffmpeg_installer.py`) in one click from *Downloads* or *Settings → About*, without editing `PATH` or restarting. Windows ships `zstd.exe` for delta updates out of the box, and `.deb`, `.rpm`, and pacman packages declare `ffmpeg`/`ffmpeg-free` and `zstd` dependencies.

### UI and player

- **Custom title bar:** the theme-aware title bar (`ui/shell/title_bar.py`) includes native dragging (`ft.WindowDragArea`), the logo, and minimize, maximize, and close controls.
- **Feedback and metadata editor (#7):** fixed a blank or gray view in release builds caused by `expand=True` children inside `Row(wrap=True)` (`ui/dialogs/feedback_dialog.py`, `ui/dialogs/metadata_editor.py`), with an AST regression test in `tests/test_expand_false_wrap.py`.
- **Vinyl record (#4):** fixed rotation stopping after pause or resume by keeping `AnimatedRotation` mounted with `MOTION_DISC_STOP_MS = 1`, as well as when reopening *Now Playing* or missing `on_animation_end` (`ui/player/bar_layout.py`, `ui/player/now_playing_scene.py`).
- **Onboarding:** Preferences explains automatic FFmpeg installation. Connect uses compact status chips with the full profile in the tooltip.

### Streaming and performance

- **Streaming without FFmpeg on Windows/macOS (#6):** mixed audio/video containers (`itag=18`) without FFmpeg are blocked only on Linux, where GStreamer opens a video window. Linux still shows an actionable FFmpeg error.
- **Lighter startup:** platform clients, `AuthManager`, and download paths are loaded outside the initial event loop (`d75662c`, `faee828`, `8e5ef2b`).

## 5.2.0 — 2026-11-29 · Faster local library

### Local library performance

- **Persistent thumbnails:** 96 px covers are stored in `config/local_thumbnails.json`, separate from the metadata index and bounded by entry count and bytes. Changes to the file, sidecar, thumbnail size, or version invalidate a thumbnail. With 1,000 tracks and 12 covers, the first `PlaylistDetailView` row went from 4.61 s to 1.19 s in a Flet benchmark; reopening took 0.38 s. The synthetic corpus is documented in the project notes.
- **Optional native reader:** `native/` builds a PyO3/Lofty extension that reads tags and embedded artwork in one file open. `engine/native_audio.py` loads it when available; Mutagen remains the fallback and still handles writes and WAV. In the same benchmark with 1,000 distinct covers, time to first row went from 4.84 s to 3.78 s.
- **Packaging:** Linux and Windows binaries include the extension in `_internal`; the source ZIP includes `native/` and `scripts/build_native.py`. Compilation no longer fails in Windows consoles using cp1252.

## 5.1.0 — 2026-11-28 · Spanish and English support and UI fixes

### Localization

- **i18n and language selector:** Spanish and English catalogs, `t()`/`tn()` with plural support, a Spanish fallback, and a persisted preference in Settings. Changes take effect on restart.
- **Full UI coverage:** migrated user-facing text in Home, Search, Management, Library, Downloads, Settings, the player, onboarding, dialogs, components, and shortcuts. Both catalogs contain the same 1,810 keys.
- **Service messages:** authentication, platforms, updates, and feedback use the active language. Cancellation states and split IDs are independent of their visible labels.
- **Catalog reliability:** supports regional variants (`es-CO`, `en-US`), logs load errors, and checks that both catalogs are included in binary builds.

### UI fixes

- **Management · List/Dual/Preview:** the selector and view changes no longer leave the content gray. Helpers no longer pass `expand=False`, which Flet 1.1.2 turned into an invalid `Expanded` inside `Row(wrap=True)`.
- **Transfer report:** the dialog sizes itself to its content and scrolls only when it exceeds the screen, without a fixed height or a large empty gap when there are few issues.
- **Tabs:** the underline animates on the existing control instead of rebuilding it.
- **Lyrics:** rows in the Lyrics tab no longer freeze when changing tracks.
- **Now Playing:** opening, closing, the Lyrics/Queue panel, and tabs use restrained motion and leave no orphaned tasks.
- **Segmented controls:** Export, Transfer, and the Organize fallback use the sharp Neo-Ukiyo control.
- **Settings and dialogs:** volume reuses the Neo-Ukiyo fader, the Management destination selector responds, onboarding can scroll, and Organize no longer displays an empty block.
- **Desktop:** shortcuts refresh their logo and theme when appearance changes.

### Backend and release

- **Core:** separated cancellation states and split IDs from their labels without changing data contracts.
- **Packaging:** verifies both i18n catalogs in the bundle and binaries.
- **CI:** established a stable base for calculating update deltas.

## 5.0.1 — 2026-11-28 · Critical session and public playlist fix

- **Public playlists without a session:** Apple Music respects the country in the URL, can retry fetching a public token, and reuses the initial response when it contains every track. YouTube Music supports anonymous reads and falls back to them when a session expires.
- **Browser sessions:** detects Windows Firefox profiles, including Microsoft Store installs, and diagnoses Chromium failures. With a profile selected, Settings and connection messages show only errors from that source.
- **Branding:** added an Open Graph image for the repository's GitHub social preview.

## 5.0.0 — 2026-11-27 · Local library, new identity, and signed updates

> Changes since `4.12.0`: favorites, a metadata and lyrics editor, seven Neo-Ukiyo themes, new branding, verified updates, in-app feedback, and new Linux packages.

### Updates

- **Built-in updater (`services/updater.py`, `services/update_flow.py`):** `launcher` + `versions/<v>` + `current.json` layout, binary deltas using `zstd --long=27`, per-file SHA-256 verification, hardlink staging, atomic switching, rollback, and pruning.
- **Verification:** CI signs `latest.json` with `minisign` when the signing key is configured. The app rejects updates without a valid signature. System-managed packages receive a notice only.
- **UI and release channels:** checks at startup and from Settings, with a dialog for notes and progress. Versioned installs with `zstd` can use a delta; otherwise the full package is downloaded. AppImage replacement is atomic, and Windows can use the installer if elevation is needed.
- **CI:** generates SHA-256 manifests, deltas when a base package exists, and update metadata. Upgrading from `4.12.0` to `5.0.0` is manual.

### In-app feedback

- **`F2` and Settings → About:** form with a report type (bug, idea, or question), explicit consent, and optional diagnostics with a preview of the trimmed and redacted log.
- **No GitHub account required:** a Cloudflare Worker checks proof of work and the rate limit, redacts the report, and creates an issue labeled `from-app` and with the report type.

### Packages

- **`.deb`, `.rpm`, and `melomaniac-bin` (pacman)** built with `nfpm`, installing under `/opt/melomaniac` with `/usr/bin/melomaniac`, a `.desktop` file, and an icon.
- **CI:** installs and verifies packages in Debian, Fedora, and Arch containers before release.

### Library, downloads, and metadata

- **Favorites** for tracks and playlists are saved locally, accessible from the player, shown on Home, and available as a Library filter. Cards show total duration when available.
- **Downloads** are grouped by playlist, with an active queue, completed items for the session, and a persistent option to skip existing files. Fixed queue caching, history, and detection of files already on disk.
- **Local editor** for tags, artwork, and lyrics, available from a track's Library menu. It can search LRCLIB, paste plain text or LRC, clear tags, and keep unsaved changes when part of a save fails. M4A supports genre, track number/total, and a choice of embedded lyrics format.
- Prunes the cover cache at startup and makes Library loading more robust.

### Identity, player, and accessibility

- **Neo-Ukiyo:** six dark themes and light Washi, with live switching and themes applied to the wizard. Seigaiha moves to the global background, and Grid view is removed.
- **Accessibility:** enhanced focus, independent text and interface scaling, and viewport compensation. Improved contrast, buttons, and segmented controls.
- **Playback:** resume at startup is on by default. The bar uses a cover-derived gradient and decorative CAVA-style animation without audio analysis. Vinyl rotation is easier to see in the bar, Now Playing, and onboarding.
- **Branding:** new rail logo and app, installer, and launcher icons.
- **Privacy:** a new Settings → About notice explains local data, external services, and that reports are public.

### Fixes

- Audio: streaming without FFmpeg, decimal crossfade settings, artwork sidecars for Opus/WAV, and cleanup of embedded lyrics and `.lrc` files.
- Dialogs: global state, privacy, cancellable proof of work, and scrolling for feedback and updates.
- Updates: signature handling, path validation, preservation of executable permissions, rollback, and SemVer comparison. Windows packages with `FLET_DESKTOP_FLAVOR=full`.

## 4.12.0 — 2026-11-20 · Everyday use, Neo-Ukiyo, Search, and reliable streaming

> Completes phases 1–4 of the roadmap: optional sessions, real recent playlists, the Neo-Ukiyo visual style, full queue controls, a unified **Add to playlist…** dialog, and a dedicated **Search** view. Also fixes flat download storage and streaming without a video window.

### Dedicated Search and Management

- **Search in the side rail (`ui/views/search_view.py`):** a top-level module (`Home → Search → Management → Library → Downloads → Settings`), also accessible with `Ctrl+K` and `Ctrl+1..6`. It includes Songs, Albums, and Artists tabs, album and artist details, and actions to stream, play next, queue, add to a playlist, download, save a collection in the local Library, or load in Management. Catalog search in Management remains available.
- **Unified Add to playlist… dialog (`ui/dialogs/add_to_playlist_dialog.py`):** Local is always available and can add to existing manifests under `Local > Playlists` or create a playlist. Platforms shows only accounts with active sessions.

### Playback, streaming, and queue

- **Fixed streaming without downloading (`engine/download_search.py`, `core/playback.py`, `ui/views/playlist_detail_rows.py`):** enabled for platform rows, local manifests, partially downloaded playlists, and Management. Prefers the `android` client, validates with a direct `GET` without `Range`, and extracts only audio (`ffmpeg -vn -c:a copy`) into a temporary cache (`tempfile.gettempdir()/melomaniac_stream_cache/`, cleared on exit) for formats containing video to avoid extra GStreamer windows.
- **Queue controls and performance (`core/playback.py`, `ui/player/player_bar.py`, `ui/player/player_queue.py`):** `PlayQueue.insert_next()` and `PlayerBar.play_next()` / `enqueue_track()` support local and streaming tracks. Full context menus in Management, Library, and Search. The queue separates Now Playing (pinned), Up Next (reorderable), and History. Quick queueing avoids synchronous bulk Mutagen reads (`probe_file=(idx == start_index)`) and shows immediate “Resolving audio…” feedback.

### Sessions, Library, Downloads, and onboarding

- **Recent playlists (`services/settings_store.py`, `ui/views/home_view.py`, `ui/views/library_view.py`):** persists `recent_playlists` when opening details or playing and fills Home evenly using round-robin.
- **Session-aware Library (`services/library_state.py`, `ui/views/library_view.py`):** shows platforms with an active session or a previous cache plus Local. Opens in Local without sessions and offers a discreet **+ Connect account** action.
- **Flat download storage and per-playlist export (`core/download_flow.py`, `engine/downloader.py`, `services/settings_store.py`, `ui/views/playlist_detail_view.py`):** all downloads go to the configured folder without playlist subfolders. Changing the download folder keeps the previous one in `local_folders`. The new **Export audio** action copies only downloaded tracks to a chosen folder, numbered in playlist order.
- **Clearer onboarding (`ui/setup/onboarding.py`):** explains what works without an account, what needs a session, and the two options: browser sessions in memory or manual credentials under `config/`.

### Neo-Ukiyo styling and UI polish

- **Neo-Ukiyo controls (`ui/player/bar_layout.py`, `ui/player/now_playing_scene.py`, `ui/components/widgets.py`):** added a rectangular volume fader (`NeoVolumeFader`), `app_segmented_toggle()` with `RADIUS_SHARP` in Organize, Catalog, Search, and the List/Dual/Preview selector, optional Seigaiha on the rail header, and a bottom-right `notify()` toast with `persist=False` and a bounded duration.
- **New Organize dialog (`ui/dialogs/organize_panel.py`):** two exclusive modes, sorting the list or grouping scattered tracks, with a one-line live summary and no hardcoded fonts.
- **`ascii-reveal` skeletons (`ui/components/skeletons.py`, `ui/shell/main_ui.py`):** a deterministic diagonal sweep over three `TextSpan` elements with one shared loop respecting `reduce_motion`. The catalog closes automatically when loading a playlist.

## 4.11.1 — 2026-11-18 · Transfer, matching, download, and onboarding reliability

> Maintenance release covering concurrency, cross-platform matching, downloads, Library streaming, and onboarding session detection since `4.11.0`.

### Transfers, matching, and platforms

- **Fixed session and destination during transfer (`AppState` / `TransferRunner`):** prevents reentry and blocks `load_playlist`, `load_local_tracks`, `merge_sources`, and `reset_session` while `transfer_state == RUNNING`; captures destination, selection, and title when `transfer_playlist` starts and dispatches `_progress` in `load_playlist` to the event loop with `call_soon_threadsafe`.
- **Matching thresholds and validation (`engine/match.py`):** `_fuzzy_flags_elastic` flags `low_confidence` below `85%`, including the `40–69` band with no rescue. `_transfer_one` rejects local tracks below `85%` even on cache hits rather than sending them to `create_playlist`. `validar_match` removes the L0 bypass, requires a nonempty title and artist at L1, and checks `_LETHAL_WORDS` before L1. `score_spotify_match` ignores the duration delta if either duration is missing, and YouTube/Spotify fetchers fill in `duration_ms`.
- **Rate limits, authentication, and verification:** YouTube and Spotify hunters map `429/423` to `RateLimitError`. Results after `asyncio.gather` are checked to abort on the first `RateLimitError` or `401/403` without creating partial playlists. `_am_request` fails fast on `429` and delegates cooldown to `CircuitBreaker`; `_apple_playlist_total` and `_am_delete` propagate `RateLimitError`/`AppleAuthError`. `CircuitBreaker.trip()` is thread-safe from `to_thread` and expires on a timer.
- **Partial batches, ISRC, and reports:** `_sp_add_tracks` continues remaining batches after non-429 failures, and `_sp_create` includes `playlist_id`/`confirmed_ids`/`pending_ids`. Apple prelookup uses `normalize_isrc`; the `TRANSFER_MAX_CONSECUTIVE_ERRORS` streak covers only network errors, timeouts, and 5xx responses. `dest_ids` are deduplicated with one-to-many ID mapping, and YouTube reports `verification_pending` (“Pending”) if verification fails after creation.

### Playback, downloads, and Library

- **Full-playlist streaming and Library refresh:** `PlayQueue` and `PlayerBar` can continuously stream remote playlists without downloading. `LibraryView` refreshes automatically when downloads finish.
- **Parallel downloads and local index:** `download_audio` serializes by `(target_dir, stem)` and cleans temporary files from stopped processes. Direct YouTube URLs also enforce live and maximum-duration filters. `resume_downloads()` clears `download_paused` after the previous session closes. The pre-download lookup in `download_flow` respects the requested format, propagates `source_path` to aliases, and reads `LocalIndex.snapshot_files()` under `RLock`.

### Onboarding and sessions

- **Spotify detection and live feedback:** `spotify_candidates` and `SpotifyClient` accept active sessions with `sp_dc` alone. The Connect platforms step in `OnboardingView` displays detected session status live. `ConfigWizard` shows “Checking browser session…” during the initial preflight and refreshes when it finishes. `_restore_key_handler` compares the installed reference with `==` when restoring global shortcuts.

### Settings, live lyrics, caching, and UI stability

- **`settings_store` concurrency and preferred browser:** `_LOCK` protects all read-modify-write setters end to end (`set_download_dir`, `add_local_folder`, `remove_local_folder`, `set_volume`, `set_download_format`, `set_preferred_browser`, `_set_choice`, `reset_settings`). `browser_session` calls `get_preferred_browser()` when ordering candidates, and `ConfigView` updates clients live.
- **Live lyrics and caches:** `LyricsPane` subscribes to `settings_store`, clears its cache and reloads the active track when the provider changes or lyrics are turned off, and unsubscribes in `dispose()`. `MusicApiService` retains playlist refresh tasks in `_playlist_refresh_tasks` and sets `PlaylistMeta.from_stale_cache`. `cover_warmer` retains its tasks and marks only successfully downloaded artwork in `_done`.
- **Downloads and UI stability:** `download_flow` sets `item["percent"]` on the `asyncio` loop through `call_soon_threadsafe`; clicking the destination card without a playlist displays a notice; `spawn_task` retains references to async tasks launched from `ui/`.
- **Per-platform browser selection and launching:** `settings_store` supports overrides of `preferred_browser` per platform (`__global__`, `__auto__`, or a specific browser). `ConfigWizard` persists the selector on **Save and apply**. **Open and sign in** uses the chosen browser via `open_in_preferred_browser` / `resolve_browser_launch_command`, falling back to the system browser if unavailable or launch fails. `browser_session._order_candidates` strictly honors the installed preference, including for `apple_candidates`, and tries other candidates only if the configured browser is not detected.

## 4.11.0 — 2026-11-17 · Listening Room, Now Playing, lyrics, streaming, and caching

> Completes the **Listening Room** visual migration and introduces Home, a redesigned Library, eight Settings sections, synced lyrics, the Now Playing scene, streaming without downloads, crossfade, and persistent playlist and artwork caches, along with stability and lifecycle fixes since `4.10.0`.

### Listening Room interface, Home, and navigation

- **Visual style and canonical tokens:** views, dialogs, cards, and the player bar now use `ui/theme/tokens.py`: sharp `RADIUS_SHARP` corners, paper relief, warm text, square `app_switch`, hanko seal, and a bounded ASCII skeleton reveal that respects `reduce_motion`.
- **Side rail and Home:** collapsible rail (`68/220 px`) and a new **Home** view (`ui/views/home_view.py`) with quick actions, last track, and playback resume. Region-based focus and keyboard shortcuts (`Ctrl+K`, `/`, `Q`, `M`, `Space`, `Esc`) do not interfere with text entry.
- **Reorganized Management:** source, destination, and primary actions share the sidebar. **Merge playlists** is available in the empty (`IDLE`) state. The **Post-mortem** dialog displays actual failure reasons, opens directly from **View details**, and exports JSON to `config/transfer_reports/`.
- **Onboarding:** refreshed welcome flow with a record/constellation background that respects focus and reduced motion, plus an updated playback, streaming, and crossfade step.

### Playback, Now Playing, lyrics, and streaming

- **Now Playing (`NowPlayingScene`):** full-screen view opened by clicking the player thumbnail. It includes a spinning record, cover-derived OLED tint, a hideable Queue/Lyrics panel (`scene_right_panel_open`), and local artwork re-extracted at high resolution.
- **Synced lyrics:** `LRCLIB` backend, `.lrc` parser, optional lyrics export or embedding when downloading (`.lrc` and tags), and a live Lyrics tab in the side panel and scene. Obsolete lookups are invalidated when the track changes.
- **Streaming without downloads (`yt-dlp`):** available from remote tracks' context menus in Library and Management (`SongRow`), with candidate checks, rejection of live streams and long videos, URL expiry detection (`expire=` / TTL), and re-resolution when starting fails or tracks are clicked quickly.
- **Crossfade and resume at startup:** true two-deck crossfade (`0–3 s`); pause and stop silence both decks, the playback ticker continues after automatic crossfades, the final track is not cut short, and the last local track and position are restored safely.

### Library, Settings, and caches

- **Library:** 160 px cards with *obi* spines, instant playlist search, and title/artist/album search within a playlist or local folder (`PlaylistDetailView`). Filters (With tracks, 100+ tracks, Synced today) reset on source change. Local has Folders and Playlists tabs, and shelf sorting (Recent, A to Z, Z to A) persists across Library and Settings.
- **Persistent playlist and artwork caches:** `services/playlist_cache.py` caches platform playlists (600 s TTL, 200-file cap) using stale-while-revalidate. `services/cover_cache.py` and `services/cover_warmer.py` memoize the on-disk artwork index and prefetch in the background.
- **Eight Settings sections:** Connections, Playback, Downloads, Library, Accessibility, Appearance, Data, and About, with `settings_store` cached in memory to avoid repeated UI-thread I/O. An optional startup notice checks GitHub for new releases.

### Downloads

- **Queue lifecycle:** queueing while paused or just after cancelling starts a new session. Previously, the closing session marked unattempted tracks as paused or cancelled and overwrote the next session's state and events. The new queue inherits a user-initiated pause.
- **Per-track context:** format, folder, playlist, and platform are stored for each track and grouped before requeueing. Resuming or retrying mixed playlists now sends tracks to their own destinations.
- **Duplicate track objects:** when a refreshed detail view produces another `Track` for the same song, the shared download now propagates `source_path` to it so it can play.
- **Playlist manifest:** written once when the session closes instead of once per track, avoiding synchronous UI-thread I/O and O(n²) writes. Removed the dead branch of `_run_downloads` that repeated session initialization.
- **Batch actions:** Play and Download on a multi-selection check the file with `os.path.isfile`; `_has_file_by_id` could treat a deleted file as present.

### Playback, artwork, and caching

- **Platform playlist cache:** `services/playlist_cache.py` stores metadata and tracks in `config/playlist_cache/` (600 s TTL, 200-file cap with oldest entries pruned). Reopening within the TTL avoids API pagination. Stale entries are served immediately and refreshed in the background; if refresh fails, the previous copy is kept. Library sync fetches with `use_cache=False` to avoid an outdated manifest.
- **Persistent, sharp artwork:** `services/cover_cache.py` memoizes the index by file and mtime and exposes cached data URIs; `services/cover_warmer.py` downloads missing artwork in the background. Large thumbnails (≥96 px) request `=s1000` from Google's CDN and use local data URIs where available. Small rows keep the 120 px bitmap to limit traffic. Now Playing re-extracts high-resolution artwork from local audio rather than enlarging the 96 px row image.
- **Now Playing layout:** removed the duplicate player-bar button; the thumbnail still opens it. The left column is 540 px, the cover 340 px, and the right column 680 px. A button beside volume toggles Lyrics and Queue and persists as `scene_right_panel_open` (visible by default).
- **Queue artwork:** queue rows show a 40 px cover like other lists.

## 4.10.0 — 2026-11-13 · Management block 2, Flet 1.1.2, modular architecture, and cross-library detection

> Consolidates **Block 2 — Management workflows** (`2.1`–`2.11`), Management UX polish (`3.5`), the move to **Flet `1.1.2`**, UI/core/services composition, the `D26` side queue, performance work, and cross-library detection to prevent duplicate downloads.
>
> **Versioning note:** this block briefly shipped as `5.0.0` and was renumbered to `4.10.0` the same day. The `v5.0.0` tag and release were deleted (0 downloads) and republished as `v4.10.0`. The rule is one minor version per block, with no intermediate patch releases.

### Management workflows and workspace (Block 2 + 3.5)

- **Library selector, contextual actions, and destination dialog:** Management replaces the always-visible ID/URL field and sidebar destination lock with a platform playlist selector (`_playlist_pick`, with manual entry under Advanced), a transfer dialog with destination selection and a live session preflight (`ui/dialogs/transfer_dialog.py`), and a toolbar above the table (Transfer, Organize, Split, Reorganize, Download, Export) that hides when no playlist is loaded.
- **Merge and export to platforms:** `merge_playlists` and `AppState.merge_sources` combine platform playlists, local folders, or manifests with cascading deduplication (`ISRC → ID → title/artist/duration`) from `ui/dialogs/merge_dialog.py` via the header's Merge button. `add_tracks_to_playlist` and `ui/dialogs/export_dialog.py` can add songs or export local folders and lists directly to YouTube Music, Apple Music, or Spotify playlists.
- **Catalog search in Management:** per-platform `search_catalog`, `fetch_album_tracks`, and `fetch_artist_overview` power `ui/shell/catalog_panel.py` with Songs, Albums, and Artists tabs for browsing and adding tracks.

### Library, downloads, and cross-library detection

- **Manifests without downloads and detail actions:** `engine/local_manifests.py` imports platform playlists into Local without audio, preserving order and artwork. `PlaylistDetailView` adds on-demand context menus (`ui/components/context_menu.py`), multi-select, contextual shuffle (`PlayQueue.shuffle_from_context`), and missing-track recovery (`ui/views/download_recovery.py`).
- **Cross-library detection and manifest contract:** `match_tracks_against_library` (`services/local_index.py`) searches the track's folder, sibling downloaded playlists, and indexed local folders. A guard in `core/download_flow.py` skips tracks already on disk, and `_write_download_manifest` keeps external entries with an empty `path` so `playlist.json` does not contain paths from other folders.
- **Download completion and artwork:** fixed a false error when pausing downloads, preserved the exact artwork when removing manifests, and hid internal URL/source fields in alternative candidates.

### UI, Flet 1.1.2, and performance

- **Flet `1.1.2` migration and keyboard support:** moved `flet`, `flet-desktop`, `flet-cli`, and `flet-audio` to `1.1.2` (`FLET_DESKTOP_FLAVOR="full"` on Linux), adopted `Theme.input_decoration_theme`, native dialog constraints, `Dropdown.on_select`, and `ui/shell/keymap.py`. Linux onboarding uses `NO_AT_BRIDGE=1` to avoid AT-SPI startup stalls.
- **Push-style queue panel (`D26`) and fixed-size Library cards:** `PlayerQueuePanel` (`ui/player/player_queue.py`) animates the root `Row`'s third child (`0 ↔ PLAYER_QUEUE_W`), provides Queue/Lyrics tabs, and hides Management's Album column when open. The Library uses fixed `160 px` cards and preserves the source selection when returning from details.
- **Responsiveness and loop stability:** `_schedule_state_render` dispatches to the main loop with `call_soon_threadsafe`. Context menus share one on-demand overlay; hidden redraws and global `page.update()` calls were removed. Caches Spotify's TOTP fallback, virtualizes lists using `item_extent=ITEM_H`, and removes expensive hover, scale, and tooltip effects from repeated rows.
- **Form polish:** secondary and tertiary sort labels in `organize_panel.py` and a “Session saved” indicator for `sp_dc`/`sp_key` in the credentials wizard.

### Modular architecture

- **Composition and separation of layers:** `engine/` and `services/` no longer depend on `core.transfer`. `MusicApiService` and `AppState` moved from mixins to composition (`services/platforms/`, `TransferRunner`, `DownloadRunner`). `ui/` was split into `theme/`, `components/`, `player/`, `setup/`, `dialogs/`, `views/`, and `shell/`. The bilingual architecture docs were updated, and the `unittest` suite reached 133 tests.

## 4.9.0 — 2026-11-08 · Phosphor Icons and reliability block 1

> Completes **Block 1 — Reliability** (1.1–1.11) and the Phosphor Icons migration already on `main`. Pending work from blocks 2–5 is outside this release.

### Visual identity

- **Phosphor Icons migration:** `ui/icons.py` centralizes Phosphor 2.1.2 glyphs in `PIcons`; `ui/fonts.py` registers `Phosphor` and `Phosphor Fill`. Migrated the welcome flow, rail, player, Settings and report panels, lists, Library, and Downloads, and disabled the native Material splash. `app_icon` and `app_icon_button` normalize glyph geometry and button padding.
- **Panel motion:** the playback queue uses a sliding overlay (`offset`/opacity) instead of animating its width inside the `Row`, so opening it no longer resizes lists or the Library grid. The rail collapses using clipped width and opacity for labels. Library cards keep their fixed size in each grid cell.

### Reliability

- **1.1 Session validation before transfer:** `auth_session_ok` starts as `None` (unverified) instead of `True`, and icons distinguish unverified from expired sessions. `_on_transfer` performs a real destination preflight (`check_sessions`) after checking selection and splits and blocks with an actionable message if the session fails.
- **1.2 Mutagen metadata:** missing track artists are derived from `album_artist` or the `Artist - Title` filename rather than written empty. Verified MP3, M4A, Opus, FLAC, and WAV; Opus and WAV keep their `cover.jpg` sidecar.
- **1.3 Square artwork first:** YouTube video thumbnails (`i.ytimg.com`, `img.youtube.com`) are recognized by host and path and no longer used as a fallback when album art exists. `_resolve_artwork` also validates image size.
- **1.4 Cropping bars:** `normalize_cover` identifies letterboxing and pillarboxing and crops only the uniform border, with per-axis limits (12 px tolerance, 30% maximum) and a guard against cropping completely uniform images. This runs before the square-image branch, so square images with internal bars are fixed too.
- **1.5 Refresh existing artwork:** Settings shows how many covers would change, groups them by source, and asks before overwriting. `write_cover` writes artwork without relying on other metadata.
- **1.6 Better yt-dlp selection:** uses `ytsearch5`, filters live streams and videos longer than 20 minutes, and ranks by title/artist similarity and duration instead of choosing the first result. Automatic resolution and manual search share the ranking.
- **1.7 Preserve playlists, order, and artwork:** each downloaded playlist gets a subfolder with `playlist.json` containing name, platform, original order, and track paths. Library shows these as downloaded playlists in Local and opens them in manifest order.
- **1.8 Real download pause:** pausing stops the active track. Since yt-dlp has no native pause, the progress hook aborts, preserves the `.part` file, and resumes with `continuedl`. The UI shows “Paused · N pending” and switches between Pause and Resume.
- **1.9 Local library performance:** persistent `config/local_index.json` keyed by `path + mtime + size`, cover caching per folder, and detail scanning in a worker. Card counts stop at 150 files. With 300 files, the first read took 0.571 s and the second 0.014 s.
- **1.10 Library selection animation:** playlist rows restore `scale` and `opacity` in `finally` and release the task when finished. Changing views during the animation no longer leaves the row shrunken.
- **1.11 Download results panel:** groups downloaded, skipped, failed, and missing tracks with format, duration, path, and reason. Failed and unattempted tracks can be searched again on YouTube, with five candidates and their durations, or retried in another container.

## 4.8.2 — 2026-11-06 · Guided welcome, source ZIP, and standalone packages

- **First-run welcome:** full-screen overlay (`ui/onboarding.py`, steps in `ONBOARDING_STEPS`, background in `ui/onboarding_bg.py`) with seven steps: welcome, Management, Library/Downloads, preferences, system and updates, connect platforms, and done. Completion saves `onboarding_done` in `config/settings.json`; Settings can reopen the guide.
- **Desktop integration and shortcuts (`services/desktop_integration.py`):** creates and installs `.desktop` launchers on Linux (`$XDG_DATA_HOME/applications` and hicolor icons) and `.lnk` shortcuts on Windows. It distinguishes AppImage (`$APPIMAGE`), binary packages, Inno Setup (preserving shortcuts on update), and portable ZIPs. Startup (`app.py`) silently updates the launcher when the executable path changes, only in packaged builds.
- **Update checks (`services/update_checker.py`):** queries GitHub Releases from Settings and shows instructions appropriate to the package type.
- **Portable source ZIP:** `scripts/build_release_bundle.py` builds `Melomaniac-vX.Y.Z.zip` with the `run.sh`/`run.bat` launchers for any version.
- **Standalone Linux and Windows builds in CI:** `scripts/build_linux.py` (PyInstaller and appimagetool) produces AppImage and `tar.gz`. `scripts/windows/installer.iss` (Inno Setup) and `python -m flet_cli.cli pack` produce the Windows installer and ZIP. `.github/workflows/build-binaries.yml` builds and attaches them on `v*` tags; GitHub shows each asset SHA-256 without a separate `.txt` file. Packaging uses `python -m flet_cli.cli pack` with `flet-cli==1.0.5` pinned in `requirements.txt`. For frozen builds, `services/authentication.py` stores `CONFIG_DIR` outside the installation (`$XDG_CONFIG_HOME/melomaniac` on Linux, `%APPDATA%\Melomaniac` on Windows), retaining portable mode with writable `config/` or `portable.flag`.

## 4.8.0 — 2026-10-29 · Integrated player, browser sessions, and MPRIS

> Consolidated development version with a native audio player, in-memory browser sessions, and desktop D-Bus/MPRIS integration. Previous tag: `v4.6.0`.

- **One-click launchers:** `run.bat` (Windows) and `run.sh` (Linux/macOS) check Python, create `.venv`, install dependencies, and launch the app in one step.
- **Integrated audio player:** persistent `PlayerBar` with `flet-audio` 1.0.5 (`FLET_DESKTOP_FLAVOR=full`), reorderable `PlayQueue`, and `PlayerQueuePanel`. Plays FLAC, MP3, M4A, Opus, and WAV. Persists volume, mute, shuffle, and repeat modes.
- **Linux MPRIS (D-Bus):** `services/mpris_service.py` (`org.mpris.MediaPlayer2.melomaniac`) serves the standard `MediaPlayer2` and `Player` interfaces for media keys and desktop widgets (Caelestia/Quickshell, playerctl, Waybar, GNOME/KDE). Includes `Seeked`, state sync, transport methods, and local artwork conversion from data URIs to cached files at `config/cover_cache/embedded_{hash}.jpg` (`file:///...`).
- **In-memory browser session (Plan A):** `services/browser_session.py` resolves active YouTube Music and Spotify sessions from Firefox (an in-memory copy of `cookies.sqlite`) or Chromium via `yt-dlp`, without manual cookie exports or writing `SAPISIDHASH` or sensitive credentials to disk.
- **Settings and artwork:** `ui/config_view.py` configures downloads, destination folders, and cover caching. `services/covers.py` resolves album art with a dedicated circuit breaker and atomic cache.
- **Library and Management:** Create playlist from a local folder's Library detail, compact source selector, and direct per-track playback in Library and Downloads.

## 4.7.0 — 2026-10-25 · Audio downloads and Library improvements

> Development version consolidating commits after `v4.6.0`.

- Downloads: new `yt-dlp` audio queue resolves tracks on YouTube, extracts audio, writes metadata and covers, and supports MP3, M4A, Opus, FLAC, and WAV. The UI shows progress and results and supports cancellation.
- Downloads: FFmpeg preflight. Without `ffmpeg` on `PATH`, the queue stops with an actionable banner and disabled download button instead of failing each track. `DownloadResult.code` exposes `NO_FFMPEG`.
- Artwork: new album-level resolution in `services/covers.py` using `services/cover_cache.py`. Tries platform art (with higher-resolution YouTube CDN URLs), ISRC via MusicBrainz/CAA, iTunes, and Deezer, validating artist and album to avoid namesakes. One lookup per `album_artist|album|year`.
- Artwork: normalizes to square 800 px JPEG. Pads nonsquare images with a neutral background rather than cropping; 16:9 YouTube thumbnails are no longer used as artwork.
- Artwork: `read_cover` reads APIC from any real MP3, not just objects already loaded as `ID3`. `write_cover_sidecar` writes `cover.jpg` for Opus and WAV, where embedded artwork is unreliable.
- Downloads: skipped state for files that already exist, an `OK / Failed / Skipped` summary, and format persistence in `settings.json`.
- Settings: the fourth rail destination is now functional. Controls download format, online artwork, destination folder, and artwork cache cleanup. The gear still opens the credentials wizard.
- Downloads reuse YouTube Music `source_url` and the existing in-memory session when cookies are needed. No `cookies.txt`, integrated player, or automatic cache pruning in this release.
- YouTube Music: stabilizes preflight and session refresh and fixes Library loading when a server returns the sign-in page.
- Spotify: reduces blocking during Library sync by deferring details and applying a timeout per page.
- Design: tested `#3B5AFF`, `#214AFF`, and `#1B4CB6`; restored the original `#4F8BFF` accent.
- Dependencies: aligns `flet`, `flet-desktop`, and `flet-audio` at `1.0.5` and adds `yt-dlp`.
- Player: creates `flet_audio.Audio` on first playback, always with `src`. With no source, Dart `update()` threw `Audio must have "src" specified`, leaving the bar at `0:00 / 0:00` and the service unusable. `play` errors now appear in Console.
- Desktop: `app.py` sets `FLET_DESKTOP_FLAVOR=full` before launching the client. The default Linux `light` flavor lacks the audio plugin and caused silent playback failures.
- Library and artwork: provider order depends on the source. Apple Music and Spotify use their square covers; YouTube CDN URLs fall behind iTunes/Deezer because they return video thumbnails rather than album covers.
- Artwork: row, card, and detail thumbnails receive their box size (`_thumb_content_for(..., box=N)`). `ft.Image` lacks `alignment` in Flet 1.0.5, which could leave unexpectedly sized images off-center.
- Library: compact one-row source selector with four segments (YouTube / Apple / Spotify / Local) replaces long labels that wrapped into three rows.
- Library: **Create playlist** in local folder details loads tracks into Management as a Local File source, ready to choose a destination and transfer.
- Settings: uses the same layout as Downloads (16 px padding, fixed header, divider), with the destination folder visible on first render.

## 4.6.0 — 2026-10-23 · Deduplicated search, Cyrillic variants, and early cancellation

> Consolidates the untagged `4.5.2` development version and subsequent changes. Previous tag: `v4.5.1`.

- Search: `SingleFlight` deduplicates equivalent concurrent tracks by platform, cleaned metadata, duration, explicit flag, and ISRC. Errors are not cached, and cancelling a follower does not cancel the leader.
- Matching: adds Cyrillic transliteration (Russian, Ukrainian, Belarusian, and Serbian) and title-only fallback. Keeps the best result and continues only when there is no match or it has `needs_review`.
- Cache: `search_cache.json` is saved every `SEARCH_CACHE_FLUSH_EVERY=25` entries and on transfer completion rather than after each track.
- Reliability: aborts after `TRANSFER_MAX_CONSECUTIVE_ERRORS=8` consecutive network errors. Unprocessed tracks stay `pending` and are reported as interrupted. Transient failures are no longer stored as `not_found`.
- Consolidates `4.5.2`: final report with alternatives, floating rail, playlist ID/URL normalization, parallel Apple pagination, Flet 1.0.1 migration, and Library/Spotify fixes.

### Commits since v4.5.1

- `a3744c4` fix: delete Spotify playlists using the correct ID
- `4f8efab` fix: normalize playlist IDs and URLs
- `03c3980` docs: document the floating rail and next steps
- `65ecc69` feat(ui): add a collapsible floating rail with Settings at the bottom
- `483a108` fix: remember resolved alternatives in the search cache
- `8e24020` fix: speed up Spotify inserts and adjust the report UI
- `95fd270` perf: optimize UI rendering and batch operations
- `a02b392` Update documentation and design specifications for Melomaniac v4.5.2
- `4f4784f` feat: final report with alternative search and Apple verification
- `040bbe2` fix: resolve Library issues with Spotify and Apple Music
- `536de83` chore: keep AGENTS.md local and ignored
- `9a98fbc` chore: update gitignore
- `06fa308` chore: bump 4.5.1 -> 4.5.2
- `bde17a3` docs: add AGENTS.md with project rules
- `a0247d6` chore: move from Flet 0.86.5 to 1.0.1 and ignore opencode.json
- `f132995` fix(ui): migrate to Flet 1.0 with canonical input_border and fix the missing song_row import
- `8f939dc` fix(library): align skeletons with Home; fix album metadata, scale, Apple count, Spotify constructor, and launch_url
- `bff3cff` fix: use PopupMenuItem content= instead of text= (Flet 0.86) and put Edit in a separate outlined button
- `11fc6d0` feat: split preview popup, per-split transfer with save/next, and expandable editing with apply/revert
- `c5ca5e3` fix: improve Split UI, logic, and experience

## 4.5.2 — 2026-10-05 · F6 and Flet 1.0 migration

> Documented development version; there was no `v4.5.2` tag. Its changes are included in `4.6.0`.

- Migrated to `flet==1.0.1`: canonical `input_border()` helper in `ui/widgets.py`, `Icon.name` → `Icon.icon`, and native `icon=` for `PopupMenuButton`.
- Fixed a `NameError` in `_sync_list_view` caused by a missing `input_border` import in `ui/song_row.py`.

- Refined List, Dual, and Preview views, responsive skeletons, and `NavigationRail`.
- 2026-10-22: floating docked navigation rail (`68 px` collapsed / `220 px` expanded) with Management in place of Home, Settings at the bottom, smoothly animated labels, and shared radii for inputs, buttons, and dialogs.
- 2026-10-22: normalized playlist IDs and URLs (`spotify:playlist:<id>` and Spotify/Apple/YouTube web links) for loading, creating, inserting, and deleting. Fixed the duplicate Spotify prefix on manual insertion and the Open playlist URL. Loading accepts either an ID or a URL.
- 2026-10-22: fixed Spotify playlist deletion. `PrivatePlaylist.delete_playlist()` takes no arguments; the object is constructed with the ID. Verified by creating and deleting a temporary playlist.
- Improved Organize/Split with per-split previews, sequential transfer per split, and apply/revert. The UI at this point has no scope selector and `platform` is not a sort criterion.
- Fixed Library skeletons, album metadata, Apple Music counts, Spotify initialization, and external URL opening. Downloads remained in development.
- Migrated to Flet 1.0.1 and fixed control compatibility, including `PopupMenuItem`.
- Updated local `AGENTS.md` rules, `.gitignore`, and bilingual documentation to reflect the current state.
- Documented `4.5.2` as the current development version.
- 2026-10-16: resolved Spotify and Apple Music Library issues.
- 2026-10-22: Apple Music moved to `httpx.Client`. Playlists over 100 tracks paginate by `offset` in parallel (`APPLE_PAGE_WORKERS=5`) and reuse the first `include=tracks` page. Reading 1,022 tracks dropped from 8.5 s to 2.1 s with identical results and order. YouTube Music retains `requests` because `ytmusicapi` requires `requests.Session`.
- 2026-10-22: the transfer completion report is always visible (`ui/transfer_report.py`) and shows name, description, confirmed tracks, elapsed time, and grouped misses (`not_found`, `revision`, `api_rejected`, `error`). Users can edit queries and insert alternatives into the newly created playlist. History is append-only in `config/transfer_history.jsonl`.
- 2026-10-22: Apple verifies the created playlist (`_am_playlist_track_ids`) and returns the actual rejected IDs. Catalog playlists without `meta.total` paginate in waves until the first incomplete page.
- 2026-10-22: removed unused `spotipy`, `pymemcache`, and `fonttools` from `requirements.txt`.
- 2026-10-23: applied patterns from external research without copying code: search singleflight in `MusicApiService.search_with_fallback` (keyed by platform, cleaned metadata, duration, explicit flag, and ISRC), batched `search_cache.json` saves (`SEARCH_CACHE_FLUSH_EVERY=25`) with a final flush, Cyrillic transliteration and title-only fallback with best-result ranking, and early cancellation after eight consecutive network errors (`TRANSFER_MAX_CONSECUTIVE_ERRORS=8`) without caching transient errors as `not_found`. Verified with `compileall` and ad hoc tests; measurement with real playlists was pending.

## 4.0.0 — 2026-09-19 · Local export, configurable order, and navigation groundwork

- **BREAKING:** bumped SemVer to `4.0.0` for architectural changes: ordered export/import, local destination, groundwork for Rail/Tabs/Drawer, and dual Organize/Split views. The visible name is now **Melomaniac**, without the Pass suffix.
- `engine/parsers.py`: added `order="artist-title"|"title-artist"` to `_parse_local_line/_parse_csv/_parse_wpl/parse_local_playlist`, with correct NFC handling and positional fallback; `artist-title` remains the TuneMyMusic-compatible default.
- New `engine/exporters.py` mirrors the parsers: `export_tracks`/`default_export_path` use `pathlib` and `FilePicker.save_file`, support TXT/CSV/M3U8/XSPF, choose headers by order, sanitize filenames, and include ISRC in XSPF.
- `core/config.py`: added `EXPORT_DEST_LABEL`, `EXPORT_FORMATS/ORDERS`, and `DEFAULT_EXPORT_ORDER/FORMAT`.
- `core/state.py`: added `local_parse_order/local_export_order/local_export_format/local_export_dir` to `AppState`.
- `ui/main_ui.py`: local file export destination in the dropdown, dynamic Transfer ↔ Export button, Paste Text and Name playlist dialogs with a `SegmentedButton` for order, and `_open_export_dialog` with format, order, path, and `FilePicker`.
- Updated `ARCHITECTURE.md`, `README.md`, and module headers to `v4.0.0`.

## 4.0.0 — 2026-09-16 · Documentation update

- Aligned both READMEs with audio import and Mutagen metadata, availability scanning, caching, concurrency limits, and per-platform batching.
- Updated both architecture documents to reflect how `AppState`, `MusicApiService`, `AuthManager`, and the UI are composed.
- Documented Spotify playlist descriptions, ISRC resolution in Apple Music, and supported local formats.

## 4.0.0 — 2026-09-09

- Added playlist name and description editing before a transfer.
- Showed the album as metadata on each track row.
- Fixed the metadata modal: the backdrop is now a direct child of the root `Stack`, handles `on_click` directly, and uses `ink=False`.
- Reorganized runtime configuration under `config/` and moved authentication, audio metadata, and resilience code into their respective packages.
- Kept the project version aligned at `4.0.0`.
- Added unit tests for ISRC, Mutagen, and Apple Music. UI validation remained manual.
