# Contribuir a Melomaniac

Melomaniac es una app gratuita y de código abierto (Flet/Python) para transferir, organizar, descargar y escuchar playlists entre YouTube Music, Apple Music, Spotify y archivos locales. Este documento es la guía pública para contribuir —personas y agentes de IA sin contexto previo—. Léelo antes de tocar código.

## Reglas del proyecto (no negociables)

Estas tres reglas van primero; todo lo demás en esta guía es cómo trabajamos dentro de ellas.

- **Gratis es gratis. Sin monetización.** Nada de paywalls, suscripciones, claves de licencia, pruebas, muros de pago al iniciar sesión, anuncios o SDKs de publicidad, ni niveles «premium»/«pro». Solo se pueden enlazar donaciones opcionales si no desbloquean nada: donar nunca debe comprar una funcionalidad.
- **Mantén el crédito del autor.** Melomaniac está hecho por Brimx (© 2026 Brimx, ver `LICENSE`). Nunca elimines ni ocultes un crédito existente —en el README, en la pantalla Acerca de de la app, en la LICENSE o en las descripciones de releases—. Un fork o renombre debe mantener un crédito claro al proyecto original con enlace a https://github.com/Brimx/Melomaniac, repartido en los sitios que la gente mira de verdad (README, Acerca de, texto de la release). El trabajo de terceros conserva también sus propios créditos.
- **Explica en lenguaje llano y verifica antes de decir «listo».** Muchos cambios vienen de alguien que no sabe programar (persona o con ayuda de un agente). Di qué cambió, por qué y qué podría romperse, sin jerga sin una explicación corta. Mantén los cambios pequeños y limitados a lo pedido, corre las pruebas pertinentes antes de afirmar que algo funciona y busca antes de crear: no inventes APIs ni rutas de la nada, pero crear módulos nuevos está bien cuando la responsabilidad lo necesita de verdad, no por reflejo.

## Arranque rápido

```bash
uv venv                                # o: python -m venv .venv && source .venv/bin/activate
uv pip install -r requirements.txt     # fuente única de dependencias; nunca `uv pip sync`
python app.py                          # única forma de ejecutar la app
python -m unittest discover -s tests -t .   # suite completa (con .venv activo)
python -m compileall -q app.py core engine services ui scripts   # chequeo rápido
```

No hay linter ni typecheck configurados: la verificación es la suite `unittest` + revisión visual (la UI es Flet: Lista/Doble/Preview, diálogos y rail flotante se validan a mano en escritorio y móvil).

## Dónde va cada cosa (capas)

```
app.py -> AppState -> MusicApiService -> AuthManager -> PlaylistManagerUI
ui -> core / engine / services
core -> engine / services
services -> core / engine
engine -> core (solo models/config)
```

- `engine/` — dominio puro: **prohibido** importar `flet`, `ui/` o `services/`. Solo `core.models` y `core.config`.
- `services/` — no importan `ui/` ni flujos internos de `core/` (`transfer`, `library_*`).
- `core/` (datos: models/config/cache) — no importan `services/`.
- `ui/` — solo presenta y despacha: nada de escaneo síncrono de disco, red ni `page.update()` desde hilos worker; se usa `asyncio.to_thread`/`page.run_task` y se cruza al hilo UI con `call_soon_threadsafe`.
- Composición obligatoria al inicio: ver `app.py` (`AppState(service=None)` → `MusicApiService(state.cb)` → asignar `state.service` y cablear `auth_manager` en ambos sentidos). No crear `CircuitBreaker` duplicados.

El detalle completo de arquitectura y flujos vive en `README.md` y `ARCHITECTURE.md`.

## Estilo y fuentes únicas

- **Tokens:** todo color, medida, fuente y duración de animación vive en `ui/theme/tokens.py` y `ui/theme/fonts.py`. Nada de hex ni `ft.Animation(<número>)` sueltos: reutiliza el token o crea uno con justificación.
- **Controles:** usa los helpers existentes (`app_text`, `app_text_field`, `app_dialog`/`dialog_action`, `organize_dropdown`, `notify`, `_primary_btn`/`_ghost_btn`) en vez de crear controles ad-hoc.
- **Constantes de dominio:** `core/config.py` (concurrencia, lotes, umbrales) y `services/authentication.py` (rutas de configuración). No redefinas constantes localmente.
- **Animaciones uniformes por propósito:** hover 120 ms, entrada 200 ms, paneles 300 ms, skeleton 600 ms — siempre desde tokens.
- **Sin dependencias nuevas** salvo necesidad real, fijadas en `requirements.txt`. La extensión Rust de `native/` es **opcional** (si falta, se usa Mutagen): nunca la hagas requisito de arranque.
- **Secretos:** jamás commitees `.env`, cookies ni `config/` (ya está en `.gitignore`); nunca imprimas valores de credenciales. La sesión se lee primero del navegador del usuario; `config/` es fallback manual.

## Commits y versiones

- Commits locales granulares por tarea; a `origin/main` entra **un commit por bloque lógico**, con prefijo conventional (`fix`, `feat`, `style`, `refactor`, `docs`, `chore`, `ci`). Compacta con fixup/squash **antes** de publicar; una vez publicado, la historia no se reescribe.
- El mensaje describe el cambio, no el número de ítem. Sin trailers de agente (`Co-Authored-By`): los commits quedan solo a nombre del autor humano.
- Versionado por bloques: cada bloque del roadmap cierra con **una** versión; `CHANGELOG.md` lista todo lo de la versión. Las releases incluyen paquete fuente portátil + binarios standalone por SO (ver «Releases» en el README).

## Para agentes de IA

- Lee este documento y `README.md`/`ARCHITECTURE.md` antes de cambiar algo; si una regla de ahí choca con tu hábito, manda este documento.
- Cambios pequeños y acotados a lo pedido. No refactorices ni reformatees lo que no se te pidió.
- Explica en lenguaje llano qué cambiaste, por qué y qué podría romperse, sobre todo si la persona no programa.
- Verifica antes de decir «listo»: corre los tests dirigidos al cambio (y la suite completa si tocas algo compartido) y muéstralo. Si algo no pudiste comprobar (p. ej. falta un teléfono), dilo tal cual.
- Busca antes de crear: no inventes APIs ni rutas de la nada, pero crea módulos nuevos cuando tengan su lugar (una sola responsabilidad, sin duplicar un helper existente). Si no estás seguro de que algo existe, dilo.
- En la UI, diseña primero para móvil (390×844, objetivos táctiles): en PC sobra espacio, en móvil no.
