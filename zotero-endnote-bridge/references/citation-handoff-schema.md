# Citation Handoff v1

`citation-handoff.json` is the machine-readable handoff between evidence review, the EndNote bridge, and Word adapters. The RIS file remains the portable bibliographic file; this JSON preserves evidence, placement, provenance, and validation state that RIS cannot express.

## Identity rules

- `record_id` is stable across runs and must never be an EndNote Record Number.
- After conflict checks, choose identity in this order: validated DOI, PMID, then normalized title + first-author surname + year.
- EndNote library lookup uses PMID/Accession Number first, DOI second, then title + first-author surname + year.
- `endnote_record_number` is populated only by a library-resolution step and is never copied into `record_id`.

## PMID states

| State | Meaning | Allowed evidence |
|---|---|---|
| `resolved` | PMID came from inspected Zotero metadata or a completed PubMed details lookup | `identifiers.pmid` is numeric |
| `missing_not_indexed` | No PMID is available, but another canonical identity was verified | DOI, Zotero key, or bibliographic fallback must exist |
| `unresolved` | Metadata has not been inspected or identity is incomplete | Must not be an `Include` record in a ready handoff |
| `conflict` | PMID conflicts with DOI/title/author-year metadata | Must be resolved before EndNote apply |

Never infer or fabricate a PMID. A DOI-only software or methods paper is valid when its fallback identity is explicit.

## Required top-level shape

```json
{
  "schema_version": "citation-handoff.v1",
  "package_id": "topic_YYYYMMDD_HHMMSS",
  "created_at": "2026-11-02T00:00:00Z",
  "manuscript_sha256": null,
  "source_ris_sha256": "sha256",
  "citation_style": "numbered_vancouver",
  "platform": "ris_only|macos_endnote|windows_endnote",
  "sources": [{"name": "references.ris", "sha256": "sha256"}],
  "records": [],
  "placements": [],
  "warnings": [],
  "status": "ready|caution|blocked"
}
```

Each record contains:

```json
{
  "record_id": "doi:10.1000/example",
  "identifiers": {"doi": "10.1000/example", "pmid": "12345678", "zotero_key": null},
  "pmid_status": "resolved",
  "provenance": {
    "metadata_source": "PubMed details + Zotero",
    "inspection_route": "pubmed_details",
    "source_layer": "PubMed external evidence"
  },
  "bibliography": {"first_author": "Doe", "year": "2024", "title": "Example paper", "journal": "Journal of Examples"},
  "claim_ids": ["C01"],
  "paragraph_ids": ["Introduction-01"],
  "evidence_role": "direct_support",
  "priority": "P1",
  "support_verdict": "supports",
  "ris_action": "Include",
  "endnote_record_number": null
}
```

Each placement contains `sentence_id`, `paragraph_id`, `claim_ids`, `anchor_text`, `record_ids`, and `copy_ready_citation`. Every `record_id` in a placement must exist in `records`.

## RIS boundary

- RIS records only; no Markdown or audit prose.
- Write `AN  - <numeric PMID>` only for `pmid_status=resolved`.
- Keep DOI in `DO`; keep Zotero key and workflow annotations in `N1`/`KW` only when the target importer accepts them.
- Do not put PMID into Word temporary citation text. EndNote temporary citations use `{Author, Year #RecordNumber}` only after library resolution.
