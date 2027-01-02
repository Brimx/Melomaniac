# Historial de cambios

[English](CHANGELOG.md) · **Español**

## 5.15.1 — 2027-01-01

- **Letras.** Los marcadores de instrumental de NetEase como «纯音乐，请欣赏» ahora se reconocen como pista instrumental en lugar de mostrarse como letra, incluidas las entradas ya guardadas en la caché de letras.
- **Flow, «Completa el álbum».** Abrir un álbum desde la fila ahora muestra solo las canciones que te faltan; el detalle del álbum marca las canciones que ya tienes en tu biblioteca y las omite al descargar.

## 5.15.0 — 2027-01-01

- **Música en la bandeja (PC).** Con **Mantener en la bandeja al cerrar** y una canción cargada, cerrar la ventana apaga el proceso gráfico y libera su memoria mientras siguen la reproducción, la cola, el ecualizador, los controles multimedia, Discord y las descargas. El menú de la bandeja muestra la pista actual y ofrece Reproducir/Pausar, Anterior y Siguiente. Al volver se abre la misma vista, con su tamaño y posición.
- **Mini reproductor (PC).** La ventana se reduce a píldora, tarjeta o portada, o se abre en un panel con las pestañas **Letra**, **Cola** y **Acciones**. Se abre desde la barra de reproducción o con Ctrl+Mayús+M. Queda siempre encima en Windows, macOS y X11; en Wayland el pin tachado explica cómo activarlo en tu escritorio, con una regla para copiar en Hyprland, Niri, Sway, labwc y Wayfire.
- **Letra palabra por palabra.** La letra sincronizada ilumina y eleva cada palabra al cantarse, cuando la canción tiene tiempos por palabra.
- **Letra.** El barrido por palabra ya no se detiene y las palabras no se dibujan dos veces.
- **Controles durante un cambio de pista.** Pausar, saltar y las teclas multimedia se respetan mientras carga la pista siguiente.
- **Acciones de la pista.** El menú ofrece **Quitar de Favoritos** en una canción ya marcada, y **Quitar de la cola** sobre la canción actual hace sonar la siguiente.
- **Integraciones (Configuración → Conexiones).** Discord Rich Presence muestra la pista actual, artista, álbum, portada y progreso (PC, apagado por defecto). ListenBrainz envía tus escuchas a tu cuenta con consentimiento opt-in. stats.fm importa tu historial de escuchas para Estadísticas y Flow con permisos separados para cada una.
- **Flow, más variedad.** Como mucho 3 canciones por artista y 2 por disco mientras haya alternativas. Al guardar, descargar u ocultar una recomendación solo cambia ese hueco y, si es posible, entra otro artista.
- **Flow, «Completa el álbum» y descargas.** Una fila nueva reúne los discos que tienes a medias, y cada recomendación se puede descargar desde su tarjeta. Lo ya descargado deja de recomendarse aunque Biblioteca no lo haya indexado.
- **Descargas en Windows.** La carpeta por defecto pasa a `<Música>/Melomaniac` (carpeta de música del sistema, *Music* en inglés), así que nunca cae en `Program Files\...\downloads` (`WinError 5: Acceso denegado`). Se conservan las descargas previas en Documentos y, si no se puede escribir, se cae al perfil del usuario o a una carpeta temporal.
- **Cuentas de integraciones en Configuración.** Las filas de ListenBrainz y stats.fm ya no se quedan en «Cargando…»: Configuración recibe ahora el estado de la app necesario para leer el estado de las cuentas.
- **Consola más limpia.** Los intentos de respaldo de yt-dlp ya no imprimen errores rojos durante la reproducción o las descargas; se manejan en silencio y la reproducción sigue usando primero la ruta directa de Innertube.
- **Licencia y firma de código.** Se añadió una política de firma de código y se hizo detectable la licencia GPL-3.0 por herramientas.

## 5.14.1 — 2026-12-31

- **Botón Transferir en el móvil.** Con barras flotantes o efecto cristal, la barra de **Transferir** y ⋮ de Gestión quedaba tapada por el mini reproductor y la navegación. Ahora va encima de ellos, sigue su forma y su cristal, y se ajusta si no suena nada o el dock se compacta.
- **Cambiar la disposición en PC.** Pasar entre acoplado, flotante y cristal ya no reconstruye toda la ventana, lo que podía congelar la interfaz; los cambios de apariencia se aplican de una sola vez.
- **Nuevos lanzamientos en Inicio.** Los errores de Deezer ya no se guardan como resultados vacíos, los artistas coinciden sin acentos y en colaboraciones, entran los sencillos y EP más allá de los primeros 20, las recomendaciones se actualizan según lo que escuchas y las tarjetas muestran su fecha.

## 5.14.0 — 2026-12-30

- **Gestos en el reproductor.** En móvil, mantener pulsado el mini reproductor abre su menú de acciones con respuesta háptica y deslizar horizontalmente salta a la canción siguiente/anterior; en escritorio, clic derecho en la barra abre el menú contextual anclado.
- **Barra móvil compactable al desplazarte y re-toque.** En modo flotante, bajar por la vista compacta la barra de navegación dejando Inicio (píldora circular en modo Redondo) y bajando el mini reproductor; subir o tocar la expande, volver a tocar la pestaña activa cierra el detalle o vuelve arriba, y el comportamiento se activa/desactiva en **Configuración → Apariencia**.
- **Estaciones de radio recientes.** Iniciar una radio desde una canción muestra aviso de confirmación, marca la cola con insignia de radio y guarda las radios recientes como accesos rápidos en Inicio de Biblioteca.
- **Bordes más sutiles y Alto contraste en vivo.** Los divisores de paneles y cristal usan bordes estructurales menos marcados por defecto, con un interruptor **Alto contraste** en vivo en **Configuración → Accesibilidad**. Los elementos activos de navegación adoptan píldoras en Suave y Redondo, los deslizadores adoptan estilo Material 3 en Redondo, las portadas de Inicio siguen `RADIUS_SM` y los skeletons de carga se adaptan a escritorio y móvil con color de acento unificado y contraste WCAG AA en los 7 temas.
- **Endurecimiento de layout, concurrencia y ciclo de vida.** Corregidas trampas de `Expanded` y `BoxDecoration` no uniforme en Flutter que podían dejar vistas en blanco en Config, Gestión, diálogos, sheets y telemetría; marshaling de eventos de red al loop asyncio en descargas; liberación de lock antes de dormir en el limitador de Apple Music; estados `disabled` reactivos y guarda de clic en `app_icon_button`, `AppSwitch` y `_ghost_btn`; recuperación de controles ante errores de escritura en el reparador de etiquetas; parada de animaciones en `will_unmount()` y movimiento reducido en Novedades; actualizaciones seguras en el onboarding; y retirada de `pymongo`/`redis` de `requirements.txt` y empaquetado.
- **Gates de verificación en CI/CD y E2E.** Añadidos `ci.yml` y `scripts/ci_release_gate.py` (validación `pyflakes` de nombres sin definir, consistencia de versión, presencia de `whats_new` y paridad i18n completa), bloqueo de builds de release si falla `unit-tests`, y ampliación de pruebas E2E headless y de trampas de layout Flutter.

## 5.13.0 — 2026-12-29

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

## 5.12.0 — 2026-12-26

- **Lista de canciones en Android.** Tocar, mantener y el menú ⋮ vuelven a funcionar en playlists, álbumes y carpetas: la lista enviaba sus eventos sin decir de qué canción eran (también en la 5.11.0). Ahora tiene barra de desplazamiento arrastrable.
- **Sonido en los paquetes de Linux.** El AppImage, `.tar.gz`, `.deb`, `.rpm` y el paquete de Arch usan su propia `libmpv`; antes tomaban la del sistema, que no podía cargar, y se quedaban mudos.
- **Temas personalizados.** Crea tus temas con cuatro colores (fondo, superficie, acento y texto) y vista previa en vivo. El resto de la paleta se deriva y las combinaciones ilegibles se corrigen solas.
- **Opciones de apariencia con miniaturas.** Forma de esquinas, barras acopladas o flotantes, efecto cristal, panel derecho al lado o encima, barras móviles separadas o unidas y cuatro patrones japoneses nuevos (Asanoha, Kikkō, Uroko y Tatewaku).
- **Cristal donde hay contenido detrás.** Desenfoque real en barras, menús, diálogos, la cabecera móvil de Inicio y la nueva cabecera compacta de playlist; la portada llena la tarjeta **Continuar**. «Reducir movimiento» quita el desenfoque.
- **Cabecera compacta de playlist.** Al bajar por una playlist, álbum o carpeta, el título y el botón de reproducir siguen a la vista.
- **Mejor coincidencia de canciones.** El streaming acepta las mismas grabaciones que las transferencias: etiquetas `Edit`/`Remaster`, nombres en dos alfabetos, erratas de catálogo y canciones de más de 20 minutos. `Taylor's Version` ya no se confunde con el original. Las canciones elegidas a mano conservan carátula.
- **Gestos y vibración en Android.** Desliza una canción a la derecha para ponerla en cola o a la izquierda para marcarla como favorita. La vibración usa el vibrador del teléfono, con la respuesta anterior del sistema como respaldo, y la lista de canciones respeta el ajuste de vibración.
- **Sesiones del navegador en Linux.** Se leen Brave, Chrome, Chromium, Edge, Vivaldi y Opera instalados como Flatpak, se prueba KWallet y la sesión se recupera tras un llavero bloqueado o cookies renovadas.
- **Historial en Novedades.** Desliza o usa las flechas para ver versiones anteriores; las que no has visto van marcadas.
- **Importar archivos de playlist.** Los archivos de Exportify, Soundiiz, iTunes y Windows conservan artista y título, ya no se cortan los artistas que empiezan por número (50 Cent, 3 Doors Down), se mantiene `(Live)` o `(Taylor's Version)` y los archivos dañados se avisan en vez de importarse como canciones.
- **La versión correcta de cada canción.** El streaming y las descargas ya no toman por original un karaoke, un cover, un tributo o una versión en otro idioma, y al transferir van a revisión.
- **Biblioteca más rápida en Android.** Cambiar entre Apple Music, Spotify y YouTube Music monta solo las tarjetas a la vista, en vez de la lista completa tres veces, y pasar de sección con cristal ya no compara la app entera dos veces.
- **Arranque más fluido en Android.** Dibujar portadas ya no espera mientras la app se conecta, limpia o guarda otras, las cuentas se comprueban de una en una y Biblioteca muestra sus primeras filas al momento, con todas las tarjetas del mismo tamaño.
- **Tus temas, a salvo.** Crear un tema ya no sobrescribe el seleccionado y restablecer las preferencias los conserva.
- **Reproductor en horizontal.** Al girar el teléfono, la portada queda a la izquierda y los datos y controles a la derecha; antes los controles se dibujaban sobre la portada.
- **Avisos de actualización.** La bienvenida permite ahora activar el aviso de versiones nuevas al abrir la app.
- **Portadas al importar texto.** Las playlists importadas desde TXT, CSV y otros archivos sin audio buscan sus portadas en segundo plano, en Gestión y en Biblioteca. Solo se muestran coincidencias confirmadas y se respeta el ajuste de portadas en línea.
- **Correcciones.** Las barras flotantes ya no tapan controles ni el final de las listas, Android cierra su proceso con la app y los cambios de tema repintan todas las vistas.

## 5.11.0 — 2026-12-26

> [!IMPORTANT]
> **Si usas la 5.11.0 en Android o Linux, necesitas actualizar.** Tiene dos fallos graves:
>
> - **Android:** tocar, mantener o abrir ⋮ en las canciones de playlists, álbumes y carpetas no hace nada.
> - **Linux:** el AppImage no reproduce sonido en sistemas basados en Arch, ni con `mpv` instalado. El `.tar.gz` y los paquetes nativos comparten la causa y pueden fallar, según la distribución.
>
> Los dos están corregidos en la [5.12.0](https://github.com/Brimx/Melomaniac/releases/tag/v5.12.0). En Android, instálala encima de la 5.11.0: no desinstales, o perderás tus datos. Estos fallos no afectan a Windows ni a macOS.

- **Correcciones de sincronización y residente en segundo plano.** Los vínculos entre playlists ahora completan las canciones que ya faltaban en el destino comparando ambas listas sin duplicar pistas bajo otro título o edición (los vínculos previos disponen de **Añadir las que faltan** y lo dudoso queda por revisar), resumen cada ejecución con avisos discretos (aviso breve solo si hubo novedades, silencio si no) y marcas de revisión en el menú lateral e Inicio, incorporan un residente opcional `--background` que espera a tener red y tolera el arranque tardío de la bandeja del sistema, y verifican vínculos de Apple Music frente a la biblioteca de la sesión vigente ante rotación de tokens manteniendo bloqueadas otras cuentas. Volver a importar una playlist o pulsar **Buscar canciones nuevas** en Biblioteca añade además únicamente las pistas nuevas respetando ISRC, álbum y versiones (`Demo`, `Live`, `Remix`, `Radio Edit`, `Clean`, `Explicit`).
- **Optimización nativa en Android, Media3 1.11.2 y diagnóstico de cierres.** Nuevas extensiones nativas Flutter para Android: `flet-indexed-stack` (cambio instantáneo entre módulos sin reconstruir vistas) y `flet-track-list` (`SliverFixedExtentList` virtualizado con `Image.file` sobre caché de miniaturas en disco `cover_cache/thumbs/`, reduciendo 500 pistas locales de 10.502 controles / 3,53 MB a 5 controles / 56 KB). `PcmSpectrumSink` permanece inactivo hasta abrir el visualizador (cero carga DSP en reposo) y la pantalla de carga nativa aparece antes de los imports pesados. Actualización a Media3 1.11.2 con blindaje para dispositivos Motorola (G22/G32): sink PCM de 16 bits sin float/offload, fallback de decodificadores, `Equalizer` adjunto solo en `STATE_READY` con ganancia activa, `WAKE_MODE_LOCAL`, conservación de reproducción activa ante destrucción de Activity en segundo plano, carátulas `data:` decodificadas en la notificación, permisos runtime (`POST_NOTIFICATIONS` y audio), sincronización con volumen del sistema sin parpadeo y diagnóstico persistente Python/JVM/ANR/tombstone (con pila en Android 12+ y envío redactado activo por defecto en F2).
- **Catálogo agrupado en Biblioteca y reparador de tags.** Nuevas vistas de catálogo agrupado (**Artistas**, **Álbumes**, **Géneros** y **Años**) con fotos de artista, y reparador de metadatos locales con vista previa y compatibilidad ID3v2.3, junto con etiquetas limpias para Apple Music en iOS (sin prefijo de artista duplicado ni álbum vacío). Biblioteca → Importar playlist admite además archivos locales (`M3U`, `M3U8`, `TXT`, `CSV`, `PLS`, `WPL`, `XSPF`, `XML`) con confirmación ante duplicados (**Añadir a la existente** o **Crear otra**).
- **Calidad de audio por red e información de streaming en vivo.** Calidad independiente para Wi-Fi y datos móviles (`auto`, `high`, `medium`, `low`), ahorro de datos, pausa/reanudación automática de descargas en red medida mediante `ConnectivityManager` en Android, consumo estimado (`≈MB/h`) en Reproduciendo e información dinámica de formato, códec, bitrate y frecuencia real (`M4A · HE-AAC · 51k`, `M4A · AAC · 131k`, `FLAC · LOSSLESS`) en la barra del reproductor y en la línea técnica bajo el artista (dejando la portada de Reproduciendo limpia).
- **Tema del sistema, pulido Washi y correcciones de interfaz.** Detección real del tema del sistema (`system` → Sala / Washi) en Android (`UI_MODE_NIGHT_MASK`) y Linux (`gsettings`), repintado en vivo de vinilo, logotipo y superficies en Washi, corrección del solapamiento de vistas al abrir un álbum o artista reciente desde Inicio u otra sección (montaje único en la pila de módulos), posición real en MPRIS con `libmpv`, liberación de memoria en Linux, corrección de `libmpv` empaquetado en macOS, cierre de menús/hojas con Escape y refactor modular de las vistas principales.
- **Transferencias sin canciones equivocadas.** YouTube Music se consulta sin sesión, porque con ella omite a menudo la canción oficial, y un título, artista, invitado o duración que no cuadra pasa a revisión en vez de añadirse. La música clásica se compara por intérpretes, obra, movimiento y duración (`engine/classical.py`). Reproducir y descargar distinguen tomas acústicas, en directo y de sesión.
- **Extensiones lossless opcionales.** Pega la dirección de un addon HTTP compatible, añade un repositorio de extensiones o conecta tu propio servidor OpenSubsonic (Navidrome, Gonic) para reproducir y descargar en FLAC; si no encuentra la pista, se usa YouTube. Las descargas se verifican (formato y duración) antes de guardarse y la etiqueta `LOSSLESS` solo aparece con audio sin pérdida. Melomaniac no incluye ni recomienda ningún proveedor.
- **Menos memoria y arranque más rápido en escritorio y móvil.** Windows dibuja con Skia y comparte los contextos TLS: en la misma prueba, la app pasó de 1.237 a ~412–473 MB y el arranque usa cinco veces menos CPU. En Linux se devuelve al sistema la memoria temporal de portadas y catálogos. En todas las plataformas el arranque difiere imports pesados (`yt_dlp`, `httpx`, `requests`, `ytmusicapi`, `mutagen`, `cryptography`, vistas y diálogos), construye bajo demanda los esqueletos ocultos de Gestión e inicializa `libmpv` en segundo plano para mostrar la ventana antes.
- **Informes claros.** Transferir, importar y añadir canciones terminan con un informe de lo añadido, lo que ya estaba y lo que falta por revisar.
- **Reproduciendo.** El vinilo gira siempre que hay música, la iluminación ambiental se mueve con suavidad, la portada queda limpia sin badges de calidad superpuestos y el dibujado se detiene al perder el foco.
- **Apple Music y Spotify más ligeros.** Menos peticiones para cargar playlists, favoritos y Biblioteca, junto con paginación paralela de 343 pistas y reutilización de `BaseClient` en Spotify.
- **Privacidad en los informes de fallos.** Se ocultan las direcciones de servidores propios y addons, y los parámetros de cualquier enlace.
- **Carpetas propias en Biblioteca.** Una carpeta con tu música permite reparar tags, buscar las portadas que faltan (solo en archivos sin portada y con confirmación) y exportar la lista a TXT, CSV, M3U y otros formatos sin pasar por Gestión. La lista se actualiza al terminar de reparar tags.
- **Extensiones protegidas.** Lo que responde un addon tiene límite de tamaño, no puede llevar a la app a HTTP sin cifrar ni desde internet a tu red local, y se descarta el audio cifrado.
- **Más de 70 fallos corregidos tras una auditoría.** Los favoritos vuelven a funcionar en la barra, la cola y **Reproduciendo**; crear una lista local con un nombre repetido ya no borra la anterior; un fallo de lectura o un archivo dañado ya no borra favoritos, ajustes ni preferencias de Flow; cerrar sesión la cierra de verdad y no vuelve sola; un corte de red ya no bloquea una playlist ni duplica canciones; cargar dos playlists seguidas no las mezcla.
- **Biblioteca, Descargas, Flow e importación.** Playlists, Gestión y Álbumes se paginan bajo demanda (con filas ligeras y overlays sin `page.update()` redundantes); las colas grandes se restauran sin bloquear el arranque; Descargas incluye selector de calidad de descarga y acceso directo a Configuración; Flow muestra primero lo local y mantiene el skeleton al cambiar el nivel de mezcla hasta completar la carga en línea; los grupos como «Earth, Wind & Fire» no se parten, «AC/DC» se importa completo, se pueden vaciar campos en FLAC, Opus y OGG, y las carpetas con punto en el nombre guardan donde corresponde. Si un archivo está dañado, la reproducción avisa y pasa a la siguiente canción; las descargas ya no se pausan solas ante errores y cerrar sesión purga el caché remoto de playlists y `.env` limpiando la pestaña de la plataforma en Biblioteca mientras conserva `Local` intacto.

## 5.10.2 — 2026-12-23

- **Matching y streaming de reproducción.** Normalización de acentos y calificadores de grabación, validación de la excepción de reproducción (título, artista, versión y duración) en lugar de aceptar covers o canciones equivocadas, reintento de YouTube Music ante resultados vacíos o inestables y búsqueda por artista principal antes del crédito completo. La ruta directa de Innertube añade el cliente `IOS_PRODUCER` como último recurso y reduce los fallbacks a yt-dlp.
- **Precarga de cola y revisión manual.** La precarga en segundo plano resuelve el matching y la URL de las próximas 4 pistas de la cola con 2 trabajadores en paralelo. Las pistas ambiguas abren un selector manual de candidatos en vez de fallar en silencio, y los títulos con `remasterizado` cuentan como calificadores débiles.
- **Flow con Spotify.** Las playlists propias y los favoritos de Spotify alimentan el perfil de Flow; corregida la condición de colecciones `for_flow`, la inclusión/override del perfil y el texto del alcance del perfil en ES/EN.
- **Sesiones de Apple Music.** Se ignoran los bearer públicos `WebPlayKid` caducados de `config/.env` y se deriva uno vigente del bundle actual de `music.apple.com`, para que las sesiones activas con `media-user-token` dejen de rechazarse con HTTP 401.
- **Seguridad de la extensión nativa.** Actualización de `pyo3` a 0.29.0 en `native/Cargo.toml` y `native/Cargo.lock` para cubrir GHSA-36hh-v3qg-5jq4 (#14).

## 5.10.0 — 2026-12-21

- **Perfil Flow y descubrimiento.** Nuevo perfil local de Flow personalizable (apodo y avatar), interruptores de fuente, selección de semillas, exclusiones de artistas separadas de las de Biblioteca y deslizador de mezcla con renovación instantánea reutilizando el catálogo base, junto con artistas relacionados y ampliación de Esenciales desde el catálogo del artista.
- **Lanzamientos recientes en Inicio (Deezer).** Nueva sección de lanzamientos recientes en Inicio mediante la API web pública de Deezer (`services/releases.py`), con coincidencia exacta por clave de artista, caché de lanzamientos de 24 h y caché de retratos de artistas de 7 días (`releases_cache.json`), respetando la preferencia de portadas en línea.
- **Sincronización de playlists y modo espejo.** Sincronización automática y bajo demanda (`SyncView`, ejecución sin interfaz `--sync-once` y avisos ligeros en la bandeja del sistema) entre destinos de streaming y carpetas locales de descargas, con modo de eliminaciones espejo en manifiestos locales que desvincula las pistas retiradas sin borrar archivos de audio ni afectar otros enlaces que comparten el mismo manifiesto.
- **Favoritos y estadísticas de escucha.** Importación de favoritos desde todas las cuentas conectadas (YouTube Music, Apple Music y Spotify) con detalle parcial por fuente, separación entre actividad e historial/estadísticas de escucha e importación privada de historial.
- **Apariencia, Reproduciendo y reproducción.** Niveles de intensidad para la textura Seigaiha, fondo difuminado en Reproduciendo que se pausa suavemente al perder el foco de la ventana, nuevo diálogo **Novedades** por versión (`resources/whats_new/<lang>.json`) que se muestra una vez tras actualizar y queda accesible en Config → Acerca de, y ajustes de reproducción y cola en `libmpv` (escritorio) y Android Media3.
- **Estabilidad e i18n.** Corregida la resolución de portadas en Inicio y el repintado de la pestaña Inicio en Biblioteca, endurecida la detección de sesiones revocadas en Spotify, escrituras seguras en la caché de lanzamientos sin sobrescritura entre hilos, bloqueo efectivo de `SegmentedToggle.disabled` y paridad y ordenación alfabética completa de los catálogos ES/EN.

## 5.9.1 — 2026-12-20

- **Renderizado en Linux (catálogo de AppImage).** En Linux se renderiza con Skia por defecto (`FLET_NO_IMPELLER=true`) porque Impeller, el renderer predeterminado desde Flet 1.1.4, deja la ventana completamente en blanco o negra en máquinas virtuales y entornos con renderizado por software como el Xvfb/llvmpipe del test del catálogo de AppImage. Define `FLET_NO_IMPELLER=false` para volver a Impeller. Se añadió una prueba de regresión del entorno de arranque.

## 5.9.0 — 2026-12-19

- **Motores de audio v2.** En escritorio la reproducción pasa a `libmpv` (`services/mpv_audio_backend.py`, `python-mpv`) por defecto, con `flet-audio` como respaldo si no está disponible (`MELOMANIAC_AUDIO_BACKEND=flet` fuerza el motor anterior). Android usa la nueva extensión `flet-media3-audio` sobre AndroidX Media3/ExoPlayer (`services/media3_audio_backend.py`) con `MediaSessionService`, notificación permanente y controles en pantalla de bloqueo. Ambos implementan el contrato `AudioBackend` compartido en `core/playback.py`.
- **Ecualizador y efectos.** Nuevo popover de Audio (`ui/dialogs/audio_effects_dialog.py`) con ecualizador de 10 bandas (32 Hz–16 kHz, ±12 dB), presets, preamp y limitador automáticos, normalización de volumen (ReplayGain por pista/álbum o dinámica), velocidad 0,5×–2× con corrección de tono opcional, balance, mono y selección de dispositivo de salida. La configuración se guarda en `settings_store` y el panel solo se monta mientras está abierto.
- **Espectro en tiempo real.** El visualizador consume PCM en vivo: `TeeAudioProcessor` en Android Media3 y PCM del stream en escritorio, analizado por `LiveSpectrumAnalyzer` (`engine/audio_spectrum.py`) sin archivos temporales ni FFmpeg.
- **Rendimiento del reproductor.** Montaje de una sola vista, cero `saveLayer` en el reproductor, suspensión de la UI mientras la ventana está oculta o sin foco, etiquetas de progreso con actualización limitada, disco de vinilo PNG cacheado en GPU y guardas de marquesina/ticker, cubiertas por `tests/test_player_perf_guards.py`.
- **Reproductor y Reproduciendo.** Panel de audio de tres pestañas, selector de salida estilo Apple Music, navegación a la playlist desde Reproduciendo y ajustes de cola/metadatos.
- **Biblioteca y Buscar.** Importación rápida de playlists y álbumes remotos a la biblioteca local desde tarjetas de Biblioteca y el detalle de álbumes en Buscar (`save_local_manifest`), sin descargar audio.
- **Android.** Límite de la escala de texto, la bienvenida conserva los swatches de tema y el transporte Media3 se conecta a la cola con estado sincronizado, metadatos/portada y botones anterior/siguiente.
- **Empaquetado.** Las compilaciones de escritorio usan el flavor ligero de Flet; Windows incluye `libmpv-2.dll`, macOS enlaza el `libmpv` de Homebrew y el APK incluye `flet-media3-audio`. Nuevas dependencias: `python-mpv==1.0.8` y `flet-media3-audio`.

## 5.8.1 — 2026-12-16

- **Reproducción por streaming en Windows.** Los streams M4A DASH (`ftypdash`) obtenidos por la ruta directa de Innertube se cachean y remuxean a M4A estándar (`+faststart`) con FFmpeg en Windows en lugar de pasar la URL DASH cruda a Media Foundation (que emitía `COMPLETED` de inmediato y saltaba a la siguiente pista), sin entregar URLs DASH crudas si falta FFmpeg o falla el remux. Linux, macOS y Android mantienen el streaming directo sin cambios.
- **Detección de FFmpeg al arrancar.** Se registra el directorio gestionado `CONFIG_DIR/bin` antes de montar la interfaz en escritorio para que reproducir al instante tras abrir la app encuentre el FFmpeg gestionado sin esperar la sincronización inicial.

## 5.8.0 — 2026-12-14

- **Hojas modales.** Se recupera el contenido de las hojas que aparecían en blanco y se conserva la zona segura inferior.
- **Feedback en móvil.** El diálogo respeta la escala de interfaz y de texto, muestra completa la etiqueta de consentimiento y mantiene el formulario desplazable con acciones de tamaño uniforme.
- **Aleatorio.** Las playlists, álbumes, carpetas locales y resultados del catálogo comparten el mismo barajado. Reactivar Aleatorio mezcla las pistas pendientes y Aleatorio inteligente reparte los artistas a lo largo de la cola.
- **Empaquetado y documentación.** Los flujos de compilación instalan dependencias con `uv`, las compilaciones ARM64 de Android pueden adjuntar un APK de prueba cuando no hay firma estable y los enlaces del proyecto apuntan a `melomaniac.dev`.

## 5.7.0 — 2026-12-14

- **APK de Android.** Esta versión incluye un APK ARM64 mayormente estable tras pruebas extensas (aún sujeto a cambios y ajustes según pruebas en dispositivo). Todos los `BottomSheet` móviles respetan la barra inferior de navegación mediante `SafeArea`, y `MediaSession` en Android expone controles de Aleatorio y Repetir además de Reproducir/Pausar, Siguiente, Anterior y búsqueda de posición.
- **Biblioteca.** Nueva pestaña Inicio con hasta seis elementos fijados, recientes y accesos a playlists, canciones favoritas, descargas y archivos locales. Creación de playlists con portada local personalizada y detección automática del directorio de descargas en Local.
- **Móvil y apariencia.** Biblioteca compacta de tres columnas, filtros y pestañas con iconos Phosphor renovados, detalles de álbum y playlist unificados y perfil de artista Neo-Ukiyo. Mejoras de navegación Atrás, menús, diálogos, acciones, espacios seguros, textura Seigaiha y escena Reproduciendo. La apariencia inicial puede seguir el tema del sistema.
- **Buscar y Gestión.** Búsqueda y reproducción del catálogo público de YouTube Music (canciones, álbumes y artistas) sin sesión activa, con respaldo anónimo ante sesiones expiradas. Detalles y acciones contextuales de artistas y álbumes sin mover el rail de navegación; el catálogo sigue la plataforma de origen, confirma el reemplazo y conserva el destino. Los selectores sincronizan bibliotecas bajo demanda cuando no hay caché.
- **Playlists y transferencias.** Al añadir a una playlist existente se muestra el progreso y se omiten canciones ya presentes, también al verificar el destino bajo bloqueo. Mejor manejo de escrituras parciales, errores y recuperación; se conserva el estado de los diálogos al fallar.
- **Reproductor.** Cola de usuario y autoplay más claros, mejor comportamiento al volver a encolar una pista, ajustes en Letras y Cola, y correcciones de Aleatorio/Repetir en los controles multimedia de Windows (SMTC). Resolución de streams con Innertube y alternativas cuando sea necesario.
- **Letras.** NetEase complementa a LRCLIB cuando no se encuentra una letra utilizable, filtrando respuestas que solo traen créditos.
- **Coincidencias y descargas.** Cancelación directa de colas pausadas o restauradas sin tener que reanudarlas antes, limpiando pistas pendientes y el diario SQLite. Búsqueda de más candidatos, mejor tratamiento de créditos y ediciones, e instalación automática de FFmpeg al iniciar en plataformas compatibles cuando sea necesaria.
- **Estabilidad y contribución.** Mejoras en cancelación de sincronización de Biblioteca, selección filtrada, exportación y edición de metadatos; créditos y licencias expandibles en Acerca de y nuevas guías de contribución en español e inglés.

## 5.6.0 — 2026-12-12

- **Android Beta.** APK ARM64 independiente con SpotAPI sobre requests, certificados persistentes, recuperación de Apple dentro del WebView y descargas M4A sin FFmpeg. Se corrigen la carga de traducciones de YouTube Music, la navegación atrás y los diálogos móviles.
- **Sesiones.** Escritura atómica de credenciales y restauración de la sesión anterior ante rechazos confirmados.
- **Recuperación.** Diario SQLite para descargas y transferencias, publicación de archivos sin sobrescritura y verificación del destino antes de repetir operaciones dudosas. Servicio Android para trabajos activos mientras el sistema lo permita.
- **Reproductor.** Controles SMTC en Windows y Ahora suena en macOS. Mejor continuidad de la sesión multimedia Android entre pistas. Linux conserva MPRIS.
- **Búsqueda y letras.** Separación de ediciones en caché, revisión de más candidatos y protección ante errores transitorios de LRCLIB.

## 5.5.1 — 2026-12-11

- **Reproducción en Windows:** remuxear los streams `.m4a` DASH cacheados de YouTube (`ftypdash`) a `M4A` estándar (`-c:a copy -movflags +faststart`) para que Windows Media Foundation los reproduzca sin saltar de inmediato a la siguiente pista; repara archivos DASH previos en caché y muestra un error claro si falta FFmpeg (#13).
- **Sesiones en Linux:** incluir soporte de Secret Service (`secretstorage`/`jeepney`) en todos los paquetes de Linux (`AppImage`, `.tar.gz`, `.deb`, `.rpm`, `pacman`) y reintentar la lectura de sesiones Chromium (Brave, Chrome, Chromium, Edge, Vivaldi, Opera) con el llavero del sistema si la lectura inicial no encuentra la clave. Mostrar un diagnóstico si no se pueden descifrar las cookies.

## 5.5.0 — 2026-12-09 · Estabilización Android Beta, Radio/Autoplay y runtime del AppImage de Linux

- **APK de Android:** aún en trabajo y pruebas — no se incluye en esta publicación todavía; se añadirá a esta versión cuando la validación en dispositivo esté completa.
- **Spotify en Android:** transporte requests, mejores detalles de error y rechazo de respuestas inválidas de playlists; diagnóstico de CA sin datos sensibles cuando la verificación de sesión WebView encuentra un certificado TLS ausente.
- **Biblioteca:** impedir que las importaciones de playlists vacías creen manifiestos locales.
- **Empaquetado Linux:** declarar dependencias de escritorio, multimedia y CA; usar bibliotecas del sistema para Flet nativo, localizar certificados del sistema, excluir readline e incluir libbsd/libmd en el runtime AppImage.
- **CI y pruebas:** controles de arranque Linux nativo, tar y AppImage sin red, controles DMG de macOS, workflow AppImage independiente y pruebas sintéticas de API móvil y diagnóstico TLS.
- **Mantenimiento:** dejar de rastrear la configuración del IDE.

- **Android Beta y login WebView:** `AuthWebView` a pantalla completa con `SafeArea`, soporte de popups/múltiples ventanas, bloqueo de deep links a apps externas, cierre con botón Atrás de Android, verificación real de sesión antes de cerrar y diálogo móvil de credenciales rediseñado; corregido el borrado de sesiones WebView/`MELO1:` al guardar en `ConfigWizard`.
- **UI y navegación móvil:** cableadas todas las acciones de Gestión compacta y `Transferir` vía `page.run_task`, corregido Atrás en detalle de Biblioteca y Buscar, migrado `open_external` a `ft.UrlLauncher`, centrada la unidad funda + vinilo con tirador Neo-Ukiyo deslizable hacia abajo y limpieza de `BottomSheet` en `page.overlay`.
- **Reproductor, audio y letras:** autoplay opcional al final de la cola, radio desde una pista y canciones similares bajo demanda (reutilizando copias locales), aleatorio inteligente, repetición A–B, traducción de letras, distintivo de contenido explícito, respaldo de `/api/search` en LRCLIB ante falsos instrumentales, conservación de pausa al reiniciar pista con Anterior, protección del stream activo en caché y validación real de contenedor en descargas sin FFmpeg.
- **Búsqueda y streaming:** `yt-dlp` actualizado (`2026.12.6`), soporte `yt-dlp-ejs`, caché local de streams, coincidencia de títulos duplicados/bilingües separados por guion, tolerancia de duración del 20% para coincidencias exactas del catálogo de YouTube Music y corrección de bloqueos al saltar pistas.
- **Gestión, accesibilidad y escritorio:** reordenación por arrastre, posiciones de cuatro dígitos en `#`, mejoras semánticas, controles multimedia de Windows vía SMTC, diagnóstico, inicio automático, propagación en vivo del color de acento y permisos `0600` en archivos de credenciales POSIX.
- **Empaquetado Linux y CI:** el AppImage de Linux incluye GStreamer y `libmpv` (verificado sin red en Ubuntu 22.04), los paquetes nativos declaran `GPL-3.0-only` y GitHub Actions ejecuta `compileall` + la suite completa `unittest` en Python 3.14 junto con compilaciones manuales solo-Android.
- **Dependencias:** Flet 1.1.4, yt-dlp 2026.12.6, yt-dlp-ejs 0.9.0, ytmusicapi 1.12.4, httpx 0.29.0 y RapidFuzz `>=3.14.6` (alineado con wheels Android `cp314`); se retira el parche obsoleto de Windows.

## 5.4.0 — 2026-12-08 · Mejoras de escritorio y yt-dlp, licencia GPL-3.0 y Android Beta

- **Licencia:** el proyecto pasa de MIT a GNU GPL v3.0, exigido por la dependencia GPL-3.0 `spotapi` (y `mutagen`, GPL-2.0-or-later).
- **Android (versión inicial, sujeta a cambios y correcciones):** soporte inicial sobre una sola base de código con `core/platform.py` (`is_android`, `is_compact`, vista previa `--mobile`), rutas `FLET_APP_STORAGE_DATA`/`CACHE`, no-ops Android para servicios de escritorio, stub de opcionales de `spotapi`, transferencia de sesiones `MELO1:` (PC ↔ móvil), extensión Flutter local `flet_auth_webview` (`flutter_inappwebview` + `CookieManager` nativo para cookies `HttpOnly`), `MobileShell` (`SafeArea`, `NavigationBar` inferior, prioridad `on_back`, mini-reproductor de 1 línea, cola en `BottomSheet` y vistas compactas), `pyproject.toml`, `scripts/run_android_avd.py` y job CI `build-android` (`arm64-v8a`).
- **Visualizador y vinilo del reproductor:** cadencia más fluida en CAVA reutilizando los rectángulos del lienzo (`f743bca`) y giro continuo de múltiples vueltas en el disco de vinilo sin pausa entre vueltas (`0f923ea`).
- **Conexiones al arrancar:** YouTube Music, Apple Music y Spotify se comprueban después de montar la ventana para que Inicio muestre su estado de sesión.
- **Barra del reproductor:** la ventana de escritorio tiene un mínimo de 960 × 640; el transporte se mantiene centrado, los títulos largos se pueden desplazar y el formato local ocupa menos espacio junto al artista.
- **Metadatos y letras:** el diálogo se ajusta a la pestaña activa, Letras aprovecha todo el ancho y la búsqueda ya no falla al validar los metadatos.
- **Coincidencias de audio:** se comprueban el título, el artista, la versión y la duración disponible antes de usar un resultado. Si un resultado verificado de YouTube Music no se puede reproducir, se busca otra coincidencia en YouTube.
- **Streaming en Linux:** si FFmpeg no puede extraer el audio de un flujo con video, se intenta otra fuente de reproducción en lugar de abrir una ventana de video.
- **Editor de metadatos locales:** el lápiz junto a Favoritos abre el editor de la pista local actual. Guardar actualiza el reproductor e invalida la entrada del índice de la biblioteca local.
- **Título del reproductor:** los nombres largos se desplazan solos en la barra, sin arrastre manual.
- **Reproduciendo:** la funda usa el borde y la sombra de papel compartidos, con espacio alrededor de la portada para que se vea el marco.
- **Reproduciendo en ventana estrecha:** el panel Cola/Letra ocupa todo el ancho (una columna, como en móvil) en lugar de quedar cortado.
- **Panel de Reproduciendo:** en ventana estrecha el panel añade una flecha para volver al cover y al transporte.
- **Cola de Reproduciendo:** las filas se renderizan en una ventana alrededor de la pista actual con claves únicas por generación, y las pistas remotas próximas se precargan en segundo plano.

## 5.3.1 — 2026-12-04 · Runtime Python 3.14 en binarios standalone

### Empaquetado y compilación

- **Python 3.14 en CI y binarios standalone:** actualizados `build-linux`, `build-windows` y `build-macos` en `.github/workflows/build-binaries.yml` de Python `3.12` a `3.14`, alineando los binarios publicados con el runtime de desarrollo donde Flet `1.1.2` y las dependencias funcionan correctamente.
- **Versión de desarrollo fijada:** añadido `.python-version` (`3.14`) para mantener entornos locales consistentes entre Windows, Linux y macOS.

## 5.3.0 — 2026-12-03 · macOS, barra de título personalizada, FFmpeg automático y correcciones críticas

### Empaquetado y plataformas

- **macOS Apple Silicon (`.app` / `.dmg`):** nuevo job `build-macos` en GitHub Actions que compila la extensión nativa Rust (`melomaniac_native.so` con `dynamic_lookup`), genera `Melomaniac.app` y publica `Melomaniac-v5.3.0-macos-arm64.dmg`. Persistencia en `~/Library/Application Support/Melomaniac` y entrada `macos-arm64` en `latest.json`.
- **Dependencias externas sin pasos manuales:** instalador automático de FFmpeg LGPL (`services/ffmpeg_installer.py`) verificado por SHA-256 con botón en 1 clic desde *Descargas* y *Config → Acerca de* (sin tocar el `PATH` ni reiniciar), `zstd.exe` empaquetado en Windows para deltas de fábrica y dependencias `ffmpeg`/`ffmpeg-free` + `zstd` en `.deb`, `.rpm` y `pacman`.

### UI y reproductor

- **Custom Title Bar:** barra de título integrada al tema (`ui/shell/title_bar.py`) con arrastre nativo (`ft.WindowDragArea`), logo y controles minimizar/maximizar/cerrar.
- **Feedback y editor de metadatos (#7):** corregida la vista en blanco/gris en release causada por hijos `expand=True` dentro de `Row(wrap=True)` (`ui/dialogs/feedback_dialog.py`, `ui/dialogs/metadata_editor.py`), con prueba AST de regresión en `tests/test_expand_false_wrap.py`.
- **Disco de vinilo (#4):** corregida la detención del giro al pausar/reanudar (manteniendo `AnimatedRotation` montado con `MOTION_DISC_STOP_MS = 1`) y al reabrir *Reproduciendo* o perder `on_animation_end` (`ui/player/bar_layout.py`, `ui/player/now_playing_scene.py`).
- **Onboarding:** explicación de FFmpeg automático en Preferencias y chips de estado compactos en Conectar con el perfil completo en `tooltip`.

### Streaming y rendimiento

- **Streaming sin FFmpeg en Windows/macOS (#6):** se restringe el bloqueo de contenedores mixtos (`itag=18`) sin FFmpeg solo a Linux (único sistema donde GStreamer abre ventana de vídeo) y se preserva el error accionable de FFmpeg en Linux.
- **Arranque más ligero:** carga diferida de clientes de plataforma, `AuthManager` y rutas de descarga fuera del loop inicial (`d75662c`, `faee828`, `8e5ef2b`).

## 5.2.0 — 2026-11-29 · Biblioteca local más rápida

### Rendimiento de biblioteca local

- **Miniaturas persistentes:** las portadas de 96 px se guardan en `config/local_thumbnails.json`, separado del índice de metadatos y limitado en entradas y bytes. Se invalidan por archivo, sidecar, tamaño de miniatura o versión. Con 1.000 pistas y 12 portadas, la primera fila de `PlaylistDetailView` bajó de 4,61 s a 1,19 s en un banco Flet y la reapertura, a 0,38 s; el corpus sintético está en las notas del proyecto.
- **Lectura nativa opcional:** `native/` compila con PyO3/Lofty una extensión que lee tags y portada incrustada en una sola apertura. `engine/native_audio.py` la carga si existe y Mutagen sigue como respaldo, ruta de escritura y fuente para WAV. En el mismo banco con 1.000 portadas distintas, la primera fila pasó de 4,84 s a 3,78 s.
- **Empaquetado:** los binarios de Linux y Windows incluyen la extensión en `_internal`; el ZIP fuente trae `native/` y `scripts/build_native.py`. La compilación ya no falla en consolas Windows cp1252.

## 5.1.0 — 2026-11-28 · Multilenguaje ES/EN y correcciones de UI

### Multilenguaje

- **Base i18n y selector:** motor con catálogos ES/EN, `t()`/`tn()` con plurales, fallback a español y preferencia persistida en Config. El cambio se aplica al reiniciar.
- **Cobertura completa:** migrados los textos visibles de Inicio, Buscar, Gestión, Biblioteca, Descargas, Config, reproductor, onboarding, diálogos, componentes y atajos. Paridad de 1.810 claves entre ambos catálogos.
- **Mensajes de servicio:** autenticación, plataformas, actualizaciones y feedback respetan el idioma activo. Los estados de cancelación y los identificadores de división se separan de sus etiquetas visibles.
- **Catálogos robustos:** variantes regionales (`es-CO`, `en-US`), errores de carga registrados y verificación de inclusiones ES/EN al preparar los binarios.

### Correcciones de UI

- **Gestión · Lista/Doble/Preview:** el selector y los cambios de vista ya no dejan el contenido en gris. Los helpers dejan de enviar `expand=False`, que Flet 1.1.2 convertía en un `Expanded` inválido dentro de `Row(wrap=True)`.
- **Reporte de transferencia:** el diálogo mide su contenido y solo desplaza el conjunto cuando supera la pantalla; sin alto fijo ni hueco vacío con pocas incidencias.
- **Pestañas:** el subrayado anima el control existente en vez de reconstruirlo.
- **Letras:** las filas de la pestaña Letra ya no se congelan al cambiar de pista.
- **Reproduciendo:** apertura, cierre, panel Letra/Cola y pestañas con movimiento contenido y sin tareas huérfanas.
- **Controles segmentados:** Exportar, Transferir y el respaldo de Organizar usan el segmentado afilado Neo-Ukiyo.
- **Config:** el volumen reutiliza el fader Neo-Ukiyo; el selector de destino de Gestión responde; el onboarding permite scroll; el diálogo Organizar pierde el bloque vacío.
- **Escritorio:** los accesos directos actualizan el logo y el tema al cambiar de apariencia.

### Backend y publicación

- **Core:** separación de estados de cancelación e identificadores de división de sus etiquetas, sin cambiar contratos de datos.
- **Empaquetado:** verificación de catálogos i18n en el bundle y en los binarios.
- **CI:** base estable para calcular los deltas de actualización.

## 5.0.1 — 2026-11-28 · Corrección crítica de sesiones y playlists públicas

- **Playlists públicas sin sesión:** Apple Music respeta el país de la URL, permite reintentar la obtención del token público y reutiliza la primera respuesta cuando contiene todas las pistas. YouTube Music admite la lectura anónima y recurre a ella si la sesión caduca.
- **Sesión del navegador:** detección de perfiles de Firefox en Windows, incluidos los de Microsoft Store, y diagnóstico de fallos de Chromium. Al elegir un perfil, Config y los mensajes de conexión muestran solo errores de ese origen.
- **Marca:** imagen Open Graph para la vista previa del repositorio en GitHub.

## 5.0.0 — 2026-11-27 · Biblioteca local, nueva identidad y actualizaciones firmadas

> Cambios desde `4.12.0`: favoritos, editor de metadatos y letras, siete temas Neo-Ukiyo, nueva marca, actualizaciones verificadas, feedback dentro de la app y nuevos paquetes Linux.

### Actualizaciones

- **Updater propio (`services/updater.py`, `services/update_flow.py`):** layout `launcher` + `versions/<v>` + `current.json`, delta por diff con parches `zstd --long=27`, verificación SHA-256 por archivo, staging con hardlinks, flip atómico, rollback y poda.
- **Verificación:** `latest.json` se firma con `minisign` en CI cuando la clave de firma está configurada. La app no aplica actualizaciones sin firma válida. Los paquetes gestionados por el sistema solo reciben un aviso.
- **UI y canales:** comprobación al arrancar y desde Config, diálogo con notas y progreso, delta cuando hay instalación versionada y `zstd`, o descarga completa. AppImage se reemplaza de forma atómica; Windows puede usar el instalador si hace falta elevación.
- **CI:** genera manifiestos SHA-256, deltas si existe un paquete base y metadatos de actualización. Desde `4.12.0` el salto a `5.0.0` es manual.

### Feedback in-app

- **`F2` y Config → Acerca de:** formulario por tipo (error, idea o pregunta), consentimiento explícito y diagnóstico opcional con vista previa del log recortado y redactado.
- **Sin cuenta de GitHub:** el Worker de Cloudflare valida PoW y rate limit, redacta y crea el issue con las etiquetas `from-app` + tipo.

### Paquetes

- **`.deb`, `.rpm` y `melomaniac-bin` (pacman)** con `nfpm`; instalación en `/opt/melomaniac` + `/usr/bin/melomaniac` + `.desktop` e icono.
- **CI:** los paquetes se instalan y verifican en contenedores Debian, Fedora y Arch antes de publicar.

### Biblioteca, descargas y metadatos

- **Favoritos** de pistas y playlists guardados localmente, con acceso desde el reproductor, sección en Inicio y filtro en Biblioteca. Las tarjetas muestran la duración total cuando está disponible.
- **Descargas** agrupadas por playlist, con cola activa, completadas de la sesión y preferencia persistente para omitir archivos existentes. Se corrigieron la caché de la cola, el historial y la detección de archivos ya presentes.
- **Editor local** de etiquetas, carátula y letras desde el menú de una pista en Biblioteca. Permite buscar en LRCLIB, pegar texto o LRC, borrar etiquetas y conservar los cambios no guardados cuando falla parte del guardado. M4A admite género, número/total de pista y elección de formato para la letra incrustada.
- Poda de caché de portadas al arrancar y carga de Biblioteca más robusta.

### Identidad, reproductor y accesibilidad

- **Neo-Ukiyo:** seis temas oscuros y Washi claro, con selector en vivo y tema aplicado al asistente. Seigaiha pasa al fondo global y se retira la vista Rejilla.
- **Accesibilidad:** foco reforzado, escala de texto y zoom de interfaz independientes, con compensación del viewport. Ajustes de contraste, botones y controles segmentados.
- **Reproducción:** reanudación inicial activada por defecto, degradado de la portada en la barra y animación decorativa tipo CAVA (no analiza audio). Giro del vinilo más legible en barra, Reproduciendo y bienvenida.
- **Marca:** nuevo logotipo en el rail e iconos de aplicación, instalador y lanzador.
- **Privacidad:** nuevo aviso en Config → Acerca de sobre datos locales, servicios externos y el carácter público de los reportes.

### Correcciones

- Audio: streaming sin FFmpeg, fundido con decimales, portadas auxiliares para Opus/WAV y limpieza de letras incrustadas y archivos `.lrc`.
- Diálogos: estado global, privacidad, PoW cancelable y scroll en feedback y actualizaciones.
- Actualizaciones: manejo de firmas, validación de rutas, preservación de permisos de ejecución, rollback y comparación SemVer. Windows empaqueta con `FLET_DESKTOP_FLAVOR=full`.

## 4.12.0 — 2026-11-20 · Uso diario, Neo-Ukiyo, Vista Buscar y Streaming fiable

> Cierra las Fases 1–4 del plan de evolución (sesiones opcionales, Recientes reales, estética *Neo-Ukiyo*, control completo de cola, diálogo unificado «Añadir a playlist…» y vista dedicada «Buscar»), junto con la corrección del almacén plano de descargas y el streaming sin ventana de vídeo.

### Vista dedicada «Buscar» y Gestión

- **Vista «Buscar» en el rail lateral (`ui/views/search_view.py`):** nuevo módulo de primer nivel (`Inicio → Buscar → Gestión → Biblioteca → Descargas → Config`), accesible también con `Ctrl+K` y `Ctrl+1..6`, con pestañas `Canciones / Álbumes / Artistas`, vista de detalle de álbum/artista y acciones completas (reproducir en streaming, `Reproducir siguiente`, `Añadir a la cola`, `Añadir a playlist…`, descargar, guardar colección en Biblioteca Local y cargar en Gestión). El buscador de catálogo dentro de Gestión se mantiene disponible.
- **Diálogo unificado «Añadir a playlist…» (`ui/dialogs/add_to_playlist_dialog.py`):** pestaña **Local** siempre disponible sin sesión (añade a manifiestos existentes en `Local > Playlists` o crea una nueva playlist) y pestaña **Plataformas** filtrada solo a cuentas con sesión activa.

### Reproducción, Streaming y Cola

- **Streaming sin descarga corregido (`engine/download_search.py`, `core/playback.py`, `ui/views/playlist_detail_rows.py`):** habilitado en filas de plataformas, manifiestos locales, playlists descargadas parcialmente y Gestión; priorización del cliente `android` con validación `GET` directo sin `Range`, y extracción de solo pista de audio (`ffmpeg -vn -c:a copy`) en caché efímero (`tempfile.gettempdir()/melomaniac_stream_cache/`, limpiado al cerrar) cuando el formato incluye vídeo para evitar ventanas adicionales de GStreamer.
- **Control de cola y rendimiento (`core/playback.py`, `ui/player/player_bar.py`, `ui/player/player_queue.py`):** `PlayQueue.insert_next()` y `PlayerBar.play_next()` / `enqueue_track()` para pistas locales y streaming; menús contextuales completos en Gestión, Biblioteca y Buscar; panel de cola separado en **Reproduciendo** (fijo arriba), **A continuación** (reordenable) e **Historial** (pistas anteriores); y encolado rápido sin lectura Mutagen síncrona en lote (`probe_file=(idx == start_index)`), con feedback inmediato «Resolviendo audio…».

### Sesiones inteligentes, Biblioteca, Descargas y Onboarding

- **Recientes reales (`services/settings_store.py`, `ui/views/home_view.py`, `ui/views/library_view.py`):** persistencia de `recent_playlists` al abrir detalle o reproducir y relleno balanceado en *round-robin* en Inicio.
- **Biblioteca filtrada por sesión real (`services/library_state.py`, `ui/views/library_view.py`):** muestra solo plataformas con sesión activa o caché previa más `Local` (abriendo directo en `Local` cuando no hay sesiones) con acceso discreto `+ Conectar cuenta`.
- **Almacén plano de descargas y exportación por playlist (`core/download_flow.py`, `engine/downloader.py`, `services/settings_store.py`, `ui/views/playlist_detail_view.py`):** todas las descargas van a la carpeta fija configurada sin crear subcarpetas por playlist; cambiar la carpeta de descargas conserva la anterior en `local_folders`; nueva acción **«Exportar audios»** en el detalle de playlist para copiar solo las pistas descargadas numeradas en orden a cualquier carpeta destino.
- **Onboarding claro (`ui/setup/onboarding.py`):** explica qué funciona sin cuenta, qué exige sesión y las dos vías (sesión del navegador en RAM vs credenciales manuales en `config/`).

### Estética *Neo-Ukiyo* y pulido UI

- **Controles *Neo-Ukiyo* (`ui/player/bar_layout.py`, `ui/player/now_playing_scene.py`, `ui/components/widgets.py`):** nuevo fader rectangular de volumen (`NeoVolumeFader`), helper `app_segmented_toggle()` con `RADIUS_SHARP` aplicado en `Organizar`, `Catálogo`, `Buscar` y selector `Lista/Doble/Preview`, textura opcional `Seigaiha` en la cabecera del rail, y toast `notify()` en esquina inferior derecha con `persist=False` y duración máxima acotada.
- **Nuevo diálogo `Organizar` (`ui/dialogs/organize_panel.py`):** simplificado en dos modos excluyentes (`Ordenar lista` vs `Solo agrupar dispersos`) con resumen en vivo de 1 línea y sin fuentes hardcodeadas.
- **Skeletons `ascii-reveal` (`ui/components/skeletons.py`, `ui/shell/main_ui.py`):** barrido diagonal determinista en 3 `TextSpan` con un único loop compartido (respetando `reduce_motion`) y cierre automático del catálogo al cargar una playlist.

## 4.11.1 — 2026-11-18 · Fiabilidad de transferencias, matching, descargas y onboarding

> Versión de mantenimiento con correcciones de concurrencia, coincidencia entre plataformas, descargas, streaming en Biblioteca y detección de sesiones en el onboarding acumuladas desde `4.11.0`.

### Transferencias, matching y plataformas

- **Sesión y destino inmutables (`AppState` / `TransferRunner`):** bloqueo de reentrada y de `load_playlist`, `load_local_tracks`, `merge_sources` y `reset_session` mientras `transfer_state == RUNNING`; captura local de destino, selección y título al iniciar `transfer_playlist`, y marshaling de `_progress` en `load_playlist` al event loop con `call_soon_threadsafe`.
- **Umbrales y validación de coincidencia (`engine/match.py`):** `_fuzzy_flags_elastic` marca `low_confidence` por debajo de `85%` (incluida la banda `40–69` sin salvamento), `_transfer_one` rechaza realmente las pistas locales `< 85%` también en caché sin enviarlas a `create_playlist`, `validar_match` elimina el bypass L0, exige título/artista no vacíos en L1 y evalúa `_LETHAL_WORDS` antes de L1; `score_spotify_match` neutraliza el delta de duración si falta alguna duración y los fetchers de YouTube/Spotify pueblan `duration_ms`.
- **Rate limits, auth y verificación:** mapeo de `429/423` a `RateLimitError` en los hunters de YouTube y Spotify; inspección de resultados tras `asyncio.gather` para abortar ante el primer `RateLimitError` o `401/403` sin crear playlists parciales; fallo rápido en `_am_request` ante `429` delegando el cooldown al `CircuitBreaker`, propagación de `RateLimitError`/`AppleAuthError` en `_apple_playlist_total` y `_am_delete`, y `CircuitBreaker.trip()` thread-safe desde `to_thread` con expiración por tiempo.
- **Lotes parciales, ISRC y reportes:** `_sp_add_tracks` continúa con el resto de lotes ante fallos no-429 y `_sp_create` adjunta `playlist_id`/`confirmed_ids`/`pending_ids`; normalización con `normalize_isrc` en el prelookup Apple; racha `TRANSFER_MAX_CONSECUTIVE_ERRORS` limitada a errores de red/timeout/5xx; deduplicación de `dest_ids` con mapeo múltiple por ID; e indicador `verification_pending` («Pendiente») cuando falla la lectura de verificación tras crear en YouTube.

### Reproducción, descargas y Biblioteca

- **Streaming de playlists completas y refresco de Biblioteca:** `PlayQueue` y `PlayerBar` soportan reproducción continua de playlists remotas por streaming sin descarga previa, y `LibraryView` se refresca automáticamente al completarse las descargas.
- **Descargas paralelas e índice local:** serialización por `(target_dir, stem)` en `download_audio` y limpieza de temporales de procesos ya detenidos; filtro de directos y duración máxima también en URL directa de YouTube; `resume_downloads()` limpia `download_paused` tras cerrar la sesión previa; y el cruce previo en `download_flow` respeta el formato pedido, propaga `source_path` a alias y lee `LocalIndex.snapshot_files()` bajo `RLock`.

### Onboarding y sesiones

- **Detección de Spotify y feedback en vivo:** `spotify_candidates` y `SpotifyClient` aceptan sesiones abiertas con `sp_dc` sin exigir `sp_key`; el paso «Conectar plataformas» de `OnboardingView` muestra en vivo el estado de sesión detectado; `ConfigWizard` indica «Verificando sesión del navegador…» mientras corre el preflight inicial y se refresca al terminar; y `_restore_key_handler` restaura los atajos globales comparando con `==` sobre la referencia instalada.

### Ajustes, letras en vivo, caché y estabilidad UI

- **Concurrencia de `settings_store` y navegador preferido:** todos los setters read-modify-write de `settings_store` (`set_download_dir`, `add_local_folder`, `remove_local_folder`, `set_volume`, `set_download_format`, `set_preferred_browser`, `_set_choice`, `reset_settings`) quedan protegidos de punta a punta con `_LOCK`; `browser_session` consulta `get_preferred_browser()` al ordenar candidatos y `ConfigView` propaga el cambio en vivo sobre los clientes.
- **Letras en vivo y cachés:** `LyricsPane` se suscribe a `settings_store` (limpiando caché y recargando la pista activa al cambiar proveedor o apagar letras) y se desuscribe en `dispose()`; `MusicApiService` retiene referencias de las tareas de refresco del caché de playlists en `_playlist_refresh_tasks` y marca `PlaylistMeta.from_stale_cache`; y `cover_warmer` retiene sus tareas y solo marca en `_done` las portadas descargadas con éxito.
- **Descargas y estabilidad UI:** `download_flow` escribe `item["percent"]` en el loop `asyncio` vía `call_soon_threadsafe`, el clic en la tarjeta `DESTINO` sin playlist cargada muestra aviso al usuario, y `spawn_task` retiene referencias de tareas asíncronas lanzadas desde `ui/`.
- **Selección y apertura de navegador por plataforma:** `settings_store` soporta overrides/excepciones por plataforma sobre `preferred_browser` (`__global__`, `__auto__` o navegador concreto); `ConfigWizard` persiste el selector al pulsar «Guardar y Aplicar» y «Abrir y iniciar sesión» lanza el navegador elegido (`open_in_preferred_browser` / `resolve_browser_launch_command`) con fallback al navegador del sistema si no está instalado o falla al abrir; `browser_session._order_candidates` respeta de forma estricta el navegador instalado elegido (incluyendo `apple_candidates`) y solo cae al resto si el navegador guardado no está detectado.

## 4.11.0 — 2026-11-17 · Sala de escucha, Reproduciendo, Letras, Streaming y Caché

> Cierra la migración visual **Sala de escucha**, incorpora **Inicio**, **Biblioteca** renovada, **Configuración** en 8 secciones, **Letras sincronizadas**, **escena Reproduciendo**, **streaming sin descargar**, **crossfade**, **cachés persistentes** de playlists/portadas y las correcciones de estabilidad y ciclo de vida acumuladas desde `4.10.0`.

### Interfaz «Sala de escucha», Inicio y Navegación

- **Estética y tokens canónicos:** migración completa de vistas, diálogos, tarjetas y barra reproductora a `ui/theme/tokens.py` (radios afilados `RADIUS_SHARP`, relieve de papel, texto cálido, `app_switch` cuadrado, sello hanko y reveal ASCII acotado en skeletons respetando `reduce_motion`).
- **Rail lateral e Inicio:** rail colapsable (`68/220 px`), nueva vista **Inicio** (`ui/views/home_view.py`) con accesos rápidos y última pista/reanudación, navegación por regiones con foco y atajos de teclado (`Ctrl+K`, `/`, `Q`, `M`, `Espacio`, `Esc`) sin interferir al escribir en campos de texto.
- **Gestión reorganizada:** selector de origen, destino y acciones principales unificados en el sidebar; acceso directo a **Fusionar playlists** también en el estado vacío (`IDLE`); diálogo **Post-mortem** con motivos reales de fallo, apertura automática al pulsar «Ver Detalles» y exportación JSON a `config/transfer_reports/`.
- **Onboarding:** bienvenida renovada con fondo animado `disco`/constelación sensible a foco y movimiento reducido, más paso actualizado de reproducción, streaming y fundido.

### Reproducción, Escena Reproduciendo, Letras y Streaming

- **Escena Reproduciendo (`NowPlayingScene`):** vista inmersiva a pantalla completa al pulsar la miniatura del reproductor, con vinilo giratorio, fondo ambiental OLED extraído de la portada, cola/letra lateral ocultable (`scene_right_panel_open`) y portadas locales re-extraídas a alta resolución.
- **Letras sincronizadas:** backend `LRCLIB`, parser `.lrc` e incrustación/guardado opcional de letras (`.lrc` y etiquetas) al descargar; pestaña `Letra` en vivo en el panel lateral y en la escena, con invalidación de consultas obsoletas al cambiar de pista.
- **Reproducción sin descargar (`yt-dlp`):** disponible desde el menú contextual de pistas remotas en Biblioteca y filas de Gestión (`SongRow`), con verificación de candidatos, descarte de directos/vídeos largos, detección de caducidad de URL (`expire=` / TTL) y re-resolución ante fallo de arranque o clics rápidos.
- **Fundido / Crossfade y Reanudar al abrir:** crossfade real entre dos decks (`0–3 s`), pausa/parada limpia de ambos decks sin dejar el saliente sonando, ticker continuo tras crossfade automático, conservación de la última pista sin corte temprano y restauración segura de la última pista/posición local al abrir.

### Biblioteca, Configuración y Cachés

- **Biblioteca:** tarjetas de 160 px con lomo obi, búsqueda instantánea de playlists y búsqueda por título/artista/álbum dentro de cualquier playlist o carpeta local (`PlaylistDetailView`), filtros (`Con canciones`, `+100 pistas`, `Sincronizada hoy`) con reseteo al cambiar de fuente, pestañas `Carpetas` / `Playlists` en Local y orden de estantes (`Recientes`, `A a Z`, `Z a A`) persistido entre Biblioteca y Config.
- **Caché persistente de playlists y portadas:** `services/playlist_cache.py` guarda playlists de plataforma (`TTL 600 s`, tope 200 archivos) con patrón *stale-while-revalidate*; `services/cover_cache.py` + `services/cover_warmer.py` memorizan el índice de portadas en disco y precargan en segundo plano.
- **Configuración en 8 secciones:** `Conexiones`, `Reproducción`, `Descargas`, `Biblioteca`, `Accesibilidad`, `Apariencia`, `Datos` y `Acerca de` con `settings_store` cacheado en memoria (sin I/O repetido en el hilo de UI) y opción **Aviso al abrir** para comprobar nuevas releases en GitHub al iniciar.

### Descargas

- **Ciclo de vida de la cola:** encolar durante la pausa o justo después de cancelar abre una sesión nueva en vez de meterse en la que está cerrando, que marcaba las pistas como «Pausada»/«Cancelada» sin intentarlas y al terminar pisaba el estado y los eventos de la siguiente. La cola nueva hereda la pausa si el usuario había pausado.
- **Contexto por pista:** formato, carpeta, playlist y plataforma se guardan por pista y se agrupan antes de reencolar, así reanudar y reintentar con playlists mezcladas devuelve cada una a su destino en vez de a la carpeta de la primera.
- **Duplicados del mismo track:** cuando el detalle se recarga y la misma canción llega como otro objeto `Track`, la descarga compartida ahora propaga `source_path` al duplicado; antes se quedaba sin ruta y sin reproducción.
- **Manifiesto por playlist:** se escribe una sola vez al cerrar la sesión en lugar de reescribir el archivo por cada pista (E/S síncrona en el hilo de la UI y O(n²)), y se elimina la rama muerta de `_run_downloads` que duplicaba la inicialización de la sesión.
- **Acciones de lote:** «Reproducir» y «Descargar» de la selección múltiple comprueban el archivo en disco con `os.path.isfile`; la caché `_has_file_by_id` daba por bueno un archivo ya borrado.

### Reproducción, portadas y caché

- **Caché de playlists de plataforma:** `services/playlist_cache.py` guarda metadatos y pistas en `config/playlist_cache/` (TTL de 600 s, tope de 200 archivos con poda de los más antiguos). Reabrir una playlist dentro del TTL ya no pagina la API; una entrada vencida se sirve al instante y se refresca en segundo plano (stale-while-revalidate), conservando la copia anterior si el refresco falla. La sincronización de Biblioteca fuerza la descarga (`use_cache=False`) para no importar un manifiesto desactualizado.
- **Portadas persistentes y nítidas:** `services/cover_cache.py` memoriza el índice por archivo+mtime y expone data URIs ya cacheados, y `services/cover_warmer.py` descarga en segundo plano las portadas que faltan. Las miniaturas grandes (≥96 px) suben las URLs del CDN de Google a `=s1000` y usan el data URI local cuando existe; las filas pequeñas conservan el bitmap de 120 px para no multiplicar el tráfico. En la escena Reproduciendo las portadas locales se re-extraen del audio a alta resolución en vez de ampliar el data URI de 96 px de las filas.
- **Escena Reproduciendo:** se retira el botón duplicado de la barra (el acceso queda en el clic de la miniatura), el layout fija 540 px para la columna izquierda, portada de 340 px y columna derecha de 680 px, y añade junto al volumen un botón para ocultar o mostrar Letra y Cola, persistido como `scene_right_panel_open` (visible por defecto).
- **Cola con portada:** las filas del panel de cola muestran la portada de 40 px, como el resto de listas.

## 4.10.0 — 2026-11-13 · Bloque 2 de gestión, Flet 1.1.2, arquitectura modular y reconocimiento cruzado

> Consolida el **Bloque 2 — Flujos de gestión** (`2.1`–`2.11`), el pulido UX de Gestión (`3.5`), la actualización a **Flet `1.1.2`**, la modularización de la capa UI/core/services por composición, el panel de cola lateral `D26`, optimizaciones de rendimiento y el reconocimiento cruzado sin descargas duplicadas.
>
> **Nota de numeración:** el bloque se publicó brevemente como `5.0.0` y se renumeró a `4.10.0` el mismo día; el tag y la release `v5.0.0` se borraron (0 descargas) y se republicaron como `v4.10.0`. Criterio: una versión menor por bloque, sin subversiones ni parches intermedios.

### Flujos de gestión y workspace (Bloque 2 + 3.5)

- **Selector de biblioteca, barra contextual y destino en diálogo:** Gestión reemplaza el pegado permanente de ID/URL y el bloqueo de destino en el sidebar por el selector de playlists sincronizadas por plataforma (`_playlist_pick`, con entrada manual plegada bajo «Avanzado»), un diálogo de transferencia con selección de destino y preflight de sesión en vivo (`ui/dialogs/transfer_dialog.py`), y una barra de acciones contextuales sobre la tabla (`Transferir`, `Organizar`, `Dividir`, `Reorganizar`, `Descargar`, `Exportar`) oculta automáticamente cuando no hay playlist cargada.
- **Fusión y exportación a plataformas:** `merge_playlists` y `AppState.merge_sources` permiten unir playlists de plataforma, carpetas locales o manifiestos con deduplicación en cascada (`ISRC → ID → título/artista/duración`) desde `ui/dialogs/merge_dialog.py` (botón `Fusionar` en la cabecera). `add_tracks_to_playlist` y `ui/dialogs/export_dialog.py` permiten añadir canciones o exportar carpetas/listas locales directamente a una playlist de YouTube Music, Apple Music o Spotify.
- **Búsqueda de catálogo en Gestión:** `search_catalog`, `fetch_album_tracks` y `fetch_artist_overview` por plataforma alimentan `ui/shell/catalog_panel.py` con pestañas `Canciones`, `Álbumes` y `Artistas` para explorar e incorporar pistas directamente.

### Biblioteca, descargas y reconocimiento cruzado

- **Manifiestos sin descarga y acciones en detalle:** `engine/local_manifests.py` permite importar playlists de plataformas en Local sin descargar audio, manteniendo orden y portadas. `PlaylistDetailView` incorpora menús contextuales bajo demanda (`ui/components/context_menu.py`), selección múltiple, reproducción aleatoria contextual (`PlayQueue.shuffle_from_context`) y recuperación de faltantes (`ui/views/download_recovery.py`).
- **Reconocimiento cruzado y contrato de manifiestos:** `match_tracks_against_library` (`services/local_index.py`) resuelve pistas contra su carpeta, playlists hermanas descargadas y carpetas locales indexadas; el guard en `core/download_flow.py` evita redescargar pistas ya existentes en disco y `_write_download_manifest` conserva las entradas externas con `path` vacío para no contaminar `playlist.json` con rutas ajenas.
- **Cierre de descargas y portadas:** corregido el falso error al pausar descargas, preservada la portada exacta al quitar manifiestos y ocultos los campos de URL/origen interno en los candidatos de alternativas.

### UI, Flet 1.1.2 y rendimiento

- **Migración a Flet `1.1.2` y teclado:** actualizados `flet`, `flet-desktop`, `flet-cli` y `flet-audio` a `1.1.2` (con `FLET_DESKTOP_FLAVOR="full"` en Linux), `Theme.input_decoration_theme`, constraints nativos en diálogos, `Dropdown.on_select`, `ui/shell/keymap.py` y onboarding con `NO_AT_BRIDGE=1` en Linux para evitar bloqueos AT-SPI en arranque.
- **Panel de cola por empuje (`D26`) y Biblioteca en wrap fijo:** `PlayerQueuePanel` (`ui/player/player_queue.py`) anima el ancho del tercer hijo del `Row` raíz (`0 ↔ PLAYER_QUEUE_W`) con pestañas `Cola`/`Letra` y oculta la columna `ÁLBUM` en Gestión al abrirse; Biblioteca usa tarjetas fijas de `160 px` con selector de fuente persistente al volver del detalle.
- **Fluidez y estabilidad de loop:** marshaling de `_schedule_state_render` al loop principal (`call_soon_threadsafe`), menús contextuales alojados en un único overlay bajo demanda, eliminación de repintados ocultos y `page.update()` globales, caché del fallback TOTP de Spotify, virtualización de listas con `item_extent=ITEM_H` y retirada de hover/scale/tooltips pesados en filas repetidas.
- **Pulido de formularios:** etiquetas «Criterio secundario/terciario» en `organize_panel.py` e indicador «Sesión guardada» en `sp_dc`/`sp_key` dentro del asistente de credenciales.

### Arquitectura modular

- **Composición y desacoplamiento por capas:** `engine/` y `services/` desacoplados de `core.transfer`; `MusicApiService` y `AppState` migrados de mixins a composición (`services/platforms/`, `TransferRunner`, `DownloadRunner`); capa `ui/` reorganizada en `theme/`, `components/`, `player/`, `setup/`, `dialogs/`, `views/` y `shell/` (documentación bilingüe de arquitectura actualizada y suite `unittest` de 133 pruebas).

## 4.9.0 — 2026-11-08 · Phosphor Icons y Bloque 1 de fiabilidad

> Cierra el **Bloque 1 — Fiabilidad** del roadmap (1.1–1.11) y la migración de la interfaz a Phosphor Icons que ya estaba en `main`. Los pendientes de los bloques 2 a 5 quedan fuera a propósito.

### Identidad visual

- **Migración a Phosphor Icons:** `ui/icons.py` centraliza los glifos de Phosphor 2.1.2 en `PIcons` y `ui/fonts.py` registra `Phosphor` y `Phosphor Fill`. Se migraron bienvenida, rail de navegación, reproductor, paneles de Config/reportes, listas, Biblioteca y Descargas, y se desactivó el splash nativo de Material. `app_icon` y `app_icon_button` normalizan la geometría de los glifos y el padding de los botones.
- **Animaciones de paneles:** el panel de cola de reproducción pasa a ser un overlay deslizante por transformación (`offset`/opacidad) en vez de animar su ancho dentro del `Row`, así que abrirlo ya no redimensiona las listas ni la grilla de Biblioteca. El colapso del rail recorta las etiquetas por ancho/opacidad con clip. Las tarjetas de Biblioteca conservan su tamaño fijo dentro de la celda de grilla.

### Fiabilidad

- **1.1 Validación de sesión antes de transferir:** `auth_session_ok` nace en `None` (sin validar) en lugar de `True`, y los iconos de sesión distinguen «sin validar» de «expirada». `_on_transfer` hace un preflight real del destino (`check_sessions`) después de comprobar selección y divisiones, y bloquea con un mensaje accionable si la sesión no responde.
- **1.2 Metadatos con Mutagen:** cuando la pista no trae artista, se deriva de `album_artist` o del nombre `Artista - Título` del archivo en vez de escribirse vacío. Se verificó MP3, M4A, Opus, FLAC y WAV; Opus y WAV conservan su `cover.jpg` lateral.
- **1.3 Portadas con prioridad 1:1:** las miniaturas de vídeo de YouTube (`i.ytimg.com`, `img.youtube.com`) se identifican por host y ruta y ya no entran como respaldo cuando existe cualquier artwork de álbum. `_resolve_artwork` exige además que la portada pase la validación de tamaño.
- **1.4 Recorte de barras:** `normalize_cover` detecta letterbox y pillarbox y recorta solo el borde uniforme, con topes por eje (12 px de tolerancia, 30 % máximo) y una guarda que impide recortar una imagen completamente uniforme. Se aplica antes de la rama cuadrada, así que un 1:1 con barras internas también se corrige.
- **1.5 Recalcular portadas existentes:** Config añade «Recalcular portadas», que informa cuántas cambiarían, agrupa por origen y pide confirmación antes de sobrescribir. `write_cover` escribe solo la portada, sin depender de que haya otros metadatos.
- **1.6 Mejor selección de yt-dlp:** la búsqueda pide `ytsearch5`, filtra directos y vídeos de más de 20 minutos y ordena por similitud de título/artista más cercanía de duración, en lugar de quedarse con el primer resultado. La resolución automática y la búsqueda manual comparten el mismo ranking.
- **1.7 Conservar playlist, orden y portada:** cada playlist descargada va a su subcarpeta con `playlist.json` (nombre, plataforma, orden original y ruta de cada pista). La Biblioteca lista esas subcarpetas como playlists descargadas dentro de Local y respeta el orden del manifiesto al abrirlas.
- **1.8 Pausa real de descargas:** pausar detiene también la pista en curso. yt-dlp no tiene pausa nativa, así que se aborta desde el progress hook, se conserva el `.part` y se reanuda con `continuedl` desde donde estaba. La UI muestra «En pausa · N pendientes» y alterna entre Pausar y Reanudar.
- **1.9 Rendimiento de bibliotecas locales:** índice persistente en `config/local_index.json` con validez por `path + mtime + size`, caché de portadas por carpeta y escaneo del detalle en un worker. El recuento de las tarjetas se detiene a 150 archivos. Medido con 300 archivos: 0,571 s la primera lectura y 0,014 s la segunda.
- **1.10 Animación de selección en Biblioteca:** la fila de una playlist restaura `scale` y `opacity` en `finally` y libera el task al terminar, así que un cambio de vista durante la animación ya no deja la fila encogida.
- **1.11 Panel de resultados de descarga:** el cierre de la cola agrupa descargadas, omitidas, fallidas y faltantes con formato, duración, ruta y motivo por pista. Las fallidas y las que nunca se intentaron permiten rebuscar en YouTube, ver los cinco candidatos con su duración y descargar otro, o reintentar la pista en otro contenedor.

## 4.8.2 — 2026-11-06 · Bienvenida guiada, bundle ZIP y empaquetado standalone

- **Bienvenida de primera ejecución:** overlay a pantalla completa (`ui/onboarding.py`, pasos en `ONBOARDING_STEPS`, fondo en `ui/onboarding_bg.py`) con siete pasos (bienvenida, Gestión, Biblioteca/Descargas, preferencias, sistema y actualizaciones, conectar plataformas, listo). Al finalizar guarda `onboarding_done` en `config/settings.json`; se reabre desde Config.
- **Integración con el sistema y accesos directos (`services/desktop_integration.py`):** creación e instalación de lanzadores `.desktop` en Linux (`$XDG_DATA_HOME/applications` e iconos hicolor) y accesos directos `.lnk` en Windows. Distingue entre AppImage (detecta `$APPIMAGE`), paquete binario, instalador de Inno Setup (que preserva accesos en actualización) y ZIP portable. Auto-sincroniza silenciosamente el lanzador en el arranque (`app.py`) si la ruta del AppImage o ejecutable cambia tras una actualización; solo actúa en builds empaquetadas, nunca al ejecutar desde el código fuente.
- **Comprobación de actualizaciones (`services/update_checker.py`):** consulta a GitHub Releases desde Config con instrucciones contextuales según el modo de empaquetado del usuario.
- **Bundle ZIP portátil:** `scripts/build_release_bundle.py` genera `Melomaniac-vX.Y.Z.zip` con los lanzadores `run.sh`/`run.bat` incluidos, reutilizable para cualquier versión.
- **Empaquetado standalone Linux y Windows con CI:** `scripts/build_linux.py` (PyInstaller + appimagetool) produce el AppImage y el `tar.gz`; `scripts/windows/installer.iss` (Inno Setup) y `python -m flet_cli.cli pack` producen el instalador y el ZIP de Windows. El workflow `.github/workflows/build-binaries.yml` compila ambos en GitHub Actions ante cada tag `v*` y sube los binarios a los assets del release (sin archivos `.txt` de hashes: GitHub muestra el SHA-256 de cada asset). El comando de empaquetado es `python -m flet_cli.cli pack` y `flet-cli==1.0.5` queda fijado en `requirements.txt`. En binarios (`sys.frozen`), `services/authentication.py` desacopla `CONFIG_DIR` de la carpeta de instalación (`$XDG_CONFIG_HOME/melomaniac` en Linux, `%APPDATA%\Melomaniac` en Windows), preservando el modo portable si existe `config/` escribible o `portable.flag`.

## 4.8.0 — 2026-10-29 · Reproductor integrado, sesión de navegador y MPRIS

> Versión de trabajo consolidada que incorpora el reproductor de audio nativo, derivación de sesiones de navegador en memoria y exposición D-Bus/MPRIS para el escritorio. Tag anterior: `v4.6.0`.

- **Lanzadores rápidos de un clic:** `run.bat` (Windows) y `run.sh` (Linux/macOS) automatizan la comprobación de Python, creación del entorno virtual `.venv`, instalación de dependencias y ejecución de la app en un solo paso.
- **Reproductor de audio integrado:** barra inferior persistente `PlayerBar` con `flet-audio` 1.0.5 (`FLET_DESKTOP_FLAVOR=full`), cola de reproducción reordenable `PlayQueue` y panel `PlayerQueuePanel`. Soporte de reproducción para FLAC, MP3, M4A, Opus y WAV. Control de volumen, mute, shuffle y modos repeat persistidos.
- **Exposición MPRIS (D-Bus) en Linux:** nuevo servicio `services/mpris_service.py` (`org.mpris.MediaPlayer2.melomaniac`) que expone las interfaces estándar `MediaPlayer2` y `Player`. Permite control por teclas multimedia y widgets de escritorio (Caelestia/Quickshell, playerctl, Waybar, GNOME/KDE). Incluye señal `Seeked`, sincronización de estado, métodos de transporte y conversión de portadas locales en Data URIs a archivos en caché `config/cover_cache/embedded_{hash}.jpg` (`file:///...`).
- **Sesión de navegador en memoria (Plan A):** `services/browser_session.py` resuelve sesiones activas de YouTube Music y Spotify directamente desde Firefox (copia en RAM de `cookies.sqlite`) y Chromium vía `yt-dlp`. Elimina la necesidad de exportar cookies manuales sin persistir `SAPISIDHASH` ni credenciales sensibles en disco.
- **Módulo Config y portadas:** vista `ui/config_view.py` para preferencias de descargas, carpetas destino y caché de portadas. Cadena de resolución de portadas por álbum (`services/covers.py`) con CircuitBreaker dedicado y caché atómica.
- **Biblioteca y Gestión:** integración de «Crear playlist» desde el detalle de carpetas locales en Biblioteca, selector de fuentes compacto y acciones de reproducción directa por pista en Biblioteca y Descargas.

## 4.7.0 — 2026-10-25 · Descargas de audio y mejoras de Biblioteca

> Versión de trabajo que consolida los commits posteriores al tag `v4.6.0`.

- Descargas: nueva cola de audio con `yt-dlp`; resuelve pistas en YouTube, extrae solo audio, escribe metadatos/portada y admite MP3, M4A, Opus, FLAC y WAV. La UI incluye progreso, resultados y cancelación.
- Descargas: preflight de FFmpeg. Sin `ffmpeg` en `PATH` la cola falla en bloque con un banner accionable y el botón de descarga deshabilitado, en lugar de fallar pista por pista. `DownloadResult.code` expone `NO_FFMPEG`.
- Portadas: nueva cadena de resolución por álbum (`services/covers.py`) sobre `services/cover_cache.py`: portada de la plataforma (subiendo la resolución del CDN de YouTube), ISRC en MusicBrainz/CAA, iTunes y Deezer, con validación de álbum/artista para descartar homónimos. Una sola consulta por `album_artist|album|año`.
- Portadas: todo se normaliza a JPEG cuadrado de 800 px. Una imagen no cuadrada se rellena con fondo neutro, nunca se recorta: un thumbnail 16:9 de YouTube ya no se usa como artwork.
- Portadas: `read_cover` lee el APIC de cualquier MP3 real (antes solo lo hacía si el objeto cargado ya era `ID3`) y `write_cover_sidecar` deja `cover.jpg` en Opus y WAV, que no admiten portada incrustada fiable.
- Descargas: estado «omitida» para archivos que ya existían, con resumen `OK / Fallidas / Omitidas`, y el formato elegido se persiste en `settings.json`.
- Config: el cuarto destino del rail deja de ser un placeholder. Ajusta formato de descarga, permiso de portadas online, carpeta destino y limpieza del caché de portadas. El wizard de credenciales sigue en el engranaje.
- Descargas reutiliza `source_url` para pistas de YouTube Music y la sesión existente en memoria si necesita cookies; no crea `cookies.txt`. No incluye reproducción integrada ni poda automática de caché.
- YouTube Music: estabiliza el preflight y la renovación de sesión; corrige la Biblioteca cuando el servidor responde con pantalla de inicio de sesión.
- Spotify: reduce el bloqueo durante la sincronización de Biblioteca al diferir la carga del detalle y aplicar timeout por página.
- Diseño: se probaron `#3B5AFF`, `#214AFF` y `#1B4CB6`; se restauró el acento original `#4F8BFF`.
- Dependencias: alinea `flet`, `flet-desktop` y `flet-audio` en `1.0.5`, e incorpora `yt-dlp`.
- Reproductor: el servicio `flet_audio.Audio` se crea en la primera reproducción y siempre con `src`. Crearlo vacío hacía que su `update()` en Dart lanzara `Audio must have "src" specified` y dejara el servicio inservible: la barra mostraba `0:00 / 0:00` y no sonaba nada. Los errores de `play` dejan de silenciarse y se registran en el panel de Consola.
- Escritorio: `app.py` fija `FLET_DESKTOP_FLAVOR=full` antes de lanzar el cliente. El flavor `light` (el predeterminado en Linux) no incluye el plugin de audio y el reproductor quedaba mudo sin ningún error visible.
- Bibliotecas y portadas: el orden de proveedores depende del origen. Apple Music y Spotify usan su artwork cuadrado; las URL del CDN de YouTube pasan detrás de iTunes/Deezer, porque son miniaturas de vídeo y no carátulas de álbum.
- Portadas: la miniatura de fila, tarjeta y detalle recibe el tamaño de su recuadro (`_thumb_content_for(..., box=N)`). `ft.Image` no admite `alignment` en Flet 1.0.5 y una portada con dimensiones inesperadas quedaba descentrada.
- Biblioteca: selector de fuente compacto de una sola fila con cuatro segmentos (YouTube / Apple / Spotify / Local), en lugar de etiquetas largas que se partían en tres filas.
- Biblioteca: el detalle de una carpeta local ofrece «Crear playlist», que carga sus pistas en Gestión con origen «Archivo Local» listo para elegir destino y transferir.
- Config: la vista usa el mismo chasis que Descargas (padding de 16, cabecera fija y divisoria) y la carpeta destino aparece desde el primer render.

## 4.6.0 — 2026-10-23 · Búsqueda deduplicada, variantes cirílicas y aborto temprano

> Release que consolida la versión de trabajo `4.5.2` (nunca etiquetada) y los cambios posteriores. Tag anterior: `v4.5.1`.

- Búsqueda: `SingleFlight` deduplica pistas equivalentes concurrentes por plataforma, metadatos limpios, duración, explicit e ISRC. Los errores no se cachean y cancelar un seguidor no cancela al líder.
- Matching: variantes de consulta ampliadas con transliteración cirílica (ruso, ucraniano, bielorruso y serbio) y fallback solo título. Se conserva el mejor resultado y solo se sigue buscando si no hay match o hay `needs_review`.
- Caché: `search_cache.json` se persiste cada `SEARCH_CACHE_FLUSH_EVERY=25` entradas y al cerrar la transferencia, en lugar de reescribirse por cada pista.
- Robustez: tras `TRANSFER_MAX_CONSECUTIVE_ERRORS=8` errores de red consecutivos se aborta la transferencia; las pistas no procesadas quedan `pending` y el reporte las marca como interrumpidas. Los fallos transitorios ya no se guardan como `not_found`.
- Consolida el trabajo de `4.5.2`: reporte de cierre con alternativas, rail flotante, normalización de IDs/URLs, paginación paralela de Apple, migración a Flet 1.0.1 y correcciones de Biblioteca/Spotify.

### Commits incluidos desde v4.5.1

- `a3744c4` fix: elimina playlists de Spotify con el ID correcto
- `4f8efab` fix: normaliza IDs y URLs de playlists
- `03c3980` docs: documenta rail flotante y siguientes pasos
- `65ecc69` feat(ui): rail flotante colapsable con Config al fondo
- `483a108` fix: recuerda alternativas resueltas en la caché de búsquedas
- `8e24020` fix: acelera inserciones de Spotify y ajusta UI del reporte
- `95fd270` perf: optimiza renders y operaciones masivas en la UI
- `a02b392` Update documentation and design specifications for Melomaniac v4.5.2
- `4f4784f` feat: reporte de cierre con búsqueda de alternativas y verificación Apple
- `040bbe2` fix: Solucionados errores en la biblioteca relacionados a spotify y apple music
- `536de83` chore: deja AGENTS.md fuera del repo (local + ignorado)
- `9a98fbc` chore: gitignore actualized
- `06fa308` chore: bump 4.5.1 -> 4.5.2
- `bde17a3` docs: agrega AGENTS.md con reglas del proyecto
- `a0247d6` chore: flet 0.86.5 -> 1.0.1 + gitignore opencode.json
- `f132995` fix(ui): migracion Flet 1.0 con input_border canonico + import faltante en song_row
- `8f939dc` fix(biblioteca): skeleton paridad Inicio + album + scale + Apple count + Spotify ctor + launch_url
- `bff3cff` fix: PopupMenuItem content= en vez de text= (Flet 0.86) + Editar queda Outlined aparte
- `11fc6d0` feat: division preview popup, transfer por division con guardar/siguiente, editar expand con aplicar/revertir
- `c5ca5e3` fix: mejoras Dividir, correcciones, UI, lógica y experiencia

## 4.5.2 — 2026-10-05 · F6 + migración Flet 1.0

> Versión de trabajo documentada; no se creó un tag `v4.5.2`. Su contenido se consolida en `4.6.0`.

- Migra a `flet==1.0.1`: helper canónico `input_border()` en `ui/widgets.py`, `Icon.name` → `Icon.icon`, `PopupMenuButton` con `icon=` nativo.
- Corrige `NameError` por import faltante de `input_border` en `ui/song_row.py` que rompía `_sync_list_view`.

- Refina las vistas **Lista**, **Doble** y **Preview**, los skeletons responsive y la navegación `NavigationRail`.
- 2026-10-22: rail de navegación flotante y docked (`68 px` colapsado / `220 px` expandido), con «Gestión» en lugar de «Inicio», Config al fondo y labels animados sin saltos. Reutiliza radios canónicos en inputs, botones y diálogos.
- 2026-10-22: normaliza IDs y URLs de playlist (`spotify:playlist:<id>`, enlaces web de Spotify/Apple/YouTube) al cargar, crear, insertar y borrar. Corrige el doble prefijo de Spotify en la inserción manual y la URL de «Abrir playlist»; la UI de carga acepta ID o URL.
- 2026-10-22: corrige la eliminación de playlists de Spotify: `PrivatePlaylist.delete_playlist()` no recibe el ID; se construye con el ID y se invoca sin argumentos. Verificado con una playlist temporal creada y eliminada en vivo.
- Mejora Organizar/Dividir: preview por división, transferencia secuencial por división, y aplicar/revertir ajustes; la UI actual no tiene selector de alcance y `platform` no es criterio.
- Corrige la Biblioteca existente: skeletons, metadatos de álbum, conteo Apple Music, inicialización Spotify y apertura de URLs externas; Descargas sigue en desarrollo.
- Migra a Flet 1.0.1 y corrige compatibilidad de controles, incluido `PopupMenuItem`.
- Actualiza reglas locales de `AGENTS.md`, `.gitignore` y documentación bilingüe para reflejar el estado vigente.
- Documenta `4.5.2` como versión de trabajo actual.
- 2026-10-16: corrige errores de Biblioteca relacionados con Spotify y Apple Music.
- 2026-10-22: Apple Music pasa a `httpx.Client` y las playlists de más de 100 pistas se paginan por `offset` en paralelo (`APPLE_PAGE_WORKERS=5`), reutilizando la primera página de `include=tracks`. Lectura de 1.022 pistas: 8,5 s → 2,1 s con resultado y orden idénticos. `requests` se mantiene para YouTube Music porque `ytmusicapi` exige `requests.Session`.
- 2026-10-22: reporte de cierre de transferencia siempre visible (`ui/transfer_report.py`): nombre/descripción, confirmadas, tiempo y faltantes agrupados (`not_found`, `revision`, `api_rejected`, `error`). Permite re-buscar alternativas con consulta editable e insertarlas en la playlist recién creada. Historial append-only en `config/transfer_history.jsonl`.
- 2026-10-22: Apple verifica la playlist creada (`_am_playlist_track_ids`) y devuelve los IDs realmente rechazados; las playlists de catálogo sin `meta.total` se paginan por olas hasta la primera página incompleta.
- 2026-10-22: retira `spotipy`, `pymemcache` y `fonttools` de `requirements.txt` (sin imports ni dependencias activas).
- 2026-10-23: adopta patrones de la investigación externa sin copiar código: singleflight de búsquedas en `MusicApiService.search_with_fallback` (clave por plataforma, metadatos limpios, duración, explicit e ISRC), persistencia de `search_cache.json` por lotes (`SEARCH_CACHE_FLUSH_EVERY=25`) con flush al cerrar la transferencia, transliteración cirílica + fallback solo título con ranking del mejor resultado, y aborto temprano tras 8 errores de red consecutivos (`TRANSFER_MAX_CONSECUTIVE_ERRORS=8`) sin cachear fallos transitorios como `not_found`. Validado con `compileall` y pruebas ad hoc; medición con playlists reales pendiente.

## 4.0.0 — 2026-09-19 · Export local + orden configurable + preparación navegación

- **BREAKING**: Bump semver a `4.0.0` por cambios de arquitectura (export/import con orden, destino local, base para Rail/Tabs/Drawer y doble vista Organizar/Dividir). Renombrado visible a **Melomaniac** (sin sufijo Pass).
- `engine/parsers.py`: añade `order="artist-title"|"title-artist"` a `_parse_local_line/_parse_csv/_parse_wpl/parse_local_playlist` con correct handling NFC y fallback posicional; default `artist-title` compatible TuneMyMusic.
- `engine/exporters.py` nuevo espejo de parsers: `export_tracks`/`default_export_path` con `pathlib` + `FilePicker.save_file`, formatos TXT/CSV/M3U8/XSPF, headers según orden, saneado de nombres, ISRC en XSPF.
- `core/config.py`: `EXPORT_DEST_LABEL`, `EXPORT_FORMATS/ORDERS`, `DEFAULT_EXPORT_ORDER/FORMAT`.
- `core/state.py`: `local_parse_order/local_export_order/local_export_format/local_export_dir` en `AppState`.
- `ui/main_ui.py`: destino `Archivo Local (Exportar)` en dropdown, botón `Transferir↔Exportar` dinámico, diálogos `Pegar Texto` y `Nombra playlist` con `SegmentedButton` de orden, `_open_export_dialog` con formato/orden/ruta + `FilePicker`.
- Actualiza `ARCHITECTURE.md`/`README.md` y headers a `v4.0.0`.

## 4.0.0 — 2026-09-16 · Actualización documental

- Sincroniza ambos README con las funcionalidades actuales: importación de audio y metadatos Mutagen, escaneo de disponibilidad, caché, límites de concurrencia y lotes por plataforma.
- Actualiza ambas versiones de la arquitectura con la composición real de `AppState`, `MusicApiService`, `AuthManager` y la UI.
- Documenta el comportamiento actual de descripciones en Spotify, la resolución de ISRC en Apple Music y los formatos locales soportados.

## 4.0.0 — 2026-09-09

- Permite editar el nombre y la descripción de la playlist antes de iniciar la transferencia.
- Añade el álbum como metadato visible en cada fila de la playlist.
- Corrige el diálogo modal de metadatos: el backdrop ahora es hijo directo del `Stack` raíz, gestiona `on_click` directamente y usa `ink=False`.
- Reorganiza la configuración runtime en `config/` y mueve autenticación, metadatos de audio y resiliencia a sus paquetes correspondientes.
- Mantiene la versión del proyecto alineada en `4.0.0`.
- Incluye pruebas unitarias para ISRC, Mutagen y Apple Music; la UI continúa validándose manualmente.
