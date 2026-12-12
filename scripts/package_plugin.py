#!/usr/bin/env python3
"""Build a deterministic, validated plugin archive."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXCLUDE_PARTS = {".git", "__pycache__", ".tmp", "release", "node_modules", ".pytest_cache", "snowcat-v8"}
EXCLUDE_SUFFIXES = {".pyc", ".pyo", ".log", ".tmp"}
REQUIRED = [
    "manifest.json",
    ".acode-plugin/plugin.json",
    ".codex-plugin/plugin.json",
    ".app.json",
    "skills/qq-wechat-task-collector/SKILL.md",
    "skills/qq-wechat-task-collector/scripts/collector.py",
    "skills/qq-wechat-task-collector/collector/settings_ui.py",
    "skills/qq-wechat-task-collector/collector/settings_ui.html",
    "skills/qq-wechat-task-collector/collector/bootstrap.py",
    "skills/qq-wechat-task-collector/collector/pdf_report.py",
    "skills/qq-wechat-task-collector/collector/qq_v8.py",
    "skills/qq-wechat-task-collector/vendor/any2pdf/md2pdf.py",
    "skills/qq-wechat-task-collector/vendor/any2pdf/LICENSE",
    "docs/qq-wechat-task-collector.md",
    "launch-settings.bat",
    "vendor/qce-windows-bundle.tar.zst",
    "vendor/windows-bundle.json",
    "vendor/snowcat-v8.json",
    "vendor/wechat-windows/source/cli.py",
    "vendor/wechat-windows/source/LICENSE",
    "third_party/THIRD_PARTY_NOTICES.md",
    "third_party/licenses/snowcat-NAPCCAT-LIMITED.txt",
]


def validate_source() -> dict:
    for relative in REQUIRED:
        if not (ROOT / relative).is_file():
            raise SystemExit(f"missing required file: {relative}")
    manifest = json.loads((ROOT / ".acode-plugin/plugin.json").read_text(encoding="utf-8"))
    for field in ("name", "version", "description", "author", "interface"):
        if not manifest.get(field):
            raise SystemExit(f"manifest missing field: {field}")
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?", manifest["version"]):
        raise SystemExit(f"invalid semver: {manifest['version']}")
    for path in ROOT.rglob("*"):
        if not path.is_file() or any(part in EXCLUDE_PARTS for part in path.parts):
            continue
        if path.resolve() == Path(__file__).resolve():
            continue
        if path.suffix in {".md", ".py", ".json", ".yaml", ".yml"}:
            text = path.read_text(encoding="utf-8", errors="ignore")
            if "[TODO:" in text:
                raise SystemExit(f"unresolved TODO in {path.relative_to(ROOT)}")
            if re.search(r'"(?:token|password|cookie)"\s*:\s*"[^"<]{8,}"', text, flags=re.I):
                raise SystemExit(f"possible secret literal in {path.relative_to(ROOT)}")
    return manifest


def iter_files(include_tests: bool):
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(ROOT)
        if any(part in EXCLUDE_PARTS for part in relative.parts):
            continue
        if not include_tests and relative.parts and relative.parts[0] == "tests":
            continue
        if path.suffix in EXCLUDE_SUFFIXES or path.name.endswith(".pyc"):
            continue
        yield path, relative


def build(out_dir: Path, include_tests: bool) -> dict:
    manifest = validate_source()
    out_dir.mkdir(parents=True, exist_ok=True)
    archive = out_dir / f"{manifest['name']}-{manifest['version']}.zip"
    files = list(iter_files(include_tests))
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as bundle:
        for path, relative in files:
            info = zipfile.ZipInfo(f"{manifest['name']}/{relative.as_posix()}", (2020, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            bundle.writestr(info, path.read_bytes())
    if archive.stat().st_size > 50 * 1024 * 1024:
        raise SystemExit(f"archive exceeds 50 MiB limit: {archive.stat().st_size} bytes")
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    checksum = out_dir / "SHA256SUMS.txt"
    checksum.write_text(f"{digest}  {archive.name}\n", encoding="utf-8")
    with zipfile.ZipFile(archive) as bundle:
        names = bundle.namelist()
        for required in REQUIRED:
            if f"{manifest['name']}/{required}" not in names:
                raise SystemExit(f"archive missing {required}")
        if any("__pycache__" in name or name.endswith(".pyc") for name in names):
            raise SystemExit("archive contains cache files")
    return {
        "ok": True,
        "archive": str(archive),
        "sha256": digest,
        "checksum_file": str(checksum),
        "files": len(files),
        "bytes": archive.stat().st_size,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Package and validate the AStudio plugin")
    parser.add_argument("--out", default=str(ROOT / "release"))
    parser.add_argument("--include-tests", action="store_true")
    args = parser.parse_args()
    print(json.dumps(build(Path(args.out).resolve(), args.include_tests), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
