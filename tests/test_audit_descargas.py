"""Pruebas de regresión para la auditoría fase 2 (área Descargas y archivos)."""

from __future__ import annotations

import inspect
import tempfile
import unittest
import asyncio
import errno
import subprocess
import threading
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from core.models import Track


def _track(
    id: str = "t1",
    name: str = "Song",
    artist: str = "Artist",
    album: str = "Album",
    duration: str = "3:00",
    img_url: str = "",
    **kwargs,
) -> Track:
    return Track(
        id=id,
        name=name,
        artist=artist,
        album=album,
        duration=duration,
        img_url=img_url,
        **kwargs,
    )


# ---------------------------------------------------------------------------
# Fallo 20: Disco lleno o carpeta sin permiso no debe quedar en «Pausada»
# ---------------------------------------------------------------------------

def test_storage_error_marks_failed_not_paused(tmp_path):
    from core.download_flow import _run_durable_download
    from core.jobs import JobJournal
    from engine.downloader import DOWNLOAD_PAUSED

    journal = JobJournal(tmp_path / "jobs.sqlite3")
    track = _track(id="t20", name="Song", artist="Artist", platform="Spotify")
    job_id = journal.create("download", {"track": {"id": "t20", "name": "Song", "artist": "Artist"}})

    def _fail_enospc(*_args, **_kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    res = _run_durable_download(
        journal,
        job_id,
        track,
        tmp_path / "dest",
        _fail_enospc,
        threading.Event(),
        threading.Event(),
        audio_format="mp3",
        skip_existing=True,
    )
    assert res.ok is False
    assert res.code != DOWNLOAD_PAUSED
    state, _payload = journal.get(job_id)
    assert state == "failed"
    assert journal.recoverable("download") == []


def test_permission_error_in_queue_marks_failed_not_paused(tmp_path):
    from core.download_flow import DownloadRunner
    from core.jobs import JobJournal
    from core.models import TransferState

    from core.state import AppState

    journal = JobJournal(tmp_path / "jobs.sqlite3")
    track = _track(id="t20b", name="PermSong", artist="Artist", platform="Spotify")
    dest = tmp_path / "readonly_dest"
    dest.mkdir()

    state = AppState(MagicMock())
    state._download_journal = journal
    flow = DownloadRunner(state)

    def _fail_perm(*_args, **_kwargs):
        raise PermissionError(errno.EACCES, "Permission denied", str(dest))

    async def _run():
        with (
            patch("engine.downloader.download_audio", side_effect=_fail_perm),
            patch("services.settings_store.get_download_quality", return_value="high"),
            patch("core.download_flow.build_lyrics_download_options", return_value={}),
            patch("services.audio_extensions.has_download_extension", return_value=False),
        ):
            await flow.download_tracks(
                [track],
                destination_dir=str(dest),
                audio_format="mp3",
                playlist_name="TestPL",
            )

    asyncio.run(_run())
    assert len(state.download_items) == 1
    assert state.download_items[0]["status"] == "failed"
    assert state._download_pending_tracks == []
    assert len(state.download_failed) == 1


# ---------------------------------------------------------------------------
# Fallo 21: Corte de red durante la búsqueda no cuenta como «no_match»
# ---------------------------------------------------------------------------

def test_network_error_during_search_stays_recoverable(tmp_path):
    from core.download_flow import _run_durable_download
    from core.jobs import JobJournal
    from engine.downloader import DOWNLOAD_PAUSED, DownloadResult

    journal = JobJournal(tmp_path / "jobs.sqlite3")
    track = _track(id="t21", name="Song", artist="Artist", platform="Spotify")
    job_id = journal.create("download", {"track": {"id": "t21", "name": "Song", "artist": "Artist"}})

    def _network_fail(*_args, **_kwargs):
        return DownloadResult(
            ok=False,
            error="Búsqueda fallida: Unable to download webpage: <urlopen error [Errno 11001] getaddrinfo failed>",
        )

    res = _run_durable_download(
        journal,
        job_id,
        track,
        tmp_path / "dest",
        _network_fail,
        threading.Event(),
        threading.Event(),
        audio_format="mp3",
        skip_existing=True,
    )
    assert res.ok is False
    assert res.code != DOWNLOAD_PAUSED
    state, payload = journal.get(job_id)
    assert state == "failed"
    assert payload.get("error") != "no_match"
    assert "getaddrinfo" in str(payload.get("error") or "")


# ---------------------------------------------------------------------------
# Fallo 23: TimeoutExpired en _verify_binary y limpieza de estado del botón
# ---------------------------------------------------------------------------

def test_verify_binary_handles_timeout_expired(tmp_path):
    from services.ffmpeg_installer import _verify_binary

    fake_bin = tmp_path / "ffmpeg"
    fake_bin.write_bytes(b"")
    with patch(
        "services.ffmpeg_installer.subprocess.run",
        side_effect=subprocess.TimeoutExpired(cmd=[str(fake_bin), "-version"], timeout=10),
    ):
        assert _verify_binary(fake_bin) is False


def test_downloads_view_install_ffmpeg_unblocks_button_on_exception():
    from ui.views.downloads_view import DownloadsView

    view = DownloadsView.__new__(DownloadsView)
    view._installing_ffmpeg = False
    view._install_ffmpeg_btn = SimpleNamespace(disabled=False)
    banner_txt = SimpleNamespace(value="initial")
    view._ffmpeg_banner = SimpleNamespace(content=SimpleNamespace(controls=[None, banner_txt]))
    view._refresh = MagicMock()

    tasks = []

    class _FakePage:
        def run_task(self, coro_fn):
            tasks.append(coro_fn)

    view._page_ref = _FakePage()

    async def _boom(**_kwargs):
        raise RuntimeError("boom")

    with (
        patch("services.ffmpeg_installer.install_ffmpeg", side_effect=_boom),
        patch("ui.views.downloads_view.safe_update"),
        patch("ui.views.downloads_view.notify"),
    ):
        view._on_install_ffmpeg()
        assert view._installing_ffmpeg is True
        assert view._install_ffmpeg_btn.disabled is True
        asyncio.run(tasks[0]())

    assert view._installing_ffmpeg is False
    assert view._install_ffmpeg_btn.disabled is False


# ---------------------------------------------------------------------------
# Fallo 32: Deduplicación preserva versiones Live, Acústica, Radio Edit, Remix
# ---------------------------------------------------------------------------

def test_deduplicate_preserves_distinct_versions():
    for variant_name in (
        "Creep (Live)",
        "Creep (Acústica)",
        "Creep (Acoustic)",
        "Creep (Radio Edit)",
        "Creep (Remix)",
    ):
        _check_version_is_preserved(variant_name)


def _check_version_is_preserved(variant_name):
    from engine.organizer import deduplicate_tracks

    studio = _track(id="1", name="Creep", artist="Radiohead", duration_ms=238_000, platform="Spotify")
    variant = _track(id="2", name=variant_name, artist="Radiohead", duration_ms=238_000, platform="Spotify")
    out = deduplicate_tracks([studio, variant])
    assert len(out) == 2

    # También cuando ninguna trae duración
    studio_nodur = _track(id="3", name="Creep", artist="Radiohead", duration="", duration_ms=0, platform="Local")
    variant_nodur = _track(id="4", name=variant_name, artist="Radiohead", duration="", duration_ms=0, platform="Local")
    out_nodur = deduplicate_tracks([studio_nodur, variant_nodur])
    assert len(out_nodur) == 2


# ---------------------------------------------------------------------------
# Fallo 33: Dividir conserva selecciones al cambiar cantidad y limpia al cambiar criterio
# ---------------------------------------------------------------------------

def test_organize_panel_preserves_selection_on_division_count_change():
    import ui.dialogs.organize_panel as op

    tracks = [
        _track(id="1", name="Alpha", artist="Queen", album="A Night", platform="Local"),
        _track(id="2", name="Beta", artist="Muse", album="Origin", platform="Local"),
    ]
    state = SimpleNamespace(
        tracks=tracks,
        source_tracks=tracks,
        split_key_count="2",
        segments={},
        active_segment_key=None,
        active_segment_keys=None,
        show_dual=False,
        dual_mode="lista",
        search_query="",
        replace_segments=MagicMock(),
        apply_search=MagicMock(),
        log=MagicMock(),
    )

    captured = {}

    def _capture_dialog(_page, dlg):
        captured["dlg"] = dlg

    page = SimpleNamespace()
    with patch.object(op, "show_dialog", side_effect=_capture_dialog):
        op.show_group_dialog(page, state)

    import flet as ft

    dlg = captured["dlg"]

    def _walk(ctrl):
        yield ctrl
        for attr in ("content", "controls", "actions"):
            val = getattr(ctrl, attr, None)
            if isinstance(val, list):
                for item in val:
                    if item is not None:
                        yield from _walk(item)
            elif val is not None:
                yield from _walk(val)

    dd_count = next(c for c in _walk(dlg) if isinstance(c, ft.Dropdown))
    # La columna raíz que contiene dd_count también tiene divisions_col al final
    root_col = next(
        c for c in _walk(dlg)
        if isinstance(c, ft.Column) and dd_count in (c.controls or [])
    )
    divisions_col = root_col.controls[-1]

    # División 1: cambiar nombre y marcar el primer artista en ExpansionPanel 0
    div1_container = divisions_col.controls[0]
    div1_name_tf = div1_container.content.controls[0]
    div1_exp = div1_container.content.controls[1]
    div1_name_tf.value = "Mi Rock"
    art_lv = div1_exp.controls[0].content.controls[2].content
    first_chk = art_lv.controls[0]
    first_chk.value = True
    first_chk.on_change(SimpleNamespace(control=first_chk))

    # Cambiar número de divisiones de 2 a 3
    dd_count.value = "3"
    dd_count.on_select(SimpleNamespace(control=dd_count))

    # Verificar que División 1 conserva el nombre y el artista marcado
    new_div1 = divisions_col.controls[0]
    new_div1_name = new_div1.content.controls[0]
    new_art_lv = new_div1.content.controls[1].controls[0].content.controls[2].content
    assert new_div1_name.value == "Mi Rock"
    assert new_art_lv.controls[0].value is True


def test_division_edit_dialog_clears_selection_when_criterion_changes():
    import flet as ft
    from ui.dialogs.division_dialogs import DivisionController

    tracks = [
        _track(id="t1", name="Song One", artist="Queen", album="Greatest", platform="Local"),
        _track(id="t2", name="Song Two", artist="Muse", album="Absolution", platform="Local"),
    ]
    state = SimpleNamespace(
        tracks=tracks,
        source_tracks=tracks,
        segments={"div1": [tracks[1]]},
        segment_names={"div1": "Div 1"},
        segment_name=lambda k: "Div 1",
        active_segment_key="div1",
        search_query="",
        add_tracks_to_division=MagicMock(),
        remove_tracks_from_division=MagicMock(),
        apply_search=MagicMock(),
    )

    captured = {}
    ui = SimpleNamespace(
        state=state,
        page=SimpleNamespace(show_dialog=lambda d: captured.setdefault("dlg", d)),
        _close_dlg=MagicMock(),
        _snack=MagicMock(),
    )
    dd = DivisionController(ui)
    dd._open_edit_division_dialog()

    dlg = captured["dlg"]

    def _walk(ctrl):
        yield ctrl
        for attr in ("content", "controls", "actions"):
            val = getattr(ctrl, attr, None)
            if isinstance(val, list):
                for item in val:
                    if item is not None:
                        yield from _walk(item)
            elif val is not None:
                yield from _walk(val)

    popups = [c for c in _walk(dlg) if isinstance(c, ft.PopupMenuButton)]
    assert len(popups) >= 2
    add_popup = popups[0]

    # Marcar la primera canción (criterio inicial = "song")
    checkboxes = [c for c in _walk(dlg) if isinstance(c, ft.Checkbox)]
    assert checkboxes
    checkboxes[0].value = True
    checkboxes[0].on_change(SimpleNamespace(control=checkboxes[0]))

    # Cambiar criterio izquierdo a "artist" (primer PopupMenuItem)
    add_popup.items[0].on_click(None)

    # Cambiar de nuevo a "song" no debe conservar la selección previa ni pasarla
    add_popup.items[2].on_click(None)

    add_btn = next(
        b for b in _walk(dlg)
        if callable(getattr(b, "on_click", None))
        and getattr(b.on_click, "__name__", "") == "_add_to_division"
    )
    add_btn.on_click(None)
    assert state.add_tracks_to_division.called
    target_ids = state.add_tracks_to_division.call_args[0][0]
    assert target_ids == []


# ---------------------------------------------------------------------------
# Fallo 34: «AC/DC - Hola» en TXT o texto pegado no debe truncarse a «DC»
# ---------------------------------------------------------------------------

def test_parse_local_playlist_preserves_slash_in_artist_name():
    from engine.parsers import parse_local_playlist, parse_local_playlist_with_paths

    pairs = parse_local_playlist("AC/DC - Hola\n", filename="lista.txt")
    assert pairs == [("AC/DC", "Hola")]

    pasted = parse_local_playlist_with_paths("AC/DC - Hola\n", filename="")
    assert pasted == [("AC/DC", "Hola", "")]


# ---------------------------------------------------------------------------
# Fallo 35: M3U o TXT con BOM no crea pista #EXTM3U ni pierde rutas locales
# ---------------------------------------------------------------------------

def test_parse_m3u_with_bom_preserves_paths_and_ignores_header(tmp_path):
    from engine.parsers import parse_local_playlist_with_paths
    from services.library_state import LibraryState

    audio = tmp_path / "Queen - Bohemian Rhapsody.mp3"
    audio.write_bytes(b"")
    m3u_text = f"\ufeff#EXTM3U\n#EXTINF:354,Queen - Bohemian Rhapsody\n{audio.name}\n"
    m3u_path = tmp_path / "playlist.m3u"
    m3u_path.write_bytes(m3u_text.encode("utf-8"))

    # Parser directo con BOM en el string
    entries = parse_local_playlist_with_paths(m3u_text, filename=str(m3u_path))
    assert len(entries) == 1
    artist, title, path = entries[0]
    assert artist == "Queen"
    assert title == "Bohemian Rhapsody"
    assert Path(path) == audio

    # Importación vía LibraryState desde archivo con BOM UTF-8 (en directorio temporal aislado)
    import engine.local_manifests as lm

    with patch.object(lm, "LOCAL_PLAYLISTS_DIR", tmp_path / "local_playlists"):
        lib = LibraryState()
        manifest = asyncio.run(lib.import_playlist_from_file(str(m3u_path), name="BOM Test"))
    assert len(manifest.tracks) == 1
    assert manifest.tracks[0].name == "Bohemian Rhapsody"
    assert Path(manifest.tracks[0].source_path) == audio


# ---------------------------------------------------------------------------
# Fallo 36: Pegar texto o abrir archivo en Gestión usa asyncio.to_thread
# ---------------------------------------------------------------------------

def test_main_actions_ingest_text_runs_off_ui_thread():
    from ui.shell.main_actions import ActionsController

    loaded = []
    main_tid = threading.get_ident()
    worker_tids = []

    def _fake_build(pairs):
        worker_tids.append(threading.get_ident())
        return [_track(id="1", name=t, artist=a, platform="Local") for a, t, *_ in pairs]

    ui = SimpleNamespace(
        state=SimpleNamespace(
            local_parse_order="artist-title",
            log=MagicMock(),
            load_local_tracks=lambda tracks, playlist_name="": loaded.append((tracks, playlist_name)),
        ),
        _telemetry=SimpleNamespace(clear_postmortem=MagicMock()),
        _snack=MagicMock(),
        _completion_snack_shown=True,
        _pm_cleared_for_load=False,
    )
    actions = ActionsController(ui)

    async def _run():
        with patch("ui.shell.main_actions.build_local_tracks", side_effect=_fake_build):
            actions._ingest_text("Queen - Bohemian Rhapsody\n", label="Test")
            for _ in range(50):
                if loaded:
                    break
                await asyncio.sleep(0.01)

    asyncio.run(_run())
    assert loaded, "No se cargaron las pistas tras _ingest_text"
    assert worker_tids and worker_tids[0] != main_tid


# ---------------------------------------------------------------------------
# Fallo 37: «Live Forever» no debe buscarse primero como «Forever»
# ---------------------------------------------------------------------------

def test_normalizer_protects_live_in_title():
    from engine.normalizer import build_search_variants, clean_metadata

    t_clean, a_clean = clean_metadata("Live Forever", "Oasis")
    assert t_clean == "Live Forever"
    assert a_clean == "Oasis"

    variants = build_search_variants("Live Forever", "Oasis")
    assert variants[0] == ("Live Forever", "Oasis")

    # Pero el ruido real de versión en vivo sí se limpia
    assert clean_metadata("Wonderwall (Live)", "Oasis")[0] == "Wonderwall"
    assert clean_metadata("Wonderwall - Live at Wembley", "Oasis")[0] == "Wonderwall"


# ---------------------------------------------------------------------------
# Fallo 51: Fusionar lee archivos locales en asyncio.to_thread
# ---------------------------------------------------------------------------

def test_merge_dialog_reads_local_file_in_to_thread(tmp_path):
    import ui.dialogs.merge_dialog as md

    playlist_file = tmp_path / "extra.txt"
    playlist_file.write_text("Queen - Killer Queen\n", encoding="utf-8")

    main_tid = threading.get_ident()
    worker_tids = []

    def _fake_build(pairs):
        worker_tids.append(threading.get_ident())
        return [_track(id="m1", name=t, artist=a, platform="Local") for a, t, *_ in pairs]

    picked = SimpleNamespace(path=str(playlist_file), name="extra.txt")

    class _FakePicker:
        async def pick_files(self, **_kwargs):
            return [picked]

    captured = {}
    host = SimpleNamespace(
        state=SimpleNamespace(
            tracks=[],
            playlist_name="",
            local_parse_order="artist-title",
            library=None,
            merge_sources=MagicMock(return_value=[]),
        ),
        _file_picker=_FakePicker(),
        _snack=MagicMock(),
        _close_dlg=MagicMock(),
        page=SimpleNamespace(show_dialog=lambda d: captured.setdefault("dlg", d)),
    )

    with (
        patch.object(md, "show_dialog", side_effect=lambda _p, d: captured.setdefault("dlg", d)),
        patch.object(md, "safe_update"),
        patch.object(md, "build_local_tracks", side_effect=_fake_build),
    ):
        md.open_merge_dialog(host)
        dlg = captured["dlg"]
        dlg.open = True

        def _walk(ctrl):
            yield ctrl
            for attr in ("content", "controls", "actions"):
                val = getattr(ctrl, attr, None)
                if isinstance(val, list):
                    for item in val:
                        if item is not None:
                            yield from _walk(item)
                elif val is not None:
                    yield from _walk(val)

        add_btn = next(
            c for c in _walk(dlg)
            if callable(getattr(c, "on_click", None))
            and getattr(c.on_click, "__name__", "") == "_add_local_file"
        )
        asyncio.run(add_btn.on_click(None))

    assert worker_tids and worker_tids[0] != main_tid


# ---------------------------------------------------------------------------
# Fallo 58: claim() no deja archivos .lock vacíos permanentes
# ---------------------------------------------------------------------------

def test_job_journal_claim_cleans_up_lock_file(tmp_path):
    from core.jobs import JobJournal

    journal = JobJournal(tmp_path / "jobs.sqlite3")
    with journal.claim("0123456789abcdef0123456789abcdef") as acquired:
        assert acquired is True
    assert list(tmp_path.glob("*.lock")) == []

    # Un bloqueo compartido conserva su archivo: borrarlo admitiría dos dueños en POSIX.
    with journal.claim("transfer") as acquired:
        assert acquired is True
    assert [p.name for p in tmp_path.glob("*.lock")] == ["jobs.sqlite3.transfer.lock"]


def test_storage_error_reported_as_text_marks_failed_not_paused(tmp_path):
    from core.download_flow import _run_durable_download
    from core.jobs import JobJournal
    from engine.downloader import DOWNLOAD_PAUSED, DownloadResult

    def _run(error):
        journal = JobJournal(tmp_path / "text.sqlite3")
        job_id = journal.create("download", {})

        def _download(*_args, on_resolved, **_kwargs):
            on_resolved("abc123")
            return DownloadResult(ok=False, error=error)

        result = _run_durable_download(
            journal, job_id, _track(platform="Spotify"), tmp_path / "dest", _download,
            threading.Event(), threading.Event(), skip_existing=False,
        )
        return journal.get(job_id)[0], result.code

    state, code = _run("Descarga fallida: unable to write data: [Errno 28] No space left on device")
    assert state == "failed"
    assert code != DOWNLOAD_PAUSED
    state_503, code_503 = _run("Descarga fallida: HTTP Error 503")
    assert state_503 == "failed"
    assert code_503 != DOWNLOAD_PAUSED


# ---------------------------------------------------------------------------
# Fallo 67: Exportar XSPF con carácter de control genera XML válido
# ---------------------------------------------------------------------------

def test_export_xspf_strips_illegal_xml_control_chars(tmp_path):
    from engine.exporters import export_tracks

    track = _track(
        id="x1",
        name="Song\x00With\x0bControl\x1fChars",
        artist="Art\x01ist",
        album="Alb\x0cum",
        isrc="US\x07RC17607839",
        platform="Local",
    )
    out_path = export_tracks(
        [track],
        tmp_path / "bad.xspf",
        fmt="xspf",
        playlist_name="My\x08Playlist",
    )
    raw_xml = out_path.read_text(encoding="utf-8")
    root = ET.fromstring(raw_xml)
    ns = {"s": "http://xspf.org/ns/0/"}
    assert root.findtext("s:title", namespaces=ns) == "MyPlaylist"
    tr = root.find(".//s:track", ns)
    assert tr is not None
    assert tr.findtext("s:title", namespaces=ns) == "SongWithControlChars"
    assert tr.findtext("s:creator", namespaces=ns) == "Artist"
    assert tr.findtext("s:album", namespaces=ns) == "Album"


# ---------------------------------------------------------------------------
# Rendimiento extra: ui_track_list cancela tandas pendientes al cambiar búsqueda
# ---------------------------------------------------------------------------

def test_track_list_cancels_pending_batch_when_search_narrows_to_visible_prefix():
    import ui.shell.ui_track_list as utl

    assert utl._INITIAL_LIST_ROW_BATCH <= 40

    tracks = [_track(id=f"id{i}", name=f"Track {i}", artist="Artist", platform="Local") for i in range(60)]
    lv = SimpleNamespace(controls=[], update=MagicMock())
    ui = SimpleNamespace(
        _list_view=lv,
        _auto_play_download_ids=set(),
        page=SimpleNamespace(width=1200, height=800),
        state=SimpleNamespace(
            download_state=SimpleNamespace(),
            download_done=[],
            tracks=tracks,
            toggle_track=MagicMock(),
            move_track_to_position=MagicMock(),
        ),
        player_bar=None,
        player_queue=None,
        _on_row_download=MagicMock(),
        _on_row_play=MagicMock(),
        _on_row_play_next=MagicMock(),
        _on_row_enqueue=MagicMock(),
        _on_row_add_to_playlist=MagicMock(),
        _open_compact_track_menu=MagicMock(),
        _trigger_shimmer_reload=MagicMock(),
    )

    class _FakeRow:
        def __init__(self, track, *_args, **_kwargs):
            self.track = track

        def refresh(self, *_args, **_kwargs):
            return False

    async def _run():
        with (
            patch.object(utl, "SongRow", _FakeRow),
            patch("ui.mobile.is_compact", return_value=True),
            patch("ui.mobile.manage_mobile.CompactTrackRow", _FakeRow),
        ):
            # Carga inicial de 60 pistas en compacto: pinta la primera página + botón «Mostrar más»
            utl._sync_list_view(ui, tracks, update_lv=False)
            assert ui._list_batch_task is None
            rendered = [c for c in lv.controls if hasattr(c, "track")]
            assert len(rendered) == utl._INITIAL_LIST_ROW_BATCH
            assert ui._list_load_more_ctrl is not None

            # El usuario filtra la búsqueda y el resultado coincide exactamente con el prefijo ya visible
            utl._sync_list_view(ui, tracks[: utl._INITIAL_LIST_ROW_BATCH], update_lv=False)
            rendered_after = [c for c in lv.controls if hasattr(c, "track")]
            assert len(rendered_after) == utl._INITIAL_LIST_ROW_BATCH

    asyncio.run(_run())


class TestAuditDescargas(unittest.TestCase):
    """Expone las funciones ``test_*`` a ``unittest``, que es lo que ejecuta la CI."""


def _as_method(func):
    def method(self):
        if "tmp_path" not in inspect.signature(func).parameters:
            func()
            return
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            func(Path(tmp))

    return method


for _name, _func in list(globals().items()):
    if _name.startswith("test_") and callable(_func):
        setattr(TestAuditDescargas, _name, _as_method(_func))


if __name__ == "__main__":
    unittest.main()
