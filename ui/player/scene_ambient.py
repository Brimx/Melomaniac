"""ui/player/scene_ambient.py — Fondo ambiental, desenfoque y arte ASCII de la portada."""

from __future__ import annotations

import asyncio

import flet as ft

from services import settings_store
from ui.components.widgets import safe_update
from ui.player.cover_art import (
    extract_ambient_pair,
    extract_ascii_art,
    extract_blurred_backdrop,
    resolve_local_cover as _resolve_local_cover,
)
from ui.theme.tokens import MOTION_AMBIENT_MS, MOTION_PANEL_MS

_SCENE_CACHE_MAX = 64


def _should_animate_ambient(scene) -> bool:
    # El cross-fade continuo de AnimatedOpacity full-screen dispara saveLayer()
    # a 120 Hz y dispara la VRAM en Windows (flutter#198550); el gradiente
    # radial OLED se mantiene estático a opacity=1.0 (0 saveLayer).
    return False


def _apply_ambient_pair(
    scene,
    pair: tuple[str, str] | None,
    *,
    blur_bytes: bytes | None = None,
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
    if pair is None and not has_blur:
        scene._amb_host.visible = False
        scene._amb_cycling = False
        scene._safe_update()
        return
    if pair is not None:
        c1, c2 = pair
        scene._amb_a1.gradient = ft.RadialGradient(
            center=ft.Alignment(-0.6, 0.7),
            radius=0.95,
            colors=[c1, ft.Colors.TRANSPARENT],
            stops=[0.0, 1.0],
        )
        scene._amb_a2.gradient = ft.RadialGradient(
            center=ft.Alignment(0.7, -0.75),
            radius=0.85,
            colors=[c2, ft.Colors.TRANSPARENT],
            stops=[0.0, 1.0],
        )
        scene._amb_b1.gradient = ft.RadialGradient(
            center=ft.Alignment(0.65, 0.65),
            radius=0.95,
            colors=[c2, ft.Colors.TRANSPARENT],
            stops=[0.0, 1.0],
        )
        scene._amb_b2.gradient = ft.RadialGradient(
            center=ft.Alignment(-0.65, -0.7),
            radius=0.85,
            colors=[c1, ft.Colors.TRANSPARENT],
            stops=[0.0, 1.0],
        )
        scene._amb_a.visible = True
    else:
        scene._amb_a.visible = False
    scene._amb_host.visible = True
    scene._amb_a.animate_opacity = None
    scene._amb_b.animate_opacity = None
    scene._amb_a.opacity = 1.0
    scene._amb_b.opacity = 0.0
    scene._amb_b.visible = False
    scene._amb_phase = False
    scene._amb_cycling = False
    if pair is not None and getattr(scene, "_scene_cava", None) is not None:
        try:
            scene._scene_cava.set_palette(pair)
        except Exception:
            pass
    safe_update(scene._amb_host)
    scene._sync_motion_state()


def _sync_ambient_blur_motion(scene, active: bool) -> None:
    """Rotación GPU lenta del fondo pre-difuminado (0 saveLayer, ~3 KB RAM)."""
    import math

    want = bool(active)
    if want and not scene._amb_blur_spinning:
        scene._amb_blur_spinning = True
        scene._amb_blur_angle += math.tau
        scene._amb_blur_rotator.animate_rotation = ft.Animation(
            MOTION_AMBIENT_MS * 2, ft.AnimationCurve.LINEAR
        )
        scene._amb_blur_rotator.rotate = ft.Rotate(
            scene._amb_blur_angle, alignment=ft.Alignment.CENTER
        )
        safe_update(scene._amb_blur_rotator)
    elif not want and scene._amb_blur_spinning:
        scene._amb_blur_spinning = False
        scene._amb_blur_rotator.animate_rotation = ft.Animation(
            MOTION_PANEL_MS, ft.AnimationCurve.EASE_OUT
        )
        safe_update(scene._amb_blur_rotator)


def _on_ambient_blur_end(scene, _e=None) -> None:
    import math

    if not scene._amb_blur_spinning or not scene._is_open or scene._reduce_motion_setting:
        scene._amb_blur_spinning = False
        return
    if not bool(getattr(scene.player_bar, "is_playing", False)):
        scene._amb_blur_spinning = False
        return
    scene._amb_blur_angle += math.tau
    scene._amb_blur_rotator.rotate = ft.Rotate(
        scene._amb_blur_angle, alignment=ft.Alignment.CENTER
    )
    safe_update(scene._amb_blur_rotator)


def _trigger_ambient_step(scene) -> None:
    if not scene._should_animate_ambient():
        scene._amb_cycling = False
        return
    scene._amb_cycling = True
    scene._amb_phase = not scene._amb_phase
    scene._amb_a.opacity = 0.0 if scene._amb_phase else 1.0
    scene._amb_b.opacity = 1.0 if scene._amb_phase else 0.0
    safe_update(scene._amb_a)
    safe_update(scene._amb_b)


def _on_ambient_cycle_end(scene, _e=None) -> None:
    if scene._should_animate_ambient():
        scene._trigger_ambient_step()
    else:
        scene._amb_cycling = False


def _apply_ascii_art(scene, ascii_art: str | None) -> None:
    scene._ascii_txt.value = ascii_art or ""
    scene._ascii_layer.visible = bool(ascii_art) and scene._show_amb_setting
    safe_update(scene._ascii_layer)


def _refresh_ambient_for_cover(scene, img_url: str) -> None:
    if not scene._is_open:
        return
    if img_url == scene._last_cover_url:
        return
    scene._last_cover_url = img_url
    scene._amb_gen += 1
    gen = scene._amb_gen
    if not img_url or not scene._show_amb_setting:
        scene._apply_ascii_art(None)
        scene._apply_ambient_pair(None)
        return
    if img_url in scene._amb_cache:
        scene._apply_ascii_art(scene._ascii_cache.get(img_url))
        scene._apply_ambient_pair(
            scene._amb_cache[img_url],
            blur_bytes=scene._blur_cache.get(img_url),
        )
        return

    async def _load() -> None:
        def _worker() -> tuple[tuple[str, str] | None, str | None, bytes | None]:
            path = _resolve_local_cover(img_url)
            if path is None:
                return None, None, None
            return (
                extract_ambient_pair(path),
                extract_ascii_art(path),
                extract_blurred_backdrop(path) if settings_store.get_scene_blur_bg() else None,
            )

        pair, ascii_art, blur_bytes = await asyncio.to_thread(_worker)
        if gen != scene._amb_gen or scene._disposed:
            return
        if len(scene._amb_cache) >= _SCENE_CACHE_MAX:
            scene._amb_cache.pop(next(iter(scene._amb_cache)), None)
        scene._amb_cache[img_url] = pair
        if blur_bytes is not None:
            if len(scene._blur_cache) >= _SCENE_CACHE_MAX:
                scene._blur_cache.pop(next(iter(scene._blur_cache)), None)
            scene._blur_cache[img_url] = blur_bytes
        if ascii_art is not None:
            if len(scene._ascii_cache) >= _SCENE_CACHE_MAX:
                scene._ascii_cache.pop(next(iter(scene._ascii_cache)), None)
            scene._ascii_cache[img_url] = ascii_art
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
