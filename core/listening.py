"""Medición y contratos de escucha, sin dependencias de reproducción o persistencia."""

from __future__ import annotations

import math
import re
from bisect import bisect_left
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from enum import Enum
from uuid import uuid4

_REFERENCE = re.compile(r"[A-Za-z0-9_.:-]{1,200}\Z", re.ASCII)
RULE_VERSION = 1
MAX_SAMPLE_GAP_S = 5.0


class EndReason(str, Enum):
    NATURAL = "natural"
    NEXT = "next"
    PREVIOUS = "previous"
    REPLACED = "replaced"
    STOP = "stop"
    ERROR = "error"
    INTERRUPTED = "interrupted"
    CLOSED = "closed"


def opaque_ref(value: str) -> str:
    if not isinstance(value, str) or not _REFERENCE.fullmatch(value):
        raise ValueError("Se espera una referencia opaca")
    return value


def utc_datetime(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Se espera una fecha con zona horaria")
    return value.astimezone(timezone.utc)


def _check_ms(value: int | None, *, nullable: bool = False) -> None:
    if value is None and nullable:
        return
    if type(value) is not int or value < 0:
        raise ValueError("Duración inválida")


def _check_text(*values: str) -> None:
    if any(not isinstance(value, str) or len(value) > 2048 for value in values):
        raise ValueError("Metadato inválido")


@dataclass(frozen=True)
class ListenEvent:
    event_id: str
    attempt_id: str
    source_ref: str
    recording_ref: str
    started_at_utc: datetime
    offset_min: int
    ended_at_utc: datetime
    played_ms: int
    covered_ms: int
    duration_ms: int | None
    end_reason: EndReason
    context_ref: str | None = None
    quality: str = "measured"
    title: str = ""
    artist: str = ""
    album: str = ""
    genre: str = ""
    isrc: str = ""
    release_date: str = ""
    v: int = 1
    rule_version: int = RULE_VERSION

    def __post_init__(self) -> None:
        for value in (self.event_id, self.attempt_id, self.source_ref, self.recording_ref):
            opaque_ref(value)
        if self.context_ref is not None:
            opaque_ref(self.context_ref)
        _check_text(self.title, self.artist, self.album, self.genre, self.isrc, self.release_date)
        for value in (self.played_ms, self.covered_ms):
            _check_ms(value)
        _check_ms(self.duration_ms, nullable=True)
        if self.duration_ms is not None and self.covered_ms > self.duration_ms:
            raise ValueError("Cobertura superior a la duración")
        if self.v != 1 or self.rule_version != RULE_VERSION or self.quality not in ("measured", "partial"):
            raise ValueError("Versión o calidad de escucha desconocida")
        if type(self.offset_min) is not int or not -1440 < self.offset_min < 1440:
            raise ValueError("Desfase UTC inválido")
        started, ended = utc_datetime(self.started_at_utc), utc_datetime(self.ended_at_utc)
        if ended < started:
            raise ValueError("Fechas de escucha fuera de orden")
        object.__setattr__(self, "started_at_utc", started)
        object.__setattr__(self, "ended_at_utc", ended)
        object.__setattr__(self, "end_reason", EndReason(self.end_reason))

    @property
    def ended_naturally(self) -> bool:
        return self.end_reason == EndReason.NATURAL

    @property
    def counted(self) -> bool:
        return self.played_ms >= 30_000 or (
            self.ended_naturally
            and self.duration_ms is not None
            and 0 < self.duration_ms < 60_000
            and self.covered_ms * 2 >= self.duration_ms
        )

    @property
    def coverage(self) -> float | None:
        return self.covered_ms / self.duration_ms if self.duration_ms else None

    def to_dict(self) -> dict:
        return dict(
            asdict(self),
            started_at_utc=self.started_at_utc.isoformat(),
            ended_at_utc=self.ended_at_utc.isoformat(),
            end_reason=self.end_reason.value,
            ended_naturally=self.ended_naturally,
        )

    @classmethod
    def from_dict(cls, data: dict) -> ListenEvent:
        fields = dict(data)
        fields.pop("ended_naturally", None)
        for field in ("started_at_utc", "ended_at_utc"):
            fields[field] = datetime.fromisoformat(fields[field])
        return cls(**fields)


@dataclass(frozen=True)
class ExternalListen:
    source_id: str
    account_ref: str
    recording_ref: str
    happened_at_utc: datetime
    anchor: str = "reported"
    precision: str = "second"
    source_event_id: str | None = None
    played_ms: int | None = None
    duration_ms: int | None = None
    title: str = ""
    artist: str = ""
    album: str = ""
    genre: str = ""
    isrc: str = ""
    release_date: str = ""
    evidence: str = "declared"
    v: int = 1

    def __post_init__(self) -> None:
        for value in (self.source_id, self.account_ref, self.recording_ref):
            opaque_ref(value)
        if self.source_event_id is not None:
            opaque_ref(self.source_event_id)
        _check_text(self.title, self.artist, self.album, self.genre, self.isrc, self.release_date)
        _check_ms(self.played_ms, nullable=True)
        _check_ms(self.duration_ms, nullable=True)
        if self.v != 1 or self.anchor not in ("started", "ended", "reported", "observed"):
            raise ValueError("Ancla o versión desconocida")
        if self.precision not in ("second", "minute") or self.evidence not in ("declared", "reported_time"):
            raise ValueError("Precisión o evidencia desconocida")
        ts = utc_datetime(self.happened_at_utc)
        object.__setattr__(
            self, "happened_at_utc",
            ts.replace(microsecond=0) if self.precision == "second" else ts.replace(second=0, microsecond=0),
        )

    def to_dict(self) -> dict:
        return dict(asdict(self), happened_at_utc=self.happened_at_utc.isoformat())

    @classmethod
    def from_dict(cls, data: dict) -> ExternalListen:
        return cls(**dict(data, happened_at_utc=datetime.fromisoformat(data["happened_at_utc"])))


class ListeningAttempt:
    """Acepta una sola vía de muestras efectivas por generación y carga activa."""

    def __init__(
        self, *, recording_ref: str, source_ref: str, duration_ms: int | None = None,
        context_ref: str | None = None, started_at: datetime | None = None,
        attempt_id: str | None = None, title: str = "", artist: str = "", album: str = "",
        genre: str = "", isrc: str = "", release_date: str = "",
    ) -> None:
        self._start = started_at
        now = started_at if started_at is not None else datetime.now().astimezone()
        utc_datetime(now)
        ident = attempt_id or uuid4().hex
        self._event = ListenEvent(
            event_id=ident, attempt_id=ident, source_ref=source_ref, recording_ref=recording_ref,
            started_at_utc=now, offset_min=int(now.utcoffset().total_seconds() / 60),
            ended_at_utc=now, played_ms=0, covered_ms=0, duration_ms=duration_ms or None,
            end_reason=EndReason.INTERRUPTED, context_ref=context_ref, title=title,
            artist=artist, album=album, genre=genre, isrc=isrc, release_date=release_date,
        )
        self._base: tuple[float, float, float] | None = None
        self._generation: int | None = None
        self._intervals: list[tuple[float, float]] = []
        self._played_ms = 0.0
        self._partial = False
        self._finished = False

    @property
    def attempt_id(self) -> str:
        return self._event.attempt_id

    def set_duration(self, duration_ms: int) -> None:
        if duration_ms > 0 and not self._finished:
            self._event = replace(self._event, duration_ms=duration_ms)

    def discontinuity(self, *, uncertain: bool = False) -> None:
        self._base = None
        self._partial |= uncertain

    def sample(
        self, position_ms: int, monotonic_s: float, *, generation: int = 0,
        active: bool = True, rate: float = 1.0,
    ) -> None:
        if self._finished or (self._generation is not None and generation < self._generation):
            return
        if generation != self._generation:
            self._generation = generation
            self.discontinuity()
        if not active or not (math.isfinite(position_ms) and math.isfinite(monotonic_s)
                              and math.isfinite(rate) and rate > 0 and position_ms >= 0):
            self.discontinuity(uncertain=active)
            return
        if self._start is None:
            self._start = datetime.now().astimezone()
            self._event = replace(
                self._event, started_at_utc=self._start, ended_at_utc=self._start,
                offset_min=int(self._start.utcoffset().total_seconds() / 60),
            )
        old = self._base
        if old is not None and monotonic_s <= old[1]:
            return
        if self._event.duration_ms:
            position_ms = min(position_ms, self._event.duration_ms)
        self._base = (position_ms, monotonic_s, rate)
        if old is None or old[2] != rate:
            return
        advance = position_ms - old[0]
        elapsed = monotonic_s - old[1]
        expected = elapsed * 1000 * rate
        if elapsed > MAX_SAMPLE_GAP_S or advance < 0 or advance > expected + max(150, expected * 0.2):
            self._partial = True
            return
        if not advance:
            return
        measured = min(advance, expected)
        self._played_ms += measured / rate
        self._add_interval(old[0], old[0] + measured)

    def _add_interval(self, start: float, end: float) -> None:
        i = bisect_left(self._intervals, (start, end))
        if i > 0 and self._intervals[i - 1][1] >= start:
            i -= 1
            start = self._intervals[i][0]
        j = i
        while j < len(self._intervals) and self._intervals[j][0] <= end:
            end = max(end, self._intervals[j][1])
            j += 1
        self._intervals[i:j] = [(start, end)]

    def _summary(self, reason: EndReason, ended_at: datetime | None) -> ListenEvent | None:
        played = round(self._played_ms)
        if not played:
            return None
        covered = round(sum(end - start for start, end in self._intervals))
        if self._event.duration_ms is not None:
            covered = min(covered, self._event.duration_ms)
        now = utc_datetime(ended_at or datetime.now(timezone.utc))
        return replace(
            self._event, ended_at_utc=max(self._event.started_at_utc, now),
            played_ms=played, covered_ms=covered, end_reason=reason,
            quality="partial" if self._partial or reason == EndReason.INTERRUPTED else "measured",
        )

    def checkpoint(self) -> ListenEvent | None:
        return None if self._finished else self._summary(EndReason.INTERRUPTED, None)

    def finish(self, reason: EndReason | str, *, ended_at: datetime | None = None) -> ListenEvent | None:
        if self._finished:
            return None
        summary = self._summary(EndReason(reason), ended_at)
        self._finished = True
        return summary
