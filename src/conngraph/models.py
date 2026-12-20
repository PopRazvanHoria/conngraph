"""Nodes, edges, evidence and the date rules for ties that start and end."""

from __future__ import annotations

import calendar
import hashlib
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

CONFIDENCE_LEVELS = ("documented", "reported", "inferred")
END_REASONS = ("explicit", "inferred", "unknown")
PRECISIONS = ("year", "month", "day")

_DATE_RE = re.compile(r"^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?$")


def normalize_date(value: Any, *, end: bool = False) -> tuple[str, str]:
    """Turn YYYY, YYYY-MM or YYYY-MM-DD into a full ISO date plus its precision.

    A partial date is widened to its whole period: the start of it, or the end of it
    when ``end`` is true. ``2019`` becomes 2019-01-01 (or 2019-12-31), precision "year".
    """
    if isinstance(value, datetime):
        return value.date().isoformat(), "day"
    if isinstance(value, date):
        return value.isoformat(), "day"
    text = str(value).strip()
    match = _DATE_RE.match(text)
    if not match:
        raise ValueError(f"invalid date {value!r}: use YYYY, YYYY-MM or YYYY-MM-DD")
    year_s, month_s, day_s = match.groups()
    year = int(year_s)
    if day_s:
        return date(year, int(month_s), int(day_s)).isoformat(), "day"
    if month_s:
        month = int(month_s)
        if not 1 <= month <= 12:
            raise ValueError(f"invalid month in {value!r}")
        day = calendar.monthrange(year, month)[1] if end else 1
        return date(year, month, day).isoformat(), "month"
    return (date(year, 12, 31) if end else date(year, 1, 1)).isoformat(), "year"


def format_date(iso: str | None, precision: str | None) -> str | None:
    """Show a stored date only as precisely as it is known."""
    if iso is None:
        return None
    if precision == "year":
        return iso[:4]
    if precision == "month":
        return iso[:7]
    return iso


@dataclass
class Evidence:
    url: str
    doc_type: str
    retrieved_at: str | None = None
    document_id: str | None = None
    note: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Evidence:
        unknown = set(data) - {"url", "doc_type", "retrieved_at", "document_id", "note"}
        if unknown:
            raise ValueError(f"evidence: unknown fields {sorted(unknown)}")
        if not data.get("url") or not data.get("doc_type"):
            raise ValueError("evidence needs 'url' and 'doc_type'")
        return cls(**data)

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items() if v is not None}


@dataclass
class Node:
    id: str
    type: str
    label: str
    properties: dict[str, Any] = field(default_factory=dict)
    aliases: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Node:
        for key in ("id", "type", "label"):
            if not data.get(key):
                raise ValueError(f"node needs {key!r}: {data!r}")
        unknown = set(data) - {"id", "type", "label", "properties", "aliases"}
        if unknown:
            raise ValueError(f"node {data['id']}: unknown fields {sorted(unknown)}")
        return cls(
            id=data["id"],
            type=data["type"],
            label=data["label"],
            properties=dict(data.get("properties") or {}),
            aliases=list(data.get("aliases") or []),
        )


_EDGE_FIELDS = {
    "id", "type", "subtype", "source", "target", "valid_from", "valid_to",
    "end_reason", "last_seen", "confidence", "weight", "properties", "evidence",
}


@dataclass
class Edge:
    type: str
    source: str
    target: str
    subtype: str | None = None
    valid_from: str | None = None
    valid_to: str | None = None
    from_precision: str | None = None
    to_precision: str | None = None
    end_reason: str | None = None
    last_seen: str | None = None
    seen_precision: str | None = None
    confidence: str = "documented"
    weight: float | None = None
    properties: dict[str, Any] = field(default_factory=dict)
    evidence: list[Evidence] = field(default_factory=list)
    id: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Edge:
        """Build an edge from import data, normalizing its partial dates."""
        unknown = set(data) - _EDGE_FIELDS
        if unknown:
            raise ValueError(f"edge: unknown fields {sorted(unknown)}")
        for key in ("type", "source", "target"):
            if not data.get(key):
                raise ValueError(f"edge needs {key!r}: {data!r}")
        valid_from = from_precision = valid_to = to_precision = last_seen = seen_precision = None
        if data.get("valid_from") is not None:
            valid_from, from_precision = normalize_date(data["valid_from"])
        if data.get("valid_to") is not None:
            valid_to, to_precision = normalize_date(data["valid_to"], end=True)
        if data.get("last_seen") is not None:
            last_seen, seen_precision = normalize_date(data["last_seen"], end=True)
        end_reason = data.get("end_reason")
        if valid_to is not None and end_reason is None:
            end_reason = "explicit"
        return cls(
            id=data.get("id"),
            type=data["type"],
            subtype=data.get("subtype"),
            source=data["source"],
            target=data["target"],
            valid_from=valid_from,
            valid_to=valid_to,
            from_precision=from_precision,
            to_precision=to_precision,
            end_reason=end_reason,
            last_seen=last_seen,
            seen_precision=seen_precision,
            confidence=data.get("confidence", "documented"),
            weight=data.get("weight"),
            properties=dict(data.get("properties") or {}),
            evidence=[Evidence.from_dict(e) for e in data.get("evidence") or []],
        )

    @property
    def effective_to(self) -> str | None:
        """The date the tie stops counting as active (see SPEC.md, section 3.2)."""
        if self.valid_to is not None:
            return self.valid_to
        if self.end_reason == "unknown":
            return self.last_seen
        return None

    def make_id(self) -> str:
        key = "|".join([self.type, self.source, self.target, self.subtype or "", self.valid_from or ""])
        return "e:" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]

    def active_at(self, day: str) -> bool:
        day, _ = normalize_date(day)
        end = self.effective_to
        return (self.valid_from is None or self.valid_from <= day) and (end is None or end >= day)

    def overlaps(self, start: str, end: str) -> bool:
        start, _ = normalize_date(start)
        end, _ = normalize_date(end, end=True)
        tie_end = self.effective_to
        return (self.valid_from is None or self.valid_from <= end) and (tie_end is None or tie_end >= start)
