<div align="center">

<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo/melomaniac-light.svg" />
    <source media="(prefers-color-scheme: light)" srcset="assets/logo/melomaniac.svg" />
    <img src="assets/logo/melomaniac.svg" alt="Melomaniac" width="36" height="36" align="absmiddle" />
  </picture>
  Melomaniac
</h1>

**Tu música. Tu librería. Tu elección.**

[English](README.md) · **Español**

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Flet](https://img.shields.io/badge/UI-Flet-7C3AED)](https://flet.dev/)
[![YouTube Music](https://img.shields.io/badge/YouTube%20Music-Supported-FF0000?logo=youtubemusic&logoColor=white)](https://music.youtube.com/)
[![Apple Music](https://img.shields.io/badge/Apple%20Music-Supported-FA243C?logo=applemusic&logoColor=white)](https://music.apple.com/)
[![Spotify](https://img.shields.io/badge/Spotify-Supported-1DB954?logo=spotify&logoColor=white)](https://open.spotify.com/)
[![License: GPL-3.0](https://img.shields.io/badge/License-GPLv3-4c1f9e.svg)](LICENSE)

[Sitio oficial](https://melomaniac.dev/?lang=es) · [Descargas](https://github.com/Brimx/Melomaniac/releases/latest) · [Arquitectura](ARCHITECTURE.es.md) · [Diseño](DESIGN.es.md) · [Cambios](CHANGELOG.es.md) · [Notas de versión](RELEASE_NOTES.es.md)

<br />

<img src="assets/brand/og.png" alt="Melomaniac — Tu música, sin ataduras" width="840" />

</div>

<br />

Aplicación de escritorio y Android para **transferir playlists entre YouTube Music, Apple Music y Spotify**, organizar tu biblioteca y reproducirla. También puedes guardar audio para uso personal.

**Rendimiento en equipos modestos.** Entre versiones, se trabaja activamente para reducir el tiempo de arranque y el consumo de memoria, y agilizar la carga de bibliotecas, para que Melomaniac funcione bien incluso en equipos con recursos limitados.

<p align="center">
  <a href="https://melomaniac.dev/#video">
    <img src="assets/screenshots/promo-video-cover.webp" alt="Ver Melomaniac v5.15 en 54 segundos" width="760" />
  </a>
</p>

<p align="center">
  <em>Mira Melomaniac v5.15 en 54 segundos en <a href="https://melomaniac.dev/#video">melomaniac.dev</a> o en <a href="https://youtu.be/D4VmXur4TG4">YouTube</a>.</em>
</p>

---

> [!IMPORTANT]
> **Si usas la 5.11.0 en Android o Linux, necesitas actualizar.** Tiene dos fallos graves:
>
> - **Android:** tocar, mantener o abrir ⋮ en las canciones de playlists, álbumes y carpetas no hace nada.
> - **Linux:** el AppImage no reproduce sonido en sistemas basados en Arch, ni con `mpv` instalado. El `.tar.gz` y los paquetes nativos comparten la causa y pueden fallar, según la distribución.
>
> Los dos están corregidos en la [5.12.0](https://github.com/Brimx/Melomaniac/releases/tag/v5.12.0). En Android, instálala encima de la 5.11.0: no desinstales, o perderás tus datos. Estos fallos no afectan a Windows ni a macOS.

**5.15.1** corrige las letras instrumentales de NetEase y hace que «Completa el álbum» de Flow sepa qué canciones ya tienes. Consulta el [historial de cambios](CHANGELOG.es.md).

**5.15.0** añade un mini reproductor siempre encima, letra sincronizada palabra por palabra, Discord Rich Presence, integraciones con ListenBrainz y stats.fm, un menú de bandeja con controles y música en hibernación, y más variedad en Flow con «Completa el álbum» y descargas. Consulta el [historial de cambios](CHANGELOG.es.md).

**5.14.0** añade gestos en el reproductor (mantener pulsado con vibración y deslizar en móvil, clic derecho en escritorio), barra móvil compactable al desplazarte con re-toque para subir, radios recientes en Inicio de Biblioteca, bordes más sutiles con **Alto contraste** en vivo, indicadores en píldora y deslizadores Material 3 en Redondo, skeletons adaptables y una auditoría a fondo de estabilidad y concurrencia. Consulta el [historial de cambios](CHANGELOG.es.md).

**5.13.0** corrige el error al crear temas propios, permite cerrar sesión conservando tu biblioteca, pide el idioma en el primer arranque y reduce el tamaño de los paquetes de escritorio. Consulta el [historial de cambios](CHANGELOG.es.md).

**5.12.0** hace que las listas de canciones vuelvan a responder en Android y devuelve el sonido a los paquetes de Linux. Añade temas propios, nuevos estilos de esquinas, barras y cristal, gestos para deslizar canciones en Android, un reproductor adaptado al teléfono en horizontal y una Biblioteca mucho más rápida en el móvil. Las canciones se emparejan con más cuidado (sin karaokes ni covers en lugar del original) y los archivos de Exportify, Soundiiz e iTunes conservan artista, título y portadas. Consulta el [historial de cambios](CHANGELOG.es.md).

## Por qué existe Melomaniac

No pude renovar mi suscripción a Apple Music y perdí el acceso a mi playlist principal. Las herramientas web que probé limitaban las transferencias a 500 canciones o cobraban por dividir y organizar listas. Así que hice mi propia herramienta: Melomaniac no te cobra por esas funciones ni impone su propio límite de canciones.

Después le añadí una biblioteca local y un reproductor integrado. Uso Linux y quería escuchar mi música sin depender de otra app que, en el fondo, era una página web.

## Funcionalidades

- **Transferencia entre plataformas** — Reconstruye listas entre YouTube Music, Apple Music y Spotify desde una playlist en streaming, un archivo local (`M3U/M3U8`, `PLS`, `WPL`, `XSPF`, `CSV`, `TXT`), un archivo de audio o texto pegado.
- **Motor de coincidencia** — Matching multi-fase con RapidFuzz, ISRC exacto (Apple Music), duración y flag explícito. Incluye transliteración cirílica, deduplicación de consultas y reporte Post-Mortem para resolver pistas dudosas.
- **Inicio y Biblioteca** — Accesos rápidos, reanudación de reproducción, playlists recientes, favoritos persistentes, búsqueda y filtros. Las tarjetas muestran la duración total cuando está disponible. Reúne playlists sincronizadas, carpetas locales, descargas y manifiestos importados sin audio.
- **Flow (descubrimiento)** — Perfil local de recomendaciones con apodo y avatar, interruptores de fuente, selección de semillas, exclusión de artistas separada de las exclusiones de la Biblioteca y un control de mezcla que renueva las sugerencias al instante. Añade artistas relacionados y amplía Esenciales desde el catálogo de cada artista.
- **Sincronización de playlists** — Vincula una playlist de origen con un destino entre plataformas o una carpeta local de descargas y aplica los cambios del origen al abrir la app o bajo demanda (`--sync-once`), con notificaciones ligeras en la bandeja del sistema. El modo espejo retira pistas borradas de los manifiestos locales sin eliminar audio ni entradas de otras playlists que comparten el manifiesto.
- **Favoritos y estadísticas de escucha** — Importa canciones favoritas de todas las cuentas conectadas (YouTube Music, Apple Music y Spotify) con errores por fuente, y separa actividad, historial de escucha y estadísticas de biblioteca, incluida la importación privada del historial.
- **Buscar y Gestión** — Busca canciones, álbumes y artistas en la vista dedicada; fusiona fuentes, añade pistas a playlists, transfiere y exporta desde Gestión o la Biblioteca.
- **Reproductor integrado** — Autoplay opcional, radio y canciones similares, con prioridad a copias locales disponibles. Barra global, cola reordenable, shuffle/repeat, letras sincronizadas, MPRIS en Linux y escena Reproduciendo. Reproduce archivos locales y pistas remotas compatibles sin guardarlas como descargas; algunos streams en Linux requieren FFmpeg. Incluye crossfade, reanudación de la última pista local y un visualizador con espectro para pistas locales compatibles.
- **Metadatos y letras** — Edita etiquetas, portada y letra (texto o LRC) de archivos locales desde el menú de una pista en Biblioteca. Puedes buscar letras en LRCLIB y guardar las sincronizadas en `.lrc`, según el formato y los ajustes.
- **Organización y exportación** — Vistas Lista/Doble/Preview, ordenación y agrupación por artista, álbum o fecha, división manual en 2–5 bloques y exportación a `TXT`, `CSV`, `M3U/M3U8` o `XSPF`.
- **Descargas** — Guarda audio con `yt-dlp` en MP3, M4A, Opus, FLAC o WAV, con metadatos, carátula a 800 px, pausa y reanudación de la pista en curso, cola agrupada por playlist, sección de completadas y opción persistente para omitir archivos existentes. En escritorio requiere `ffmpeg`; en Android se puede descargar M4A nativo sin él, sujeto a disponibilidad del flujo.
- **Panel de resultados** — Al terminar una descarga ves qué se descargó, qué ya existía, qué falló y qué faltó; puedes rebuscar la pista en YouTube, elegir otro candidato o reintentar en otro formato.
- **Sesión desde el navegador** — En la mayoría de los casos no hay nada que configurar: detecta tu sesión activa de Firefox/Chromium en memoria. Credenciales manuales disponibles vía asistente integrado.
- **Apariencia y accesibilidad** — Seis temas oscuros y Washi claro, con aplicación en vivo, escala de interfaz y texto por separado, foco reforzado y movimiento reducido.
- **Español e inglés** — Elige el idioma de la interfaz en **Config → General** y reinicia para aplicarlo.
- **Actualizaciones y feedback** — Actualizaciones verificadas en los binarios compatibles. Envía comentarios con `F2` o desde **Config → Acerca de**; el diagnóstico es opcional y el reporte se publica en GitHub.

## Capturas

| Inicio | Gestión |
|---|---|
| ![Inicio de Melomaniac](assets/screenshots/inicio.png) | ![Gestión de playlists](assets/screenshots/gestion.png) |

| Biblioteca | Detalle de playlist y letras |
|---|---|
| ![Biblioteca musical](assets/screenshots/biblioteca.png) | ![Detalle de playlist con letras sincronizadas](assets/screenshots/detalle-playlist-letras.png) |

| Descargas | Reproduciendo |
|---|---|
| ![Descargas](assets/screenshots/descargas.png) | ![Escena Reproduciendo](assets/screenshots/reproduciendo.png) |

| Organizar pistas | Reporte de transferencia |
|---|---|
| ![Diálogo Organizar con orden por artista](assets/screenshots/organizar-dialog.png) | ![Reporte de transferencia con pistas confirmadas en Spotify](assets/screenshots/transfer-report.webp) |

### Android

| Inicio | Biblioteca | Gestión |
|---|---|---|
| ![Inicio de Melomaniac en Android](assets/screenshots/android-inicio.png) | ![Biblioteca de Melomaniac en Android](assets/screenshots/android-biblioteca.png) | ![Vista Gestión de Melomaniac en Android](assets/screenshots/android-gestion.png) |

| Opciones de apariencia | Cristal y fondos | Editor de temas |
|---|---|---|
| ![Forma de esquinas, barras y cristal](assets/screenshots/android-apariencia.png) | ![Textura del cristal y fondos japoneses](assets/screenshots/android-fondos.png) | ![Editor de temas con selector de color](assets/screenshots/android-tema.png) |

| Reproduciendo | Letras | Descargas |
|---|---|---|
| ![Reproduciendo en Android](assets/screenshots/android-reproduciendo.png) | ![Letras sincronizadas en Android](assets/screenshots/android-letras.png) | ![Descargas en Android](assets/screenshots/android-descargas.png) |

[Ver el recorrido de funciones y los siete temas en el sitio oficial](https://melomaniac.dev/?lang=es#funciones).

## Roadmap

- **Sincronización de playlists, siguiente:** servicio ligero opcional en segundo plano, sincronización bidireccional con resolución de conflictos y política de borrados, e historial detallado por ejecución.
- **Descarga automática de nuevas pistas:** seguir una playlist descargada para encolar las canciones nuevas en la misma carpeta, sin volver a descargar las existentes.
- **Flow, siguiente:** estaciones por artista, validación en Android y piloto de Essentia para afinidad por contenido.
- **Android:** desde 5.7.0 el APK ARM64 es mayormente estable (descargas M4A nativas cuando hay un flujo compatible), aún sujeto a refinamientos y a validación en dispositivos, incluida la reproducción con la pantalla apagada.

[Ver el roadmap en el sitio oficial](https://melomaniac.dev/?lang=es#roadmap).

---

## Code signing policy

La firma de código para Windows se solicitó a [SignPath Foundation](https://signpath.org/) y está pendiente de aprobación. Los binarios actuales de Windows no están firmados.

- **Autor, revisor y aprobador:** [Brimx](https://github.com/Brimx). Solo el mantenedor aprueba las versiones.
- **Privacidad:** [política de privacidad](https://melomaniac.dev/#privacidad).

---

## Aviso legal y licencia

- **Código GPL-3.0:** Melomaniac se distribuye bajo la Licencia Pública General de GNU, solo versión 3 (ver [`LICENSE`](LICENSE)). La licencia cubre el software, no los contenidos musicales.
- **Uso personal:** la función de Descargas es solo para uso estrictamente personal y sin fines comerciales. No distribuyas, vendas, publiques ni pongas a disposición de terceros el audio descargado, ni lo uses con fines comerciales.
- **Sin alojamiento de contenido:** Melomaniac no aloja, proporciona ni redistribuye contenido musical protegido por derechos de autor.
- **Responsabilidad del usuario:** eres responsable de que cualquier contenido que obtengas, almacenes o utilices mediante Melomaniac esté autorizado, y de cumplir los términos de YouTube, YouTube Music, Apple Music y Spotify, así como la legislación local aplicable (incluida la colombiana: Ley 23 de 1982 y Ley 1915 de 2018).
- **Sin afiliación:** no está afiliado ni respaldado por Google, YouTube, Apple, Spotify ni sus titulares de licencia.
- **Sin garantía:** el software se proporciona «tal cual», sin garantía expresa o implícita; en la máxima medida permitida por la ley, los autores no responden por daños derivados de su uso.

---

## Instalación

### Paquetes para Windows, Linux, macOS y Android

Consulta los archivos de la [publicación en GitHub](https://github.com/Brimx/Melomaniac/releases/latest). Los paquetes no requieren instalar Python, salvo el ZIP del código fuente:

| Paquete | Archivo |
|---|---|
| Código fuente portátil | `Melomaniac-vX.Y.Z.zip` |
| Linux | `Melomaniac-vX.Y.Z-x86_64.AppImage`, `Melomaniac-vX.Y.Z-linux-x64.tar.gz` |
| Windows x64 | `Melomaniac-vX.Y.Z-windows-x64-Setup.exe`, `Melomaniac-vX.Y.Z-windows-x64.zip` |
| Debian/Ubuntu · Fedora · Arch Linux | `Melomaniac-vX.Y.Z-amd64.deb`, `Melomaniac-vX.Y.Z-x86_64.rpm`, `melomaniac-bin-X.Y.Z-1-x86_64.pkg.tar.zst` |
| macOS Apple Silicon | `Melomaniac-vX.Y.Z-macos-arm64.dmg` |
| Android 7.0+ (Beta) · `arm64-v8a` | `Melomaniac-vX.Y.Z-android-arm64.apk` |

Android Beta para ARM64 se instala por separado con el identificador `com.brimx.melomaniac.test`. Conserva la instalación anterior y vuelve a iniciar sesión en la beta. La reproducción en segundo plano depende del dispositivo.

El hash verificable de cada paquete es el `digest` SHA-256 que GitHub muestra por asset (no se publican archivos `.txt` de hashes).

En los binarios, la configuración se guarda fuera de la carpeta de instalación (`$XDG_CONFIG_HOME/melomaniac` en Linux, `%APPDATA%\Melomaniac` en Windows y `~/Library/Application Support/Melomaniac` en macOS), salvo modo portable (carpeta `config/` escribible o `portable.flag` junto al lanzador, fuera de `versions/`). Si cambias de carpeta al actualizar un paquete portátil, conserva esa carpeta `config/`.

### Desde el código

**Requisitos:** Python 3.10+ (3.14 en los binarios de escritorio) y las dependencias fijadas en [`requirements.txt`](requirements.txt). Para guardar audio necesitas FFmpeg. En Windows x64 y Linux x64 puedes instalarlo desde la app; en macOS, instálalo por separado.

Los lanzadores automáticos crean el entorno `.venv`, instalan dependencias en el primer arranque y ejecutan la app:

- **Windows:** doble clic en `scripts\launchers\run.bat`.
- **Linux / macOS:** `./scripts/launchers/run.sh`

<details>
<summary><b>Instalación manual paso a paso</b></summary>

```bash
git clone https://github.com/Brimx/Melomaniac.git
cd Melomaniac
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

Con [`uv`](https://docs.astral.sh/uv/) (más rápido, mismo resultado): `uv venv` y `uv pip install -r requirements.txt`; `requirements.txt` sigue siendo la fuente única, así que `uv pip sync` **no** se usa (el archivo no es un volcado completo: `flet-cli` arrastra `pyinstaller`, `flet-web` u otros que no están listados).

En Windows/PowerShell, si la activación está bloqueada (`running scripts is disabled`), usa `scripts\launchers\run.bat` o la ruta directa: `.\.venv\Scripts\python app.py`. En Ubuntu/Debian, si aparece `ensurepip is not available`, instala `sudo apt install python3-venv`.

</details>

### Extensión nativa opcional

La lectura masiva de bibliotecas locales puede usar una extensión Rust (`native/`) que abre cada archivo una sola vez para tags y portada. Es opcional: sin artefacto, Melomaniac usa Mutagen y funciona igual.

```bash
python scripts/build_native.py --check
```

Requiere Rust estable (`cargo`) y el Python del entorno activo. Los binarios publicados la incluyen; el ZIP del código fuente no trae `.so`/`.pyd` compilados. Para desarrollo, `MELOMANIAC_NATIVE` puede apuntar al artefacto. La escritura de metadatos y letras sigue en Mutagen.

### Actualización

- **Android Beta:** consulta la publicación en GitHub e instala el APK de la nueva versión.
- **Desde `4.12.0` o anterior:** instala el nuevo paquete desde GitHub. El actualizador firmado se incorpora en `5.0.0`.
- **Binarios compatibles desde `5.0.0`:** abre **Config → Acerca de** para buscar actualizaciones. Si tu instalación admite un delta para la versión de origen y tiene `zstd`, el actualizador puede descargar solo los cambios; si no, usa el paquete completo. El instalador de Windows puede pedir permisos si la instalación los requiere.
- **Paquetes `.deb`, `.rpm` y pacman:** el aviso no modifica la instalación; instala la nueva versión con el gestor de tu sistema. El paquete de Arch se descarga desde GitHub, no desde AUR.
- **Clon del repositorio** (si usaste el ZIP del código fuente, descarga uno nuevo):

```bash
git pull
```

Vuelve a arrancar con `scripts/launchers/run.bat`/`run.sh` (detectan cambios en `requirements.txt` e instalan dependencias automáticamente). `config/`, descargas y cachés están ignorados por Git y no se tocan. Si `ffmpeg` no se detecta en Descargas, reinicia la terminal para que cargue el nuevo `PATH`.

---

## Uso

1. En **Gestión**, elige el origen (plataforma sincronizada de tu biblioteca, archivo local, texto pegado o URL/ID bajo «Avanzado»).
2. Carga la playlist (o busca canciones, álbumes y artistas desde **Buscar**, o combina fuentes con **Fusionar**) y revisa las pistas; desmarca las que no quieras.
3. Opcional: **Organizar** (ordenar/agrupar) o **Dividir** (bloques manuales) desde la barra contextual y alterna entre vistas Lista, Doble y Preview.
4. Pulsa **Transferir** (elige el destino y valida la sesión en vivo en el mismo diálogo), **Descargar** o **Exportar** a archivo o a una playlist destino. Al terminar, el reporte Post-Mortem permite buscar alternativas para las pistas dudosas.
5. Reproduce archivos locales y descargados, o transmite pistas remotas compatibles sin descargarlas, desde la barra inferior (con cola lateral) o desde Biblioteca.

La primera ejecución muestra una bienvenida guiada (reabrible desde Config).

### Credenciales y configuración

La sesión se resuelve en memoria desde tu navegador (Firefox/Chromium). Si necesitas credenciales manuales, el asistente (icono de engranaje del rail lateral) las guarda en `config/`:

| Archivo | Uso |
|---|---|
| `config/browser.json` | YouTube Music: cookies de sesión (`Cookie`); `SAPISIDHASH` se calcula en cada lectura |
| `config/.env` | Apple Music: `APPLE_AUTH_BEARER`, `APPLE_MUSIC_USER_TOKEN` |
| `config/spotify_cookies.json` | Spotify: `sp_dc`, `sp_key` |
| `config/settings.json` | Preferencias de reproducción, descargas, Biblioteca, apariencia, accesibilidad y navegador |
| `config/search_cache.json` | Caché de búsquedas previas |
| `config/favorites.json` | Favoritos locales de pistas y playlists |
| `config/transfer_history.jsonl` | Historial de transferencias y resoluciones |
| `config/library_playlists.json`, `config/local_index.json` | Metadatos e índice de la Biblioteca local |
| `config/local_thumbnails.json` | Caché persistente de miniaturas de la Biblioteca local |
| `config/playlist_cache/`, `config/cover_cache/`, `config/lyrics/` | Cachés de playlists, portadas y letras |

No compartas ni subas a Git `config/`: puede contener credenciales y datos de tu biblioteca. La app contacta a las plataformas que usas y, según tus ajustes, consulta servicios de portadas, LRCLIB para letras y GitHub para actualizaciones. Si envías feedback, pasa por Cloudflare y crea un issue público en GitHub; revisa el contenido y el diagnóstico opcional antes de enviarlo.

---

## Verificación

```bash
python -m compileall -q app.py core engine services ui scripts
python -m unittest discover -s tests -t .
```

La UI de Flet se valida también manualmente en escritorio (modos de vista, diálogos Organizar/Dividir, navegación responsive, Biblioteca y exportación). La carpeta `tests/` reúne las pruebas unitarias y de regresión del motor, servicios y controladores UI.

## Agradecimientos

[Flet](https://flet.dev) · [ytmusicapi](https://github.com/sigma67/ytmusicapi) · [spotapi](https://github.com/spotapi) · [RapidFuzz](https://github.com/maxbachmann/RapidFuzz) · [Mutagen](https://mutagen.readthedocs.io/)
