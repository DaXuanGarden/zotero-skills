#!/usr/bin/env python3
"""Validate citation-handoff.v1 and, optionally, its source RIS."""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from endnote_bridge import clean_doi, clean_pmid
from ris_lint import lint as lint_ris


SCHEMA = "citation-handoff.v1"
PMID_STATES = {"resolved", "missing_not_indexed", "unresolved", "conflict"}
RIS_ACTIONS = {"Include", "Optional", "Exclude", "Verify"}
ABSOLUTE = re.compile(r"^(?:[A-Za-z]:[\\/]|/|~[/\\])")


def validate(path: Path, ris: Path | None = None) -> dict:
    errors: list[str] = []
    warnings: list[str] = []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return {"ok": False, "path": path.name, "errors": [f"invalid JSON: {exc}"], "warnings": []}

    if data.get("schema_version") != SCHEMA:
        errors.append(f"schema_version must be {SCHEMA}")
    for key in ("package_id", "records", "placements", "status"):
        if key not in data:
            errors.append(f"missing top-level field: {key}")
    if not isinstance(data.get("records"), list):
        errors.append("records must be a list")
        records = []
    else:
        records = data["records"]
    if not isinstance(data.get("placements"), list):
        errors.append("placements must be a list")
        placements = []
    else:
        placements = data["placements"]

    ids: dict[str, dict] = {}
    for index, record in enumerate(records, 1):
        prefix = f"record {index}"
        if not isinstance(record, dict):
            errors.append(f"{prefix}: must be an object")
            continue
        record_id = str(record.get("record_id") or "")
        if not record_id:
            errors.append(f"{prefix}: missing record_id")
        elif record_id in ids:
            errors.append(f"{prefix}: duplicate record_id {record_id}")
        else:
            ids[record_id] = record
        if re.fullmatch(r"\d+", record_id):
            errors.append(f"{prefix}: Record Number cannot be record_id")
        identifiers = record.get("identifiers")
        if not isinstance(identifiers, dict):
            errors.append(f"{prefix}: identifiers must be an object")
            identifiers = {}
        doi = clean_doi(identifiers.get("doi"))
        pmid = clean_pmid(identifiers.get("pmid"))
        status = record.get("pmid_status")
        if status not in PMID_STATES:
            errors.append(f"{prefix}: invalid pmid_status {status!r}")
        if status == "resolved" and not re.fullmatch(r"\d+", pmid):
            errors.append(f"{prefix}: resolved PMID must be numeric")
        if status != "resolved" and pmid:
            warnings.append(f"{prefix}: PMID present with status {status}")
        if status == "missing_not_indexed" and not (doi or identifiers.get("zotero_key") or record.get("bibliography")):
            errors.append(f"{prefix}: missing_not_indexed needs a fallback identity")
        action = record.get("ris_action")
        if action not in RIS_ACTIONS:
            errors.append(f"{prefix}: invalid ris_action {action!r}")
        if action == "Include" and status in {"unresolved", "conflict"}:
            errors.append(f"{prefix}: unresolved/conflict record cannot be Include")
        if "endnote_record_number" in record and record["endnote_record_number"] is not None and not isinstance(record["endnote_record_number"], int):
            errors.append(f"{prefix}: endnote_record_number must be integer or null")

    for index, placement in enumerate(placements, 1):
        prefix = f"placement {index}"
        if not isinstance(placement, dict):
            errors.append(f"{prefix}: must be an object")
            continue
        for key in ("sentence_id", "paragraph_id", "record_ids"):
            if key not in placement:
                errors.append(f"{prefix}: missing {key}")
        for record_id in placement.get("record_ids", []) or []:
            if record_id not in ids:
                errors.append(f"{prefix}: unknown record_id {record_id}")

    for source in data.get("sources", []) or []:
        if isinstance(source, dict) and ABSOLUTE.match(str(source.get("name") or "")):
            errors.append("sources must not contain absolute local paths")
    if ABSOLUTE.match(str(data.get("assignments") or "")):
        errors.append("assignments must not contain an absolute local path")

    ris_result = None
    if ris:
        ris_result = lint_ris(ris)
        errors.extend(f"RIS: {item}" for item in ris_result["errors"])
        warnings.extend(f"RIS: {item}" for item in ris_result["warnings"])
        ris_pmids = set()
        ris_text = ris.read_text(encoding="utf-8", errors="replace")
        for line in ris_text.splitlines():
            if line.startswith("AN  - "):
                value = clean_pmid(line[6:])
                if value:
                    ris_pmids.add(value)
        for record in records:
            status = record.get("pmid_status")
            pmid = clean_pmid((record.get("identifiers") or {}).get("pmid"))
            if status == "resolved" and pmid and pmid not in ris_pmids:
                errors.append(f"RIS: resolved PMID {pmid} is absent from source RIS")

    if data.get("status") == "ready" and (errors or warnings):
        warnings.append("status=ready is inconsistent with validation findings")
    return {
        "ok": not errors,
        "path": path.name,
        "records": len(records),
        "placements": len(placements),
        "errors": errors,
        "warnings": warnings,
        "ris": ris_result,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("handoff", type=Path)
    parser.add_argument("--ris", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    result = validate(args.handoff.expanduser().resolve(), args.ris.expanduser().resolve() if args.ris else None)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("PASS" if result["ok"] else "FAIL")
        print(f"- records: {result['records']}; placements: {result['placements']}")
        for key in ("errors", "warnings"):
            for item in result[key]:
                print(f"- {key[:-1]}: {item}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
