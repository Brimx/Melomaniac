"""ui/player/scene_ambient.py — Fondo ambiental, desenfoque y arte ASCII de la portada."""

from __future__ import annotations

import asyncio
import io
import math
import random
from functools import lru_cache

import flet as ft

from services import settings_store
from ui.components.widgets import safe_update
from ui.player.cover_art import (
    extract_ambient_pair,
    extract_ascii_art,
    extract_blurred_backdrop,
    resolve_local_cover as _resolve_local_cover,
)
from ui.player.motion_driver import DriftMotion, MotionDriver
from ui.theme.tokens import (
    AMBIENT_BLOB_PX,
    MOTION_AMBIENT_DRIFT_MS,
    MOTION_AMBIENT_FADE_MS,
)

_SCENE_CACHE_MAX = 64

# (alineación x, alineación y, radio sobre el lado corto, alfa central, destinos)
# Los destinos son (dx, dy, escala) con dx/dy como fracción de la vista.
_BLOBS = (
    (-0.6, 0.7, 0.95, 1.0, ((0.0, 0.0, 1.0), (0.08, -0.06, 1.08), (0.02, -0.11, 0.96), (-0.05, -0.04, 1.04))),
    (0.7, -0.75, 0.85, 1.0, ((0.0, 0.0, 1.04), (-0.09, 0.05, 0.95), (-0.03, 0.11, 1.1), (0.04, 0.05, 1.0))),
    (0.55, 0.55, 0.7, 0.7, ((0.0, 0.0, 0.96), (-0.07, -0.08, 1.1), (-0.11, 0.01, 1.0), (-0.04, 0.07, 1.06))),
)


@lru_cache(maxsize=48)
def _blob_png(color: str, alpha: float, seed: int) -> bytes | None:
    """Mancha con caída gaussiana hasta alfa 0 y ruido leve (evita bandas)."""
    try:
        from PIL import Image
    except ImportError:
        return None
    rgb = bytes.fromhex(color[-6:])
    side = AMBIENT_BLOB_PX
    half = (side - 1) / 2.0
    tail = math.exp(-3.0)
    rnd = random.Random(seed)
    data = bytearray()
    for y in range(side):
        for x in range(side):
            d2 = ((x - half) ** 2 + (y - half) ** 2) / (half * half)
            a = max(0.0, math.exp(-3.0 * d2) - tail) / (1.0 - tail) * alpha * 255.0
            data.extend(max(0, min(255, c + rnd.randint(-2, 2))) for c in rgb)
            data.append(max(0, min(255, round(a) + rnd.randint(-1, 1))) if a >= 1.0 else 0)
    buf = io.BytesIO()
    Image.frombytes("RGBA", (side, side), bytes(data)).save(buf, format="PNG")
    return buf.getvalue()


def _blob_colors(pair: tuple[str, str]) -> tuple[str, str, str]:
    """Los 2 colores de la portada y un tercer tono mezcla de ambos."""
    a, b = (bytes.fromhex(c[-6:]) for c in pair)
    mix = "".join(f"{(x + y) // 2:02x}" for x, y in zip(a, b))
    return pair[0], pair[1], f"#FF{mix}"


def _blob_pngs(pair: tuple[str, str]) -> list[bytes | None]:
    return [
        _blob_png(color, spec[3], seed)
        for seed, (color, spec) in enumerate(zip(_blob_colors(pair), _BLOBS))
    ]


def _build_ambient_blobs() -> tuple[ft.Stack, list[MotionDriver]]:
    """Grupo de manchas (un quad cada una) y el driver de deriva de cada una."""
    drivers: list[MotionDriver] = []
    for spec, period in zip(_BLOBS, MOTION_AMBIENT_DRIFT_MS):
        blob = ft.Container(
            content=ft.AnimatedSwitcher(
                content=ft.Container(),
                duration=MOTION_AMBIENT_FADE_MS,
                reverse_duration=MOTION_AMBIENT_FADE_MS,
            ),
        )
        drivers.append(MotionDriver(blob, DriftMotion(blob, waypoints=spec[4], period_ms=period)))
    stack = ft.Stack(expand=True, visible=False, controls=[d.control for d in drivers])
    return stack, drivers


class AmbientLayer:
    """Las tres manchas, sus drivers, su tamaño y su generación.

    «Reproduciendo» y el panel del mini reproductor tienen cada uno la suya.
    """

    def __init__(self) -> None:
        self.stack, self.drivers = _build_ambient_blobs()
        self.size = (0.0, 0.0)
        self.gen = 0

    def layout(self, width: float, height: float, *, force: bool = False, update: bool = True) -> None:
        """Coloca y dimensiona las manchas según la vista."""
        if width <= 0 or height <= 0:
            return
        if not force and (width, height) == self.size:
            return
        self.size = (width, height)
        for driver, (ax, ay, radius, _alpha, _points) in zip(self.drivers, _BLOBS):
            side = 2.0 * radius * min(width, height)
            blob = driver.control
            blob.left = (ax + 1.0) / 2.0 * width - side / 2.0
            blob.top = (ay + 1.0) / 2.0 * height - side / 2.0
            blob.width = blob.height = side
            driver.motion.unit = (width / side, height / side)
            image = blob.content.content
            if isinstance(image, ft.Image):
                image.width = image.height = side
        if update:
            safe_update(self.stack)

    def set_colors(
        self, pair: tuple[str, str], *, fade_ms: int, force: bool = False, key_suffix: object = ""
    ) -> None:
        for driver, png, color in zip(self.drivers, _blob_pngs(pair), _blob_colors(pair)):
            switcher = driver.control.content
            switcher.duration = switcher.reverse_duration = fade_ms
            cur_img = switcher.content
            same_key = getattr(cur_img, "key", None) == color
            same_size = (
                isinstance(cur_img, ft.Image)
                and cur_img.width == driver.control.width
                and cur_img.height == driver.control.height
            )
            if png is None or (not force and same_key and same_size):
                continue
            switcher.content = ft.Image(
                key=f"{color}_{key_suffix}" if force else color,
                src=png,
                width=driver.control.width,
                height=driver.control.height,
                fit=ft.BoxFit.FILL,
                gapless_playback=True,
            )

    def clear(self) -> None:
        self.gen += 1
        for idx, driver in enumerate(self.drivers):
            switcher = driver.control.content
            if isinstance(switcher.content, ft.Image):
                switcher.content = ft.Container(key=f"amb_empty_{idx}_{self.gen}")

    def set_motion(self, active: bool) -> None:
        """Deriva lenta de las manchas; quietas en su sitio cuando no procede."""
        for driver in self.drivers:
            driver.set(active)


def _ensure_ambient_layout(scene, *, update: bool = False) -> None:
    """Garantiza dimensiones y posición válidas de las manchas antes de pintarlas."""
    w, h = scene._amb.size
    if w <= 0 or h <= 0:
        page = getattr(scene, "_page_ref", None)
        win = getattr(page, "window", None) if page is not None else None
        w = float(
            getattr(scene, "_scene_w", 0)
            or getattr(page, "width", 0)
            or getattr(win, "width", 0)
            or 420.0
        )
        h = float(
            getattr(page, "height", 0)
            or getattr(win, "height", 0)
            or 800.0
        )
    scene._amb.layout(w, h, force=any(d.control.width is None for d in scene._amb_drivers), update=update)


def _layout_ambient(scene, width: float, height: float, *, force: bool = False, update: bool = True) -> None:
    scene._amb.layout(width, height, force=force, update=update)


def _set_blob_colors(scene, pair: tuple[str, str], *, force: bool = False) -> None:
    _ensure_ambient_layout(scene, update=False)
    fade_ms = 0 if scene._reduce_motion_setting else MOTION_AMBIENT_FADE_MS
    scene._amb.set_colors(pair, fade_ms=fade_ms, force=force, key_suffix=scene._open_gen)


def _apply_ambient_pair(
    scene,
    pair: tuple[str, str] | None,
    *,
    blur_bytes: bytes | None = None,
    publish: bool = True,
    force_blobs: bool = False,
) -> None:
    scene._amb_active_pair = pair
    has_blur = bool(blur_bytes) and settings_store.get_scene_blur_bg()
    if has_blur:
        scene._amb_blur_img.src = blur_bytes
        scene._amb_blur_img.visible = True
        scene._amb_blur_clip.visible = True
    else:
        scene._amb_blur_img.visible = False
        scene._amb_blur_clip.visible = False
    if pair is not None:
        _set_blob_colors(scene, pair, force=force_blobs)
        if getattr(scene, "_scene_cava", None) is not None:
            try:
                scene._scene_cava.set_palette(pair)
            except Exception:
                pass
    else:
        scene._amb.clear()
    scene._sync_motion_state(publish=publish)


def _sync_ambient_motion(scene, active: bool) -> None:
    scene._amb.set_motion(active)


def _apply_ascii_art(scene, ascii_art: str | None, *, publish: bool = True) -> None:
    scene._ascii_txt.value = ascii_art or ""
    scene._ascii_layer.visible = bool(ascii_art) and scene._show_amb_setting
    if publish:
        safe_update(scene._ascii_layer)


def _refresh_ambient_for_cover(
    scene,
    img_url: str,
    *,
    force: bool = False,
    publish: bool = True,
) -> None:
    if not scene._is_open:
        return
    if (
        not force
        and img_url == scene._last_cover_url
        and (not img_url or scene._amb_active_pair is not None or img_url in scene._amb_cache)
    ):
        return
    scene._last_cover_url = img_url
    scene._amb_gen += 1
    gen = scene._amb_gen
    if not img_url or not scene._show_amb_setting:
        scene._apply_ascii_art(None, publish=publish)
        scene._apply_ambient_pair(None, publish=publish)
        return
    if img_url in scene._amb_cache:
        scene._apply_ascii_art(scene._ascii_cache.get(img_url), publish=publish)
        scene._apply_ambient_pair(
            scene._amb_cache[img_url],
            blur_bytes=scene._blur_cache.get(img_url),
            publish=publish,
            force_blobs=force,
        )
        return

    async def _load() -> None:
        def _worker() -> tuple[bool, tuple[str, str] | None, str | None, bytes | None]:
            try:
                path = _resolve_local_cover(img_url)
                if path is None:
                    return False, None, None, None
                pair = extract_ambient_pair(path)
                if pair is not None:
                    _blob_pngs(pair)  # precalienta la caché fuera del bucle de UI
                return (
                    True,
                    pair,
                    extract_ascii_art(path),
                    extract_blurred_backdrop(path) if settings_store.get_scene_blur_bg() else None,
                )
            except Exception:
                return False, None, None, None

        resolved_ok, pair, ascii_art, blur_bytes = await asyncio.to_thread(_worker)
        if gen != scene._amb_gen or scene._disposed:
            return
        # Solo cachea None si la imagen realmente se leyó (acromática), nunca por error/red.
        if resolved_ok:
            if len(scene._amb_cache) >= _SCENE_CACHE_MAX:
                scene._amb_cache.pop(next(iter(scene._amb_cache)), None)
            scene._amb_cache[img_url] = pair
        else:
            if scene._last_cover_url == img_url:
                scene._last_cover_url = None
        if blur_bytes is not None:
            if len(scene._blur_cache) >= _SCENE_CACHE_MAX:
                scene._blur_cache.pop(next(iter(scene._blur_cache)), None)
            scene._blur_cache[img_url] = blur_bytes
        if ascii_art is not None:
            if len(scene._ascii_cache) >= _SCENE_CACHE_MAX:
                scene._ascii_cache.pop(next(iter(scene._ascii_cache)), None)
            scene._ascii_cache[img_url] = ascii_art
        if not scene._is_open:
            scene._amb_active_pair = pair
            return
        scene._apply_ascii_art(ascii_art)
        scene._apply_ambient_pair(pair, blur_bytes=blur_bytes)

    try:
        asyncio.get_running_loop().create_task(_load())
    except RuntimeError:
        run_task = getattr(scene._page_ref, "run_task", None)
        if callable(run_task):
            try:
                run_task(_load)
            except Exception:
                pass
