"""Ensayo aislado de reproducción y seek con un cliente Flet de escritorio.

Usar un archivo o URL de prueba con al menos seis segundos de audio.
Instalar los bindings del backend elegido solo en el entorno de prueba.
media-kit usa el control flet-video como adaptador Flutter de referencia.
"""

import argparse
import asyncio
import time
from pathlib import Path

import flet as ft


def probe_mpv(source: str) -> float:
    import mpv

    player = mpv.MPV(video=False, mute=True)
    try:
        player.play(source)
        player.wait_until_playing(timeout=8)
        started = time.monotonic()
        player.seek(4, reference="absolute", precision="exact")
        player.wait_for_property("time-pos", lambda pos: pos is not None and pos >= 4.2, timeout=5)
        if time.monotonic() - started >= 3:
            raise TimeoutError("seek")
        return float(player.time_pos)
    finally:
        player.terminate()


async def probe_flet(page: ft.Page, source: str, backend: str) -> float:
    if backend == "media-kit":
        import flet_video

        audio = flet_video.Video(
            playlist=[flet_video.VideoMedia(source)], autoplay=True,
            volume=0, controls=None, wakelock=False, width=2, height=2,
        )
        page.add(audio)
    else:
        import flet_audio

        audio = flet_audio.Audio(src=source, volume=0)
        page.services.append(audio)
        page.update()
        await audio.play()
    while True:
        position = await audio.get_current_position()
        if position and position.in_milliseconds > 0:
            if position.in_milliseconds >= 1000:
                raise RuntimeError("Posición inicial demasiado avanzada")
            break
        await asyncio.sleep(0.05)
    started = time.monotonic()
    await audio.seek(4000)
    while True:
        await asyncio.sleep(0.1)
        position = await audio.get_current_position()
        if time.monotonic() - started >= 3:
            raise TimeoutError("seek")
        if position and position.in_milliseconds >= 4200:
            return position.in_milliseconds / 1000


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backend", choices=("flet", "media-kit", "mpv"))
    parser.add_argument("source", help="Archivo local o URL HTTP(S) con soporte de seek")
    args = parser.parse_args()
    source = args.source
    if not source.startswith(("http://", "https://")):
        source = str(Path(source).resolve(strict=True))
    status = 1

    async def run(page: ft.Page) -> None:
        nonlocal status
        page.add(ft.Text("Prueba de audio"))
        try:
            if args.backend == "mpv":
                position = await asyncio.to_thread(probe_mpv, source)
            else:
                position = await asyncio.wait_for(probe_flet(page, source, args.backend), timeout=10)
            print(f"{args.backend}: posición tras seek a 4 s = {position:.2f} s", flush=True)
            status = 0
        except Exception as exc:
            print(f"{args.backend}: {type(exc).__name__}", flush=True)
        finally:
            await page.window.destroy()

    ft.run(run, view=ft.AppView.FLET_APP_HIDDEN)
    raise SystemExit(status)


if __name__ == "__main__":
    main()
