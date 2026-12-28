"""Pruebas unitarias para badge dinámico de streaming, tema del sistema e importación de archivos."""

from __future__ import annotations

import asyncio
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from core.models import Track
from core.playback import build_stream_playable_track
from engine import local_manifests
from engine.download_search import _pick_innertube_audio
from services.library_state import LibraryState
from ui.player.now_playing_scene import NowPlayingScene
from ui.theme import tokens


class TestStreamBadgeThemeAndFileImport(unittest.TestCase):
    def _track(self) -> Track:
        return Track(
            id="t1",
            name="Es Épico",
            artist="Canserbero",
            album="Muerte",
            duration="6:01",
            img_url="",
            platform="Spotify",
            duration_ms=361_000,
            isrc="USRC12345678",
        )

    def test_system_theme_resolves_light_and_dark_from_override(self) -> None:
        try:
            tokens.set_platform_brightness_override("light")
            self.assertEqual(tokens.resolve_effective_theme("system", page=SimpleNamespace()), "washi")
            tokens.set_platform_brightness_override("dark")
            self.assertEqual(tokens.resolve_effective_theme("system", page=SimpleNamespace()), "sala")
            self.assertEqual(
                tokens.resolve_effective_theme("system", page=SimpleNamespace(), brightness="light"),
                "washi",
            )
            # El evento más reciente gana al valor con el que arrancó la página.
            tokens.set_platform_brightness_override("light")
            self.assertEqual(
                tokens.resolve_effective_theme("system", page=SimpleNamespace(platform_brightness="dark")), "washi",
            )
        finally:
            tokens.set_platform_brightness_override(None)

    def test_streaming_badge_and_tech_line_reflect_quality_and_lossless(self) -> None:
        tr = self._track()
        low = build_stream_playable_track(
            "https://cdn.example/low.m4a",
            tr,
            {"ext": "m4a", "acodec": "mp4a.40.5", "abr": 51, "asr": 44100},
        )
        hi = build_stream_playable_track(
            "https://cdn.example/hi.m4a",
            tr,
            {"ext": "m4a", "acodec": "mp4a.40.2", "abr": 131, "asr": 44100},
        )
        flac = build_stream_playable_track(
            "https://cdn.example/s1.flac",
            tr,
            {
                "ext": "flac",
                "acodec": "flac",
                "abr": 940,
                "sample_rate": 48000,
                "lossless": True,
                "provider": "lossless",
            },
        )
        assert low is not None and hi is not None and flac is not None
        self.assertEqual(low.badge_text, "M4A · HE-AAC · 51k")
        self.assertEqual(hi.badge_text, "M4A · AAC · 131k")
        self.assertEqual(flac.badge_text, "FLAC · LOSSLESS")
        self.assertEqual(flac.sample_rate, 48000)

        # Un stream con lossless=False nunca debe mostrar LOSSLESS aunque el contenedor diga flac
        not_lossless = build_stream_playable_track(
            "https://cdn.example/reenc.flac",
            tr,
            {
                "ext": "flac",
                "acodec": "flac",
                "abr": 133,
                "lossless": False,
                "requested_quality": "lossless",
                "provider": "youtube",
            },
        )
        assert not_lossless is not None
        self.assertFalse(not_lossless.lossless)
        self.assertEqual(not_lossless.requested_quality, "lossless")
        self.assertNotIn("LOSSLESS", not_lossless.badge_text)
        self.assertEqual(not_lossless.badge_text, "FLAC · 133k")

        # Streaming Opus real refleja códec, kbps y 48 kHz sin valores hardcodeados
        opus_hi = build_stream_playable_track(
            "https://cdn.example/hi.webm",
            tr,
            {
                "ext": "webm",
                "acodec": "opus",
                "abr": 133,
                "asr": 48000,
                "lossless": False,
                "provider": "youtube",
            },
        )
        assert opus_hi is not None
        self.assertEqual(opus_hi.badge_text, "WEBM · OPUS · 133k")
        opus_line = NowPlayingScene._format_tech_line(opus_hi)
        self.assertIn("WEBM · OPUS", opus_line)
        self.assertIn("133 kbps", opus_line)
        self.assertIn("48 kHz", opus_line)
        self.assertIn("Youtube", opus_line)

        low_line = NowPlayingScene._format_tech_line(low)
        flac_line = NowPlayingScene._format_tech_line(flac)
        self.assertIn("HE-AAC", low_line)
        self.assertIn("51 kbps", low_line)
        self.assertIn("44.1 kHz", low_line)
        self.assertIn("Lossless", flac_line)
        self.assertIn("48 kHz", flac_line)

        picked = _pick_innertube_audio(
            {
                "playabilityStatus": {"status": "OK"},
                "streamingData": {
                    "adaptiveFormats": [
                        {
                            "url": "https://cdn.example/a.m4a",
                            "mimeType": 'audio/mp4; codecs="mp4a.40.5"',
                            "bitrate": 51000,
                            "audioSampleRate": "44100",
                        }
                    ]
                },
            },
            quality="low",
        )
        assert picked is not None
        self.assertEqual(picked["asr"], 44100)

    def test_library_state_import_playlist_from_file_m3u8_and_csv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            m3u_file = tmp_path / "Favoritas.m3u8"
            m3u_file.write_text(
                "#EXTM3U\n"
                "#EXTINF:204,Daft Punk - Instant Crush\n"
                "Daft Punk - Instant Crush.flac\n"
                "#EXTINF:240,Justice - Genesis\n"
                "Justice - Genesis.mp3\n",
                encoding="utf-8",
            )
            csv_file = tmp_path / "Invertida.csv"
            csv_file.write_text(
                "Instant Crush - Daft Punk\nGenesis - Justice\n",
                encoding="utf-8",
            )
            manifests_dir = tmp_path / "manifests"
            st = LibraryState()
            with mock.patch.object(local_manifests, "LOCAL_PLAYLISTS_DIR", manifests_dir):
                m1 = asyncio.run(st.import_playlist_from_file(str(m3u_file), owner="Santi"))
                self.assertEqual(m1.name, "Favoritas")
                self.assertEqual(len(m1.tracks), 2)
                self.assertEqual(m1.tracks[0].artist, "Daft Punk")
                self.assertEqual(m1.tracks[0].name, "Instant Crush")

                m2 = asyncio.run(
                    st.import_playlist_from_file(
                        str(csv_file),
                        name="Mi Lista CSV",
                        order="title-artist",
                    )
                )
                self.assertEqual(m2.name, "Mi Lista CSV")
                self.assertEqual(len(m2.tracks), 2)
                self.assertEqual(m2.tracks[0].name, "Instant Crush")
                self.assertEqual(m2.tracks[0].artist, "Daft Punk")
                self.assertFalse(st.can_sync_manifest(m1.manifest_id))

                # Re-importar el mismo M3U8 con una pista nueva:
                # 1) Por defecto detecta conflicto (no mezcla en silencio)
                m3u_file.write_text(
                    "#EXTM3U\n"
                    "#EXTINF:204,Daft Punk - Instant Crush\n"
                    "Daft Punk - Instant Crush.flac\n"
                    "#EXTINF:240,Justice - Genesis\n"
                    "Justice - Genesis.mp3\n"
                    "#EXTINF:215,M83 - Midnight City\n"
                    "M83 - Midnight City.flac\n",
                    encoding="utf-8",
                )
                self.assertIsNotNone(st.find_existing_file_manifest(str(m3u_file)))
                with self.assertRaises(local_manifests.ManifestConflictError):
                    asyncio.run(st.import_playlist_from_file(str(m3u_file), owner="Santi"))

                # 2) conflict_mode="merge" añade solo la nueva
                m1_upd, added, existing_cnt, was_upd = asyncio.run(
                    st.import_playlist_from_file(str(m3u_file), owner="Santi", conflict_mode="merge")
                )
                self.assertTrue(was_upd)
                self.assertEqual(added, 1)
                self.assertEqual(existing_cnt, 2)
                self.assertEqual(len(m1_upd.tracks), 3)

                # 3) Otro archivo con el mismo nombre en otra carpeta con conflict_mode="create_new" crea copia aparte
                other_dir = tmp_path / "otra"
                other_dir.mkdir()
                other_m3u = other_dir / "Favoritas.m3u8"
                other_m3u.write_text("#EXTM3U\n#EXTINF:200,Air - La Femme d'Argent\nAir.flac\n", encoding="utf-8")
                m1_other, added_o, existing_o, was_upd_o = asyncio.run(
                    st.import_playlist_from_file(str(other_m3u), conflict_mode="create_new")
                )
                self.assertFalse(was_upd_o)
                self.assertEqual((added_o, existing_o), (1, 0))
                self.assertEqual(m1_other.name, "Favoritas (2)")
                self.assertNotEqual(m1_other.manifest_id, m1.manifest_id)

    def test_dedup_respects_different_isrcs_albums_versions_and_manual_add(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "manifests"
            intro_a = Track(
                id="id_1", name="Intro", artist="The xx", album="xx",
                duration="2:07", img_url="", platform="Spotify", isrc="GBBKS0900011",
            )
            intro_b_diff_isrc = Track(
                id="id_2", name="Intro", artist="The xx", album="xx",
                duration="2:07", img_url="", platform="Spotify", isrc="GBBKS1200099",
            )
            intro_c_diff_album = Track(
                id="id_3", name="Intro", artist="The xx", album="Coexist",
                duration="2:07", img_url="", platform="Spotify",
            )
            orig = Track(
                id="id_4", name="Song", artist="Band", album="Alb",
                duration="3:00", img_url="", platform="Spotify",
            )
            demo = Track(id="id_5", name="Song (Demo)", artist="Band", album="Alb", duration="3:00", img_url="", platform="Spotify")
            radio = Track(id="id_6", name="Song - Radio Edit", artist="Band", album="Alb", duration="3:00", img_url="", platform="Spotify")
            clean = Track(id="id_7", name="Song (Clean)", artist="Band", album="Alb", duration="3:00", img_url="", platform="Spotify")
            explicit = Track(id="id_8", name="Song (Explicit)", artist="Band", album="Alb", duration="3:00", img_url="", platform="Spotify")

            saved = local_manifests.save_local_manifest(
                platform="Spotify", playlist_id="pl_dedup", name="Dedup", tracks=[intro_a, orig], manifests_dir=mdir
            )
            updated, added = local_manifests.append_tracks_to_manifest(
                saved.manifest_id,
                [intro_b_diff_isrc, intro_c_diff_album, demo, radio, clean, explicit],
                manifests_dir=mdir,
                match_fuzzy=True,
            )
            assert updated is not None
            self.assertEqual(added, 6)

            # Añadir a mano (match_fuzzy=False): solo compara ID o ISRC
            manual_same_title = Track(
                id="id_manual_99", name="Song", artist="Band", album="Alb",
                duration="3:00", img_url="", platform="Spotify",
            )
            manual_same_isrc = Track(
                id="id_manual_dup", name="Otra cosa", artist="Otro", album="Otro",
                duration="3:00", img_url="", platform="Spotify", isrc="GBBKS0900011",
            )
            updated2, added2 = local_manifests.append_tracks_to_manifest(
                saved.manifest_id,
                [manual_same_title, manual_same_isrc],
                manifests_dir=mdir,
                match_fuzzy=False,
            )
            assert updated2 is not None
            self.assertEqual(added2, 1)
            self.assertIn("id_manual_99", [t.id for t in updated2.tracks])
            self.assertNotIn("id_manual_dup", [t.id for t in updated2.tracks])

    def test_linked_unedited_sync_reports_added_and_apple_updates_opened_manifest(self) -> None:
        from unittest.mock import AsyncMock, MagicMock
        from core.library_models import LibraryLoadState, LibrarySnapshot, PlaylistSummary
        from core.models import PlaylistMeta

        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "manifests"
            t1 = Track(id="sp_1", name="Uno", artist="Art", album="A", duration="3:00", img_url="", platform="Spotify")
            t2 = Track(id="sp_2", name="Dos", artist="Art", album="A", duration="3:00", img_url="", platform="Spotify")
            t3 = Track(id="sp_3", name="Tres", artist="Art", album="A", duration="3:00", img_url="", platform="Spotify")

            saved = local_manifests.save_local_manifest(
                platform="Spotify",
                playlist_id="pl_linked",
                name="Linked Mix",
                linked_account="acc_1",
                tracks=[t1, t2],
                manifests_dir=mdir,
            )
            st = LibraryState(service=MagicMock())
            summ = PlaylistSummary(platform="Spotify", id="pl_linked", name="Linked Mix", track_count=2)
            st._snapshots["Spotify"] = LibrarySnapshot(
                platform="Spotify", state=LibraryLoadState.READY, items=[summ], account_ref="acc_1"
            )

            async def _fake_fetch_detail(_summary, refresh=False):
                # Simula el efecto secundario real de fetch_playlist_detail -> refresh_linked_manifest
                local_manifests.refresh_linked_manifest(
                    "Spotify", "pl_linked", "acc_1", [t1, t2, t3], manifests_dir=mdir
                )
                return PlaylistMeta(name="Linked Mix", read_complete=True, source_total=3), [t1, t2, t3]

            with (
                mock.patch.object(local_manifests, "LOCAL_PLAYLISTS_DIR", mdir),
                mock.patch.object(st, "fetch_playlist_detail", side_effect=_fake_fetch_detail),
            ):
                upd, added, before_cnt = asyncio.run(st.sync_imported_manifest(saved.manifest_id))
                self.assertEqual(added, 1)
                self.assertEqual(before_cnt, 2)
                self.assertEqual(len(upd.tracks), 3)

            # Apple Music: URL con ID distinto al manifest.id actualiza el manifiesto abierto sin crear segunda copia
            am_t1 = Track(id="am_1", name="Song 1", artist="Art", album="A", duration="3:00", img_url="", platform="Apple Music")
            am_t2 = Track(id="am_2", name="Song 2", artist="Art", album="A", duration="3:00", img_url="", platform="Apple Music")
            am_saved = local_manifests.save_local_manifest(
                platform="Apple Music",
                playlist_id="p.orig_library_id",
                name="Apple Mix",
                external_url="https://music.apple.com/us/playlist/apple-mix/pl.u-different_public_id",
                tracks=[am_t1],
                manifests_dir=mdir,
            )
            svc_am = MagicMock()
            svc_am.fetch_playlist = AsyncMock(
                return_value=(PlaylistMeta(name="Apple Mix"), [am_t1, am_t2])
            )
            st_am = LibraryState(service=svc_am)
            with mock.patch.object(local_manifests, "LOCAL_PLAYLISTS_DIR", mdir):
                before_files = list(mdir.glob("*.json"))
                upd_am, added_am, prev_am = asyncio.run(st_am.sync_imported_manifest(am_saved.manifest_id))
                after_files = list(mdir.glob("*.json"))
                self.assertEqual(added_am, 1)
                self.assertEqual(prev_am, 1)
                self.assertEqual(upd_am.manifest_id, am_saved.manifest_id)
                self.assertEqual(len(after_files), len(before_files))

    def test_incremental_sync_deduplicates_id_isrc_remaster_and_preserves_remix(self) -> None:
        from unittest.mock import AsyncMock, MagicMock
        from core.models import PlaylistMeta

        with tempfile.TemporaryDirectory() as tmp:
            manifests_dir = Path(tmp) / "manifests"
            t1 = Track(
                id="sp_1", name="Natural", artist="Imagine Dragons", album="Origins",
                duration="3:09", img_url="", platform="Spotify", isrc="USUM71806694",
            )
            t2 = Track(
                id="sp_2", name="Spectre", artist="Radiohead", album="Spectre",
                duration="3:19", img_url="", platform="Spotify",
            )
            t1_same_isrc = Track(
                id="sp_1_new", name="Natural (Deluxe)", artist="Imagine Dragons", album="Origins Deluxe",
                duration="3:09", img_url="", platform="Spotify", isrc="USUM71806694",
            )
            t2_remaster = Track(
                id="sp_2_rem", name="Spectre - 2024 Remaster", artist="Radiohead", album="Spectre",
                duration="3:19", img_url="", platform="Spotify",
            )
            t1_live = Track(
                id="sp_1_live", name="Natural (Live)", artist="Imagine Dragons", album="Live",
                duration="3:30", img_url="", platform="Spotify",
            )
            t3_new = Track(
                id="sp_3", name="Brillas", artist="León Larregui", album="Solstis",
                duration="3:44", img_url="", platform="Spotify",
            )

            svc = MagicMock()
            svc.fetch_playlist = AsyncMock(
                side_effect=[
                    (PlaylistMeta(name="Mi Spotify", description=""), [t1, t2]),
                    (PlaylistMeta(name="Mi Spotify", description=""), [t1, t1_same_isrc, t2_remaster, t1_live, t3_new]),
                    (PlaylistMeta(name="Mi Spotify", description=""), [t1, t2, t1_live, t3_new]),
                ]
            )
            st = LibraryState(service=svc)
            with mock.patch.object(local_manifests, "LOCAL_PLAYLISTS_DIR", manifests_dir):
                m_init, added0, existing0, upd0 = asyncio.run(
                    st.import_or_sync_playlist_manifest(
                        "Spotify", "https://open.spotify.com/playlist/pl_alexis_1"
                    )
                )
                self.assertFalse(upd0)
                self.assertEqual((added0, existing0), (2, 0))
                self.assertTrue(st.can_sync_manifest(m_init.manifest_id))

                # Segunda importación de la misma URL: omite ID repetido, ISRC repetido y remaster,
                # pero conserva la versión Live y la canción nueva.
                m_sync, added1, existing1, upd1 = asyncio.run(
                    st.import_or_sync_playlist_manifest(
                        "Spotify", "https://open.spotify.com/playlist/pl_alexis_1"
                    )
                )
                self.assertTrue(upd1)
                self.assertEqual((added1, existing1), (2, 2))
                self.assertEqual([t.id for t in m_sync.tracks], ["sp_1", "sp_2", "sp_1_live", "sp_3"])

                # Tercera sincronización directa desde el detalle: 0 nuevas
                m_same, added2, existing2 = asyncio.run(st.sync_imported_manifest(m_init.manifest_id))
                self.assertEqual((added2, existing2), (0, 4))
                self.assertEqual(len(m_same.tracks), 4)


if __name__ == "__main__":
    unittest.main()
