---
name: zotero-endnote-bridge
description: Render a reviewed citation handoff as readable HTML and transfer verified RIS records and paragraph assignments to macOS EndNote with deduplication, section groups, backups and audits.
license: MIT
compatibility: Codex, OpenCode, ZCode (zcode); macOS EndNote 2020–2025 for library writes
metadata:
  workflow: academic-research
  requires: Python 3.9+
  optional: Pandoc and beautifulsoup4 for HTML export, macOS EndNote for --apply-native and metadata refresh
  version: 1.2.0
---

# Zotero–EndNote Bridge Skill

Use this skill after `zotero-evidence-review` has produced a canonical RIS and (when paragraph-aware filing is wanted) an assignment manifest. It creates a deduplicated handoff package, maps references to a two-level EndNote hierarchy, optionally refreshes metadata through PubMed/Crossref, and audits the resulting library.

The stable machine-readable handoff is `citation-handoff.v1` (`references/citation-handoff-schema.md`). Build and validate it before any library operation:

```bash
python3 scripts/build_citation_handoff.py \
  --ris references.ris \
  --assignments assignments.json \
  --pmid-inspected \
  --output citation-handoff.json
python3 scripts/validate_citation_handoff.py citation-handoff.json --ris references.ris
python3 scripts/ris_lint.py references.ris --fail-on-warnings
```

PMID is a verified identifier and audit field. It is never used as a Word temporary-citation syntax, and an EndNote Record Number is never a cross-tool primary key.

The bridge deliberately keeps evidence decisions in `zotero-evidence-review`. It does not decide whether a paper supports a claim. It carries the already-reviewed identifiers, paragraph IDs, roles, and priorities into EndNote and preserves an audit trail.

Word is a separate adapter boundary. `word_endnote_analyze.py` is read-only and supports existing EndNote fields, explicit PMID markers, and plain citations. A future writer must analyze first, use an explicit manual mapping for ambiguity, write a separate DOCX, and emit `document-audit.json`.

## Browser copy of a reviewed report

When delivering or updating a Markdown evidence report with an EndNote handoff, include a standalone HTML copy by default unless the user specifies another format. For a display-only request, use the existing report and matching placements directly. Run from this skill directory with paths to the project files.

```bash
python3 scripts/render_evidence_html.py report.md --handoff citation-handoff.json
```

Use the handoff from the same revision, including dated filenames. Omit `--handoff` if no matching file exists. The command renders the Markdown in place to a sibling `.html` file. It runs independently of the library importer. The evidence report and citation decisions belong to `zotero-evidence-review`.

- Keep all navigation in Markdown. Use ordinary headings and Markdown links. Avoid literal HTML anchors and click instructions.
- In the browser version, show copyable text with zero jump links. Highlight author–year citations and insertion terms in bold deep red, and reference codes, DOI and PMID in bold teal. Apply this across all sections and tables, including plain-text Discussion citations, meta-analyses and split author/year placements.
- Check the rendered text against the approved manuscript and placements. Verify reference counts, identifiers and multi-source citations. Check that statistics and sample sizes remain ordinary text.

## Safe default workflow

1. Run a preflight/dry run. Input RIS files are never changed.
2. Inspect `manifest.json`, `group-map.csv`, and the per-group RIS files.
3. For an authorized macOS library write, close EndNote and use `--apply --apply-native`. The adapter backs up the library, stages a copy, and calls EndNote’s native AppleScript import command with EndNote XML generated from the canonical RIS. Use this background workflow by default. Unresolved assignments block publication unless the explicit legacy override was requested. Use `--apply-sqlite` only for legacy libraries without EndNote-managed sorting tables.
4. Refresh metadata only after the import has been audited. Metadata refresh defaults to filling empty fields; `--overwrite` is required to replace non-empty values.
5. Run the post-import audit with the bridge manifest and source RIS. Verify record identities, section sets, group members, and the saved cache. After an optional metadata refresh, close EndNote and run cache synchronization before repeating the audit.

Metadata refresh is not part of the citation-handoff.v1 apply step and must never run automatically. A future scoped `--manifest` mode must be implemented before metadata refresh is integrated; until then, do not treat a handoff as permission to rewrite unrelated library records.

```bash
python3 zotero-endnote-bridge/scripts/endnote_bridge.py \
  --ris references.ris \
  --assignments assignments.json \
  --output-dir handoff \
  --dry-run

python3 zotero-endnote-bridge/scripts/endnote_bridge.py \
  --ris references.ris \
  --assignments assignments.json \
  --library "$HOME/Documents/My Library.enl" \
  --output-dir handoff \
  --apply --apply-native

# Close EndNote after metadata refresh, then make the cache-to-main copy explicit.
python3 zotero-endnote-bridge/scripts/endnote_sync.py \
  --library "$HOME/Documents/My Library.enl" \
  --apply --output handoff/cache-sync.json

python3 zotero-endnote-bridge/scripts/endnote_audit.py \
  --library "$HOME/Documents/My Library.enl" \
  --manifest handoff/manifest.json \
  --source-ris references.ris \
  --output handoff/endnote-audit.json
```

## Assignment format

```json
{
  "assignments": [
    {
      "section": "Introduction",
      "paragraph_id": "Introduction-01",
      "paragraph_title": "Circadian and MASLD background",
      "references": [
        {"doi": "10.1000/example", "role": "direct_support", "priority": "P1"}
      ]
    }
  ]
}
```

References may be identified by DOI, PMID, Zotero key, or exact title. DOI and PMID are preferred. A record can occur in several paragraphs; the master RIS is still written once, while the manifest records every membership. Paragraph IDs are normalized to a section prefix (`Introduction-01`, `Introduction-02`, `Introduction-03`; `Discussion-Observational-evidence`; `Methods-Overview`; `Methods-Meta-analysis-of-observational-studies`). Introduction paragraph numbering is not reused for Discussion or Methods. Loose legacy IDs are rejected by default; use `--allow-loose-assignments` only when deliberately importing an old manifest. When a reviewed RIS already contains explicit paragraph annotations, the bridge may infer them and records that inference in the manifest warnings. Unassigned records are retained in `Unassigned/Unassigned` and reported as warnings, but block a normal library apply.

## EndNote-specific boundaries

- RIS is the portable handoff. The background adapter converts RIS to EndNote XML for reference insertion, then files records into the manifest’s section sets and paragraph groups while the staged library is closed.
- EndNote shows a short child label inside each section set. For example, `Introduction-01` displays as `Paragraph 1` under `Introduction`, and `Language-English` displays as `English` under `Language`. The manifest and CSV retain the paragraph ID and report the display label in `group_name`.
- Rerun the background import with the same RIS and assignments to replace legacy labels such as `Introduction / Introduction-01` within their section. The adapter preserves the group UUID and existing reference numbers and refreshes membership from the manifest. The audit checks the displayed name and membership within the parent set.
- The adapter creates one top-level set for each section and paragraph groups underneath it. It never creates a new `My Groups` set and removes only bridge-created paragraph IDs from the existing `My Groups` membership list. The audit fails if an expected bridge group leaks back into `My Groups`.
- Start with EndNote closed so the adapter can own the life cycle of the staged library and verify the saved cache. For an import error, inspect the backup, log and preflight report and retry the background adapter. Use Computer Use for import only when the user explicitly requests the UI.
- EndNote's AppleScript metadata path is separate from the SQLite importer. The script compiles an ASCII-safe AppleScript before execution, because direct Unicode `.applescript` execution is unreliable on some macOS versions.
- The bridge never deletes references. Existing groups with the same names are updated; unrelated groups are left intact.
- Report success after checking the published library against the manifest and source RIS. When EndNote is reopened for verification, check that its library and group counts agree with the audit.

See `README.md`, `references/assignment-schema.md`, `references/macos-endnote-api.md`, `references/safety-and-backups.md`, and `references/troubleshooting.md` for the full contract.
