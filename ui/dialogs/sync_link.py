"""Alta de una sincronización a partir de las listas de la Biblioteca."""
from __future__ import annotations

import asyncio
from uuid import uuid4

import flet as ft

from core.config import ANDROID_AUDIO_FORMAT, AUDIO_FORMATS, PLATFORM_ORDER
from core.i18n import t
from core.jobs import opaque_id
from core.platform import is_android
from core.playlist_sync import SYNC_INTERVALS, DownloadTarget, PlaylistRef, SyncBlocked, SyncLink, SyncStatus
from engine.download_paths import resolve_download_dir
from engine.local_manifests import remove_local_manifest, save_local_manifest
from services import settings_store
from ui.components.widgets import (
    _ghost_btn, app_dialog, app_text, app_text_field, close_dialog, dialog_action, notify,
    organize_dropdown, safe_update, set_button_text, show_dialog,
)
from ui.theme.icons import PIcons
from ui.theme.tokens import ERROR_COL, MOBILE_TOUCH_TARGET, SPACE_3, TEXT_MUTED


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
                    baseline=None):
    verified_source, observed = baseline if baseline is not None else (await _verified_ref(runner, source), None)
    target = destination if isinstance(destination, DownloadTarget) else await _verified_ref(runner, destination)
    link = SyncLink(verified_source, target, include_existing=include_existing,
                    interval_seconds=SYNC_INTERVALS["hour" if schedule == "startup" else schedule],
                    while_open=schedule != "startup")
    if observed is None:
        await runner.source.snapshot(verified_source)
    if not isinstance(target, DownloadTarget):
        await runner.remote.validate(target)
        return await asyncio.to_thread(runner.store.add, link)

    created = False
    try:
        if new_name is not None:
            await asyncio.to_thread(save_local_manifest, name=new_name, manifest_id=target.manifest_id)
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
    schedule = schedule_picker("hour")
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
                            schedule=schedule.value, baseline=(verified_source, observed))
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


async def open_link_dialog(page, runner, library, refresh, summary=None, picker=None):
    try:
        manifests, default_directory, preferred_format = await asyncio.to_thread(_download_settings, library)
    except Exception:
        notify(page, t("sync.load_error"), error=True)
        return

    remote_options = {f"{platform}/{item.id}": item for platform in PLATFORM_ORDER
                      for item in library.get_playlists(platform) if opaque_id(item.id)}
    source_options = dict(remote_options)
    selected = None
    if summary is not None and summary.platform in PLATFORM_ORDER and opaque_id(summary.id):
        selected = f"{summary.platform}/{summary.id}"
        source_options[selected] = summary

    def labels(options):
        return [(key, t("sync.playlist_label", name=item.name, platform=item.platform)) for key, item in options.items()]

    source_field = organize_dropdown(labels(source_options), selected, t("sync.source"), width=None)
    mode = organize_dropdown([("remote", t("sync.remote")), ("local", t("sync.local"))],
                             "remote" if remote_options else "local", t("sync.type"), width=None)
    remote = organize_dropdown([], None, t("sync.target"), width=None)
    schedule = schedule_picker("startup")
    manifest = organize_dropdown([("new", t("sync.new_manifest")), *[(m.manifest_id, m.name) for m in manifests]],
                                 "new", t("sync.manifest"), width=None)
    name = app_text_field(t("sync.manifest_name"), value=summary.name if selected else "")
    directory = app_text_field(t("sync.folder"), value=default_directory)
    formats = (ANDROID_AUDIO_FORMAT,) if is_android(page) else tuple(fmt for fmt in AUDIO_FORMATS if fmt != "wav")
    audio = organize_dropdown([(fmt, fmt.upper()) for fmt in formats],
                              preferred_format if preferred_format in formats else formats[0],
                              t("sync.format"), width=None)
    include = ft.Checkbox(label=t("sync.include"), value=False)
    problem = app_text("", color=ERROR_COL, visible=False)
    submitting = False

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
    local_fields = ft.Column([manifest, name, directory, folder_action, audio], spacing=SPACE_3, tight=True,
                             horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
    catalog_hint = app_text(t("sync.catalog_hint"), color=TEXT_MUTED)

    def update_form(_=None):
        local_fields.visible = mode.value == "local"
        remote.visible = not local_fields.visible
        options = [(key, label) for key, label in labels(remote_options) if key != source_field.value]
        remote.options = [ft.dropdown.Option(key=key, text=label) for key, label in options]
        if remote.value not in {key for key, _ in options}:
            remote.value = None
        name.visible = manifest.value == "new"
        catalog_hint.visible = not source_options or (remote.visible and not options)
        save.disabled = submitting or not bool(source_field.value)
        safe_update(dlg)

    async def submit():
        nonlocal submitting
        if submitting:
            return
        submitting = True
        form.disabled = True
        save.disabled = True
        cancel.disabled = True
        problem.visible = False
        safe_update(dlg)
        new_name = None
        try:
            source = source_options[source_field.value]
            if mode.value == "local":
                if manifest.value == "new":
                    new_name = name.value.strip() or source.name
                manifest_id = uuid4().hex if new_name is not None else manifest.value
                target = await asyncio.to_thread(DownloadTarget, manifest_id, directory.value.strip(), audio.value)
            else:
                target = remote_options[remote.value]
            await _register(runner, source, target, bool(include.value), new_name=new_name,
                            schedule=schedule.value)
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
            return
        problem.visible = True
        form.disabled = False
        submitting = False
        cancel.disabled = False
        update_form()

    cancel = dialog_action(t("dialogs.common.cancel"), lambda _: close_dialog(page, dlg), "muted")
    save = dialog_action(t("sync.activate"), lambda _: page.run_task(submit))
    form = ft.Column([
        source_field, mode, remote, local_fields, catalog_hint, schedule, include,
        app_text(t("sync.activate_hint"), color=TEXT_MUTED), problem,
    ], tight=True, spacing=SPACE_3, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
    dlg = app_dialog(t("sync.new"), form, [cancel, save], icon=PIcons.LINK, scrollable=True, page=page)
    source_field.on_select = mode.on_select = manifest.on_select = update_form
    update_form()
    show_dialog(page, dlg)
