# Zotero–EndNote Bridge

This skill turns the RIS and paragraph assignment outputs of `zotero-evidence-review` into a reviewable EndNote handoff. It is designed for a macOS background/scripted workflow:

```text
Zotero evidence review → canonical RIS + assignments
                     → preflight/deduplicate
                     → section / paragraph package
                     → optional EndNote library write
                     → metadata refresh
                     → post-import audit
```

The durable contract between these steps is `citation-handoff.v1`. It keeps canonical IDs, PMID/DOI status, evidence provenance, claim/paragraph assignments, and Word placements together. EndNote Record Numbers are resolution results only and never become permanent identifiers.

The package writer is platform independent. The background importer uses EndNote’s native AppleScript interface and has been tested with EndNote 2025 on macOS. The group writer checks the layout of the saved library cache.

Run the deterministic verification suite from this directory:

```bash
python3 scripts/verify_handoff.py
python3 scripts/verify_handoff.py --docx /path/to/manuscript.docx
```

The optional DOCX path is analyzed read-only and is never rewritten.

## Install

From the repository root:

```bash
bash scripts/install-skill.sh --skill zotero-endnote-bridge --target codex --backup
```

## Browser reading copy

For HTML export, install Pandoc and the Python package `beautifulsoup4`. From the repository root, render the approved Markdown report with the placement file from the same revision.

```bash
python3 zotero-endnote-bridge/scripts/render_evidence_html.py report.md \
  --handoff citation-handoff.json --output report.html
```

Omit `--output` to use the Markdown basename. The HTML embeds its stylesheet, removes navigation and renders source labels as copyable text. Red highlights mark citations and search terms. Teal highlights mark identifiers. Wide tables scroll independently on small screens. Markdown retains the source links.

The renderer recognises common linked, narrative, parenthetical and numbered citations. Supply `--handoff` for exact `copy_ready_citation` strings, group authors and author search terms. Review uncommon citation styles against the insertion sheet. Rendering reads only local report files and works independently of EndNote.

## Package and review first

Lint and build the handoff before creating a library package:

```bash
python3 zotero-endnote-bridge/scripts/ris_lint.py references.ris --fail-on-warnings
python3 zotero-endnote-bridge/scripts/build_citation_handoff.py \
  --ris references.ris --assignments assignments.json \
  --pmid-inspected --output citation-handoff.json
python3 zotero-endnote-bridge/scripts/validate_citation_handoff.py \
  citation-handoff.json --ris references.ris
```

`pmid_status=resolved` requires an inspected PMID source. DOI-only records remain valid with `missing_not_indexed`; unresolved or conflicting records block a ready apply.

```bash
python3 zotero-endnote-bridge/scripts/endnote_bridge.py \
  --ris intro_references.ris \
  --ris methods_references.ris \
  --ris discussion_references.ris \
  --assignments assignments.json \
  --output-dir endnote-handoff \
  --dry-run
```

The output contains a deduplicated `master.ris`, per-paragraph RIS files under `groups/`, `manifest.json`, `group-map.csv`, and a machine-readable preflight report. Group names follow `Introduction/Introduction-01`, `Methods/Methods-02`, and `Discussion/Discussion-01`. Priorities and roles are retained in RIS `KW` and `N1` fields.

For Word documents, run the read-only analyzer before any conversion:

```bash
python3 zotero-endnote-bridge/scripts/word_endnote_analyze.py \
  manuscript.docx --output document-audit.json
```

It distinguishes existing EndNote fields from PMID markers and plain citations, reports RecNum/PMID/DOI mappings, and never edits the input DOCX.

## Apply to a macOS library

Close EndNote first and select the background importer.

```bash
python3 zotero-endnote-bridge/scripts/endnote_bridge.py \
  --ris master.ris \
  --assignments assignments.json \
  --library "$HOME/Documents/My EndNote Library.enl" \
  --output-dir endnote-handoff \
  --apply --apply-native
```

The command backs up the `.enl` and `.Data` pair, imports missing records into a staged copy, and files new and existing records by the assignments. The adapter verifies the staged record identities and publishes the saved cache together with the main library. Pass `--endnote-app` if the installed app has a different name. The older SQLite importer is available for libraries without native sorting tables.

## Metadata and audit

```bash
python3 zotero-endnote-bridge/scripts/endnote_metadata.py \
  --library "$HOME/Documents/My EndNote Library.enl" \
  --apply --refresh-report endnote-handoff/metadata-refresh.json

# Close EndNote after the AppleScript returns, then synchronize its cache.
python3 zotero-endnote-bridge/scripts/endnote_sync.py \
  --library "$HOME/Documents/My EndNote Library.enl" \
  --apply --output endnote-handoff/cache-sync.json

python3 zotero-endnote-bridge/scripts/endnote_audit.py \
  --library "$HOME/Documents/My EndNote Library.enl" \
  --manifest endnote-handoff/manifest.json \
  --output endnote-handoff/endnote-audit.json
```

Metadata refresh uses PubMed for PMID records and Crossref for DOI-only records. It does not overwrite populated fields unless `--overwrite` is supplied. After AppleScript writes, close EndNote and run `endnote_sync.py --apply` before auditing; EndNote 2025 can leave the `.enl` copy stale while the `sdb.eni` cache is current. The audit checks schema, active record count, main/cache agreement, required fields, duplicate DOI/PMID identifiers, section/paragraph group membership, `My Groups` leakage, and optional metadata comparison against a source RIS.

Metadata refresh is a separate explicit operation. The current handoff contract does not authorize a whole-library refresh; use it only with a reviewed scope and do not treat package creation as permission to rewrite unrelated records.

The group policy is deliberate: `Introduction`, `Discussion`, and `Methods` are the visible top-level sets; paragraph or method-module groups live beneath them. New imports do not add another layer under `My Groups`. Introduction uses numbered paragraph IDs; Discussion and Methods use their own named paragraph/module IDs. A normal `--apply` stops if any record lacks a resolvable assignment.

## What this tool does not promise

It does not infer evidence support, silently choose a citation, or claim that a package build changed EndNote. Inspect the manifest and run the audit after reopening EndNote. When the private database schema is unsupported, keep the generated RIS package and use EndNote's own import command manually.
