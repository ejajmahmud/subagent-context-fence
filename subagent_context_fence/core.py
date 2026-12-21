"""Core context fencing engine for subagent transcript partitioning."""
import math
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple


class FenceError(ValueError):
    """Raised when transcript events or fencing policy are invalid."""


_ARTIFACT_PATTERN = re.compile(
    r"(?:artifact://[^\s,;\"'>]+|file://[^\s,;\"'>]+|(?:[A-Za-z]:)?(?:/|\\)?(?:[\w.-]+[/\\])+[\w.-]+\.[A-Za-z0-9]{1,8})"
)


def _estimate_tokens(text: str) -> int:
    if not text or not text.strip():
        return 0
    return max(1, int(math.ceil(len(text.split()) * 1.3)))


def extract_artifact_pointers(text: str) -> Tuple[str, ...]:
    """Extracts unique artifact URIs and file path pointers from text."""
    seen: List[str] = []
    for match in _ARTIFACT_PATTERN.findall(text):
        cleaned = match.rstrip(".)],:")
        if cleaned and cleaned not in seen:
            seen.append(cleaned)
    return tuple(seen)


@dataclass(frozen=True)
class TranscriptEvent:
    """Single event in a shared multi-agent coordinator transcript."""

    event_id: str
    role: str
    content: str
    scope: str = "shared"
    kind: str = "message"  # message | invariant | tool_output | artifact
    pinned: bool = False
    artifact_paths: Tuple[str, ...] = ()
    tokens: Optional[int] = None

    def __post_init__(self) -> None:
        if not self.event_id or not self.event_id.strip():
            raise FenceError("event_id must be non-empty")
        if not self.role or not self.role.strip():
            raise FenceError(f"role must be non-empty for {self.event_id}")
        if not self.scope or not self.scope.strip():
            raise FenceError(f"scope must be non-empty for {self.event_id}")
        if self.kind not in ("message", "invariant", "tool_output", "artifact"):
            raise FenceError(f"unsupported kind '{self.kind}' for {self.event_id}")
        if self.tokens is not None and self.tokens < 0:
            raise FenceError(f"tokens must be >= 0 for {self.event_id}")

    @property
    def effective_tokens(self) -> int:
        if self.tokens is not None:
            return self.tokens
        return _estimate_tokens(self.content)

    @property
    def all_pointers(self) -> Tuple[str, ...]:
        merged = list(self.artifact_paths)
        for p in extract_artifact_pointers(self.content):
            if p not in merged:
                merged.append(p)
        return tuple(merged)


@dataclass(frozen=True)
class FencePolicy:
    """Isolation and compaction rules for a target subagent envelope."""

    max_envelope_tokens: int = 2000
    max_tool_dump_tokens: int = 120
    shared_scopes: Tuple[str, ...] = ("shared", "global")
    strip_foreign_scopes: bool = True
    compact_tool_dumps: bool = True

    def __post_init__(self) -> None:
        if self.max_envelope_tokens < 1:
            raise FenceError("max_envelope_tokens must be >= 1")
        if self.max_tool_dump_tokens < 10:
            raise FenceError("max_tool_dump_tokens must be >= 10")


@dataclass(frozen=True)
class EnvelopeItem:
    """Sanitized event included inside a subagent envelope."""

    event_id: str
    role: str
    kind: str
    content: str
    tokens: int
    compacted: bool
    pinned: bool
    artifact_pointers: Tuple[str, ...]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "event_id": self.event_id,
            "role": self.role,
            "kind": self.kind,
            "content": self.content,
            "tokens": self.tokens,
            "compacted": self.compacted,
            "pinned": self.pinned,
            "artifact_pointers": list(self.artifact_pointers),
        }


@dataclass(frozen=True)
class ContextEnvelope:
    """Isolated context envelope emitted for a single subagent scope."""

    target_scope: str
    items: Tuple[EnvelopeItem, ...]
    blocked_event_ids: Tuple[str, ...]
    compacted_event_ids: Tuple[str, ...]
    trimmed_event_ids: Tuple[str, ...]
    artifact_pointers: Tuple[str, ...]
    tokens_before: int
    tokens_after: int
    isolation_ratio: float

    def to_dict(self) -> Dict[str, Any]:
        return {
            "target_scope": self.target_scope,
            "items": [i.to_dict() for i in self.items],
            "blocked_event_ids": list(self.blocked_event_ids),
            "compacted_event_ids": list(self.compacted_event_ids),
            "trimmed_event_ids": list(self.trimmed_event_ids),
            "artifact_pointers": list(self.artifact_pointers),
            "tokens_before": self.tokens_before,
            "tokens_after": self.tokens_after,
            "isolation_ratio": round(self.isolation_ratio, 4),
        }


def _compact_dump_content(event: TranscriptEvent, pointers: Tuple[str, ...]) -> str:
    head = " ".join(event.content.split()[:12])
    ptr_text = ", ".join(pointers) if pointers else "none"
    return f"[Compacted tool_output {event.event_id}; preview='{head}'; artifacts={ptr_text}]"


def partition_context_envelope(
    events: Sequence[TranscriptEvent],
    target_scope: str,
    policy: Optional[FencePolicy] = None,
) -> ContextEnvelope:
    """Partitions coordinator events into an isolated, compacted subagent envelope."""
    if not target_scope or not target_scope.strip():
        raise FenceError("target_scope must be non-empty")
    if not events:
        raise FenceError("events must not be empty")
    pol = policy or FencePolicy()

    allowed_scopes = {target_scope.lower()} | {s.lower() for s in pol.shared_scopes}
    tokens_before = sum(e.effective_tokens for e in events)

    blocked_ids: List[str] = []
    compacted_ids: List[str] = []
    staged: List[Tuple[int, EnvelopeItem]] = []
    all_pointers: List[str] = []

    for idx, ev in enumerate(events):
        is_invariant = ev.pinned or ev.kind == "invariant"
        in_scope = ev.scope.lower() in allowed_scopes

        if not is_invariant and pol.strip_foreign_scopes and not in_scope:
            blocked_ids.append(ev.event_id)
            continue

        pointers = ev.all_pointers
        for ptr in pointers:
            if ptr not in all_pointers:
                all_pointers.append(ptr)

        ev_tokens = ev.effective_tokens
        if (
            pol.compact_tool_dumps
            and ev.kind == "tool_output"
            and not is_invariant
            and ev_tokens > pol.max_tool_dump_tokens
        ):
            compact_text = _compact_dump_content(ev, pointers)
            compacted_ids.append(ev.event_id)
            item = EnvelopeItem(
                event_id=ev.event_id,
                role=ev.role,
                kind=ev.kind,
                content=compact_text,
                tokens=_estimate_tokens(compact_text),
                compacted=True,
                pinned=False,
                artifact_pointers=pointers,
            )
        else:
            item = EnvelopeItem(
                event_id=ev.event_id,
                role=ev.role,
                kind=ev.kind,
                content=ev.content,
                tokens=ev_tokens,
                compacted=False,
                pinned=is_invariant,
                artifact_pointers=pointers,
            )
        staged.append((idx, item))

    # Enforce budget: invariants first, then most recent non-pinned items
    pinned_items = [(idx, it) for idx, it in staged if it.pinned]
    flex_items = [(idx, it) for idx, it in staged if not it.pinned]

    pinned_tokens = sum(it.tokens for _, it in pinned_items)
    if pinned_tokens > pol.max_envelope_tokens:
        raise FenceError(
            f"pinned invariants require {pinned_tokens} tokens exceeding max_envelope_tokens={pol.max_envelope_tokens}"
        )

    remaining = pol.max_envelope_tokens - pinned_tokens
    kept_flex: List[Tuple[int, EnvelopeItem]] = []
    trimmed_ids: List[str] = []

    for idx, it in reversed(flex_items):
        if it.tokens <= remaining:
            kept_flex.append((idx, it))
            remaining -= it.tokens
        else:
            trimmed_ids.append(it.event_id)

    final_ordered = sorted(pinned_items + kept_flex, key=lambda pair: pair[0])
    final_items = tuple(it for _, it in final_ordered)
    tokens_after = sum(it.tokens for it in final_items)
    ratio = 1.0 - (tokens_after / float(max(1, tokens_before)))

    return ContextEnvelope(
        target_scope=target_scope,
        items=final_items,
        blocked_event_ids=tuple(blocked_ids),
        compacted_event_ids=tuple(compacted_ids),
        trimmed_event_ids=tuple(reversed(trimmed_ids)),
        artifact_pointers=tuple(all_pointers),
        tokens_before=tokens_before,
        tokens_after=tokens_after,
        isolation_ratio=max(0.0, ratio),
    )
