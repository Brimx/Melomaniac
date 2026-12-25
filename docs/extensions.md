# Audio Extensions (`manifest.json` v1)

Melomaniac admite extensiones **declarativas** opcionales para conectar fuentes de audio externas (por ejemplo, un servidor personal en red local o cualquier endpoint HTTP JSON compatible instalado por el usuario).

## Principios de diseño y seguridad

- **Cero ejecución de código:** las extensiones v1 son archivos JSON declarativos (sin `.py`, `.js`, `.so`, `.exe` ni scripts). Funcionan de forma idéntica en **Windows, Linux, macOS y Android**.
- **Instalación manual en `CONFIG_DIR/extensions/<id>/`:** Melomaniac no incluye endpoints de terceros ni descarga extensiones automáticamente.
- **URLs verificadas:** solo se permiten URLs `https://`, o `http://` únicamente en `localhost` / LAN privada (`127.0.0.1`, `192.168.x.x`, `10.x.x.x`, `*.local`).
- **Failover automático y protección anti-HTML:** una extensión puede declarar múltiples `endpoints` o un `endpoints_url` remoto (cacheado por TTL). Si una instancia devuelve `429`, `5xx`, error de red o una página HTML de verificación, entra en cooldown y el resolvedor pasa a la siguiente o degrada a YouTube sin interrumpir la reproducción.
- **Calidad honesta:** Melomaniac solo muestra el badge `LOSSLESS` cuando el stream entregado es realmente lossless.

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
