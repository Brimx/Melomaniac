"""Pruebas unitarias para el sistema declarativo de extensiones de audio (v1)."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

import httpx

from core.audio_extensions import (
    extract_json_path,
    infer_lossless,
    parse_extension_manifest,
    pick_best_match,
    render_template,
    validate_endpoint_url,
)
from core.config import DOWNLOAD_MIN_BYTES
from core.models import Track
from core.playback import build_stream_playable_track, serialize_playback_item
from services.audio_extensions import (
    ExtensionStreamResolver,
    has_lossless_extension,
    install_extension_from_file,
    install_extension_from_url,
    list_installed_extensions,
    set_extension_enabled,
    set_extension_priority,
    uninstall_extension,
)
from ui.player.now_playing_scene import NowPlayingScene


def _sample_manifest(
    *,
    ext_id: str = "home-flac",
    endpoints: list[str] | None = None,
    endpoints_url: str = "",
    priority: int = 10,
) -> dict:
    data = {
        "schema_version": 1,
        "id": ext_id,
        "name": "Home FLAC",
        "version": "1.0.0",
        "capabilities": ["stream", "download"],
        "qualities": ["high", "lossless", "hires"],
        "priority": priority,
        "endpoints": endpoints if endpoints is not None else ["https://mirror1.example.test", "https://mirror2.example.test"],
        "quality_map": {"high": "HIGH", "lossless": "LOSSLESS", "hires": "HI_RES"},
        "match_isrc": {
            "path": "/api/search",
            "query": {"isrc": "{isrc}"},
            "items_path": "data.items",
            "id_path": "id",
            "title_path": "title",
            "artist_path": "artist.name",
            "duration_path": "duration",
            "duration_unit": "s",
            "isrc_path": "isrc",
        },
        "match_query": {
            "path": "/api/search",
            "query": {"q": "{query}"},
            "items_path": "data.items",
            "id_path": "id",
            "title_path": "title",
            "artist_path": "artist.name",
            "duration_path": "duration",
            "duration_unit": "s",
            "isrc_path": "isrc",
        },
        "resolve": {
            "path": "/api/tracks/{id}/stream",
            "query": {"quality": "{quality}"},
            "url_path": "data.url",
            "headers_path": "data.headers",
            "container_path": "data.format",
            "codec_path": "data.codec",
            "bitrate_path": "data.bitrate_kbps",
            "sample_rate_path": "data.sample_rate",
            "bit_depth_path": "data.bit_depth",
            "lossless_path": "data.lossless",
            "default_container": "flac",
            "default_lossless": True,
        },
    }
    if endpoints_url:
        data["endpoints_url"] = endpoints_url
        data["endpoints_json_path"] = "instances"
    return data


def _sample_track(*, isrc: str = "USRC17607839", duration_ms: int = 240_000) -> Track:
    return Track(
        id="sp_1",
        name="Instant Crush",
        artist="Daft Punk",
        album="Random Access Memories",
        duration="4:00",
        img_url="",
        platform="Spotify",
        duration_ms=duration_ms,
        isrc=isrc,
    )


def _flac_bytes(seconds: int) -> bytes:
    """FLAC mínimo que Mutagen acepta: STREAMINFO con la duración pedida + relleno."""
    rate = 8000
    packed = (rate << 44) | (0 << 41) | (15 << 36) | (rate * seconds)
    info = (4096).to_bytes(2, "big") * 2 + bytes(6) + packed.to_bytes(8, "big") + bytes(16)
    return b"fLaC" + bytes([0x80, 0, 0, len(info)]) + info + bytes(DOWNLOAD_MIN_BYTES + 1024)


class TestAudioExtensionDomain(unittest.TestCase):
    def test_validate_endpoint_url_enforces_https_or_private_http(self) -> None:
        self.assertEqual(validate_endpoint_url("https://api.example.com/"), "https://api.example.com")
        self.assertEqual(validate_endpoint_url("http://localhost:8080/"), "http://localhost:8080")
        self.assertEqual(validate_endpoint_url("http://192.168.1.50:4533"), "http://192.168.1.50:4533")
        self.assertEqual(validate_endpoint_url("http://127.0.0.1:9000"), "http://127.0.0.1:9000")
        for bad in (
            "http://public.example.com",
            "file:///etc/passwd",
            "ftp://example.com/a",
            "https://user:pass@example.com",
            "javascript:alert(1)",
            "",
        ):
            with self.assertRaises(ValueError):
                validate_endpoint_url(bad)

    def test_manifest_validation_rejects_bad_schema_and_ids(self) -> None:
        bad_ver = _sample_manifest()
        bad_ver["schema_version"] = 99
        with self.assertRaises(ValueError):
            parse_extension_manifest(bad_ver)

        bad_id = _sample_manifest(ext_id="../evil")
        with self.assertRaises(ValueError):
            parse_extension_manifest(bad_id)

        no_endpoints = _sample_manifest(endpoints=[])
        with self.assertRaises(ValueError):
            parse_extension_manifest(no_endpoints)

    def test_json_path_and_template_rendering(self) -> None:
        data = {"data": {"items": [{"id": "trk_9", "artist": {"name": "Daft Punk"}}]}}
        self.assertEqual(extract_json_path(data, "data.items[0].id"), "trk_9")
        self.assertEqual(extract_json_path(data, "data.items[0].artist.name"), "Daft Punk")
        self.assertIsNone(extract_json_path(data, "data.items[5].id"))
        self.assertEqual(
            render_template("/tracks/{id}/{query}", {"id": "a/b", "query": "Daft Punk"}, url_encode=True),
            "/tracks/a%2Fb/Daft%20Punk",
        )
        # Placeholders desconocidos no se evalúan ni permiten traversal
        self.assertEqual(render_template("{__class__}", {"id": "1"}), "{__class__}")

    def test_pick_best_match_prioritizes_isrc_and_checks_duration(self) -> None:
        mf = parse_extension_manifest(_sample_manifest())
        assert mf.match_isrc is not None and mf.match_query is not None
        tr = _sample_track(isrc="USRC17607839", duration_ms=240_000)

        items = [
            {"id": "wrong_dur", "title": "Instant Crush", "artist": {"name": "Daft Punk"}, "duration": 310, "isrc": ""},
            {"id": "exact_isrc", "title": "Instant Crush (Album)", "artist": {"name": "Daft Punk"}, "duration": 241, "isrc": "USRC17607839"},
        ]
        hit = pick_best_match(items, tr, mf.match_isrc, tolerance_s=4.0)
        assert hit is not None
        self.assertEqual(hit["id"], "exact_isrc")

        # Sin ISRC rechaza candidatos cuya duración difiere más allá de la tolerancia
        tr_no_isrc = _sample_track(isrc="", duration_ms=240_000)
        only_wrong = [{"id": "wrong_dur", "title": "Instant Crush", "artist": {"name": "Daft Punk"}, "duration": 310}]
        self.assertIsNone(pick_best_match(only_wrong, tr_no_isrc, mf.match_query, tolerance_s=4.0))

    def test_pick_best_match_enforces_editions_qualifiers_and_isrc_conflict(self) -> None:
        mf = parse_extension_manifest(_sample_manifest())
        assert mf.match_query is not None

        # 1) Rechaza Karaoke, Live, Remix, Cover y Clean cuando la pista es estudio Explicit
        tr_exp = Track(
            id="sp_exp",
            name="squabble up",
            artist="Kendrick Lamar",
            album="GNX",
            duration="2:37",
            img_url="",
            platform="Spotify",
            duration_ms=157_000,
            is_explicit=True,
        )
        candidates = [
            {"id": "karaoke", "title": "squabble up (Karaoke Version)", "artist": {"name": "Kendrick Lamar"}, "duration": 157, "explicit": True},
            {"id": "live", "title": "squabble up (Live)", "artist": {"name": "Kendrick Lamar"}, "duration": 157, "explicit": True},
            {"id": "remix", "title": "squabble up (Remix)", "artist": {"name": "Kendrick Lamar"}, "duration": 157, "explicit": True},
            {"id": "clean", "title": "squabble up (Clean)", "artist": {"name": "Kendrick Lamar"}, "duration": 157, "explicit": False},
            {"id": "studio", "title": "squabble up", "artist": {"name": "Kendrick Lamar"}, "duration": 158, "explicit": True},
        ]
        hit = pick_best_match(candidates, tr_exp, mf.match_query, tolerance_s=4.0)
        assert hit is not None
        self.assertEqual(hit["id"], "studio")

        # 2) Rechaza versión original cuando se pide explícitamente Taylor's Version
        tr_tv = Track(
            id="sp_tv",
            name="Love Story (Taylor's Version)",
            artist="Taylor Swift",
            album="Fearless",
            duration="3:55",
            img_url="",
            platform="Spotify",
            duration_ms=235_000,
        )
        only_orig = [{"id": "orig", "title": "Love Story", "artist": {"name": "Taylor Swift"}, "duration": 235}]
        self.assertIsNone(pick_best_match(only_orig, tr_tv, mf.match_query, tolerance_s=4.0))

        # 3) Acepta remaster (calificador débil) y acentos plegados; veta ISRC distinto
        tr_rem = Track(
            id="sp_rem",
            name="¿Quién Tú Eres?",
            artist="Bad Bunny",
            album="X 100PRE",
            duration="2:39",
            img_url="",
            platform="Spotify",
            duration_ms=159_000,
            isrc="USZZ12345678",
        )
        rem_candidates = [
            {"id": "diff_isrc", "title": "¿Quien Tu Eres?", "artist": {"name": "Bad Bunny"}, "duration": 159, "isrc": "USZZ99999999"},
            {"id": "ok_rem", "title": "¿Quien Tu Eres? - 2024 Remaster", "artist": {"name": "Bad Bunny"}, "duration": 159},
        ]
        hit_rem = pick_best_match(rem_candidates, tr_rem, mf.match_query, tolerance_s=4.0)
        assert hit_rem is not None
        self.assertEqual(hit_rem["id"], "ok_rem")


class TestAudioExtensionInstallerAndResolver(unittest.TestCase):
    def test_install_from_file_json_zip_security_and_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ext_root = tmp_dir / "extensions"
            raw_bytes = json.dumps(_sample_manifest()).encode("utf-8")
            sha = hashlib.sha256(raw_bytes).hexdigest()

            mf_file = tmp_dir / "manifest.json"
            mf_file.write_bytes(raw_bytes)

            # SHA incorrecto falla
            bad_sha = install_extension_from_file(mf_file, expected_sha256="0" * 64, base_dir=ext_root)
            self.assertFalse(bad_sha.ok)

            # SHA correcto instala atómicamente
            res = install_extension_from_file(mf_file, expected_sha256=sha, base_dir=ext_root)
            self.assertTrue(res.ok, res.error)
            assert res.manifest is not None
            self.assertTrue(has_lossless_extension(ext_root))
            self.assertEqual([e.id for e in list_installed_extensions(ext_root)], ["home-flac"])

            # Deshabilitar y cambiar prioridad persisten
            set_extension_enabled("home-flac", False, base_dir=ext_root)
            self.assertFalse(has_lossless_extension(ext_root))
            set_extension_priority("home-flac", 5, base_dir=ext_root)
            self.assertEqual(list_installed_extensions(ext_root)[0].priority, 5)

            # Zip con .py ejecutable debe ser rechazado
            evil_zip = tmp_dir / "evil.zip"
            with zipfile.ZipFile(evil_zip, "w") as zf:
                zf.writestr("manifest.json", raw_bytes)
                zf.writestr("exploit.py", "print('nope')")
            evil_res = install_extension_from_file(evil_zip, base_dir=ext_root)
            self.assertFalse(evil_res.ok)
            self.assertIn("no permitido", evil_res.error.lower())

            # Zip Slip debe ser rechazado
            slip_zip = tmp_dir / "slip.zip"
            with zipfile.ZipFile(slip_zip, "w") as zf:
                zf.writestr("../escape.json", raw_bytes)
            slip_res = install_extension_from_file(slip_zip, base_dir=ext_root)
            self.assertFalse(slip_res.ok)

            # Zip limpio declarativo instala correctamente
            good_zip = tmp_dir / "good.zip"
            with zipfile.ZipFile(good_zip, "w") as zf:
                zf.writestr("home-flac-2/manifest.json", json.dumps(_sample_manifest(ext_id="home-flac-2")))
            ok_zip = install_extension_from_file(good_zip, base_dir=ext_root)
            self.assertTrue(ok_zip.ok, ok_zip.error)

            # Desinstalar limpia la carpeta
            self.assertTrue(uninstall_extension("home-flac", base_dir=ext_root))
            self.assertEqual([e.id for e in list_installed_extensions(ext_root)], ["home-flac-2"])

    def test_install_from_url_handles_valid_json_and_rejects_html(self) -> None:
        raw_bytes = json.dumps(_sample_manifest(ext_id="remote-flac")).encode("utf-8")

        def _handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("html"):
                return httpx.Response(200, headers={"Content-Type": "text/html"}, text="<html>Cloudflare</html>")
            return httpx.Response(200, headers={"Content-Type": "application/json"}, content=raw_bytes)

        transport = httpx.MockTransport(_handler)
        with tempfile.TemporaryDirectory() as tmp:
            ext_root = Path(tmp) / "extensions"
            html_res = asyncio.run(
                install_extension_from_url(
                    "https://ext.example.test/challenge.html",
                    transport=transport,
                    base_dir=ext_root,
                )
            )
            self.assertFalse(html_res.ok)

            ok_res = asyncio.run(
                install_extension_from_url(
                    "https://ext.example.test/manifest.json",
                    transport=transport,
                    base_dir=ext_root,
                )
            )
            self.assertTrue(ok_res.ok, ok_res.error)
            assert ok_res.manifest is not None
            self.assertEqual(ok_res.manifest.source_url, "https://ext.example.test/manifest.json")

    def test_multi_endpoint_failover_skips_cloudflare_html_and_builds_real_lossless_badge(self) -> None:
        hits: list[str] = []

        def _handler(request: httpx.Request) -> httpx.Response:
            host = request.url.host
            hits.append(f"{request.method} {host}{request.url.path}")
            # Mirror 1 simula página HTML de Cloudflare con 200 OK
            if host == "mirror1.example.test":
                return httpx.Response(
                    200,
                    headers={"Content-Type": "text/html; charset=utf-8"},
                    text="<!DOCTYPE html><html><body>Just a moment...</body></html>",
                )
            # Pool remoto de instancias
            if host == "pool.example.test" and request.url.path == "/instances.json":
                return httpx.Response(
                    200,
                    json={"instances": ["https://mirror2.example.test", "http://public-insecure.test"]},
                )
            # Mirror 2 sano: responde búsqueda por ISRC y stream FLAC 24-bit/96kHz
            if host == "mirror2.example.test" and request.url.path == "/api/search":
                return httpx.Response(
                    200,
                    json={
                        "data": {
                            "items": [
                                {
                                    "id": "flac_42",
                                    "title": "Instant Crush",
                                    "artist": {"name": "Daft Punk"},
                                    "duration": 240,
                                    "isrc": "USRC17607839",
                                }
                            ]
                        }
                    },
                )
            if host == "mirror2.example.test" and request.url.path == "/api/tracks/flac_42/stream":
                return httpx.Response(
                    200,
                    json={
                        "data": {
                            "url": "https://cdn.example.test/audio/flac_42.flac",
                            "format": "flac",
                            "codec": "flac",
                            "bitrate_kbps": 2840,
                            "sample_rate": 96000,
                            "bit_depth": 24,
                            "lossless": True,
                        }
                    },
                )
            if host == "cdn.example.test" and request.method == "HEAD":
                return httpx.Response(200, headers={"Content-Type": "audio/flac"})
            return httpx.Response(404)

        with tempfile.TemporaryDirectory() as tmp:
            ext_root = Path(tmp) / "extensions"
            mf_path = Path(tmp) / "manifest.json"
            mf_path.write_text(
                json.dumps(
                    _sample_manifest(
                        endpoints=["https://mirror1.example.test"],
                        endpoints_url="https://pool.example.test/instances.json",
                    )
                ),
                encoding="utf-8",
            )
            inst = install_extension_from_file(mf_path, base_dir=ext_root)
            self.assertTrue(inst.ok, inst.error)

            resolver = ExtensionStreamResolver(base_dir=ext_root)
            tr = _sample_track()
            with httpx.Client(transport=httpx.MockTransport(_handler)) as client:
                resolved = resolver.resolve_track(tr, quality="lossless", client=client)
                assert resolved is not None
                self.assertEqual(resolved.url, "https://cdn.example.test/audio/flac_42.flac")
                self.assertTrue(resolved.lossless)
                self.assertEqual(resolved.asr, 96000)
                self.assertEqual(resolved.bit_depth, 24)
                self.assertEqual(resolved.abr, 2840)
                self.assertTrue(resolved.can_download)

                # Segunda llamada: mirror1 sigue en cooldown, así que NO se vuelve a consultar
                hits.clear()
                resolved2 = resolver.resolve_track(tr, quality="lossless", client=client)
                assert resolved2 is not None
                self.assertFalse(any("mirror1.example.test" in h for h in hits))

                # Integración directa con PlayableTrack y línea técnica móvil
                info = resolved.to_stream_info(duration_ms=tr.duration_ms, requested_quality="lossless")
                playable = build_stream_playable_track(info["url"], tr, info)
                assert playable is not None
                self.assertEqual(playable.badge_text, "FLAC · LOSSLESS")
                tech = NowPlayingScene._format_tech_line(playable)
                self.assertIn("Lossless", tech)
                self.assertIn("96 kHz", tech)
                self.assertIn("Home flac", tech)

                # Diagnóstico probe_extension detecta HTML challenge en mirror1 y OK en mirror2
                mf_loaded = list_installed_extensions(ext_root)[0]
                probe = resolver.probe_extension(mf_loaded, client=client)
                by_ep = {p["endpoint"]: p for p in probe}
                self.assertFalse(by_ep["https://mirror1.example.test"]["ok"])
                self.assertTrue(by_ep["https://mirror1.example.test"]["html_challenge"])

    def test_resolve_stream_ladder_uses_extension_first_and_degrades_to_youtube(self) -> None:
        from unittest import mock
        from core.audio_extensions import ResolvedExtensionStream
        from services.audio_extensions import resolve_stream_with_extensions

        tr = _sample_track()
        ext_hit = ResolvedExtensionStream(
            url="https://cdn.example.test/instant.flac",
            ext="flac",
            acodec="flac",
            abr=950,
            asr=44100,
            lossless=True,
            provider="Home FLAC",
            extension_id="home-flac",
            can_download=True,
        )
        fake_resolver = mock.MagicMock()
        fake_resolver.resolve_track.return_value = ext_hit
        yt_fallback = mock.MagicMock(
            return_value={"url": "https://yt.example/251.webm", "ext": "webm", "acodec": "opus", "abr": 133, "lossless": False}
        )

        # 1) Hit en extensión lossless: no toca YouTube
        res = resolve_stream_with_extensions(
            tr, quality="lossless", resolver=fake_resolver, fallback_resolver=yt_fallback
        )
        self.assertTrue(res["lossless"])
        self.assertEqual(res["url"], "https://cdn.example.test/instant.flac")
        yt_fallback.assert_not_called()

        # 2) Sin hit en extensión: degrada a YouTube conservando requested_quality="lossless"
        fake_resolver.resolve_track.return_value = None
        res_fb = resolve_stream_with_extensions(
            tr, quality="lossless", resolver=fake_resolver, fallback_resolver=yt_fallback
        )
        self.assertFalse(res_fb["lossless"])
        self.assertEqual(res_fb["requested_quality"], "lossless")
        self.assertEqual(res_fb["url"], "https://yt.example/251.webm")
        yt_fallback.assert_called_once()

        # 3) Calidad "low": va directo a YouTube sin consultar extensión lossless
        fake_resolver.resolve_track.reset_mock()
        yt_fallback.reset_mock()
        resolve_stream_with_extensions(
            tr, quality="low", resolver=fake_resolver, fallback_resolver=yt_fallback
        )
        fake_resolver.resolve_track.assert_not_called()
        yt_fallback.assert_called_once_with(tr, quality="low")

    def test_download_audio_direct_flac_without_ffmpeg_on_android_and_pc(self) -> None:
        import threading
        from unittest import mock
        from core.audio_extensions import ResolvedExtensionStream
        from engine.downloader import DOWNLOAD_PAUSED, download_audio

        tr = _sample_track()
        fake_flac_bytes = _flac_bytes(240)
        progress_events: list[dict] = []

        def _handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/ok.flac":
                return httpx.Response(
                    200,
                    headers={"Content-Type": "audio/flac", "Content-Length": str(len(fake_flac_bytes))},
                    content=fake_flac_bytes,
                )
            return httpx.Response(200, headers={"Content-Type": "text/html"}, text="<html>Blocked</html>")

        real_client = httpx.Client

        def _make_client(*args, **kwargs):
            return real_client(transport=httpx.MockTransport(_handler))

        stream_ok = ResolvedExtensionStream(
            url="https://cdn.example.test/ok.flac",
            ext="flac",
            acodec="flac",
            lossless=True,
            provider="Home FLAC",
            extension_id="home-flac",
            can_download=True,
        )

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "dl"
            with (
                mock.patch("httpx.Client", side_effect=_make_client),
                mock.patch("engine.downloader.ffmpeg_available", return_value=False),
                mock.patch("engine.downloader._allow_native_download_without_ffmpeg", return_value=True),
                mock.patch("engine.downloader._apply_playlist_metadata", return_value=True) as tag_mock,
            ):
                # Sin FFmpeg y simulando Android, descarga FLAC directo desde la extensión
                res = download_audio(
                    tr,
                    destination_dir=dest,
                    audio_format="flac",
                    quality="lossless",
                    progress_hook=progress_events.append,
                    embed_thumbnail=False,
                    direct_stream_resolver=lambda _t, _q: stream_ok,
                )
                self.assertTrue(res.ok, res.error)
                self.assertTrue(res.path.endswith(".flac"))
                self.assertTrue(Path(res.path).is_file())
                self.assertGreaterEqual(Path(res.path).stat().st_size, DOWNLOAD_MIN_BYTES)
                tag_mock.assert_called_once()
                self.assertTrue(any(ev.get("status") == "finished" for ev in progress_events))

                # Pausa durante descarga directa devuelve DOWNLOAD_PAUSED
                pause_ev = threading.Event()
                pause_ev.set()
                res_paused = download_audio(
                    tr,
                    destination_dir=dest,
                    audio_format="flac",
                    quality="lossless",
                    skip_existing=False,
                    embed_thumbnail=False,
                    pause_event=pause_ev,
                    direct_stream_resolver=lambda _t, _q: stream_ok,
                )
                self.assertFalse(res_paused.ok)
                self.assertEqual(res_paused.code, DOWNLOAD_PAUSED)

    def test_config_extensions_ui_conditional_lossless_and_i18n_parity(self) -> None:
        from types import SimpleNamespace
        from ui.views.config_extensions import (
            EXTENSIONS_DOCS_URL,
            build_extensions_card,
            has_loaded_lossless_extension,
        )
        from ui.views.config_sections import _download_quality_options, _stream_quality_options

        view = SimpleNamespace(
            _page_ref=SimpleNamespace(),
            _installed_extensions=[],
            _extension_probes={},
            _extensions_list_col=None,
        )
        # Sin extensiones instaladas: muestra guía de dónde conseguir y NO ofrece Lossless
        card = build_extensions_card(view)
        self.assertIsNotNone(card)
        self.assertIn("/docs/extensions.md", EXTENSIONS_DOCS_URL)
        self.assertFalse(has_loaded_lossless_extension(view))
        self.assertNotIn("lossless", [k for k, _ in _stream_quality_options(view, "high")])
        self.assertNotIn("lossless", [k for k, _ in _download_quality_options(view, "high")])

        # Con extensión lossless habilitada: aparece Lossless en streaming y descargas
        mf = parse_extension_manifest(_sample_manifest())
        view._installed_extensions = [mf]
        self.assertTrue(has_loaded_lossless_extension(view))
        self.assertIn("lossless", [k for k, _ in _stream_quality_options(view, "high")])
        self.assertIn("lossless", [k for k, _ in _download_quality_options(view, "high")])
        card_with_ext = build_extensions_card(view)
        self.assertIsNotNone(card_with_ext)
        self.assertEqual(len(view._extensions_list_col.controls), 1)

        # Paridad ES/EN de las nuevas claves i18n
        root = Path(__file__).resolve().parents[1] / "resources" / "i18n"
        es = json.loads((root / "es.json").read_text(encoding="utf-8"))
        en = json.loads((root / "en.json").read_text(encoding="utf-8"))
        ext_keys_es = {k for k in es if k.startswith("config.playback.extensions.") or k == "config.quality.lossless"}
        ext_keys_en = {k for k in en if k.startswith("config.playback.extensions.") or k == "config.quality.lossless"}
        self.assertEqual(ext_keys_es, ext_keys_en)
        self.assertGreaterEqual(len(ext_keys_es), 30)


class TestAudioExtensionRegressions(unittest.TestCase):
    """Defectos reproducidos con un proveedor HTTP falso."""

    def _download(self, body: bytes, *, durable: bool = False, **stream_fields):
        from engine.downloader import _attempt_direct_http_download

        fields = {"url": "https://cdn.example.test/a", **stream_fields}
        client = httpx.Client(transport=httpx.MockTransport(
            lambda _r: httpx.Response(200, headers={"Content-Type": "audio/flac"}, content=body)
        ))
        with tempfile.TemporaryDirectory() as tmp, client:
            final = Path(tmp) / f"song.{fields.pop('ext', 'flac')}"
            final.write_bytes(b"bueno")
            res = _attempt_direct_http_download(
                _sample_track(), fields, Path(tmp) / "stem", final,
                embed_thumbnail=False, durable=durable, http_client=client,
            )
            kept = final.read_bytes() == b"bueno"
            return res, kept, sorted(p.name for p in Path(tmp).iterdir())

    def test_incomplete_or_bogus_downloads_are_rejected_without_overwriting(self) -> None:
        mp3_frames = (b"\xff\xfb\x90\x00" + bytes(413)) * 600
        cases = {
            "corta": _flac_bytes(30),
            "basura": bytes(range(256)) * 1000,
            "mp3 renombrado": mp3_frames,
        }
        for name, body in cases.items():
            for durable in (False, True):
                with self.subTest(name, durable=durable):
                    res, kept, files = self._download(body, durable=durable)
                    self.assertFalse(res.ok)
                    self.assertTrue(kept)
                    self.assertEqual(files, ["song.flac"])

    def test_download_accepts_the_tolerance_the_match_admitted(self) -> None:
        res, kept, _files = self._download(_flac_bytes(228))
        self.assertTrue(res.ok, res.error)
        self.assertEqual(res.duration_s, 228)
        self.assertFalse(kept)
        self.assertFalse(self._download(_flac_bytes(226))[0].ok)
        self.assertTrue(self._download(_flac_bytes(226), duration_tolerance_s=15.0)[0].ok)

    def test_lossy_formats_are_never_lossless(self) -> None:
        for container, codec, explicit, expected in (
            ("mp3", "mp3", None, False),
            ("mp3", "mp3", True, False),
            ("m4a", "aac", True, False),
            ("m4a", "mp4a.40.2", None, False),
            ("ogg", "vorbis", None, False),
            ("opus", "opus", None, False),
            ("m4a", "m4a", None, False),
            ("m4a", "alac", None, True),
            ("m4a", "m4a", True, True),
            ("flac", "flac", None, True),
        ):
            with self.subTest(container=container, codec=codec, explicit=explicit):
                self.assertIs(infer_lossless(container, explicit, True, codec), expected)

    def _provider(self, tmp: str, handler, *, headers: dict | None = None):
        mf = _sample_manifest(endpoints=["https://m.example.test"])
        mf.pop("match_isrc", None)
        mf.pop("match_query", None)
        mf["resolve"] = {"path": "/res", "url_path": "url", "headers_path": "headers"}
        folder = Path(tmp) / mf["id"]
        folder.mkdir()
        (folder / "manifest.json").write_text(json.dumps(mf), encoding="utf-8")

        def _handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/res":
                return httpx.Response(
                    200, json={"url": "https://cdn.example.test/a", "headers": headers or {}}
                )
            return handler(request)

        return (
            ExtensionStreamResolver(base_dir=tmp),
            httpx.Client(transport=httpx.MockTransport(_handler)),
        )

    def test_rejected_head_falls_back_to_ranged_get(self) -> None:
        for status in (400, 403, 404, 501):
            with self.subTest(status), tempfile.TemporaryDirectory() as tmp:
                def _cdn(request, status=status):
                    if request.method == "HEAD":
                        return httpx.Response(status)
                    self.assertEqual(request.headers["range"], "bytes=0-63")
                    return httpx.Response(206, content=b"fLaC" + bytes(60))

                resolver, client = self._provider(tmp, _cdn)
                with client:
                    self.assertIsNotNone(resolver.resolve_track(_sample_track(), client=client))

    def test_headers_reach_playable_track_and_are_not_exposed(self) -> None:
        def _cdn(request):
            return httpx.Response(200 if request.headers.get("x-token") == "s3cr3t" else 403)

        with tempfile.TemporaryDirectory() as tmp:
            resolver, client = self._provider(tmp, _cdn, headers={"X-Token": "s3cr3t"})
            with client:
                tr = _sample_track()
                info = resolver.resolve_track(tr, client=client).to_stream_info()
                item = build_stream_playable_track(info["url"], tr, info)
                self.assertEqual(item.http_headers, {"X-Token": "s3cr3t"})
                self.assertEqual(item.extension_id, "home-flac")
                self.assertNotIn("s3cr3t", repr(item))
                self.assertNotIn("s3cr3t", json.dumps(serialize_playback_item(item)))
                # Un reproductor sin cabeceras salta el resultado sin penalizar el endpoint.
                self.assertIsNone(
                    resolver.resolve_track(tr, client=client, allow_headers=False)
                )
                self.assertIsNotNone(resolver.resolve_track(tr, client=client))

    def test_mpv_sends_headers_only_for_their_own_source(self) -> None:
        from unittest import mock
        from services import mpv_audio_backend

        fake = mock.MagicMock()
        with mock.patch.object(mpv_audio_backend, "_import_mpv", return_value=fake):
            backend = mpv_audio_backend.MpvAudioBackend()
        backend.src = "https://cdn.example.test/a"
        backend.http_headers = {"X-Token": "a,b"}
        backend.play()
        self.assertEqual(backend._mpv.http_header_fields, ["X-Token: a,b"])
        backend.src = "https://youtube.example.test/b"
        backend.play()
        self.assertEqual(backend._mpv.http_header_fields, [])

    def test_failed_playback_skips_the_extension_for_that_track(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            resolver, client = self._provider(tmp, lambda _r: httpx.Response(200))
            with client:
                tr = _sample_track()
                resolver.report_stream_failure("home-flac", tr)
                self.assertIsNone(resolver.resolve_track(tr, client=client))
                self.assertIsNotNone(
                    resolver.resolve_track(tr, client=client, capability="download")
                )
                self.assertIsNotNone(
                    resolver.resolve_track(Track(
                        id="otra", name="Otra", artist="Banda", album="", duration="4:00",
                        img_url="", platform="Spotify",
                    ), client=client)
                )

    def test_only_a_failed_retry_goes_straight_to_youtube(self) -> None:
        from types import SimpleNamespace
        from unittest import mock
        from ui.player import bar_playback

        tr = _sample_track()
        item = build_stream_playable_track(
            "https://cdn.example.test/a", tr, {"extension_id": "home-flac"}
        )
        for failed in (True, False):
            queue = SimpleNamespace(current=item, _find_track_index=lambda _i: -1)
            bar = SimpleNamespace(
                queue=queue, _disposed=False, _stream_req_seq=1,
                _active_stream_quality=lambda: "lossless",
                _load_and_play_current=lambda **_k: None,
            )
            seen: dict = {}

            def _resolve(_track, **kwargs):
                seen.update(kwargs)
                return {"url": "https://youtube.example.test/x"}

            with self.subTest(failed=failed), mock.patch.object(
                bar_playback, "resolve_stream_with_extensions", _resolve
            ), mock.patch.object(bar_playback, "report_stream_failure") as report:
                asyncio.run(bar_playback._refresh_stream_and_play(
                    bar, item, 1, is_retry=True, extension_failed=failed
                ))
                self.assertEqual(seen.get("use_extensions", True), not failed)
                self.assertEqual(report.called, failed)

    def test_base64_json_manifest_resolution_and_repository_index(self) -> None:
        import base64
        from core.audio_extensions import decode_stream_url_field, parse_repository_index
        from services.audio_extensions import (
            add_extension_repository,
            list_extension_repositories,
            remove_extension_repository,
        )

        inner = base64.b64encode(json.dumps({"urls": ["https://cdn.example.test/hi24.flac"]}).encode()).decode()
        self.assertEqual(
            decode_stream_url_field(inner, url_encoding="base64_json", inner_url_path="urls[0]"),
            "https://cdn.example.test/hi24.flac",
        )

        mf = _sample_manifest(ext_id="b64-flac", endpoints=["https://b64.example.test"])
        mf["resolve"]["url_path"] = "data.manifest"
        mf["resolve"]["url_encoding"] = "base64_json"
        mf["resolve"]["inner_url_path"] = "urls[0]"
        repo_index_payload = {
            "schema_version": 1,
            "name": "Repo Demo",
            "extensions": [
                {
                    "id": "b64-flac",
                    "name": "B64 FLAC",
                    "version": "1.0.0",
                    "qualities": ["lossless"],
                    "capabilities": ["stream", "download"],
                    "manifest_url": "b64/manifest.json",
                }
            ],
        }
        parsed_idx = parse_repository_index(repo_index_payload, repo_url="https://repo.example.test/index.json")
        self.assertEqual(parsed_idx.extensions[0].manifest_url, "https://repo.example.test/b64/manifest.json")

        def _handler(request: httpx.Request) -> httpx.Response:
            if request.url.host == "repo.example.test" and request.url.path == "/index.json":
                return httpx.Response(200, json=repo_index_payload)
            if request.url.host == "repo.example.test" and request.url.path == "/b64/manifest.json":
                return httpx.Response(200, json=mf)
            if request.url.host == "b64.example.test" and request.url.path == "/api/search":
                return httpx.Response(
                    200,
                    json={"data": {"items": [{"id": "b1", "title": "Instant Crush", "artist": {"name": "Daft Punk"}, "duration": 240, "isrc": "USRC17607839"}]}},
                )
            if request.url.host == "b64.example.test" and request.url.path == "/api/tracks/b1/stream":
                return httpx.Response(200, json={"data": {"manifest": inner, "format": "flac", "sample_rate": 96000, "bit_depth": 24, "lossless": True}})
            if request.url.host == "cdn.example.test":
                return httpx.Response(200, headers={"Content-Type": "audio/flac"})
            return httpx.Response(404)

        transport = httpx.MockTransport(_handler)
        with tempfile.TemporaryDirectory() as tmp:
            ext_root = Path(tmp) / "extensions"
            idx, err = asyncio.run(
                add_extension_repository("https://repo.example.test/index.json", transport=transport, base_dir=ext_root)
            )
            self.assertIsNotNone(idx, err)
            self.assertEqual(len(list_extension_repositories(ext_root)), 1)

            inst = asyncio.run(
                install_extension_from_url(idx.extensions[0].manifest_url, transport=transport, base_dir=ext_root)
            )
            self.assertTrue(inst.ok, inst.error)

            resolver = ExtensionStreamResolver(base_dir=ext_root)
            with httpx.Client(transport=transport) as client:
                resolved = resolver.resolve_track(_sample_track(), quality="lossless", client=client)
                assert resolved is not None
                self.assertEqual(resolved.url, "https://cdn.example.test/hi24.flac")
                self.assertTrue(resolved.lossless)
                self.assertEqual(resolved.asr, 96000)

            self.assertTrue(remove_extension_repository("https://repo.example.test/index.json", base_dir=ext_root))
            self.assertEqual(list_extension_repositories(ext_root), [])

    def test_opensubsonic_protocol_auth_search_stream_and_probe(self) -> None:
        from services.audio_extensions import load_extension_credentials, save_extension_credentials

        sub_manifest = {
            "schema_version": 1,
            "protocol": "opensubsonic",
            "id": "navidrome-lan",
            "name": "Navidrome LAN",
            "version": "1.0.0",
            "capabilities": ["stream", "download"],
            "qualities": ["high", "lossless"],
            "endpoints": [],
        }

        def _handler(request: httpx.Request) -> httpx.Response:
            self.assertNotIn("supersecret", str(request.url))
            if request.url.path == "/rest/ping.view":
                return httpx.Response(200, json={"subsonic-response": {"status": "ok", "version": "1.16.1"}})
            if request.url.path == "/rest/search3.view":
                return httpx.Response(
                    200,
                    json={
                        "subsonic-response": {
                            "status": "ok",
                            "searchResult3": {
                                "song": [
                                    {"id": "live1", "title": "Instant Crush (Live)", "artist": "Daft Punk", "duration": 240, "suffix": "flac"},
                                    {"id": "s42", "title": "Instant Crush", "artist": "Daft Punk", "duration": 240, "suffix": "flac", "bitRate": 980, "samplingRate": 44100, "bitDepth": 16},
                                ]
                            },
                        }
                    },
                )
            return httpx.Response(404)

        with tempfile.TemporaryDirectory() as tmp:
            ext_root = Path(tmp) / "extensions"
            mf_file = Path(tmp) / "navidrome.json"
            mf_file.write_text(json.dumps(sub_manifest), encoding="utf-8")
            inst = install_extension_from_file(mf_file, base_dir=ext_root)
            self.assertTrue(inst.ok, inst.error)
            save_extension_credentials(
                "navidrome-lan",
                {"endpoint": "http://192.168.1.50:4533", "username": "santi", "password": "supersecret"},
                base_dir=ext_root,
            )
            self.assertEqual(load_extension_credentials("navidrome-lan", base_dir=ext_root)["username"], "santi")

            resolver = ExtensionStreamResolver(base_dir=ext_root)
            with httpx.Client(transport=httpx.MockTransport(_handler)) as client:
                probe = resolver.probe_extension(list_installed_extensions(ext_root)[0], client=client)
                self.assertEqual(len(probe), 1)
                self.assertTrue(probe[0]["ok"])

                resolved = resolver.resolve_track(_sample_track(isrc=""), quality="lossless", client=client)
                assert resolved is not None
                self.assertIn("/rest/stream.view?", resolved.url)
                self.assertIn("id=s42", resolved.url)
                self.assertIn("format=raw", resolved.url)
                self.assertTrue(resolved.lossless)
                self.assertEqual(resolved.asr, 44100)
                self.assertEqual(resolved.bit_depth, 16)
                self.assertEqual(resolved.abr, 980)

    def test_external_bitchord_format_addon_url_auth_check_and_personal_server_helper(self) -> None:
        from services.audio_extensions import install_opensubsonic_server

        def _handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            # 1) Addon con bitchordAuth=true debe rechazarse con aviso claro
            if path == "/locked/manifest.json":
                return httpx.Response(
                    200,
                    json={
                        "id": "com.bitchord.locked",
                        "name": "Locked Addon",
                        "version": "1.0.0",
                        "resources": ["search", "stream"],
                        "bitchordAuth": True,
                    },
                )
            # 2) Addon abierto estilo bitchord-selfhosted-addon (pegando URL base sin /manifest.json)
            if path == "/plex-1/secret/manifest.json":
                return httpx.Response(
                    200,
                    json={
                        "id": "app.bitchord-selfhosted-addon.plex-1",
                        "name": "Mi Plex Lossless",
                        "version": "0.6.0",
                        "description": "Your Plex music library",
                        "resources": ["search", "stream"],
                        "types": ["track"],
                        "contentType": "music",
                        "bitchordAuth": False,
                    },
                )
            if path == "/plex-1/secret/search":
                return httpx.Response(
                    200,
                    json={
                        "tracks": [
                            {
                                "id": "5820",
                                "title": "Instant Crush",
                                "artist": "Daft Punk",
                                "album": "Random Access Memories",
                                "duration": 240,
                                "format": "flac",
                                "audioQuality": "LOSSLESS",
                            }
                        ]
                    },
                )
            if path == "/plex-1/secret/stream/5820":
                return httpx.Response(
                    200,
                    json={
                        "url": "https://addon.example.test/plex-1/secret/file/5820",
                        "format": "flac",
                        "quality": "lossless 24-bit 96kHz",
                        "codec": "flac",
                        "container": "flac",
                        "manifest": "none",
                        "sampleRate": 96000,
                        "bitDepth": 24,
                        "bitrate": 2840000,
                    },
                )
            if path == "/plex-1/secret/file/5820":
                return httpx.Response(200, headers={"Content-Type": "audio/flac"})
            return httpx.Response(404)

        transport = httpx.MockTransport(_handler)
        with tempfile.TemporaryDirectory() as tmp:
            ext_root = Path(tmp) / "extensions"

            # Addon exclusivo de BitChord oficial -> rechazado explícitamente
            locked_res = asyncio.run(
                install_extension_from_url(
                    "https://addon.example.test/locked",
                    transport=transport,
                    base_dir=ext_root,
                )
            )
            self.assertFalse(locked_res.ok)
            self.assertIn("bitchordAuth", locked_res.error)

            # Pegar dirección base del addon -> resuelve /manifest.json, busca y reproduce FLAC 24/96
            ok_res = asyncio.run(
                install_extension_from_url(
                    "https://addon.example.test/plex-1/secret",
                    transport=transport,
                    base_dir=ext_root,
                )
            )
            self.assertTrue(ok_res.ok, ok_res.error)
            assert ok_res.manifest is not None
            self.assertEqual(ok_res.manifest.name, "Mi Plex Lossless")
            self.assertEqual(ok_res.manifest.endpoints, ("https://addon.example.test/plex-1/secret",))

            resolver = ExtensionStreamResolver(base_dir=ext_root)
            with httpx.Client(transport=transport) as client:
                resolved = resolver.resolve_track(_sample_track(isrc=""), quality="lossless", client=client)
                assert resolved is not None
                self.assertTrue(resolved.lossless)
                self.assertEqual(resolved.asr, 96000)
                self.assertEqual(resolved.bit_depth, 24)
                self.assertEqual(resolved.abr, 2840)
                playable = build_stream_playable_track(
                    resolved.url, _sample_track(), resolved.to_stream_info(requested_quality="lossless")
                )
                assert playable is not None
                self.assertEqual(playable.badge_text, "FLAC · LOSSLESS")

            # Opción secundaria: servidor personal Navidrome en 1 paso
            sub_res = install_opensubsonic_server(
                name="Casa Navidrome",
                endpoint="http://192.168.1.50:4533",
                username="santi",
                password="secret",
                base_dir=ext_root,
            )
            self.assertTrue(sub_res.ok, sub_res.error)
            assert sub_res.manifest is not None
            self.assertEqual(sub_res.manifest.protocol, "opensubsonic")


if __name__ == "__main__":
    unittest.main()
