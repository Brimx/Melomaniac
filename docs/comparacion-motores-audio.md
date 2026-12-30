# Comparación de motores de audio

> **Estado actual (desde 5.10–5.14):** esta nota conserva la comparativa original de 2026-12-13. En producción, escritorio ya usa `libmpv` (`services/mpv_audio_backend.py`) con cliente Flet `light`, y Android usa la extensión nativa `flet-media3-audio` (`extensions/flet_media3_audio/`, Media3 1.11.2) junto con `flet-media-session`.

Melomaniac mantiene `flet-audio 1.1.4` para reproducir. En Android, `flutter_media_session 3.3.1` publica estado y recibe comandos. Una sesión activa publica espera hasta 20 segundos mientras se prepara la pista siguiente. La cola, la selección de la próxima pista y la actualización de URLs siguen en Python. La sesión del sistema puede mantenerse mientras suena una pista y aun así perder la transición a la siguiente si el proceso que administra la cola queda suspendido.

| Opción | Qué resuelve | Integración en Melomaniac |
| --- | --- | --- |
| Flet Audio sobre audioplayers y puente de sesión | Reproducción local y por URL en todas las plataformas actuales. Reutiliza crossfade, cola y caché de la aplicación. | Línea base. Validar audio, transición de pista y foco por separado con pantalla apagada. El cliente Linux requiere el perfil `full`. [Flet Audio](https://flet.dev/docs/services/audio/) · [audioplayers](https://pub.dev/packages/audioplayers) · [flutter_media_session 3.3.1](https://pub.dev/packages/flutter_media_session/versions/3.3.1) |
| just_audio + audio_service + audio_session | Cola de fuentes preparada, reproducción entre pistas y servicio Android con notificación y comandos. Control explícito de foco, interrupciones y ducking. | Primer candidato Android si falla la línea base. Validar primero el `FlutterEngine` compartido y la Activity generada por Flet. Windows y Linux necesitan implementaciones adicionales de just_audio, por lo que este ensayo se acota a Android. [just_audio](https://pub.dev/packages/just_audio#platform-support) · [audio_service](https://pub.dev/packages/audio_service#android-setup) · [audio_session](https://pub.dev/packages/audio_session) |
| AndroidX Media3 con ExoPlayer en MediaSessionService | El servicio posee el reproductor, la cola y la sesión, con independencia de la Activity. Permite pasar de pista con una fuente preparada aunque la UI quede suspendida. | Alternativa Android si el motor Flutter embebido impide integrar audio_service. Requiere un módulo nativo y sincronización del estado con Python. [Media3](https://developer.android.com/media/media3/session/background-playback) |
| media_kit con bibliotecas de audio | Motor nativo multiplataforma y cola Flutter. Introduce librerías nativas adicionales por plataforma. | Comparar solo si hay fallas de decodificación o reproducción en varias plataformas. Requiere integrar el servicio Android y medir tamaño por ABI. [media_kit](https://pub.dev/packages/media_kit#installation) |

## Ensayo de escritorio · Linux x86-64, 2026-12-13

En el cliente Flet 1.1.4, los tres motores superaron las mismas cinco pruebas de reproducción y desplazamiento. Mantener el motor actual como referencia. El candidato para experimentar con el cliente ligero es `python-mpv`; el paquete de la aplicación, la continuidad de la cola y los controles del sistema aún requieren validación.

| Cliente y motor | FLAC | ALAC/M4A | Ogg/Opus | DSD64/DSF | FLAC sobre HTTP con Range |
|---|---|---|---|---|---|
| Full · flet-audio 1.1.4 | Sí | Sí | Sí | Sí | Sí |
| Full · media_kit 1.2.6 mediante flet-video 1.1.4 | Sí | Sí | Sí | Sí | Sí |
| Light · python-mpv 1.0.8 y libmpv del sistema (mpv 0.42.0) | Sí | Sí | Sí | Sí | Sí |
| Light · flet-audio 1.1.4 | Expiró la llamada al reproducir | — | — | — | — |

**Qué se midió.** Se abrió una ventana Flet nativa oculta, con volumen silenciado. Cada archivo de ocho segundos comenzó a reproducirse y se solicitó un salto al segundo 4. La lectura posterior confirmó avance entre 4,20 y 4,27 s. Los valores son posiciones, no tiempos de carga. El servidor HTTP era local y aceptaba peticiones parciales. El resultado DSF acredita apertura y avance del reloj de reproducción; la calidad audible, la salida DSD nativa, las URLs firmadas y la reproducción en Windows quedan pendientes. El adaptador Flutter ensayado incorpora también vídeo; un futuro cliente Flutter de solo audio requeriría su propio build.

**Tamaño.** Suma de los archivos regulares de los clientes Linux Ubuntu 24.04 amd64 de la misma versión, extraídos: **54,81 MiB full y 44,92 MiB light**. Los paquetes de distribución del cliente miden **21,42 y 17,99 MiB** comprimidos. La diferencia del instalador de Melomaniac sigue abierta: la prueba de python-mpv aprovechó libmpv y sus dependencias ya instaladas. En los snapshots de ambos clientes, `flet_audio` fue la única extensión instalada que el código de UI, dominio o servicios importa y que está disponible exclusivamente en full. El cliente ligero también omite extensiones que Melomaniac no importa, entre ellas `flet_video`. [Release de Flet 1.1.4](https://github.com/flet-dev/flet/releases/tag/v1.1.4)

**Repetición.** Usar [el prototipo](../scripts/probe_desktop_audio.py) desde una sesión gráfica con una muestra de al menos seis segundos, en un entorno de prueba. Para `media-kit` instalar `flet-video==1.1.4`; para `mpv`, `python-mpv==1.0.8` y libmpv del sistema. `FLET_VIEW_PATH` debe señalar el directorio del ejecutable del cliente que se quiere medir. Una URL HTTP(S) se puede pasar en lugar del archivo. El código de salida es cero si el reloj avanza después del salto.

```bash
FLET_DESKTOP_FLAVOR=full python scripts/probe_desktop_audio.py flet muestra.flac
FLET_DESKTOP_FLAVOR=full python scripts/probe_desktop_audio.py media-kit muestra.flac
FLET_DESKTOP_FLAVOR=light python scripts/probe_desktop_audio.py mpv muestra.flac
```

**Integración pendiente antes de elegir motor.** Repetir con una URL real resuelta por la aplicación, caducidad y reintento, cambio de pista mientras se prepara la anterior y crossfade con dos reproductores. La precarga de URL está en `ui/player/player_bar.py:1499`. MPRIS y el puente de sesión consumen el estado de `PlayerBar`, incluida la identidad de `fta.AudioState` en `ui/player/player_mpris.py:75` y `ui/player/player_media_session.py:201`. El prototipo mantiene su código intacto. Verificar play, pausa, seek, avance automático y cierre desde los controles del sistema antes de sustituir el backend.

**Android.** La versión fijada de `flutter_media_session` ya depende de `androidx.media3:media3-session:1.5.1`. Su `MediaLibraryService` publica la sesión con un `ForwardingPlayer` que reenvía órdenes a la aplicación. Una variante con ExoPlayer tendría que darle la reproducción al servicio, preparar la siguiente fuente y probar una sola sesión activa con pantalla bloqueada, archivos locales y streams. Este ensayo de escritorio no genera una APK ni valida esa variante. [Fuente del plugin 3.3.1](https://pub.dev/api/archives/flutter_media_session-3.3.1.tar.gz) · [Servicio de reproducción en Android](https://developer.android.com/media/media3/session/background-playback)

## Ensayo A/B en Android

1. Construir A con el motor y puente actuales. Si A falla en decodificación, foco o continuidad de cola, construir B con el candidato just_audio y sustituir el puente en esa variante. Usar el mismo commit base, equipo físico, versión de Android, modo de batería y red. Registrar hash del APK y versiones de dependencias.
2. Exponer cargar, reproducir, pausar, buscar posición, avanzar, retroceder, parar y liberar. Hacer que el motor devuelva identidad de pista, estado, posición y errores al reproductor. Para la cola local de B, preparar la pista siguiente en el servicio. Para streaming, persistir identificadores y posición. Pedir una URL nueva si expira y registrar estado de espera si el resolvedor no está disponible.
3. Reproducir 60 minutos de audio local y 60 minutos por red en cada variante, con pantalla bloqueada y al menos diez cambios de pista por ciclo. Incluir avance automático y comandos de auriculares. Repetir con pausa/reanudación, llamada, pérdida breve de foco, desconexión de auriculares, URL expirada y retorno a primer plano.
4. Registrar por ciclo cortes, transiciones duplicadas, latencia entre pistas, eventos entregados al reproductor y consumo. Usar `adb shell dumpsys activity services com.brimx.melomaniac.test` (sin `.test` en el canal estable) y filtrar localmente `adb shell dumpsys media_session` para confirmar un servicio `mediaPlayback` y una sesión. Parar y cerrar debe retirar la notificación. Evitar exportar títulos, URLs, tokens o datos de otras aplicaciones.
5. Si A cumple, conservar A. Si B corrige un fallo reproducible, exigir que repita los dos ciclos sin cortes atribuibles al segundo plano, mandos duplicados ni servicio residual. Verificar también formatos soportados, seek, cola, restauración tras cierre, arranque y tamaño del APK antes de sustituir el motor.

En la revisión de `flutter_media_session 3.3.1`, el manifiesto del proveedor declara `mediaPlayback|connectedDevice` por su funcionalidad de casting. Melomaniac configura el puente sin casting y sin solicitar que el servicio compita por foco con el reproductor. Activa directamente la sesión multimedia, cuyas notificaciones están exentas del permiso de notificaciones de Android. La verificación del tipo efectivo y el resultado A/B requieren un APK instalado. [Código de flutter_media_session 3.3.1](https://pub.dev/api/archives/flutter_media_session-3.3.1.tar.gz) · [Exención de notificaciones](https://developer.android.com/develop/ui/compose/notifications/notification-permission#media-sessions)

## Espectro en vivo y ecualizador

`engine/audio_spectrum.py:144` analiza archivos locales con FFmpeg. Esta ruta queda disponible en escritorio. En el APK sin FFmpeg, la prueba de un motor alternativo debe separar dos capacidades.

* **Ecualización**. Leer del motor las frecuencias centrales, intervalos y límites de ganancia de cada banda. Reconsultarlos cuando cambien la sesión o la salida. [Android Equalizer](https://developer.android.com/reference/android/media/audiofx/Equalizer) y [AndroidEqualizer de just_audio](https://pub.dev/documentation/just_audio/latest/just_audio/AndroidEqualizer-class.html) permiten evaluar este camino en Android.
* **Visualizador tipo CAVA**. Obtener PCM de la reproducción y calcular la FFT fuera del hilo de audio. Evaluar [TeeAudioProcessor de Media3](https://developer.android.com/reference/androidx/media3/exoplayer/audio/TeeAudioProcessor) como punto de lectura. Mandar a Flet únicamente niveles agregados, indicando si la medición se realiza antes o después del EQ. El valor del deslizador no mide la energía de la señal.

Ensayar tonos de 125 Hz, 1 kHz y 4 kHz a 48 kHz, seguidos de silencio. Probar un archivo y una URL. Exigir que el máximo espectral siga al tono, que el silencio decaiga y que una reducción de 6 dB en una banda se pueda verificar en la salida. Repetir con Bluetooth, cambio de pista y pausa. Si faltan PCM o efectos, declarar la capacidad ausente. Desactivar la FFT con la escena oculta y comprobar que la reproducción continúa. La integración de efectos y el cambio de motor quedan sujetos a estos resultados.
