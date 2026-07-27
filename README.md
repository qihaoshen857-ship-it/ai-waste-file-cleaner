# AI Waste File Cleaner

A local-first, explainable cleanup desk for files produced during AI-assisted work.

AI Waste File Cleaner scans a directory, explains why an item looks disposable, separates high-confidence candidates from items that need review, and moves selected files into the macOS Trash with a reversible manifest.

> 中文：这是一个本地运行的 AI 过程文件清理工具。它会先解释判定理由，再由用户选择是否移入废纸篓。

## Why

AI-assisted document and research workflows often leave behind:

- Office lock files and autosave artifacts;
- rendered slide images, quicklooks, contact sheets, and preview decks;
- `.inspect.ndjson` validation logs;
- temporary browser profiles and program caches;
- exact duplicate Office files;
- older files from the same version family.

The cleaner turns these signals into an auditable list instead of deleting files silently.

## Safety model

- Binds only to `127.0.0.1`.
- Can only scan inside the configured `allowed_base` directory.
- Skips symlinks and common dependency or repository directories.
- Auto-selects only high-confidence candidates.
- Keeps version-like files in a separate **review** bucket.
- Protects exact paths and filename keywords defined by the user.
- Moves files to a dedicated macOS Trash batch; it does not permanently erase them.
- Revalidates every path against the latest scan before moving it.
- Stores cleanup manifests locally in `logs/`, which is excluded from Git.

Heuristics can be wrong. Review the list before moving important files, and keep backups for critical work.

## Requirements

- macOS
- Python 3.9+
- Node.js 22+
- npm

## Quick start

```bash
git clone https://github.com/qihaoshen857-ship-it/ai-waste-file-cleaner.git
cd ai-waste-file-cleaner
cp config.example.json config.local.json
npm install
chmod +x START_HERE.command
./START_HERE.command
```

The launcher starts the local API and opens the cleanup desk at `http://localhost:3000`.

Finder users can double-click `START_HERE.command`. If macOS blocks the first launch, right-click the file and choose **Open**.

## Configuration

Edit `config.local.json` before the first scan:

```json
{
  "allowed_base": "~/Documents",
  "quick_roots": [
    { "label": "Documents", "path": "~/Documents" },
    { "label": "AI outputs", "path": "~/Documents/outputs" }
  ],
  "protected_exact": [
    "~/Documents/example-project/final-report.pptx"
  ],
  "protected_words": [
    "approved",
    "master"
  ]
}
```

`config.local.json` may contain personal paths and is intentionally ignored by Git. You can also override `allowed_base` for one run with the `AI_CLEANER_ROOT` environment variable.

## Detection levels

| Level | Meaning | Default selection |
| --- | --- | --- |
| Suggested cleanup | Strong temporary, preview, cache, lock, or exact-duplicate signal | Selected |
| Review | Version-like, draft-like, or copy-like filename | Not selected |
| Keep | No cleanup signal or protected by a rule | Never selectable |

## Development

```bash
npm run lint
npm test
python3 -m py_compile local_api.py
```

The UI is built with React and vinext. The filesystem API uses only the Python standard library.

## Privacy

No scanned file contents are uploaded. The public repository contains no cleanup history or machine-specific configuration. Paths and manifests stay on the local machine.

## Contributing

Issues and pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md).

## License

MIT © 2026 Qihao Shen
