"""Clásica: misma obra no es misma grabación. Pares vistos en Spotify, Apple y YouTube Music."""

import unittest
from types import SimpleNamespace

from core.models import Track
from core.music_identity import PresenceIndex
from engine.classical import classical_match
from engine.download_matching import _accept_result
from engine.match import pack_search_result
from engine.normalizer import guests_conflict


def _track(name, artist, seconds, ident="a"):
    return Track(id=ident, name=name, artist=artist, album="", duration="", img_url="",
                 platform="Spotify", duration_ms=seconds * 1000)


class ClassicalMatchTest(unittest.TestCase):
    SAME = (
        ("Tosca, Act III: \"E lucevan le stelle\"", "Franco Corelli, Orchestra dell'Accademia & Lorin Maazel", 182,
         "Puccini: Tosca / Act 3: \"E lucevan le stelle\"", "Franco Corelli, Lorin Maazel, Giacomo Puccini", 182),
        ("4 Impromptus, D. 899 (Op. 90): No. 4 in A-Flat Major. Allegretto", "Franz Schubert, Radu Lupu", 497,
         "4 Impromptus, Op. 90, D. 899: No. 4 in A-Flat: Allegretto", "Radu Lupu", 497),
        ("Symphony No. 6 in F, Op. 68: I. Erwachen heiterer Empfindungen", "Philharmonia Orchestra & Vladimir Ashkenazy", 816,
         "Symphony No. 6 in F, Op. 68: 1. Erwachen heiterer Empfindungen", "Ludwig van Beethoven, Vladimir Ashkenazy", 816),
        ("String Quartet No. 16 in F Major, Op. 135 (Version for String Orchestra): III. Lento assai",
         "Vienna Philharmonic & Leonard Bernstein", 601,
         "Beethoven: String Quartet No. 16 in F Major, Op. 135 (Arr. Bernstein for String Orchestra): III. Lento assai",
         "Wiener Philharmoniker, Leonard Bernstein, Ludwig van Beethoven", 601),
    )
    OTHER = (
        ("10 Preludes, Op. 23: No. 5 in G Minor. Alla marcia", "Sergei Rachmaninoff, Jan Lisiecki", 254,
         "10 Preludes, Op. 23: No. 5 in G Minor - Alla marcia", "Marietta Petkova, Sergei Rachmaninoff", 253),
        ("Violin Concerto in E Minor, Op. 64: I. Allegro", "Felix Mendelssohn, Kyung Wha Chung", 727,
         "Violin Concerto in E Minor, Op. 64: I. Allegro", "Jascha Heifetz, Felix Mendelssohn", 646),
        # Mismo intérprete, otro movimiento con duración parecida.
        ("Suite No. 1, BWV 1007: I. Prélude", "Johann Sebastian Bach, Yo-Yo Ma", 152,
         "Suite No. 1, BWV 1007: III. Courante", "Johann Sebastian Bach, Yo-Yo Ma", 152),
        # Misma orquesta y obra, otra grabación.
        ("Symphony No. 7 in A Major, Op. 92: II. Allegretto", "London Symphony Orchestra & Antonio Pappano", 553,
         "Symphony No. 7 in A Major, Op. 92: II. Allegretto", "Josef Krips, London Symphony Orchestra, Ludwig van Beethoven", 533),
    )

    def test_same_recording_written_differently_is_accepted_everywhere(self):
        for name, artist, s, title, credit, found_s in self.SAME:
            with self.subTest(name):
                result = pack_search_result("1", title, credit, name, artist, orig_duration_s=s, found_duration_s=found_s)
                self.assertFalse(result.needs_review)
                track = SimpleNamespace(name=name, artist=artist, duration_ms=s * 1000)
                self.assertTrue(_accept_result(track, title, found_s, credit.split(", ")))

    def test_other_performer_movement_or_take_is_not_accepted(self):
        for name, artist, s, title, credit, found_s in self.OTHER:
            with self.subTest(name):
                result = pack_search_result("1", title, credit, name, artist, orig_duration_s=s, found_duration_s=found_s)
                self.assertTrue(result.needs_review)
                track = SimpleNamespace(name=name, artist=artist, duration_ms=s * 1000)
                self.assertFalse(_accept_result(track, title, found_s, credit.split(", ")))

    def test_popular_music_is_left_to_the_usual_rules(self):
        self.assertIsNone(classical_match("Pony", "Ginuwine", "Pony", "Ginuwine", 0.0, 251))
        # Sviatoslav Richter es intérprete; Max Richter no está en la lista.
        self.assertIsNone(classical_match("On the Nature of Daylight", "Max Richter", "On the Nature of Daylight", "Max Richter", 0.0))

    def test_sync_does_not_take_another_performer_as_present(self):
        name = "Violin Concerto No. 2 in D Major, K. 211: III. Rondeau. Allegro"
        index = PresenceIndex([("x", _track(name, "Wolfgang Amadeus Mozart, Susanne Lautenbacher", 288, "b"))])
        self.assertIsNone(index.find(_track(name, "Wolfgang Amadeus Mozart, Benjamin Baker", 288)))
        self.assertEqual(index.find(_track(name, "Wolfgang Amadeus Mozart, Susanne Lautenbacher", 293)), "x")

    def test_different_guest_is_another_version(self):
        self.assertTrue(guests_conflict("Kiss Me More (feat. SZA)", "Doja Cat, SZA", "Kiss Me More (feat. Naomi Watanabe)", "Doja Cat"))
        self.assertFalse(guests_conflict("Get Lucky (feat. Pharrell Williams and Nile Rodgers)", "Daft Punk", "Get Lucky (feat. Pharrell Williams)", "Daft Punk"))
        self.assertFalse(guests_conflict("Baby", "Justin Bieber, Ludacris", "Baby (feat. Ludacris)", "Justin Bieber"))


if __name__ == "__main__":
    unittest.main()
