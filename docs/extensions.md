# Audio Extensions (`manifest.json` v1)

Melomaniac admite extensiones **declarativas** opcionales para conectar fuentes de audio externas (por ejemplo, un servidor personal en red local o cualquier endpoint HTTP JSON compatible instalado por el usuario).

## Principios de diseño y seguridad

- **Cero ejecución de código:** las extensiones v1 son archivos JSON declarativos (sin `.py`, `.js`, `.so`, `.exe` ni scripts). Funcionan de forma idéntica en **Windows, Linux, macOS y Android**.
- **Instalación manual en `CONFIG_DIR/extensions/<id>/`:** Melomaniac no incluye endpoints de terceros ni descarga extensiones automáticamente.
- **URLs verificadas:** solo se permiten URLs `https://`, o `http://` únicamente en `localhost` / LAN privada (`127.0.0.1`, `192.168.x.x`, `10.x.x.x`, `*.local`).
- **Failover automático y protección anti-HTML:** una extensión puede declarar múltiples `endpoints` o un `endpoints_url` remoto (cacheado por TTL). Si una instancia devuelve `429`, `5xx`, error de red o una página HTML de verificación, entra en cooldown y el resolvedor pasa a la siguiente o degrada a YouTube sin interrumpir la reproducción.
- **Calidad honesta:** Melomaniac solo muestra el badge `LOSSLESS` cuando el stream entregado es realmente lossless.

## Reglas de reproducción y descarga

- **`default_lossless` y `lossless_path`:** `mp3`, `aac`, `ogg`, `opus`, `vorbis` y demás formatos con pérdida nunca se marcan lossless, diga lo que diga el manifiesto o la respuesta. `m4a`/`mp4` exige códec `alac`/`flac` o que la respuesta lo declare con `lossless_path`; `default_lossless` no basta.
- **Cabeceras (`headers`, `headers_path`):** se envían al verificar, descargar y reproducir con el motor libmpv (escritorio), solo para la URL que las pidió; no se guardan en la sesión. Android y `flet-audio` no pueden enviarlas al reproducir: ahí el resultado se usa solo si la URL responde sin ellas y, si no, se pasa a YouTube.
- **Verificación de la URL:** si `HEAD` falla (salvo `429` o página HTML), se prueba un `GET` con `Range: bytes=0-63`.
- **Descargas:** antes de guardar se comprueba que el archivo sea del contenedor anunciado y que dure lo que la pista, con un margen del mayor entre 5 s, 5 % y la tolerancia del matching (`duration_tolerance_s`; 15 s con ISRC exacto). Si no, se descarta y se usa YouTube.
- **Límites de seguridad:** cada respuesta JSON admite hasta 4 MiB; las redirecciones a `http://` público se cortan; un servidor de internet no puede entregar enlaces a `localhost` ni a la red local; el audio con `encrypted: true` se descarta.
- **Addons:** se aceptan enlaces en el propio resultado (`streamURL`), los ajustes que declare (`settings`), sus nombres de calidad y `allowDownloads: 0`.
- **Fallo al reproducir:** si el stream de una extensión no arranca, se reproduce desde YouTube y esa extensión no se vuelve a ofrecer para esa pista durante 10 minutos.

## Variables de plantilla disponibles

Pueden usarse en `path`, `query` y `body` de cada paso:

- `{isrc}` — código ISRC normalizado de 12 caracteres (cuando la pista lo tiene).
- `{artist}` — artista de la pista.
- `{title}` — título de la pista.
- `{query}` — `"{artist} {title}"`.
- `{id}` — identificador resuelto por `match_isrc` o `match_query`.
- `{quality}` — calidad mapeada según `quality_map` (`high`, `lossless`, `hires`).
- `{duration_s}` / `{duration_ms}` — duración de la pista.

## Ejemplo neutral (servidor local / self-hosted)

```json
{
  "schema_version": 1,
  "id": "home-lossless-server",
  "name": "Home Lossless Server",
  "version": "1.0.0",
  "description": "Conector HTTP declarativo para una biblioteca FLAC personal en LAN.",
  "capabilities": ["stream", "download"],
  "qualities": ["high", "lossless", "hires"],
  "priority": 10,
  "endpoints": [
    "http://192.168.1.50:8080",
    "https://music.example.home"
  ],
  "quality_map": {
    "high": "HIGH",
    "lossless": "LOSSLESS",
    "hires": "HI_RES"
  },
  "match_isrc": {
    "path": "/api/v1/search",
    "query": { "isrc": "{isrc}" },
    "items_path": "data.items",
    "id_path": "id",
    "title_path": "title",
    "artist_path": "artist.name",
    "duration_path": "duration",
    "duration_unit": "s",
    "isrc_path": "isrc",
    "explicit_path": "explicit"
  },
  "match_query": {
    "path": "/api/v1/search",
    "query": { "q": "{query}" },
    "items_path": "data.items",
    "id_path": "id",
    "title_path": "title",
    "artist_path": "artist.name",
    "duration_path": "duration",
    "duration_unit": "s",
    "isrc_path": "isrc",
    "explicit_path": "explicit"
  },
  "resolve": {
    "path": "/api/v1/tracks/{id}/stream",
    "query": { "quality": "{quality}" },
    "url_path": "data.url",
    "headers_path": "data.headers",
    "container_path": "data.format",
    "codec_path": "data.codec",
    "bitrate_path": "data.bitrate_kbps",
    "sample_rate_path": "data.sample_rate",
    "bit_depth_path": "data.bit_depth",
    "lossless_path": "data.lossless",
    "default_container": "flac",
    "default_lossless": true
  }
}
```

## Respuestas codificadas en Base64 (`url_encoding: "base64_json"`)

Si el endpoint `resolve` devuelve un campo JSON codificado en Base64 (por ejemplo `{"urls": ["https://.../track.flac"]}`), añade `url_encoding` e `inner_url_path` dentro de `resolve`:

```json
"resolve": {
  "path": "/api/track",
  "query": { "id": "{id}", "quality": "{quality}" },
  "url_path": "data.manifest",
  "url_encoding": "base64_json",
  "inner_url_path": "urls[0]",
  "default_container": "flac",
  "default_lossless": true
}
```

## Protocolo estándar OpenSubsonic (Navidrome, Gonic, Jellyfin-Subsonic)

Para conectar cualquier servidor o bridge compatible con OpenSubsonic en FLAC original (`format=raw`), basta declarar `"protocol": "opensubsonic"`. El usuario configura URL, usuario y contraseña/token localmente desde el botón **Configurar** (guardado solo en `credentials.json`):

```json
{
  "schema_version": 1,
  "protocol": "opensubsonic",
  "id": "navidrome-lan",
  "name": "Navidrome (OpenSubsonic)",
  "version": "1.0.0",
  "capabilities": ["stream", "download"],
  "qualities": ["high", "lossless", "hires"],
  "endpoints": ["http://192.168.1.50:4533"]
}
```

## Addons HTTP externos pegando la dirección (formato compatible con BitChord)

Además del esquema nativo `schema_version: 1`, Melomaniac acepta directamente **addons HTTP de música** que expongan `/manifest.json` (`resources: ["search", "stream"]`), `/search?q=...` y `/stream/{id}` (por ejemplo, `bitchord-selfhosted-addon` u otros addons que sigan ese mismo protocolo HTTP):

- Puedes pegar directamente la dirección base del addon (p. ej. `https://musica.ejemplo.com/plex-1/<secret>`); Melomaniac consulta `/manifest.json` automáticamente.
- **Límite explícito:** si el addon declara `"bitchordAuth": true` (exige firma criptográfica exclusiva de la app oficial de BitChord), Melomaniac lo detecta e informa al usuario al instalar.

## Repositorios de extensiones (`index.json`)

Cualquier proyecto externo puede publicar un índice `index.json` para instalar varias extensiones en 1 clic desde **Config → Reproducción → Extensiones → Repositorios**:

```json
{
  "schema_version": 1,
  "name": "Mi Repositorio Lossless",
  "extensions": [
    {
      "id": "navidrome-lan",
      "name": "Navidrome (OpenSubsonic)",
      "version": "1.0.0",
      "qualities": ["high", "lossless"],
      "capabilities": ["stream", "download"],
      "manifest_url": "https://ejemplo.org/repo/navidrome/manifest.json"
    }
  ]
}
```

