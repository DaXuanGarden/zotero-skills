#!/usr/bin/env python3
"""Build citation-handoff.v1 from canonical RIS and optional assignments."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from endnote_bridge import (
    canonical_records,
    clean_doi,
    clean_pmid,
    enrich_assignments,
    first_author,
    load_assignments,
    reference_matches,
    title_of,
    year_of,
)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fallback_id(record: dict[str, Any]) -> str:
    value = "|".join((title_of(record), first_author(record), year_of(record))).casefold()
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]
    return f"fallback:{digest}"


def record_id(record: dict[str, Any]) -> str:
    doi = clean_doi(record.get("DO"))
    if doi:
        return f"doi:{doi}"
    pmid = clean_pmid(record.get("AN"))
    if pmid:
        return f"pmid:{pmid}"
    return fallback_id(record)


def zotero_key(record: dict[str, Any]) -> str | None:
    match = re.search(r"(?:Zotero key|zotero_key)\s*:\s*([A-Za-z0-9]+)", str(record.get("N1") or ""), re.I)
    return match.group(1) if match else None


def pmid_status(record: dict[str, Any], inspected: bool) -> tuple[str, str | None]:
    pmid = clean_pmid(record.get("AN"))
    if pmid and inspected and pmid.isdigit():
        return "resolved", None
    if pmid and not inspected:
        return "unresolved", "PMID present but metadata inspection was not asserted"
    if not pmid and inspected and (clean_doi(record.get("DO")) or title_of(record)):
        return "missing_not_indexed", "no PMID supplied by inspected source"
    return "unresolved", "no inspected PMID or fallback provenance"


def build(ris_path: Path, assignments_path: Path | None, *, pmid_inspected: bool, output: Path, platform: str) -> dict[str, Any]:
    records, duplicates = canonical_records([ris_path])
    assignments = load_assignments(assignments_path) if assignments_path else []
    records, assignment_warnings = enrich_assignments(records, assignments)
    id_by_index = {index: record_id(record) for index, record in enumerate(records)}
    warnings: list[dict[str, Any]] = list(assignment_warnings)
    out_records: list[dict[str, Any]] = []
    for index, record in enumerate(records):
        status, reason = pmid_status(record, pmid_inspected)
        memberships = record.get("_assignments", [])
        provenance = {
            "metadata_source": "RIS input; inspected PMID metadata" if pmid_inspected else "RIS input",
            "inspection_route": "declared_by_cli" if pmid_inspected else "not_asserted",
            "source_layer": "evidence review handoff" if pmid_inspected else "unknown",
        }
        item = {
            "record_id": id_by_index[index],
            "identifiers": {
                "doi": clean_doi(record.get("DO")) or None,
                "pmid": clean_pmid(record.get("AN")) or None,
                "zotero_key": zotero_key(record),
            },
            "pmid_status": status,
            "pmid_status_reason": reason,
            "provenance": provenance,
            "bibliography": {
                "first_author": first_author(record),
                "year": year_of(record),
                "title": title_of(record),
                "journal": str(record.get("JO") or record.get("J2") or "").strip(),
            },
            "claim_ids": sorted({str(claim) for item in memberships for claim in item.get("claim_ids", [])}),
            "paragraph_ids": sorted({str(item.get("paragraph_id")) for item in memberships if item.get("paragraph_id")}),
            "evidence_role": memberships[0].get("role", "evidence") if memberships else "unassigned",
            "priority": min((item.get("priority", "P3") for item in memberships), default="P3"),
            "support_verdict": memberships[0].get("support_verdict", "not_provided") if memberships else "not_provided",
            "ris_action": "Verify" if status in {"unresolved", "conflict"} else "Include",
            "endnote_record_number": None,
        }
        out_records.append(item)

    out_id = {item["record_id"]: item for item in out_records}
    placements: list[dict[str, Any]] = []
    for row in assignments:
        refs = row.get("references", [])
        matched_ids: list[str] = []
        for ref in refs:
            matches = [index for index, record in enumerate(records) if reference_matches(record, ref)]
            if len(matches) == 1:
                matched_ids.append(id_by_index[matches[0]])
        if matched_ids:
            placements.append({
                "sentence_id": str(row.get("sentence_id") or next((ref.get("sentence_id") for ref in refs if ref.get("sentence_id")), row.get("paragraph_id") or "")),
                "paragraph_id": str(row.get("paragraph_id") or ""),
                "claim_ids": sorted({str(claim) for ref in refs for claim in ref.get("claim_ids", [])}),
                "anchor_text": str(row.get("anchor_text") or row.get("insertion_anchor") or next((ref.get("anchor_text") or ref.get("insertion_anchor") for ref in refs if ref.get("anchor_text") or ref.get("insertion_anchor")), "")),
                "record_ids": list(dict.fromkeys(matched_ids)),
                "copy_ready_citation": str(row.get("copy_ready_citation") or next((ref.get("copy_ready_citation") for ref in refs if ref.get("copy_ready_citation")), "")),
            })

    blocking = [warning for warning in warnings if warning.get("type") in {"unresolved_assignment", "ambiguous_assignment", "unassigned_record"}]
    unresolved_records = [item for item in out_records if item["pmid_status"] in {"unresolved", "conflict"}]
    status = "ready" if not blocking and not unresolved_records and not duplicates else "caution"
    if blocking:
        status = "blocked"
    data = {
        "schema_version": "citation-handoff.v1",
        "package_id": output.stem,
        "created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "manuscript_sha256": None,
        "source_ris_sha256": sha256(ris_path),
        "citation_style": "numbered_vancouver",
        "platform": platform,
        "sources": [{"name": ris_path.name, "sha256": sha256(ris_path)}],
        "assignments": assignments_path.name if assignments_path else None,
        "records": out_records,
        "placements": placements,
        "duplicates_collapsed": duplicates,
        "warnings": warnings,
        "status": status,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return data


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ris", required=True, type=Path)
    parser.add_argument("--assignments", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--pmid-inspected", action="store_true", help="assert that PMID metadata was inspected by the evidence workflow")
    parser.add_argument("--platform", choices=("ris_only", "macos_endnote", "windows_endnote"), default="ris_only")
    args = parser.parse_args()
    data = build(args.ris.expanduser().resolve(), args.assignments.expanduser().resolve() if args.assignments else None, pmid_inspected=args.pmid_inspected, output=args.output.expanduser().resolve(), platform=args.platform)
    print(json.dumps({"ok": True, "output": str(args.output), "status": data["status"], "records": len(data["records"]), "placements": len(data["placements"])}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
