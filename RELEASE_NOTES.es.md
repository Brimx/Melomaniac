# Notas de versión — Melomaniac

[English](RELEASE_NOTES.md) · **Español**

La versión estable documentada es `5.13.0`. El detalle técnico está en [`CHANGELOG.es.md`](CHANGELOG.es.md). Los paquetes se publican en GitHub Releases.

---

## v5.13.0 — Arreglo de temas propios, opciones al cerrar sesión e idioma primero (2026-12-29)

[Descargar Melomaniac 5.13.0](https://github.com/Brimx/Melomaniac/releases/tag/v5.13.0)

- **Las canciones ya no se saltan en cadena.** Si la salida de audio elegida no está conectada (auriculares con cable o Bluetooth, por ejemplo), la música suena por la del sistema y vuelve a la tuya cuando regresa. Los fallos repetidos ahora detienen la cola.
- **Los temas propios ya no fallan.** Al crear o editar un tema en la 5.12.0 aparecía `name 'app_icon_button' is not defined`.
- **Cierra sesión sin perder tu biblioteca.** Al cerrar sesión, la app pregunta si conservar la caché local de esa plataforma o borrarla.
- **Más acciones en los menús.** Quita una canción de una playlist, elimina descargas (una o varias, con confirmación) y oculta una canción o un álbum en Flow.
- **El idioma primero.** El primer arranque pide el idioma antes de montar la app, sin reiniciar, y Config tiene una sección General para cambiarlo. La detección del idioma del sistema funciona en Windows, Android y macOS y, si no hay coincidencia, usa inglés.
- **Config y diseño móvil.** Config se adapta mejor a ventanas estrechas; en el teléfono, el reproductor, la búsqueda y Biblioteca encajan mejor en horizontal, las áreas táctiles son más grandes y el editor de temas muestra los colores en una cuadrícula de 2×2.
- **Ajustes visuales.** Inicio usa la misma tarjeta de playlist que Biblioteca, y las barras flotantes, el panel lateral, los accesos rápidos y el cristal quedan alineados.
- **Controles multimedia del sistema.** Windows y Android muestran Melomaniac con su nombre e icono.
- **Audio.** Búfer de escritorio más robusto y registro de diagnóstico rotativo, sin credenciales.
- **Spotify más ligero.** Unos 18 MB menos de memoria en PC y el soporte de Spotify carga en cerca de la mitad del tiempo.
- **Paquetes de escritorio más pequeños y CJK en Linux.** Se quitan fuentes que no se usaban (unos 108 MB instalados). Los paquetes `.deb`, `.rpm` y de Arch exigen ahora Noto CJK; el AppImage y el `.tar.gz` la incluyen para sistemas sin fuentes japonesas, coreanas ni chinas.

## v5.12.0 — Arreglos en Android y Linux, temas propios y mejores coincidencias (2026-12-26)

[Descargar Melomaniac 5.12.0](https://github.com/Brimx/Melomaniac/releases/tag/v5.12.0)

- **Las listas de canciones de Android vuelven a funcionar.** Tocar, mantener y el menú ⋮ responden en playlists, álbumes y carpetas, y tocar una canción sin archivo local la reproduce en streaming. Las listas tienen barra de desplazamiento arrastrable, y al deslizar una canción va a la cola o a favoritos.
- **Sonido en Linux.** El AppImage, el `.tar.gz` y los paquetes nativos usan su propia biblioteca de audio en vez de la del sistema, que no podía cargar.
- **Biblioteca más rápida en el móvil.** Cambiar entre Apple Music, Spotify y YouTube Music monta solo las tarjetas a la vista.
- **Temas propios.** Elige cuatro colores con vista previa; el resto de la paleta se calcula y se mantiene legible. Nuevos estilos de esquinas, barras y cristal, y cuatro fondos japoneses.
- **Reproductor en horizontal.** Portada a la izquierda; datos y controles a la derecha.
- **La canción correcta.** Karaokes, covers, tributos y versiones en otro idioma ya no sustituyen al original; se reconocen mejor las etiquetas, los nombres japoneses y los temas de más de 20 minutos.
- **Importar archivos de playlist.** Los archivos de Exportify, Soundiiz, iTunes y Windows conservan artista y título, y las importaciones de texto buscan sus portadas.
- **Sesiones del navegador en Linux.** Se leen navegadores Flatpak como Brave y la sesión se recupera tras un llavero bloqueado.

## v5.11.0 — Optimización nativa en Android, menor memoria en escritorio, sincronización y catálogo agrupado (2026-12-26)

[Descargar Melomaniac 5.11.0](https://github.com/Brimx/Melomaniac/releases/tag/v5.11.0)

> [!IMPORTANT]
> **Si usas la 5.11.0 en Android o Linux, necesitas actualizar.** Tiene dos fallos graves:
>
> - **Android:** tocar, mantener o abrir ⋮ en las canciones de playlists, álbumes y carpetas no hace nada.
> - **Linux:** el AppImage no reproduce sonido en sistemas basados en Arch, ni con `mpv` instalado. El `.tar.gz` y los paquetes nativos comparten la causa y pueden fallar, según la distribución.
>
> Los dos están corregidos en la [5.12.0](https://github.com/Brimx/Melomaniac/releases/tag/v5.12.0). En Android, instálala encima de la 5.11.0: no desinstales, o perderás tus datos. Estos fallos no afectan a Windows ni a macOS.

- **Navegación y listas nativas en Android + Media3 1.11.2.** Nuevas extensiones nativas Flutter en Android (`flet-indexed-stack` para cambiar de vista al instante sin reconstruir pantallas y `flet-track-list` con `SliverFixedExtentList` y caché de miniaturas en disco), `PcmSpectrumSink` inactivo cuando el visualizador está cerrado y Media3 1.11.2 blindado para dispositivos Motorola (sink PCM de 16 bits, `Equalizer` bajo demanda en `STATE_READY`, continuidad en segundo plano, carátulas `data:` y diagnóstico persistente de cierres en F2).
- **Menos memoria y arranque más rápido.** Windows dibuja con Skia y comparte contextos TLS (reducción de más del 60 % en RAM, hasta ~412–473 MB en prueba) y Linux libera memoria temporal de portadas. En escritorio y móvil, el arranque difiere librerías pesadas, esqueletos ocultos e inicialización de `libmpv` para abrir antes.
- **Correcciones de sincronización y residente en segundo plano.** Sincronizar completa ahora las canciones que ya faltaban en el destino sin duplicar pistas bajo otro título o edición (con **Añadir las que faltan** para vínculos previos y avisos de revisión en el menú lateral e Inicio), envía avisos discretos solo cuando hubo novedades, añade el residente opcional `--background` que espera red y bandeja tardía, y mantiene operativos los vínculos de Apple Music ante la rotación de tokens. Volver a importar una playlist o pulsar **Buscar canciones nuevas** en Biblioteca añade además únicamente las pistas nuevas con deduplicación por ISRC, álbum y versiones (`Demo`, `Live`, `Remix`, `Radio Edit`, `Clean`, `Explicit`).
- **Catálogo agrupado en Biblioteca y reparador de tags.** Explora tu Biblioteca por **Artistas**, **Álbumes**, **Géneros** y **Años** con fotos de artista en caché, y limpia los metadatos locales por lote o pista individual con vista previa y compatibilidad ID3v2.3 / Apple Music iOS. Biblioteca → Importar playlist admite además `M3U`, `M3U8`, `TXT`, `CSV`, `PLS`, `WPL`, `XSPF` y `XML` con confirmación ante duplicados. En tus carpetas propias también puedes buscar portadas que faltan y exportar listas sin pasar por Gestión.
- **Calidad de audio por red, Descargas e información de streaming.** Elige calidades distintas para Wi-Fi y datos móviles, cambia la calidad o abre Configuración directo desde Descargas, activa el ahorro de datos o pausa automática en redes medidas (`ConnectivityManager` en Android), consulta `≈MB/h` y ve formato, códec, bitrate y frecuencia en vivo en el reproductor.
- **Transferencias más fiables e informes claros.** Transferir a YouTube Music ya no añade canciones equivocadas: lo dudoso queda para revisar y la música clásica se compara por intérpretes, obra y movimiento. Transferir, importar y sincronizar muestran informes detallados.
- **Audio lossless con extensiones (opcional).** Pega la dirección de un addon compatible o conecta tu servidor OpenSubsonic/Navidrome para escuchar y descargar en FLAC con YouTube como respaldo. Melomaniac no incluye proveedores.
- **Tema del sistema y más de 70 correcciones.** Detección real del tema del sistema (Sala/Washi), Flow con indicador de carga estable al cambiar la mezcla, cierre de sesión completo que limpia la pestaña remota en Biblioteca conservando `Local`, descargas que ya no se pausan solas ante errores, favoritos fiables, protección contra corrupción de archivos y paginación paralela en Spotify (343 pistas/página).

## v5.10.2 — Matching de reproducción, respaldo de streaming y Flow con Spotify (2026-12-23)

[Descargar Melomaniac 5.10.2](https://github.com/Brimx/Melomaniac/releases/tag/v5.10.2)

- **Precisión y velocidad de reproducción.** Matching sin acentos, validación estricta de las excepciones de reproducción, consultas de YouTube Music por artista principal y el cliente `IOS_PRODUCER` de Innertube reducen canciones equivocadas y fallbacks a yt-dlp; la precarga de cola calienta las próximas cuatro pistas con dos trabajadores en paralelo.
- **Revisión manual.** Las pistas ambiguas abren un selector de candidatos en vez de fallar en silencio, y los títulos con `remasterizado` se reconocen como calificadores débiles.
- **Flow con Spotify.** Las playlists propias y los favoritos de Spotify alimentan el perfil de Flow, con el texto de alcance del perfil corregido en español e inglés.
- **Sesiones de Apple Music y dependencia nativa.** Los bearer públicos caducados de `config/.env` se ignoran y renuevan desde el bundle actual de Apple, así las sesiones activas siguen funcionando; la extensión Rust de metadatos usa ahora `pyo3` 0.29.0 (GHSA-36hh-v3qg-5jq4, #14).

## Melomaniac v5.10.0 — Flow, sincronización de playlists, lanzamientos en Inicio y estadísticas de escucha (2026-12-21)

[Descargar Melomaniac 5.10.0](https://github.com/Brimx/Melomaniac/releases/tag/v5.10.0)

- **Perfil Flow y descubrimiento.** Personaliza tu perfil local de Flow con apodo y foto, activa o desactiva fuentes, elige semillas, excluye artistas sin alterar tu Biblioteca y ajusta el deslizador de mezcla para renovar recomendaciones al instante junto con artistas relacionados y Esenciales.
- **Lanzamientos recientes en Inicio.** Descubre álbumes, EPs y sencillos recientes de los artistas de tu perfil directamente en Inicio mediante Deezer, con caché de 24 horas para lanzamientos y de 7 días para retratos de artistas.
- **Sincronización de playlists y modo espejo.** Mantén tus playlists sincronizadas entre plataformas o con carpetas locales de descargas (vista Sincronizar y `--sync-once`). El modo espejo retira del manifiesto local las pistas eliminadas en el origen sin borrar archivos de audio en disco ni afectar otras playlists que compartan ese manifiesto.
- **Importación de favoritos multi-cuenta.** Importa tus canciones favoritas desde todas las cuentas conectadas (YouTube Music, Apple Music y Spotify) en un solo flujo, con aviso detallado si alguna cuenta falla.
- **Pulido visual, Novedades y reproducción.** Elige la intensidad de la textura Seigaiha, disfruta de un fondo difuminado en Reproduciendo que se detiene suavemente al perder el foco, repasa los cambios en el nuevo diálogo **Novedades** tras actualizar (también en Config → Acerca de) y obtén mejoras en reproducción de escritorio (`libmpv`) y Android (Media3).
- **Estabilidad previa al lanzamiento e i18n.** Resuelta la carga de portadas en Inicio y el repintado de la pestaña Inicio en Biblioteca, mejorada la detección de sesión revocada en Spotify y unificados los catálogos en español e inglés.

## v5.9.1 — Corrección de renderizado del AppImage en Linux (2026-12-20)

[Descargar Melomaniac 5.9.1](https://github.com/Brimx/Melomaniac/releases/tag/v5.9.1)

- **Renderizado en Linux.** Las compilaciones de Linux, incluido el AppImage, ahora renderizan con Skia en lugar de Impeller. Impeller dejaba la ventana en blanco en máquinas virtuales y entornos con renderizado por software como el test del catálogo de AppImage, aunque la app ya hubiera arrancado correctamente. Puedes volver a Impeller con `FLET_NO_IMPELLER=false`.

## v5.9.0 — Audio v2: libmpv en escritorio, Media3 en Android, ecualizador y efectos (2026-12-19)

[Descargar Melomaniac 5.9.0](https://github.com/Brimx/Melomaniac/releases/tag/v5.9.0)

- **Nuevos motores de audio.** En escritorio la reproducción pasa a `libmpv`, con `flet-audio` como respaldo, y Android a AndroidX Media3/ExoPlayer mediante la nueva extensión `flet-media3-audio`, con sesión multimedia, notificación permanente y controles en pantalla de bloqueo.
- **Ecualizador y efectos.** Nuevo panel de Audio con ecualizador de 10 bandas y presets, normalización de volumen, velocidad de reproducción con corrección de tono, balance, mono y selección de dispositivo de salida, guardados entre sesiones.
- **Espectro en tiempo real.** El visualizador ahora lee muestras de audio en vivo, así que el espectro sigue lo que suena en escritorio y Android sin archivos temporales.
- **Reproductor más ligero.** El reproductor monta una sola vista, elimina el costo de `saveLayer`, suspende su trabajo de UI cuando la ventana está oculta o sin foco y cachea el disco de vinilo como textura de GPU.
- **Biblioteca.** Importa playlists y álbumes remotos directo a la biblioteca local desde tarjetas de Biblioteca y el detalle de álbumes, sin descargar audio.
- **Pulido de Android.** La escala de texto queda acotada, los swatches de tema sobreviven a la bienvenida y los controles Media3 se mantienen sincronizados con metadatos, portada y botones anterior/siguiente de la cola.

## v5.8.1 — Corrección de reproducción en streaming en Windows (2026-12-16)

[Descargar Melomaniac 5.8.1](https://github.com/Brimx/Melomaniac/releases/tag/v5.8.1)

- **Streaming en Windows.** Los streams de audio DASH (`ftypdash`) devueltos por Innertube se remuxean a M4A estándar con FFmpeg en Windows para que las pistas suenen con normalidad en lugar de saltar de inmediato a la siguiente canción.
- **FFmpeg gestionado al arrancar.** El directorio gestionado `bin/` se registra antes de montar la interfaz de escritorio para que reproducir al instante tras abrir la app encuentre FFmpeg de inmediato.

## v5.8.0 — Feedback móvil, hojas modales y aleatorio (2026-12-14)

[Descargar Melomaniac 5.8.0](https://github.com/Brimx/Melomaniac/releases/tag/v5.8.0)

- **Feedback en móvil.** El formulario respeta la escala de interfaz y de texto. La etiqueta de consentimiento se ajusta al ancho y las acciones siguen accesibles en pantallas estrechas.
- **Hojas modales.** Se recupera el contenido de los menús que aparecían en blanco y se conserva el espacio para la barra de navegación del sistema.
- **Reproducción.** El modo aleatorio comparte la misma cola en playlists, álbumes, carpetas locales y catálogo. Reactivarlo mezcla las pistas pendientes y el aleatorio inteligente varía los artistas al inicio de la cola.

## v5.7.0 — Inicio de Biblioteca, APK de Android y catálogo anónimo de YouTube Music (2026-12-14)

[Descargar Melomaniac 5.7.0](https://github.com/Brimx/Melomaniac/releases/tag/v5.7.0)

- **APK de Android:** esta versión incluye un APK ARM64 de Android mayormente estable tras pruebas extensas (aún sujeto a refinamientos y correcciones según el uso real en dispositivos). Todos los `BottomSheet` móviles respetan la barra inferior del sistema con `SafeArea`, y `MediaSession` en Android añade controles de Aleatorio y Repetir.
- **Biblioteca:** nuevo Inicio de Biblioteca con hasta seis fijados, recientes y accesos a playlists, canciones favoritas, descargas y archivos locales. Crea playlists con carátula local personalizada y detecta automáticamente la carpeta de descargas en Local.
- **Buscar y Gestión:** explora y reproduce el catálogo público de YouTube Music (canciones, álbumes y artistas) sin sesión activa, con respaldo anónimo si la sesión expiró. Los detalles de artista y álbum ya no desplazan el riel de navegación, y añadir canciones a una playlist existente muestra progreso y omite las que ya están.
- **Reproducción y letras:** cola y autoplay más claros, Letras y Cola refinadas y correcciones de Aleatorio/Repetir en SMTC de Windows. NetEase complementa a LRCLIB cuando no hay letras utilizables, filtrando respuestas de solo créditos.

## v5.6.0 — Estabilización de Android, controles multimedia y correcciones de matching (2026-12-12)

[Descargar Melomaniac 5.6.0](https://github.com/Brimx/Melomaniac/releases/tag/v5.6.0)

- **Android Beta:** APK ARM64 separado con SpotAPI sobre `requests`, certificados TLS persistentes, recuperación de cuenta de Apple dentro de la app y diálogos móviles mejorados.
- **Sesiones y recuperación:** las credenciales se guardan atómicamente, distinguiendo rechazo confirmado de fallos temporales del proveedor; descargas y transferencias se registran en SQLite y nunca sobrescriben música existente sin verificar.
- **Controles multimedia:** controles SMTC en Windows y Now Playing en macOS, y la sesión multimedia de Android se mantiene activa entre pistas. Linux conserva MPRIS.
- **Matching y letras:** las ediciones explícita y limpia se separan en la caché, se evalúan más candidatas de YouTube y los fallos transitorios de LRCLIB ya no se guardan como ausencia de letra.

## v5.5.1 — Reproducción en Windows y correcciones de escritorio (2026-12-12)

[Descargar Melomaniac 5.5.1](https://github.com/Brimx/Melomaniac/releases/tag/v5.5.1)

- **Reproducción en Windows:** el audio DASH fragmentado se remultiplexa a M4A estándar para que las pistas de YouTube ya no se salten; cuando hace falta FFmpeg, la app ahora lo explica.
- **Ediciones e inicio de sesión:** las ediciones explícita y limpia se conservan en reproducción y descargas de YouTube, y el inicio con navegadores Chromium en Linux reintenta con el llavero del sistema (Secret Service).

## v5.5.0 — Estabilización Android Beta, Radio/Autoplay y runtime del AppImage de Linux (2026-12-09)

[Descargar Melomaniac 5.5.0](https://github.com/Brimx/Melomaniac/releases/tag/v5.5.0)

- **Android Beta:** inicio de sesión `AuthWebView` a pantalla completa con soporte de popups, bloqueo de deep links, verificación en vivo con rollback y diálogo móvil de credenciales limpio; acciones de Gestión móvil, navegación Atrás en Biblioteca/Buscar/WebView, unidad funda + vinilo centrada con tirador Neo-Ukiyo deslizable hacia abajo y descargas nativas sin FFmpeg con detección real de contenedor.
- **Autoplay y radio:** extiende la cola al terminar, inicia una radio desde una canción o consulta pistas similares; se priorizan copias locales disponibles.
- **Escucha y accesibilidad:** aleatorio inteligente, repetición A–B, traducción de letras, distintivo explícito, respaldo en LRCLIB ante falsos instrumentales, controles multimedia de Windows (SMTC) y reordenación por arrastre en Gestión.
- **Estabilidad y empaquetado:** `yt-dlp 2026.12.6`, caché local de streams, AppImage de Linux con GStreamer + `libmpv` verificados sin red y `unittest` en CI con Python 3.14. Consulta el [detalle completo](CHANGELOG.es.md#550--2026-12-09--estabilización-android-beta-radioautoplay-y-runtime-del-appimage-de-linux).

## v5.4.0 — Mejoras de escritorio y yt-dlp, licencia GPL-3.0 y Android Beta (2026-12-08)

[Descargar Melomaniac 5.4.0](https://github.com/Brimx/Melomaniac/releases/tag/v5.4.0)

> **AppImage repackaged (2026-12-08):** the Linux AppImage first published with this release could not start because its bundled media libraries were incomplete. It has been replaced. If you downloaded it recently and it did not open, download it again from this release or from the [downloads page](https://melomaniac.dev/). The filename is unchanged, so delete the old copy first.

> **AppImage reempaquetado (2026-12-08):** el AppImage de Linux publicado inicialmente con esta versión no podía iniciarse porque le faltaban bibliotecas multimedia. Ya fue reemplazado. Si lo descargaste hace poco y no abrió, descárgalo de nuevo desde esta versión o desde la [página de descargas](https://melomaniac.dev/). El nombre del archivo no cambió: borra la copia anterior antes.

- **Escritorio (Linux, Windows, macOS — Estable):** coincidencias de audio más estrictas (título, artista, edición y duración) con respaldo en YouTube, streaming en Linux sin ventana de video si falta FFmpeg, editor de metadatos locales desde el reproductor, cola en ventana con precarga en segundo plano, visualizador CAVA más fluido, giro continuo del vinilo sin pausas entre vueltas, transporte centrado y desplazamiento automático de títulos largos.
- **Licencia:** Melomaniac pasa de MIT a **GNU GPL v3.0** por compatibilidad con `spotapi` (GPL-3.0) y `mutagen` (GPL-2.0-or-later).
- **Android (Beta — `arm64-v8a`, Android 7.0+):** port móvil inicial sobre la misma base de código con `MobileShell`, `NavigationBar` inferior, mini-reproductor, cola en `BottomSheet`, login in-app con la extensión `flet_auth_webview` (`CookieManager` nativo) y transferencia de sesiones `MELO1:` desde PC. Etiquetado como **Beta** (sujeto a cambios y correcciones; descargas directas `m4a`/`opus` sin FFmpeg, audio con pantalla apagada y permisos runtime en Android 13+ en revisión).
- **Actualización.** En binarios de escritorio compatibles desde `5.0.0`, abre **Config → Acerca de**. Para `.deb`, `.rpm` o pacman, usa tu gestor de paquetes.

## v5.3.1 — Corrección de runtime a Python 3.14 en binarios standalone (2026-12-04)

[Descargar Melomaniac 5.3.1](https://github.com/Brimx/Melomaniac/releases/tag/v5.3.1)

- **Python 3.14 empaquetado en todas las plataformas.** Los binarios standalone para Windows, Linux y macOS ahora se compilan y empaquetan con Python `3.14` en lugar de `3.12`, igualando el runtime validado para Flet `1.1.2` y corrigiendo regresiones presentes en los builds con `3.12`.
- **Desarrollo local consistente.** Se añadió `.python-version` (`3.14`) para mantener alineados los entornos de desarrollo.
- **Actualización.** En binarios compatibles desde `5.0.0`, abre **Config → Acerca de**. Para `.deb`, `.rpm` o pacman, usa tu gestor de paquetes.

## v5.3.0 — macOS, barra personalizada, FFmpeg en 1 clic y correcciones críticas (2026-12-03)

[Descargar Melomaniac 5.3.0](https://github.com/Brimx/Melomaniac/releases/tag/v5.3.0)

- **Streaming sin FFmpeg en Windows y macOS (#6).** Reproducir canciones sin descargar vuelve a funcionar sin exigir FFmpeg en Windows/macOS. Si usas *Descargas*, Melomaniac detecta las dependencias externas y ofrece instalar FFmpeg LGPL (verificado por SHA-256) en 1 clic desde la propia app; los paquetes nativos de Linux ya incluyen `ffmpeg` y `zstd`, y Windows incluye `zstd.exe` para parches delta.
- **Soporte para macOS Apple Silicon.** Nuevo paquete `Melomaniac-v5.3.0-macos-arm64.dmg` (sin notarizar; aplica Gatekeeper en el primer arranque).
- **Barra de título personalizada.** Ventana integrada al tema activo con arrastre nativo y controles propios.
- **Correcciones de UI y reproductor.** Resuelta la vista en blanco/gris al enviar feedback o mostrar alertas en el editor de metadatos (#7), el giro continuo del vinilo al pausar/reanudar y reabrir *Reproduciendo* (#4), y chips compactos en el onboarding.
- **Arranque más rápido.** Clientes de plataforma y autenticación se difieren fuera del loop inicial.

## v5.2.0 — Biblioteca local más rápida (2026-11-29)

[Descargar Melomaniac 5.2.0](https://github.com/Brimx/Melomaniac/releases/tag/v5.2.0)

- **Carga y navegación más fluidas.** La biblioteca local reutiliza miniaturas persistentes y las invalida cuando cambia el archivo o la portada. Con 1.000 pistas, la primera fila apareció en ~1,2 s en el banco de pruebas, frente a ~4,6 s antes; al reabrir el índice, en ~0,4 s.
- **Lectura nativa opcional.** Una extensión Rust lee etiquetas y portada en una sola apertura. Si no está disponible, Melomaniac usa Mutagen y muestra el mismo resultado; WAV y la escritura de metadatos siguen en Mutagen.
- **Empaquetado.** Linux y Windows incluyen la extensión en los binarios. El ZIP fuente trae el crate y `scripts/build_native.py` para compilarla.
- **Actualización.** En binarios compatibles desde `5.0.0`, abre **Config → Acerca de**. El delta requiere una instalación compatible de `5.1.0` y `zstd`; en los demás canales compatibles se ofrece el paquete completo. Para `.deb`, `.rpm` o pacman, usa el gestor del sistema. Desde `4.12.0` o anterior, instala el paquete nuevo desde GitHub.

## v5.1.0 — Multilenguaje ES/EN y correcciones de UI (2026-11-28)

- **Interfaz en español e inglés.** Elige el idioma en **Config → Apariencia** y reinicia. Se traducen Inicio, Buscar, Gestión, Biblioteca, Descargas, Config, el reproductor, la bienvenida, los diálogos y los mensajes de conexión, actualizaciones y feedback. Los catálogos admiten variantes regionales.
- **Gestión más estable.** Cambiar entre Lista, Doble y Preview, organizar o dividir ya no deja el área de canciones en gris. El reporte de transferencia se ajusta a su contenido y deja de mostrar un hueco vacío cuando hay pocas incidencias.
- **Reproductor y diálogos.** El subrayado de pestañas vuelve a animarse, las letras no se congelan al cambiar de pista y Reproduciendo abre y cierra con movimiento contenido. Exportar, Transferir y Organizar usan el segmentado afilado.
- **Actualización.** Desde `5.0.1` usa **Config → Acerca de**. Si instalaste `.deb`, `.rpm` o pacman, actualiza con tu gestor. Desde `5.0.0` o anterior, descarga e instala el paquete nuevo desde GitHub.

## v5.0.1 — Corrección crítica de sesiones y playlists públicas (2026-11-28)

- **Conexiones en Windows.** Melomaniac detecta los perfiles de Firefox, incluidos los de Microsoft Store. Si Chromium bloquea el archivo de cookies o Windows impide leerlo, Config muestra un diagnóstico para el perfil elegido.
- **Playlists públicas.** Apple Music respeta el país del enlace y permite reintentar si falla la obtención del token público. YouTube Music puede leer playlists públicas sin cuenta, incluso si la sesión anterior caducó. «Me gusta» sigue requiriendo sesión.
- **Actualización desde 5.0.0.** En instalaciones compatibles, abre **Config → Acerca de** para actualizar. Si instalaste el paquete `.deb`, `.rpm` o de pacman, instala el paquete nuevo con tu gestor. Desde `4.12.0` o anterior, descarga e instala el paquete de GitHub.

## v5.0.0 — Biblioteca local, nueva identidad y actualizaciones firmadas (2026-11-27)

Esta versión reúne los cambios posteriores a `v4.12.0`. Puedes marcar pistas y playlists como favoritas, editar etiquetas, portada y letras de archivos locales, y seguir las descargas agrupadas por playlist. La interfaz estrena logotipo, el tema claro Washi y escalas independientes para texto e interfaz.

Desde `v4.12.0`, la migración requiere instalar un paquete nuevo desde GitHub. Las instalaciones compatibles de `v5.0.0` pueden verificar y aplicar actualizaciones posteriores desde Config. En Linux se añaden paquetes `.deb`, `.rpm` y pacman que se actualizan con su gestor.

Para enviar comentarios, pulsa `F2` o entra en **Config → Acerca de**. El diagnóstico es opcional y el reporte se publica como issue en GitHub. Revisa qué compartes antes de enviarlo.

## v4.12.0 — Buscar, sesiones opcionales y uso diario (2026-11-20)

Buscar pasa a tener vista propia, con acciones para añadir pistas a playlists o a la cola. La Biblioteca local y Gestión se pueden usar sin conectar plataformas; Inicio muestra playlists abiertas o escuchadas recientemente. Se afinaron la interfaz Neo-Ukiyo, la cola, el almacenamiento de descargas y el streaming sin ventana de vídeo.

## v4.11.1 — Fiabilidad de transferencias, descargas y onboarding (2026-11-18)

**Mejoras y correcciones:**
- **Reproducción por streaming y Biblioteca:** soporte para reproducir playlists completas en streaming sin descargar y actualización automática de la Biblioteca al terminar las descargas.
- **Transferencias y coincidencia más precisas:** bloqueo de cambios de playlist/destino mientras hay una transferencia activa, rechazo estricto de coincidencias dudosas (`< 85%`) para pistas locales, eliminación de falsos positivos en títulos asiáticos, con artista vacío o con palabras de cover/karaoke/tributo, y mejor manejo de límites (`429`) y errores de sesión en YouTube, Apple Music y Spotify sin crear playlists parciales ni perder el enlace de playlists creadas a medias.
- **Descargas más seguras:** serialización de descargas paralelas con el mismo nombre de archivo, filtro de directos y vídeos largos también en enlaces directos de YouTube, respeto del formato pedido al omitir existentes y reanudación más limpia tras pausar.
- **Onboarding y sesión de Spotify:** detección de sesiones abiertas de Spotify también cuando solo está presente `sp_dc`, chips con el estado de sesión detectado directamente en la bienvenida, mensaje de verificación en curso en el asistente y restauración correcta de los atajos de teclado al cerrar el onboarding.
- **Ajustes, letras en vivo y estabilidad:** aplicación inmediata al activar/desactivar o cambiar proveedor de letras en la pista en curso, soporte real de «Navegador preferido» en Config (global y con excepciones por plataforma desde «Guardar y Aplicar» en el asistente, abriendo «Abrir y iniciar sesión» en el navegador elegido con fallback al del sistema si no está disponible), escritura segura de ajustes concurrentes, reintento de portadas fallidas en sesión y mejor retención de tareas en segundo plano.

---

## v4.11.0 — Sala de escucha, Reproduciendo, Letras y Streaming (2026-11-17)

**Novedades:**
- **Nueva identidad «Sala de escucha» e Inicio:** vista **Inicio** con accesos rápidos y última reproducción, rail lateral colapsable, foco por regiones con atajos de teclado (`Ctrl+K`, `/`, `Q`, `M`, `Espacio`, `Esc`), onboarding con fondo animado de vinilo/constelación y estética uniforme en tarjetas, botones y diálogos.
- **Escena Reproduciendo a pantalla completa:** abre al pulsar la miniatura del reproductor; incluye disco giratorio, tinte ambiental OLED extraído de la portada, portadas nítidas de alta resolución y panel lateral de `Cola` / `Letra` ocultable.
- **Letras sincronizadas (LRCLIB):** letras en tiempo real en la pestaña `Letra` y en la escena **Reproduciendo**, con opción en Config para guardar archivos `.lrc` o incrustarlas en tus descargas.
- **Reproducción sin descargar:** escucha pistas remotas directamente vía `yt-dlp` desde el menú contextual de Biblioteca y de las filas de Gestión sin guardar archivos en disco, descartando directos y verificando candidatos.
- **Fundido (crossfade) y Reanudar al abrir:** transiciones suaves entre canciones (`1–3 s`), opción para recordar la última pista y posición al reabrir la app, y compatibilidad con orden persistente en Biblioteca.
- **Biblioteca renovada:** tarjetas con lomo obi, búsqueda de playlists y búsqueda por canción/artista/álbum dentro de cada playlist o carpeta (compatible con `Ctrl+K` / `/`), filtros rápidos (`Con canciones`, `+100 pistas`, `Sincronizada hoy`), separación `Carpetas` / `Playlists` en Local y orden de estantes persistido entre Biblioteca y Config.
- **Configuración completa (8 secciones) y aviso de actualizaciones:** secciones de Conexiones, Reproducción, Descargas, Biblioteca, Accesibilidad, Apariencia, Datos y Acerca de, con interruptor opcional para comprobar nuevas versiones al abrir.
- **Caché de playlists y portadas:** apertura instantánea de playlists de plataforma ya visitadas (refresco en segundo plano) y caché persistente de carátulas en disco.

**Correcciones y estabilidad:**
- **Reproductor y crossfade:** corregido el cruce de audio al pausar/cambiar pista o limpiar la cola durante un fundido, corte temprano de la última canción, ticker detenido tras crossfade automático, restauración en posición `0`, tolerancia ante ajustes corruptos y salto limpio de archivos faltantes en disco.
- **Descargas en cola:** encolar durante pausa o tras cancelar abre una sesión nueva sin pisar eventos; reanudar y reintentar conservan la carpeta y formato de cada pista; escritura única del manifiesto al cerrar la sesión.
- **Gestión y Post-mortem:** «Fusionar playlists» disponible también sin playlist cargada, bloqueo del cambio de destino durante una transferencia en curso, motivos reales de fallo en Post-mortem con exportación JSON funcional y apertura directa desde «Ver Detalles».

---

## v4.10.0 — Gestión completa, catálogo y reconocimiento cruzado (2026-11-13)

**Novedades:**
- **Gestión renovada y barra contextual:** elige directamente entre tus playlists sincronizadas en Biblioteca (con URL/ID plegado bajo «Avanzado»), selecciona el destino y valida la sesión en vivo dentro del diálogo **Transferir**, y usa la barra contextual sobre la tabla (**Transferir**, **Organizar**, **Dividir**, **Reorganizar**, **Descargar**, **Exportar**) que aparece solo cuando hay una playlist cargada.
- **Fusionar playlists sin duplicados:** combina varias playlists de plataforma, carpetas locales o manifiestos desde el botón **Fusionar** de la cabecera, con deduplicación opcional y vista previa.
- **Explorar catálogo desde Gestión:** busca **Canciones**, **Álbumes** y **Artistas** en YouTube Music, Apple Music y Spotify desde el botón **Catálogo** y añade pistas directamente a tu lista o a otra playlist.
- **Exportar y añadir a plataformas:** lleva pistas o carpetas locales directamente a una playlist existente o nueva en tu plataforma favorita.
- **Importar playlists sin descargar:** guarda playlists de plataformas como manifiestos locales ligeros en Biblioteca para consultarlas, reproducir coincidencias existentes o recuperar pistas faltantes más adelante.
- **Panel lateral de cola de reproducción:** abre la cola con empuje animado a la derecha (`Cola` / `Letra`) sin tapar la lista ni perder fluidez.
- **Atajos y menús contextuales:** menú «⋮» y clic derecho unificados, selección múltiple en detalle de Biblioteca, reproducción aleatoria por contexto y atajos de teclado.

**Correcciones y rendimiento:**
- **Reconocimiento cruzado sin descargas duplicadas:** si una canción de una playlist ya está descargada en otra playlist o carpeta local, Melomaniac la reconoce, permite reproducirla y la omite al descargar sin duplicar archivos ni ensuciar el manifiesto de la playlist.
- **Botones de plataforma en Biblioteca:** corregido el fallo por el cual las pestañas de fuente desaparecían al volver desde el detalle de una playlist o carpeta.
- **Actualización a Flet 1.1.2 y fluidez general:** listas virtualizadas más ágiles al desplazarse o pasar el ratón, cambios instantáneos entre Gestión, Biblioteca, Descargas y Config, recuperación de alternativas sin mostrar URLs ni orígenes internos, e indicador de sesión guardada en el asistente de Spotify.

---

## v4.9.0 — Fiabilidad de descargas y portadas (2026-11-08)

**Novedades:**
- **Panel de resultados de descarga:** al terminar una tanda ves qué se descargó, qué ya existía, qué falló y qué quedó sin intentar, con formato, duración, ruta y motivo. Desde ahí puedes rebuscar una pista en YouTube, ver los cinco candidatos con su duración y elegir otro, o reintentarla en otro formato.
- **Descargas por playlist:** cada playlist va a su propia carpeta con un manifiesto que conserva el orden original. En Biblioteca aparecen como playlists descargadas dentro de Local.
- **Pausa real:** pausar detiene también la pista en curso y deja el archivo a medio bajar; al reanudar continúa desde ese punto, no desde cero.
- **Recalcular portadas:** Config permite revisar y reemplazar las portadas de archivos ya descargados, mostrando cuántas cambiarían y desde qué fuente antes de escribir nada.

**Correcciones:**
- **Sesión validada antes de transferir:** el botón ya no confía en una sesión sin comprobar y avisa con un mensaje claro cuando el destino no responde.
- **Portadas de álbum primero:** las miniaturas de vídeo de YouTube dejan de colarse como carátula; se descartan siempre que exista artwork de álbum.
- **Recorte de bordes:** una portada 16:9 o con barras laterales se recorta en el borde en vez de quedar con márgenes, sin tocar imágenes ya correctas.
- **Mejor coincidencia en YouTube:** se consultan los cinco mejores resultados y se elige el que coincide en título, artista y duración, descartando directos y vídeos de más de 20 minutos.
- **Metadatos completos:** el artista se deriva del álbum o del nombre del archivo cuando la pista no lo trae, en lugar de escribirse vacío.
- **Biblioteca local más rápida:** reabrir una carpeta ya no relee las etiquetas de todos los archivos; con 300 pistas, el segundo acceso baja de 0,57 s a 0,014 s.

**Interfaz:**
- **Phosphor Icons** en toda la app, con geometría y padding normalizados.
- El panel de cola de reproducción se desliza sin redimensionar las listas, y el rail se colapsa sin saltos.

---

## v4.8.2 — Bienvenida guiada, binarios standalone y actualizaciones (2026-11-06)

**Novedades:**
- **Bienvenida de primera ejecución:** recorrido guiado de siete pantallas (Gestión, Biblioteca/Descargas, preferencias, sistema y actualizaciones, y conexión de plataformas). Se muestra al abrir la app por primera vez y se puede reabrir desde Config.
- **Binarios sin instalar Python:** cada release incluye paquetes compilados: AppImage y `tar.gz` para Linux, instalador `Setup.exe` y ZIP para Windows, además del ZIP portátil del código fuente.
- **Acceso directo y actualizaciones:** crea el lanzador en el menú de aplicaciones (Linux) o el acceso del Escritorio (Windows portable) desde la bienvenida o Config. Config incluye un botón para comprobar nuevas versiones en GitHub. El lanzador del AppImage se actualiza solo al abrir una versión nueva.

## v4.8.0 — Reproductor integrado, sesión de navegador y MPRIS (2026-10-29)

**Novedades:**
- **Lanzadores de arranque rápido (`run.bat` y `run.sh`):** scripts automáticos para Windows y Linux/macOS que crean el entorno virtual, instalan dependencias y ejecutan la aplicación en un solo paso o doble clic.
- **Reproductor de audio nativo:** barra inferior interactiva con reproducción de audio local (FLAC, MP3, M4A, Opus, WAV), barra de progreso con arrastre (scrubbing), control de volumen, mute, cola de reproducción reordenable y modos de repetición/aleatorio.
- **Integración con el escritorio Linux (MPRIS):** soporte completo para widgets de sistema (Caelestia, Quickshell, Waybar, KDE, GNOME, playerctl) y teclas multimedia físicas, con actualización de metadatos, posición en tiempo real y carátulas.
- **Detección de sesión desde el navegador:** conecta automáticamente tu cuenta de YouTube Music y Spotify leyendo las cookies seguras de Firefox o Chromium sin necesidad de exportar archivos JSON manualmente.
- **Módulo Config dedicado:** interfaz para personalizar la carpeta de descargas, formato de audio predeterminado, opciones de carátulas online y limpieza de almacenamiento en caché.
- **Creación de playlists desde carpetas locales:** botón en el detalle de Biblioteca para llevar cualquier carpeta de tu disco a Gestión y transferirla a Spotify, Apple Music o YouTube Music.

## v4.7.0 — Descargas de audio y mejoras de Biblioteca (2026-10-25)

**Novedades:**
- **Descargas de audio:** selecciona pistas de una playlist y guárdalas como MP3, M4A, Opus, FLAC o WAV. La app encuentra una coincidencia en YouTube, conserva solo el audio y añade metadatos y portada.
- **Control de la cola:** muestra el progreso y los resultados, y permite cancelar las descargas pendientes.
- **Acento visual:** se restaura el azul principal original `#4F8BFF` tras probar alternativas.

**Correcciones:**
- Se estabiliza la autenticación de YouTube Music y se recupera la carga de su Biblioteca ante respuestas de sesión caducada.
- La sincronización de playlists de Spotify deja de consultar secuencialmente cada detalle al cargar el catálogo.

**Alcance actual:** Descargas no incluye reproductor integrado ni poda automática de caché.

## v4.6.0 — Búsqueda más precisa y transferencias más resistentes (2026-10-23)

**Novedades:**
- **Búsquedas deduplicadas:** dos pistas equivalentes ya no consumen dos búsquedas simultáneas; comparten el mismo resultado.
- **Catálogo cirílico:** se prueba una transliteración latina cuando el título o el artista usan cirílico, además del fallback solo título.
- **Mejor coincidencia:** si una variante devuelve una coincidencia dudosa, se siguen probando variantes y se conserva la de mayor confianza.
- **Caché por lotes:** `search_cache.json` se guarda cada 25 entradas y al cerrar la transferencia, sin perder la reanudación.
- **Corte temprano:** tras 8 errores de red consecutivos la transferencia se detiene; las pistas restantes quedan como no procesadas en el reporte, no como «no encontradas».

**Incluye:** el reporte de cierre con alternativas, el rail flotante, la normalización de IDs/URLs, la paginación paralela de Apple Music y la migración a Flet 1.0.1 documentados en `4.5.2`.

**Correcciones:** eliminación de playlists de Spotify con el ID correcto, caché de alternativas resueltas, inserciones de Spotify más rápidas y errores de Biblioteca en Spotify/Apple Music.

## v1.0 — Primera versión funcional (2026-04-21) `224df51`

Primera entrega del proyecto. App de escritorio con Flet para transferir playlists entre **Spotify, YouTube Music y Apple Music**.

**Qué incluía:**
- Estructura inicial `app.py`, `auth_manager.py`, `cache_handler.py`, `core`, `engine`, `services`, `ui`.
- Autenticación básica y flujo de transferencia inicial.
- Base para el motor de matching y el wizard de configuración.

> Punto de partida. Todo lo posterior son iteraciones sobre esta base.

---

## v3.0.0 — Estabilización mayor + SpotAPI triple (2026-08-29) `0c0c882`

Salto de `v1.0` a `3.0`. Consolidación de más de 30 commits. No es solo un bump de número: es la versión donde el proyecto deja de ser prototipo.

**Novedades:**
- **Spotify vía SpotAPI** como tercera plataforma real: `searchV2/tracksV2`, `Login.from_cookies`, portadas desde `albumOfTrack.coverArt`, chunk de escritura `SPOTIFY_ADD_CHUNK=50`, wizard con 3 tabs (YT/Apple/Spotify).
- **Hunter Recovery** optimizado: tupla triple `(título, artista, duración_ms)` para tolerar remasterizaciones y versiones en vivo.
- **Fuentes locales** y dependencias: se añade `requirements.txt` vía `pip freeze`.

**Mejoras:**
- **Motor de búsqueda YT/Apple** reescrito: endpoint Apple migrado a `api.music.apple.com` (antes iTunes), pacing async corregido, se evita 429 en transferencias a Apple, cache de búsqueda persistida.
- **Fuentes tipográficas**: IBM Plex Sans estáticas por peso (300-700) desde `resources/fonts`, se elimina carga remota y síntesis falsa de pesos.
- **Refactors fase 1-3**: tokens centralizados en `ui/tokens.py` (fin duplicación de colores), `core/config.py` como single source (`PLATFORM_ORDER`, `NETWORK_CONCURRENCY`, etc.), `core/cache.py` con `make_cache_key/unwrap`, `engine/match.py:pack_search_result` unificado, `ui/main_ui.py:_on_state_changed` dividido en 7 helpers.

**Correcciones:**
- Migración auth Spotify a **PKCE** con plantillas de config y limpieza de `circuit_breaker` (fix cierre inesperado de la app).
- Compatibilidad **Flet 0.83 / 0.85 / 0.86.5**: `page.dialog` → `page.open/close`, correcciones de clases.
- Extracción de metadatos: antes se cortaban nombres con `-`, ahora se preserva `artista - título` completo via tupla de candidatos.
- Merge `beta` → `main` (#1) que reintegró Spotify y unificó velocidad de transferencia.

**Notas:** Se elimina carpeta `Versiones viejas/`. Última versión con `MelomaniacPass v5.0` en headers antes de normalizar a `v3.x`.

---

## v3.2.0 — Apple Music estable + ISRC y Mutagen (2026-08-30) `2218906` `78cb5a1`

**Novedades:**
- **ISRC como identificador auxiliar**: búsqueda exacta por ISRC cuando está disponible, batch de 25, burst de 50, endpoint `amp-api.music.apple.com`.
- **Mutagen** para metadatos de audio locales: lectura de ISRC/duración desde archivos, nuevo módulo `utils/audio_metadata.py`.
- **Tupla triple persistida** + cache mejorada (`duration_ms` preferido, `is_explicit`).

**Mejoras:**
- Parsers de texto/listas mucho más robustos: soporte `artist - title` / `title - artist`, múltiples entradas, brackets.
- Normalizer con limpieza de remaster/live/version.

**Correcciones:**
- Headers y docs normalizados de `v5.0` a `v3.2.0`. Tests nuevos `test_isrc_and_apple.py`.

---

## v3.3.1 — Diálogo de personalización + columna Álbum (2026-09-09) `485034b` + `d68d5cc`

**Novedades:**
- **Diálogo de personalización de playlist**: antes la descripción estaba hardcodeada; ahora se trae la real de YT/Apple/Spotify y se abre un overlay animado con capa de marca para editar **nombre y descripción** antes de crear.
- **Nueva columna Álbum** en la lista de canciones, alineada con el resto y con skeleton acorde.

**Correcciones:**
- **Backdrop del diálogo** pasa a ser hijo directo del `Stack` raíz — fix de render en Flet que provocaba glitches/overlay mal posicionado.

---

## v3.3.4 — Reestructuración modular (2026-09-11) `fec82d3`

Release de arquitectura, no solo features.

**Novedades / Cambios:**
- Reorganización de módulos: `auth_manager.py` → `ui/config_wizard.py` + `ui/auth_manager.py`, `utils/circuit_breaker.py` → `services/circuit_breaker.py`, nuevo `services/authentication.py`, `engine/audio_metadata.py` movido.
- Estructura `config/.gitkeep`, actualización `CHANGELOG.md` y docs bilingües a `v3.3.4`.

**Correcciones:**
- Alineación de imports y referencias tras el split. Tests de estructura nuevos.

**Mejoras:**
- Docs `README/ARCHITECTURE` actualizadas a `v3.3.4` con descripción de tupla triple + ISRC + `searchV2`.

---

## v3.3.5 — Pulido del diálogo de playlist (2026-09-13) `3db3bd6` (+`b451bde`)

**Mejoras:**
- **Diálogo de nombre/descripción** simplificado: de 239 líneas a ~90, mejor UX, validación y cierre más claro.
- Headers y docs bump a `v3.3.5`.

**Notas:** `b451bde` mejora el diálogo, `3db3bd6` es el commit que realmente sube la versión en todos los headers.

---

## v3.3.6 — DRY UI y fin de hardcodes (2026-09-13) `f3bb10b`

Refactor grande de UI sin cambios visibles drásticos, pero con mucho impacto en mantenibilidad.

**Mejoras:**
- Eliminación de clases/métodos duplicados en `ui/*`.
- **Valores hardcodeados → tokens**: todo pasa por `ui/tokens.py` (15 líneas nuevas).
- `ui/widgets.py` crece +194 líneas: fábrica común de widgets, `Option` fixes.
- `ui/config_wizard.py` y `ui/main_ui.py` reescritos (~30% menos líneas cada uno), mejor separación.
- `ui/telemetry.py` y `ui/song_row.py` ajustados para usar familias tipográficas centralizadas.

**Correcciones:** —

---

## v3.3.7 — Separación de responsabilidades en `core` (2026-09-13) `272692c`

**Novedades:**
- Nuevos módulos `core/availability.py` y `core/transfer.py` — se extrae lógica que estaba toda en `core/state.py` (de 157 líneas menos en `state.py`).
- `tests/test_core_helpers.py` añadido.

**Correcciones:**
- Fix de `import` en `config_wizard.py` (`48084d8`).
- Limpieza de imports y relaciones entre clases.

**Mejoras:** Estado más testeable, menos acoplamiento.

---

## v3.3.8 — Fix crítico de arranque (2026-09-16) `3830713`

**Correcciones — crítico:**
- **Fix de `kwargs` y declaraciones** (`3ab8198`) que impedían iniciar la app tras los refactors 3.3.6/3.3.7. Sin esto, la app no arrancaba.

**Mejoras:**
- Docs expandidas (`README.md` +222 líneas) con explicación de flujos y pre-requisitos.
- Ajustes en `engine/parsers.py` y `services/api_service.py` (20 líneas).

**Notas:** Bump a `v3.3.8` en todos los headers.

---

## v4.0.0 — Export local ordenado + rename a Melomaniac (2026-09-18) `1f136b0`

Salto mayor de versión.

**Novedades:**
- **Exportar a Archivo Local** como destino: nuevo `engine/exporters.py` (204 líneas) con `pathlib` + `FilePicker`, formatos **TXT/CSV/M3U8/XSPF**, path por defecto `~/Documentos/Melomaniac/Exports`.
- **Orden al pegar/exportar**: `engine/parsers.py` soporta `artist - title` y `title - artist` en todas las entradas, configurable vía `SegmentedButton` en pegar/nombrar/exportar.
- **Rename visible** `MelomaniacPass` → `Melomaniac`.

**Mejoras:**
- `ui/main_ui.py` +255 líneas: destino *Archivo Local (Exportar)*, diálogos completos de export.
- `core/config/state` añade `EXPORT_DEST_LABEL` y `local_parse/export order`.

---

## v4.1.0 — Doble vista Lista|Preview + scope (2026-09-18) `425e6b3` + `1e9444b`

Feature release más grande de la serie 4.x.

**Novedades:**
- **Doble vista `F6` Lista|Preview**: `Row` doble con reparent dinámico + `AnimatedSwitcher`, modos `Lista|Doble|Preview` con `SegmentedButton` nativo de Flet.
- **Scope**: `Todo|Visibles|Seleccionadas` para organizar/dividir, con `active_segment_keys` multi-selección.
- **NavigationRail** de 72px + `VerticalDivider` + `Stack` de módulos `Inicio/Biblioteca/Descargas/Config`.

**Mejoras:**
- `engine/organizer.py` +56: allowlist `artist/album/name/duration_ms`, multi-key sort, split normalizado `trim→Desconocido`, se descarta `platform`.
- `ui/song_row.py` +57: `SkeletonRow` animado (`opacity 0.45↔1.0 + scale 0.98↔1.0 600ms EASE_IN_OUT stagger 60ms`) y conteo responsive (`available//64 clamp 4-24` en `on_resize`).
- Docs a `v4.1.0`/`v4.x.x`, `.gitignore` actualizado, suite de tests obsoleta eliminada.

---

## v4.2.0 — Rebranding tipográfico (2026-09-20) `b371543`

**Novedades:**
- **Nuevas familias Stack Sans**: `Stack Sans Notch`, `Stack Sans Headline`, `Stack Sans Text` (5 pesos cada una) + familias IBM Plex refinadas (`IBM Plex Sans/Mono/JP/KR/SC/TC`).
- Nuevo módulo `ui/fonts.py` (172 líneas) con constantes — fin de strings hardcodeados.

**Mejoras:**
- Jerarquía visual mejorada: portadas `Notch/Headline/Mono` según stack, `telemetry`, `config_wizard`, `song_row` usan familias correctas.
- Fix `BORDER_ROW` undefined, ajustes de visualización.

---

## v4.4.3 — Sidebar colapsable + Organizar/Agrupar separados (2026-09-22) `64b706d`

Último bloque documentado en este archivo; no representa el estado actual de `main`. Acumuló 4 commits intermedios sin bump (`73d3914`, `f429fee`, `91beb2d`, `4044525`) más el bump final.

**Novedades:**
- **Sidebar colapsable (opción A)**: `NavigationRail` animado `300ms EASE_IN_OUT`, portada con `Stack Sans` según módulo.
- **Organizar y Agrupar separados**: Organizar = `Original vs Alfabético A-Z/Z-A`; Agrupar = divisor `artista/álbum` sin alcance ni letra pequeña.
- **Vista `SOURCE|RESULT`**: `source_tracks` inmutable, `active_segment_keys` multi-selección con unión y preservando 1ª aparición, `selector de partición` movido junto a *Vista* como `OutlinedButton → dialog checklist buscable con Checkbox`.
- **MusicApiService con `release_date`**: soporte múltiples formatos de fecha de lanzamiento.

**Mejoras:**
- **Shimmer + skeleton** mejorado: carga de playlist y transiciones entre vistas en Organizar/Dividir, `SkeletonRow` refinado en `listview`.
- **Se retira opción de alcance** en Dividir, se mejora el orden al filtrar.
- **Portada derecha unificada** con izquierda (`Image BoxFit.COVER + fallback icono`), `Dropdown Option` fix, `Row` dual persistente.
- **Documentación** actualizada a `v4.4.3` y aviso legal de Melomaniac añadido (`325f57f`).
- Nuevo `ui/organize_panel.py` (391 líneas) para operaciones unificadas de ordenar/agrupar sin cerrar diálogo.

**Correcciones:**
- `fix: correction in the use of the mono font` (`1ab7551`).

---

### Cómo usar estas notas

Copia el bloque `## vX.Y.Z` de la versión en GitHub Releases. Publica el tag de esa versión con `git push origin vX.Y.Z`.
