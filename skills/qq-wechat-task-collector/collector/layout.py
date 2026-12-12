from __future__ import annotations

import ctypes
import os
import shutil
from pathlib import Path

INTERNAL_DIR = ".internal"
GROUP_PDF = "日程总览.pdf"
TASK_PDF = "任务简报.pdf"
TASK_LEGACY_FILES = (
    "任务信息.json",
    "来源消息.md",
    "任务初步流程书.md",
    "任务初步流程书.generated.md",
    "附件摘要.md",
    "attachments_index.json",
    "资料清单.json",
    "AI上下文.json",
    "AI生成提示.md",
)


def hide_path(path: Path) -> None:
    if os.name != "nt" or not path.exists():
        return
    try:
        hidden = ctypes.windll.kernel32.GetFileAttributesW(str(path))
        if hidden == -1:
            return
        ctypes.windll.kernel32.SetFileAttributesW(str(path), hidden | 0x2)
    except Exception:
        return


def task_internal_dir(task_dir: Path) -> Path:
    return task_dir / INTERNAL_DIR


def task_info_path(task_dir: Path) -> Path:
    return task_internal_dir(task_dir) / "任务信息.json"


def task_source_path(task_dir: Path) -> Path:
    return task_internal_dir(task_dir) / "来源消息.md"


def task_flow_path(task_dir: Path) -> Path:
    return task_internal_dir(task_dir) / "任务初步流程书.md"


def task_attachment_summary_path(task_dir: Path) -> Path:
    return task_internal_dir(task_dir) / "附件摘要.md"


def task_attachment_dir(task_dir: Path) -> Path:
    return task_internal_dir(task_dir) / "附件"


def task_resource_dir(task_dir: Path) -> Path:
    return task_internal_dir(task_dir) / "资料"


def group_internal_dir(group_root: Path) -> Path:
    return group_root / INTERNAL_DIR


def schedule_internal_dir(group_root: Path) -> Path:
    return group_internal_dir(group_root) / "schedule"


def runs_internal_dir(group_root: Path) -> Path:
    return group_internal_dir(group_root) / "runs"


def _merge_directory(source: Path, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for child in source.iterdir():
        destination = target / child.name
        if destination.exists():
            destination = target / f"legacy_{child.name}"
        shutil.move(str(child), str(destination))
    try:
        source.rmdir()
    except OSError:
        pass


def migrate_task_layout(task_dir: Path) -> Path:
    internal = task_internal_dir(task_dir)
    internal.mkdir(parents=True, exist_ok=True)
    for name in TASK_LEGACY_FILES:
        legacy = task_dir / name
        if not legacy.exists():
            continue
        target = internal / name
        if target.exists() and target.is_file() and legacy.is_file():
            if legacy.read_bytes() == target.read_bytes():
                legacy.unlink(missing_ok=True)
                continue
            target = internal / f"legacy_{name}"
        if target.exists() and target.is_dir():
            target = internal / f"legacy_{name}"
        shutil.move(str(legacy), str(target))
    for name in ("附件", "资料"):
        legacy = task_dir / name
        if legacy.is_dir():
            _merge_directory(legacy, internal / name)
    hide_path(internal)
    return internal


def migrate_group_layout(group_root: Path) -> Path:
    internal = group_internal_dir(group_root)
    internal.mkdir(parents=True, exist_ok=True)
    old_schedule = group_root / "_日程"
    new_schedule = schedule_internal_dir(group_root)
    if old_schedule.is_dir():
        _merge_directory(old_schedule, new_schedule)
    old_runs = group_root / "_运行记录"
    new_runs = runs_internal_dir(group_root)
    if old_runs.is_dir():
        _merge_directory(old_runs, new_runs)
    old_index = group_root / "交付索引.md"
    if old_index.is_file():
        target = internal / old_index.name
        if target.exists():
            target = internal / "legacy_交付索引.md"
        shutil.move(str(old_index), str(target))
    hide_path(internal)
    return internal
