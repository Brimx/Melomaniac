# Contributing to Melomaniac

Melomaniac is a free, open-source app (Flet/Python) for transferring, organizing, downloading and listening to playlists across YouTube Music, Apple Music, Spotify and local files. This document is the public guide for contributing — people and AI agents without prior context. Read it before touching code.

## Project rules (non-negotiable)

These three rules come first; everything else in this guide is how we work within them.

- **Free means free. No monetization.** No paywalls, subscriptions, license keys, trials, login walls for money, ads or ad SDKs, or "premium"/"pro" tiers. Optional donations may be linked only if they unlock nothing — donating must never buy a feature.
- **Keep the author's credit.** Melomaniac is made by Brimx (© 2026 Brimx, see `LICENSE`). Never remove or hide an existing credit — in the README, the in-app About screen, the LICENSE, or release descriptions. A fork or rename must keep a clear credit to the original project with a link to https://github.com/Brimx/Melomaniac, spread across the places people actually look (README, About, release text). Other people's work keeps its own credits too.
- **Explain plainly, verify before claiming done.** Many changes come from someone who cannot read code (human or agent-assisted). Say what changed, why, and what could break — no jargon without a short explanation. Keep changes small and scoped to what was asked, run the relevant tests before saying something works, and search before you create: do not invent APIs or paths out of thin air, but creating new modules is fine when the responsibility genuinely needs one — not as a reflex.

## Quick start

```bash
uv venv                                # or: python -m venv .venv && source .venv/bin/activate
uv pip install -r requirements.txt     # single source of dependencies; never `uv pip sync`
python app.py                          # the only way to run the app
python -m unittest discover -s tests -t .   # full suite (with .venv active)
python -m compileall -q app.py core engine services ui scripts   # quick check
```

There is no linter or typecheck configured: verification is the `unittest` suite plus visual review (the UI is Flet: List/Double/Preview modes, dialogs and the floating rail are checked by hand on desktop and mobile).

## Where everything goes (layers)

```
app.py -> AppState -> MusicApiService -> AuthManager -> PlaylistManagerUI
ui -> core / engine / services
core -> engine / services
services -> core / engine
engine -> core (models/config only)
```

- `engine/` — pure domain: **never** import `flet`, `ui/` or `services/`. Only `core.models` and `core.config`.
- `services/` — must not import `ui/` or internal `core/` flows (`transfer`, `library_*`).
- `core/` (data: models/config/cache) — must not import `services/`.
- `ui/` — presentation and dispatch only: no synchronous disk scans, network calls or `page.update()` from worker threads; use `asyncio.to_thread`/`page.run_task` and cross to the UI thread with `call_soon_threadsafe`.
- Mandatory startup wiring: see `app.py` (`AppState(service=None)` → `MusicApiService(state.cb)` → assign `state.service` and wire `auth_manager` both ways). Do not create duplicate `CircuitBreaker`s.

Full architecture and flow details live in `README.md` and `ARCHITECTURE.md`.

## Style and single sources of truth

- **Tokens:** every color, measure, font and animation duration lives in `ui/theme/tokens.py` and `ui/theme/fonts.py`. No loose hex values or `ft.Animation(<number>)`: reuse the token or add one with justification.
- **Controls:** use the existing helpers (`app_text`, `app_text_field`, `app_dialog`/`dialog_action`, `organize_dropdown`, `notify`, `_primary_btn`/`_ghost_btn`) instead of ad-hoc controls.
- **Domain constants:** `core/config.py` (concurrency, batches, thresholds) and `services/authentication.py` (config paths). Do not redefine constants locally.
- **Uniform animation by purpose:** hover 120 ms, enter 200 ms, panels 300 ms, skeleton 600 ms — always from tokens.
- **No new dependencies** unless truly needed, pinned in `requirements.txt`. The Rust extension in `native/` is **optional** (Mutagen is used when it is missing): never make it a startup requirement.
- **Secrets:** never commit `.env`, cookies or `config/` (already gitignored); never print credential values. The session is read from the user's browser first; `config/` is a manual fallback.

## Commits and versions

- Granular local commits per task; `origin/main` gets **one commit per logical block**, with a conventional prefix (`fix`, `feat`, `style`, `refactor`, `docs`, `chore`, `ci`). Squash with fixup/squash **before** publishing; once published, history is not rewritten.
- The message describes the change, not the item number. No agent trailers (`Co-Authored-By`): commits carry only the human author's identity.
- Versioning by blocks: each roadmap block closes with **one** release; `CHANGELOG.md` lists everything in the version. Releases include the portable source bundle plus standalone binaries per OS (see "Releases" in the README).

## For AI agents

- Read this document and `README.md`/`ARCHITECTURE.md` before changing anything; if a rule there clashes with your habits, this document wins.
- Small changes, scoped to what was asked. Do not refactor or reformat what nobody asked about.
- Explain in plain words what you changed, why, and what could break — especially if the person does not code.
- Verify before saying "done": run the tests targeted at your change (and the full suite if you touched something shared) and show it. If something could not be checked (e.g. no phone available), say so plainly.
- Search before you create: do not invent APIs or paths out of thin air, but do create new modules when they earn their place (one responsibility, no duplicate of an existing helper). If unsure something exists, say so.
- In the UI, design for mobile first (390×844, touch targets): desktop has space to spare, mobile does not.
