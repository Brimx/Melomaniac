"""services/platforms/youtube.py — Cliente de YouTube Music para MusicApiService."""

from __future__ import annotations

import asyncio
from functools import partial
import re
import threading
import time
from typing import Callable, Optional
from urllib.parse import quote

import requests

from core.i18n import t
from core.config import DEFAULT_COOLDOWN, YOUTUBE_HTTP_TIMEOUT as CFG_YOUTUBE_HTTP_TIMEOUT
from engine.match import (
    _fuzzy_scores_triple,
    _ideal_pass_hunter,
    _joji_trikeyword_query,
    _yt_select_best,
    duration_to_seconds,
)
from services.platforms._common import (
    missing_occurrences,
    GLOBAL_API_SEMAPHORE,
    _as_text,
    catalog_album_item,
    catalog_artist_item,
    catalog_song_item,
)
from core.models import PlaylistMeta, SearchResult, Track
from services import browser_session
from services.authentication import (
    RejectedCredentialsMessage,
    SessionRejectedError,
    missing_session_error,
    youtube_http_status,
)
from services.circuit_breaker import RateLimitError
from engine.normalizer import _normalize_title, build_search_query, normalize_isrc
from core.library_models import PlaylistSummary

# Mensaje de error para sesión expirada de YouTube Music
_YTM_401_MSG = (
    "[ERROR] YouTube Music: la sesión de config/browser.json fue rechazada. "
    "Renueva Cookie + Authorization desde el navegador."
)


def _is_ytm_unauthorized(exc: BaseException) -> bool:
    """
    Detecta si una excepción es un error de autenticación (HTTP 401) de YouTube Music.
    
    Verifica múltiples indicadores de 401:
    - String "401" en el mensaje de error
    - String "unauthorized" en el mensaje
    - Atributo response.status_code == 401
    
    Args:
        exc: Excepción capturada durante llamada a API de YouTube Music.
    
    Returns:
        True si es un HTTP 401, False en caso contrario.
    
    Note:
        Un 401 indica que los headers de config/browser.json han expirado y
        necesitan ser renovados desde el navegador.
    """
    status = youtube_http_status(exc)
    return status == 401 if status is not None else any(
        marker in str(exc).lower() for marker in ("unauthorized", "sign in", "login")
    )


def _is_ytm_rate_limited(exc: BaseException) -> bool:
    """Detecta HTTP 429/423 en errores de ytmusicapi o requests."""
    status = youtube_http_status(exc)
    if status in (429, 423):
        return True
    msg = str(exc).lower()
    return any(marker in msg for marker in ("too many requests", "rate limit", "rate-limit"))


def _ytm_sign_in_required(response: dict) -> bool:
    """Recognize the successful HTTP response YTMusic returns when logged out."""
    pending = [response]
    while pending:
        node = pending.pop()
        if isinstance(node, dict):
            renderer = node.get("messageRenderer")
            if isinstance(renderer, dict):
                text_nodes = [renderer]
                parts = []
                while text_nodes:
                    current = text_nodes.pop()
                    if isinstance(current, dict):
                        for key, value in current.items():
                            if key in ("text", "simpleText") and isinstance(value, str):
                                parts.append(value)
                            else:
                                text_nodes.append(value)
                    elif isinstance(current, list):
                        text_nodes.extend(current)
                message = " ".join(parts).lower()
                if any(marker in message for marker in ("sign in", "sign-in", "log in", "login")):
                    return True
            pending.extend(node.values())
        elif isinstance(node, list):
            pending.extend(node)
    return False


def _active_youtube_handle(response: dict) -> str | None:
    """El menú de cuenta autenticada acredita el handle del canal activo."""
    handles: set[str] = set()
    for action in response.get("actions") or ():
        try:
            header = action["openPopupAction"]["popup"]["multiPageMenuRenderer"]["header"][
                "activeAccountHeaderRenderer"
            ]
            value = header["channelHandle"]["runs"][0]["text"]
            name = header["accountName"]["runs"][0]["text"]
        except (KeyError, IndexError, TypeError):
            continue
        if name and isinstance(value, str) and re.fullmatch(r"@[\w.\-·]{1,40}", value):
            handles.add(value)
    return next(iter(handles)) if len(handles) == 1 else None


try:
    from ytmusicapi import YTMusic
    from ytmusicapi.exceptions import YTMusicServerError
    HAS_YTMUSIC = True
except ImportError:
    HAS_YTMUSIC = False


class YouTubeClient:
    """Cliente de YouTube Music encapsulado tras ``MusicApiService``."""

    def __init__(self, timeout: float = CFG_YOUTUBE_HTTP_TIMEOUT) -> None:
        self._ytm = None
        self.library_session = object()
        self._ytm_anon = None
        self._ytm_lock = threading.RLock()
        self.auth_error: str = ""
        self.session_source: str = ""
        self.preferred_source: Optional[str] = None
        # ytmusicapi exige isinstance(requests_session, requests.Session) (ytmusic.py:226).
        # El cliente anónimo lleva sesión propia: en una compartida, las cookies
        # que Google devuelve a la cuenta viajarían en las búsquedas anónimas.
        self._yt_http_session = requests.Session()
        self._yt_anon_session = requests.Session()
        self._sync_http_session_tls()
        for session in (self._yt_http_session, self._yt_anon_session):
            session.request = partial(session.request, timeout=timeout)

    def _sync_http_session_tls(self) -> None:
        from core.platform import android_tls_verify, is_android

        if is_android():
            self._yt_http_session.verify = self._yt_anon_session.verify = android_tls_verify()

    def cleanup(self) -> None:
        """Cierra la sesión HTTP y descarta el cliente autenticado."""
        for session in (self._yt_http_session, self._yt_anon_session):
            try:
                session.close()
            except OSError:
                pass
        self._ytm = None
        self.library_session = object()
        self._ytm_anon = None

    def _ytm_anon_client(self):
        """Cliente ``YTMusic`` anónimo reutilizable para catálogo y lecturas públicas."""
        if not HAS_YTMUSIC:
            return None
        with self._ytm_lock:
            self._sync_http_session_tls()
            if self._ytm_anon is None:
                self._ytm_anon = YTMusic(requests_session=self._yt_anon_session)
            return self._ytm_anon

    def _ytm_public_client(self):
        """Usa la sesión autenticada si existe; si no, cae al cliente anónimo."""
        if not HAS_YTMUSIC:
            return None
        if self._ytm is not None:
            return self._ytm
        return self._ytm_anon_client()

    def _call_public_ytm(self, op: Callable):
        """Ejecuta una lectura pública de catálogo con respaldo anónimo ante 401."""
        client = self._ytm_public_client()
        if client is None:
            return None
        try:
            return op(client)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            if client is self._ytm and _is_ytm_unauthorized(exc):
                anon = self._ytm_anon_client()
                if anon is not None:
                    return op(anon)
            raise

    def _search_anon_first(self, query: str, kind: str, limit: int) -> list:
        """Búsqueda de canciones sin sesión; la cuenta queda de respaldo.

        Con sesión, YouTube Music suele omitir la versión oficial de ``songs``.
        El respaldo cubre bloqueos regionales o de consentimiento al anónimo.
        """
        signed = self._ytm
        anon_answered = False
        try:
            anon = self._ytm_anon_client()
            if anon is not None:
                raw = anon.search(query, filter=kind, limit=limit)
                anon_answered = True
                if raw:
                    return list(raw)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            if signed is None or _is_ytm_rate_limited(exc):
                raise
        if signed is None:
            return []
        try:
            return list(signed.search(query, filter=kind, limit=limit) or [])
        except Exception as exc:  # pylint: disable=broad-exception-caught
            if anon_answered and _is_ytm_unauthorized(exc):
                return []
            raise

    def ensure_ready(self) -> None:
        """Inicialización perezosa homogénea (YouTube inicializa bajo demanda)."""

    def _ytm_library_playlists(self, limit: int | None):
        """Read playlists and reject YTMusic's successful logged-out message."""
        client = self._ytm
        send_request = client._send_request

        def _checked_request(endpoint, body, additionalParams=""):
            response = send_request(endpoint, body, additionalParams)
            if _ytm_sign_in_required(response):
                raise SessionRejectedError("Sign in required: YouTube Music rejected the session.")
            return response

        client._send_request = _checked_request
        try:
            return client.get_library_playlists(limit=limit)
        finally:
            client._send_request = send_request

    async def init_youtube(self, creds: Optional[dict] = None) -> bool:
        return await asyncio.to_thread(self._sync_init_youtube, creds)

    def _sync_init_youtube(self, creds: Optional[dict] = None) -> bool:
        with self._ytm_lock:
            self._sync_http_session_tls()
            return self._sync_init_youtube_locked(creds)

    def _sync_init_youtube_locked(
        self, creds: Optional[dict] = None, *, retry_rejected: bool = True,
    ) -> bool:
        if not HAS_YTMUSIC:
            self.auth_error = t("services.auth.ytmusicapi_missing")
            return False
        candidates = (
            [("manual", creds)]
            if creds is not None
            else list(browser_session.youtube_candidates(self.preferred_source))
        )
        if not candidates:
            eff = browser_session.effective_preferred_source(self.preferred_source, "YouTube Music")
            diag = browser_session.browser_diagnostic_note(eff)
            self.auth_error = missing_session_error(eff, "config/browser.json", diag)
            self.session_source = ""
            self._ytm = None
            self.library_session = object()
            return False

        last_err = ""
        browser_rejected = False
        for source, headers in candidates:
            try:
                self._ytm = YTMusic(auth=headers, requests_session=self._yt_http_session)
                self.library_session = object()
                self._ytm_library_playlists(limit=1)
                self.auth_error = ""
                self.session_source = source
                return True
            except Exception as exc:  # pylint: disable=broad-exception-caught
                message = str(exc)
                rejected = (
                    isinstance(exc, SessionRejectedError)
                    or getattr(getattr(exc, "response", None), "status_code", None) == 401
                    or (isinstance(exc, YTMusicServerError) and message.startswith("Server returned HTTP 401:"))
                )
                last_err = RejectedCredentialsMessage(message) if rejected else message
                if rejected and creds is None and source not in browser_session._MANUAL_SOURCES:
                    browser_rejected = True
                if _is_ytm_unauthorized(exc):
                    print(_YTM_401_MSG)
                else:
                    print(f"[YouTube Music] init failed ({source}): {exc}")
                self._ytm = None
                self.library_session = object()
        if browser_rejected and retry_rejected:
            # Google rota las cookies: releer el navegador y probar una sola vez más.
            browser_session.invalidate_cookies()
            return self._sync_init_youtube_locked(retry_rejected=False)
        self.auth_error = last_err or t("services.auth.check_failed", platform="YouTube Music")
        self.session_source = ""
        return False

    def _has_browser_session(self) -> bool:
        source = self.session_source
        return bool(source) and source != "manual" and source not in browser_session._MANUAL_SOURCES

    def _refresh_rejected_session(self, failed_client) -> bool:
        """Relee las cookies del navegador y reconstruye la sesión rechazada.

        ``True`` si queda una sesión nueva lista. No repite la operación: eso lo
        decide quien llama (solo las lecturas).
        """
        with self._ytm_lock:
            if self._ytm is not None and self._ytm is not failed_client:
                return True  # otro hilo ya la reconstruyó
            if not self._has_browser_session():
                return False
            browser_session.invalidate_cookies()
            return self._sync_init_youtube_locked(retry_rejected=False)

    async def current_account_id(self) -> str | None:
        """Obtiene el ID de canal de la sesión activa sin iniciar otro login."""
        async with GLOBAL_API_SEMAPHORE:
            return await asyncio.to_thread(self._current_account_id)

    def _current_account_id(self) -> str | None:
        client = self._ytm
        if client is None or self.auth_error:
            return None
        try:
            # API interna usada también por get_account_info en ytmusicapi reciente.
            client._check_auth()
            handle = _active_youtube_handle(client._send_request("account/account_menu", {}))
            if not handle:
                return None
            resolved = client._send_request(
                "navigation/resolve_url",
                {"url": "https://music.youtube.com/@" + quote(handle[1:], safe="")},
            )
            channel = resolved["endpoint"]["browseEndpoint"]["browseId"]
            if client is self._ytm and isinstance(channel, str) and re.fullmatch(r"UC[A-Za-z0-9_-]{22}", channel):
                return channel
        except Exception:
            # El proveedor puede cambiar su API interna. No se deduce identidad de cookies.
            return None
        return None

    def _read_youtube_playlist(self, pid: str) -> dict:
        if not HAS_YTMUSIC:
            raise RuntimeError("ytmusicapi no instalado.")
        if not self._ytm:
            self._sync_init_youtube()
        ytm_client = self._ytm
        is_likes = (pid or "").strip().upper() in ("LM", "VLLM")
        if ytm_client is not None:
            try:
                return ytm_client.get_playlist(pid, limit=None)
            except Exception as exc:  # pylint: disable=broad-exception-caught
                if not _is_ytm_unauthorized(exc):
                    raise
                if self._refresh_rejected_session(ytm_client):
                    try:
                        return self._ytm.get_playlist(pid, limit=None)
                    except Exception as retry_exc:  # pylint: disable=broad-exception-caught
                        if not _is_ytm_unauthorized(retry_exc):
                            raise
                        exc = retry_exc
                self.auth_error = str(exc)
                if is_likes:
                    raise RuntimeError("Sesion YouTube Music expirada (401). Renueva config/browser.json.") from exc

        if is_likes:
            raise RuntimeError("Tus «Me gusta» de YouTube Music requieren sesión activa.")
        anonymous = YTMusic(requests_session=self._yt_http_session)
        try:
            return anonymous.get_playlist(pid, limit=None)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            if _is_ytm_unauthorized(exc) or "private" in str(exc).lower() or "404" in str(exc):
                raise RuntimeError(
                    "Esta playlist de YouTube Music es privada o requiere sesión activa."
                ) from exc
            raise

    def _sync_fetch_youtube(self, pid: str, cb) -> tuple[PlaylistMeta, list[Track]]:
        pl = self._read_youtube_playlist(pid)
        name  = pl.get("title", "YouTube Playlist")
        description = _as_text(pl.get("description"))
        raw   = pl.get("tracks", [])
        total = len(raw)
        tracks = []
        for i, tr in enumerate(raw, 1):
            thumbs = tr.get("thumbnails", [])
            vid = tr.get("videoId") or ""
            dur_str = tr.get("duration") or "0:00"
            dur_s = int(tr.get("duration_seconds") or 0) or (duration_to_seconds(dur_str) or 0)
            tracks.append(Track(
                id=vid, name=tr["title"],
                artist=", ".join(a["name"] for a in tr.get("artists", [])),
                album=(tr.get("album") or {}).get("name", "Single"),
                duration=dur_str,
                img_url=thumbs[-1]["url"] if thumbs else "",
                platform="YouTube Music",
                duration_ms=dur_s * 1000 if dur_s > 0 else 0,
                isrc=normalize_isrc(tr.get("isrc")),
                source_url=f"https://music.youtube.com/watch?v={vid}" if vid else "",
                genre="",  # §10 pendiente fuente externa para YTM
            ))
            if cb and i % 50 == 0:
                cb(i, total, name)
        expected = pl.get("trackCount")
        known_total = isinstance(expected, int) and expected >= 0
        owned = pl.get("owned")
        return PlaylistMeta(name=name, description=description,
                            source_total=expected if known_total else None,
                            read_complete=known_total and expected == len(tracks),
                            entry_ids=tuple(str(item.get("setVideoId") or "") for item in raw),
                            can_edit=owned if isinstance(owned, bool) else None), tracks

    @staticmethod
    def _ytm_cover_best(thumbnails) -> str:
        if not thumbnails:
            return ""
        try:
            # ytmusicapi ordena ascendente; mayor resolución al final
            return sorted(thumbnails, key=lambda t: t.get("width", 0))[-1].get("url", "")
        except Exception:
            return thumbnails[-1].get("url", "") if thumbnails else ""

    def _sync_list_ytm(self) -> list[PlaylistSummary]:
        try:
            with self._ytm_lock:
                if not self._ytm:
                    self._sync_init_youtube_locked()
                if not self._ytm:
                    raise RuntimeError(
                        "YouTube Music no disponible. Comprueba config/browser.json."
                    )
                client = self._ytm
                try:
                    raw = self._ytm_library_playlists(limit=None)
                except Exception as exc:  # pylint: disable=broad-exception-caught
                    if not _is_ytm_unauthorized(exc) or not self._refresh_rejected_session(client):
                        raise
                    raw = self._ytm_library_playlists(limit=None)
        except Exception as exc:
            if _is_ytm_unauthorized(exc):
                raise RuntimeError("Sesion YouTube Music expirada (401). Renueva config/browser.json.") from exc
            raise
        out: list[PlaylistSummary] = []
        for pl in raw or []:
            pid = str(pl.get("playlistId") or pl.get("browseId") or "").strip()
            if not pid:
                continue
            name = str(pl.get("title") or "Playlist").strip()
            desc = _as_text(pl.get("description"))
            count = 0
            try:
                count = int(str(pl.get("count") or pl.get("trackCount") or 0).strip() or 0)
            except Exception:
                count = 0
            thumbs = pl.get("thumbnails") or pl.get("thumbnail") or []
            if isinstance(thumbs, dict):
                thumbs = [thumbs]
            cover = self._ytm_cover_best(thumbs if isinstance(thumbs, list) else [])
            out.append(PlaylistSummary(
                platform="YouTube Music",
                id=pid,
                name=name,
                description=desc,
                track_count=count,
                cover_urls=[cover] if cover else [],
                external_url=f"https://music.youtube.com/playlist?list={pid}",
            ))
        return out

    def _yt_pack_result(self, chosen: dict, orig_name: str, orig_artist: str,
                        local_duration_s: Optional[int] = None) -> SearchResult:
        from engine.match import pack_search_result

        found_title = chosen.get("title", "")
        farts = ", ".join(
            a.get("name", "") for a in (chosen.get("artists") or []) if isinstance(a, dict)
        )
        return pack_search_result(
            chosen.get("videoId"), found_title, farts, orig_name, orig_artist,
            isrc=normalize_isrc(chosen.get("isrc")),
            orig_duration_s=local_duration_s,
            found_duration_s=(
                chosen.get("duration_seconds") or duration_to_seconds(chosen.get("duration", ""))
            ),
        )

    def _yt_sync_search_round(self, query, orig_name, orig_artist, local_duration_s, cached_results=None):
        results = cached_results if cached_results is not None else self._yt_search_songs_sync(query)
        if not results:
            return False, None
        chosen = _yt_select_best(orig_name, orig_artist, results, local_duration_s)
        if not chosen:
            return True, None
        found_title = chosen.get("title", "")
        farts = ", ".join(a.get("name", "") for a in (chosen.get("artists") or []) if isinstance(a, dict))
        comb, tit, art = _fuzzy_scores_triple(orig_name, orig_artist, found_title, farts)
        return True, (chosen, comb, tit, art)

    def _yt_search_songs_sync(self, query: str) -> list:
        return self._search_anon_first(query, "songs", 5)

    def _yt_track_from_search_item(
        self,
        item: dict,
        *,
        fallback_album: str = "",
        fallback_img: str = "",
        fallback_album_artist: str = "",
        fallback_release_date: str = "",
        track_number: int = 0,
    ) -> Optional[Track]:
        vid = str(item.get("videoId") or "").strip()
        if not vid:
            return None
        artists = ", ".join(
            a.get("name", "") for a in (item.get("artists") or [])
            if isinstance(a, dict) and a.get("name")
        )
        album_raw = item.get("album")
        if isinstance(album_raw, dict):
            album_name = str(album_raw.get("name") or fallback_album or "")
        elif isinstance(album_raw, str):
            album_name = album_raw or fallback_album
        else:
            album_name = fallback_album
        dur_s = item.get("duration_seconds")
        if dur_s is None and item.get("duration"):
            dur_s = duration_to_seconds(item.get("duration", "0:00"))
        img_url = self._ytm_cover_best(item.get("thumbnails") or []) or fallback_img
        return Track(
            id=vid,
            name=str(item.get("title") or "Unknown"),
            artist=artists or fallback_album_artist or "Unknown",
            album=album_name,
            duration=str(item.get("duration") or "0:00"),
            img_url=img_url,
            platform="YouTube Music",
            duration_ms=int(dur_s * 1000) if dur_s else 0,
            is_explicit=bool(item.get("isExplicit")),
            isrc=normalize_isrc(item.get("isrc")),
            source_url=f"https://music.youtube.com/watch?v={vid}",
            album_artist=fallback_album_artist,
            track_number=int(item.get("trackNumber") or track_number or 0),
            release_date=fallback_release_date,
        )

    def _yt_search_candidates_sync(self, query: str, limit: int = 5) -> list[Track]:
        if not HAS_YTMUSIC:
            return []
        capped = max(1, min(limit, 10))
        try:
            raw = self._search_anon_first(query, "songs", capped)
            if not raw:
                # Tras una transferencia grande la API devuelve vacío de
                # forma transitoria; reintentar una vez evita el falso
                # «no se encuentra» que obligaba a reescribir la búsqueda.
                time.sleep(1)
                raw = self._search_anon_first(query, "songs", capped)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            if _is_ytm_unauthorized(exc):
                self.auth_error = str(exc)
                raise RuntimeError("Sesion YouTube Music expirada (401).") from exc
            raise
        out: list[Track] = []
        for item in raw or []:
            track = self._yt_track_from_search_item(item)
            if track is not None:
                out.append(track)
        return out

    def _yt_album_item_from_raw(self, item: dict, *, fallback_artist: str = "") -> Optional[dict]:
        album_id = str(item.get("browseId") or item.get("playlistId") or "").strip()
        if not album_id:
            return None
        artists_list = item.get("artists")
        if isinstance(artists_list, list):
            artist = ", ".join(
                a.get("name", "") for a in artists_list
                if isinstance(a, dict) and a.get("name")
            )
        else:
            artist = str(item.get("artist") or "").strip()
        artist = artist or fallback_artist or "Unknown"
        year = str(item.get("year") or "").strip()
        item_type = str(item.get("type") or "").strip()
        ext_url = (
            f"https://music.youtube.com/browse/{album_id}"
            if album_id.startswith("MPRE")
            else f"https://music.youtube.com/playlist?list={album_id}"
        )
        return catalog_album_item(
            album_id=album_id,
            name=str(item.get("title") or "Unknown"),
            artist=artist,
            img_url=self._ytm_cover_best(item.get("thumbnails") or []),
            external_url=ext_url,
            platform="YouTube Music",
            year=year,
            item_type=item_type,
        )

    def _yt_search_catalog_sync(self, query: str, kind: str, limit: int = 20) -> list[dict]:
        if not HAS_YTMUSIC:
            return []
        capped = max(1, min(int(limit), 50))
        try:
            raw = (
                self._search_anon_first(query, kind, capped) if kind == "songs"
                else self._call_public_ytm(lambda cli: cli.search(query, filter=kind, limit=capped))
            )
        except Exception as exc:  # pylint: disable=broad-exception-caught
            if _is_ytm_unauthorized(exc):
                self.auth_error = str(exc)
                raise RuntimeError("Sesion YouTube Music expirada (401).") from exc
            raise
        out: list[dict] = []
        for item in raw or []:
            if not isinstance(item, dict):
                continue
            if kind == "songs":
                track = self._yt_track_from_search_item(item)
                if track is not None:
                    out.append(catalog_song_item(track))
            elif kind == "albums":
                entry = self._yt_album_item_from_raw(item)
                if entry is not None:
                    out.append(entry)
            elif kind == "artists":
                entry = self._yt_artist_item_from_raw(item)
                if entry is not None:
                    out.append(entry)
        return out[:capped]

    def _yt_artist_item_from_raw(self, item: dict) -> Optional[dict]:
        artist_id = str(item.get("browseId") or "").strip()
        if not artist_id:
            return None
        name = str(item.get("artist") or item.get("title") or item.get("name") or "Unknown").strip()
        channel_id = artist_id.removeprefix("MPLA")
        return catalog_artist_item(
            artist_id=artist_id,
            name=name,
            img_url=self._ytm_cover_best(item.get("thumbnails") or []),
            external_url=f"https://music.youtube.com/channel/{channel_id}",
            platform="YouTube Music",
            subtitle=str(item.get("subscribers") or "").strip(),
        )

    def _yt_fetch_album_sync(self, album_id: str) -> tuple[PlaylistMeta, list[Track]]:
        if not HAS_YTMUSIC:
            raise RuntimeError("ytmusicapi no instalado.")
        def _fetch(cli):
            aid = album_id
            if not aid.startswith("MPRE") and hasattr(cli, "get_album_browse_id"):
                resolved = cli.get_album_browse_id(aid)
                if resolved:
                    aid = resolved
            return cli.get_album(aid)
        try:
            alb = self._call_public_ytm(_fetch)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            self.auth_error = str(exc)
            if _is_ytm_unauthorized(exc):
                raise RuntimeError("Sesion YouTube Music expirada (401). Renueva config/browser.json.") from exc
            raise
        title = str(alb.get("title") or "YouTube Music Album")
        description = _as_text(alb.get("description"))
        album_cover = self._ytm_cover_best(alb.get("thumbnails") or [])
        album_artist = ", ".join(
            a.get("name", "") for a in (alb.get("artists") or [])
            if isinstance(a, dict) and a.get("name")
        )
        release_date = str(alb.get("year") or "").strip()
        tracks: list[Track] = []
        for idx, raw_track in enumerate(alb.get("tracks") or [], 1):
            if not isinstance(raw_track, dict):
                continue
            track = self._yt_track_from_search_item(
                raw_track,
                fallback_album=title,
                fallback_img=album_cover,
                fallback_album_artist=album_artist,
                fallback_release_date=release_date,
                track_number=idx,
            )
            if track is not None:
                tracks.append(track)
        return PlaylistMeta(name=title, description=description), tracks

    def _yt_fetch_artist_sync(self, artist_id: str) -> dict:
        if not HAS_YTMUSIC:
            raise RuntimeError("ytmusicapi no instalado.")
        try:
            art = self._call_public_ytm(lambda cli: cli.get_artist(artist_id))
        except Exception as exc:  # pylint: disable=broad-exception-caught
            self.auth_error = str(exc)
            if _is_ytm_unauthorized(exc):
                raise RuntimeError("Sesion YouTube Music expirada (401). Renueva config/browser.json.") from exc
            raise
        name = str(art.get("name") or "Artista").strip()
        channel_id = str(art.get("channelId") or artist_id).strip()
        if channel_id.startswith("MPLA"):
            channel_id = channel_id[4:]
        img_url = self._ytm_cover_best(art.get("thumbnails") or [])
        listeners = str(art.get("monthlyListeners") or art.get("subscribers") or "").strip()
        description = _as_text(art.get("description"))

        top_tracks: list[Track] = []
        songs_block = art.get("songs") or {}
        for idx, raw_track in enumerate((songs_block.get("results") or []) if isinstance(songs_block, dict) else [], 1):
            if not isinstance(raw_track, dict):
                continue
            track = self._yt_track_from_search_item(
                raw_track,
                fallback_album_artist=name,
                track_number=idx,
            )
            if track is not None:
                top_tracks.append(track)

        albums: list[dict] = []
        seen_album_ids: set[str] = set()
        for section_key in ("albums", "singles"):
            section = art.get(section_key) or {}
            if not isinstance(section, dict):
                continue
            for raw_alb in section.get("results") or []:
                if not isinstance(raw_alb, dict):
                    continue
                entry = self._yt_album_item_from_raw(raw_alb, fallback_artist=name)
                if entry is not None and entry["id"] not in seen_album_ids:
                    seen_album_ids.add(entry["id"])
                    albums.append(entry)

        related_artists: list[dict] = []
        related = art.get("related") or {}
        seen_artist_ids = {channel_id, artist_id.removeprefix("MPLA")}
        if isinstance(related, dict):
            for raw_artist in related.get("results") or []:
                if not isinstance(raw_artist, dict):
                    continue
                entry = self._yt_artist_item_from_raw(raw_artist)
                if entry is not None:
                    related_id = entry["id"].removeprefix("MPLA")
                    if related_id and related_id not in seen_artist_ids:
                        seen_artist_ids.add(related_id)
                        related_artists.append(entry)

        return {
            "artist": {
                **catalog_artist_item(
                    artist_id=channel_id,
                    name=name,
                    img_url=img_url,
                    external_url=f"https://music.youtube.com/channel/{channel_id}",
                    platform="YouTube Music",
                    subtitle=listeners,
                ),
                "description": description,
            },
            "top_tracks": top_tracks,
            "albums": albums,
            "related_artists": related_artists,
        }

    async def _yt_hunter_async(self, ct, ca, orig_name, orig_artist, local_duration_s) -> SearchResult:
        if not self._ytm:
            return SearchResult(None, False)
        nt = _normalize_title(orig_name)
        na = _normalize_title(orig_artist)
        strict_q: list[str] = []
        for q in (build_search_query(ct, ca), build_search_query(nt, na), nt or ct):
            q = (q or "").strip()
            if q and q not in strict_q:
                strict_q.append(q)
        raw_q: list[str] = []
        for q in (build_search_query(orig_name.strip(), orig_artist.strip()), _joji_trikeyword_query(orig_name, orig_artist)):
            q = (q or "").strip()
            if q and q not in raw_q and q not in strict_q:
                raw_q.append(q)

        best: Optional[SearchResult] = None
        best_key = (False, -1)

        def _process_pack(pack):
            """Devuelve el resultado si ya es definitivo; si no, guarda el mejor."""
            nonlocal best, best_key
            chosen, comb, tit, art = pack
            result = self._yt_pack_result(chosen, orig_name, orig_artist, local_duration_s)
            if _ideal_pass_hunter(comb, tit, art) and not result.needs_review:
                return result
            key = (not result.needs_review, comb)
            if key > best_key:
                best, best_key = result, key
            return None

        async def _search_round(query: str):
            async with GLOBAL_API_SEMAPHORE:
                try:
                    return await asyncio.to_thread(
                        self._yt_sync_search_round, query, orig_name, orig_artist, local_duration_s
                    )
                except RateLimitError:
                    raise
                except Exception as exc:  # pylint: disable=broad-exception-caught
                    self.auth_error = str(exc)
                    if _is_ytm_rate_limited(exc):
                        raise RateLimitError("YouTube Music", DEFAULT_COOLDOWN) from exc
                    if _is_ytm_unauthorized(exc):
                        raise RuntimeError("Sesion YouTube Music expirada (401).") from exc
                    raise

        for query in strict_q:
            _, pack = await _search_round(query)
            if not pack:
                continue
            ideal = _process_pack(pack)
            if ideal is not None:
                return ideal

        if best is None and raw_q:
            for query in raw_q:
                _, pack = await _search_round(query)
                if not pack:
                    continue
                ideal = _process_pack(pack)
                if ideal is not None:
                    return ideal

        return best if best is not None else SearchResult(None, False)

    @staticmethod
    def _yt_add_succeeded(status) -> bool:
        if status == "STATUS_SUCCEEDED":
            return True
        if isinstance(status, dict):
            return "SUCCEEDED" in str(status.get("status", ""))
        return False

    @staticmethod
    def _yt_status_message(status) -> str:
        """Mensaje corto de un fallo de edición; nunca el dict entero."""
        fallback = "YouTube Music no confirmó la inserción"
        if isinstance(status, dict):
            value = str(status.get("status") or "").strip()
            if value:
                return value[:160]
            err = status.get("error")
            if isinstance(err, dict):
                parts = [
                    str(err.get("code") or "").strip(),
                    str(err.get("message") or err.get("status") or "").strip(),
                ]
                msg = " ".join(p for p in parts if p).strip()
                if msg:
                    return msg[:160]
            elif isinstance(err, str) and err.strip():
                return err.strip()[:160]
            return fallback
        text = str(status or "").strip()
        return text[:160] if text else fallback

    def _yt_add_track(self, playlist_id: str, track_id: str) -> tuple[bool, str]:
        if not self._ytm:
            self._sync_init_youtube()
        if not self._ytm:
            return False, "YouTube Music no disponible"
        client = self._ytm
        try:
            # duplicates=True: un id ya presente se omite (SKIP) en vez de
            # rechazar toda la operación con el dict de error completo.
            status = self._ytm.add_playlist_items(playlist_id, [track_id], duplicates=True)
            if self._yt_add_succeeded(status):
                return True, playlist_id
            message = self._yt_status_message(status)
            return False, message
        except Exception as exc:  # pylint: disable=broad-exception-caught
            if _is_ytm_unauthorized(exc):
                self.auth_error = str(exc)
                self._refresh_rejected_session(client)
                raise RuntimeError("Sesion YouTube Music expirada (401).") from exc
            raise

    def add_verified_tracks(self, playlist_id, ids, session):
        if session is None or session is not self._ytm:
            raise PermissionError("Cambió la sesión de YouTube Music")
        try:
            status = session.add_playlist_items(playlist_id, ids, duplicates=True)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            if _is_ytm_unauthorized(exc):
                self._refresh_rejected_session(session)
            raise
        return len(ids) if self._yt_add_succeeded(status) else 0

    def _yt_add_tracks(self, playlist_id: str, track_ids: list[str]) -> int:
        if not track_ids:
            return 0
        if not self._ytm:
            self._sync_init_youtube()
        if not self._ytm:
            raise RuntimeError("YouTube Music no disponible. Comprueba config/browser.json.")
        added = 0
        chunk_size = 50
        for start in range(0, len(track_ids), chunk_size):
            chunk = track_ids[start:start + chunk_size]
            client = self._ytm
            try:
                # duplicates=True: un duplicado en el lote no debe perder
                # toda la tanda (la API no añade nada si rechaza duplicados).
                status = self._ytm.add_playlist_items(playlist_id, chunk, duplicates=True)
            except Exception as exc:  # pylint: disable=broad-exception-caught
                if _is_ytm_unauthorized(exc):
                    self.auth_error = str(exc)
                    self._refresh_rejected_session(client)
                    raise RuntimeError("Sesion YouTube Music expirada (401).") from exc
                raise
            if self._yt_add_succeeded(status):
                added += len(chunk)
        return added

    def _yt_create(self, title: str, ids: list[str], description: str = "", *,
                   on_created: Callable[[str], None] | None = None,
                   privacy_status: str = "PRIVATE") -> tuple[bool, str, int, list[str]]:
        if not self._ytm:
            self._sync_init_youtube()
        if not self._ytm:
            raise RuntimeError("YouTube Music no disponible. Comprueba tu sesión.")
        priv = str(privacy_status or "PRIVATE").strip().upper()
        if priv not in ("PRIVATE", "UNLISTED", "PUBLIC"):
            priv = "PRIVATE"
        client = self._ytm
        try:
            pl_id = self._ytm.create_playlist(
                title,
                description or "",
                privacy_status=priv,
                video_ids=(ids or None),
            )
        except Exception as exc:  # pylint: disable=broad-exception-caught
            if _is_ytm_unauthorized(exc):
                self.auth_error = str(exc)
                self._refresh_rejected_session(client)
                raise RuntimeError("Sesion YouTube Music expirada (401).") from exc
            raise
        if not isinstance(pl_id, str) or not pl_id.strip():
            raise RuntimeError("YouTube Music no devolvió el ID de la playlist")
        if on_created:
            on_created(pl_id)
        if not ids:
            return True, pl_id, 0, []
        try:
            items = self._ytm.get_playlist(pl_id, limit=len(ids) + 10)
            observed = [t["videoId"] for t in items["tracks"]]
            if not all(observed):
                return True, pl_id, -1, []
            rejected = missing_occurrences(ids, observed)
            if len(observed) != len(ids) - len(rejected) or (not rejected and observed != ids):
                return True, pl_id, -1, []
            return True, pl_id, len(ids) - len(rejected), rejected
        except Exception:  # pylint: disable=broad-exception-caught
            # -1 indica que la lectura de verificación falló y el conteo real es desconocido.
            return True, pl_id, -1, []

    def _yt_delete(self, pid: str) -> tuple[bool, str]:
        if not self._ytm:
            self._sync_init_youtube()
        if not self._ytm:
            return False, "YouTube Music no disponible"
        clean_pid = (pid or "").strip()
        if clean_pid.startswith("VL"):
            clean_pid = clean_pid[2:]
        last_exc: Exception | None = None
        for attempt in range(2):
            try:
                self._ytm.delete_playlist(clean_pid)
                return True, clean_pid
            except Exception as exc:  # pylint: disable=broad-exception-caught
                last_exc = exc
                msg = str(exc)
                if attempt == 0 and ("403" in msg or "401" in msg or _is_ytm_unauthorized(exc)):
                    if self._has_browser_session():
                        browser_session.invalidate_cookies()
                    self._ytm = None
                    self._sync_init_youtube()
                    if self._ytm is not None:
                        continue
                break
        if last_exc is not None and "403" in str(last_exc) and self._ytm is not None:
            try:
                self._ytm.rate_playlist(clean_pid, "INDIFFERENT")
                return True, clean_pid
            except Exception:  # pylint: disable=broad-exception-caught
                pass
        return False, str(last_exc) if last_exc is not None else "No se pudo eliminar la playlist"

    # Interfaz uniforme para MusicApiService
    init = init_youtube
    sync_init = _sync_init_youtube
    fetch_playlist = _sync_fetch_youtube
    list_library = _sync_list_ytm
    search_catalog = _yt_search_catalog_sync
    fetch_album = _yt_fetch_album_sync
    fetch_artist = _yt_fetch_artist_sync
    search_candidates = _yt_search_candidates_sync
    create_playlist = _yt_create
    add_track = _yt_add_track
    add_tracks = _yt_add_tracks
    delete_playlist = _yt_delete

    async def search_track(
        self,
        ct: str,
        ca: str,
        orig_name: str,
        orig_artist: str,
        local_duration_s: Optional[int] = None,
        **_kwargs,
    ) -> SearchResult:
        """Busca una pista en YouTube Music con firma uniforme entre clientes."""
        return await self._yt_hunter_async(ct, ca, orig_name, orig_artist, local_duration_s)
