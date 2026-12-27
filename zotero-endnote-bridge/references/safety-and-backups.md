# Safety and backups

Dry run builds the reference package. Apply with `--apply-native` to update a macOS EndNote library in the background.

1. Close EndNote and select the initialized `.enl` and sibling `.Data` pair.
2. The adapter matches canonical reference identifiers and backs up both library components.
3. EndNote imports new references into a temporary copy via its scripting API. The adapter compares the saved records with the expected IDs and applies the group assignments while EndNote is closed.
4. The adapter checks the destination for concurrent changes and publishes the main database and saved cache. The backup path is recorded in the apply report.
5. Audit the records, group memberships and cache against the source RIS and manifest.

To recover, close EndNote and restore both components from the backup. For a separate metadata refresh, run `endnote_sync.py --apply` after closing the app and audit the refreshed library.
