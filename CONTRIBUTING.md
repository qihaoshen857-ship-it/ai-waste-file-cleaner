# Contributing

Thanks for helping improve AI Waste File Cleaner.

## Before opening a pull request

1. Keep all filesystem actions constrained to the configured root.
2. Preserve the scan-token and path-revalidation checks.
3. Do not add telemetry or upload scanned filenames or contents.
4. Add or update tests for behavior changes.
5. Run:

```bash
npm run lint
npm test
python3 -m py_compile local_api.py
```

Please use synthetic filenames and directories in tests. Never commit cleanup manifests, personal paths, access tokens, or real research files.
