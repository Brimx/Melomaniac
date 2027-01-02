"""Contratos de Flow con catálogo, ejecuciones y radio simulados."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from core.listening import EndReason, ExternalListen, ListenEvent
from core.models import Track
from core.music_identity import recording_ref, source_ref
from core.flow import FLOW_MAX_PER_ALBUM, FLOW_MAX_PER_ARTIST, FLOW_SHELF_SIZE
from engine.flow import AcousticFeatures, listening_weight, shuffle_indices
from services import settings_store
from services.flow import FlowService

NOW = datetime(2026, 12, 17, 12, tzinfo=timezone.utc)


def track(id_, artist="Origen", *, album="Disco", genre="synthwave", **kw):
    return Track(
        id_, kw.pop("name", id_), artist, album, "", "", kw.pop("platform", "Spotify"),
        duration_ms=kw.pop("duration_ms", 100_000), genre=genre, **kw,
    )


def listen(item, event_id="ev", *, at=NOW, played=40_000, covered=40_000,
           reason=EndReason.NATURAL, quality="measured", source="local", **fields):
    event = ListenEvent(
        event_id=event_id, attempt_id=event_id, recording_ref=recording_ref(item),
        source_ref=source_ref(item), started_at_utc=at, ended_at_utc=at + timedelta(seconds=90),
        offset_min=fields.pop("offset_min", 0), title=item.name, artist=item.artist,
        album=item.album, genre=item.genre, isrc=item.isrc or "", played_ms=played,
        covered_ms=covered, duration_ms=item.duration_ms, end_reason=reason, quality=quality,
    )
    return {**event.to_dict(), "source": source, "counted": event.counted, **fields}


class TestFlow(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.service = FlowService(Path(folder) / "feedback.json")

    def test_personal_and_discovery_require_content_and_affinity(self):
        seed = track("favorito", isrc="GBABC2612345")
        copy = track("same", isrc=seed.isrc, platform="Apple Music")
        new_album = track("nuevo", album="Nuevo")
        fresh = track("afín", "Otro", album="Distinto")
        broad = track("genérico", "Sin vínculo", genre="rock")
        candidates = [copy, new_album, broad, fresh, broad]
        self.assertFalse(self.service.build(candidates, now=NOW).songs)
        catalog = self.service.catalog(candidates, favorites=[seed], now=NOW)
        flow = catalog.build()
        self.assertEqual([row.track for row in flow.songs], [new_album, fresh])
        self.assertEqual([row.reason.code for row in flow.songs], ["artist", "style"])
        self.assertEqual(flow.songs[1].reason.reference, seed)
        self.assertEqual(flow.songs, catalog.station("discovery"))
        self.assertIn(recording_ref(seed), [recording_ref(row.track) for row in catalog.station("personal")])
        self.assertEqual({row.label for row in flow.artists}, {"Origen", "Otro"})
        self.assertEqual({row.label for row in flow.albums}, {"Nuevo", "Distinto"})
        self.assertEqual(flow, self.service.build(reversed(candidates), favorites=[seed], now=NOW))
        empty = self.service.station("discovery", [copy], favorites=[seed], now=NOW)
        self.assertEqual(empty, ())

    def test_flow_mix_changes_station_composition_and_keeps_discovery_new(self):
        known = [track(f"known{i}", f"Origen {i}") for i in range(6)]
        familiar = [track(f"familiar{i}", f"Origen {i}") for i in range(6)]
        exploratory = [track(f"new{i}", f"Otro {i}", album="Otro") for i in range(6)]
        catalog = self.service.catalog([*familiar, *exploratory], favorites=known, now=NOW)
        buckets = {item.id: index for index, bucket in enumerate((known, familiar, exploratory)) for item in bucket}
        for mix, expected in (
            ("familiar", (3, 2, 1)), ("balanced", (2, 2, 2)), ("exploratory", (1, 1, 4)),
        ):
            with self.subTest(mix=mix):
                personal = catalog.station("personal", 6, mix=mix)
                counts = Counter(buckets[item.track.id] for item in personal)
                self.assertEqual(tuple(counts[i] for i in range(3)), expected)
                discovery = catalog.station("discovery", 6, mix=mix)
                self.assertEqual(discovery, catalog.build(6, mix=mix).songs)
                self.assertTrue(all(buckets[item.track.id] != 0 for item in discovery))
                self.assertEqual(len(catalog.station("discovery", 25, mix=mix)), 12)
        self.assertIn(catalog.build(1, mix="familiar").songs[0].track, familiar)
        self.assertIn(catalog.build(1, mix="exploratory").songs[0].track, exploratory)

    def test_discovery_mix_ratios_and_replacement(self):
        known = [track(f"favorite{i}", f"Origen {i}") for i in range(20)]
        same = [track(f"same{i}", f"Origen {i % 20}", album=f"Disco {i}") for i in range(40)]
        other = [track(f"new{i}", f"Artist {i}") for i in range(40)]
        catalog = self.service.catalog(same + other, favorites=known, now=NOW)
        previous = frozenset()
        for mix, expected in (("balanced", 10), ("familiar", 4), ("exploratory", 16)):
            songs = catalog.build(20, mix=mix, previous=previous).songs
            self.assertEqual(sum(not s.track.artist.startswith("Origen") for s in songs), expected)
            refs = frozenset(recording_ref(s.track) for s in songs)
            self.assertEqual(len(refs), 20)
            self.assertTrue(previous.isdisjoint(refs))
            previous = refs

    def test_artist_essentials_require_coverage_and_spread_albums(self):
        from core.flow import artist_essentials
        a, b, c = track("a"), track("b"), track("c", album="Otro")
        self.assertFalse(artist_essentials([a, a, b]))
        self.assertEqual(artist_essentials([a, a, b, c]), [a, c, b])

    def test_radio_seeds_use_listening_and_cover_different_styles(self):
        from core.flow import discovery_seeds
        heard = track("listen", "Oído", genre="reggae")
        favorites = [track(str(i), f"Grupo {i}", genre=style)
                     for i, style in enumerate(["metal", "metal", "salsa", "dance", "country", "jazz"])]
        profile = self.service.catalog([heard], favorites=favorites, listens=[listen(heard)], now=NOW).profile
        seeds = discovery_seeds(profile)
        self.assertEqual(seeds[0].artist, "Oído")
        self.assertEqual(len({item.genre for item in seeds}), 4)
        self.assertNotEqual(seeds, discovery_seeds(profile, 1))
        self.assertNotEqual(seeds, discovery_seeds(profile, mix="familiar"))
        self.assertNotEqual(seeds, discovery_seeds(profile, mix="exploratory"))

    def test_optional_local_sound_guides_seed_diversity(self):
        from core.flow import discovery_seeds
        favorites = [track(str(i), f"Grupo {i}", source_path=f"/music/{i}.flac") for i in range(4)]
        profile = self.service.catalog([], favorites=favorites, now=NOW).profile
        different = profile.affinities[-1].track.id
        def sound(item):
            return AcousticFeatures("pilot", (float(item.id == different),))
        self.assertEqual(discovery_seeds(profile, limit=2, describe=sound)[1].id, different)

    def test_album_and_song_shelves_spread_artists(self):
        favorites = [track("seed", "Referencia")]
        pool = [track(str(i), "Frecuente", album=f"Disco {i}") for i in range(9)]
        pool += [track("new", "Otro", album="Álbum"), track("alt", "Otro", album="Álbum", release_date="2020")]
        result = self.service.build(pool, favorites=favorites, now=NOW)
        self.assertEqual(len({i.track.artist for i in result.songs[:2]}), 2)
        self.assertEqual(len({g.representative.track.artist for g in result.albums[:2]}), 2)
        self.assertEqual(len(result.albums), 10)
        pool = [track(str(i), f"Artist {i}", album=f"Album {i}") for i in range(20)]
        result = self.service.build(pool, favorites=favorites, now=NOW)
        self.assertTrue({a.label for a in result.artists[:8]}.isdisjoint(
            a.representative.track.artist for a in result.albums[:8]
        ))

    def test_flow_mix_preference_round_trips(self):
        path = self.service.feedback_path.with_name("settings.json")
        with mock.patch.multiple(settings_store, SETTINGS_JSON=path, _CACHE=None, _LISTENERS=[]):
            self.assertEqual(settings_store.get_flow_mix(), "balanced")
            settings_store.set_flow_mix("exploratory")
            settings_store._CACHE = None
            self.assertEqual(settings_store.get_flow_mix(), "exploratory")
            settings_store.set_flow_mix("invalid")
            self.assertEqual(settings_store.get_flow_mix(), "balanced")

    def test_feedback_persists_and_can_be_reversed(self):
        seed, candidate = track("favorito"), track("nuevo")
        baseline = self.service.build([candidate], favorites=[seed], now=NOW)
        self.assertTrue(self.service.set_feedback("hidden", candidate))
        self.assertFalse(self.service.set_feedback("hidden", candidate))
        hidden = FlowService(self.service.feedback_path).build([candidate], favorites=[seed], now=NOW)
        self.assertEqual(hidden.profile, baseline.profile)
        self.assertFalse(hidden.songs)
        self.service.set_feedback("hidden", candidate, active=False)
        self.service.set_feedback("rejected", seed)
        rejected = self.service.build([candidate], favorites=[seed], now=NOW)
        self.assertFalse(rejected.profile.affinities)
        self.service.set_feedback("rejected", seed, active=False)
        self.assertEqual(baseline, self.service.build([candidate], favorites=[seed], now=NOW))
        self.assertTrue(self.service.set_artist_seed(candidate.artist))
        self.assertEqual(self.service.build([candidate], now=NOW).songs[0].track, candidate)
        self.assertTrue(self.service.set_artist_seed(candidate.artist, active=False))
        self.assertFalse(self.service.build([candidate], now=NOW).songs)

    def test_listening_weights_require_independent_eligible_skips(self):
        item = track("referencia")
        favorite_weight = lambda events: self.service.build(
            [item], favorites=[item], listens=events, now=NOW,
        ).profile.affinities[0].weight
        skip = lambda ident, played=29_999, **kw: listen(
            item, ident, played=played, covered=played, reason=EndReason.NEXT, **kw,
        )
        self.assertEqual(favorite_weight([skip("one"), skip("one")]), 3.0)
        self.assertEqual(favorite_weight([skip("one"), skip("two")]), 2.75)
        self.assertEqual(favorite_weight([skip("one"), skip("two", quality="partial")]), 3.0)
        self.assertGreater(favorite_weight([skip("one"), skip("two", 30_000)]), 3.0)
        self.assertEqual(favorite_weight([
            skip("one"), skip("two"), skip("three"), skip("four"),
        ]), 2.5)
        self.assertGreater(
            favorite_weight([listen(item, covered=80_001)]),
            favorite_weight([listen(item, covered=80_000)]),
        )
        self.assertEqual(
            favorite_weight([listen(item, covered=80_000)]),
            favorite_weight([listen(item, covered=60_000)]),
        )
        short = track("corta", duration_ms=25_000)
        self.assertTrue(listen(short, played=15_000, covered=15_000)["counted"])
        self.assertEqual(listening_weight(0), 1.0)
        self.assertAlmostEqual(listening_weight(180), 0.75 / 2 + 0.25 * 2 ** (-180 / 14))

    def test_imported_listens_and_aliases_preserve_source(self):
        seed, candidate = track("origen"), track("candidato")
        external = ExternalListen(
            "listenbrainz", "account", "other-ref", NOW, source_event_id="row",
            title=seed.name, artist=seed.artist, album=seed.album,
        ).to_dict()
        flow = self.service.build(
            [seed, candidate], listens=[external, external], now=NOW,
            recording_aliases={"other-ref": recording_ref(seed)},
        )
        self.assertEqual(flow.profile.source_counts, (("listenbrainz", 1),))
        self.assertEqual(flow.profile.known_recordings, frozenset({recording_ref(seed)}))
        self.assertEqual([row.track for row in flow.songs], [candidate])
        self.assertEqual(flow.songs[0].reason.sources, ("listenbrainz",))
        before = self.service.build([seed, candidate], now=NOW)
        self.assertEqual(before.songs, ())

    def test_many_repeats_in_one_day_do_not_dominate_consistent_plays(self):
        daily = track("habitual", "A")
        burst = track("racha", "B")
        burst_events = [
            listen(burst, f"burst-{i}", at=NOW - timedelta(minutes=i))
            for i in range(100)
        ]
        daily_events = [
            listen(daily, f"daily-{i}", at=NOW - timedelta(days=i))
            for i in range(10)
        ]
        rows = [*burst_events, *daily_events]
        forward = self.service.build([daily, burst], listens=rows, now=NOW)
        self.assertEqual(forward, self.service.build([burst, daily], listens=reversed(rows), now=NOW))
        self.assertEqual(forward.profile.affinities[0].track, daily)
        self.assertLess(forward.profile.affinities[1].weight, 3.01)

    def test_rotation_uses_listening_days_and_releases_use_verified_catalog_dates(self):
        old, new = track("anterior"), track("nuevo", album="Nuevo", release_date="2026-12-01")
        reissue = track("otra", album="Reissue", release_date=new.release_date)
        unverified = track("sin fecha acreditada", album="Archivo", platform="local", release_date=new.release_date)
        first = NOW.replace(hour=4, minute=0)
        second = NOW.replace(hour=6, minute=0)
        history = [listen(old, "one", at=first, offset_min=-300), listen(old, "two", at=second, offset_min=-300)]
        result = self.service.build([old, new, reissue, unverified], listens=history, now=NOW)
        self.assertEqual(result.profile.listening_days, 2)
        self.assertEqual([row.track for row in result.rotation], [old])
        self.assertEqual([row.label for row in result.new_releases], ["Nuevo"])
        self.assertEqual(self.service.build([old], listens=history[:1], now=NOW).rotation, ())

    def test_content_requires_compatible_acoustic_descriptors_or_music_metadata(self):
        seed, candidate = track("seed", "A", genre="rock"), track("cand", "B", genre="rock")
        features = AcousticFeatures("v1", (0.2, 0.3, 0.4))
        refs = {recording_ref(seed): features, recording_ref(candidate): AcousticFeatures("v2", features.values)}
        result = self.service.build([candidate], seeds=[seed], acoustics=refs, now=NOW)
        self.assertFalse(result.songs)
        refs[recording_ref(candidate)] = features
        solution = self.service.build([candidate], seeds=[seed], acoustics=refs, now=NOW)
        self.assertEqual(solution.songs[0].reason.code, "acoustic")

    def test_library_tracks_feed_the_profile_but_are_not_recommended(self):
        seed = track("semilla", "Semilla")
        owned = track("propia", "Semilla", album="Propio")
        external = track("externa", "Otro", album="Nuevo")
        excluded = {recording_ref(seed), recording_ref(owned)}
        catalog = self.service.catalog([owned], favorites=[seed], exclude=excluded, now=NOW)
        self.assertTrue(catalog.profile.affinities)
        self.assertEqual(catalog.build().songs, ())
        expanded = self.service.catalog(
            [owned, external], favorites=[seed], exclude=excluded,
            artist_refs={recording_ref(external): "REL"},
            related={"REL": "semilla"}, now=NOW,
        )
        songs = [song.track for song in expanded.build().songs]
        self.assertNotIn(owned, songs)
        self.assertIn(external, songs)

    def test_library_exclusion_matches_cross_provider_recordings_and_whole_albums(self):
        seed = track("seed", album="Semilla")
        owned = [
            track("local", "ORIGEN", name="Tema (Estudio)", album="Álbum", platform="local"),
            track("same-id", name="Título anterior", isrc="GBABC2612345"),
        ]
        copies = [
            track("other-id", name="tema – estudio", album="Álbum", platform="Apple Music"),
            track("same-id", name="Título actualizado", isrc="GBABC2612346"),
            track("new-id", "Origen II", name="Otro nombre", isrc="GB-ABC-26-12345"),
        ]
        version = track("live", name="Tema (En vivo)", album="En vivo", release_date="2026-12-10")
        other_track = track("album-track", album="álbum", release_date="2026-12-10")
        new_artist = track("fresh", "Otro", album="Álbum", release_date="2026-12-10")
        catalog = self.service.catalog(
            [*copies, version, other_track, new_artist], favorites=[seed],
            library_tracks=iter(owned), exclude=[recording_ref(seed)], now=NOW,
        )
        for mix in ("familiar", "balanced", "exploratory"):
            with self.subTest(mix=mix):
                flow = catalog.build(mix=mix)
                self.assertEqual({row.track.id for row in flow.songs}, {"live", "album-track", "fresh"})
                self.assertEqual({group.representative.track.id for group in flow.albums}, {"live", "fresh"})
                self.assertEqual({group.representative.track.id for group in flow.new_releases}, {"live", "fresh"})
                self.assertEqual(catalog.station("personal", mix=mix), flow.songs)
        self.assertEqual({row.track.id for row in catalog.artist_station("Origen")}, {"live", "album-track"})

    def test_playlist_weights_skip_favorites_and_rejected_recordings(self):
        favorite, playlist, rejected = (track(key) for key in ("favorite", "playlist", "rejected"))
        duplicate = track("duplicate", name=favorite.name, platform="Apple Music")
        self.service.set_feedback("rejected", rejected)
        profile = self.service.catalog(
            [], favorites=[favorite], library_tracks=[playlist, rejected, duplicate],
            playlist_weights={recording_ref(favorite): 1, recording_ref(playlist): 0.5,
                              recording_ref(rejected): 1, recording_ref(duplicate): 1}, now=NOW,
        ).profile
        self.assertEqual([(item.track.id, item.weight, item.sources) for item in profile.affinities],
                         [("favorite", 3.0, ("favorite",)), ("playlist", 0.5, ("playlist",))])

    def test_related_artist_candidates_inherit_seed_affinity(self):
        seed = track("semilla", "Semilla")
        related_track = track("nueva", "Relacionado", album="Otro", genre="")
        refs = {recording_ref(related_track): "REL-1"}
        self.assertFalse(self.service.catalog([related_track], favorites=[seed], now=NOW).build().songs)
        for artist_refs, related in ((refs, "REL-1"), ({}, "relacionado")):
            catalog = self.service.catalog([related_track], favorites=[seed], artist_refs=artist_refs,
                                           related={related: "semilla"}, now=NOW)
            song, = catalog.build().songs
            self.assertEqual(song.track, related_track)
            self.assertEqual(song.reason.code, "related")
            self.assertEqual(song.reason.evidence, seed.artist)

    def test_artist_station_requires_resolved_homonym_if_ids_conflict(self):
        first, second = track("uno"), track("dos")
        ids = {recording_ref(first): "ID-1", recording_ref(second): "ID-2"}
        catalog = self.service.catalog([first, second], artist_refs=ids, now=NOW)
        self.assertEqual(catalog.artist_station(first.artist), ())
        self.assertEqual([row.track for row in catalog.artist_station(first.artist, artist_ref="ID-2")], [second])

    def test_radio_expands_catalog_once_and_stale_results_are_discarded(self):
        seed, valid = track("origen"), track("afín", "Otro")
        suggestion = track("sin peso colectivo", "Artista nuevo", genre="")
        with mock.patch("services.radio.get_radio_candidates", return_value=[suggestion, valid, suggestion]) as fetch:
            candidates = self.service.online_candidates(seed)
            catalog = self.service.catalog(candidates, favorites=[seed], now=NOW)
            for _ in range(10):
                self.assertEqual(catalog.build().songs[0].track, valid)
                self.assertEqual(catalog.station("discovery"), catalog.build().songs)
            fetch.assert_called_once_with(seed, webpage_url="")
        with mock.patch("services.radio.get_radio_candidates", return_value=[valid]):
            gate = mock.Mock(side_effect=[True, False])
            self.assertEqual(self.service.online_candidates(seed, still_current=gate), ())
        def change_feedback(*args, **kwargs):
            self.service.set_feedback("hidden", valid)
            return [valid]
        with mock.patch("services.radio.get_radio_candidates", side_effect=change_feedback):
            self.assertEqual(self.service.online_candidates(seed), ())

    def test_smart_shuffle_preserves_manual_prefix_and_occurrences(self):
        current = track("actual")
        first, second, third = track("uno"), track("dos", "Otro"), track("tres", "Tercero")
        initial = [first, third, first, second, third, second]
        result = self.service.smart_shuffle(initial, current=current, manual_count=1, now=NOW)
        self.assertIs(result[0], first)
        self.assertEqual(Counter(id(item) for item in result), Counter(id(item) for item in initial))
        self.assertFalse(any(a.artist == b.artist for a, b in zip(result, result[1:])))
        for count in range(1, 7):
            for artists in product("ABC", repeat=count):
                counts = Counter(artists)
                for previous in (None, "A"):
                    order = shuffle_indices(list(artists), list(range(count)), previous)
                    self.assertEqual(sorted(order), list(range(count)))
                    if max(counts.values()) <= (count + 1) // 2 and counts[previous] <= count // 2:
                        played = [previous, *(artists[index] for index in order)]
                        self.assertFalse(any(a == b for a, b in zip(played, played[1:])))

    def test_feedback_v1_without_excluded_artists_remains_compatible(self):
        import json

        self.service.feedback_path.write_text(
            json.dumps({"version": 1, "hidden": ["h1"], "rejected": [], "artist_seeds": ["S"]}),
            encoding="utf-8",
        )
        fb = self.service.feedback()
        self.assertEqual(fb.hidden, frozenset({"h1"}))
        self.assertEqual(fb.artist_seeds, frozenset({"S"}))
        self.assertEqual(fb.excluded_artists, frozenset())

    def test_excluded_artist_is_omitted_from_profile_seeds_and_recommendations(self):
        banned = track("b1", "Bloqueado", genre="synthwave")
        banned_new = track("b2", "Bloqueado", album="Otro", genre="synthwave")
        kept = track("k1", "Permitido", genre="synthwave")
        kept_new = track("k2", "Permitido", album="Otro", genre="synthwave")

        self.assertTrue(self.service.set_artist_seed("Bloqueado", active=True))
        self.assertTrue(self.service.set_artist_excluded("  bloqueado  ", active=True))
        self.assertFalse(self.service.set_artist_excluded("BLOQUEADO", active=True))
        self.assertEqual(self.service.feedback().excluded_artists, frozenset({"bloqueado"}))

        catalog = self.service.catalog(
            [banned_new, kept_new],
            favorites=[banned, kept],
            listens=[listen(banned, "e1", at=NOW - timedelta(days=1)), listen(banned, "e2", at=NOW)],
            now=NOW,
        )
        self.assertNotIn("bloqueado", {a.track.artist.casefold() for a in catalog.profile.affinities})
        result = catalog.build()
        self.assertEqual([item.track for item in result.songs], [kept_new])
        self.assertEqual(result.rotation, ())
        self.assertEqual(catalog.artist_station("Bloqueado"), ())

        self.assertTrue(self.service.set_artist_excluded("Bloqueado", active=False))
        self.assertEqual(self.service.feedback().excluded_artists, frozenset())

    def test_clear_track_feedback_restores_hidden_and_rejected(self):
        a = track("a")
        b = track("b")
        self.service.set_feedback("hidden", a, active=True)
        self.service.set_feedback("rejected", b, active=True)
        self.assertEqual(self.service.clear_track_feedback(), 2)
        fb = self.service.feedback()
        self.assertEqual(fb.hidden, frozenset())
        self.assertEqual(fb.rejected, frozenset())
        self.assertEqual(self.service.clear_track_feedback(), 0)

    def test_insights_catalog_respects_flow_sources_and_keeps_exclusions(self):
        from core.insights import MusicInsights
        from core.jobs import JobJournal

        folder = Path(self.enterContext(TemporaryDirectory()))
        settings_path = folder / "settings.json"
        fav = track("fav", "FavArtist", platform="YouTube Music")
        pl = track("pl", "PlArtist", platform="YouTube Music")
        local_t = track("loc", "LocalArtist", platform="local")
        local_event = ListenEvent(
            event_id="ev1", attempt_id="ev1", recording_ref=recording_ref(local_t),
            source_ref=source_ref(local_t), started_at_utc=NOW - timedelta(minutes=5),
            ended_at_utc=NOW - timedelta(minutes=1), offset_min=0, title=local_t.name,
            artist=local_t.artist, album=local_t.album, genre=local_t.genre, isrc="",
            played_ms=60_000, covered_ms=60_000, duration_ms=100_000,
            end_reason=EndReason.NATURAL, quality="measured",
        )
        journal = JobJournal(folder / "jobs.sqlite")
        insights = MusicInsights(journal)
        insights.flow = self.service

        with (
            mock.patch.object(settings_store, "SETTINGS_JSON", settings_path),
            mock.patch("services.authentication.CONFIG_DIR", folder),
            mock.patch("core.insights.favorites_store.favorite_tracks_for_flow", return_value=[fav]),
            mock.patch("core.insights.favorites_store.favorite_tracks_for_exclusion", return_value=[fav]),
            mock.patch("core.insights.library_collections", side_effect=lambda **kw: (
                kw["library_tracks"].append(pl) if kw.get("library_tracks") is not None else None,
                kw["playlist_weights"].__setitem__(recording_ref(pl), 1.0) if kw.get("playlist_weights") is not None else None,
                ([mock.Mock(tracks=(pl,))], set()),
            )[2]),
            mock.patch.object(insights, "_events", return_value=[local_event]),
        ):
            self.assertEqual(
                settings_store.get_flow_sources(),
                {"local_listening": True, "favorites": True, "playlists": True, "statsfm": True},
            )
            full_artists = {a.track.artist for a in insights.catalog(now=NOW).profile.affinities}
            self.assertEqual(full_artists, {"FavArtist", "PlArtist", "LocalArtist"})

            settings_store.set_flow_source("favorites", False)
            settings_store.set_flow_source("playlists", False)
            settings_store.set_flow_source("local_listening", False)
            empty_cat = insights.catalog(candidates=[fav, pl], now=NOW)
            self.assertEqual(empty_cat.profile.affinities, ())
            self.assertEqual(empty_cat.build().songs, ())

            with self.assertRaises(ValueError):
                settings_store.set_flow_source("invalid", True)


class TestFlowVariety(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.service = FlowService(Path(folder) / "feedback.json")
        self.favorite = track("favorito", album="Propio")

    def catalog(self, candidates, **kw):
        kw.setdefault("favorites", [self.favorite])
        kw.setdefault("library_tracks", kw["favorites"])
        return self.service.catalog(candidates, now=NOW, **kw)

    def others(self, count):
        return [track(f"otra{i}", f"Banda {i}", album=f"LP {i}") for i in range(count)]

    def test_caps_per_artist_and_album_while_others_exist(self):
        same = [track(f"mia{i}", album=f"Disco {i // 5}") for i in range(20)]
        catalog = self.catalog(same + self.others(30))
        for mix in ("familiar", "balanced", "exploratory"):
            songs = [row.track for row in catalog.build(mix=mix).songs]
            self.assertEqual(len(songs), 25)
            self.assertEqual(sum(t.artist == "Origen" for t in songs), FLOW_MAX_PER_ARTIST)
        mine = [t for t in songs if t.artist == "Origen"]
        self.assertEqual(len({t.album for t in mine}), FLOW_MAX_PER_ARTIST)

    def test_album_cap_and_affinity_order(self):
        disc = [track(f"c{i}", "Solista", album="Único") for i in range(5)]
        songs = self.catalog(disc + self.others(15)).build().songs
        self.assertEqual(sum(row.track.album == "Único" for row in songs), FLOW_MAX_PER_ALBUM)
        self.assertEqual([row.score for row in songs], sorted((row.score for row in songs), reverse=True))

    def test_without_alternatives_repeats_only_up_to_a_shelf(self):
        same = [track(f"mia{i}", album=f"Disco {i}") for i in range(30)]
        self.assertEqual(len(self.catalog(same).build().songs), FLOW_SHELF_SIZE)
        short = self.catalog(same[:7] + self.others(2)).build().songs
        self.assertEqual(len(short), 9)
        # La estación de un artista no lleva tope.
        self.assertEqual(len(self.catalog(same).artist_station("Origen")), 25)

    def test_replacement_keeps_positions_and_changes_artist_and_album(self):
        pool = [track(f"mia{i}", album=f"Disco {i}") for i in range(6)] + self.others(30)
        before = self.catalog(pool).build().songs
        for position, removed in enumerate(before):
            owned = [self.favorite, removed.track]
            after = self.catalog(pool, library_tracks=owned).build(keep=before).songs
            self.assertEqual(len(after), len(before))
            new = after[position].track
            self.assertNotIn(new, [row.track for row in before])
            self.assertNotEqual(new.artist, removed.track.artist)
            self.assertNotEqual(new.album, removed.track.album)
            self.assertEqual(
                [row.track for i, row in enumerate(after) if i != position],
                [row.track for i, row in enumerate(before) if i != position],
            )

    def test_replacement_survives_a_different_pool_and_honours_feedback(self):
        before = self.catalog(self.others(6)).build().songs
        self.service.set_feedback("rejected", before[1].track)
        self.service.set_artist_excluded(before[2].track.artist)
        after = self.catalog([track("nueva", "Reciente", album="Hoy")]).build(keep=before).songs
        kept = [before[i].track for i in (0, 3, 4, 5)]
        self.assertEqual([after[i].track for i in (0, 2, 3, 4)], kept)
        self.assertEqual(after[1].track.name, "nueva")
        self.assertEqual(len(after), 5)

    def test_completion_shelf_lists_one_card_per_started_album(self):
        owned = [self.favorite, track("tengo", "Solista", album="Empezado")]
        missing = [track("falta1", "Solista", album="Empezado"), track("falta2", "Solista", album="Empezado")]
        other = track("ajena", "Solista", album="Sin empezar")
        catalog = self.catalog([*missing, other], favorites=owned)
        result = catalog.build()
        self.assertEqual([group.label for group in result.completions], ["Empezado"])
        self.assertEqual([group.label for group in result.albums], ["Sin empezar"])
        self.assertEqual(self.catalog([other]).build().completions, ())
        for rejected in missing:
            self.service.set_feedback("hidden", rejected)
        self.assertEqual(self.catalog(missing, favorites=owned).build().completions, ())
        self.service.clear_track_feedback()
        self.service.set_album_excluded("Empezado", "Solista")
        self.assertEqual(self.catalog(missing, favorites=owned).build().completions, ())

    def test_completion_knows_playlist_tracks_and_only_offers_missing_ones(self):
        from_playlist = track("playlist", "Solista", album="Empezado")
        missing = track("falta", "Solista", album="Empezado")
        other = track("otra", "Solista", album="Otro")
        catalog = self.catalog(
            [from_playlist, missing, other],
            library_tracks=[self.favorite, from_playlist],
        )
        result = catalog.build()
        self.assertEqual([group.label for group in result.completions], ["Empezado"])
        self.assertEqual(result.completions[0].representative.track, missing)
        self.assertNotIn(from_playlist, [group.representative.track for group in result.completions])

