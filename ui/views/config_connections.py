"""ui/views/config_connections.py — Conexiones: sondeo, verificación y cierre de sesión."""

from __future__ import annotations

import asyncio
from typing import Any, Callable

import flet as ft

from core.config import PLATFORM_ORDER
from core.i18n import t
from services import browser_session, desktop_integration, settings_store
from services.authentication import (
    PreFlightResult,
    preflight_result,
    read_browser_json,
    read_env_values,
    read_spotify_cookies,
)
from ui.components.widgets import (
    app_dialog,
    app_text,
    close_dialog,
    dialog_action,
    notify,
    safe_update,
    show_dialog,
)
from ui.theme.tokens import TEXT_MUTED
from ui.views.config_sections import cfg_badge


class _StandaloneAuthAdapter:
    """Adaptador mínimo cuando ConfigView abre ConfigWizard sin AuthManager inyectado."""

    def __init__(self, get_service: Callable[[], Any]) -> None:
        self._get_service = get_service
        self.state = None

    @property
    def service(self):
        return self._get_service()

    def state_log_fn(self, _msg: str) -> None:
        pass

    async def check_sessions(self, platforms: list[str]) -> list[PreFlightResult]:
        svc = self._get_service()
        out: list[PreFlightResult] = []
        for plat in platforms:
            out.append(await _probe_platform_session(svc, plat))
        return out

    def ingest_preflight_results(self, _results: list[PreFlightResult]) -> None:
        pass


async def _probe_platform_session(service: Any, platform: str) -> PreFlightResult:
    """Ejecuta init_* de una plataforma sobre ``MusicApiService`` y devuelve ``PreFlightResult``."""
    if service is None:
        return preflight_result(platform, False, t("config.connections.probe.no_service"))
    try:
        if platform == "YouTube Music":
            ok = await service.init_youtube()
            return preflight_result(platform, ok, service.youtube_auth_error, service.youtube_session_source)
        if platform == "Apple Music":
            ok = await service.init_apple()
            return preflight_result(platform, ok, service.apple_auth_error, service.apple_session_source)
        if platform == "Spotify":
            ok = await service.init_spotify()
            return preflight_result(platform, ok, service.spotify_auth_error, service.spotify_session_source)
    except Exception as exc:  # noqa: BLE001
        return preflight_result(platform, False, str(exc))
    return preflight_result(platform, False, t("config.connections.probe.unsupported_platform"))


def _schedule_probe(view) -> None:
    if view._active_section not in {"conexiones", "reproduccion", "descargas", "biblioteca", "datos", "acerca"}:
        return
    view._refresh_gen += 1
    gen = view._refresh_gen
    try:
        view._page_ref.run_task(view._refresh_async, gen, view._active_section)
    except Exception:
        try:
            asyncio.get_running_loop().create_task(view._refresh_async(gen, view._active_section))
        except Exception:
            pass


async def _refresh_async(view, gen: int, section: str) -> None:
    if section == "conexiones":
        profiles, unsupported, overrides = await asyncio.to_thread(view._probe_connections)
        if gen != view._refresh_gen or not view._is_mounted() or view._active_section != "conexiones":
            return
        view._browser_profiles = profiles
        view._unsupported_browsers = unsupported
        view._ingest_connection_probe(profiles, overrides)
        view._refresh_connections_ui()
    elif section in {"reproduccion", "descargas"}:
        from services.audio_extensions import list_installed_extensions
        from ui.views.config_extensions import has_loaded_lossless_extension, render_extensions_list

        prev_lossless = has_loaded_lossless_extension(view)
        exts = await asyncio.to_thread(list_installed_extensions)
        if gen != view._refresh_gen or not view._is_mounted() or view._active_section != section:
            return
        view._installed_extensions = exts
        now_lossless = has_loaded_lossless_extension(view)
        if prev_lossless != now_lossless:
            view._rebuild_active_section()
        elif section == "reproduccion":
            render_extensions_list(view)
    elif section == "biblioteca":
        cache_text, counts = await asyncio.to_thread(view._probe_library)
        if gen != view._refresh_gen or not view._is_mounted() or view._active_section != "biblioteca":
            return
        view._last_cache_text = cache_text
        view._folder_counts = counts
        if view._cache_text is not None:
            view._cache_text.value = cache_text
        view._render_local_folders_list()
    elif section == "datos":
        stats = await asyncio.to_thread(view._probe_data_stats)
        if gen != view._refresh_gen or not view._is_mounted() or view._active_section != "datos":
            return
        view._data_stats = stats
        if view._search_cache_text is not None:
            view._search_cache_text.value = stats["search_cache"]
        if view._releases_cache_text is not None:
            view._releases_cache_text.value = stats.get("releases_cache", "")
        if view._local_index_text is not None:
            view._local_index_text.value = stats["local_index"]
        if view._history_text is not None:
            view._history_text.value = stats["history"]
    elif section == "acerca":
        from engine.download_paths import check_external_dependencies

        env, st, deps = await asyncio.to_thread(
            lambda: (
                desktop_integration.get_runtime_environment(),
                desktop_integration.get_shortcut_status(),
                check_external_dependencies(),
            )
        )
        if gen != view._refresh_gen or not view._is_mounted() or view._active_section != "acerca":
            return
        view._apply_shortcut_ui(env, st)
        view._apply_deps_ui(deps)
    safe_update(view)


def _probe_connections(view) -> tuple[list[Any], list[str], dict[str, bool]]:
    profiles = browser_session.detect()
    unsupported = browser_session.unsupported_browsers()
    bj = read_browser_json()
    env = read_env_values()
    sc = read_spotify_cookies()
    sp_c = sc.get("cookies", {}) if isinstance(sc, dict) else {}
    overrides = {
        "YouTube Music": bool(str(bj.get("Cookie", "") or "").strip() or str(bj.get("Authorization", "") or "").strip()),
        "Apple Music": bool(env.get("APPLE_MUSIC_USER_TOKEN", "").strip()),
        "Spotify": bool(isinstance(sp_c, dict) and sp_c.get("sp_dc") and sp_c.get("sp_key")),
    }
    return profiles, unsupported, overrides


def _ingest_connection_probe(view, profiles: list[Any], overrides: dict[str, bool]) -> None:
    last_results = {
        r.platform: r
        for r in (getattr(view._auth_manager, "_last_results", None) or [])
    }
    prof_label = profiles[0].label if profiles else ""
    for plat in PLATFORM_ORDER:
        res = last_results.get(plat)
        eff_pref = settings_store.get_effective_preferred_browser(plat)
        if res is not None:
            view._provider_status[plat] = {
                "kind": "ok" if res.ok else ("warn" if not res.expired else "err"),
                "label": t("config.connections.status.valid") if res.ok else t("config.connections.status.check"),
                "meta": t("config.connections.meta.source", source=res.source) if (res.ok and res.source) else (res.error[:90] or t("config.connections.status.unverified")),
            }
        elif overrides.get(plat):
            view._provider_status[plat] = {
                "kind": "ok",
                "label": t("config.connections.status.override"),
                "meta": t("config.connections.meta.override"),
            }
        elif eff_pref:
            view._provider_status[plat] = {
                "kind": "warn",
                "label": t("config.connections.status.preferred"),
                "meta": t("config.connections.meta.preferred", browser=eff_pref),
            }
        elif prof_label:
            view._provider_status[plat] = {
                "kind": "warn",
                "label": t("config.connections.status.browser"),
                "meta": t("config.connections.meta.browser_profile", profile=prof_label),
            }
        else:
            view._provider_status[plat] = {
                "kind": "muted",
                "label": t("config.connections.status.no_session"),
                "meta": t("config.connections.meta.no_session"),
            }


def _probe_library(view) -> tuple[str, dict[str, int]]:
    from services.local_index import SYNC_SCAN_LIMIT, quick_count

    counts: dict[str, int] = {}
    for folder in settings_store.get_local_folders():
        try:
            counts[folder] = quick_count(folder, limit=SYNC_SCAN_LIMIT)
        except Exception:
            counts[folder] = 0
    return view._cache_size_text(), counts


def _browser_dropdown_options(view) -> list[tuple[str, str]]:
    opts = [("__auto__", t("config.connections.browser.auto"))]
    seen = {"__auto__"}
    for prof in view._browser_profiles:
        if prof.label not in seen:
            seen.add(prof.label)
            opts.append((prof.label, prof.label))
    saved = settings_store.get_preferred_browser()
    if saved and saved not in seen:
        opts.append((saved, t("config.connections.browser.saved", browser=saved)))
    return opts


def _browser_note_value(view) -> str:
    parts: list[str] = []
    if view._unsupported_browsers:
        parts.append(
            t(
                "config.connections.browser.unsupported",
                browsers=", ".join(view._unsupported_browsers[:3]),
            )
        )
    diag = browser_session.browser_diagnostic_note(settings_store.get_preferred_browser() or None)
    if diag:
        parts.append(diag)
    return " · ".join(parts)


def _apply_provider_status_ui(view, platform: str) -> None:
    refs = view._provider_ui.get(platform)
    if not refs:
        return
    st = view._provider_status.get(platform) or {
        "kind": "muted",
        "label": t("config.connections.status.unchecked"),
        "meta": "",
    }
    refs["badge"].content = cfg_badge(st["label"], st["kind"])
    refs["meta"].value = st["meta"]


def _refresh_connections_ui(view) -> None:
    for plat in PLATFORM_ORDER:
        view._apply_provider_status_ui(plat)
    if view._browser_dd is not None:
        view._browser_dd.options = [ft.dropdown.Option(key=k, text=t) for k, t in view._browser_dropdown_options()]
        view._browser_dd.value = settings_store.get_preferred_browser() or "__auto__"
    if view._browser_note is not None:
        note = view._browser_note_value()
        view._browser_note.value = note
        view._browser_note.visible = bool(note)


def _resolve_service(view):
    if view._auth_manager is not None and getattr(view._auth_manager, "service", None) is not None:
        return view._auth_manager.service
    return view._service


def _on_verify_platform(view, platform: str) -> None:
    try:
        view._page_ref.run_task(view._verify_platform_async, platform)
    except Exception:
        asyncio.create_task(view._verify_platform_async(platform))


async def _verify_platform_async(view, platform: str) -> None:
    from services.authentication import AuthFailureCode

    refs = view._provider_ui.get(platform)
    if refs:
        refs["spinner"].visible = True
        refs["verify_btn"].disabled = True
        safe_update(view)
    was_signed_out = settings_store.is_platform_signed_out(platform)
    try:
        settings_store.set_platform_signed_out(platform, False)
        browser_session.clear_cache()
        if view._auth_manager is not None:
            results = await view._auth_manager.check_sessions([platform])
            view._auth_manager.ingest_preflight_results(results)
        else:
            svc = view._resolve_service()
            if svc is None:
                if was_signed_out:
                    settings_store.set_platform_signed_out(platform, True)
                view._provider_status[platform] = {
                    "kind": "warn",
                    "label": t("config.connections.status.no_service"),
                    "meta": t("config.connections.meta.no_service"),
                }
                view._apply_provider_status_ui(platform)
                notify(view._page_ref, t("config.connections.notify.no_service", platform=platform), kind="error")
                return
            results = [await _probe_platform_session(svc, platform)]
        for res in results:
            if res.platform != platform:
                continue
            if not res.ok:
                if was_signed_out:
                    settings_store.set_platform_signed_out(platform, True)
                if res.code == AuthFailureCode.NO_CREDENTIALS:
                    lib_state = getattr(view, "_library_state", None)
                    if lib_state is not None and callable(getattr(lib_state, "clear_platform_snapshot", None)):
                        try:
                            lib_state.clear_platform_snapshot(platform)
                        except Exception:
                            pass
            view._provider_status[platform] = {
                "kind": "ok" if res.ok else ("err" if res.expired else "warn"),
                "label": t("config.connections.status.valid") if res.ok else t("config.connections.status.check"),
                "meta": (
                    t("config.connections.meta.active_source", source=res.source) if (res.ok and res.source)
                    else (res.error[:100] or t("config.connections.meta.unconfirmed"))
                ),
            }
            view._apply_provider_status_ui(platform)
            notify(
                view._page_ref,
                t("config.connections.notify.valid", platform=platform)
                if res.ok
                else t("config.connections.notify.error", platform=platform, error=res.error[:120] or t("config.connections.notify.check_fallback")),
                kind="info" if res.ok else "error",
            )
    finally:
        if refs:
            refs["spinner"].visible = False
            refs["verify_btn"].disabled = False
        safe_update(view)


def _on_sign_out_platform(view, platform: str) -> None:
    def _launch_sign_out(*, clear_cache: bool) -> None:
        try:
            view._page_ref.run_task(view._sign_out_platform_async, platform, clear_cache=clear_cache)
        except Exception:
            asyncio.create_task(view._sign_out_platform_async(platform, clear_cache=clear_cache))

    dlg_ref: list[ft.AlertDialog] = []

    def _close(_e=None) -> None:
        if dlg_ref:
            close_dialog(view._page_ref, dlg_ref[0])

    def _on_only(_e=None) -> None:
        _close()
        _launch_sign_out(clear_cache=False)

    def _on_clear(_e=None) -> None:
        _close()
        _launch_sign_out(clear_cache=True)

    dlg = app_dialog(
        title=t("config.connections.sign_out.title", platform=platform),
        content=app_text(
            t("config.connections.sign_out.body", platform=platform),
            size=12,
            color=TEXT_MUTED,
        ),
        actions=[
            dialog_action(t("config.connections.sign_out.cancel"), _close, kind="muted"),
            dialog_action(t("config.connections.sign_out.clear_cache"), _on_clear, kind="danger"),
            dialog_action(t("config.connections.sign_out.only"), _on_only, kind="primary"),
        ],
        page=view._page_ref,
    )
    dlg_ref.append(dlg)
    show_dialog(view._page_ref, dlg)


async def _sign_out_platform_async(view, platform: str, *, clear_cache: bool = False) -> None:
    from collections.abc import Mapping
    from services.authentication import clear_platform_credentials

    def _clear() -> None:
        clear_platform_credentials(platform)
        settings_store.set_platform_signed_out(platform, True)
        browser_session.clear_cache()

    await asyncio.to_thread(_clear)
    svc = view._resolve_service()
    clients = getattr(svc, "_clients", None) if svc is not None else None
    if svc is not None and callable(getattr(svc, "sign_out", None)):
        svc.sign_out(platform)
    elif isinstance(clients, Mapping) and platform in clients and clients[platform] is not None:
        cl = clients[platform]
        if callable(getattr(cl, "cleanup", None)):
            cl.cleanup()
    if clear_cache:
        lib_state = getattr(view, "_library_state", None)
        if lib_state is not None and callable(getattr(lib_state, "clear_platform_snapshot", None)):
            try:
                lib_state.clear_platform_snapshot(platform)
            except Exception:
                pass
    if view._auth_manager is not None:
        st = getattr(view._auth_manager, "state", None)
        if st is not None and hasattr(st, "auth_session_ok"):
            st.auth_session_ok[platform] = False
        if st is not None and hasattr(st, "auth_session_hint"):
            st.auth_session_hint[platform] = ""
        if st is not None and callable(getattr(st, "notify", None)):
            try:
                st.notify()
            except Exception:
                pass
    view._provider_status[platform] = {
        "kind": "muted",
        "label": t("config.connections.status.unchecked"),
        "meta": t("manage.sidebar.signed_out_one", platform=platform),
    }
    view._apply_provider_status_ui(platform)
    safe_update(view)
    notify(view._page_ref, t("manage.sidebar.signed_out_one", platform=platform), kind="info")


def _on_open_platform_wizard(view, platform: str | None) -> None:
    if view._on_open_wizard is not None:
        view._on_open_wizard(platform)
        return
    if view._auth_manager is not None:
        view._auth_manager.open_wizard(platform)
        return
    if view._resolve_service() is None:
        notify(view._page_ref, t("config.connections.notify.wizard_no_service"), kind="error")
        return
    from ui.setup.config_wizard import ConfigWizard

    def _on_standalone_saved() -> None:
        view._schedule_probe()
        view._changed()

    adapter = _StandaloneAuthAdapter(view._resolve_service)
    wiz = ConfigWizard(view._page_ref, adapter, on_saved=_on_standalone_saved)  # type: ignore[arg-type]
    wiz.open(initial_platform=platform)


def _on_preferred_browser_change(view, e=None) -> None:
    val = str(getattr(e.control, "value", "") or "")
    pref = "" if val == "__auto__" else val
    settings_store.set_preferred_browser(pref)
    svc = view._resolve_service()
    if svc is not None:
        for attr in ("youtube_preferred_source", "apple_preferred_source", "spotify_preferred_source"):
            if hasattr(svc, attr):
                setattr(svc, attr, None)
    browser_session.clear_cache()
    view._schedule_probe()
    view._changed()
