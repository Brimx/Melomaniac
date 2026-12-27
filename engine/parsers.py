"""
Parsers de Playlists Locales.
Descripción: Motor de parseo multi-formato para playlists locales.
            Soporta detección automática y extracción de metadatos desde
            archivos CSV, M3U, XSPF, WPL, XML compatible con XSPF y listas de
            texto plano.

Estrategia de Diseño:
    El parser implementa un sistema de detección automática de formato
    que analiza el contenido del archivo para determinar el parser apropiado:
    
    1. Detección por extensión y contenido:
       - XML: Busca estructuras XSPF/SMIL compatibles
       - CSV: Detecta delimitadores y estructura tabular
       - M3U: Identifica directivas #EXTINF
       - Texto plano: Fallback para listas simples
    
    2. Normalización Unicode (NFC):
       - Garantiza representación consistente de caracteres
       - Crítico para nombres con diacríticos
    
    3. Limpieza de ruido:
       - Elimina números de track (01., 02-, etc)
       - Remueve extensiones de archivo (.mp3, .flac)
       - Purga paréntesis/corchetes con metadatos
    
    4. Detección de separadores:
       - Prueba múltiples separadores (–, -, —, _)
       - Extrae artista y título de strings concatenados
    
    5. Generación de IDs únicos:
       - Usa UUID4 para tracks locales
       - Previene colisiones en listas grandes

Formatos Soportados:
    - CSV: Archivos tabulares con headers opcionales
    - M3U/M3U8: Playlists con directivas #EXTINF
    - XSPF: XML Shareable Playlist Format
    - WPL: Windows Media Player Playlist
    - XML: XML compatible con XSPF o exportado por iTunes/Música
    - Texto plano: Listas simples línea por línea

Autor: Melomaniac Team
Fecha: 2026
"""

from __future__ import annotations

import csv
import io
import os
import plistlib
import re
import uuid
import unicodedata
import xml.etree.ElementTree as ET
from hashlib import sha256
from typing import Optional

from core.models import Track
from engine import native_audio
from engine.normalizer import _PURGE_BRACKETS_RE as _NORMALIZER_BRACKETS_RE
from engine.audio_metadata import read_audio_metadata, track_cover_sidecar_path
from engine.local_index import LOCAL_THUMBNAIL_PX

# Formatos con paridad comprobada entre Lofty y Mutagen. WAV queda fuera:
# sus tags no se leen igual y es minoritario en bibliotecas musicales.
_NATIVE_AUDIO_EXTENSIONS = frozenset({".mp3", ".flac", ".m4a", ".opus", ".ogg"})

# ══════════════════════════════════════════════════════════════════════
# EXPRESIONES REGULARES PARA LIMPIEZA DE METADATOS LOCALES
# ══════════════════════════════════════════════════════════════════════
# Precompiladas para máximo rendimiento. BRACKETS centralizado en
# engine/normalizer.py (fuente única, regla 1); aquí se reutiliza.

# Números de pista al inicio: «01. », «3 - », «07 », «1) ». Un número suelto
# puede ser del artista («50 Cent», «3 Doors Down»); ver ``_numbered_list``.
_LOCAL_TRACK_NUM_RE = re.compile(r'^(?:\d{1,3}(?:\s*[.)_]\s*(?!\d)|\s*-\s+(?=.*\s[-–—_]\s))|0\d{1,2}[\s.\-_]+)')
_LOCAL_BARE_NUM_RE = re.compile(r'^(\d{1,3})\s+(?=\S)')

# Detecta y remueve extensiones de archivo de audio
_LOCAL_FILE_EXT_RE  = re.compile(r'\.(mp3|flac|aac|ogg|wav|m4a|wma|opus|aiff?)$', re.IGNORECASE)

# Solo se quitan los paréntesis de relleno: «(Live)», «(Taylor's Version)» o
# «(feat. …)» distinguen la grabación que hay que buscar.
_LOCAL_BRACKETS_RE  = _NORMALIZER_BRACKETS_RE
_LOCAL_NOISE_RE     = re.compile(
    r'\b(?:official|oficial|video|v[ií]deo|videoclip|audio|lyrics?|letra|visuali[sz]er|remaster(?:ed|izad[oa])?'
    r'|hd|hq|4k|mv|m/v|explicit|clean|prod)\b', re.IGNORECASE)


def _drop_noise_brackets(text: str) -> str:
    return _LOCAL_BRACKETS_RE.sub(lambda m: '' if _LOCAL_NOISE_RE.search(m.group(0)) else m.group(0), text)

# Detecta directivas #EXTINF de playlists M3U
_LOCAL_EXTINF_RE    = re.compile(r'^#EXTINF\s*:\s*-?\d+\s*,\s*', re.IGNORECASE)

# Separadores comunes entre artista y título en nombres de archivo
_LOCAL_SEPARATORS   = (' – ', ' - ', ' — ', ' _ ')


def _parse_local_line(raw: str, order: str = "artist-title") -> Optional[tuple[str, str]]:
    """
     Parsea una línea de texto crudo extrayendo artista y título.
     
     Implementa limpieza multi-etapa para extraer metadatos de nombres
     de archivo o líneas de playlist:
     1. Normalización Unicode NFC
     2. Eliminación de directivas M3U (#EXTINF)
     3. Eliminación de extensiones de archivo
     4. Eliminación de números de track
     5. Eliminación de paréntesis/corchetes
     6. Detección de separador artista-título
     
     Args:
         raw: Línea de texto crudo (nombre de archivo o entrada de playlist).
         order: "artist-title" (por defecto, izq=artista der=título, compatible
                TuneMyMusic) o "title-artist" (invertido). Elige al importar/
                exportar para evitar inversión.
     
     Returns:
         Tupla (artista, título) si se pudo parsear, None si la línea está vacía.
         Si no se detecta separador, retorna ("", título_completo).
     
     Example:
         >>> _parse_local_line("01. Queen - Bohemian Rhapsody.mp3")
         ("Queen", "Bohemian Rhapsody")
         >>> _parse_local_line("The Beatles – Let It Be [Remastered].flac")
         ("The Beatles", "Let It Be")
         >>> _parse_local_line("#EXTINF:245,Pink Floyd - Wish You Were Here")
         ("Pink Floyd", "Wish You Were Here")
     
     Note:
         La función prueba múltiples separadores en orden de especificidad:
         ' – ' (em dash con espacios) es más específico que ' - ' (guion simple).
         Esto previene splits incorrectos en títulos que contienen guiones.
     """
    s = unicodedata.normalize('NFC', raw.strip())
    s = _LOCAL_EXTINF_RE.sub('', s)
    s = _LOCAL_FILE_EXT_RE.sub('', s)
    s = _LOCAL_TRACK_NUM_RE.sub('', s)
    s = _drop_noise_brackets(s)
    s = ' '.join(s.split()).strip()
    if not s:
        return None
    for sep in _LOCAL_SEPARATORS:
        if sep in s:
            parts = s.split(sep, 1)
            left, right = parts[0].strip(), parts[1].strip()
            if order == "title-artist":
                title, artist = left, right
            else:  # artist-title (default)
                artist, title = left, right
            if title:
                return (artist, title)
    return ("", s)


def _numbered_list(lines: list[str]) -> list[str]:
    """Quita la numeración «1 Queen - …», «2 ABBA - …» solo si va seguida en toda la lista."""
    numbers = [_LOCAL_BARE_NUM_RE.match(line) for line in lines]
    if len(lines) < 3 or not all(numbers):
        return lines
    values = [int(m.group(1)) for m in numbers if m]
    if values != list(range(values[0], values[0] + len(values))):
        return lines
    return [_LOCAL_BARE_NUM_RE.sub('', line) for line in lines]


_CP1252_FOREIGN_RE = re.compile(r'[\u0080-\uffff]{3,}')


def decode_playlist_bytes(raw: bytes) -> str:
    """Texto de un archivo de playlist: UTF-8, UTF-16 (iTunes) o el ANSI de Windows."""
    if raw.startswith((b'\xff\xfe', b'\xfe\xff')):
        return raw.decode('utf-16', errors='replace')
    try:
        return raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        lossy = raw.decode('utf-8-sig', errors='replace')
    if any(ord(ch) > 127 and ch != '\ufffd' for ch in lossy):
        return lossy  # UTF-8 con bytes dañados: se avisa de esas líneas.
    ansi = raw.decode('cp1252', errors='replace')
    # Rachas de no ASCII delatan otro alfabeto (cirílico, japonés…): mejor avisar que inventar.
    return lossy if _CP1252_FOREIGN_RE.search(ansi) else ansi


def read_playlist_text(path: str | os.PathLike) -> str:
    """Lee un archivo de playlist sin asumir su codificación."""
    with open(path, 'rb') as fh:
        return decode_playlist_bytes(fh.read()).replace('\r\n', '\n').replace('\r', '\n')


def _parse_itunes(text: str) -> list[tuple[str, str]]:
    """Playlist exportada por iTunes/Música en XML (plist), en el orden de la lista."""
    try:
        data = plistlib.loads(text.lstrip('\ufeff').encode('utf-8'))
    except Exception:
        return []
    tracks = data.get('Tracks') if isinstance(data, dict) else None
    if not isinstance(tracks, dict):
        return []
    playlists = data.get('Playlists') or []
    order: list[str] = []
    if len(playlists) == 1 and isinstance(playlists[0], dict):
        order = [str(item.get('Track ID')) for item in playlists[0].get('Playlist Items') or []]
    entries = [tracks[key] for key in order if key in tracks] or list(tracks.values())
    return [(str(e.get('Artist') or '').strip(), str(e['Name']).strip())
            for e in entries if isinstance(e, dict) and str(e.get('Name') or '').strip()]


def _parse_xspf(text: str) -> list[tuple[str, str]]:
    """
    Parsea playlist en formato XSPF (XML Shareable Playlist Format).
    
    XSPF es un formato XML estándar para playlists que soporta metadatos
    ricos. Este parser extrae título y creador (artista) de cada track.
    
    Args:
        text: Contenido completo del archivo XSPF como string.
    
    Returns:
        Lista de tuplas (artista, título). Lista vacía si el XML es inválido.
    
    Example:
        >>> xml = '''<?xml version="1.0"?>
        ... <playlist version="1" xmlns="http://xspf.org/ns/0/">
        ...   <trackList>
        ...     <track>
        ...       <title>Bohemian Rhapsody</title>
        ...       <creator>Queen</creator>
        ...     </track>
        ...   </trackList>
        ... </playlist>'''
        >>> _parse_xspf(xml)
        [("Queen", "Bohemian Rhapsody")]
    
    Note:
        Usa namespace-aware parsing para manejar correctamente el
        namespace XSPF (http://xspf.org/ns/0/). Errores de parseo
        XML son capturados y retornan lista vacía en lugar de fallar.
    """
    try:
        root = ET.fromstring(text.lstrip("\ufeff"))
        ns   = {'s': 'http://xspf.org/ns/0/'}
        pairs: list[tuple[str, str]] = []
        for track in root.findall('.//s:track', ns):
            title  = (track.findtext('s:title',  default='', namespaces=ns) or '').strip()
            artist = (track.findtext('s:creator', default='', namespaces=ns) or '').strip()
            if title:
                pairs.append((artist, title))
        return pairs
    except ET.ParseError:
        return []


def _parse_wpl(text: str, order: str = "artist-title") -> list[tuple[str, str]]:
    """
     Parsea playlist en formato WPL (Windows Media Player Playlist).
     
     WPL es un formato XML propietario de Microsoft. Este parser extrae
     nombres de archivo del atributo 'src' y los procesa con _parse_local_line.
     
     Args:
         text: Contenido completo del archivo WPL como string.
         order: "artist-title" o "title-artist" (ver _parse_local_line).
     
     Returns:
         Lista de tuplas (artista, título). Lista vacía si el XML es inválido.
     
     Example:
         >>> wpl = '''<?xml version="1.0"?>
         ... <smil>
         ...   <body>
         ...     <seq>
         ...       <media src="Queen - Bohemian Rhapsody.mp3"/>
         ...     </seq>
         ...   </body>
         ... </smil>'''
         >>> _parse_wpl(wpl)
         [("Queen", "Bohemian Rhapsody")]
     
     Note:
         WPL almacena rutas de archivo completas, por lo que extraemos
         solo el basename antes de parsear. Soporta rutas Windows con
         backslashes que son normalizadas a forward slashes.
     """
    try:
        root  = ET.fromstring(text.lstrip("\ufeff"))
        pairs: list[tuple[str, str]] = []
        for media in root.findall('.//media'):
            tagged = (media.get('trackTitle') or '').strip()
            if tagged:
                pairs.append(((media.get('trackArtist') or media.get('albumArtist') or '').strip(), tagged))
                continue
            src  = media.get('src', '')
            base = os.path.basename(src.replace('\\', '/'))
            pair = _parse_local_line(base, order=order)
            if pair:
                pairs.append(pair)
        return pairs
    except ET.ParseError:
        return []


_CSV_TITLE_RE = re.compile(
    r"(?:track|song)?[\s_]*(?:name|title)|track|song|t[ií]tulo|nombre|canci[oó]n|"
    r"(?:nombre|t[ií]tulo) de la (?:canci[oó]n|pista)", re.IGNORECASE)
_CSV_ARTIST_RE = re.compile(
    r"(?:track|song)?[\s_]*artist(?:s|\(s\))?(?:[\s_]*names?(?:\(s\))?)?|artistas?|author|creator|"
    r"nombre del artista", re.IGNORECASE)


def _csv_rows(text: str) -> list[list[str]]:
    """Filas con el separador de la cabecera: coma, punto y coma (Soundiiz/Excel) o tabulador."""
    text = text.lstrip('\ufeff')
    head = re.sub(r'"[^"]*"', '', text.split('\n', 1)[0])
    delimiter = max(',;\t', key=head.count)
    return list(csv.reader(io.StringIO(text), delimiter=delimiter))


def _csv_header(rows: list[list[str]]) -> tuple[int | None, int | None]:
    """Columnas de título y artista por nombre exacto; «Track URI» o «Artist IDs» no valen."""
    cells = [cell.strip().strip('"') for cell in rows[0]] if rows else []
    return (
        next((i for i, c in enumerate(cells) if _CSV_TITLE_RE.fullmatch(c)), None),
        next((i for i, c in enumerate(cells) if _CSV_ARTIST_RE.fullmatch(c)), None),
    )


def _csv_cell(value: str) -> str:
    """Quita comillas sobrantes sin tocar las que son parte del título."""
    value = value.strip()
    return value[1:-1].strip() if len(value) > 1 and value[0] == value[-1] == '"' else value


def _parse_csv(text: str, order: str = "artist-title") -> list[tuple[str, str]]:
    """
     Parsea playlist en formato CSV con detección automática de headers.
     
     Implementa detección inteligente de estructura CSV:
     1. Detecta si la primera fila es header (busca keywords)
     2. Identifica columnas de título y artista por nombre
     3. Fallback a posiciones fijas si no hay headers
     4. Soporta filas de una sola columna parseadas con _parse_local_line
     
     Args:
         text: Contenido completo del archivo CSV como string.
         order: "artist-title" o "title-artist" para fallback sin headers y
                para filas de una sola columna (ver _parse_local_line).
     
     Returns:
         Lista de tuplas (artista, título).
     
     Example:
         >>> csv_text = '''Title,Artist
         ... Bohemian Rhapsody,Queen
         ... Imagine,John Lennon'''
         >>> _parse_csv(csv_text)
         [("Queen", "Bohemian Rhapsody"), ("John Lennon", "Imagine")]
     
     Note:
         La detección de headers busca keywords comunes en múltiples idiomas:
         'title', 'name', 'track', 'song', 'artist', 'author'.
         
         Soporta tres formatos:
         - CSV con headers: Usa nombres de columna para identificar campos
         - CSV sin headers (2+ columnas): Usa `order` para mapear col 0/1
         - CSV de una columna: Parsea cada línea con _parse_local_line(order)
     """
    pairs: list[tuple[str, str]] = []
    rows = _csv_rows(text)
    if not rows:
        return pairs

    ti, ai = _csv_header(rows)
    start = 1
    if ti is None or ai is None:
        # Cabeceras poco comunes: búsqueda aproximada por palabra.
        cols = [c.strip().lower() for c in rows[0]]
        start = 1 if cols and any(kw in cols[0] for kw in ('title', 'name', 'track', 'song', 'artis')) else 0
        ti = next((i for i, c in enumerate(cols) if 'title' in c or 'name' in c or 'track' in c or 'song' in c), None)
        ai = next((i for i, c in enumerate(cols) if 'artist' in c or 'author' in c), None)

    for row in rows[start:]:
        if not row:
            continue
        if ti is not None and ai is not None and len(row) > max(ti, ai):
            title  = _csv_cell(row[ti])
            artist = _csv_cell(row[ai])
        elif len(row) >= 2:
            # Fallback posicional: respeta `order`
            if order == "artist-title":
                artist = _csv_cell(row[0])
                title  = _csv_cell(row[1])
            else:
                title  = _csv_cell(row[0])
                artist = _csv_cell(row[1])
        elif len(row) == 1:
            p = _parse_local_line(row[0], order=order)
            if p:
                pairs.append(p)
            continue
        else:
            continue
        if title:
            pairs.append((artist, title))
    return pairs


def parse_local_playlist(text: str, filename: str = "", order: str = "artist-title") -> list[tuple[str, str]]:
    """
     Parse raw text from supported file formats into (artist, title) pairs.
     Supported: .txt .csv .m3u .m3u8 .pls .wpl .xspf .xml and bare text.
     Args:
         order: "artist-title" (default, TuneMyMusic-compatible) o "title-artist".
     """
    text = text.lstrip("\ufeff")
    ext = os.path.splitext(filename)[1].lower() if filename else ""

    if ext in ('.xspf', '.xml'):
        # Un XML ilegible no debe acabar importado como una línea de texto.
        return _parse_xspf(text) or _parse_itunes(text)

    if ext == '.wpl':
        return _parse_wpl(text, order=order)

    lines = text.splitlines()

    if ext == '.pls' or any(l.strip().lower() == '[playlist]' for l in lines[:5]):
        pairs = []
        for line in lines:
            m = re.match(r'^Title\d+=(.+)$', line.strip(), re.IGNORECASE)
            if m:
                pair = _parse_local_line(m.group(1), order=order)
                if pair:
                    pairs.append(pair)
        if pairs:
            return pairs

    # iTunes exporta un .txt con columnas separadas por tabuladores.
    if ext == '.csv' or (lines and '\t' in lines[0] and None not in _csv_header(_csv_rows(text))):
        pairs = _parse_csv(text, order=order)
        if pairs:
            return pairs

    pairs = []
    pending = ""
    if not any(l.lstrip().startswith('#') for l in lines):
        lines = _numbered_list([l.strip() for l in lines if l.strip()])
    for line in lines:
        line = line.strip()
        if not line:
            continue
        m = re.match(r'^#EXTINF\s*:\s*-?\d+\s*,\s*(.+)$', line, re.IGNORECASE)
        if m:
            pending = m.group(1)
            continue
        if line.startswith('#'):
            continue
        raw = pending if pending else (
            os.path.basename(line.replace('\\', '/')) if _looks_like_file_path(line) else line
        )
        pending = ""
        pair = _parse_local_line(raw, order=order)
        if pair:
            pairs.append(pair)
    return pairs


def unreadable_playlist_entries(
    text: str, filename: str = "", order: str = "artist-title"
) -> list[tuple[int, str]]:
    """Entradas que ``parse_local_playlist`` descarta o lee dañadas.

    Devuelve ``(línea, texto)``: líneas sin título utilizable y líneas con bytes
    que no se pudieron decodificar (``\ufffd``). En XSPF/XML/WPL la «línea» es
    el número de pista dentro del archivo.
    """
    text = text.lstrip("\ufeff")
    ext = os.path.splitext(filename)[1].lower() if filename else ""
    if ext in ('.xspf', '.xml', '.wpl'):
        try:
            root = ET.fromstring(text)
        except ET.ParseError:
            root = None
        if root is not None:
            if ext == '.wpl':
                entries = [m.get('src', '') for m in root.findall('.//media')]
                bad = [not _parse_local_line(os.path.basename(e.replace('\\', '/')), order=order)
                       for e in entries]
            else:
                ns = {'s': 'http://xspf.org/ns/0/'}
                found = root.findall('.//s:track', ns)
                entries = [(t.findtext('s:location', default='', namespaces=ns) or
                            t.findtext('s:creator', default='', namespaces=ns) or '') for t in found]
                bad = [not (t.findtext('s:title', default='', namespaces=ns) or '').strip() for t in found]
            if entries:
                return [(n, entry.strip()) for n, (entry, skip) in enumerate(zip(entries, bad), 1)
                        if skip or '\ufffd' in entry]
        return []

    lines = text.splitlines()
    is_pls = ext == '.pls' or any(l.strip().lower() == '[playlist]' for l in lines[:5])
    result: list[tuple[int, str]] = []
    is_tabbed = bool(lines) and '\t' in lines[0] and None not in _csv_header(_csv_rows(text))
    if (ext == '.csv' or is_tabbed) and not is_pls:
        rows = _csv_rows(text)
        has_header = None not in _csv_header(rows)
        for number, row in enumerate(rows, 1):
            if not any(cell.strip() for cell in row):
                continue
            joined = ",".join(row)
            # La primera fila puede ser la cabecera: si no produce pista, no cuenta.
            buffer = io.StringIO()
            csv.writer(buffer).writerows([rows[0], row] if number > 1 else [row])
            single = buffer.getvalue()
            if number == 1 and (has_header or any(
                k in row[0].lower() for k in ('title', 'name', 'track', 'song', 'artis')
            )):
                continue
            if not _parse_csv(single, order=order) or '\ufffd' in joined:
                result.append((number, joined))
        return result

    pending = ""
    for number, line in enumerate(lines, 1):
        line = line.strip()
        if not line:
            continue
        if is_pls:
            m = re.match(r'^Title\d+=(.*)$', line, re.IGNORECASE)
            if m and (not _parse_local_line(m.group(1), order=order) or '\ufffd' in line):
                result.append((number, line))
            continue
        m = re.match(r'^#EXTINF\s*:\s*-?\d+\s*,\s*(.+)$', line, re.IGNORECASE)
        if m:
            pending = m.group(1)
            continue
        if line.startswith('#'):
            continue
        raw = pending if pending else (
            os.path.basename(line.replace('\\', '/')) if _looks_like_file_path(line) else line
        )
        pending = ""
        if not _parse_local_line(raw, order=order) or '\ufffd' in raw:
            result.append((number, line))
    return result


_LOCAL_AUDIO_EXTENSIONS = frozenset({
    ".mp3", ".flac", ".aac", ".ogg", ".wav", ".m4a", ".wma", ".opus", ".aiff", ".aif",
})

_WIN_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")


def _looks_like_file_path(line: str) -> bool:
    """True si ``line`` parece una ruta de archivo y no texto libre («AC/DC - Hola»)."""
    s = (line or "").strip().strip('"').strip("'")
    if not s:
        return False
    if s.lower().startswith("file://"):
        return True
    if s.startswith(("/", "\\", "./", "../", ".\\", "..\\")) or _WIN_DRIVE_RE.match(s):
        return True
    return os.path.splitext(s)[1].lower() in _LOCAL_AUDIO_EXTENSIONS


def _resolve_audio_path(raw: str, playlist_filename: str = "") -> str:
    """Resuelve una ruta de audio de una playlist sin aceptar URLs remotas."""
    raw = (raw or "").strip().strip('"').strip("'")
    if not raw or "://" in raw:
        return ""
    candidate = os.path.expanduser(raw.replace("\\", os.sep))
    if not os.path.isabs(candidate) and playlist_filename:
        candidate = os.path.join(os.path.dirname(os.path.abspath(playlist_filename)), candidate)
    if os.path.splitext(candidate)[1].lower() not in _LOCAL_AUDIO_EXTENSIONS:
        return ""
    return os.path.normpath(candidate)


def _playlist_audio_paths(text: str, filename: str = "") -> list[str]:
    """Extrae rutas de audio para poder leer sus tags sin romper el parser."""
    text = text.lstrip("\ufeff")
    ext = os.path.splitext(filename)[1].lower() if filename else ""
    raw_paths: list[str] = []
    try:
        if ext == ".wpl":
            root = ET.fromstring(text)
            raw_paths = [m.get("src", "") for m in root.findall(".//media")]
        elif ext in (".xspf", ".xml"):
            root = ET.fromstring(text)
            raw_paths = [el.text or "" for el in root.iter() if el.tag.rsplit("}", 1)[-1] == "location"]
        elif ext == ".pls" or any(l.strip().lower() == "[playlist]" for l in text.splitlines()[:5]):
            raw_paths = [m.group(1) for line in text.splitlines()
                         if (m := re.match(r"^File\d+=(.+)$", line.strip(), re.IGNORECASE))]
        else:
            pending_extinf = False
            for line in text.splitlines():
                line = line.strip()
                if not line:
                    continue
                if re.match(r"^#EXTINF\s*:", line, re.IGNORECASE):
                    pending_extinf = True
                    continue
                if line.startswith("#"):
                    continue
                # En M3U, la ruta sigue a #EXTINF; en texto plano solo se
                # considera ruta si tiene una extensión de audio.
                if pending_extinf or os.path.splitext(line)[1].lower() in _LOCAL_AUDIO_EXTENSIONS:
                    raw_paths.append(line)
                pending_extinf = False
    except ET.ParseError:
        return []
    return [_resolve_audio_path(path, filename) for path in raw_paths]


def parse_local_playlist_with_paths(
    text: str, filename: str = "", order: str = "artist-title"
) -> list[tuple[str, str, str]]:
    """Parsea una playlist y conserva la ruta local cuando está disponible."""
    pairs = parse_local_playlist(text, filename=filename, order=order)
    paths = _playlist_audio_paths(text, filename=filename)
    if len(paths) != len(pairs):
        paths = [""] * len(pairs)
    return [(artist, title, path) for (artist, title), path in zip(pairs, paths)]


def _coerce_local_entry(item: str | os.PathLike | tuple[str, str] | tuple[str, str, str]) -> tuple[str, str, str]:
    """Normaliza una entrada local a ``(artist, title, source_path)``.

    Acepta también una ruta suelta (``str``/``Path``): antes se indexaba con
    ``[:2]``, que tomaba los dos primeros caracteres del path como artista y
    título. Una ruta suelta no aporta artista ni título; los tags los ponen.
    """
    if isinstance(item, (str, os.PathLike)):
        path = str(item)
        return "", os.path.splitext(os.path.basename(path))[0] or path, path
    artist, title = item[:2]
    source_path = item[2] if len(item) >= 3 else ""
    return artist, title, source_path


_SIDECAR_COVER_NAMES = ("cover.jpg", "folder.jpg", "front.jpg")


def _cover_uri_from_bytes(
    raw: bytes,
    *,
    target_px: int = LOCAL_THUMBNAIL_PX,
    recent_uris: dict[bytes, str] | None = None,
) -> str:
    """Normaliza una portada ya leída y la devuelve como data URI."""
    if not raw:
        return ""
    key: bytes | None = None
    if recent_uris is not None:
        key = sha256(raw).digest()
        if key in recent_uris:
            return recent_uris[key]
    try:
        from engine.covers import normalize_cover
    except ImportError:
        return ""
    normalized = normalize_cover(raw, target_px=target_px)
    if not normalized:
        return ""
    import base64
    uri = "data:image/jpeg;base64," + base64.b64encode(normalized).decode("ascii")
    if recent_uris is not None and key is not None:
        # Pistas del mismo álbum suelen traer exactamente el mismo JPEG.
        if len(recent_uris) >= 32:
            recent_uris.pop(next(iter(recent_uris)))
        recent_uris[key] = uri
    return uri


def _cover_uri_builder(raw: bytes, recent_uris: dict[bytes, str] | None):
    """Adapta bytes ya leídos a la firma ``builder(path)`` del índice."""

    def build(_path: str) -> str:
        return _cover_uri_from_bytes(raw, recent_uris=recent_uris)

    return build


def _sidecar_data_uri(path: str, *, target_px: int = LOCAL_THUMBNAIL_PX) -> str:
    """Lee un sidecar ``cover.jpg`` y lo devuelve como data URI (o ``""``)."""
    if not path:
        return ""
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError:
        return ""
    return _cover_uri_from_bytes(raw, target_px=target_px)


def _extract_embedded_cover(
    path: str, *, target_px: int = LOCAL_THUMBNAIL_PX, recent_uris: dict[bytes, str] | None = None
) -> str:
    """Portada incrustada como data URI, lista para ``ft.Image``.

    ``ft.Image`` acepta URL, asset, base64 o bytes, pero **no** rutas
    absolutas (``flet/controls/core/image.py:33-43``), así que la portada
    local viaja como ``data:image/jpeg;base64,...``. Se reescala a
    ``target_px`` porque solo se usa como miniatura de fila.
    """
    try:
        from engine.audio_metadata import read_cover
    except ImportError:
        return ""
    return _cover_uri_from_bytes(
        read_cover(path), target_px=target_px, recent_uris=recent_uris
    )


def _folder_cover(folder: str) -> str:
    """Primera portada sidecar de la carpeta, si existe (``""`` si no)."""
    if not folder:
        return ""
    try:
        names = set(os.listdir(folder))
    except OSError:
        return ""
    for wanted in _SIDECAR_COVER_NAMES:
        for name in names:
            if name.lower() == wanted:
                return os.path.join(folder, name)
    return ""


def local_cover_data_uri(audio_path: str, *, target_px: int = 512) -> str:
    """Portada local en alta resolución (sidecar o incrustada) como data URI.

    ``build_local_tracks`` normaliza a 96 px porque solo alimenta miniaturas de
    fila; la escena Reproduciendo pinta la portada a cientos de píxeles y
    ampliar ese data URI se ve borroso. Aquí se re-extrae desde el archivo a
    ``target_px`` para el consumidor que necesita más detalle.
    """
    if not audio_path or not os.path.isfile(audio_path):
        return ""
    folder = os.path.dirname(os.path.abspath(audio_path))
    sidecar = _folder_cover(folder)
    if sidecar:
        uri = _sidecar_data_uri(sidecar, target_px=target_px)
        if uri:
            return uri
    return _extract_embedded_cover(audio_path, target_px=target_px)


def build_local_tracks(
    pairs: list[str | os.PathLike | tuple[str, str] | tuple[str, str, str]],
    *,
    index=None,
) -> list[Track]:
    """Convierte pares locales en Track y lee metadatos si hay ruta de audio.

    La portada se resuelve una vez por carpeta (sidecar ``cover.jpg``/
    ``folder.jpg``/``front.jpg``) antes de recorrer las pistas y, si no hay,
    con una lectura por archivo de la portada incrustada. Se cachea por
    carpeta para no releer cientos de archivos del mismo álbum.

    Si la extensión opcional ``melomaniac_native`` está disponible, tags y
    portada salen de una sola apertura; si no, se usa Mutagen. La salida es
    la misma en ambos caminos.

    Args:
        pairs: Pares ``(artista, título[, ruta])`` o rutas sueltas.
        index: ``LocalIndex`` opcional. Si se pasa, los tags y la portada de
            carpeta se reutilizan mientras ``mtime`` y tamaño no cambien, y
            los recién leídos se recuerdan para la próxima apertura.
    """
    tracks = []
    sidecars: dict[str, str] = {}
    embedded: dict[str, str] = {}
    recent_uris: dict[bytes, str] = {}
    native_read = native_audio.read_track if native_audio.is_available() else None

    def embedded_thumbnail(path: str) -> str:
        return _extract_embedded_cover(path, recent_uris=recent_uris)

    for item in pairs:
        artist, title, source_path = _coerce_local_entry(item)
        if not title.strip():
            continue
        metadata = index.metadata_for(source_path) if index is not None and source_path else None
        native_cover: bytes | None = None
        if metadata is None:
            if (
                native_read is not None
                and source_path
                and os.path.splitext(source_path)[1].lower() in _NATIVE_AUDIO_EXTENSIONS
            ):
                native_result = native_read(source_path)
                if native_result is not None:
                    metadata, native_cover = native_result
            if metadata is None:
                metadata = read_audio_metadata(source_path) if source_path else {}
            if index is not None and source_path and metadata:
                index.remember(source_path, metadata)
        name = metadata.get("title") or title.strip()
        track_artist = metadata.get("artist") or artist.strip()
        album = metadata.get("album", "")
        duration_ms = int(metadata.get("duration_ms", 0) or 0)
        try:
            track_number = int(str(metadata.get("track_number", "0")).split("/", 1)[0] or 0)
        except ValueError:
            track_number = 0

        img_url = ""
        if source_path:
            folder = os.path.dirname(os.path.abspath(source_path))
            if folder not in sidecars:
                sidecar_path = _folder_cover(folder)
                if index is not None:
                    sidecars[folder] = index.folder_cover(
                        folder, sidecar_path, _sidecar_data_uri
                    )
                else:
                    sidecars[folder] = _sidecar_data_uri(sidecar_path)
            img_url = sidecars[folder]
            if not img_url:
                img_url = embedded.get(source_path, "")
                if not img_url:
                    build_uri = (
                        _cover_uri_builder(native_cover, recent_uris)
                        if native_cover is not None
                        else embedded_thumbnail
                    )
                    if index is not None:
                        img_url = index.embedded_cover(
                            source_path,
                            build_uri,
                            sidecar=track_cover_sidecar_path(source_path),
                        )
                    else:
                        img_url = build_uri(source_path)
                    embedded[source_path] = img_url

        tracks.append(Track(
            id=f"local_{uuid.uuid4().hex[:12]}",
            name=name,
            artist=track_artist,
            album=album,
            duration=f"{duration_ms // 60000}:{(duration_ms // 1000) % 60:02d}" if duration_ms else "",
            img_url=img_url,
            platform="local",
            selected=True,
            transfer_status="local_pending",
            failure_reason="",
            duration_ms=duration_ms,
            isrc=metadata.get("isrc"),
            source_path=source_path,
            album_artist=metadata.get("album_artist", ""),
            track_number=track_number,
            release_date=metadata.get("date", ""),
        ))
    return tracks


def list_audio_files_counted(
    folder: str | os.PathLike, *, recursive: bool = True, limit: int = 5000
) -> tuple[list[str], int]:
    """Lista hasta ``limit`` audios más recientes y devuelve también el total encontrado."""
    import heapq

    root = os.path.expanduser(str(folder))
    if not os.path.isdir(root):
        return [], 0
    cap = max(0, int(limit))
    heap: list[tuple[float, str]] = []
    total = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for fname in filenames:
            if fname.startswith(".") or os.path.splitext(fname)[1].lower() not in _LOCAL_AUDIO_EXTENSIONS:
                continue
            full = os.path.join(dirpath, fname)
            try:
                mtime = os.path.getmtime(full)
            except OSError:
                continue
            total += 1
            if cap <= 0:
                continue
            item = (mtime, full)
            if len(heap) < cap:
                heapq.heappush(heap, item)
            elif item > heap[0]:
                heapq.heapreplace(heap, item)
        if not recursive:
            break
    heap.sort(key=lambda item: item[0], reverse=True)
    return [path for _, path in heap], total


def list_audio_files(folder: str | os.PathLike, *, recursive: bool = True,
                     limit: int = 5000) -> list[str]:
    """Lista archivos de audio de una carpeta, más recientes primero.

    Solo considera ``_LOCAL_AUDIO_EXTENSIONS``, ignora ocultos (incluidos los
    temporales ``.nombre.pid`` del descargador) y conserva los ``limit`` más
    recientes para no bloquear ni desbordar memoria con carpetas enormes.
    """
    return list_audio_files_counted(folder, recursive=recursive, limit=limit)[0]


def scan_audio_folder(
    folder: str | os.PathLike, *, limit: int = 5000, index=None,
    stats_out: dict | None = None,
) -> list[Track]:
    """Convierte los audios de una carpeta en ``Track`` (tags con Mutagen).

    Si faltan tags, artista y título salen del nombre ``Artista - Título``.
    Es bloqueante: despacharla con ``asyncio.to_thread``.

    Args:
        index: ``LocalIndex`` opcional; con él solo se lee Mutagen de los
            archivos nuevos o modificados, y se podan los que ya no existen.
        stats_out: diccionario opcional donde se informa ``total``, ``shown`` y
            ``truncated`` cuando la carpeta excede ``limit``.
    """
    paths, total = list_audio_files_counted(folder, limit=limit)
    if stats_out is not None:
        stats_out.update(total=total, shown=len(paths), truncated=total > len(paths))
    triples: list[tuple[str, str, str]] = []
    for path in paths:
        stem = os.path.splitext(os.path.basename(path))[0]
        pair = _parse_local_line(stem)
        artist, title = pair if pair else ("", stem)
        triples.append((artist, title, path))
    tracks = build_local_tracks(triples, index=index)
    if index is not None:
        index.prune_folder(str(folder), {os.path.abspath(p) for p in paths})
    return tracks
