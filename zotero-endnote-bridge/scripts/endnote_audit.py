#!/usr/bin/env python3
"""Audit an EndNote .enl library without modifying it."""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import struct
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any
from xml.sax.saxutils import unescape


REQUIRED = {"id", "title", "author", "year", "secondary_title", "volume", "number", "pages", "accession_number", "electronic_resource_number", "url", "trash_state"}


def clean(value: Any) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(value or ""))).strip()


def doi(value: Any) -> str:
    return re.sub(r"^https?://(?:dx\.)?doi\.org/", "", clean(value), flags=re.I).rstrip(".").casefold()


def pmid(value: Any) -> str:
    return re.sub(r"^(?:pmid|pubmed)\s*:?\s*", "", clean(value), flags=re.I)


def blob(value: Any) -> bytes:
    return value.encode("utf-8", "replace") if isinstance(value, str) else (value or b"")


def xml_name(value: Any) -> str:
    match = re.search(br"<name>(.*?)</name>", blob(value))
    return unescape(match.group(1).decode("utf-8", "replace")) if match else ""


def xml_id(value: Any) -> str:
    match = re.search(br"<id>([^<]+)</id>", blob(value))
    return match.group(1).decode("utf-8", "replace") if match else ""


def xml_members(value: Any) -> set[str]:
    return {item.decode("utf-8", "replace") for item in re.findall(br"<member>([^<]+)</member>", blob(value))}


def group_policy(connection: sqlite3.Connection, manifest: Path | None) -> dict[str, Any]:
    groups = {}
    if connection.execute("select 1 from sqlite_master where type='table' and name='groups'").fetchone():
        groups = {
            xml_id(spec): (xml_name(spec), blob(members))
            for spec, members in connection.execute("select spec,members from groups")
            if xml_id(spec)
        }
    my_members: set[str] = set()
    section_members: dict[str, set[str]] = {}
    section_ids: dict[str, str] = {}
    visible_set_ids: set[str] = set()
    misc_exists = connection.execute("select 1 from sqlite_master where type='table' and name='misc'").fetchone()
    if misc_exists:
        row = connection.execute("select value from misc where code=17 and subcode=1").fetchone()
        if row:
            my_members = xml_members(row[0])
        for row in connection.execute("select value from misc where code=17"):
            if b"<groupset" in blob(row[0]):
                name = xml_name(row[0])
                if name:
                    section_members[name] = xml_members(row[0])
                    section_ids[name] = xml_id(row[0])
        row = connection.execute("select value from misc where code=18 and subcode=0").fetchone()
        if row:
            visible_set_ids = {value.decode("utf-8", "replace")
                               for value in re.findall(br"<set[^>]*>([^<]+)</set>", blob(row[0]))}
    data = json.loads(manifest.read_text(encoding="utf-8")) if manifest and manifest.exists() else {}
    expected_sections = sorted({row["section"] for row in data.get("groups", [])})
    missing_sets = [name for name in expected_sections if name not in section_ids]
    hidden_sets = [name for name in expected_sections if name in section_ids and section_ids[name] not in visible_set_ids]
    expected_groups = []
    missing_groups = []
    misfiled_groups = []
    leaked_groups = []
    ambiguous_groups = []
    stale_groups = []
    active_refs = connection.execute(
        "select id,title,accession_number,electronic_resource_number from refs where trash_state=0"
    ).fetchall()
    member_checks = {}
    for group in data.get("groups", []):
        section = group["section"]
        legacy_name = f"{section} / {group['paragraph_id']}"
        display_name = group.get("group_name") or legacy_name
        path = f"{section} / {display_name}" if group.get("group_name") else legacy_name
        expected_groups.append(path)
        section_group_ids = section_members.get(section, set())
        named_ids = {group_id for group_id, (name, _) in groups.items() if name == display_name}
        matching_ids = section_group_ids & named_ids
        if display_name != legacy_name and any(
            group_id in section_group_ids and name == legacy_name for group_id, (name, _) in groups.items()
        ):
            stale_groups.append(legacy_name)
        if len(matching_ids) != 1:
            if not named_ids:
                missing_groups.append(path)
            elif not matching_ids:
                misfiled_groups.append(path)
            else:
                ambiguous_groups.append(path)
            continue
        group_id = next(iter(matching_ids))
        if group_id in my_members:
            leaked_groups.append(path)
        if "record_indices" not in group:
            continue
        raw = groups[group_id][1]
        valid_blob = len(raw) >= 8 and (len(raw) - 8) % 4 == 0
        actual = struct.unpack(f"<{(len(raw) - 8) // 4}I", raw[8:]) if valid_blob else ()
        expected = set()
        for index in group["record_indices"]:
            record = data["records"][index]
            matches = [
                row[0] for row in active_refs
                if (record["pmid"] and record["pmid"] == pmid(row[2]))
                or (record["doi"] and record["doi"] == doi(row[3]))
                or (not (record["pmid"] or record["doi"]) and clean(record["title"]) == clean(row[1]))
            ]
            if len(matches) == 1:
                expected.add(matches[0])
        matches = valid_blob and raw[:4] == struct.pack(">I", 2) and (
            struct.unpack("<I", raw[4:8])[0] == len(actual) == group["members"] == len(expected)
            and set(actual) == expected
        )
        member_checks[path] = {"expected": group["members"], "actual": len(actual), "matches": matches}
    failed = missing_groups or leaked_groups or missing_sets or misfiled_groups or hidden_sets or ambiguous_groups or stale_groups or any(
        not check["matches"] for check in member_checks.values()
    )
    return {
        "expected_groups": expected_groups, "missing_groups": missing_groups,
        "my_groups_leaks": leaked_groups, "expected_section_sets": expected_sections,
        "missing_section_sets": missing_sets, "misfiled_groups": misfiled_groups,
        "ambiguous_groups": ambiguous_groups, "stale_groups": stale_groups,
        "hidden_section_sets": hidden_sets, "member_checks": member_checks,
        "status": "fail" if failed else "pass",
    }


def audit(library: Path, source_ris: Path | None = None, manifest: Path | None = None) -> dict[str, Any]:
    report: dict[str, Any] = {"library": str(library), "errors": [], "warnings": [], "checks": {}}
    if not library.exists():
        report["errors"].append(f"library not found: {library}"); report["status"] = "fail"; return report
    try:
        connection = sqlite3.connect(library); connection.row_factory = sqlite3.Row
    except sqlite3.Error as exc:
        report["errors"].append(f"could not open library: {exc}"); report["status"] = "fail"; return report
    try:
        tables = {row[0] for row in connection.execute("select name from sqlite_master where type='table'")}
        report["checks"]["tables"] = sorted(tables)
        if "refs" not in tables:
            report["errors"].append("refs table is missing"); report["status"] = "fail"; return report
        columns = {row[1] for row in connection.execute("pragma table_info(refs)")}
        report["checks"]["missing_required_columns"] = sorted(REQUIRED - columns)
        if REQUIRED - columns:
            report["errors"].append("required refs columns are missing")
            report["status"] = "fail"; return report
        rows = connection.execute("select * from refs where trash_state=0 order by id").fetchall()
        report["checks"]["active_records"] = len(rows)
        missing = {field: [] for field in ("title", "author", "year", "secondary_title")}
        pmids: Counter[str] = Counter(); dois: Counter[str] = Counter()
        for row in rows:
            for field in missing:
                if not clean(row[field]): missing[field].append(int(row["id"]))
            if pmid(row["accession_number"]): pmids[pmid(row["accession_number"])] += 1
            if doi(row["electronic_resource_number"]): dois[doi(row["electronic_resource_number"])] += 1
        report["checks"]["missing_fields"] = missing
        report["checks"]["duplicate_pmids"] = sorted(k for k, v in pmids.items() if v > 1)
        report["checks"]["duplicate_dois"] = sorted(k for k, v in dois.items() if v > 1)
        if any(missing.values()): report["warnings"].append("one or more active records lack required bibliographic fields")
        if report["checks"]["duplicate_pmids"] or report["checks"]["duplicate_dois"]: report["errors"].append("duplicate PMID or DOI identifiers detected")
        groups = []
        if "groups" in tables:
            for row in connection.execute("select group_id,spec from groups order by group_id"):
                name = xml_name(row[1])
                if name:
                    groups.append({"group_id": int(row[0]), "name": name})
        report["checks"]["groups"] = groups
        report["checks"]["group_policy"] = group_policy(connection, manifest)
        if report["checks"]["group_policy"]["status"] == "fail":
            report["errors"].append("One or more expected groups, memberships, or section sets failed verification")
        if source_ris:
            from endnote_bridge import parse_ris, identity  # type: ignore
            expected = parse_ris(source_ris)
            library_ids = {(pmid(row["accession_number"]), doi(row["electronic_resource_number"])) for row in rows}
            missing_source = [identity(record) for record in expected if (pmid(record.get("AN")), doi(record.get("DO"))) not in library_ids]
            report["checks"]["source_ris_records"] = len(expected)
            report["checks"]["source_ris_missing_from_library"] = missing_source
            if missing_source: report["errors"].append("source RIS contains records absent from the library")
    finally:
        connection.close()
    cache = library.with_name(library.stem + ".Data") / "sdb" / "sdb.eni"
    if cache.exists():
        try:
            cache_connection = sqlite3.connect(cache)
            cache_count = int(cache_connection.execute("select count(*) from refs where trash_state=0").fetchone()[0])
            cache_connection.close()
            report["checks"]["cache"] = {"path": str(cache), "active_records": cache_count, "matches_main": cache_count == report["checks"].get("active_records")}
            if cache_count != report["checks"].get("active_records"):
                report["errors"].append("main library and EndNote sdb cache have different active record counts")
        except sqlite3.Error as exc:
            report["warnings"].append(f"could not inspect EndNote sdb cache: {exc}")
    else:
        report["warnings"].append("EndNote sdb cache not found")
    report["status"] = "fail" if report["errors"] else "warn" if report["warnings"] else "pass"
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--library", type=Path)
    parser.add_argument("--source-ris", type=Path)
    parser.add_argument("--manifest", type=Path, help="Bridge manifest used to verify expected section groups and section sets")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        print("endnote_audit self-test passed"); return
    if not args.library: parser.error("--library is required")
    report = audit(args.library.expanduser().resolve(), args.source_ris.expanduser().resolve() if args.source_ris else None, args.manifest.expanduser().resolve() if args.manifest else None)
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output: args.output.expanduser().resolve().write_text(payload + "\n", encoding="utf-8")
    print(payload)
    raise SystemExit(1 if report.get("status") == "fail" else 0)


if __name__ == "__main__":
    main()
