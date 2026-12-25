"""Composición común de ejecuciones al abrir, bajo demanda y por temporizador."""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import sys
import time
from pathlib import Path

from core.jobs import JobJournal
from core.playlist_sync import PlaylistRef, PlaylistSync, SyncResult, SyncStatus
from core.sync_store import SyncStore
from services.sync_identity import AccountVerifier


EXIT = {
    SyncStatus.COMPLETE: 0, SyncStatus.REVIEW: 10, SyncStatus.DEFERRED: 20,
    SyncStatus.PERMISSION: 30, SyncStatus.ERROR: 40,
}


def make_runner(api, journal: JobJournal) -> PlaylistSync:
    from core.sync_adapters import LocalDownloadSyncAdapter, MusicSyncAdapter
    from engine.local_manifests import get_local_manifests_dir

    store = SyncStore(journal)
    music = MusicSyncAdapter(api, AccountVerifier(api).account_for)
    downloads = LocalDownloadSyncAdapter(store, music, get_local_manifests_dir())
    return PlaylistSync(store, music, remote=music, downloads=downloads)


async def run_scheduled(runner: PlaylistSync, api, *, dry_run=False, initialize=False,
                        while_open=False, force=False):
    """Solo el proceso sin interfaz inicia sus propias sesiones, una vez por plataforma."""
    due = await runner.scheduled_links(while_open=while_open, force=force)
    if not due:
        return []
    if initialize:
        platforms = {ref.platform for link in due for ref in (link.source, link.target)
                     if isinstance(ref, PlaylistRef)}
        for platform in sorted(platforms):
            method = {"YouTube Music": "init_youtube", "Spotify": "init_spotify",
                      "Apple Music": "init_apple"}.get(platform)
            if method:
                try:
                    await getattr(api, method)()
                except Exception:
                    # Cada vínculo comprueba su cuenta. Un proveedor caído no detiene a los demás.
                    continue
    return await runner.run_due(dry_run=dry_run, while_open=while_open, force=force)


async def watch_schedule(runner: PlaylistSync, api, *, on_error=None, on_run=None):
    """Espera cambios locales o vencimientos, sin sondeo de red en reposo."""
    wake = runner.schedule_changed
    startup = True
    while True:
        wake.clear()
        delay = None
        try:
            if startup:
                startup = False
                results = await run_scheduled(runner, api)
            else:
                results = await runner.run_due(while_open=True)
            if results and on_run:
                on_run(results)
            links = await asyncio.to_thread(runner.store.links)
            due = [link.next_due for link in links if link.enabled and link.while_open]
            if due:
                # Evitar un bucle rápido si otra instancia mantiene el bloqueo.
                delay = max(30, min(due) - time.time())
        except Exception as exc:
            if on_error:
                on_error(type(exc).__name__)
            delay = 300
        try:
            await asyncio.wait_for(wake.wait(), timeout=delay)
        except asyncio.TimeoutError:
            pass


async def sync_once(config_dir: Path, *, dry_run=False, while_open=False, force=False) -> list[SyncResult]:
    from core.state import AppState
    from services.api_service import MusicApiService

    journal = JobJournal(config_dir / "jobs.sqlite3")
    if not journal.path.exists():
        return []
    state = AppState(service=None, job_journal=journal)
    try:
        state.service = MusicApiService(state.cb)
        runner = make_runner(state.service, journal)
        return await run_scheduled(runner, state.service, dry_run=dry_run, initialize=True,
                                   while_open=while_open, force=force)
    finally:
        for breaker in state.cb.values():
            breaker.cancel()
        if state.service is not None:
            await asyncio.to_thread(state.service.cleanup_sessions)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Ejecutar sincronizaciones vencidas una sola vez.")
    parser.add_argument("--sync-once", action="store_true", required=True)
    parser.add_argument("--dry-run", action="store_true", help="Simular sin publicar cambios")
    parser.add_argument("--while-open", action="store_true", help="Ejecutar solo vínculos periódicos")
    parser.add_argument("--force", action="store_true", help="Ejecutar vínculos periódicos sin esperar su vencimiento")
    args = parser.parse_args(argv)
    if args.force and not args.while_open:
        parser.error("--force requiere --while-open")
    # Algunos clientes imprimen diagnósticos por stdout durante el inicio de sesión.
    try:
        with open(os.devnull, "w") as null, contextlib.redirect_stdout(null), contextlib.redirect_stderr(null):
            from services.authentication import CONFIG_DIR, load_runtime_env
            from services.ffmpeg_installer import register_managed_bin_dir

            load_runtime_env()
            register_managed_bin_dir()
            runs = asyncio.run(sync_once(CONFIG_DIR, dry_run=args.dry_run,
                                         while_open=args.while_open, force=args.force))
        summary = [{
            "status": r.status.value, "counts": r.counts, "link_id": r.link_id, "name": r.name,
            "remote": r.remote, "changes": r.changes or {}, "alert": r.alert,
            **({"downloaded": r.downloaded} if r.downloaded else {}),
        } for r in runs]
        code = max((EXIT[r.status] for r in runs), default=0)
    except Exception:
        code, summary = 40, [{"status": "error", "counts": {}}]
    if sys.stdout is not None:
        print(json.dumps({"dry_run": args.dry_run, "runs": summary}, sort_keys=True))
    return code
