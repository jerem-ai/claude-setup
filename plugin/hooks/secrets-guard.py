#!/usr/bin/env python3
"""
secrets-guard — PreToolUse hook for Claude Code and Codex
Scans file writes/edits for hardcoded secrets before they land on disk.
Exit 2 = block + warn. Exit 0 = clean.
"""

import json
import re
import sys

# ─── Patterns ─────────────────────────────────────────────────────────────────
# Each entry: (label, regex)
# Ordered roughly by false-positive risk (low → high)

PATTERNS = [
    # Anthropic
    ("Anthropic API key", r"sk-ant-[a-zA-Z0-9\-_]{20,}"),

    # Supabase
    ("Supabase service role key", r"eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9\.[a-zA-Z0-9_\-]{50,}"),
    ("Supabase URL", r"https://[a-z]{20,}\.supabase\.co"),

    # AWS
    ("AWS access key ID", r"AKIA[0-9A-Z]{16}"),
    ("AWS secret access key", r"(?i)aws.{0,20}secret.{0,20}['\"][0-9a-zA-Z/+]{40}['\"]"),

    # GitHub
    ("GitHub personal access token", r"gh[pousr]_[a-zA-Z0-9]{36,}"),
    ("GitHub fine-grained token", r"github_pat_[a-zA-Z0-9_]{80,}"),

    # Stripe
    ("Stripe live secret key", r"sk_live_[a-zA-Z0-9]{24,}"),
    ("Stripe live publishable key", r"pk_live_[a-zA-Z0-9]{24,}"),

    # Generic DB connection strings with embedded credentials
    ("PostgreSQL URI with password", r"postgresql://[^:]+:[^@]{6,}@"),
    ("MongoDB URI with password", r"mongodb(\+srv)?://[^:]+:[^@]{6,}@"),

    # Private keys
    ("PEM private key", r"-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----"),

    # Generic high-entropy assignments (last resort, higher false-positive risk)
    ("Adzuna API key", r"(?i)adzuna.{0,10}(key|secret).{0,5}['\"][a-zA-Z0-9]{16,}['\"]"),
    ("JSearch API key", r"(?i)jsearch.{0,10}(key|token).{0,5}['\"][a-zA-Z0-9]{20,}['\"]"),
    ("Generic API key assignment", r"(?i)(api_key|apikey|api_secret|access_token|auth_token|private_key)\s*[=:]\s*['\"][a-zA-Z0-9\-_\.]{20,}['\"]"),
]

# Files we never flag — test fixtures, examples, docs
SAFE_PATH_PATTERNS = [
    r"\.md$", r"\.txt$", r"\.rst$",
    r"test[s]?/", r"__tests__/", r"spec/",
    r"fixtures?/", r"examples?/", r"\.example$", r"\.sample$",
    r"CHANGELOG", r"LICENSE",
]

# ─── Main ─────────────────────────────────────────────────────────────────────

def is_safe_path(path: str) -> bool:
    return any(re.search(p, path, re.IGNORECASE) for p in SAFE_PATH_PATTERNS)


def scan(content: str) -> list[tuple[str, str]]:
    """Return list of (label, matched_snippet) for each hit."""
    hits = []
    for label, pattern in PATTERNS:
        for m in re.finditer(pattern, content):
            snippet = m.group(0)
            # Redact middle of match so we don't log the actual secret
            if len(snippet) > 12:
                snippet = snippet[:6] + "..." + snippet[-4:]
            hits.append((label, snippet))
    return hits


def extract_content(tool_input: dict) -> tuple[str, str]:
    """Pull the written content and file path out of the tool input."""
    content = ""
    path = tool_input.get("file_path") or tool_input.get("path") or ""

    # Write tool
    if "content" in tool_input:
        content = tool_input["content"]
    # Edit / MultiEdit tool
    elif "new_string" in tool_input:
        content = tool_input["new_string"]
    elif "edits" in tool_input:
        content = " ".join(e.get("new_string", "") for e in tool_input.get("edits", []))

    return content, path


def patch_writes(patch: str):
    path = ""
    added = []
    for line in patch.splitlines():
        if line.startswith(("*** Add File: ", "*** Update File: ", "*** Delete File: ")):
            if added:
                yield "\n".join(added), path
            operation, path = line.split(": ", 1)
            added = []
            if operation == "*** Delete File":
                path = ""
        elif path and line.startswith("*** Move to: "):
            path = line.split(": ", 1)[1]
        elif path and line.startswith("+"):
            added.append(line[1:])
    if added:
        yield "\n".join(added), path


def main():
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, EOFError):
        sys.exit(0)  # Not our business

    if not isinstance(payload, dict):
        return
    tool_name = payload.get("tool_name")
    tool_input = payload.get("tool_input", {})
    if not isinstance(tool_input, dict):
        return
    if tool_name == "apply_patch":
        patch = tool_input.get("command")
        if not isinstance(patch, str):
            return
        writes = patch_writes(patch)
    elif tool_name in ("Write", "Edit", "MultiEdit"):
        writes = (extract_content(tool_input),)
    else:
        return

    for content, path in writes:
        if not isinstance(content, str) or is_safe_path(path):
            continue
        hits = scan(content)
        if hits:
            lines = ["🔐 secrets-guard: potential secret(s) detected in write to " + (path or "file") + "\n"]
            lines.extend(f"  • {label}: {snippet}" for label, snippet in hits)
            lines.append("\nMove secrets to .env and reference via process.env / os.environ instead.")
            lines.append("If this is a false positive, ask Jeremy to make the edit manually.")
            print("\n".join(lines), file=sys.stderr)
            sys.exit(2)


if __name__ == "__main__":
    main()
