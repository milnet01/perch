#!/usr/bin/env python3
"""Mechanical documentation checks for the local and CI gates.

Two checks, both zero-judgement:

1. **Cross-references** — every relative Markdown link in the scanned set
   resolves to a file that exists, and every ``#anchor`` matches a heading
   in the target document.
2. **Drift** — a retired or forbidden string must not appear outside the
   documents that exist to record it.

Judging whether a doc still matches the shipped code, and whether a swapped
library named in prose is history or a live claim, is left to the global
debt-sweep and check-doc-facts skills (the swapped names are this project's dead_names map
in .claude/workflow.json). Those need a reader, so they are deliberately
not here — a gate that needs
judgement is a gate that gets tuned until it passes. The swapped-library
grep is the worked example: every occurrence in this repo today is correct
rationale, so allow-listing them would leave the check vacuous.

Usage: python tools/docs_check.py   (exit 0 clean, 1 with findings)
"""

from __future__ import annotations

import functools
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]

# The documents a reader is expected to navigate. ROADMAP.md is excluded:
# it is a generated render of the roadmap store (see CLAUDE.md), so a
# finding there is a store-content bug and is not fixable in the file.
SCANNED = [
    *sorted(ROOT.glob("docs/*.md")),
    ROOT / "README.md",
    ROOT / "CONTRIBUTING.md",
    ROOT / "CODE_OF_CONDUCT.md",
    ROOT / "CHANGELOG.md",
    ROOT / "CLAUDE.md",
    # Packaging prose a reader follows. bump.json rewrites the version in the
    # AppImage README.
    ROOT / "packaging/appimage/README.md",
]

# Not documents, so no link check — but each states the Python floor, which
# is exactly where a stale floor would ship.
DRIFT_ONLY = [
    ROOT / "pyproject.toml",
    ROOT / "packaging/rpm/perch.spec",
    ROOT / "packaging/aur/PKGBUILD",
    ROOT / "packaging/aur/perch-git/PKGBUILD",
    ROOT / "packaging/flathub/io.github.milnet01.Perch.yml",
]

# [text](target) — skip images, which carry the same shape behind a `!`.
LINK = re.compile(r"(?<!\!)\[[^\]]*\]\(([^)\s]+)\)")
HEADING = re.compile(r"^#{1,6}\s+(.*?)\s*$")
FENCE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")
CODE_SPAN = re.compile(r"(`[^`]*`)")
INLINE_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
EMPHASIS_UNDERSCORES = re.compile(r"(?<!\w)(_{1,2})(?=\S)(.+?)(?<=\S)\1(?!\w)")
SKIP_SCHEMES = ("http://", "https://", "mailto:", "ftp://")


@dataclass(frozen=True)
class DriftRule:
    name: str
    pattern: re.Pattern[str]
    allowed: frozenset[str]
    why: str


DRIFT_RULES = (
    DriftRule(
        name="retired KWin scripting API (Plasma 5)",
        pattern=re.compile(r"\b(clientAdded|clientList|clientRemoved|clientActivated)\b"),
        allowed=frozenset({"docs/05-backend-kwin.md", "docs/11-roadmap.md"}),
        why="renamed in the Plasma 5 to 6 transition; only the KWin backend "
        "doc's comparison section and the research log may name them",
    ),
    DriftRule(
        name="pre-3.12 Python floor",
        pattern=re.compile(
            r"(?:requires-python.*|python_requires.*|>= ?)\b3\.(?:\d|1[01])(?!\d)"
        ),
        allowed=frozenset({"docs/coding-standards.md", "docs/contributing-dev-setup.md"}),
        why="Perch floors Python 3.12 (Phase 2.5 research); the two standards "
        "documents state that rule and so must quote the string",
    ),
)


def slug(heading: str) -> str:
    """GitHub's heading-to-anchor transform, near enough for a link check.

    Underscores are part of the anchor, except the pairs that mark emphasis
    outside a code span. Each whitespace character becomes one hyphen; runs
    are NOT collapsed. ``## v1.0.1 - Get it downloadable`` with an em dash
    anchors as ``v101--get-it-downloadable``, because the dropped dash leaves
    two spaces behind. Collapsing them reports a working link as broken.
    """
    text = "".join(
        part[1:-1]
        if CODE_SPAN.fullmatch(part)
        else EMPHASIS_UNDERSCORES.sub(r"\2", INLINE_LINK.sub(r"\1", part))
        for part in CODE_SPAN.split(heading)
    )
    text = re.sub(r"[^\w\s-]", "", text.lower())
    return re.sub(r"\s", "-", text.strip())


@functools.cache
def anchors(path: Path) -> frozenset[str]:
    # Cached: one document is the target of many links, and re-reading and
    # re-slugging it per link made the check scale with the link count.
    if path.suffix != ".md" or not path.is_file():
        return frozenset()
    found: set[str] = set()
    fence = ""
    for line in path.read_text(encoding="utf-8").splitlines():
        marker = FENCE.match(line)
        if fence:
            # Closed by the same character, at least as long, with no text after.
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = ""
            continue
        if marker:
            fence = marker[1]
            continue
        match = HEADING.match(line)
        if match:
            base = anchor = slug(match[1])
            repeat = 0
            while anchor in found:  # GitHub numbers a repeated heading
                repeat += 1
                anchor = f"{base}-{repeat}"
            found.add(anchor)
    return frozenset(found)


def check_links(findings: list[str]) -> None:
    for doc in SCANNED:
        if not doc.is_file():
            continue
        rel = doc.relative_to(ROOT)
        for number, line in enumerate(doc.read_text(encoding="utf-8").splitlines(), 1):
            for target in LINK.findall(line):
                if target.startswith(SKIP_SCHEMES):
                    continue
                file_part, _, anchor = target.partition("#")
                if not file_part:  # same-document anchor
                    resolved = doc
                else:
                    resolved = (doc.parent / file_part).resolve()
                    if not resolved.exists():
                        findings.append(f"{rel}:{number}: link target missing — {target}")
                        continue
                if (
                    anchor
                    and resolved.suffix == ".md"
                    and unquote(anchor) not in anchors(resolved)
                ):
                    findings.append(f"{rel}:{number}: anchor not a heading — {target}")


def check_drift(findings: list[str]) -> None:
    for rule in DRIFT_RULES:
        for doc in (*SCANNED, *DRIFT_ONLY):
            if not doc.is_file():
                continue
            rel = doc.relative_to(ROOT)
            if str(rel) in rule.allowed:
                continue
            for number, line in enumerate(doc.read_text(encoding="utf-8").splitlines(), 1):
                if rule.pattern.search(line):
                    findings.append(
                        f"{rel}:{number}: {rule.name} — {rule.why}\n      {line.strip()[:120]}"
                    )


def check_listed(findings: list[str]) -> None:
    for doc in (*SCANNED, *DRIFT_ONLY):
        if not doc.is_file():
            findings.append(f"{doc.relative_to(ROOT)}: listed for scanning but missing")


def main() -> int:
    findings: list[str] = []
    check_listed(findings)
    check_links(findings)
    check_drift(findings)
    if findings:
        print(f"docs_check: {len(findings)} finding(s)")
        for finding in findings:
            print(f"  - {finding}")
        return 1
    print(
        f"docs_check: clean ({len(SCANNED)} documents and "
        f"{len(DRIFT_ONLY)} manifests scanned)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
