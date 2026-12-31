"""Conecta las cuentas de escucha: envío a ListenBrainz y lectura de stats.fm.

Los métodos públicos bloquean (red y disco): la UI los llama desde un worker.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:
    import httpx

from core.config import APP_VERSION, REPO_URL
from services import authentication, settings_store
from services.listening_import import account_reference
from services.listening_network import ListenBrainzClient, ListeningNetworkError, listenbrainz_username
from services.scrobbling import ScrobbleOutbox
from services.statsfm import StatsFMClient, import_statsfm

_logger = logging.getLogger(__name__)
_STALE_S = 6 * 3600
_MAX_BACKOFF_S = 3600
_ERROR_WAIT_S = 300


def _http_client() -> httpx.Client:
    import httpx

    return httpx.Client(headers={"User-Agent": f"Melomaniac/{APP_VERSION} (+{REPO_URL})"})


class ListeningSync:
    """Un único hilo de fondo; duerme sin sondear mientras no haya nada pendiente."""

    def __init__(self, insights, *, http_factory: Callable[[], httpx.Client] = _http_client,
                 clock: Callable[[], float] = time.time):
        self.insights = insights
        self._http_factory = http_factory
        self._clock = clock
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread_lock = threading.Lock()
        self._statsfm_lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._auto_refresh = False
        self._failures = 0

    @property
    def store(self):
        return self.insights.imports

    # ── Hilo de fondo ──────────────────────────────────────────────

    def start(self) -> None:
        """Al arrancar: envía pendientes y actualiza stats.fm si la copia es antigua."""
        if authentication.read_integrations():
            self._auto_refresh = True
            self.wake()

    def wake(self) -> None:
        with self._thread_lock:
            if self._stop.is_set():
                return
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="listening-sync", daemon=True)
                self._thread.start()
            self._wake.set()

    def stop(self, timeout: float = 1.0) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout)

    def _run(self) -> None:
        while not self._stop.is_set():
            self._wake.clear()
            if self._auto_refresh:
                self._auto_refresh = False
                self._refresh_if_stale()
            try:
                delay = self.drain_once()
            except Exception as exc:  # pylint: disable=broad-exception-caught
                _logger.warning("Envío de escuchas aplazado (%s)", type(exc).__name__)
                delay = _ERROR_WAIT_S
            if not self._stop.is_set():
                self._wake.wait(delay)

    def _refresh_if_stale(self) -> None:
        try:
            account = authentication.read_integrations().get("statsfm")
            updated = account.get("updated") if account else None
            if account and (not isinstance(updated, (int, float)) or self._clock() - updated >= _STALE_S):
                self.refresh_statsfm()
        except Exception as exc:  # pylint: disable=broad-exception-caught
            _logger.warning("No se pudo actualizar stats.fm (%s)", type(exc).__name__)

    def drain_once(self) -> float | None:
        """Envía lo pendiente y devuelve los segundos hasta el siguiente intento, si lo hay."""
        account = authentication.read_integrations().get("listenbrainz")
        if not account or not self.store.path.exists() or not settings_store.get_record_listening():
            return None
        outbox = ScrobbleOutbox(self.store, clock=self._clock)
        key = "listenbrainz", account_reference("listenbrainz", account["username"])
        if not outbox.is_enabled(*key) or (ready := outbox.next_ready(*key)) is None:
            return None
        if ready > self._clock():
            return ready - self._clock()
        with self._http_factory() as http:
            client = ListenBrainzClient(http, account["username"], token=account["token"])
            results = outbox.drain(client, recording_allowed=self._sending_allowed)
        if (ready := outbox.next_ready(*key)) is None:
            self._failures = 0
            return None
        delay = max(1.0, ready - self._clock())
        if any(result.state in ("accepted", "ignored", "observed") for result in results):
            self._failures = 0
            return delay
        self._failures += 1
        return max(delay, min(60 * 2 ** min(self._failures - 1, 10), _MAX_BACKOFF_S))

    def _sending_allowed(self) -> bool:
        return not self._stop.is_set() and settings_store.get_record_listening()

    # ── Estado ─────────────────────────────────────────────────────

    def status(self) -> dict:
        accounts = authentication.read_integrations()
        result: dict = {"recording": settings_store.get_record_listening(), "listenbrainz": None, "statsfm": None}
        if account := accounts.get("listenbrainz"):
            ref = account_reference("listenbrainz", account["username"])
            sending = (result["recording"] and self.store.path.exists()
                       and ScrobbleOutbox(self.store).is_enabled("listenbrainz", ref))
            result["listenbrainz"] = {"username": account["username"], "sending": bool(sending)}
        if account := accounts.get("statsfm"):
            source = self.store.get_source("statsfm", account["account_ref"])
            result["statsfm"] = {
                "username": account["username"], "updated": account.get("updated"),
                "count": self.store.count("statsfm", account["account_ref"]),
                "stats": bool(source and source.allow_stats), "flow": bool(source and source.allow_flow),
            }
        return result

    # ── ListenBrainz ───────────────────────────────────────────────

    def connect_listenbrainz(self, token: str) -> str:
        """Valida antes de guardar. El envío solo queda activo si el registro ya lo estaba."""
        token = str(token or "").strip()
        with self._http_factory() as http:
            username = listenbrainz_username(http, token)
        previous = authentication.read_integrations().get("listenbrainz")
        if previous and previous["username"].casefold() != username.casefold():
            self.disconnect_listenbrainz()
        authentication.write_integration("listenbrainz", {"username": username, "token": token})
        if settings_store.get_record_listening():
            self.enable_sending()
        return username

    def enable_sending(self) -> None:
        account = authentication.read_integrations().get("listenbrainz")
        if not account or not settings_store.get_record_listening():
            raise ValueError("Falta la cuenta o el registro local está apagado")
        ScrobbleOutbox(self.store, clock=self._clock).set_enabled(
            "listenbrainz", account_reference("listenbrainz", account["username"]), True)
        self.wake()

    def disconnect_listenbrainz(self) -> None:
        account = authentication.read_integrations().get("listenbrainz")
        try:
            if account and self.store.path.exists():
                ScrobbleOutbox(self.store).set_enabled(
                    "listenbrainz", account_reference("listenbrainz", account["username"]), False)
        finally:
            authentication.write_integration("listenbrainz", None)

    # ── stats.fm ───────────────────────────────────────────────────

    def connect_statsfm(self, text: str, *, stats: bool = True, flow: bool = True) -> str:
        """Guarda la cuenta y sus permisos. La importación es ``refresh_statsfm``."""
        with self._http_factory() as http:
            user_id, username = StatsFMClient(http, cancel=self._stop).user(text)
        ref = account_reference("statsfm", user_id)
        previous = authentication.read_integrations().get("statsfm")
        if previous and previous["account_ref"] != ref:
            self.disconnect_statsfm(delete_data=False)
        self.store.upsert_source("statsfm", ref, allow_stats=stats, allow_flow=flow)
        authentication.write_integration(
            "statsfm", {"user_id": user_id, "username": username, "account_ref": ref, "updated": None})
        return username

    def refresh_statsfm(self) -> tuple[int, int]:
        """Devuelve ``(nuevas, omitidas)``."""
        if not self._statsfm_lock.acquire(blocking=False):
            raise ListeningNetworkError("busy")
        try:
            account = authentication.read_integrations().get("statsfm")
            if not account:
                raise ListeningNetworkError("cancelled")
            with self._http_factory() as http:
                result = import_statsfm(self.store, StatsFMClient(http, cancel=self._stop),
                                        account["user_id"], account["account_ref"])
            with authentication.credential_lock:
                current = authentication.read_integrations().get("statsfm")
                if current and current["account_ref"] == account["account_ref"]:
                    authentication.write_integration("statsfm", {**current, "updated": self._clock()})
            return result
        finally:
            self._statsfm_lock.release()

    def set_statsfm_permissions(self, *, stats: bool, flow: bool) -> None:
        account = authentication.read_integrations().get("statsfm")
        if account:
            self.store.upsert_source("statsfm", account["account_ref"], allow_stats=stats, allow_flow=flow)

    def disconnect_statsfm(self, *, delete_data: bool) -> None:
        """Sin borrar, lo importado sigue en Estadísticas y deja de alimentar Flow."""
        ref = self.insights.account_ref("statsfm")
        authentication.write_integration("statsfm", None)
        source = self.store.get_source("statsfm", ref) if ref else None
        if source is None:
            return
        # Cambiar la generación invalida una importación en curso.
        self.store.disconnect("statsfm", ref, keep_data=not delete_data)
        if not delete_data:
            self.store.upsert_source("statsfm", ref, allow_stats=source.allow_stats, allow_flow=False)
