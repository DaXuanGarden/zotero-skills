#!/usr/bin/env python3
"""Lint a RIS handoff without modifying the input file."""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from endnote_bridge import clean_doi, clean_pmid, parse_ris, title_of, year_of, authors_of


def lint(path: Path, *, fail_on_warnings: bool = False) -> dict:
    errors: list[str] = []
    warnings: list[str] = []
    raw = path.read_text(encoding="utf-8", errors="replace")
    if not raw.strip():
        errors.append("RIS is empty")
    if "```" in raw or re.search(r"^#{1,6} ", raw, re.MULTILINE):
        errors.append("RIS contains Markdown prose")

    records = parse_ris(path)
    if not records:
        errors.append("RIS contains no records")

    seen_doi: dict[str, int] = {}
    seen_pmid: dict[str, int] = {}
    for index, record in enumerate(records, 1):
        if not title_of(record):
            errors.append(f"record {index}: missing TI")
        if not authors_of(record):
            errors.append(f"record {index}: missing AU")
        if not year_of(record):
            warnings.append(f"record {index}: missing or non-four-digit PY/Y1")

        doi = clean_doi(record.get("DO"))
        if record.get("DO") and not doi:
            errors.append(f"record {index}: invalid DOI")
        if doi:
            if doi in seen_doi:
                errors.append(f"duplicate DOI {doi} in records {seen_doi[doi]} and {index}")
            seen_doi[doi] = index

        pmid = clean_pmid(record.get("AN"))
        if record.get("AN") and not re.fullmatch(r"\d+", pmid):
            errors.append(f"record {index}: AN must be a numeric PMID when present")
        if pmid:
            if pmid in seen_pmid:
                errors.append(f"duplicate PMID {pmid} in records {seen_pmid[pmid]} and {index}")
            seen_pmid[pmid] = index

    if fail_on_warnings and warnings:
        errors.extend(f"warning treated as error: {item}" for item in warnings)
    return {
        "ok": not errors,
        "path": path.name,
        "records": len(records),
        "errors": errors,
        "warnings": warnings,
        "unique_doi": len(seen_doi),
        "unique_pmid": len(seen_pmid),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ris", type=Path)
    parser.add_argument("--fail-on-warnings", action="store_true")
    parser.add_argument("--json", action="store_true", help="print machine-readable JSON")
    args = parser.parse_args()
    result = lint(args.ris.expanduser().resolve(), fail_on_warnings=args.fail_on_warnings)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("PASS" if result["ok"] else "FAIL")
        print(f"- records: {result['records']}")
        for key in ("errors", "warnings"):
            for item in result[key]:
                print(f"- {key[:-1]}: {item}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
