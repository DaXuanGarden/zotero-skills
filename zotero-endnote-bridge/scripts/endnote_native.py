"""Import RIS through EndNote's native macOS scripting API on a staged library."""
from __future__ import annotations

from collections import defaultdict
from contextlib import closing
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import time
from typing import Any
import xml.etree.ElementTree as ET

from endnote_bridge import (
    authors_of, backup_library, clean_doi, clean_pmid, endnote_running,
    field_value, identity, norm, schema_check, text, title_of, write_library_groups,
)


def read_records(database: Path) -> list[sqlite3.Row]:
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        schema_check(connection)
        return connection.execute(
            "select id,title,author,year,accession_number,electronic_resource_number "
            "from refs where trash_state=0 order by id"
        ).fetchall()


def match_records(records: list[dict[str, Any]], rows: list[sqlite3.Row]) -> dict[int, int]:
    by_pmid = defaultdict(list)
    by_doi = defaultdict(list)
    by_title = defaultdict(list)
    for row in rows:
        pmid = clean_pmid(row["accession_number"])
        doi = clean_doi(row["electronic_resource_number"])
        first_author = str(row["author"] or "").split("\r", 1)[0].split(",", 1)[0]
        key = (norm(str(row["title"] or "").rstrip(".")), norm(first_author), text(row["year"]))
        if pmid:
            by_pmid[pmid].append(row)
        if doi:
            by_doi[doi].append(row)
        by_title[key].append(row)

    matched = {}
    for index, record in enumerate(records):
        pmid, doi, key = identity(record)
        candidates = {row["id"]: row for row in [*by_pmid[pmid], *by_doi[doi]]}
        if not candidates:
            candidates = {
                row["id"]: row for row in by_title[key]
                if not (pmid or doi) or not (row["accession_number"] or row["electronic_resource_number"])
            }
        if not candidates:
            continue
        if len(candidates) != 1:
            raise RuntimeError(f"Ambiguous EndNote match for {title_of(record)!r}: {sorted(candidates)}")
        record_id, row = next(iter(candidates.items()))
        resident_pmid = clean_pmid(row["accession_number"])
        resident_doi = clean_doi(row["electronic_resource_number"])
        if ((pmid and resident_pmid and resident_pmid != pmid)
                or (doi and resident_doi and resident_doi != doi)):
            raise RuntimeError(f"Conflicting identifiers for {title_of(record)!r}")
        matched[index] = record_id
    if len(set(matched.values())) != len(matched):
        raise RuntimeError("Multiple RIS entries matched the same EndNote record.")
    return matched


def render_rsxml(records: list[dict[str, Any]]) -> bytes:
    root = ET.Element("xml")
    container = ET.SubElement(root, "records")
    for record in records:
        node = ET.SubElement(container, "record")
        ET.SubElement(node, "ref-type", name="Journal Article").text = "17"
        authors = ET.SubElement(ET.SubElement(node, "contributors"), "authors")
        for author in authors_of(record):
            ET.SubElement(authors, "author").text = author
        titles = ET.SubElement(node, "titles")
        ET.SubElement(titles, "title").text = title_of(record)
        journal = field_value(record, "secondary_title")
        if journal:
            ET.SubElement(titles, "secondary-title").text = journal
            ET.SubElement(ET.SubElement(node, "periodical"), "full-title").text = journal
        ET.SubElement(ET.SubElement(node, "dates"), "year").text = field_value(record, "year")
        fields = {
            "volume": field_value(record, "volume"),
            "number": field_value(record, "number"),
            "pages": field_value(record, "pages"),
            "accession-num": clean_pmid(record.get("AN")),
            "electronic-resource-num": clean_doi(record.get("DO")),
            "language": text(record.get("LA")),
            "abstract": text(record.get("AB")),
            "research-notes": str(record.get("N1") or "").replace("\r", "\n"),
        }
        for tag, value in fields.items():
            if value:
                ET.SubElement(node, tag).text = value
        if record.get("KW"):
            keywords = ET.SubElement(node, "keywords")
            for keyword in record["KW"]:
                ET.SubElement(keywords, "keyword").text = text(keyword)
        if record.get("UR"):
            urls = ET.SubElement(ET.SubElement(node, "urls"), "related-urls")
            ET.SubElement(urls, "url").text = text(record["UR"])
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def run_native_import(staged: Path, incoming: list[dict[str, Any]], app: str) -> None:
    script_path = staged.parent / "import.applescript"
    compiled_path = script_path.with_suffix(".scpt")
    xml_path = staged.parent / "records.xml"
    xml_path.write_bytes(render_rsxml(incoming))
    application = '"' + app.replace("\\", "\\\\").replace('"', '\\"') + '"'
    script_path.write_text(f'''on run argv
    set libraryPath to item 1 of argv
    set libraryName to item 2 of argv
    set xmlText to read (POSIX file (item 3 of argv)) as «class utf8»
    tell application {application}
        open POSIX file libraryPath
        repeat 60 times
            if exists document libraryName then exit repeat
            delay 0.25
        end repeat
        set target to document libraryName
        import {{xmlText}} into target
        return count of (retrieve "all" records in target)
    end tell
end run
''', encoding="utf-8")
    subprocess.run(["osacompile", "-o", str(compiled_path), str(script_path)], check=True, timeout=20)
    if endnote_running():
        raise RuntimeError("EndNote opened while the import was being prepared. Close it and retry.")
    subprocess.run(["open", "-g", "-F", "-a", app, str(staged)], check=True, timeout=20)
    try:
        subprocess.run(
            ["osascript", str(compiled_path), str(staged), staged.name, str(xml_path)],
            check=True, timeout=60, stdout=subprocess.PIPE,
        )
    finally:
        if endnote_running():
            # Closing a single document via AppleScript can crash EndNote 2025.
            subprocess.run(
                ["osascript", "-e", f"tell application {application} to quit"],
                check=True, timeout=20,
            )
        deadline = time.monotonic() + 15
        while endnote_running() and time.monotonic() < deadline:
            time.sleep(0.25)
        if endnote_running():
            raise RuntimeError("EndNote did not exit after the background import.")


def signature(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def apply_native(library: Path, records: list[dict[str, Any]], output: Path, app: str) -> dict[str, Any]:
    if endnote_running():
        raise RuntimeError("Close EndNote before background import so the saved library can be staged.")
    data = library.with_suffix(".Data")
    cache = data / "sdb" / "sdb.eni"
    if not library.is_file() or not cache.is_file():
        raise FileNotFoundError("Select an initialized macOS EndNote .enl library with its saved .Data/sdb/sdb.eni.")
    baseline = {path: signature(path) for path in (library, cache)}
    before = read_records(cache)
    cached_records = {tuple(row) for row in before}
    if any(tuple(row) not in cached_records for row in read_records(library)):
        raise RuntimeError("The main library has active records that differ from the saved cache.")
    existing = match_records(records, before)
    incoming = [record for index, record in enumerate(records) if index not in existing]
    backup = backup_library(library)
    with tempfile.TemporaryDirectory(prefix="endnote-bridge-", dir=library.parent) as directory:
        workspace = Path(directory)
        staged = workspace / f"{workspace.name}.enl"
        shutil.copy2(library, staged)
        shutil.copytree(data, staged.with_suffix(".Data"))
        staged_cache = staged.with_suffix(".Data") / "sdb" / "sdb.eni"
        if incoming:
            run_native_import(staged, incoming, app)
        after = read_records(staged_cache)
        if not cached_records.issubset({tuple(row) for row in after}):
            raise RuntimeError("The staged import changed existing bibliographic records.")
        matched = match_records(records, after)
        if len(matched) != len(records) or len(after) != len(before) + len(incoming):
            raise RuntimeError("Native import did not produce the expected active records.")
        if any(matched[index] != record_id for index, record_id in existing.items()):
            raise RuntimeError("An existing record ID changed during the native import.")
        by_id = {row["id"]: row for row in after}
        for index in matched.keys() - existing.keys():
            pmid, doi, _ = identity(records[index])
            row = by_id[matched[index]]
            if ((pmid and clean_pmid(row["accession_number"]) != pmid)
                    or (doi and clean_doi(row["electronic_resource_number"]) != doi)):
                raise RuntimeError(f"Native import did not retain identifiers for {title_of(records[index])!r}.")

        with closing(sqlite3.connect(staged_cache)) as connection, connection:
            connection.row_factory = sqlite3.Row
            connection.execute("begin immediate")
            group_report = write_library_groups(connection, records, matched, int(time.time()))
        shutil.copy2(staged_cache, staged)
        if endnote_running() or any(signature(path) != old for path, old in baseline.items()):
            raise RuntimeError("The destination changed during the staged import. The published library was left in place.")
        staged_cache.replace(cache)
        try:
            staged.replace(library)
        except OSError:
            restored_cache = workspace / "restore.eni"
            shutil.copy2(backup / data.name / "sdb" / "sdb.eni", restored_cache)
            restored_cache.replace(cache)
            raise

    report = {
        "library": str(library), "backup": str(backup), "adapter": "native_applescript",
        "new_records": len(incoming), "matched_records": len(existing),
        "cache_synchronized": str(cache), **group_report,
    }
    (output / "apply-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return report
