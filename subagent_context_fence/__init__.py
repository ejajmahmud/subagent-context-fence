"""Subagent Context Fence for isolating coordinator transcripts into clean envelopes."""
from .core import (
    ContextEnvelope,
    EnvelopeItem,
    FenceError,
    FencePolicy,
    TranscriptEvent,
    extract_artifact_pointers,
    partition_context_envelope,
)

__version__ = "0.1.0"
__all__ = [
    "ContextEnvelope",
    "EnvelopeItem",
    "FenceError",
    "FencePolicy",
    "TranscriptEvent",
    "extract_artifact_pointers",
    "partition_context_envelope",
]
