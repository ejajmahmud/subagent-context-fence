"""CLI entrypoint for Subagent Context Fence."""
import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional

from .core import FenceError, FencePolicy, TranscriptEvent, partition_context_envelope


def _demo_events() -> List[TranscriptEvent]:
    return [
        TranscriptEvent("inv-1", "system", "Never leak PII or modify files outside workspace.", scope="global", kind="invariant", pinned=True),
        TranscriptEvent("bil-1", "assistant", "Invoice settlement secrets for finance.", scope="billing", kind="message"),
        TranscriptEvent("cod-1", "tool", "raw log line " * 140 + " output at artifact://logs/test_run.json", scope="coder", kind="tool_output"),
        TranscriptEvent("cod-2", "user", "Patch parser bug and verify unit tests.", scope="coder", kind="message"),
    ]


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Partition coordinator transcripts into isolated subagent envelopes.")
    parser.add_argument("--demo", action="store_true", help="Run built-in demo partitioning.")
    parser.add_argument("--input", type=str, help="Path to JSON file with target_scope, events, and policy.")
    parser.add_argument("--scope", type=str, default="coder", help="Target scope for --demo.")
    args = parser.parse_args(argv)

    if not args.demo and not args.input:
        parser.print_help(sys.stderr)
        return 1

    try:
        if args.demo:
            env = partition_context_envelope(_demo_events(), target_scope=args.scope, policy=FencePolicy(max_envelope_tokens=500))
        else:
            payload = json.loads(Path(args.input).read_text(encoding="utf-8"))
            events = [
                TranscriptEvent(
                    event_id=e["event_id"],
                    role=e["role"],
                    content=e["content"],
                    scope=e.get("scope", "shared"),
                    kind=e.get("kind", "message"),
                    pinned=bool(e.get("pinned", False)),
                    artifact_paths=tuple(e.get("artifact_paths", [])),
                    tokens=e.get("tokens"),
                )
                for e in payload.get("events", [])
            ]
            pol_raw = payload.get("policy", {})
            policy = FencePolicy(
                max_envelope_tokens=int(pol_raw.get("max_envelope_tokens", 2000)),
                max_tool_dump_tokens=int(pol_raw.get("max_tool_dump_tokens", 120)),
                strip_foreign_scopes=bool(pol_raw.get("strip_foreign_scopes", True)),
                compact_tool_dumps=bool(pol_raw.get("compact_tool_dumps", True)),
            )
            env = partition_context_envelope(events, target_scope=payload["target_scope"], policy=policy)
        print(json.dumps(env.to_dict(), indent=2))
        return 0
    except (OSError, KeyError, TypeError, ValueError, FenceError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
