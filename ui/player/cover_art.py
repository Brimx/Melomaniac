"""Resolución de portadas, paleta ambiental y arte ASCII del reproductor."""

from __future__ import annotations

import base64
import colorsys
import io
import random
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from engine.covers import upscale_cover_url
from services import cover_cache, settings_store

_OLED_MAX_Y = 0.045
_ASCII_RAMP = " .:-=+*#%@"
_ASCII_COLS = 96
_ASCII_ROWS = 48


def _rgb_luminance_y(rgb: tuple[int, int, int]) -> float:
    """Luminancia relativa sRGB en [0, 1]."""
    channels: list[float] = []
    for v in rgb:
        c = max(0.0, min(255.0, float(v))) / 255.0
        channels.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def cap_oled_luminance(rgb: tuple[int, int, int], *, max_y: float = _OLED_MAX_Y) -> str:
    """Aplica el tope OLED una sola vez al color y devuelve ``#FFRRGGBB``."""
    r, g, b = rgb
    if _rgb_luminance_y(rgb) <= max_y:
        return f"#FF{r:02x}{g:02x}{b:02x}"
    lo, hi = 0.0, 1.0
    for _ in range(14):
        mid = (lo + hi) * 0.5
        cand = (int(round(r * mid)), int(round(g * mid)), int(round(b * mid)))
        if _rgb_luminance_y(cand) <= max_y:
            lo = mid
        else:
            hi = mid
    cand = (int(round(r * lo)), int(round(g * lo)), int(round(b * lo)))
    return f"#FF{cand[0]:02x}{cand[1]:02x}{cand[2]:02x}"


def _open_cover(source: str | Path | bytes) -> Any:
    """Abre una portada desde bytes (data URI decodificado) o una ruta local."""
    try:
        from PIL import Image
    except ImportError:
        return None
    if isinstance(source, (bytes, bytearray)):
        try:
            return Image.open(io.BytesIO(bytes(source)))
        except Exception:
            return None
    path = Path(source)
    if not path.is_file():
        return None
    try:
        return Image.open(path)
    except Exception:
        return None


def _decode_data_uri(data_uri: str) -> bytes | None:
    """Decodifica un ``data:image/...`` a bytes (``None`` si viene malformado)."""
    try:
        header, _, payload = data_uri.partition(",")
        if not payload:
            return None
        if ";base64" in header:
            return base64.b64decode(payload)
        return unquote(payload).encode("latin-1")
    except Exception:
        return None


def _normalize_chromatic_rgb(rgb: tuple[int, int, int]) -> tuple[int, int, int]:
    """Lleva un color cromático a valor pleno antes de aplicar el tope OLED."""
    h, s, _v = colorsys.rgb_to_hsv(rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0)
    r, g, b = colorsys.hsv_to_rgb(h, max(s, 0.35), 1.0)
    return (int(round(r * 255)), int(round(g * 255)), int(round(b * 255)))


def extract_ambient_pair(
    image: str | Path | bytes,
    *,
    max_y: float = _OLED_MAX_Y,
) -> tuple[str, str] | None:
    """Extrae 2 colores dominantes filtrando negros/grises en HSV antes de agrupar.

    Acepta una ruta local o los bytes de una portada (el caso de las pistas
    locales, cuyo ``img_url`` es un data URI). Devuelve ``None`` si la portada
    no existe, falla o es prácticamente acromática (p. ej. blanco y negro),
    caso en que el ambiente permanece apagado.
    """
    opened = _open_cover(image)
    if opened is None:
        return None
    try:
        from PIL import Image
    except ImportError:
        return None
    try:
        with opened as img:
            raw = (
                img.convert("RGB")
                .resize((64, 64), Image.Resampling.BILINEAR)
                .tobytes()
            )
    except Exception:
        return None

    bins = 36

    def _collect_bins(min_s: float, min_v: float):
        bw = [0.0] * bins
        br = [0.0] * bins
        bg = [0.0] * bins
        bb = [0.0] * bins
        count = 0
        for i in range(0, len(raw), 3):
            r, g, b = raw[i], raw[i + 1], raw[i + 2]
            h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
            if s < min_s or v < min_v:
                continue
            count += 1
            weight = s * (0.4 + 0.6 * v)
            idx = int(h * bins) % bins
            bw[idx] += weight
            br[idx] += r * weight
            bg[idx] += g * weight
            bb[idx] += b * weight
        return count, bw, br, bg, bb

    chromatic_px, bin_w, bin_r, bin_g, bin_b = _collect_bins(0.12, 0.08)
    # Portadas muy oscuras con tintes sutiles: segundo pase relajado manteniendo B/N fuera.
    if chromatic_px < 24:
        chromatic_px, bin_w, bin_r, bin_g, bin_b = _collect_bins(0.08, 0.05)
        if chromatic_px < 10:
            return None

    smoothed = [
        bin_w[(i - 1) % bins] + bin_w[i] + bin_w[(i + 1) % bins]
        for i in range(bins)
    ]

    def _cluster_rgb(center: int) -> tuple[int, int, int]:
        idxs = ((center - 1) % bins, center, (center + 1) % bins)
        tw = sum(bin_w[k] for k in idxs)
        if tw <= 0.0:
            return (128, 128, 128)
        return (
            int(round(sum(bin_r[k] for k in idxs) / tw)),
            int(round(sum(bin_g[k] for k in idxs) / tw)),
            int(round(sum(bin_b[k] for k in idxs) / tw)),
        )

    peak1 = max(range(bins), key=lambda i: smoothed[i])
    c1 = _normalize_chromatic_rgb(_cluster_rgb(peak1))

    # Segundo pico separado >= 40° (4 bins) con peso relevante
    best_peak2 = -1
    best_score2 = 0.0
    for i in range(bins):
        dist = min((i - peak1) % bins, (peak1 - i) % bins)
        if dist < 4:
            continue
        score = smoothed[i] * (1.0 + 0.25 * (dist / (bins / 2.0)))
        if score > best_score2:
            best_score2 = score
            best_peak2 = i

    if best_peak2 >= 0 and smoothed[best_peak2] >= 0.12 * smoothed[peak1]:
        c2 = _normalize_chromatic_rgb(_cluster_rgb(best_peak2))
    else:
        # Portada con fondo oscuro + 1 solo color dominante -> deriva tono análogo
        h1, s1, _ = colorsys.rgb_to_hsv(c1[0] / 255.0, c1[1] / 255.0, c1[2] / 255.0)
        r2, g2, b2 = colorsys.hsv_to_rgb((h1 + 28.0 / 360.0) % 1.0, max(0.35, s1 * 0.85), 1.0)
        c2 = (int(round(r2 * 255)), int(round(g2 * 255)), int(round(b2 * 255)))

    return (
        cap_oled_luminance(c1, max_y=max_y),
        cap_oled_luminance(c2, max_y=max_y),
    )


def extract_ascii_art(
    image: str | Path | bytes,
    *,
    cols: int = _ASCII_COLS,
    rows: int = _ASCII_ROWS,
) -> str | None:
    """Genera representación ASCII estática ``cols×rows`` desde una portada local."""
    opened = _open_cover(image)
    if opened is None:
        return None
    try:
        from PIL import Image
    except ImportError:
        return None
    try:
        with opened as img:
            gray = img.convert("L").resize((cols, rows), Image.Resampling.LANCZOS)
            px = gray.load()
    except Exception:
        return None
    if px is None:
        return None
    n_ramp = len(_ASCII_RAMP) - 1
    return "\n".join(
        "".join(_ASCII_RAMP[px[x, y] * n_ramp // 255] for x in range(cols))
        for y in range(rows)
    )


def extract_blurred_backdrop(
    image: str | Path | bytes,
    *,
    size: int = 48,
    radius: float = 6.0,
    darken: float = 0.42,
) -> bytes | None:
    """Pre-difumina una miniatura diminuta una sola vez (0 saveLayer en Flutter, ~3 KB RAM)."""
    opened = _open_cover(image)
    if opened is None:
        return None
    try:
        from PIL import Image, ImageEnhance, ImageFilter
    except ImportError:
        return None
    try:
        with opened as img:
            small = img.convert("RGB").resize((size, size), Image.Resampling.BILINEAR)
            blurred = small.filter(ImageFilter.GaussianBlur(radius=radius))
            toned = ImageEnhance.Brightness(blurred).enhance(darken)
            # Ruido ±1 con semilla fija contra bandas; PNG porque JPEG lo borraría.
            rnd = random.Random(0)
            noisy = bytes(max(0, min(255, v + rnd.randint(-1, 1))) for v in toned.tobytes())
            buf = io.BytesIO()
            Image.frombytes("RGB", toned.size, noisy).save(buf, format="PNG")
            return buf.getvalue()
    except Exception:
        return None


def resolve_local_cover(img_url: str) -> bytes | Path | None:
    """Resuelve la portada a bytes o a una ruta local para procesarla."""
    raw = upscale_cover_url((img_url or "").strip())
    if not raw:
        return None
    if raw.startswith("data:"):
        return _decode_data_uri(raw)
    if raw.startswith("file://"):
        parsed = urlparse(raw)
        p = Path(unquote(parsed.path))
        return p if p.is_file() else None
    if not raw.startswith(("http://", "https://")):
        p = Path(raw)
        return p if p.is_file() else None
    cached = cover_cache.cached_path_for_url(raw)
    if cached is not None and cached.is_file():
        return cached
    if bool(getattr(settings_store, "get_covers_online", lambda: True)()):
        return cover_cache.ensure_cached(raw)
    return None
