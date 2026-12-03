import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


HOOKS = Path(__file__).resolve().parents[1] / "plugin/hooks"
MARKER = "-----BEGIN " + "PRIVATE KEY-----"


def run_hook(command, payload, env=None):
    return subprocess.run(
        command, input=json.dumps(payload), text=True, capture_output=True, env=env,
        check=False,
    )


class SecretsGuardTest(unittest.TestCase):
    def run_patch(self, *lines):
        patch = "\n".join(("*** Begin Patch", *lines, "*** End Patch"))
        return run_hook(
            [sys.executable, HOOKS / "secrets-guard.py"],
            {"tool_name": "apply_patch", "tool_input": {"command": patch}},
        )

    def test_patch_scans_added_lines_using_each_destination(self):
        result = self.run_patch(
            "*** Add File: example.md", "+" + MARKER,
            "*** Update File: draft.txt", "*** Move to: app.py", "@@",
            "+" + MARKER,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("app.py", result.stderr)
        self.assertNotIn(MARKER, result.stderr)

    def test_patch_accepts_removal_and_existing_exempt_paths(self):
        result = self.run_patch(
            "*** Update File: app.py", "@@", "-" + MARKER, "+clean = True",
            "*** Add File: docs/example.md", "+" + MARKER,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_claude_write_still_blocks(self):
        result = run_hook(
            [sys.executable, HOOKS / "secrets-guard.py"],
            {"tool_name": "Write", "tool_input": {"file_path": "app.py", "content": MARKER}},
        )
        self.assertEqual(result.returncode, 2)


class RtkRewriteTest(unittest.TestCase):
    def test_codex_ask_passes_through_claude_ask_still_rewrites(self):
        with tempfile.TemporaryDirectory() as directory:
            rtk = Path(directory) / "rtk"
            rtk.write_text(
                '#!/bin/sh\n'
                'if [ "$1" = --version ]; then echo 0.23.0; exit 0; fi\n'
                'printf "rtk %s\\n" "$2"\n'
                'exit "${TEST_RTK_EXIT:-3}"\n'
            )
            rtk.chmod(0o755)
            env = {**os.environ, "PATH": f"{directory}:{os.environ['PATH']}"}
            command = ["/bin/bash", HOOKS / "rtk-rewrite.sh"]
            payload = {"tool_input": {"command": "git status --short"}}
            codex = {**payload, "turn_id": "codex-fixture"}

            result = run_hook(command, codex, env)
            self.assertEqual((result.returncode, result.stdout), (0, ""))
            claude = run_hook(command, payload, env)
            output = json.loads(claude.stdout)["hookSpecificOutput"]
            self.assertEqual(output["updatedInput"]["command"], "rtk git status --short")
            self.assertNotIn("permissionDecision", output)

            allowed = run_hook(command, codex, {**env, "TEST_RTK_EXIT": "0"})
            self.assertEqual(
                json.loads(allowed.stdout)["hookSpecificOutput"]["permissionDecision"], "allow"
            )


if __name__ == "__main__":
    unittest.main()
