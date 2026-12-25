"""Identidad de grabaciones de música clásica.

Cada catálogo escribe la obra a su manera («Tosca, Act III: "E lucevan…"» y «Puccini:
Tosca / Act 3: …») y suele acreditar primero al compositor, que comparten todas las
grabaciones. Por eso aquí no decide el texto exacto, sino intérpretes, obra, movimiento
y duración.
"""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

# Nombre completo; el apellido solo o con otra grafía del nombre también vale. Faltan a
# propósito quienes graban sobre todo como intérpretes (Leonard Bernstein).
_COMPOSERS = """
Tomaso Albinoni|Isaac Albéniz|Louis Andriessen|Johann Sebastian Bach|Carl Philipp Emanuel Bach|
Johann Christian Bach|Samuel Barber|Béla Bartók|Ludwig van Beethoven|Vincenzo Bellini|Alban Berg|
Hector Berlioz|Georges Bizet|Luigi Boccherini|Alexander Borodin|Lili Boulanger|
Johannes Brahms|Benjamin Britten|Max Bruch|Anton Bruckner|Ferruccio Busoni|Dieterich Buxtehude|
William Byrd|Marc-Antoine Charpentier|Ernest Chausson|Frédéric Chopin|Muzio Clementi|
Aaron Copland|Arcangelo Corelli|François Couperin|Carl Czerny|Claude Debussy|Léo Delibes|
Frederick Delius|Gaetano Donizetti|John Dowland|Paul Dukas|Antonín Dvořák|Edward Elgar|
George Enescu|Manuel de Falla|Louise Farrenc|Gabriel Fauré|César Franck|Girolamo Frescobaldi|
George Gershwin|Umberto Giordano|Philip Glass|Mikhail Glinka|Christoph Willibald Gluck|
Henryk Górecki|Charles Gounod|Enrique Granados|Christoph Graupner|Edvard Grieg|Sofia Gubaidulina|
George Frideric Handel|Georg Friedrich Händel|Joseph Haydn|Johann Adolph Hasse|Paul Hindemith|
Hildegard von Bingen|Gustav Holst|Johann Nepomuk Hummel|Charles Ives|Leoš Janáček|
Scott Joplin|Dmitry Kabalevsky|Giya Kancheli|Aram Khachaturian|Zoltán Kodály|Erich Wolfgang Korngold|
Franz Lehár|Ruggero Leoncavallo|György Ligeti|Franz Liszt|Jean-Baptiste Lully|Witold Lutosławski|
Gustav Mahler|Marin Marais|Alessandro Marcello|Benedetto Marcello|Bohuslav Martinů|Pietro Mascagni|
Jules Massenet|Fanny Mendelssohn|Felix Mendelssohn|Olivier Messiaen|Claudio Monteverdi|
Wolfgang Amadeus Mozart|Modest Mussorgsky|Carl Nielsen|Jacques Offenbach|Carl Orff|
Johann Pachelbel|Niccolò Paganini|Giovanni Pierluigi da Palestrina|Arvo Pärt|
Giovanni Battista Pergolesi|Astor Piazzolla|Amilcare Ponchielli|Francis Poulenc|Sergei Prokofiev|
Giacomo Puccini|Henry Purcell|Sergei Rachmaninoff|Sergei Rachmaninov|Jean-Philippe Rameau|
Maurice Ravel|Max Reger|Steve Reich|Ottorino Respighi|Nikolai Rimsky-Korsakov|Joaquín Rodrigo|
Gioachino Rossini|Camille Saint-Saëns|Erik Satie|Domenico Scarlatti|Alessandro Scarlatti|
Alfred Schnittke|Arnold Schoenberg|Franz Schubert|Clara Schumann|Robert Schumann|Heinrich Schütz|
Alexander Scriabin|Dmitri Shostakovich|Jean Sibelius|Bedřich Smetana|Johann Strauss|
Richard Strauss|Igor Stravinsky|Franz von Suppé|Karol Szymanowski|Francisco Tárrega|
Pyotr Ilyich Tchaikovsky|Peter Tschaikowsky|Georg Philipp Telemann|Ralph Vaughan Williams|
Giuseppe Verdi|Heitor Villa-Lobos|Antonio Vivaldi|Richard Wagner|Anton Webern|
Carl Maria von Weber|Kurt Weill|Charles-Marie Widor|Henryk Wieniawski|Hugo Wolf|Eugène Ysaÿe
"""
_CREDIT_SPLIT_RE = re.compile(r"\s*[,;&/|]\s*|\s+(?:and|with|feat\.?|ft\.?)\s+", re.I)
# Palabras que no distinguen a un conjunto de otro.
_GENERIC = frozenset(
    "orchestra orchester orchestre orquesta orkest symphony symphonic sinfonie philharmonic "
    "philharmoniker philharmonia philharmonie chamber ensemble choir chorus coro chor quartet "
    "quartett trio soloists academy royal national radio state opera theatre festival city "
    "music musica dame maestro sinfonica filarmonica symphoniker london berlin berliner vienna "
    "wiener new york paris the and".split()
)
_TITLE_NOISE = frozenset(
    "major minor flat sharp dur moll act akt atto scene part opus the and for from von der die "
    "das les des del dem den live remastered remaster arr version aria recit concert".split()
)
_KEY_RE = re.compile(r"\b(?:in\s+)?[a-h][\s-]*(?:flat|sharp)?[\s-]*(?:major|minor)\b")
_CATALOG_RE = re.compile(
    r"\b(bwv|hwv|rv|twv|swv|wwv|kv|k|op|opus|d|woo|gwv|lwv|cg|hob|z)\b\.?\s*(\d+)", re.I,
)
# «: III. Presto», «: No. 2, …», «: 9. Aria»: el movimiento va tras los dos puntos.
_MOVEMENT_RE = re.compile(r":\s*(?:no\.?\s*)?([ivx]+|\d{1,2})[a-z]?\s*[.,:]", re.I)
_PART_RE = re.compile(r"\b(?:pt|part|parte|teil)\.?\s*([ivx]+|\d{1,2})\b", re.I)
_ROMAN = {"i": 1, "v": 5, "x": 10}


def _fold(text: str) -> str:
    text = str(text or "").replace("ß", "ss").replace("ø", "o").replace("ł", "l")
    norm = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in norm if not unicodedata.combining(c))


def _words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", _fold(text))


_SURNAMES: dict[str, set[str]] = {}
for _name in _COMPOSERS.replace("\n", "").split("|"):
    _parts = _words(_name)
    _SURNAMES.setdefault(_parts[-1], set()).add(_parts[0][0])


def _composer(name: str) -> str:
    """Apellido si ``name`` es un compositor conocido; si no, vacío."""
    words = _words(name)
    if not words or words[-1] not in _SURNAMES or len(words) > 5:
        return ""
    # «Max Richter» no es «Sviatoslav Richter»: la inicial del nombre debe coincidir.
    return words[-1] if len(words) == 1 or words[0][0] in _SURNAMES[words[-1]] else ""


def _credits(title: str, artist: str) -> tuple[set[str], list[list[str]]]:
    """Compositores y resto de intérpretes."""
    composers: set[str] = set()
    performers: list[list[str]] = []
    for name in _CREDIT_SPLIT_RE.split(str(artist or "")):
        if who := _composer(name):
            composers.add(who)
        elif words := _words(name):
            performers.append(words)
    prefix, colon, _ = str(title or "").partition(":")
    if colon and (who := _composer(prefix)):
        composers.add(who)
    return composers, performers


_WORD_ALIASES = {
    "wiener": "vienna", "berliner": "berlin", "philharmoniker": "philharmonic",
    "munchner": "munich", "symphoniker": "symphony", "orchester": "orchestra",
    "orquesta": "orchestra", "orchestre": "orchestra",
}


def _same_performer(a: list[str], b: list[str]) -> bool:
    a, b = ([_WORD_ALIASES.get(w, w) for w in name] for name in (a, b))
    if set(a) <= set(b) or set(b) <= set(a):
        small = a if len(a) <= len(b) else b
        return any(len(w) > 3 and w not in _GENERIC for w in small) or a == b or len(small) > 1
    return SequenceMatcher(None, "".join(a), "".join(b)).ratio() >= 0.84


def _number(token: str) -> int:
    if token.isdigit():
        return int(token)
    values = [_ROMAN[c] for c in token.casefold()]
    return sum(-v if v < max(values[i:]) else v for i, v in enumerate(values))


def _works_conflict(a: str, b: str) -> bool:
    """Dos catálogos, movimientos o partes que se contradicen."""
    ours: dict[str, set[int]] = {}
    theirs: dict[str, set[int]] = {}
    for text, store in ((a, ours), (b, theirs)):
        for kind, number in _CATALOG_RE.findall(text):
            kind = {"kv": "k", "opus": "op"}.get(kind.casefold(), kind.casefold())
            store.setdefault(kind, set()).add(int(number))
        for label, regex in (("mov", _MOVEMENT_RE), ("part", _PART_RE)):
            if found := regex.findall(text):
                store[label] = {_number(found[-1])}
    return any(not (ours[k] & theirs[k]) for k in ours.keys() & theirs.keys())


def _title_overlap(a: str, b: str) -> float:
    """Proporción de palabras del título más corto que aparecen en el otro."""
    sets = []
    for text in (a, b):
        text = _KEY_RE.sub(" ", _fold(text))
        sets.append({
            w for w in _words(text)
            if len(w) > 2 and not w.isdigit() and w not in _TITLE_NOISE and w not in _SURNAMES
        })
    small, big = sorted(sets, key=len)
    if not small:
        return 1.0 if not big else 0.0
    hits = sum(w in big or any(SequenceMatcher(None, w, x).ratio() >= 0.8 for x in big) for w in small)
    return hits / len(small)


def classical_match(
    title: str, artist: str, found_title: str, found_artist: str, gap_s: float | None,
    duration_s: float = 0.0,
) -> bool | None:
    """¿Es la misma grabación? ``None`` si no es clásica o faltan datos para decidir."""
    composers, ours = _credits(title, artist)
    found_composers, theirs = _credits(found_title, found_artist)
    if not (composers or found_composers) or not (ours or theirs):
        return None
    if composers and found_composers and not composers & found_composers:
        return False
    shared = any(_same_performer(a, b) for a in ours for b in theirs)
    if ours and theirs and not shared:
        return False
    if gap_s is None:
        return None
    # La misma grabación dura casi igual en todos los catálogos.
    if gap_s > max(5.0, duration_s * 0.01):
        return False
    if _works_conflict(title, found_title):
        return False
    overlap = _title_overlap(title, found_title)
    if shared:
        return overlap >= (0.6 if gap_s <= 2 else 0.8)
    # Un lado solo acredita al compositor: no hay intérprete que comparar.
    return True if gap_s <= 1 and overlap >= 0.8 else None
