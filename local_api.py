#!/usr/bin/env python3
"""本地 AI 废文件识别与可恢复清理 API。只绑定 127.0.0.1。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import time
import uuid
from collections import defaultdict
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


HOST = "127.0.0.1"
PORT = 8768
PROJECT_DIR = Path(__file__).resolve().parent
LOG_DIR = PROJECT_DIR / "logs"
TRASH_ROOT = Path.home() / ".Trash"
CONFIG_PATH = PROJECT_DIR / "config.local.json"

DEFAULT_PROTECTED_WORDS = (
    "终版",
    "最终",
    "定稿",
    "final",
    "source_notes",
    "sources_manifest",
    "原始资料",
    "数据底稿",
)


def expand_path(raw: str) -> Path:
    return Path(os.path.expandvars(raw)).expanduser().resolve()


def load_config() -> dict[str, Any]:
    raw: dict[str, Any] = {}
    if CONFIG_PATH.exists():
        try:
            loaded = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                raw = loaded
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"config.local.json 无法读取：{exc}") from exc

    allowed_raw = os.environ.get("AI_CLEANER_ROOT") or raw.get("allowed_base") or "~/Documents"
    allowed_base = expand_path(str(allowed_raw))

    protected_exact: set[Path] = set()
    for value in raw.get("protected_exact", []):
        if isinstance(value, str) and value.strip():
            protected_exact.add(expand_path(value))

    extra_words = tuple(
        value for value in raw.get("protected_words", []) if isinstance(value, str) and value.strip()
    )

    quick_roots: list[dict[str, str]] = []
    for entry in raw.get("quick_roots", []):
        if not isinstance(entry, dict):
            continue
        label = entry.get("label")
        path_value = entry.get("path")
        if not isinstance(label, str) or not isinstance(path_value, str):
            continue
        resolved = expand_path(path_value)
        try:
            resolved.relative_to(allowed_base)
        except ValueError:
            continue
        quick_roots.append({"label": label, "path": str(resolved)})

    if not quick_roots:
        quick_roots.append({"label": allowed_base.name or "Documents", "path": str(allowed_base)})
        outputs = allowed_base / "outputs"
        if outputs.exists():
            quick_roots.append({"label": "outputs", "path": str(outputs)})

    return {
        "allowed_base": allowed_base,
        "protected_exact": protected_exact,
        "protected_words": DEFAULT_PROTECTED_WORDS + extra_words,
        "quick_roots": quick_roots,
    }


CONFIG = load_config()
ALLOWED_BASE: Path = CONFIG["allowed_base"]
PROTECTED_EXACT: set[Path] = CONFIG["protected_exact"]
PROTECTED_WORDS: tuple[str, ...] = CONFIG["protected_words"]
QUICK_ROOTS: list[dict[str, str]] = CONFIG["quick_roots"]

SKIP_DIR_NAMES = {
    ".git",
    ".svn",
    "node_modules",
    ".venv",
    "venv",
    ".wrangler",
    ".next",
    "dist",
}

HIGH_CONFIDENCE_DIR_PATTERNS = (
    re.compile(r"^chrome_profile(?:_|$)", re.I),
    re.compile(r"^(?:__pycache__|\.pytest_cache|\.mypy_cache|\.ruff_cache|\.cache)$", re.I),
    re.compile(r"^(?:quicklook|preview|previews|verification_renders|rendered?|renders)$", re.I),
    re.compile(r"^manual-[^/]+$", re.I),
)

PROCESS_PATH_PATTERNS = (
    re.compile(r"(?:^|/)outputs/manual-[^/]+(?:/|$)", re.I),
    re.compile(r"(?:^|/)(?:quicklook|preview|previews|verification_renders|renders?)(?:/|$)", re.I),
)

TEMP_NAME_PATTERNS = (
    re.compile(r"^\.~"),
    re.compile(r"^~\$"),
    re.compile(r"\.(?:tmp|temp|swp|swo|lock|bak|autosave)$", re.I),
    re.compile(r"\.inspect\.ndjson$", re.I),
    re.compile(r"\.pptx\.png$", re.I),
    re.compile(r"^preview_slide_\d+\.(?:pptx|png)$", re.I),
    re.compile(r"^slide_?\d+\.png$", re.I),
    re.compile(r"^(?:contact_sheet|chrome_test)\.png$", re.I),
)

REVIEW_NAME_PATTERNS = (
    (re.compile(r"(?:初稿|草稿|废稿|次品|未成熟|测试|test|draft)", re.I), "文件名显示为初稿或测试版"),
    (re.compile(r"(?:V\d+|修改V?\d*|试改版|修正版)", re.I), "文件名显示为过程版本"),
    (re.compile(r"(?:副本|copy\s*\d*)", re.I), "疑似人工或软件生成的副本"),
)

OFFICE_SUFFIXES = {".pptx", ".docx", ".xlsx", ".xls", ".ppt", ".doc"}
HASH_MAX_BYTES = 250 * 1024 * 1024
MAX_RESULTS = 4000

SCAN_CACHE: dict[str, dict[str, Any]] = {}
SCAN_LOCK = threading.Lock()


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def human_time(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M")


def is_within(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def resolve_allowed(raw: str, *, must_exist: bool = True) -> Path:
    if not raw or "\x00" in raw:
        raise ValueError("路径为空或不合法")
    path = Path(raw).expanduser().resolve(strict=must_exist)
    if not is_within(path, ALLOWED_BASE):
        raise ValueError(f"只允许扫描 {ALLOWED_BASE} 下的目录")
    return path


def dir_size(path: Path) -> int:
    total = 0
    try:
        for root, dirs, files in os.walk(path, followlinks=False):
            dirs[:] = [d for d in dirs if not (Path(root) / d).is_symlink()]
            for name in files:
                try:
                    total += (Path(root) / name).stat().st_size
                except (FileNotFoundError, PermissionError, OSError):
                    continue
    except (PermissionError, OSError):
        return total
    return total


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def classify_file(path: Path, root: Path, stat: os.stat_result) -> dict[str, Any]:
    name = path.name
    relative = path.relative_to(root).as_posix()
    lowered = name.lower()
    reasons: list[str] = []
    score = 0
    protected = path in PROTECTED_EXACT or any(word.lower() in lowered for word in PROTECTED_WORDS)

    if name == ".DS_Store":
        score = 97
        reasons.append("macOS 目录索引文件")
    if name.startswith(".~") or name.startswith("~$"):
        score = max(score, 100)
        reasons.append("WPS / Office 隐藏锁文件")
    if re.search(r"\.inspect\.ndjson$", name, re.I):
        score = max(score, 97)
        reasons.append("AI 校验中间日志")
    if re.search(r"\.pptx\.png$", name, re.I):
        score = max(score, 96)
        reasons.append("PPT 快速预览长图")
    if re.match(r"^preview_slide_\d+\.pptx$", name, re.I):
        score = max(score, 96)
        reasons.append("单页预览用 PPT")
    elif re.match(r"^(?:preview_slide_|slide_?)\d+\.png$", name, re.I):
        score = max(score, 94)
        reasons.append("逐页渲染预览图")
    elif re.match(r"^(?:contact_sheet|chrome_test)\.png$", name, re.I):
        score = max(score, 92)
        reasons.append("视觉检查临时图")
    elif any(pattern.search(name) for pattern in TEMP_NAME_PATTERNS):
        score = max(score, 91)
        reasons.append("临时或自动恢复文件")

    if any(pattern.search(relative) for pattern in PROCESS_PATH_PATTERNS):
        score = max(score, 91)
        reasons.append("位于 AI 预览 / 渲染过程目录")

    for pattern, reason in REVIEW_NAME_PATTERNS:
        if pattern.search(name):
            score = max(score, 72 if "初稿" in reason else 58)
            reasons.append(reason)

    if path.suffix.lower() == ".log":
        score = max(score, 86)
        reasons.append("运行日志")

    if protected:
        score = min(score, 20)
        reasons = ["命中最终稿 / 源文件保护规则"]

    level = "safe" if score >= 85 else "review" if score >= 45 else "keep"
    return {
        "path": str(path),
        "relative_path": relative,
        "name": name,
        "kind": "file",
        "level": level,
        "score": score,
        "size": stat.st_size,
        "modified": human_time(stat.st_mtime),
        "modified_ts": stat.st_mtime,
        "reasons": list(dict.fromkeys(reasons)) or ["未发现明确废件信号"],
        "protected": protected,
    }


def classify_directory(path: Path, root: Path, stat: os.stat_result) -> dict[str, Any] | None:
    relative = path.relative_to(root).as_posix()
    name = path.name
    reasons: list[str] = []
    score = 0

    if re.match(r"^chrome_profile(?:_|$)", name, re.I):
        score = 100
        reasons.append("临时 Chrome 用户目录，包含缓存与会话数据")
    elif re.match(r"^(?:__pycache__|\.pytest_cache|\.mypy_cache|\.ruff_cache|\.cache)$", name, re.I):
        score = 96
        reasons.append("程序运行缓存目录")
    elif re.match(r"^(?:quicklook|preview|previews|verification_renders|rendered?|renders)$", name, re.I):
        score = 93
        reasons.append("AI 视觉检查或渲染预览目录")
    elif re.match(r"^manual-[^/]+$", name, re.I):
        score = 92
        reasons.append("AI 人工轮次输出目录")
    elif re.search(r"(?:^|/)outputs/manual-[^/]+(?:/|$)", relative, re.I):
        score = 92
        reasons.append("AI 人工轮次输出目录")
    else:
        return None

    return {
        "path": str(path),
        "relative_path": relative,
        "name": name,
        "kind": "directory",
        "level": "safe" if score >= 85 else "review",
        "score": score,
        "size": dir_size(path),
        "modified": human_time(stat.st_mtime),
        "modified_ts": stat.st_mtime,
        "reasons": reasons,
        "protected": False,
    }


def add_exact_duplicate_flags(items: list[dict[str, Any]], files_for_hash: list[Path]) -> None:
    by_size: dict[int, list[Path]] = defaultdict(list)
    item_by_path = {item["path"]: item for item in items}
    for path in files_for_hash:
        try:
            size = path.stat().st_size
        except (FileNotFoundError, PermissionError, OSError):
            continue
        if 0 < size <= HASH_MAX_BYTES:
            by_size[size].append(path)

    for same_size in by_size.values():
        if len(same_size) < 2:
            continue
        hashes: dict[str, list[Path]] = defaultdict(list)
        for path in same_size:
            try:
                hashes[file_hash(path)].append(path)
            except (FileNotFoundError, PermissionError, OSError):
                continue
        for duplicates in hashes.values():
            if len(duplicates) < 2:
                continue
            duplicates.sort(key=lambda item: item.stat().st_mtime, reverse=True)
            newest = duplicates[0]
            newest_item = item_by_path.get(str(newest))
            if newest_item and newest_item["level"] == "keep":
                newest_item["reasons"] = ["同内容文件中保留的最新一份"]
                newest_item["protected"] = True
                newest_item["score"] = 10
            for older in duplicates[1:]:
                item = item_by_path.get(str(older))
                if not item or item["protected"]:
                    continue
                item["level"] = "safe"
                item["score"] = max(98, item["score"])
                item["reasons"] = [f"与较新文件完全重复：{newest.name}"] + item["reasons"]


def normalized_version_family(path: Path) -> str:
    text = path.stem.lower()
    text = re.sub(r"[\(\uff08][^\)\uff09]*(?:初稿|草稿|draft|copy|v\d+)[^\)\uff09]*[\)\uff09]", "", text, flags=re.I)
    text = re.sub(r"20\d{4,6}|(?<!\d)\d{6,8}(?!\d)", "", text)
    text = re.sub(r"(?:初稿|草稿|汇总|修改|draft|copy|v\d+|修正版|试改版)", "", text, flags=re.I)
    text = re.sub(r"[【】\[\]\(\)（）_\-\s·—“”\"'.,，。]+", "", text)
    return text


def add_version_family_flags(items: list[dict[str, Any]]) -> None:
    groups: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for item in items:
        if item["kind"] != "file":
            continue
        path = Path(item["path"])
        if path.suffix.lower() not in OFFICE_SUFFIXES:
            continue
        family = normalized_version_family(path)
        if len(family) < 12:
            continue
        groups[(str(path.parent), path.suffix.lower(), family)].append(item)

    for family_items in groups.values():
        if len(family_items) < 2:
            continue
        family_items.sort(key=lambda item: item["modified_ts"], reverse=True)
        newest = family_items[0]
        for older in family_items[1:]:
            if older["protected"] or older["level"] == "safe":
                continue
            older["level"] = "review"
            older["score"] = max(older["score"], 78)
            older["reasons"] = [f"同主题目录中存在更新版本：{newest['name']}"] + older["reasons"]


def scan_directory(root: Path) -> dict[str, Any]:
    started = time.monotonic()
    items: list[dict[str, Any]] = []
    files_for_hash: list[Path] = []

    for current, dirs, files in os.walk(root, topdown=True, followlinks=False):
        current_path = Path(current)
        dirs.sort()
        files.sort()
        kept_dirs: list[str] = []
        for name in dirs:
            path = current_path / name
            if name in SKIP_DIR_NAMES or path.is_symlink():
                continue
            try:
                stat = path.stat()
            except (FileNotFoundError, PermissionError, OSError):
                continue
            directory_item = classify_directory(path, root, stat)
            if directory_item:
                items.append(directory_item)
                continue
            kept_dirs.append(name)
        dirs[:] = kept_dirs

        for name in files:
            path = current_path / name
            if path.is_symlink():
                continue
            try:
                stat = path.stat()
            except (FileNotFoundError, PermissionError, OSError):
                continue
            item = classify_file(path, root, stat)
            if item["score"] > 0 or path.suffix.lower() in OFFICE_SUFFIXES or item["protected"]:
                items.append(item)
            if path.suffix.lower() in OFFICE_SUFFIXES or item["score"] >= 85:
                files_for_hash.append(path)
            if len(items) >= MAX_RESULTS:
                break
        if len(items) >= MAX_RESULTS:
            break

    add_exact_duplicate_flags(items, files_for_hash)
    add_version_family_flags(items)
    items.sort(key=lambda item: (item["level"] != "safe", -item["score"], -item["size"], item["name"]))

    summary = {level: {"count": 0, "size": 0} for level in ("safe", "review", "keep")}
    for item in items:
        summary[item["level"]]["count"] += 1
        summary[item["level"]]["size"] += item["size"]

    scan_id = str(uuid.uuid4())
    result = {
        "scan_id": scan_id,
        "root": str(root),
        "scanned_at": now_iso(),
        "duration_ms": round((time.monotonic() - started) * 1000),
        "candidates": items,
        "summary": summary,
    }
    with SCAN_LOCK:
        SCAN_CACHE.clear()
        SCAN_CACHE[scan_id] = result
    return result


def collapse_nested(paths: list[Path]) -> list[Path]:
    ordered = sorted(set(paths), key=lambda item: (len(item.parts), str(item)))
    result: list[Path] = []
    for path in ordered:
        if any(is_within(path, parent) for parent in result):
            continue
        result.append(path)
    return result


def trash_candidates(scan_id: str, raw_paths: list[str]) -> dict[str, Any]:
    with SCAN_LOCK:
        scan = SCAN_CACHE.get(scan_id)
    if not scan:
        raise ValueError("扫描结果已过期，请重新扫描")

    root = Path(scan["root"]).resolve()
    by_path = {item["path"]: item for item in scan["candidates"]}
    paths: list[Path] = []
    for raw in raw_paths:
        item = by_path.get(raw)
        if not item:
            raise ValueError(f"待清理项不在本次扫描结果中：{raw}")
        if item["protected"] or item["level"] == "keep":
            raise ValueError(f"保护项不能清理：{item['name']}")
        path = Path(raw).resolve(strict=True)
        if not is_within(path, root) or not is_within(path, ALLOWED_BASE):
            raise ValueError(f"路径越界：{path}")
        paths.append(path)

    paths = collapse_nested(paths)
    if not paths:
        raise ValueError("没有选中文件")

    session_id = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    session_dir = TRASH_ROOT / f"AI废文件清理助手-{session_id}"
    files_dir = session_dir / "files"
    files_dir.mkdir(parents=True, exist_ok=False)

    manifest_items: list[dict[str, Any]] = []
    total_size = 0
    try:
        for index, path in enumerate(paths, start=1):
            item = by_path[str(path)]
            relative = path.relative_to(ALLOWED_BASE)
            destination = files_dir / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            if destination.exists():
                destination = destination.with_name(f"{destination.name}.{index}")
            size = int(item["size"])
            shutil.move(str(path), str(destination))
            manifest_items.append(
                {
                    "original": str(path),
                    "trashed": str(destination),
                    "size": size,
                    "reasons": item["reasons"],
                    "score": item["score"],
                }
            )
            total_size += size
    except Exception:
        for moved in reversed(manifest_items):
            source = Path(moved["trashed"])
            target = Path(moved["original"])
            target.parent.mkdir(parents=True, exist_ok=True)
            if source.exists() and not target.exists():
                shutil.move(str(source), str(target))
        raise

    manifest = {
        "session_id": session_id,
        "created_at": now_iso(),
        "root": str(root),
        "trash_dir": str(session_dir),
        "count": len(manifest_items),
        "size": total_size,
        "restored": False,
        "items": manifest_items,
    }
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / f"cleanup-{session_id}.json"
    payload = json.dumps(manifest, ensure_ascii=False, indent=2)
    log_path.write_text(payload, encoding="utf-8")
    (session_dir / "manifest.json").write_text(payload, encoding="utf-8")
    return manifest


def load_history() -> list[dict[str, Any]]:
    if not LOG_DIR.exists():
        return []
    history: list[dict[str, Any]] = []
    for path in sorted(LOG_DIR.glob("cleanup-*.json"), reverse=True):
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
            history.append(
                {
                    "session_id": manifest["session_id"],
                    "created_at": manifest["created_at"].replace("T", " ")[:19],
                    "count": manifest["count"],
                    "size": manifest["size"],
                    "restored": bool(manifest.get("restored")),
                }
            )
        except (OSError, json.JSONDecodeError, KeyError):
            continue
    return history


def restore_session(session_id: str) -> dict[str, Any]:
    if not re.fullmatch(r"[0-9]{8}-[0-9]{6}-[a-f0-9]{6}", session_id):
        raise ValueError("清理记录编号不合法")
    log_path = LOG_DIR / f"cleanup-{session_id}.json"
    if not log_path.exists():
        raise ValueError("找不到该清理记录")
    manifest = json.loads(log_path.read_text(encoding="utf-8"))
    if manifest.get("restored"):
        raise ValueError("该批文件已恢复")

    restored = 0
    conflicts: list[str] = []
    for item in manifest["items"]:
        source = Path(item["trashed"])
        target = Path(item["original"])
        if not source.exists():
            conflicts.append(f"废纸篓内已不存在：{source.name}")
            continue
        if target.exists():
            conflicts.append(f"原位置已有同名项：{target}")
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), str(target))
        restored += 1

    manifest["restored"] = restored == manifest["count"]
    manifest["restored_at"] = now_iso()
    manifest["restore_conflicts"] = conflicts
    log_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"count": restored, "conflicts": conflicts}


class Handler(BaseHTTPRequestHandler):
    server_version = "LocalCleanup/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"[{self.log_date_time_string()}] {fmt % args}")

    def end_headers(self) -> None:
        origin = self.headers.get("Origin", "")
        if origin in {"http://localhost:3000", "http://127.0.0.1:3000"}:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > 2_000_000:
            raise ValueError("请求内容为空或过大")
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.end_headers()

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/health":
            self.send_json(
                200,
                {
                    "ok": True,
                    "allowed_base": str(ALLOWED_BASE),
                    "quick_roots": QUICK_ROOTS,
                },
            )
        elif path == "/api/history":
            self.send_json(200, {"history": load_history()})
        else:
            self.send_json(404, {"error": "未知接口"})

    def do_POST(self) -> None:
        try:
            payload = self.read_json()
            path = urlparse(self.path).path
            if path == "/api/scan":
                root = resolve_allowed(str(payload.get("root", "")))
                if not root.is_dir():
                    raise ValueError("扫描路径必须是文件夹")
                self.send_json(200, scan_directory(root))
            elif path == "/api/trash":
                paths = payload.get("paths")
                if not isinstance(paths, list) or not all(isinstance(item, str) for item in paths):
                    raise ValueError("清理清单格式不正确")
                result = trash_candidates(str(payload.get("scan_id", "")), paths)
                self.send_json(200, {"session_id": result["session_id"], "count": result["count"], "size": result["size"]})
            elif path == "/api/restore":
                self.send_json(200, restore_session(str(payload.get("session_id", ""))))
            else:
                self.send_json(404, {"error": "未知接口"})
        except (ValueError, json.JSONDecodeError, FileNotFoundError) as exc:
            self.send_json(400, {"error": str(exc)})
        except PermissionError as exc:
            self.send_json(403, {"error": f"没有权限处理该路径：{exc}"})
        except Exception as exc:
            self.send_json(500, {"error": f"本地处理失败：{exc}"})


def main() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"AI 废文件清理 API 已启动：http://{HOST}:{PORT}")
    print(f"允许处理的根目录：{ALLOWED_BASE}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
