#!/usr/bin/env python3
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_citation_handoff as handoff  # noqa: E402
import ris_lint  # noqa: E402
import validate_citation_handoff  # noqa: E402


def main() -> None:
    fixture = ROOT / "tests" / "fixtures"
    with tempfile.TemporaryDirectory() as directory:
        out = Path(directory) / "citation-handoff.json"
        source = fixture / "sample.ris"
        source_hash = handoff.sha256(source)
        data = handoff.build(
            source,
            fixture / "assignments.json",
            pmid_inspected=True,
            output=out,
            platform="ris_only",
        )
        assert data["schema_version"] == "citation-handoff.v1"
        assert data["status"] == "ready"
        assert len(data["records"]) == 2
        assert len(data["placements"]) == 2
        assert any(item["pmid_status"] == "missing_not_indexed" for item in data["records"])
        assert data["source_ris_sha256"] == source_hash
        assert validate_citation_handoff.validate(out, source)["ok"]
        assert ris_lint.lint(source, fail_on_warnings=True)["ok"]

        blocked = Path(directory) / "blocked.json"
        blocked_data = handoff.build(source, None, pmid_inspected=True, output=blocked, platform="ris_only")
        assert blocked_data["status"] == "blocked"
        assert any(item.get("type") == "unassigned_record" for item in blocked_data["warnings"])

        invalid = json.loads(out.read_text(encoding="utf-8"))
        invalid["records"][0]["record_id"] = "80"
        invalid_path = Path(directory) / "invalid.json"
        invalid_path.write_text(json.dumps(invalid), encoding="utf-8")
        assert not validate_citation_handoff.validate(invalid_path)["ok"]

        invalid_path_data = json.loads(out.read_text(encoding="utf-8"))
        invalid_path_data["sources"][0]["name"] = "/private/user/references.ris"
        invalid_path_file = Path(directory) / "invalid-path.json"
        invalid_path_file.write_text(json.dumps(invalid_path_data), encoding="utf-8")
        assert not validate_citation_handoff.validate(invalid_path_file)["ok"]
    print("citation handoff tests passed")


if __name__ == "__main__":
    main()
