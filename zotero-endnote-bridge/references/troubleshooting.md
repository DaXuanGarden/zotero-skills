# Troubleshooting

- **EndNote is running.** Close the app so the background process can stage and save its own library.
- **EndNote-managed sorting detected.** Retry with `--apply --apply-native`. The native importer lets EndNote maintain its sort index.
- **Native script fails.** Check that `--endnote-app` matches the installed app and retain the error and package. Retry after addressing the reported failure.
- **Ambiguous identity.** Inspect the matching PMID and DOI in the manifest and library, resolve the conflict, and rerun the same package.
- **Metadata appears in EndNote but the audit sees old values.** Close EndNote and run `endnote_sync.py --apply` before repeating the audit.
- **Groups are absent or have unexpected counts.** Audit against the source RIS and manifest. Inspect `member_checks`, `misfiled_groups` and `my_groups_leaks`.
