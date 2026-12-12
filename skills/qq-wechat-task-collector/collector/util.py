from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Iterable
from zoneinfo import ZoneInfo

SCHEMA_VERSION = 2
DEFAULT_TZ = "Asia/Shanghai"
RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def tzinfo(name: str = DEFAULT_TZ) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except Exception:
        return ZoneInfo(DEFAULT_TZ)


def now_iso(tz_name: str = DEFAULT_TZ) -> str:
    return datetime.now(tzinfo(tz_name)).isoformat(timespec="seconds")


def parse_date(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y%m%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    return None


def parse_datetime(value: Any, tz_name: str = DEFAULT_TZ) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=tzinfo(tz_name))
    if isinstance(value, (int, float)):
        seconds = float(value)
        if seconds > 10_000_000_000:
            seconds /= 1000.0
        return datetime.fromtimestamp(seconds, tz=tzinfo(tz_name))
    text = str(value).strip()
    if text.isdigit():
        return parse_datetime(int(text), tz_name)
    normalized = text.replace("Z", "+00:00").replace("/", "-")
    try:
        parsed = datetime.fromisoformat(normalized)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=tzinfo(tz_name))
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y年%m月%d日 %H:%M:%S"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=tzinfo(tz_name))
        except ValueError:
            pass
    return None


def safe_name(value: str, max_len: int = 60, fallback: str = "未命名") -> str:
    text = str(value or "").strip()
    text = re.sub(r"[<>:\"/\\|?*\x00-\x1f]", "_", text)
    text = re.sub(r"\s+", " ", text).strip(" .")
    text = text[:max_len].rstrip(" ._")
    if not text:
        text = fallback
    if text.upper() in RESERVED_NAMES:
        text = f"_{text}"
    return text


def local_file_uri(path: str | Path) -> str:
    return Path(path).expanduser().resolve().as_uri()


def markdown_file_link(label: str, path: str | Path) -> str:
    safe_label = str(label).replace("[", "\\[").replace("]", "\\]")
    return f"[{safe_label}]({local_file_uri(path)})"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    atomic_write_text(path, payload + "\n")


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def read_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    with path.open("r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def default_home() -> Path:
    override = os.environ.get("QWTC_HOME", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home())
        return Path(base) / "AStudio" / "qq-wechat-task-collector"
    return Path.home() / ".local" / "share" / "qq-wechat-task-collector"


def default_config_path() -> Path:
    return default_home() / "config.json"


def default_config() -> dict[str, Any]:
    task_root = Path.home() / "AStudioTasks"
    return {
        "schema_version": 2,
        "timezone": DEFAULT_TZ,
        "task_root": str(task_root),
        "default_prep_days": 7,
        "default_range": "last30d",
        "exporters": {
            "runtime_root": "",
            "auto_install": True,
            "qce": {"mode": "bundled", "launch": True},
            "wechat": {"mode": "bundled"},
        },
        "qce": {
            "base_url": "http://127.0.0.1:40653",
            "token_env": "QCE_ACCESS_TOKEN",
            "chat_type": 2,
            "timeout_seconds": 30,
            "startup_timeout_seconds": 60,
            "auto_token": True,
            "auto_start": True,
            "restart_qq": False,
            "adapter": "framework",
            "v8_auto_install": False,
            "qq_uin": "",
            "qq_path": "",
            "qq_data_dir": "",
            "qq_stop_timeout_seconds": 12,
        },
        "wechat": {
            "python": "",
            "db_dir": "",
            "export_dir": "",
            "export_files": True,
            "export_images": False,
            "export_voices": False,
            "export_videos": False,
            "transcribe_voices": False,
            "timeout_seconds": 1800,
        },
        "pdf": {
            "enabled": True,
            "theme": "warm-academic",
            "author": "QQ微信任务搜集器",
            "watermark": "",
            "include_task_pdfs": True,
            "create_delivery_index": True,
            "page_size": "A4",
            "toc": True,
        },
        "export_presets": [],
        "download": {
            "max_file_mb": 50,
            "allow_external": False,
            "allowed_hosts": [],
        },
        "privacy": {
            "retain_raw_export": False,
            "redact_phone": True,
        },
    }


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = dict(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def load_config(path: Path | None = None) -> dict[str, Any]:
    target = Path(path).expanduser().resolve() if path else default_config_path()
    data = read_json(target, {}) or {}
    config = deep_merge(default_config(), data)
    config["schema_version"] = SCHEMA_VERSION
    config["_config_path"] = str(target)
    config["task_root"] = str(Path(config["task_root"]).expanduser().resolve())
    return config


def save_config(config: dict[str, Any], path: Path | None = None) -> Path:
    target = Path(path).expanduser().resolve() if path else Path(config.get("_config_path") or default_config_path())
    clean = {k: v for k, v in config.items() if not k.startswith("_")}
    write_json(target, clean)
    return target


def find_preset(config: dict[str, Any], alias: str) -> dict[str, Any]:
    needle = str(alias or "").strip().casefold()
    for preset in config.get("export_presets", []):
        values = {str(preset.get("alias", "")).casefold(), str(preset.get("group_name", "")).casefold()}
        if needle and needle in values:
            return preset
    raise ValueError(f"未找到群聊预设：{alias}。先运行 presets add。")


def resolve_within(path: Path, root: Path, *, create: bool = False) -> Path:
    root = root.expanduser().resolve()
    candidate = path.expanduser().resolve()
    if create:
        candidate.mkdir(parents=True, exist_ok=True)
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"路径越界：{candidate} 不在允许根目录 {root} 内") from exc
    return candidate


def date_range(start: date, end: date) -> tuple[datetime, datetime]:
    if end < start:
        raise ValueError("结束日期不能早于开始日期")
    tz = tzinfo()
    return (
        datetime.combine(start, time.min, tzinfo=tz),
        datetime.combine(end + timedelta(days=1), time.min, tzinfo=tz),
    )


def clip_text(text: str, limit: int = 500) -> str:
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    return clean if len(clean) <= limit else clean[: limit - 1] + "…"


def unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    for index in range(2, 10000):
        candidate = path.with_name(f"{path.stem}_{index}{path.suffix}")
        if not candidate.exists():
            return candidate
    raise RuntimeError(f"无法分配唯一路径：{path}")
