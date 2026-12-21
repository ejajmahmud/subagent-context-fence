"""Unit tests for subagent_context_fence."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path

from subagent_context_fence import (
    FenceError,
    FencePolicy,
    TranscriptEvent,
    extract_artifact_pointers,
    partition_context_envelope,
)
from subagent_context_fence.cli import main as cli_main


class TestSubagentContextFence(unittest.TestCase):
    def test_extracts_artifact_pointers(self) -> None:
        text = "Saved build to artifact://ci/build_42.whl and /workspace/out/report.json."
        ptrs = extract_artifact_pointers(text)
        self.assertIn("artifact://ci/build_42.whl", ptrs)
        self.assertIn("/workspace/out/report.json", ptrs)

    def test_isolates_foreign_scope_and_compacts_dump(self) -> None:
        events = [
            TranscriptEvent("inv", "system", "Pinned rule.", scope="global", kind="invariant", pinned=True),
            TranscriptEvent("foreign", "assistant", "Private HR salary notes.", scope="hr", kind="message"),
            TranscriptEvent("dump", "tool", "verbose trace " * 150 + " artifact://trace/run1.log", scope="coder", kind="tool_output"),
            TranscriptEvent("task", "user", "Fix coder bug.", scope="coder", kind="message"),
        ]
        env = partition_context_envelope(events, target_scope="coder", policy=FencePolicy(max_envelope_tokens=400, max_tool_dump_tokens=50))
        self.assertEqual(env.blocked_event_ids, ("foreign",))
        self.assertEqual(env.compacted_event_ids, ("dump",))
        self.assertIn("artifact://trace/run1.log", env.artifact_pointers)
        self.assertLess(env.tokens_after, env.tokens_before)

    def test_trims_oldest_non_pinned_events_under_tight_budget(self) -> None:
        events = [
            TranscriptEvent("inv", "system", "Pinned rule.", kind="invariant", pinned=True, tokens=20),
            TranscriptEvent("old", "user", "First step details.", scope="coder", tokens=50),
            TranscriptEvent("new", "user", "Latest step details.", scope="coder", tokens=50),
        ]
        env = partition_context_envelope(events, target_scope="coder", policy=FencePolicy(max_envelope_tokens=80))
        kept_ids = [i.event_id for i in env.items]
        self.assertEqual(kept_ids, ["inv", "new"])
        self.assertEqual(env.trimmed_event_ids, ("old",))

    def test_invariant_overflow_raises_fence_error(self) -> None:
        events = [TranscriptEvent("inv", "system", "Huge invariant", kind="invariant", pinned=True, tokens=300)]
        with self.assertRaises(FenceError):
            partition_context_envelope(events, target_scope="coder", policy=FencePolicy(max_envelope_tokens=100))
        with self.assertRaises(FenceError):
            TranscriptEvent("x", "user", "bad", kind="unknown")

    def test_cli_demo_and_input(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["--demo", "--scope", "coder"])
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertEqual(data["target_scope"], "coder")
        self.assertIn("bil-1", data["blocked_event_ids"])

        with tempfile.TemporaryDirectory() as tmpdir:
            p = Path(tmpdir) / "fence.json"
            p.write_text(
                json.dumps({
                    "target_scope": "qa",
                    "events": [
                        {"event_id": "e1", "role": "system", "content": "Always verify assertions.", "kind": "invariant", "pinned": True},
                        {"event_id": "e2", "role": "user", "content": "Billing secret", "scope": "finance"},
                        {"event_id": "e3", "role": "user", "content": "Run integration suite.", "scope": "qa"},
                    ],
                }),
                encoding="utf-8",
            )
            out_buf = io.StringIO()
            with redirect_stdout(out_buf):
                rc2 = cli_main(["--input", str(p)])
            self.assertEqual(rc2, 0)
            parsed = json.loads(out_buf.getvalue())
            self.assertEqual(parsed["blocked_event_ids"], ["e2"])

        err = io.StringIO()
        with redirect_stderr(err):
            rc3 = cli_main([])
        self.assertEqual(rc3, 1)


if __name__ == "__main__":
    unittest.main()
