#!/usr/bin/env python3
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import word_endnote_analyze as analyzer  # noqa: E402


def main() -> None:
    with tempfile.TemporaryDirectory() as directory:
        docx = Path(directory) / "fixture.docx"
        analyzer.minimal_docx(docx)
        handoff = Path(directory) / "handoff.json"
        handoff.write_text(json.dumps({"records": [{"record_id": "pmid:12345678", "identifiers": {"pmid": "12345678", "doi": "10.1000/example"}}]}), encoding="utf-8")
        result = analyzer.analyse_docx(docx, handoff)
        assert result["citation_mode"]["primary_mode"] == "existing_endnote_fields"
        assert result["mode_flags"] == {"existing_endnote_fields": True, "pmid_markers": True, "plain_citations": True}
        assert result["citation_block_count"] == 1
        assert result["unique_counts"]["pmids"] == 1
        assert result["field_balance"]["balanced"]
        assert result["handoff_matching"]["summary"]["matched_pmid"] == 1

        # citation-handoff.v1 stores bibliographic fallback fields under
        # ``bibliography``; the analyzer must still match a citation with no
        # PMID/DOI using title + author + year.
        fallback_handoff = Path(directory) / "fallback-handoff.json"
        fallback_handoff.write_text(json.dumps({
            "schema_version": "citation-handoff.v1",
            "records": [{
                "record_id": "fallback:abc123",
                "bibliography": {"first_author": "Doe", "year": "2024", "title": "Example paper"},
            }],
        }), encoding="utf-8")
        fallback = analyzer.match_handoff([{
            "title": "Example paper",
            "author": "Doe, Jane",
            "year": "2024",
        }], fallback_handoff)
        assert fallback["summary"]["matched_fallback"] == 1
    print("word endnote analyzer tests passed")


if __name__ == "__main__":
    main()
