from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path
from typing import Any

from .qq_login import (
    detect_qq_login,
    ensure_qq_closed,
    qce_dir,
    qce_health,
    qce_login_state,
    qq_processes,
)
from .runtime import PLUGIN_ROOT, RuntimeErrorWithHint, runtime_root
from .util import now_iso, read_json, sha256_file, write_json

V8_MANIFEST = PLUGIN_ROOT / "vendor" / "snowcat-v8.json"
LOCAL_V8_DIR = PLUGIN_ROOT / "vendor" / "snowcat-v8"
MARKER_NAME = ".gtm-v8-installed.json"
PLUGIN_DIR_NAME = "snowcat-plugin-qce"


def v8_manifest() -> dict[str, Any]:
    data = read_json(V8_MANIFEST, {})
    if not data or not data.get("files"):
        raise RuntimeErrorWithHint(f"V8 兼容层清单缺失：{V8_MANIFEST}")
    return data


def v8_runtime_dir(config: dict[str, Any]) -> Path:
    return runtime_root(config) / "snowcat-v8"


def _download(url: str, destination: Path, timeout: int = 120) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": "AStudio-QQWeChatTaskCollector/1.0"})
    with urllib.request.urlopen(request, timeout=timeout) as response, destination.open("wb") as handle:
        shutil.copyfileobj(response, handle)


def _verify(path: Path, expected: str, size: int | None = None) -> None:
    if not path.is_file():
        raise RuntimeErrorWithHint(f"V8 文件缺失：{path}")
    if size is not None and path.stat().st_size != int(size):
        raise RuntimeErrorWithHint(f"V8 文件大小不匹配：{path}")
    digest = sha256_file(path)
    if digest.casefold() != str(expected).casefold():
        raise RuntimeErrorWithHint(f"V8 文件 SHA-256 不匹配：{path}")


def ensure_v8_runtime(
    config: dict[str, Any],
    *,
    force: bool = False,
    source_dir: Path | None = None,
    allow_download: bool = True,
) -> dict[str, Any]:
    manifest = v8_manifest()
    target = v8_runtime_dir(config)
    target.mkdir(parents=True, exist_ok=True)
    sources = []
    if source_dir:
        sources.append(Path(source_dir))
    sources.append(LOCAL_V8_DIR)
    installed = []
    for item in manifest["files"]:
        name = str(item["name"])
        destination = target / name
        valid = False
        if destination.is_file() and not force:
            try:
                _verify(destination, item["sha256"], item.get("size"))
                valid = True
            except RuntimeErrorWithHint:
                valid = False
        if valid:
            installed.append({"name": name, "source": "existing", "path": str(destination)})
            continue
        copied = False
        for source in sources:
            candidate = source / name
            if candidate.is_file():
                shutil.copy2(candidate, destination)
                _verify(destination, item["sha256"], item.get("size"))
                installed.append({"name": name, "source": str(candidate), "path": str(destination)})
                copied = True
                break
        if copied:
            continue
        if not allow_download:
            raise RuntimeErrorWithHint(f"缺少 V8 文件 {name}，且未允许联网下载")
        _download(str(item["url"]), destination)
        _verify(destination, item["sha256"], item.get("size"))
        installed.append({"name": name, "source": item["url"], "path": str(destination)})
    write_json(target / ".ready.json", {
        "schema_version": 1,
        "adapter": "snowcat-v8",
        "version": manifest.get("version"),
        "installed_at": now_iso(),
        "files": installed,
    })
    return {"ok": True, "runtime_dir": str(target), "files": installed}


def find_app_dir(qq_root: Path) -> Path:
    versions = qq_root / "versions"
    if versions.is_dir():
        candidates = sorted(
            versions.glob("*/resources/app/package.json"),
            key=lambda item: item.parent.parent.parent.name,
            reverse=True,
        )
        if candidates:
            return candidates[0].parent
    flat = qq_root / "resources" / "app" / "package.json"
    if flat.is_file():
        return flat.parent
    raise RuntimeErrorWithHint(f"找不到 QQ 的 resources/app 目录：{qq_root}")


def _backup_once(path: Path, backup: Path) -> bool:
    if path.exists() and not backup.exists():
        backup.parent.mkdir(parents=True, exist_ok=True)
        if path.is_dir():
            shutil.copytree(path, backup)
        else:
            shutil.copy2(path, backup)
        return True
    return False


def _copy_file(source: Path, destination: Path) -> None:
    if not source.is_file():
        raise RuntimeErrorWithHint(f"V8 源文件缺失：{source}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)


def install_v8_to_qq(
    config: dict[str, Any],
    *,
    force_runtime: bool = False,
    source_dir: Path | None = None,
) -> dict[str, Any]:
    manifest = v8_manifest()
    runtime = ensure_v8_runtime(config, force=force_runtime, source_dir=source_dir)
    login = detect_qq_login(config)
    if not login.get("qq_installed"):
        raise RuntimeErrorWithHint("未找到 QQ 安装；请先安装最新 QQ 电脑版")
    qq_path = Path(login["qq_path"])
    qq_root = qq_path.parent
    app_dir = find_app_dir(qq_root)
    marker_path = qq_root / MARKER_NAME
    previous = read_json(marker_path, {}) or {}
    created: list[str] = list(previous.get("created") or [])
    backups: list[dict[str, str]] = list(previous.get("backups") or [])
    renamed: list[dict[str, str]] = list(previous.get("renamed") or [])

    def record_created(path: Path) -> None:
        text = str(path)
        if text not in created:
            created.append(text)

    def record_backup(original: Path, backup: Path) -> None:
        if _backup_once(original, backup):
            item = {"original": str(original), "backup": str(backup)}
            if item not in backups:
                backups.append(item)

    runtime_dir = Path(runtime["runtime_dir"])

    def install_file(source: Path, destination: Path, backup_suffix: str = ".gtm-orig") -> None:
        existed = destination.exists()
        if existed:
            record_backup(destination, destination.with_name(destination.name + backup_suffix))
        _copy_file(source, destination)
        if not existed:
            record_created(destination)

    install_file(runtime_dir / "winmm-v8.dll", qq_root / "winmm.dll")
    install_file(runtime_dir / "snowcat-boot.js", qq_root / "snowcat-boot.js")
    install_file(runtime_dir / "napcat.mjs", qq_root / "napcat.mjs")

    qce_root = qce_dir(config)
    node_modules = qq_root / "node_modules"
    if not node_modules.is_dir():
        shutil.copytree(qce_root / "node_modules", node_modules)
        record_created(node_modules)
    else:
        shutil.copytree(qce_root / "node_modules", node_modules, dirs_exist_ok=True)

    install_file(qce_root / "qce-server.exe", qq_root / "qce-server.exe")

    plugin_source = qce_root / "plugins" / "napcat-plugin-qce"
    plugin_target = qq_root / "plugins" / PLUGIN_DIR_NAME
    plugin_existed = plugin_target.is_dir()
    if plugin_existed:
        record_backup(plugin_target, plugin_target.with_name(plugin_target.name + ".gtm-orig"))
    else:
        record_created(plugin_target)
    shutil.copytree(plugin_source, plugin_target, dirs_exist_ok=True)
    package_json = plugin_target / "package.json"
    package = read_json(package_json, {}) or {}
    package["name"] = PLUGIN_DIR_NAME
    write_json(package_json, package)

    config_dir = qq_root / "config"
    config_dir.mkdir(parents=True, exist_ok=True)
    plugins_json = config_dir / "plugins.json"
    plugins_existed = plugins_json.exists()
    if plugins_existed:
        record_backup(plugins_json, config_dir / "plugins.json.gtm-orig")
    else:
        record_created(plugins_json)
    plugins = read_json(plugins_json, {}) or {}
    if not isinstance(plugins, dict):
        plugins = {}
    plugins[PLUGIN_DIR_NAME] = True
    write_json(plugins_json, plugins)

    package_orig = app_dir / "package.json.gtm-orig"
    if package_orig.is_file():
        shutil.copy2(package_orig, app_dir / "package.json")
    load_napcat = app_dir / "loadNapCat.js"
    if load_napcat.is_file():
        try:
            text = load_napcat.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        if "napcat.mjs" in text:
            load_napcat.unlink(missing_ok=True)

    for name in ("dbghelp.dll", "dbgeng.dll"):
        original = app_dir / name
        disabled = app_dir / f"{name}.disabled"
        if original.is_file() and not disabled.is_file():
            original.rename(disabled)
            renamed.append({"original": str(original), "disabled": str(disabled)})

    marker = {
        "schema_version": 1,
        "adapter": "snowcat-v8",
        "version": manifest.get("version"),
        "installed_at": now_iso(),
        "qq_path": str(qq_path),
        "qq_root": str(qq_root),
        "app_dir": str(app_dir),
        "qq_version": login.get("qq_version", ""),
        "created": created,
        "backups": backups,
        "renamed": renamed,
    }
    write_json(marker_path, marker)
    return {
        "ok": True,
        "adapter": "snowcat-v8",
        "qq_path": str(qq_path),
        "qq_root": str(qq_root),
        "app_dir": str(app_dir),
        "qq_version": login.get("qq_version", ""),
        "runtime_dir": str(runtime_dir),
        "plugin_dir": str(plugin_target),
        "marker": str(marker_path),
        "created_count": len(created),
        "backup_count": len(backups),
    }


def v8_status(config: dict[str, Any]) -> dict[str, Any]:
    login = detect_qq_login(config)
    qq_path = Path(login["qq_path"]) if login.get("qq_installed") else None
    qq_root = qq_path.parent if qq_path else None
    checks: dict[str, bool] = {}
    if qq_root:
        checks = {
            "winmm": (qq_root / "winmm.dll").is_file(),
            "boot": (qq_root / "snowcat-boot.js").is_file(),
            "napcat": (qq_root / "napcat.mjs").is_file(),
            "qce_server": (qq_root / "qce-server.exe").is_file(),
            "qce_plugin": (qq_root / "plugins" / PLUGIN_DIR_NAME / "package.json").is_file(),
            "express": (qq_root / "node_modules" / "express" / "package.json").is_file(),
            "plugins_config": (qq_root / "config" / "plugins.json").is_file(),
            "marker": (qq_root / MARKER_NAME).is_file(),
        }
    health = qce_health(config)
    login_state = qce_login_state(config) if health.get("ok") else {"logged_in": False, "reason": "not_running"}
    return {
        "ok": True,
        "adapter": "snowcat-v8",
        "qq": login,
        "checks": checks,
        "installed": all(checks.values()) if checks else False,
        "health": health,
        "login": login_state,
        "log": str(qq_root / "nc-boot.log") if qq_root else "",
    }


def start_v8(
    config: dict[str, Any],
    *,
    uin: str = "",
    timeout_seconds: int = 60,
) -> dict[str, Any]:
    install = install_v8_to_qq(config)
    login = detect_qq_login(config)
    account = str(uin or login.get("uin") or "").strip()
    if not account:
        raise RuntimeErrorWithHint(
            "未检测到 QQ 登录账号。请先在 QQ 电脑版登录一次，或在设置中填写 QQ 号。"
        )
    if qq_processes():
        ensure_qq_closed(config, restart=True)
    qq_path = Path(login["qq_path"])
    qq_root = qq_path.parent
    args = [str(qq_path), "--enable-logging", "-q", account]
    flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    process = subprocess.Popen(
        args,
        cwd=str(qq_root),
        close_fds=True,
        creationflags=flags,
    )
    from .qq_login import wait_for_qce

    state = wait_for_qce(config, timeout_seconds=max(8, timeout_seconds))
    boot_log = qq_root / "nc-boot.log"
    log_text = ""
    if boot_log.is_file():
        try:
            log_text = "\n".join(boot_log.read_text(encoding="utf-8", errors="replace").splitlines()[-40:])
        except OSError:
            pass
    return {
        "ok": True,
        "adapter": "snowcat-v8",
        "pid": process.pid,
        "uin": account,
        "qq_path": str(qq_path),
        "qq_version": login.get("qq_version", ""),
        "install": install,
        "health": state.get("health"),
        "login": state.get("login"),
        "logged_in": bool(state.get("logged_in")),
        "login_mode": "quick" if state.get("logged_in") else state.get("login_mode", "unknown"),
        "qce_url": "http://localhost:40653/qce",
        "boot_log": str(boot_log),
        "boot_log_tail": log_text,
        "warning": "V8 会侧加载到 QQ；正常使用 QQ 前必须运行 exporters restore-qq，否则可能 EPIPE。",
        "note": (
            "已通过 V8 兼容通道用本机 QQ 登录态快速登录，无需扫码。"
            if state.get("logged_in")
            else "V8 通道已启动，但尚未确认 QCE 登录；请查看 boot_log 或 QCE 面板。"
        ),
    }


def restore_qq(config: dict[str, Any]) -> dict[str, Any]:
    login = detect_qq_login(config)
    if not login.get("qq_installed"):
        raise RuntimeErrorWithHint("未找到 QQ 安装")
    qq_root = Path(login["qq_path"]).parent
    marker_path = qq_root / MARKER_NAME
    marker = read_json(marker_path, {}) or {}
    if not marker:
        return {"ok": True, "restored": False, "message": "没有 V8 安装标记，未执行恢复"}
    if qq_processes():
        ensure_qq_closed(config, restart=True)
    restored: list[str] = []
    for item in marker.get("backups") or []:
        original = Path(item["original"])
        backup = Path(item["backup"])
        if backup.exists():
            if original.is_dir():
                shutil.rmtree(original, ignore_errors=True)
            elif original.exists():
                original.unlink()
            if backup.is_dir():
                shutil.copytree(backup, original)
            else:
                shutil.copy2(backup, original)
            restored.append(str(original))
    for item in marker.get("renamed") or []:
        original = Path(item["original"])
        disabled = Path(item["disabled"])
        if disabled.exists() and not original.exists():
            disabled.rename(original)
            restored.append(str(original))
    for text in reversed(marker.get("created") or []):
        path = Path(text)
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        elif path.exists():
            path.unlink(missing_ok=True)
    marker_path.unlink(missing_ok=True)
    return {"ok": True, "restored": True, "items": restored, "qq_root": str(qq_root)}

