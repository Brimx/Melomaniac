"""Alta de una sincronización a partir de las listas de la Biblioteca."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from uuid import uuid4

import flet as ft

from core.config import ANDROID_AUDIO_FORMAT, AUDIO_FORMATS, PLATFORM_ORDER
from core.i18n import t, tn
from core.jobs import opaque_id
from core.platform import is_android
from core.playlist_sync import SYNC_INTERVALS, DownloadTarget, PlaylistRef, SyncBlocked, SyncLink, SyncStatus
from engine.download_paths import resolve_download_dir
from engine.local_manifests import get_local_manifests_dir, remove_local_manifest, save_local_manifest
from services import settings_store
from ui.components.widgets import (
    _ghost_btn, app_dialog, app_text, app_text_field, close_dialog, dialog_action, notify,
    organize_dropdown, platform_select, safe_update, set_button_text, show_dialog,
)
from ui.mobile import is_compact
from ui.shell.sidebar import platform_icon
from ui.theme.icons import PIcons, app_icon
from ui.theme.tokens import (
    BORDER_MUTED, ERROR_COL, FS_META, FS_ROW, FS_SM, MOBILE_TOUCH_TARGET, SPACE_0,
    SPACE_2, SPACE_3, TEXT_MUTED, TEXT_PRIMARY,
)


async def _verified_ref(runner, summary) -> PlaylistRef:
    account = await runner.source.account_for(summary.platform)
    if not account or (summary.account_ref and summary.account_ref != account):
        raise SyncBlocked(SyncStatus.PERMISSION, "account_changed_or_unverified")
    return PlaylistRef(summary.platform, summary.id, account)


def schedule_picker(value):
    return organize_dropdown(
        [(key, t(f"sync.schedule.{key}")) for key in ("startup", *SYNC_INTERVALS)],
        value, t("sync.schedule.label"), width=None,
    )


async def _register(runner, source, destination, include_existing, *, new_name=None, schedule="startup",
                    baseline=None, mirror_deletions=False, library=None):
    verified_source, observed = baseline if baseline is not None else (await _verified_ref(runner, source), None)
    target = destination if isinstance(destination, DownloadTarget) else await _verified_ref(runner, destination)
    link = SyncLink(verified_source, target, include_existing=include_existing,
                    interval_seconds=SYNC_INTERVALS["hour" if schedule == "startup" else schedule],
                    while_open=schedule != "startup",
                    mirror_deletions=bool(mirror_deletions) if isinstance(target, DownloadTarget) else False)
    remote = not isinstance(target, DownloadTarget)
    if observed is None:
        if remote and not include_existing:
            # La referencia se fija al activar: lo añadido antes de la primera comprobación cuenta.
            observed = await runner.capture_baseline(verified_source)
        else:
            await runner.source.snapshot(verified_source)
    if remote:
        await runner.remote.validate(target)
        return await asyncio.to_thread(runner.store.add, link, baseline=observed)

    created = False
    try:
        if new_name is not None:
            covers = [str(u) for u in (getattr(source, "cover_urls", None) or ()) if str(u or "").strip()]
            cover_files: list[str] = []
            dl_covers = getattr(library, "_download_manifest_covers", None)
            if covers and callable(dl_covers):
                try:
                    manifests_dir = get_local_manifests_dir()
                    cover_files = await asyncio.to_thread(
                        dl_covers,
                        covers[:4],
                        manifests_dir / "covers",
                        target.manifest_id,
                        manifests_dir,
                    )
                except Exception:
                    cover_files = []
            save_kwargs: dict = {
                "name": new_name,
                "manifest_id": target.manifest_id,
            }
            if covers:
                save_kwargs.update({
                    "platform": str(getattr(source, "platform", "") or ""),
                    "playlist_id": str(getattr(source, "id", "") or ""),
                    "img_url": covers[0],
                    "cover_urls": covers,
                    "cover_files": cover_files,
                })
            ext_url = str(getattr(source, "external_url", "") or "").strip()
            if ext_url:
                save_kwargs["external_url"] = ext_url
            await asyncio.to_thread(save_local_manifest, **save_kwargs)
            created = True
        await runner.downloads.validate(target)
        return await asyncio.to_thread(runner.store.add, link, baseline=observed)
    except Exception:
        if created:
            await asyncio.to_thread(remove_local_manifest, target.manifest_id)
        raise


def _download_settings(library):
    return (library.list_local_manifests(), settings_store.get_download_dir() or str(resolve_download_dir(create=False)),
            settings_store.get_download_format())


def open_download_link_dialog(page, runner, summary, context, download):
    follow = ft.Checkbox(label=t("sync.download_follow"), value=False)
    schedule_dd = schedule_picker("hour")
    schedule = _wide(schedule_dd)
    schedule.visible = False
    problem = app_text("", color=ERROR_COL, visible=False)

    def update(_=None):
        schedule.visible = bool(follow.value)
        set_button_text(save, t("sync.download_title" if follow.value else "sync.download_once"))
        problem.visible = False
        safe_update(dlg)

    async def submit():
        if save.disabled:
            return
        if not follow.value:
            close_dialog(page, dlg)
            download()
            return
        form.disabled = save.disabled = cancel.disabled = True
        problem.visible = False
        safe_update(dlg)
        try:
            fmt = ANDROID_AUDIO_FORMAT if is_android(page) else await asyncio.to_thread(
                settings_store.get_download_format
            )
            if fmt == "wav":
                raise SyncBlocked(SyncStatus.ERROR, "download_follow_format")
            root = await asyncio.to_thread(resolve_download_dir, context["destination_dir"])
            target = await asyncio.to_thread(DownloadTarget, uuid4().hex, str(root.absolute()), fmt)
            verified_source = await _verified_ref(runner, summary)
            observed = await runner.capture_baseline(verified_source)
            await _register(runner, summary, target, False, new_name=summary.name,
                            schedule=schedule_dd.value, baseline=(verified_source, observed))
        except SyncBlocked as exc:
            if exc.reason in ("download_follow_exists", "download_follow_format"):
                problem.value = t(f"sync.{exc.reason}")
            else:
                key = f"sync.reason.{exc.reason}"
                message = t(key)
                problem.value = message if message != key else t("sync.save_error")
        except Exception:
            problem.value = t("sync.save_error")
        else:
            runner.schedule_changed.set()
            close_dialog(page, dlg)
            notify(page, t("sync.download_follow_started"))
            download(audio_format=fmt, context=context, tracks=[item.track for item in observed])
            return
        problem.visible = True
        form.disabled = save.disabled = cancel.disabled = False
        safe_update(dlg)

    follow.on_change = update
    form = ft.Column([follow, app_text(t("sync.download_follow_hint"), color=TEXT_MUTED), schedule, problem],
                     tight=True, spacing=SPACE_3, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
    cancel = dialog_action(t("dialogs.common.cancel"), lambda _: close_dialog(page, dlg), "muted")
    save = dialog_action(t("sync.download_once"), lambda _: page.run_task(submit), icon=PIcons.DOWNLOAD_SIMPLE)
    dlg = app_dialog(t("sync.download_title"), form, [cancel, save],
                     icon=PIcons.DOWNLOAD_SIMPLE, scrollable=True, page=page)
    show_dialog(page, dlg)


def checkbox_row(page, box: ft.Checkbox, label: str) -> ft.Control:
    """En compacto el texto va aparte para que envuelva; ``ft.Checkbox`` no parte su etiqueta."""
    if not is_compact(page):
        box.label = label
        return box

    def tap(_):
        box.value = not box.value
        safe_update(box)
        if box.on_change:
            box.on_change(SimpleNamespace(control=box))

    box.semantics_label = label
    text = app_text(label)
    area = ft.Container(text, expand=True, ink=True, on_click=tap,
                        # Una línea ya alcanza el alto táctil; varias crecen sin recortarse.
                        padding=ft.Padding.symmetric(vertical=(MOBILE_TOUCH_TARGET - FS_ROW) / 2))
    return ft.Row([box, area], spacing=SPACE_2, vertical_alignment=ft.CrossAxisAlignment.CENTER, data=(box, text))


def set_checkbox_label(row: ft.Control, label: str) -> None:
    if isinstance(row, ft.Checkbox):
        row.label = label
        return
    box, text = row.data
    box.semantics_label = text.value = label


def _wide(control):
    """Un desplegable ocupa el mismo ancho que los campos del formulario."""
    control.expand = True
    return ft.Row([control], spacing=SPACE_0, vertical_alignment=ft.CrossAxisAlignment.CENTER)


def _pick_playlist(page, title, options, on_select):
    search = app_text_field(t("sync.search_playlists"), prefix_icon=PIcons.MAGNIFYING_GLASS)
    results = ft.ListView(height=5 * MOBILE_TOUCH_TARGET, spacing=SPACE_0, padding=ft.Padding.all(0))

    def select(key):
        close_dialog(page, picker_dialog)
        on_select(key)

    def row(key, item):
        count = getattr(item, "track_count", None)
        subtitle = " · ".join(part for part in (
            str(getattr(item, "platform", "") or ""),
            tn("playlist_detail.header.tracks_one", "playlist_detail.header.tracks_other", count)
            if count is not None else "",
        ) if part)
        return ft.Container(
            content=ft.Row([
                app_icon(PIcons.PLAYLIST, size=FS_ROW, color=TEXT_MUTED),
                ft.Column([
                    app_text(item.name or item.id, size=FS_ROW, color=TEXT_PRIMARY),
                    app_text(subtitle, size=FS_META, color=TEXT_MUTED, visible=bool(subtitle)),
                ], spacing=SPACE_0, tight=True, expand=True),
                app_icon(PIcons.CARET_RIGHT, size=FS_SM, color=TEXT_MUTED),
            ], spacing=SPACE_2, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            padding=ft.Padding.symmetric(horizontal=SPACE_2, vertical=SPACE_2),
            border=ft.Border.only(bottom=ft.BorderSide(1, BORDER_MUTED)),
            ink=True,
            on_click=lambda _event, key=key: select(key),
        )

    def filter_playlists(_=None):
        query = (search.value or "").strip().casefold()
        matches = [
            (key, item) for key, item in options.items()
            if query in f"{item.name or ''} {item.id}".casefold()
        ]
        results.controls = [row(key, item) for key, item in matches] or [
            ft.Container(
                content=app_text(t("sync.no_matching_playlists"), color=TEXT_MUTED),
                padding=ft.Padding.symmetric(horizontal=SPACE_2, vertical=SPACE_3),
            )
        ]
        safe_update(results)

    search.on_change = filter_playlists
    filter_playlists()
    content = ft.Column([search, results], tight=True, spacing=SPACE_2,
                        horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
    cancel = dialog_action(t("dialogs.common.cancel"), lambda _: close_dialog(page, picker_dialog), "muted")
    picker_dialog = app_dialog(title, content, [cancel], icon=PIcons.PLAYLIST, scrollable=True, page=page)
    show_dialog(page, picker_dialog)


async def open_link_dialog(page, runner, library, refresh, summary=None, picker=None, start=None):
    try:
        manifests, default_directory, preferred_format = await asyncio.to_thread(_download_settings, library)
    except Exception:
        notify(page, t("sync.load_error"), kind="error")
        return

    source_options = {(platform, item.id): item for platform in PLATFORM_ORDER
                      for item in library.get_playlists(platform) if opaque_id(item.id)}
    remote_options = {key: item for key, item in source_options.items() if key[1] != "collection:tracks"}
    source_key = target_key = None
    if summary is not None and summary.platform in PLATFORM_ORDER and opaque_id(summary.id):
        source_key = (summary.platform, summary.id)
        source_options[source_key] = summary

    def providers(options):
        available = {platform for platform, _ in options}
        return [(platform, platform) for platform in PLATFORM_ORDER if platform in available]

    source_providers = providers(source_options)
    target_providers = providers(remote_options)
    source_provider_val = source_key[0] if source_key else (source_providers[0][0] if source_providers else None)
    target_provider_val: str | None = None
    mode_val = "remote" if remote_options else "local"
    source_provider_opts = [(platform, platform, platform_icon(platform)) for platform, _ in source_providers]
    target_provider_opts = [(platform, platform, platform_icon(platform)) for platform, _ in target_providers]
    mode_opts = [
        ("remote", t("sync.remote"), PIcons.GLOBE),
        ("local", t("sync.local"), PIcons.FOLDER_OPEN),
    ]
    source_provider_holder = ft.Container()
    target_provider_holder = ft.Container()
    mode_holder = ft.Container()
    source_name = app_text("", color=TEXT_MUTED)
    target_name = app_text("", color=TEXT_MUTED)
    submitting = False

    def rebuild_selectors():
        source_provider_holder.content = platform_select(
            source_provider_opts,
            source_provider_val,
            on_source_provider,
            label=t("sync.source_provider"),
            expand=True,
            placeholder=t("sync.source_provider"),
            disabled=submitting or not source_provider_opts,
        )
        target_provider_holder.content = platform_select(
            target_provider_opts,
            target_provider_val,
            on_target_provider,
            label=t("sync.target_provider"),
            expand=True,
            placeholder=t("sync.target_provider"),
            disabled=submitting or not target_provider_opts,
        )
        mode_holder.content = platform_select(
            mode_opts,
            mode_val,
            on_mode,
            label=t("sync.type"),
            expand=True,
            disabled=submitting,
        )

    def on_source_provider(key):
        nonlocal source_provider_val
        if submitting:
            return
        source_provider_val = key
        rebuild_selectors()
        update_form()

    def on_target_provider(key):
        nonlocal target_provider_val
        if submitting:
            return
        target_provider_val = key
        rebuild_selectors()
        update_form()

    def on_mode(key):
        nonlocal mode_val
        if submitting:
            return
        mode_val = key
        rebuild_selectors()
        update_form()

    def select_source(key):
        nonlocal source_key
        source_key = key
        update_form()

    def select_target(key):
        nonlocal target_key
        target_key = key
        update_form()

    def sources():
        return {key: item for key, item in source_options.items() if key[0] == source_provider_val}

    def targets():
        return {key: item for key, item in remote_options.items()
                if key[0] == target_provider_val and key != source_key}

    choose_source = _ghost_btn(t("sync.source"), PIcons.PLAYLIST, lambda _: _pick_playlist(
        page, t("sync.source"), sources(), select_source), height=MOBILE_TOUCH_TARGET)
    choose_target = _ghost_btn(t("sync.target"), PIcons.PLAYLIST, lambda _: _pick_playlist(
        page, t("sync.target"), targets(), select_target), height=MOBILE_TOUCH_TARGET)
    remote_fields = ft.Column([target_provider_holder, choose_target, target_name], tight=True,
                              spacing=SPACE_3, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
    schedule = schedule_picker("startup")
    manifest = organize_dropdown([("new", t("sync.new_manifest")), *[(m.manifest_id, m.name) for m in manifests]],
                                 "new", t("sync.manifest"), width=None)
    name = app_text_field(t("sync.manifest_name"), value=summary.name if source_key else "")
    directory = app_text_field(t("sync.folder"), value=default_directory)
    formats = (ANDROID_AUDIO_FORMAT,) if is_android(page) else tuple(fmt for fmt in AUDIO_FORMATS if fmt != "wav")
    audio = organize_dropdown([(fmt, fmt.upper()) for fmt in formats],
                              preferred_format if preferred_format in formats else formats[0],
                              t("sync.format"), width=None)
    include = ft.Checkbox()
    include_touched = False

    def on_include(_):
        nonlocal include_touched
        include_touched = True

    include.on_change = on_include
    mirror = ft.Checkbox(value=False)
    mirror_row = checkbox_row(page, mirror, t("sync.mirror_local"))
    include_row = checkbox_row(page, include, t("sync.include"))
    mirror_hint = app_text(t("sync.mirror_local_hint"), size=FS_META, color=TEXT_MUTED)
    problem = app_text("", color=ERROR_COL, visible=False)

    async def choose_folder():
        try:
            chosen = await picker.get_directory_path(dialog_title=t("sync.folder"))
        except Exception:
            problem.value = t("sync.reason.download_directory_unavailable")
            problem.visible = True
        else:
            if chosen:
                directory.value = chosen
                problem.visible = False
        safe_update(dlg)

    folder_action = _ghost_btn(t("sync.pick_folder"), PIcons.FOLDER_OPEN,
                               lambda _: page.run_task(choose_folder), height=MOBILE_TOUCH_TARGET,
                               disabled=picker is None)
    local_fields = ft.Column([_wide(manifest), name, directory, folder_action, _wide(audio), mirror_row, mirror_hint],
                             spacing=SPACE_3, tight=True,
                             horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
    catalog_hint = app_text(t("sync.catalog_hint"), color=TEXT_MUTED)

    def update_form(_=None):
        nonlocal source_key, target_key
        local_fields.visible = mode_val == "local"
        remote_fields.visible = not local_fields.visible
        set_checkbox_label(include_row, t("sync.include_remote" if remote_fields.visible else "sync.include"))
        if not include_touched:
            include.value = remote_fields.visible
        source_choices = sources()
        if source_key not in source_choices:
            source_key = None
        target_choices = targets()
        if target_key not in target_choices:
            target_key = None
        choose_source.disabled = not source_choices
        choose_target.disabled = not target_choices
        for label, item in ((source_name, source_choices.get(source_key)),
                            (target_name, target_choices.get(target_key))):
            label.visible = item is not None
            label.value = (item.name or item.id) if item else ""
        name.visible = manifest.value == "new"
        catalog_hint.visible = not source_options or (remote_fields.visible and not remote_options)
        save.disabled = submitting or source_key is None or (remote_fields.visible and target_key is None)
        safe_update(dlg)

    async def submit():
        nonlocal submitting
        if save.disabled:
            return
        submitting = True
        form.disabled = True
        rebuild_selectors()
        save.disabled = True
        cancel.disabled = True
        problem.visible = False
        safe_update(dlg)
        new_name = None
        try:
            source = sources()[source_key]
            if mode_val == "local":
                if manifest.value == "new":
                    new_name = name.value.strip() or source.name
                manifest_id = uuid4().hex if new_name is not None else manifest.value
                target = await asyncio.to_thread(DownloadTarget, manifest_id, directory.value.strip(), audio.value)
            else:
                target = targets()[target_key]
            link = await _register(runner, source, target, bool(include.value), new_name=new_name,
                            schedule=schedule.value,
                            mirror_deletions=bool(mirror.value) if mode_val == "local" else False,
                            library=library)
        except SyncBlocked as exc:
            message = t(f"sync.reason.{exc.reason}")
            problem.value = t("sync.save_error") if message == f"sync.reason.{exc.reason}" else message
        except (KeyError, ValueError):
            problem.value = t("sync.invalid_link")
        except Exception:
            problem.value = t("sync.save_error")
        else:
            runner.schedule_changed.set()
            close_dialog(page, dlg)
            if new_name is not None:
                library.notify()
            refresh()
            # Los vínculos con intervalo ya los toma el planificador al despertarlo.
            if (start is not None and isinstance(link.target, PlaylistRef)
                    and link.include_existing and link.schedule == "startup"):
                start(link)
            return
        problem.visible = True
        form.disabled = False
        submitting = False
        cancel.disabled = False
        rebuild_selectors()
        update_form()

    cancel = dialog_action(t("dialogs.common.cancel"), lambda _: close_dialog(page, dlg), "muted")
    save = dialog_action(t("sync.activate"), lambda _: page.run_task(submit))
    rebuild_selectors()
    form = ft.Column([
        source_provider_holder, choose_source, source_name, mode_holder, remote_fields, local_fields,
        catalog_hint, _wide(schedule), include_row,
        app_text(t("sync.activate_hint"), color=TEXT_MUTED), problem,
    ], tight=True, spacing=SPACE_3, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
    dlg = app_dialog(t("sync.new"), form, [cancel, save], icon=PIcons.LINK, scrollable=True, page=page)
    manifest.on_select = update_form
    update_form()
    show_dialog(page, dlg)
