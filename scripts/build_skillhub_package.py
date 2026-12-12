#!/usr/bin/env python3
"""Build a flattened SkillHub package from the AStudio plugin."""
from __future__ import annotations

import argparse
import json
import shutil
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "qq-wechat-task-collector"
OUT_ROOT = ROOT / "release" / "skillhub"
OUT = OUT_ROOT / "qq-wechat-task-collector"


def copy_tree(source: Path, target: Path) -> None:
    if source.is_dir():
        shutil.copytree(
            source,
            target,
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
        )


def build() -> dict:
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True, exist_ok=True)
    copy_tree(SKILL, OUT)
    for name in ("vendor", "third_party", "assets"):
        copy_tree(ROOT / name, OUT / name)
    copy_tree(ROOT / "docs", OUT / "docs")
    # SkillHub caps each package file at 10 MiB. The QCE archive is fetched
    # from the matching GitHub Release into the user's runtime directory.
    (OUT / "vendor" / "qce-windows-bundle.tar.zst").unlink(missing_ok=True)
    for name in ("README.md", "LICENSE"):
        if (ROOT / name).is_file():
            shutil.copy2(ROOT / name, OUT / name)
    # SkillHub rejects extension-less license files; keep the text under .txt.
    for license_file in OUT.rglob("LICENSE"):
        license_file.rename(license_file.with_name("LICENSE.txt"))
    launcher = OUT / "launch-settings.bat"
    launcher.write_text(
        "@echo off\n"
        "chcp 65001 >nul\n"
        "setlocal\n"
        "set \"CLI=%~dp0scripts\\collector.py\"\n"
        "if not exist \"%CLI%\" (\n"
        "  echo [错误] 找不到 collector.py：%CLI%\n"
        "  pause\n"
        "  exit /b 1\n"
        ")\n"
        "where python >nul 2>nul\n"
        "if errorlevel 1 (\n"
        "  py -3 \"%CLI%\" settings\n"
        ") else (\n"
        "  python \"%CLI%\" settings\n"
        ")\n"
        "if errorlevel 1 pause\n"
        "endlocal\n",
        encoding="utf-8",
    )
    plugin_manifest = json.loads((ROOT / ".acode-plugin" / "plugin.json").read_text(encoding="utf-8"))
    version = str(plugin_manifest["version"])
    archive = OUT_ROOT / f"qq-wechat-task-collector-{version}-skillhub.zip"
    if archive.exists():
        archive.unlink()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as bundle:
        for path in sorted(OUT.rglob("*")):
            if not path.is_file():
                continue
            relative = path.relative_to(OUT)
            if "__pycache__" in relative.parts or path.suffix in {".pyc", ".pyo"}:
                continue
            info = zipfile.ZipInfo(f"qq-wechat-task-collector/{relative.as_posix()}", (2020, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            bundle.writestr(info, path.read_bytes())
    files = [path for path in OUT.rglob("*") if path.is_file()]
    largest = max((path.stat().st_size for path in files), default=0)
    if len(files) > 100:
        raise SystemExit(f"SkillHub package has too many files: {len(files)} (max 100)")
    if largest > 10 * 1024 * 1024:
        raise SystemExit(f"SkillHub single-file limit exceeded: {largest} bytes")
    if archive.stat().st_size > 100 * 1024 * 1024:
        raise SystemExit(f"SkillHub package limit exceeded: {archive.stat().st_size} bytes")
    return {
        "ok": True,
        "dir": str(OUT),
        "archive": str(archive),
        "files": len(files),
        "bytes": archive.stat().st_size,
        "largest_file_bytes": largest,
        "runtime_delivery": "download-on-demand",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build a flattened SkillHub package")
    parser.parse_args()
    print(json.dumps(build(), ensure_ascii=False, indent=2))
