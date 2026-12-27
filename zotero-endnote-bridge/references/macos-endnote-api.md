# macOS EndNote integration notes

The portable handoff uses RIS. The background importer converts missing references to EndNote RSXML and calls the native script dictionary’s `import ... into` command on a temporary library. EndNote writes the references, identifiers and sort keys. The bridge files the records in the saved cache while EndNote is closed, then publishes the staged database.

The application name defaults to `EndNote 2025` and can be set with `--endnote-app`. The command compiles its script with `osacompile` and reads the XML payload as UTF-8. It quits the EndNote instance it started after importing to flush the library cache.

Metadata refresh is a separate operation using `find` and `set field` through the same application API.
