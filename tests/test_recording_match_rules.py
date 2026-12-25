"""Reglas de identidad al reproducir y descargar, con pares vistos en catálogos reales."""

import unittest
from types import SimpleNamespace

from engine.download_matching import _accept_result, _recording_qualifiers


def _ok(name, artist, seconds, title, artists, found_s):
    track = SimpleNamespace(name=name, artist=artist, duration_ms=seconds * 1000)
    return _accept_result(track, title, found_s, artists)


class RecordingMatchRulesTest(unittest.TestCase):
    def test_similar_titles_of_other_songs_are_rejected(self):
        qotsa = "Queens of the Stone Age"
        self.assertFalse(_ok("Song For The Dead", qotsa, 352, "Song For The Deaf", [qotsa], 372))
        self.assertFalse(_ok("Symphony No. 5 in C Minor", "Beethoven", 441, "Symphony No. 6 in C Minor", ["Beethoven"], 441))

    def test_typos_and_punctuation_are_the_same_song(self):
        for name, title, artist, a, b in (
            ("Mayonaka No Joke", "Mayonakano Joke", "Takako Mamiya", 289, 292),
            ("H.I.M.", "H.I.M", "Eladio Carrion", 130, 130),
            ("Jingle Bell Rock", "Jingle Bells Rock", "Bobby Helms", 130, 131),
        ):
            self.assertTrue(_ok(name, artist, a, title, [artist], b), name)

    def test_other_takes_are_rejected_in_spanish_and_english(self):
        self.assertFalse(_ok("Chachachá", "Jósean Log", 215, "Chachachá - acústico", ["Jósean Log"], 208))
        self.assertTrue(_ok("Chachachá (acústico)", "Jósean Log", 208, "Chachachá - acústico", ["Jósean Log"], 208))
        smiths = ["The Smiths"]
        self.assertFalse(_ok("Back to the Old House", "The Smiths", 186, "Back to the Old House - John Peel Session 14/09/83", smiths, 185))
        self.assertFalse(_ok("A Week In Paris", "2 Chainz", 184, "A Week in Paris - A COLORS SHOW", ["2 Chainz", "COLORS"], 191))
        self.assertEqual(_recording_qualifiers("X (En Vivo)"), _recording_qualifiers("X - Live"))

    def test_catalog_labels_do_not_change_the_recording(self):
        beach = ["The Beach Boys"]
        self.assertTrue(_ok("You Still Believe In Me", "The Beach Boys", 156, "You Still Believe in Me (Stereo)", beach, 157))
        self.assertTrue(_ok("Christmas Time Is Here (Vocal Version)", "Vince Guaraldi Trio", 166, "Christmas Time Is Here (Vocal)", ["Vince Guaraldi Trio"], 167))
        self.assertFalse(_ok("Christmas Time Is Here (Vocal Version)", "Vince Guaraldi Trio", 166, "Christmas Time Is Here (Instrumental)", ["Vince Guaraldi Trio"], 167))
        self.assertTrue(_ok("All The Stars (with SZA) - From \"Black Panther: The Album\"", "Kendrick Lamar, SZA", 232, "All The Stars", ["Kendrick Lamar", "SZA"], 232))

    def test_composer_prefix_and_performer_only_credit(self):
        self.assertTrue(_ok(
            "Suite bergamasque, L. 75: III. Clair de lune", "Claude Debussy, Alice Sara Ott", 294,
            "Suite bergamasque, L. 75 : Debussy: Suite bergamasque, L. 75: III. Clair de lune", ["Alice Sara Ott"], 295))
        # Misma obra y duración con otra orquesta: es otra grabación.
        self.assertFalse(_ok(
            "Prélude à l'après-midi d'un faune, CD 87a", "Claude Debussy, Orchestre Symphonique de Montréal", 644,
            "Debussy: Prélude à l'après-midi d'un faune, CD 87a", ["Orchestre de Paris"], 644))

    def test_artist_in_another_script_needs_same_title_and_length(self):
        self.assertTrue(_ok("怪獣", "サカナクション", 252, "怪獣 - Kaiju", ["sakanaction"], 253))
        self.assertFalse(_ok("怪獣", "サカナクション", 252, "怪獣 - Piano Version", ["Piano Echoes"], 252))
        self.assertFalse(_ok("Five", "嵐", 267, "Five", ["D2L"], 167))
        self.assertFalse(_ok("Riptide", "Vance Joy", 202, "Riptide", ["Treat"], 202))


if __name__ == "__main__":
    unittest.main()
