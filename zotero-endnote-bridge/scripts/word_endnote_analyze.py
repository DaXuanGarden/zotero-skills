#!/usr/bin/env python3
"""Read-only analysis of Word/EndNote citation fields.

The analyzer deliberately never writes to the input DOCX.  It reads the
WordprocessingML parts inside the ZIP package and reports citation modes,
embedded EndNote metadata, field balance, visible-text hashes, and (optionally)
identifier matches against a JSON handoff package.

Examples
--------
    python3 word_endnote_analyze.py manuscript.docx
    python3 word_endnote_analyze.py manuscript.docx --output audit.json
    python3 word_endnote_analyze.py manuscript.docx --handoff citation-handoff.json
    python3 word_endnote_analyze.py --self-test
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import sys
import tempfile
import unicodedata
import zipfile
from pathlib import Path
from typing import Any, Iterable
from xml.etree import ElementTree as ET


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def attr_local(element: ET.Element, name: str) -> str:
    for key, value in element.attrib.items():
        if local_name(key) == name:
            return value
    return ""


def element_text(element: ET.Element | None) -> str:
    if element is None:
        return ""
    return "".join(element.itertext()).strip()


def normalise_space(value: Any) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(value or ""))).strip()


def normalise_pmid(value: Any) -> str:
    value = normalise_space(value)
    value = re.sub(r"^(?:pmid|pubmed)\s*:?\s*", "", value, flags=re.I)
    return value if value.isdigit() else ""


def normalise_doi(value: Any) -> str:
    value = normalise_space(value).strip().rstrip(".;,)")
    value = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", value, flags=re.I)
    value = re.sub(r"^doi\s*:\s*", "", value, flags=re.I)
    return value.casefold()


def normalise_key(value: Any) -> str:
    value = unicodedata.normalize("NFKC", str(value or "")).casefold()
    # ``str.isalnum`` keeps Chinese and other non-Latin titles usable for the
    # conservative title/author/year fallback matcher.
    return "".join(character for character in value if character.isalnum())


def author_fallback_key(value: Any) -> str:
    """Normalize an author to a conservative surname key for fallback matching."""
    text = normalise_space(value)
    if "," in text:
        text = text.split(",", 1)[0]
    return normalise_key(text)


def story_part(name: str) -> bool:
    """Return whether a ZIP member is a Word story that can contain text."""
    if name == "word/document.xml":
        return True
    return bool(re.match(r"^word/(?:header|footer|footnotes|endnotes|comments|glossary)/[^/]+\.xml$", name, re.I))


def visible_text(root: ET.Element) -> str:
    """Collect visible Word text, including tabs, breaks, and paragraph ends."""
    pieces: list[str] = []

    def walk(element: ET.Element) -> None:
        name = local_name(element.tag)
        if name == "t":
            pieces.append(element.text or "")
            return
        if name == "tab":
            pieces.append("\t")
            return
        if name in {"br", "cr"}:
            pieces.append("\n")
            return
        for child in element:
            walk(child)
        if name == "p":
            pieces.append("\n")

    walk(root)
    return "".join(pieces)


def iter_field_events(root: ET.Element) -> Iterable[tuple[str, str]]:
    for element in root.iter():
        name = local_name(element.tag)
        if name == "fldChar":
            yield "fldChar", attr_local(element, "fldCharType").casefold()
        elif name == "instrText":
            yield "instrText", element_text(element)
        elif name == "fldData":
            yield "fldData", element_text(element)


def field_balance(events: Iterable[tuple[str, str]]) -> dict[str, Any]:
    begins = separates = ends = 0
    underflow_end = 0
    separate_without_open = 0
    open_fields = 0
    instructions: list[str] = []
    for kind, value in events:
        if kind == "instrText":
            text = normalise_space(value)
            if text:
                instructions.append(text)
            continue
        if kind == "fldData":
            continue
        if value == "begin":
            begins += 1
            open_fields += 1
        elif value == "separate":
            separates += 1
            if open_fields == 0:
                separate_without_open += 1
        elif value == "end":
            ends += 1
            if open_fields == 0:
                underflow_end += 1
            else:
                open_fields -= 1
    return {
        "begin": begins,
        "separate": separates,
        "end": ends,
        "open_fields": open_fields,
        "underflow_end": underflow_end,
        "separate_without_open": separate_without_open,
        "balanced": not (open_fields or underflow_end or separate_without_open) and begins == ends,
        "instruction_count": len(instructions),
        "endnote_instruction_count": sum(1 for x in instructions if re.search(r"\bADDIN\s+EN\.", x, re.I)),
    }


def endnote_instruction(text: str) -> bool:
    return bool(re.search(r"\bADDIN\s+EN\.(?:CITE(?:\.DATA)?|REFLIST)\b", text, re.I))


def decode_fld_data(value: str) -> str:
    compact = re.sub(r"\s+", "", value or "")
    if not compact:
        return ""
    try:
        raw = base64.b64decode(compact, validate=False)
        return raw.decode("utf-8", "replace").replace("\x00", "")
    except (ValueError, TypeError):
        return ""


def parse_endnote_payload(payload: str, source: str, payload_index: int) -> list[dict[str, Any]]:
    """Parse one <EndNote> payload into citation occurrences."""
    payload = payload.replace("\x00", "").strip()
    match = re.search(r"<EndNote\b.*?</EndNote>", payload, flags=re.I | re.S)
    if not match:
        return []
    try:
        root = ET.fromstring(match.group(0))
    except ET.ParseError:
        return []
    output: list[dict[str, Any]] = []
    cites = root.findall(".//Cite")
    for cite_index, cite in enumerate(cites, 1):
        records = cite.findall("./record")
        if not records:
            records = [cite]
        for record_index, record in enumerate(records, 1):
            def child_text(path: str) -> str:
                return element_text(record.find(path))

            rec_num = element_text(cite.find("./RecNum")) or child_text("./rec-number")
            top_author = element_text(cite.find("./Author"))
            year = element_text(cite.find("./Year")) or child_text("./dates/year")
            authors = [element_text(node) for node in record.findall(".//contributors/authors/author") if element_text(node)]
            title = child_text("./titles/title")
            if not title:
                title = child_text("./title")
            pmid = normalise_pmid(child_text("./accession-num"))
            doi = normalise_doi(child_text("./electronic-resource-num"))
            output.append({
                "cite_index": cite_index,
                "record_index": record_index,
                "rec_num": rec_num,
                "author": top_author or (authors[0] if authors else ""),
                "authors": authors,
                "year": year,
                "title": title,
                "pmid": pmid or None,
                "doi": doi or None,
                "source": source,
                "payload_index": payload_index,
            })
    return output


def extract_endnote_citations(
    inline_payloads: list[str], encoded_payloads: list[str]
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Use inline EN.CITE payloads as occurrences; use fldData only as fallback.

    EndNote stores a second, base64-encoded EN.CITE.DATA field alongside many
    inline EN.CITE fields. Counting both would turn one citation into two. The
    inline list preserves repeated citations in the manuscript (for example a
    record cited three times), while encoded payloads are used only if no inline
    citation payload is available.
    """
    payloads = inline_payloads if inline_payloads else encoded_payloads
    source = "instrText" if inline_payloads else "fldData"
    rows: list[dict[str, Any]] = []
    for index, payload in enumerate(payloads, 1):
        rows.extend(parse_endnote_payload(payload, source, index))
    return rows, {"inline_payloads": len(inline_payloads), "encoded_payloads": len(encoded_payloads), "used_source": source if payloads else "none"}


def citation_mode(visible: str, has_endnote: bool) -> dict[str, Any]:
    pmid_matches = re.findall(
        r"(?:\(|\[)\s*PMIDs?\s*[:：]\s*([0-9][0-9\s,;]*)\s*(?:\)|\])",
        visible,
        flags=re.I,
    )
    numbered = re.findall(r"(?<!\w)\[\s*\d+(?:\s*[,;–-]\s*\d+)*\s*\]", visible)
    # Require citation punctuation or an explicit "et al." marker.  A bare
    # capitalised token followed by a year would misclassify ordinary prose
    # such as "PRISMA 2020" as an author-year citation.
    author_year = re.findall(
        r"\b[A-Z][A-Za-z'’\-]{2,}(?:\s+et\s+al\.\s*(?:,\s*)?(?:19|20)\d{2}\b|\s*(?:,|\()\s*(?:19|20)\d{2}[a-z]?\s*\)?)",
        visible,
    )
    modes: list[str] = []
    if has_endnote:
        modes.append("existing_endnote_fields")
    if pmid_matches:
        modes.append("pmid_markers")
    if numbered or author_year:
        modes.append("plain_citations")
    if not modes:
        modes = ["none_detected"]
    return {
        "detected_modes": modes,
        "primary_mode": next((x for x in ("existing_endnote_fields", "pmid_markers", "plain_citations") if x in modes), "none_detected"),
        "pmid_marker_count": len(pmid_matches),
        "pmid_marker_values": pmid_matches[:50],
        "plain_citation_count": len(numbered) + len(author_year),
        "plain_citation_examples": (numbered + author_year)[:50],
    }


def iter_handoff_records(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, dict):
        records = payload.get("records", payload.get("canonical_records", []))
    else:
        records = payload
    if isinstance(records, dict):
        result: list[dict[str, Any]] = []
        for key, value in records.items():
            row = dict(value) if isinstance(value, dict) else {"value": value}
            row.setdefault("record_id", key)
            result.append(row)
        return result
    return [dict(row) for row in records if isinstance(row, dict)] if isinstance(records, list) else []


def record_identifier(record: dict[str, Any], name: str) -> str:
    value = record.get(name)
    if value in (None, "") and isinstance(record.get("identifiers"), dict):
        value = record["identifiers"].get(name)
    if value in (None, "") and isinstance(record.get("canonical_id"), dict):
        value = record["canonical_id"].get(name)
    if value in (None, "") and isinstance(record.get("canonical_id"), str):
        canonical = record["canonical_id"]
        prefix = f"{name}:"
        if canonical.casefold().startswith(prefix):
            value = canonical[len(prefix):]
    if value in (None, "") and isinstance(record.get("canonical_identifier"), dict):
        value = record["canonical_identifier"].get(name)
    if value in (None, "") and isinstance(record.get("record_id"), str):
        canonical = record["record_id"]
        prefix = f"{name}:"
        if canonical.casefold().startswith(prefix):
            value = canonical[len(prefix):]
    return normalise_pmid(value) if name == "pmid" else normalise_doi(value)


def record_bibliography_value(record: dict[str, Any], name: str) -> Any:
    """Read a bibliographic field from flat or citation-handoff records."""
    value = record.get(name)
    if value in (None, "") and isinstance(record.get("bibliography"), dict):
        value = record["bibliography"].get(name)
    return value


def match_handoff(rows: list[dict[str, Any]], handoff_path: Path) -> dict[str, Any]:
    payload = json.loads(handoff_path.read_text(encoding="utf-8"))
    records = iter_handoff_records(payload)
    by_pmid: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    by_doi: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    by_fallback: dict[tuple[str, str, str], list[tuple[int, dict[str, Any]]]] = {}
    for index, record in enumerate(records):
        pmid = record_identifier(record, "pmid")
        doi = record_identifier(record, "doi")
        title = normalise_key(record_bibliography_value(record, "title"))
        author = author_fallback_key(record_bibliography_value(record, "first_author") or record_bibliography_value(record, "author"))
        year_match = re.search(r"(?:19|20)\d{2}", str(record_bibliography_value(record, "year") or ""))
        year = year_match.group(0) if year_match else ""
        if pmid:
            by_pmid.setdefault(pmid, []).append((index, record))
        if doi:
            by_doi.setdefault(doi, []).append((index, record))
        if title:
            by_fallback.setdefault((title, author, year), []).append((index, record))

    matches: list[dict[str, Any]] = []
    counts = {"matched_pmid": 0, "matched_doi": 0, "matched_fallback": 0, "unmatched": 0, "ambiguous": 0}
    for row_index, row in enumerate(rows, 1):
        pmid = normalise_pmid(row.get("pmid"))
        doi = normalise_doi(row.get("doi"))
        title = normalise_key(row.get("title"))
        author = author_fallback_key(row.get("author"))
        year_match = re.search(r"(?:19|20)\d{2}", str(row.get("year") or ""))
        year = year_match.group(0) if year_match else ""
        candidates: list[tuple[int, dict[str, Any]]] = []
        method = "unmatched"
        if pmid:
            candidates = by_pmid.get(pmid, [])
            method = "pmid"
        if not candidates and doi:
            candidates = by_doi.get(doi, [])
            method = "doi"
        if not candidates and title:
            candidates = by_fallback.get((title, author, year), [])
            method = "fallback"
        if len(candidates) == 1:
            status = {"pmid": "matched_pmid", "doi": "matched_doi", "fallback": "matched_fallback"}[method]
            counts[status] += 1
        elif len(candidates) > 1:
            status = "ambiguous"
            counts[status] += 1
        else:
            status = "unmatched"
            counts[status] += 1
        matches.append({
            "citation_index": row_index,
            "rec_num": row.get("rec_num"),
            "pmid": row.get("pmid"),
            "doi": row.get("doi"),
            "status": status,
            "matched_record_indices": [index for index, _ in candidates],
            "matched_record_ids": [record.get("record_id") or record.get("canonical_id") for _, record in candidates],
        })
    return {
        "path": handoff_path.name,
        "record_count": len(records),
        "summary": counts,
        "rows": matches,
    }


def analyse_docx(path: Path, handoff: Path | None = None) -> dict[str, Any]:
    path = path.expanduser().resolve()
    if not path.exists():
        raise FileNotFoundError(path)
    source_bytes = path.read_bytes()
    source_hash = hashlib.sha256(source_bytes).hexdigest()
    visible_by_part: dict[str, str] = {}
    all_events: list[tuple[str, str]] = []
    inline_payloads: list[str] = []
    encoded_payloads: list[str] = []
    endnote_field_found = False

    with zipfile.ZipFile(path, "r") as package:
        names = [name for name in package.namelist() if story_part(name)]
        if "word/document.xml" not in names:
            raise ValueError("DOCX does not contain word/document.xml")
        for name in sorted(names):
            try:
                root = ET.fromstring(package.read(name))
            except ET.ParseError as exc:
                raise ValueError(f"invalid Word XML in {name}: {exc}") from exc
            visible_by_part[name] = visible_text(root)
            events = list(iter_field_events(root))
            all_events.extend(events)
            for kind, value in events:
                if kind == "instrText":
                    if endnote_instruction(value):
                        endnote_field_found = True
                    # The space after EN.CITE intentionally excludes EN.CITE.DATA.
                    for match in re.finditer(r"ADDIN\s+EN\.CITE\s+(<EndNote\b.*?</EndNote>)", value, flags=re.I | re.S):
                        inline_payloads.append(match.group(1))
                elif kind == "fldData":
                    decoded = decode_fld_data(value)
                    if "<EndNote" in decoded or "<endnote" in decoded:
                        encoded_payloads.append(decoded)
            if any(endnote_instruction(value) for kind, value in events if kind == "instrText"):
                endnote_field_found = True

    citations, payload_stats = extract_endnote_citations(inline_payloads, encoded_payloads)
    visible = "\n".join(visible_by_part[name] for name in sorted(visible_by_part))
    modes = citation_mode(visible, endnote_field_found or bool(citations))
    balance = field_balance(all_events)
    result: dict[str, Any] = {
        "schema_version": "1.0",
        "source": path.name,
        "source_sha256": source_hash,
        "source_size_bytes": len(source_bytes),
        "story_parts": sorted(visible_by_part),
        "citation_mode": modes,
        "field_balance": balance,
        "visible_text_sha256": hashlib.sha256(visible.encode("utf-8")).hexdigest(),
        "visible_text_char_count": len(visible),
        "endnote_payloads": payload_stats,
        "citation_blocks": citations,
        "citation_block_count": len(citations),
        "mode_flags": {
            "existing_endnote_fields": "existing_endnote_fields" in modes["detected_modes"],
            "pmid_markers": "pmid_markers" in modes["detected_modes"],
            "plain_citations": "plain_citations" in modes["detected_modes"],
        },
        "unique": {
            "rec_nums": sorted({str(row["rec_num"]) for row in citations if row.get("rec_num")}, key=lambda value: (not value.isdigit(), int(value) if value.isdigit() else value)),
            "pmids": sorted({row["pmid"] for row in citations if row.get("pmid")}, key=int),
            "dois": sorted({row["doi"] for row in citations if row.get("doi")}),
            "authors": sorted({row["author"] for row in citations if row.get("author")}),
            "years": sorted({row["year"] for row in citations if row.get("year")}),
            "titles": sorted({row["title"] for row in citations if row.get("title")}),
        },
    }
    result["unique_counts"] = {key: len(value) for key, value in result["unique"].items()}
    if handoff is not None:
        result["handoff_matching"] = match_handoff(citations, handoff.expanduser().resolve())
    return result


def write_json(result: dict[str, Any], output: Path | None) -> None:
    payload = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if output is not None:
        output = output.expanduser().resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(payload, encoding="utf-8")
        print(json.dumps({
            "ok": True,
            "output": str(output),
            "mode": result["citation_mode"]["primary_mode"],
            "citation_blocks": result["citation_block_count"],
            "unique_record_numbers": result["unique_counts"]["rec_nums"],
            "unique_pmids": result["unique_counts"]["pmids"],
            "unique_dois": result["unique_counts"]["dois"],
            "field_balanced": result["field_balance"]["balanced"],
        }, ensure_ascii=False))
    else:
        print(payload, end="")


def minimal_docx(path: Path) -> None:
    document = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>
<w:p><w:r><w:t>Text </w:t></w:r>
<w:r><w:fldChar w:fldCharType="begin"/></w:r>
<w:r><w:instrText xml:space="preserve"> ADDIN EN.CITE &lt;EndNote&gt;&lt;Cite&gt;&lt;Author&gt;Doe&lt;/Author&gt;&lt;Year&gt;2024&lt;/Year&gt;&lt;RecNum&gt;7&lt;/RecNum&gt;&lt;record&gt;&lt;rec-number&gt;7&lt;/rec-number&gt;&lt;contributors&gt;&lt;authors&gt;&lt;author&gt;Doe, Jane&lt;/author&gt;&lt;/authors&gt;&lt;/contributors&gt;&lt;titles&gt;&lt;title&gt;Example paper&lt;/title&gt;&lt;/titles&gt;&lt;accession-num&gt;12345678&lt;/accession-num&gt;&lt;electronic-resource-num&gt;10.1000/example&lt;/electronic-resource-num&gt;&lt;/record&gt;&lt;/Cite&gt;&lt;/EndNote&gt;</w:instrText></w:r>
<w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>1</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r>
<w:r><w:t> (PMID: 12345678) [2] (Smith, 2020)</w:t></w:r></w:p>
<w:sectPr/></w:body></w:document>'''
    content_types = '''<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="xml" ContentType="application/xml"/></Types>'''
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as package:
        package.writestr("[Content_Types].xml", content_types)
        package.writestr("word/document.xml", document)


def self_test() -> None:
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        docx = root / "fixture.docx"
        minimal_docx(docx)
        handoff = root / "handoff.json"
        handoff.write_text(json.dumps({"records": [{"record_id": "pmid:12345678", "pmid": "12345678", "doi": "10.1000/example"}]}), encoding="utf-8")
        result = analyse_docx(docx, handoff)
        assert result["citation_mode"]["primary_mode"] == "existing_endnote_fields"
        assert set(result["citation_mode"]["detected_modes"]) == {"existing_endnote_fields", "pmid_markers", "plain_citations"}
        assert result["citation_block_count"] == 1
        assert result["citation_blocks"][0]["rec_num"] == "7"
        assert result["citation_blocks"][0]["pmid"] == "12345678"
        assert result["citation_blocks"][0]["doi"] == "10.1000/example"
        assert result["field_balance"]["balanced"]
        assert result["handoff_matching"]["summary"]["matched_pmid"] == 1
        print("word_endnote_analyze self-test passed")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", nargs="?", type=Path, help="input DOCX (read-only)")
    parser.add_argument("--output", type=Path, help="write the JSON report to this path")
    parser.add_argument("--handoff", type=Path, help="optional citation-handoff/manifest JSON for identifier matching")
    parser.add_argument("--self-test", action="store_true", help="run the in-memory anonymous DOCX fixture")
    args = parser.parse_args(argv)
    if args.self_test:
        self_test()
        return 0
    if args.input is None:
        parser.error("input DOCX is required unless --self-test is used")
    try:
        result = analyse_docx(args.input, args.handoff)
        write_json(result, args.output)
        return 0
    except (OSError, ValueError, zipfile.BadZipFile, json.JSONDecodeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
