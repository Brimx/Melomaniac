"""
services/feedback_client.py — Cliente de feedback in-app (F2) con PoW
═════════════════════════════════════════════════════════════════════
Envía reportes de errores, ideas o dudas al Worker de Melomaniac sin exigir
cuenta de GitHub, resolviendo la prueba de trabajo (SHA-256) fuera del hilo
UI y aplicando redacción local preventiva antes de previsualizar o enviar.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
import locale
import math
import os
import platform
import re
import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Sequence
from urllib.parse import urlencode

if TYPE_CHECKING:
    import httpx

from core.i18n import t
from core.config import (
    APP_VERSION,
    FEEDBACK_API_URL,
    FEEDBACK_DEFAULT_LOG_LINES,
    FEEDBACK_HTTP_TIMEOUT,
    FEEDBACK_MAX_LAST_ACTION_CHARS,
    FEEDBACK_MAX_LOG_CHARS,
    FEEDBACK_MAX_MESSAGE_CHARS,
    FEEDBACK_MIN_MESSAGE_CHARS,
    REPO_DISCUSSIONS_URL,
    REPO_ISSUES_NEW_URL,
)
from services.desktop_integration import get_runtime_environment

FEEDBACK_TYPES: tuple[str, ...] = ("bug", "idea", "question")
FEEDBACK_TYPE_LABELS: dict[str, str] = {
    "bug": "Algo no funciona",
    "idea": "Idea / mejora",
    "question": "Pregunta / duda",
}

_MASK = "[redactado]"
_REDACT_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    # Tokens de GitHub
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"), _MASK),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"), _MASK),
    # Slack / OpenAI / Stripe
    (re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}"), _MASK),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"), _MASK),
    # Cabeceras Authorization / SAPISIDHASH / Media-User-Token
    (re.compile(r"\bBearer\s+[A-Za-z0-9._~+/-]+=*", re.IGNORECASE), f"Bearer {_MASK}"),
    (re.compile(r"\bBasic\s+[A-Za-z0-9+/]+=*", re.IGNORECASE), f"Basic {_MASK}"),
    (re.compile(r"\bSAPISIDHASH\s+[A-Za-z0-9_:-]+", re.IGNORECASE), f"SAPISIDHASH {_MASK}"),
    (re.compile(r"\b(Media-User-Token|APPLE_MUSIC_USER_TOKEN)\s*[:=]\s*[^\s;,]+", re.IGNORECASE), rf"\1={_MASK}"),
    # Cookies sensibles de Spotify / YouTube si aparecieran en logs
    (re.compile(r"\b(sp_dc|sp_key|SAPISID|APISID|SID|__Secure-3PAPISID|__Secure-1PAPISID)=([^;\s]+)"), rf"\1={_MASK}"),
    # Rutas con nombre de usuario
    (re.compile(r"(/var/home/)[^/\s\\]+"), rf"\1{_MASK}"),
    (re.compile(r"(/home/)[^/\s\\]+"), rf"\1{_MASK}"),
    (re.compile(r"(/run/media/)[^/\s\\]+"), rf"\1{_MASK}"),
    (re.compile(r"(/media/)[^/\s\\]+"), rf"\1{_MASK}"),
    (re.compile(r"(/Users/)[^/\s\\]+"), rf"\1{_MASK}"),
    (re.compile(r"([A-Za-z]:[\\/]Users[\\/])[^\\/\s]+"), rf"\1{_MASK}"),
    # Emails
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), _MASK),
)

_MAX_ALLOWED_DIFFICULTY = 22
_DEFAULT_POW_MAX_ITERATIONS = 20_000_000
_POW_CANCEL_CHECK_MASK = 4095  # Comprueba cancel_event cada 4096 iteraciones
_MAX_ISSUE_URL_BODY_CHARS = 3500
_MAX_ISSUE_URL_TOTAL_CHARS = 6000


class PowCancelledError(RuntimeError):
    """Se lanza cuando la resolución de PoW se cancela mediante ``cancel_event``."""


@dataclass
class FeedbackContext:
    """Contexto técnico opcional que acompaña al reporte."""

    version: str = ""
    so: str = ""
    arch: str = ""
    canal: str = ""
    idioma: str = ""
    log_tail: str = ""
    ultima_accion: str = ""

    def to_payload(self) -> dict[str, str]:
        """Serializa respetando los límites exactos del Worker."""
        return {
            "version": _clean_field(self.version, 64),
            "so": _clean_field(self.so, 64),
            "arch": _clean_field(self.arch, 32),
            "canal": _clean_field(self.canal, 32),
            "idioma": _clean_field(self.idioma, 16),
            "log_tail": _trim_tail(redact_text(self.log_tail), FEEDBACK_MAX_LOG_CHARS),
            "ultima_accion": _clean_field(
                redact_text(self.ultima_accion), FEEDBACK_MAX_LAST_ACTION_CHARS
            ),
        }

    def format_summary(self) -> str:
        """Resumen compacto del entorno (sin log) para vista previa."""
        parts = [
            t("services.feedback.context_version", value=self.version or '—'),
            t("services.feedback.context_os", value=self.so or '—'),
            t("services.feedback.context_arch", value=self.arch or '—'),
            t("services.feedback.context_channel", value=self.canal or '—'),
            t("services.feedback.context_language", value=self.idioma or '—'),
        ]
        if self.ultima_accion.strip():
            parts.append(t("services.feedback.context_last_action", value=self.ultima_accion.strip()))
        return "\n".join(parts)


@dataclass(frozen=True)
class FeedbackResult:
    """Resultado tipado del envío de feedback."""

    ok: bool
    issue_number: int | None = None
    issue_url: str = ""
    duplicate: bool = False
    error: str = ""
    retry_after: int | None = None
    status_code: int | None = None


def _clean_field(value: str, limit: int) -> str:
    return value.replace("\x00", "").strip()[:limit]


def _trim_tail(text: str, limit: int) -> str:
    cleaned = text.replace("\x00", "").strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[-limit:]


_URL_RE = re.compile(r"(https?://)([^/\s?#\"'<>]+)([^\s?#\"'<>]*)([?#][^\s\"'<>]*)?", re.IGNORECASE)
_PUBLIC_URL_HOSTS = (
    "youtube.com", "googlevideo.com", "googleapis.com", "ytimg.com", "apple.com", "mzstatic.com",
    "spotify.com", "scdn.co", "deezer.com", "github.com", "githubusercontent.com", "lrclib.net",
)


def _redact_url(match: re.Match[str]) -> str:
    """Conserva host y ruta solo en servicios públicos; la consulta nunca.

    Un addon puede llevar la clave en la ruta y un servidor propio (OpenSubsonic)
    manda usuario y token en la consulta: ahí no se conserva ni el host.
    """
    scheme, host, path, query = match.groups()
    name = host.rsplit("@", 1)[-1].split(":", 1)[0].casefold()
    if "@" in host or not any(name == h or name.endswith("." + h) for h in _PUBLIC_URL_HOSTS):
        return f"{scheme}{_MASK}"
    return f"{scheme}{host}{path}{'?' + _MASK if query else ''}"


def redact_text(text: str) -> str:
    """Enmascara tokens, cookies, rutas con usuario y correos en el cliente."""
    if not text:
        return ""
    out = text.replace("\x00", "")
    for pattern, repl in _REDACT_RULES:
        out = pattern.sub(repl, out)
    return _URL_RE.sub(_redact_url, out)


def detect_install_channel() -> str:
    """Identifica el canal de distribución actual sin exponer rutas locales."""
    try:
        env = get_runtime_environment()
    except Exception:
        return "unknown"
    if env.is_appimage:
        return "appimage"
    if env.is_windows_installer:
        return "windows-installer"
    if env.is_windows_portable:
        return "windows-portable"
    if env.is_frozen and env.os_name == "linux":
        return "linux-tarball"
    if env.is_frozen:
        return "frozen"
    return "source"


def _detect_language() -> str:
    try:
        lang = locale.getlocale()[0]
        if lang:
            return lang.replace("_", "-")[:16]
    except Exception:
        pass
    env_lang = (os.environ.get("LC_ALL") or os.environ.get("LANG") or "").split(".")[0]
    if env_lang and env_lang.upper() != "C":
        return env_lang.replace("_", "-")[:16]
    return "es"


def collect_context(
    log_lines: Sequence[str] | None = None,
    last_action: str = "",
    *,
    max_log_lines: int = FEEDBACK_DEFAULT_LOG_LINES,
    android_diag: dict[str, Any] | None = None,
    include_crash_logs: bool = True,
) -> FeedbackContext:
    """Recopila entorno y log reciente ya redactados para previsualización editable."""
    lines = [str(line) for line in (log_lines or ()) if str(line).strip()]
    tail_lines = lines[-max_log_lines:] if max_log_lines > 0 else []
    log_sections: list[str] = []
    if include_crash_logs:
        try:
            from services.crash_report import build_crash_excerpt

            excerpt = build_crash_excerpt(android_diag=android_diag)
            if excerpt:
                log_sections.append(excerpt)
        except Exception:
            pass
    if tail_lines:
        log_sections.append("\n".join(tail_lines))
    log_tail = _trim_tail(redact_text("\n\n".join(log_sections)), FEEDBACK_MAX_LOG_CHARS)

    inferred_action = last_action.strip()
    if not inferred_action and tail_lines:
        inferred_action = tail_lines[-1].strip()
    safe_action = _clean_field(redact_text(inferred_action), FEEDBACK_MAX_LAST_ACTION_CHARS)

    so_label = f"{platform.system()} {platform.release()}".strip()
    if isinstance(android_diag, dict) and android_diag.get("android"):
        device = str(android_diag.get("device") or "").strip()
        so_label = f"Android {android_diag['android']}" + (f" · {device}" if device else "")
    return FeedbackContext(
        version=APP_VERSION,
        so=_clean_field(so_label, 64),
        arch=_clean_field(platform.machine() or "", 32),
        canal=_clean_field(detect_install_channel(), 32),
        idioma=_clean_field(_detect_language(), 16),
        log_tail=log_tail,
        ultima_accion=safe_action,
    )


def leading_zero_bits(digest: bytes) -> int:
    """Cuenta los bits altos a cero de un resumen SHA-256."""
    bits = 0
    for byte in digest:
        if byte == 0:
            bits += 8
            continue
        bits += 8 - byte.bit_length()
        break
    return bits


def solve_pow(
    challenge: str,
    difficulty: int,
    *,
    max_iterations: int = _DEFAULT_POW_MAX_ITERATIONS,
    cancel_event: threading.Event | None = None,
) -> str:
    """Encuentra un ``nonce`` string tal que ``sha256(challenge + ':' + nonce)`` cumpla ``difficulty``."""
    if not challenge or not isinstance(challenge, str):
        raise ValueError(t("services.feedback.invalid_challenge"))
    if not isinstance(difficulty, int) or difficulty < 1 or difficulty > _MAX_ALLOWED_DIFFICULTY:
        raise ValueError(t("services.feedback.pow_difficulty", difficulty=difficulty))

    base = hashlib.sha256(f"{challenge}:".encode("utf-8"))
    for i in range(max_iterations):
        if cancel_event is not None and (i & _POW_CANCEL_CHECK_MASK) == 0 and cancel_event.is_set():
            raise PowCancelledError("Verificación PoW cancelada")
        nonce = str(i)
        h = base.copy()
        h.update(nonce.encode("ascii"))
        if leading_zero_bits(h.digest()) >= difficulty:
            return nonce
    raise RuntimeError(t("services.feedback.pow_limit"))


def _extract_title(mensaje: str) -> str:
    for line in mensaje.splitlines():
        cleaned = re.sub(r"[`*_#>|]", "", line).strip()
        cleaned = re.sub(r"\s+", " ", cleaned)
        if cleaned:
            return cleaned[:80]
    return "Reporte desde Melomaniac"


def format_fallback_report(
    tipo: str,
    mensaje: str,
    contexto: FeedbackContext | None = None,
    *,
    include_context: bool = True,
) -> str:
    """Genera un reporte Markdown listo para copiar al portapapeles o pegar en GitHub."""
    safe_tipo = tipo if tipo in FEEDBACK_TYPES else "bug"
    safe_msg = redact_text(mensaje).strip()
    lines: list[str] = [f"**Tipo:** `{safe_tipo}`", ""]

    if include_context and contexto is not None:
        ctx = contexto.to_payload()
        lines.extend([
            "### Entorno",
            "",
            f"- Versión de la app: {ctx['version'] or 'no informado'}",
            f"- Sistema operativo: {ctx['so'] or 'no informado'}",
            f"- Arquitectura: {ctx['arch'] or 'no informado'}",
            f"- Canal: {ctx['canal'] or 'no informado'}",
            f"- Idioma: {ctx['idioma'] or 'no informado'}",
            f"- Última acción: {ctx['ultima_accion'] or 'no informado'}",
            "",
        ])

    lines.extend([
        "### Descripción",
        "",
        safe_msg or "_Sin descripción._",
        "",
    ])

    if include_context and contexto is not None and contexto.log_tail.strip():
        safe_log = _trim_tail(redact_text(contexto.log_tail), FEEDBACK_MAX_LOG_CHARS)
        lines.extend([
            "### Log reciente",
            "",
            "```text",
            safe_log,
            "```",
            "",
        ])

    lines.append("_Generado desde Melomaniac._")
    return "\n".join(lines)


def build_github_issue_url(
    tipo: str,
    mensaje: str,
    contexto: FeedbackContext | None = None,
    *,
    include_context: bool = True,
) -> str:
    """Construye la URL prellenada para crear un Issue manualmente en GitHub."""
    safe_tipo = tipo if tipo in FEEDBACK_TYPES else "bug"
    safe_msg = redact_text(mensaje).strip()
    title = _extract_title(safe_msg)
    body = format_fallback_report(
        safe_tipo, safe_msg, contexto, include_context=include_context
    )
    labels = f"from-app,{safe_tipo}"
    trunc_notice = (
        "\n\n_(Recortado por límite de URL; usa «Copiar informe» para el texto completo.)_"
    )

    def _encode_url(body_text: str) -> str:
        params = urlencode(
            {
                "title": title,
                "body": body_text,
                "labels": labels,
            }
        )
        return f"{REPO_ISSUES_NEW_URL}?{params}"

    full_url = _encode_url(body)
    if len(body) <= _MAX_ISSUE_URL_BODY_CHARS and len(full_url) <= _MAX_ISSUE_URL_TOTAL_CHARS:
        return full_url

    lo = 0
    hi = min(len(body), _MAX_ISSUE_URL_BODY_CHARS)
    best = _encode_url(trunc_notice.lstrip())
    while lo <= hi:
        mid = (lo + hi) // 2
        candidate = _encode_url(body[:mid] + trunc_notice)
        if len(candidate) <= _MAX_ISSUE_URL_TOTAL_CHARS:
            best = candidate
            lo = mid + 1
        else:
            hi = mid - 1
    return best


def _build_headers() -> dict[str, str]:
    return {
        "User-Agent": f"Melomaniac/{APP_VERSION}",
        "X-Melomaniac-Client": f"app/{APP_VERSION}",
        "Accept": "application/json",
    }


def _parse_error_message(resp: httpx.Response) -> str:
    try:
        data = resp.json()
        if isinstance(data, dict) and isinstance(data.get("error"), str):
            return data["error"].strip()
    except Exception:
        pass
    return f"HTTP {resp.status_code}"


def _parse_retry_after(resp: httpx.Response) -> int | None:
    raw = resp.headers.get("retry-after")
    if not raw:
        return None
    text = raw.strip()
    try:
        val = int(text)
        return val if val > 0 else None
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = (dt - datetime.now(timezone.utc)).total_seconds()
        return math.ceil(delta) if delta > 0 else None
    except (TypeError, ValueError, OverflowError):
        return None


async def submit_feedback(
    tipo: str,
    mensaje: str,
    contexto: FeedbackContext | None = None,
    *,
    include_context: bool = True,
    api_url: str = FEEDBACK_API_URL,
    timeout: float = FEEDBACK_HTTP_TIMEOUT,
    transport: httpx.AsyncBaseTransport | None = None,
    cancel_event: threading.Event | None = None,
) -> FeedbackResult:
    """Solicita challenge PoW, lo resuelve en segundo plano y envía el reporte al Worker."""
    if tipo not in FEEDBACK_TYPES:
        return FeedbackResult(ok=False, error=t("services.feedback.invalid_type"))

    clean_msg = redact_text(mensaje).strip()
    if len(clean_msg) < FEEDBACK_MIN_MESSAGE_CHARS:
        return FeedbackResult(
            ok=False,
            error=t("services.feedback.too_short", minimum=FEEDBACK_MIN_MESSAGE_CHARS),
        )
    if len(clean_msg) > FEEDBACK_MAX_MESSAGE_CHARS:
        return FeedbackResult(
            ok=False,
            error=t("services.feedback.too_long", maximum=FEEDBACK_MAX_MESSAGE_CHARS),
        )

    if cancel_event is not None and cancel_event.is_set():
        return FeedbackResult(ok=False, error=t("services.feedback.cancelled"))

    base_url = api_url.rstrip("/")
    headers = _build_headers()
    post_started = False
    import httpx

    try:
        async with httpx.AsyncClient(
            timeout=timeout,
            headers=headers,
            transport=transport,
        ) as client:
            # 1. Pedir challenge PoW
            ch_resp = await client.get(f"{base_url}/challenge")
            if ch_resp.status_code != 200:
                detail = _parse_error_message(ch_resp)
                return FeedbackResult(
                    ok=False,
                    error=t("services.feedback.start_failed", detail=detail),
                    status_code=ch_resp.status_code,
                )
            ch_data: Any = ch_resp.json()
            if (
                not isinstance(ch_data, dict)
                or not isinstance(ch_data.get("challenge"), str)
                or not isinstance(ch_data.get("difficulty"), int)
            ):
                return FeedbackResult(
                    ok=False,
                    error=t("services.feedback.verification_response"),
                    status_code=ch_resp.status_code,
                )

            challenge = ch_data["challenge"]
            difficulty = ch_data["difficulty"]

            # 2. Resolver PoW fuera del hilo UI
            try:
                nonce = await asyncio.to_thread(
                    solve_pow,
                    challenge,
                    difficulty,
                    cancel_event=cancel_event,
                )
            except PowCancelledError:
                return FeedbackResult(ok=False, error=t("services.feedback.cancelled"))
            except Exception as exc:
                return FeedbackResult(
                    ok=False,
                    error=t("services.feedback.verification_failed", error=exc),
                )

            if cancel_event is not None and cancel_event.is_set():
                return FeedbackResult(ok=False, error=t("services.feedback.cancelled"))

            # 3. Enviar reporte
            payload: dict[str, Any] = {
                "tipo": tipo,
                "mensaje": clean_msg,
                "hp": "",
                "pow": {"challenge": challenge, "nonce": nonce},
            }
            if include_context and contexto is not None:
                payload["contexto"] = contexto.to_payload()

            post_started = True
            post_resp = await client.post(f"{base_url}/feedback", json=payload)

            if post_resp.status_code == 200:
                data: Any = post_resp.json()
                if isinstance(data, dict) and isinstance(data.get("number"), int):
                    return FeedbackResult(
                        ok=True,
                        issue_number=data["number"],
                        issue_url=str(data.get("url") or ""),
                        duplicate=bool(data.get("duplicate", False)),
                        status_code=200,
                    )
                return FeedbackResult(
                    ok=True,
                    status_code=200,
                )

            detail = _parse_error_message(post_resp)
            retry_after = _parse_retry_after(post_resp)
            if post_resp.status_code == 429:
                wait_hint = t("services.feedback.retry_after", seconds=retry_after) if retry_after else ""
                return FeedbackResult(
                    ok=False,
                    error=t("services.feedback.rate_limited", detail=detail, hint=wait_hint),
                    retry_after=retry_after,
                    status_code=429,
                )
            if post_resp.status_code == 502:
                return FeedbackResult(
                    ok=False,
                    error=t("services.feedback.github_timeout"),
                    status_code=502,
                )
            return FeedbackResult(
                ok=False,
                error=t("services.feedback.send_failed", detail=detail),
                status_code=post_resp.status_code,
            )

    except httpx.TimeoutException:
        if post_started:
            return FeedbackResult(
                ok=False,
                error=t("services.feedback.submit_timeout_uncertain"),
            )
        return FeedbackResult(
            ok=False,
            error=t("services.feedback.submit_timeout"),
        )
    except httpx.HTTPError:
        return FeedbackResult(
            ok=False,
            error=t("services.feedback.offline"),
        )
    except Exception as exc:
        return FeedbackResult(
            ok=False,
            error=t("services.feedback.unexpected_error", error=exc),
        )


__all__ = [
    "FEEDBACK_TYPES",
    "FEEDBACK_TYPE_LABELS",
    "REPO_DISCUSSIONS_URL",
    "REPO_ISSUES_NEW_URL",
    "FeedbackContext",
    "FeedbackResult",
    "PowCancelledError",
    "build_github_issue_url",
    "collect_context",
    "detect_install_channel",
    "format_fallback_report",
    "leading_zero_bits",
    "redact_text",
    "solve_pow",
    "submit_feedback",
]
