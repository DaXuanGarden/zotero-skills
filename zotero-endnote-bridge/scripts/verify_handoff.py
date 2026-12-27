#!/usr/bin/env python3
"""Run the deterministic citation-handoff verification suite."""
from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
FIXTURES = ROOT / "tests" / "fixtures"


def run(command: list[str]) -> None:
    print("$", " ".join(command))
    result = subprocess.run(command, check=False)
    if result.returncode:
        raise SystemExit(result.returncode)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--docx", type=Path, help="optional real DOCX for read-only analysis")
    args = parser.parse_args()
    python = sys.executable
    run([python, str(SCRIPTS / "endnote_bridge.py"), "--self-test"])
    run([python, str(ROOT / "tests" / "test_bridge.py")])
    run([python, str(ROOT / "tests" / "test_handoff.py")])
    run([python, str(ROOT / "tests" / "test_evidence_html.py")])
    run([python, str(ROOT / "tests" / "test_word_endnote_analyze.py")])
    run([python, str(SCRIPTS / "word_endnote_analyze.py"), "--self-test"])
    run([python, str(SCRIPTS / "ris_lint.py"), str(FIXTURES / "sample.ris"), "--fail-on-warnings"])
    with tempfile.TemporaryDirectory(prefix="citation-handoff-verify-") as directory:
        handoff = Path(directory) / "citation-handoff.json"
        run([
            python, str(SCRIPTS / "build_citation_handoff.py"),
            "--ris", str(FIXTURES / "sample.ris"),
            "--assignments", str(FIXTURES / "assignments.json"),
            "--pmid-inspected", "--output", str(handoff),
        ])
        run([python, str(SCRIPTS / "validate_citation_handoff.py"), str(handoff), "--ris", str(FIXTURES / "sample.ris")])
        if args.docx:
            audit = Path(directory) / "document-audit.json"
            run([python, str(SCRIPTS / "word_endnote_analyze.py"), str(args.docx.expanduser().resolve()), "--output", str(audit)])
    print("citation handoff verification passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
