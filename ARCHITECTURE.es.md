# Melomaniac v5.15.1 - Arquitectura

[← README](README.es.md) · [English](ARCHITECTURE.md) · [Diseño](DESIGN.es.md) · [Cambios](CHANGELOG.es.md)

Melomaniac separa la interfaz Flet, el estado de la aplicación, los servicios de plataforma y el motor de normalización/matching. La versión actual integra YouTube Music, Apple Music y Spotify con archivos/texto locales, Biblioteca local, reproducción de audio y streaming de pistas compatibles.

Este documento describe el código de `5.15.1` (escritorio y la app de Android). Consulta `APP_VERSION` en [`core/config.py`](core/config.py) para la versión actual de la app, y el [changelog](CHANGELOG.es.md) y las [notas de versión](RELEASE_NOTES.es.md) para los cambios por versión.

## Capas y dependencias

```text
app.py
├── AppState                 # estado reactivo, progreso y transferencia
├── MusicApiService          # APIs, caché, sesiones y creación de playlists
├── AuthManager              # pre-flight, wizard y hot reload
└── PlaylistManagerUI        # Flet, navegación, eventos y telemetría
    └── LibraryState         # sincronización/caché de metadatos de Biblioteca

ui ───────> core / engine / services
core ─────> engine / services (authentication, circuit_breaker; covers y settings_store en import perezoso)
services ─> core / engine
engine ───> core (models, config); services.browser_session solo en import perezoso
```

La composición real en `app.py` es:

```python
state = AppState(service=None)
service = MusicApiService(state.cb)
state.service = service
ui = PlaylistManagerUI(page, state)
auth_manager = AuthManager(page, service, state)
ui.auth_manager = auth_manager
service.auth_manager = auth_manager
```

`AppState` crea los circuit breakers una sola vez y los comparte con `MusicApiService`. Así, las operaciones de carga, búsqueda y creación usan el mismo cooldown por plataforma.

`LibraryState` es un estado separado de transferencias. `PlaylistManagerUI` lo crea para Biblioteca y `app.py` inyecta el `MusicApiService` real; la Biblioteca conserva resúmenes de playlists por plataforma, mientras el detalle carga las canciones bajo demanda.

## Estructura

```text
Melomaniac/
├── app.py                         # Entrada, composición y ciclo de vida
├── scripts/launchers/             # run.sh / run.bat: respaldo para desarrollo y último recurso
├── config/                        # Runtime ignorado por Git (credenciales, ajustes, cachés)
├── core/
│   ├── availability.py            # Escaneo lazy y precarga ISRC de Apple
│   ├── cache.py                   # make_cache_key y compatibilidad legacy
│   ├── config.py                  # Plataformas, límites y tamaños de lote
│   ├── flow.py                    # Perfil de Flow y recomendaciones reproducibles
│   ├── insights.py                # Actividad, historial de escucha y estadísticas
│   ├── library_models.py          # PlaylistSummary, LibrarySnapshot y estado
│   ├── library_store.py           # Persistencia atómica de metadatos locales
│   ├── models.py                  # Track, PlaylistMeta, SearchResult, enums
│   ├── playback.py                # Cola PlayQueue, audio y modos repeat/shuffle
│   ├── playlist_sync.py           # Diferencia por ocurrencia y seguimientos incrementales
│   ├── sync_adapters.py           # Adaptadores para MusicApiService y el almacén local
│   ├── sync_runtime.py            # Ejecuciones al abrir, bajo demanda y por temporizador
│   ├── sync_store.py              # Vínculos y altas pendientes en el diario de trabajos
│   ├── download_flow.py           # DownloadRunner: cola yt-dlp, pausa y reintentos
│   ├── state.py                   # AppState y flujo BLoC/Observer
│   ├── transfer.py                # Reporte de transferencia y búsqueda con rate limit
│   └── transfer_flow.py           # TransferRunner: búsqueda, creación y verificación
├── engine/
│   ├── audio_metadata.py          # Tags de audio con Mutagen
│   ├── covers.py                  # Normalización de carátulas a 800 px cuadrados
│   ├── download_cookies.py        # Cookie jar en memoria para yt-dlp
│   ├── download_search.py         # Búsqueda y ranking de coincidencias en YouTube
│   ├── downloader.py              # Descarga de audio, metadatos y manifiesto (yt-dlp)
│   ├── exporters.py               # Exportación local en varios formatos
│   ├── local_index.py             # Índice local persistente de carpetas de audio
│   ├── native_audio.py            # Lector Rust opcional de etiquetas y portada
│   ├── local_manifests.py         # Manifiestos JSON locales y rutas de audio
│   ├── match.py                   # Validación, scoring y Hunter Recovery
│   ├── normalizer.py              # Limpieza, ruido, ISRC y cirílico
│   ├── organizer.py               # sort_tracks y split_tracks en memoria
│   └── parsers.py                 # Formatos locales y Track local
├── services/
│   ├── api_service.py             # Fachada YouTube/Apple/Spotify (estado, caché y despacho)
│   ├── platforms/                 # Clientes compuestos (youtube.py, apple.py, spotify.py, _common.py)
│   ├── authentication.py          # Archivos runtime y resultado de pre-flight
│   ├── browser_session.py         # Detección de navegador y sesión en memoria
│   ├── circuit_breaker.py         # RateLimitError y cooldowns
│   ├── cover_cache.py             # Caché de portadas en disco
│   ├── cover_warmer.py            # Descarga en segundo plano de portadas al caché
│   ├── covers.py                  # Resolución inteligente de portadas por álbum
│   ├── desktop_integration.py     # Lanzadores .desktop/.lnk y auto-sync en binarios
│   ├── lyrics.py                  # Búsqueda y caché de letras sincronizadas
│   ├── library_state.py           # Sincronización de la Biblioteca
│   ├── local_index.py             # Fachada de índice local y manifiestos
│   ├── mpris_service.py           # Servicio D-Bus MPRIS para control en Linux
│   ├── playlist_cache.py          # Caché en disco de playlists de plataforma (TTL)
│   ├── radio.py                   # Recomendaciones públicas de radio/autoplay (YouTube/Deezer)
│   ├── releases.py                # Lanzamientos recientes y fotos vía Deezer (caché TTL)
│   ├── settings_store.py          # Persistencia de ajustes y preferencias
│   ├── favorites_store.py         # Favoritos persistentes de pistas y playlists
│   ├── flow.py                    # Entrada de Flow con preferencias locales reversibles
│   ├── sync_identity.py           # Vínculos privados de sesión para syncs (sin credenciales)
│   ├── feedback_client.py         # Envío voluntario de feedback
│   ├── update_flow.py             # Plan, descarga y aplicación por canal
│   ├── updater.py                 # Verificación, staging y rollback
│   └── update_checker.py          # Comprobación de actualizaciones contra GitHub Releases
├── ui/
│   ├── theme/                     # tokens.py, fonts.py, icons.py
│   ├── components/                # widgets.py, song_row.py, skeletons.py, playlist_card.py, context_menu.py, telemetry.py
│   ├── dialogs/                   # organize_panel.py, division_dialogs.py, playlist_meta_dialog.py, metadata_editor.py, update_dialog.py, feedback_dialog.py, transfer_*, export_dialog.py, merge_dialog.py, recovery_panel.py, whats_new_dialog.py
│   ├── setup/                     # auth_manager.py, config_wizard.py, wizard_forms.py, onboarding.py, onboarding_bg.py
│   ├── views/                     # home_view.py, library_view.py, playlist_detail_*, downloads_view.py, search_view.py, flow_view.py, insights_view.py, sync_view.py, config_*
│   ├── player/                    # player_bar.py, bar_layout.py, player_queue.py, now_playing_scene.py, player_mpris.py
│   └── shell/                     # main_ui.py, main_layout.py, main_actions.py, catalog_panel.py, nav_rail.py, sidebar.py, keymap.py
├── resources/fonts/               # Stack Sans e IBM Plex; CJK usa fuentes del sistema
├── scripts/                       # Empaquetado standalone y bundle portátil
│   ├── build_linux.py             # AppImage + tar.gz (digest SHA-256 vía GitHub)
│   ├── build_packages.py          # .deb, .rpm, pacman (nfpm)
│   ├── build_update_metadata.py   # latest.json, minisign, manifests, deltas
│   ├── build_release_bundle.py    # ZIP portátil del código fuente
│   └── windows/installer.iss      # Inno Setup para Windows
└── tests/                         # Suite unittest y regresiones
```

## Modelos y estado

`Track` es el modelo universal. Además de título, artista, álbum, duración, plataforma y portada, puede incluir `duration_ms`, `is_explicit`, `isrc`, `source_path`, `source_url`, `genre`, `album_artist`, `track_number` y `release_date`. `PlaylistSummary` y `LibrarySnapshot` mantienen solo metadatos de Biblioteca; no persisten pistas.

`PlaylistMeta` conserva el nombre y la descripción de la playlist de origen. `SearchResult` conserva `track_id`, `needs_review`, `low_confidence` e `isrc`.

Estados principales:

- `LoadState`: `IDLE → LOADING_META → LOADING_TRACKS → READY` o `ERROR`.
- `TransferState`: `IDLE → RUNNING → DONE` o `ERROR`.
- `Track.transfer_status`: `pending`, `searching`, `found`, `not_found`, `revision_necesaria`, `transferred`, `error` y `local_pending`.

`AppState` mantiene la lista de trabajo, `source_tracks`, filtros, segmentos, selección, progreso, logs, fallos y candidatos para revisión. Expone `visible_tracks()` y `selected_in_scope()`; la UI de Organizar/Dividir no tiene actualmente un selector explícito Todo/Visibles/Seleccionadas. `dual_mode` controla `lista`, `doble` y `preview`; la UI escucha cambios con `subscribe()`/`notify()`.

`engine.organizer` permite ordenar internamente por `artist`, `album`, `name`, `duration_ms`, `release_date`, `track_number`, `original_position` y `genre`. `split_tracks` admite `artist`, `album`, `release_date`, `genre` y `name`; los vacíos se agrupan como `Desconocido`. La UI expone un subconjunto: ordenar y agrupar de forma estable, reordenar artistas/álbumes y crear de 2 a 5 divisiones manuales a partir de artistas, álbumes o canciones. `platform` no es criterio.

### Idioma de la interfaz

[`core/i18n.py`](core/i18n.py) carga los catálogos ES/EN de [`resources/i18n/`](resources/i18n). `t()` y `tn()` resuelven mensajes y plurales; si falta una cadena en inglés, se usa la de español. [`services/settings_store.py`](services/settings_store.py) guarda la preferencia y `app.py` la aplica al arrancar. El modo automático usa el idioma del sistema si está disponible.

## Plataformas y autenticación

| Plataforma | Lectura/búsqueda | Creación | Credenciales |
|---|---|---|---|
| YouTube Music | `ytmusicapi` | `YTMusic.create_playlist` | Sesión del navegador (`SAPISID`) o `config/browser.json` |
| Apple Music | catálogo web `amp-api.music.apple.com` | endpoint de biblioteca | Sesión del navegador (`media-user-token` + bearer del bundle) o `config/.env` |
| Spotify | `spotapi`/`tracksV2` | `PrivatePlaylist` | Sesión del navegador (`sp_dc`/`sp_key`) o `config/spotify_cookies.json` |
| Archivo Local | Parsers + lector nativo opcional o Mutagen | — | — |
| Pegar Texto | parser de líneas | — | — |

`services.browser_session` resuelve primero las sesiones activas del navegador en memoria (Firefox-family copiando `cookies.sqlite` + `-wal`/`-shm` a RAM con `sqlite3`; Chromium-family en rutas estándar mediante `yt-dlp`) sin escribir nada a disco. `services.authentication` es el único dueño de las rutas runtime y de los archivos de override manual en `config/`:

- YouTube: `Cookie` y `SAPISIDHASH` recalculado en cada lectura desde `SAPISID` (el `Authorization` legacy guardado se ignora); los campos fijos (`Accept`, `Content-Type`, `X-Goog-AuthUser`, `x-origin`) se completan automáticamente.
- Apple: `media-user-token` de la cookie y bearer derivado del bundle público (`kid == "WebPlayKid"` e `iss == "AMPWebPlay"`) o `APPLE_AUTH_BEARER` / `APPLE_MUSIC_USER_TOKEN` en `config/.env`.
- Spotify: `cookies.sp_dc` y `cookies.sp_key` (con `identifier` opcional en `config/spotify_cookies.json`).

`AuthManager` valida las tres plataformas mediante `MusicApiService.init_youtube()`, `init_apple()` e `init_spotify()`, que iteran los candidatos (`*_candidates()`) y verifican contra la API real (`/v1/me/storefront` en Apple, `get_library_playlists(limit=1)` en YouTube y `_spotify_library_page(limit=1)` en Spotify). El preflight del arranque registra el origen ganador y actualiza los iconos sin abrir automáticamente el wizard. YouTube distingue rechazo de sesión (`401`/`403`) de límite (`429`) y fallos transitorios; estos últimos no cambian el estado de autenticación. Guardar o reintentar en el wizard vacía la caché de `browser_session` y recarga sin reinicio.

## Flujo de carga

```text
UI selecciona origen + ID o URL
        │
        ├── streaming → AppState.load_playlist()
        │                 → MusicApiService.fetch_playlist()
        │                 → PlaylistMeta + list[Track]
        │
        └── local → parser por extensión/contenido
                    → lector nativo opcional o Mutagen si hay ruta de audio
                    → AppState.load_local_tracks()
```

Los parsers aceptan `TXT`, `CSV`, `M3U/M3U8`, `PLS`, `WPL`, `XSPF` y XML compatible con XSPF. Las rutas locales solo se resuelven para extensiones de audio conocidas; las URLs remotas no se leen como archivos.

`engine.exporters` genera salida local en `TXT`, `CSV`, `M3U/M3U8` y `XSPF` (la importación también acepta `PLS`, `WPL` y XML compatible con XSPF). Respeta el orden `artist-title` o `title-artist`, sanea el nombre de archivo y conserva el ISRC en XSPF. La UI lo expone como el destino `Archivo Local (Exportar)` y usa `FilePicker` cuando está disponible.

### Biblioteca local

[`services/local_index.py`](services/local_index.py) comparte un solo [`LocalIndex`](engine/local_index.py) y escanea carpetas grandes fuera del hilo de la UI. Guarda las etiquetas en `config/local_index.json` y las miniaturas de 96 px en `config/local_thumbnails.json`, con límites de entradas y bytes. Las miniaturas se invalidan si cambia el audio, el archivo auxiliar de portada, el tamaño de miniatura o el formato de caché.

Si los metadatos no están en el índice, [`engine/parsers.py`](engine/parsers.py) puede leer etiquetas y portada incrustada en una sola apertura de archivos MP3, FLAC, M4A, Opus y Ogg: usa [`engine/native_audio.py`](engine/native_audio.py) para cargar la extensión opcional PyO3/Lofty de [`native/`](native). Mutagen sigue como respaldo, se encarga de WAV y conserva la escritura de etiquetas. Los paquetes compilados para Linux y Windows incluyen la extensión; el ZIP fuente trae el crate y el script de compilación, no el módulo ya compilado.

## Flujo de búsqueda y transferencia

```text
selección de Track
  → make_cache_key(título, artista, destino)
  → caché o búsqueda con rate-limit
  → normalización + hunter de la plataforma
  → SearchResult y estado visual
  → IDs válidos agrupados
  → create_playlist(nombre, descripción, IDs)
  → confirmación, rechazados y Post-Mortem
```

`search_with_fallback()` intenta, sin duplicar consultas equivalentes:

1. metadatos limpios;
2. título/artista originales;
3. título normalizado;
4. transliteración latina si hay cirílico;
5. solo título como último recurso.

Un `SingleFlight` por plataforma y metadatos evita que dos pistas equivalentes busquen a la vez. El bucle conserva el mejor resultado (`sin match` < `needs_review` < `low_confidence` < alta confianza) y solo sigue probando mientras no haya match o el match requiera revisión. La caché de búsquedas se persiste cada `25` entradas y al cerrar la transferencia.

YouTube usa consultas de canciones y valida hasta los primeros tres candidatos, prefiriendo `resultType == song` y la duración más cercana en un margen de cinco segundos. Apple usa el catálogo web y selecciona por similitud y duración. Spotify consulta `tracksV2`, puntúa 40 puntos de título + 20 de artista, 30 de duración y 10 de coincidencia de `explicit`.

Antes de buscar en Apple se resuelven ISRC en lotes secuenciales de `25`. Las coincidencias exactas se escriben en la caché.

El matching común usa estos umbrales:

| Umbral | Uso |
|---:|---|
| `85` | match ideal |
| `70–84` | baja confianza; se acepta en pistas de plataforma y se rechaza para pistas locales |
| `<40` | `needs_review` / `revision_necesaria` |
| `99` de artista + `60` de título | salvamento por artista exacto |

En pistas locales, un resultado `low_confidence` también se rechaza para evitar transferencias ambiguas.

El diálogo Organizar conserva el orden actual o permite ordenar A→Z/Z→A y agrupar por artista, álbum o fecha de lanzamiento. Dividir crea de 2 a 5 divisiones manuales seleccionando artistas, álbumes o canciones; ambas operaciones actúan sobre la playlist completa. El usuario puede mostrar la lista, el preview o ambas columnas. El rail lateral flotante es un control docked: desplaza el contenido en vez de superponerlo, arranca colapsado en `68 px` y se expande a `220 px`. Expone Inicio, Gestión, Biblioteca, Descargas y Config. Config organiza conexiones, reproducción, descargas, Biblioteca, accesibilidad, apariencia, datos y Acerca de. Biblioteca sincroniza playlists, filtra/busca su contenido e indexa carpetas locales; Descargas ofrece cola con pausa/reanudación y reporte de resultados.

### Descargas de audio

`AppState.download_tracks()` coordina la cola y ejecuta las llamadas bloqueantes de `yt-dlp` en hilos (`asyncio.to_thread`), con concurrencia máxima `DOWNLOAD_CONCURRENCY=2`. `engine.downloader` reutiliza la URL de origen para pistas de YouTube Music o busca una coincidencia en YouTube para las demás fuentes; valida título y duración, extrae audio con FFmpeg y escribe metadatos/portada con Mutagen; en Android sin FFmpeg usa M4A nativo si está disponible. El archivo se publica mediante renombrado atómico tras superar el tamaño mínimo. Se ofrecen MP3 (predeterminado), M4A, Opus, FLAC y WAV con omisión inteligente de archivos existentes, pausa/reanudación y recuperación de faltantes.

La UI agrupa la cola por playlist y separa las completadas de la sesión. `services.settings_store` persiste la preferencia de omitir archivos existentes.

### Favoritos y edición local

`services.favorites_store` persiste favoritos de pistas y playlists en `CONFIG_DIR/favorites.json` y notifica a Inicio, Biblioteca y el reproductor. El diálogo `ui.dialogs.metadata_editor` escribe etiquetas con `engine.audio_metadata`, que selecciona etiquetas incrustadas o archivos auxiliares según el formato: por ejemplo, `.jpg` para la portada de Opus/WAV y `.lrc` para letras sincronizadas. El detalle de Biblioteca refresca los metadatos e invalida el índice local tras el guardado.

### Reproductor de audio y MPRIS

El reproductor vive en `ui.player.player_bar.PlayerBar` sobre el contrato `AudioBackend` (`core/playback.py`): `libmpv` en escritorio (`services/mpv_audio_backend.py`) y Android Media3 (`services/media3_audio_backend.py`), con `flet-audio` como respaldo (`FLET_DESKTOP_FLAVOR=full`). Reproduce archivos locales y pistas remotas compatibles resueltas bajo demanda, mantiene la cola reordenable en `core.playback.PlayQueue` y admite repeat, shuffle, crossfade, letras sincronizadas y reanudación de la última pista local. En Linux, `services.mpris_service.MPRISService` (`org.mpris.MediaPlayer2.melomaniac`) sincroniza estado, posición, carátulas y metadatos con el bus D-Bus vía `ui.player.player_mpris.MprisController`.

Las recomendaciones de autoplay, radio y canciones similares se obtienen en `services.radio`, se filtran en `core.radio` y priorizan copias locales mediante `services.local_index`. El reproductor conserva la cola y coordina la carga de recomendaciones.

### Uso de la API pública de Deezer (lanzamientos, portadas y radio)

Melomaniac consulta endpoints públicos sin autenticación de la API web de Deezer desde tres servicios:

- **`services/releases.py` (lanzamientos recientes en Inicio y retratos de artistas):** consulta `https://api.deezer.com/search/artist` y `https://api.deezer.com/artist/{artist_id}/albums` para los artistas del perfil, exigiendo coincidencia exacta por `artist_key` normalizada antes de aceptar un artista o lanzamiento. Persiste los datos de forma atómica en `RELEASES_CACHE_JSON` (`releases_cache.json` dentro de `CONFIG_DIR` en escritorio o `FLET_APP_STORAGE_CACHE` en Android) con un **TTL de 24 h (`86400 s`)** para lanzamientos recientes (recurriendo a caché vencida si falla la red) y un **TTL de 7 días (`7 * 86400 s`)** más caché en memoria para retratos de artistas, combinando los campos por artista sin sobrescribirse entre sí.
- **`services/covers.py` (respaldo de portadas de álbum):** consulta `https://api.deezer.com/search/album` (limitado por `COVER_DEEZER_INTERVAL` y `cover_breaker`) tras las portadas incrustadas/sidecar, carátulas de origen ajenas a YouTube, MusicBrainz/Cover Art Archive por ISRC e iTunes Search, validando similitud de álbum y artista antes de normalizar la imagen.
- **`services/radio.py` (respaldo de radio y canciones similares):** consulta `https://api.deezer.com/search/track`, `https://api.deezer.com/artist/{artist_id}/radio` y `https://api.deezer.com/artist/{artist_id}/related` cuando YouTube Music no devuelve candidatas válidas, antes de priorizar copias locales mediante `services.local_index`.

## Flow, estadísticas y sincronización de playlists

Flow convierte la evidencia personal en un perfil local de recomendaciones: `core.flow` posee el perfil y los pesos de fuente, `services.flow` expone preferencias locales reversibles y `ui.views.flow_view` es la superficie editorial para apodo, avatar, interruptores de fuente, semillas, exclusión de artistas y el control de mezcla. `core.insights` agrega actividad de la app, historial de reproducción y estadísticas de música para `ui.views.insights_view`, y los lanzamientos recientes de Inicio vienen de `services.releases` (API pública web de Deezer) con caché de lanzamientos de 24 h y de retratos de artista de 7 días.

La sincronización de playlists vincula una playlist de origen con un destino, sea una plataforma de streaming o una carpeta local de descargas. `core.playlist_sync` calcula la diferencia por ocurrencia y ejecuta seguimientos incrementales, `core.sync_adapters` aísla cada destino (MusicApiService y el almacén local de audio), `core.sync_store` persiste vínculos y altas pendientes en el diario de trabajos, y `core.sync_runtime` compone ejecuciones al abrir, bajo demanda y por temporizador, incluido el `--sync-once` headless y las notificaciones de bandeja. El modo espejo retira pistas borradas de un manifiesto local conservando los archivos de audio y las entradas de otros vínculos que lo comparten. `services.sync_identity` ofrece vínculos privados de sesión para operaciones automáticas y nunca guarda credenciales; `ui.views.sync_view` administra las sincronizaciones persistentes desde la app.

## Concurrencia, caché y resiliencia

Los valores están centralizados en `core/config.py`:

| Constante | Valor | Uso |
|---|---:|---|
| `NETWORK_CONCURRENCY` | `2` | semáforo global de API |
| `TRANSFER_CONCURRENCY[Apple Music]` | `2` | límite de transferencia Apple |
| `TRANSFER_CONCURRENCY[default]` | `3` | límite de transferencia restante |
| `APPLE_ISRC_BATCH` | `25` | consulta de ISRC |
| `APPLE_TRANSFER_BATCH` | `100` | creación/inserción Apple |
| `APPLE_REQUEST_BURST` | `50` | contador preventivo Apple |
| `APPLE_REQUEST_PAUSE` | `60 s` | pausa tras el burst |
| `SPOTIFY_ADD_CHUNK` | `50` | inserción Spotify |

La caché se carga al iniciar desde `config/search_cache.json` y se guarda con archivo temporal + `os.replace`. Soporta objetos `SearchResult` serializados y valores legacy que solo contienen un `track_id`.

`CircuitBreaker` usa reloj monotónico, notifica el estado, crea un auto-reset y puede cancelar su tarea durante el cierre. `429` abre el breaker; Apple convierte `423` en rate limit con mínimo de `120` segundos y trata `401/403` como errores de autenticación. Spotify detecta `429/423` en los errores de SpotAPI.

Apple procesa la transferencia de forma secuencial para evitar ráfagas. El resto usa tareas acotadas por semáforo. Las búsquedas no asociadas a rate limit tienen hasta tres intentos en `AppState`, con esperas de `1` y `2` segundos.

## Bienvenida guiada (onboarding)

Al primer arranque, `ui.setup.onboarding.OnboardingView` muestra un overlay a pantalla completa con los pasos de `ONBOARDING_STEPS` (única lista: toda función visible nueva añade o actualiza un paso ahí; ocho, incluido «Sistema y actualizaciones»). El fondo vive en `ui.setup.onboarding_bg`. Al finalizar se guarda `onboarding_done` en `services.settings_store` (`config/settings.json`); la bienvenida se reabre desde Config. Medidas en `ui.theme.tokens` (`ONBOARDING_*`).

## Integración con el sistema y actualizaciones

`services.desktop_integration` crea e instala lanzadores `.desktop` en Linux (`$XDG_DATA_HOME/applications` + iconos hicolor desde `resources/icon.png`) y accesos directos `.lnk` en Windows. Distingue AppImage (detecta `$APPIMAGE`), binario, instalador de Inno Setup (que preserva accesos en actualización) y ZIP portable. En el arranque (`app.py`) auto-sincroniza silenciosamente el lanzador si la ruta del ejecutable cambia tras una actualización; solo actúa en builds empaquetadas (`sys.frozen`), nunca desde código fuente.

Al arrancar y desde Config, `services.update_flow` consulta los metadatos de GitHub Releases. Verifica la firma de `latest.json` con la clave pública minisign empaquetada y protege las descargas con SHA-256. Los launchers de `launcher/` usan `current.json` para abrir `versions/<v>`; el actualizador prepara y verifica la versión antes del cambio atómico y el launcher puede volver a la anterior. El delta requiere un layout versionado, coincidencia de la versión base y `zstd`. AppImage usa reemplazo del archivo; los paquetes nativos solo reciben instrucciones. Releases sin metadatos firmados no se aplican automáticamente; `services.update_checker` permite mostrar avisos para releases anteriores.

## Feedback y privacidad

`ui.dialogs.feedback_dialog` se abre con `F2` o desde Config → Acerca de. `services.feedback_client` prepara el contexto opcional y redacta el log antes del envío autorizado; el Worker de Cloudflare recibe el formulario y abre un issue público en GitHub. Los datos del diagnóstico pueden revisarse antes de enviarlo.

## Android Beta

`core/platform.py` detecta Android y ofrece la vista previa de diseño móvil con `--mobile` en escritorio. `ui/mobile/` proporciona el shell compacto, la navegación inferior, el minirreproductor y la cola, reutilizando el estado y la lógica del reproductor. Android usa `FLET_APP_STORAGE_DATA` y `FLET_APP_STORAGE_CACHE` para datos y caché. La autenticación móvil utiliza `services/mobile/` y la extensión local `flet_auth_webview` para iniciar sesión en la app o importar una sesión de escritorio. Los lanzadores y el actualizador de escritorio no se ejecutan en Android.

## Releases standalone

Cada tag `v*` (o `workflow_dispatch` manual) dispara `.github/workflows/build-binaries.yml`, que compila los binarios en GitHub Actions y los sube a los assets del release. **No se publican archivos `.txt` de hashes**: el SHA-256 verificable es el `digest` que GitHub muestra por asset:

| Paquete | Script | Salida |
|---|---|---|
| ZIP portátil del fuente | `scripts/build_release_bundle.py` | `Melomaniac-vX.Y.Z.zip` (incluye `scripts/launchers/`) |
| Linux | `scripts/build_linux.py` (PyInstaller + appimagetool) | `Melomaniac-vX.Y.Z-x86_64.AppImage`, `Melomaniac-vX.Y.Z-linux-x64.tar.gz` |
| Windows | `python -m flet_cli.cli pack` + Inno Setup (`scripts/windows/installer.iss`) | `Melomaniac-vX.Y.Z-windows-x64-Setup.exe`, `Melomaniac-vX.Y.Z-windows-x64.zip` |
| Linux nativo | `scripts/build_packages.py` (nfpm) | `.deb`, `.rpm`, `.pkg.tar.zst` |
| macOS Apple Silicon | `build-macos` en GitHub Actions | `Melomaniac-vX.Y.Z-macos-arm64.dmg` |
| Android 7.0+ (Beta, `arm64-v8a`) | `flet build apk` con `pyproject.toml` | `Melomaniac-vX.Y.Z-android-arm64.apk` |

El workflow prueba la instalación en Debian, Fedora y Arch. La release de GitHub debe existir para adjuntar los archivos. Antes de publicar, verifica que `MINISIGN_SECRET_KEY` esté configurada y que se genere `latest.json.minisig`; sin firma, el cliente no puede aplicar la actualización.

En modo `sys.frozen` (binarios), `services.authentication` desacopla `CONFIG_DIR` de la carpeta de instalación: `$XDG_CONFIG_HOME/melomaniac` en Linux, `%APPDATA%\Melomaniac` en Windows y `~/Library/Application Support/Melomaniac` en macOS. Se preserva el modo portable si existe una carpeta `config/` escribible o un `portable.flag` junto al lanzador estable, fuera de `versions/`.

## Ciclo de vida

1. `app.py` prepara `config/`, entorno, ventana, tema y fuentes.
2. Se crean `AppState`, `MusicApiService`, `PlaylistManagerUI` y `AuthManager`.
3. La UI se monta y se ejecuta el pre-flight asíncrono.
4. Tras la comprobación inicial, la sesión se revalida ante eventos como la recarga de credenciales.
5. Al cerrar, se cancelan breakers, escaneo lazy, recargas y tareas, se cierran sesiones HTTP y se libera la UI.

## Aviso legal

Melomaniac es una aplicación local para gestionar, organizar, transferir y descubrir música a partir de información proporcionada por servicios de terceros.

Melomaniac no aloja, proporciona ni redistribuye contenido musical protegido por derechos de autor. Las funciones de adquisición de archivos utilizan herramientas y fuentes de terceros y no implican acceso directo al contenido de los servicios de streaming.

El usuario es responsable de asegurarse de que cualquier contenido que obtenga, almacene o utilice mediante Melomaniac esté autorizado para dicho uso y de cumplir las leyes aplicables y los términos de los servicios de origen.

Melomaniac no está afiliado, patrocinado ni respaldado por Spotify, Apple, Google, YouTube ni otros servicios de terceros.

## Verificación

```bash
python -m compileall -q app.py core engine services ui scripts
python -m unittest discover -s tests -t .
```

La suite unitaria en `tests/` cubre el motor, la concurrencia, la composición de capas y las reglas/flujos de la UI; los flujos gráficos completos se validan manualmente (modos Lista/Doble/Preview, diálogos Organizar/Dividir, navegación responsive, skeleton animado y exportación local).
