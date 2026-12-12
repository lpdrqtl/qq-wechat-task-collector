from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .qq_login import detect_qq_login, qq_data_roots
from .runtime import (
    _find_wechat_python,
    _wechat_imports_ok,
    ensure_framework_runtime,
    ensure_pdf_runtime,
    ensure_runtime,
    ensure_wechat_runtime,
    runtime_status,
)
from .util import default_config, default_config_path, load_config, now_iso, save_config

WECHAT_DATA_NAMES = ("xwechat_files", "WeChat Files", "xwechat_files_data", "WeChatData")
WECHAT_EXE_NAMES = ("Weixin.exe", "WeChat.exe")


def _existing_wechat_paths() -> list[Path]:
    candidates: list[Path] = []
    program_files = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    program_files_x86 = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
    local = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
    for root in (program_files, program_files_x86, local / "Programs"):
        for vendor in ("Tencent", "Tencent/Weixin", "Tencent/WeChat"):
            for name in WECHAT_EXE_NAMES:
                candidates.append(root / vendor / name)
    seen: set[str] = set()
    result: list[Path] = []
    for path in candidates:
        try:
            key = str(path.resolve()).casefold()
        except OSError:
            continue
        if key not in seen and path.is_file():
            result.append(path)
            seen.add(key)
    return result


def _wechat_registry_paths() -> list[Path]:
    if os.name != "nt":
        return []
    result: list[Path] = []
    try:
        import winreg

        keys = (
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\Weixin"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Weixin"),
            (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Weixin"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\WeChat"),
        )
        for root, subkey in keys:
            try:
                with winreg.OpenKey(root, subkey) as key:
                    values = {}
                    for name in ("DisplayIcon", "InstallLocation", "UninstallString"):
                        try:
                            values[name], _ = winreg.QueryValueEx(key, name)
                        except OSError:
                            pass
            except OSError:
                continue
            for name in ("DisplayIcon", "InstallLocation"):
                value = str(values.get(name) or "").strip().strip('"')
                if not value:
                    continue
                candidate = Path(value)
                if candidate.is_file() and candidate.name.casefold() in {item.casefold() for item in WECHAT_EXE_NAMES}:
                    result.append(candidate)
                elif candidate.is_dir():
                    for exe in WECHAT_EXE_NAMES:
                        if (candidate / exe).is_file():
                            result.append(candidate / exe)
    except Exception:
        pass
    return result


def detect_wechat() -> dict[str, Any]:
    paths = []
    for path in _wechat_registry_paths() + _existing_wechat_paths():
        if path.is_file() and str(path) not in {str(item) for item in paths}:
            paths.append(path)
    data_roots: list[Path] = []
    home = Path.home()
    for base in (
        home,
        home / "Documents",
        home / "AppData" / "Roaming" / "Tencent",
        home / "AppData" / "Local" / "Tencent",
    ):
        for name in WECHAT_DATA_NAMES:
            candidate = base / name
            if candidate.is_dir():
                data_roots.append(candidate)
    for drive in ("C:", "D:", "E:"):
        root = Path(drive + "\\")
        for name in WECHAT_DATA_NAMES:
            candidate = root / name
            if candidate.is_dir():
                data_roots.append(candidate)
    accounts: list[dict[str, Any]] = []
    seen_roots: set[str] = set()
    for root in data_roots:
        try:
            root_key = str(root.resolve()).casefold()
        except OSError:
            continue
        if root_key in seen_roots:
            continue
        seen_roots.add(root_key)
        try:
            children = [child for child in root.iterdir() if child.is_dir()]
        except OSError:
            continue
        for child in children:
            storage = child / "db_storage"
            if not storage.is_dir():
                continue
            try:
                mtime = storage.stat().st_mtime
            except OSError:
                mtime = 0.0
            accounts.append({
                "root": str(root),
                "db_dir": str(root),
                "account": child.name,
                "account_dir": str(child),
                "db_storage": str(storage),
                "mtime": mtime,
            })
    accounts.sort(key=lambda item: item["mtime"], reverse=True)
    python = ""
    try:
        runtime = runtime_status({})
        candidate = Path(str(runtime.get("wechat_python") or ""))
        if candidate.is_file():
            python = str(candidate)
        else:
            python = str(_find_wechat_python())
    except Exception:
        python = ""
    return {
        "wechat_installed": bool(paths),
        "wechat_path": str(paths[0]) if paths else "",
        "wechat_paths": [str(path) for path in paths],
        "data_roots": [str(path) for path in data_roots],
        "accounts": accounts[:8],
        "db_dir": accounts[0]["db_dir"] if accounts else "",
        "account": accounts[0]["account"] if accounts else "",
        "python": python,
        "checked_at": now_iso(),
    }


def detect_environment() -> dict[str, Any]:
    qq = detect_qq_login({"qce": {}})
    return {"qq": qq, "wechat": detect_wechat(), "checked_at": now_iso()}


def _shortcut_paths() -> list[Path]:
    paths = []
    desktop = Path.home() / "Desktop"
    if desktop.is_dir():
        paths.append(desktop / "QQ微信任务搜集器.lnk")
    appdata = Path(os.environ.get("APPDATA", ""))
    start_menu = appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "QQ微信任务搜集器"
    if start_menu.parent.is_dir():
        paths.append(start_menu / "QQ微信任务搜集器.lnk")
    return paths


def create_shortcuts(plugin_root: Path) -> dict[str, Any]:
    if os.name != "nt":
        return {"ok": False, "reason": "shortcuts_only_on_windows"}
    launcher = plugin_root / "launch-settings.bat"
    icon = plugin_root / "assets" / "icon.png"
    if not launcher.is_file():
        return {"ok": False, "reason": f"missing launcher: {launcher}"}
    created = []
    for target in _shortcut_paths():
        target.parent.mkdir(parents=True, exist_ok=True)
        ps = f"""
$ws = New-Object -ComObject WScript.Shell
$s = $ws.CreateShortcut('{str(target).replace("'", "''")}')
$s.TargetPath = 'cmd.exe'
$s.Arguments = '/c ""{str(launcher).replace("'", "''")}""'
$s.WorkingDirectory = '{str(plugin_root).replace("'", "''")}'
$s.IconLocation = '{str(icon).replace("'", "''")}'
$s.Description = 'QQ微信任务搜集器 {__version__}'
$s.Save()
"""
        script = target.with_suffix(".ps1")
        script.write_text(ps, encoding="utf-8-sig")
        try:
            completed = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                capture_output=True,
                text=True,
                timeout=30,
            )
            if completed.returncode == 0 and target.is_file():
                created.append(str(target))
        finally:
            script.unlink(missing_ok=True)
    return {"ok": bool(created), "created": created}


def apply_detected_paths(config: dict[str, Any], task_root: Path | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    detected = detect_environment()
    if task_root is not None:
        config["task_root"] = str(task_root.expanduser().resolve())
    qq = detected["qq"]
    if qq.get("qq_path"):
        config.setdefault("qce", {})["qq_path"] = str(qq["qq_path"])
    if qq.get("uin"):
        config.setdefault("qce", {})["qq_uin"] = str(qq["uin"])
    uin_source = str(qq.get("uin_source") or "")
    if uin_source.startswith("qq_data:"):
        config.setdefault("qce", {})["qq_data_dir"] = uin_source.split(":", 1)[1]
    else:
        roots = qq_data_roots(config)
        if roots:
            config.setdefault("qce", {})["qq_data_dir"] = str(roots[0])
    wechat = detected["wechat"]
    if wechat.get("db_dir"):
        config.setdefault("wechat", {})["db_dir"] = str(wechat["db_dir"])
    if wechat.get("python"):
        candidate = Path(str(wechat["python"])).expanduser()
        # A bare 3.11/3.12 interpreter usually lacks the winsdk/Pillow stack.
        # Pin it only when imports already work; otherwise let exporters install
        # create the isolated runtime venv.
        config.setdefault("wechat", {})["python"] = (
            str(candidate) if candidate.is_file() and _wechat_imports_ok(candidate) else ""
        )
    if config.get("task_root"):
        config.setdefault("wechat", {})["export_dir"] = str(Path(config["task_root"]) / "wechat-export")
    qce = config.setdefault("qce", {})
    try:
        qq_build = int(str(qq.get("qq_build") or "0"))
    except ValueError:
        qq_build = 0
    # Native NapCat injection is rejected by QQ 9.9.37+. Framework mode
    # launches QQ through the upstream napi loader without editing QQ files.
    qce["adapter"] = "framework" if qq_build >= 54395 else "qce"
    qce["restart_qq"] = False
    qce["v8_auto_install"] = False
    qce["auto_token"] = True
    qce["auto_start"] = True
    return config, detected


def bootstrap(
    *,
    config_path: Path | None = None,
    task_root: str | None = None,
    install: bool = False,
    shortcuts: bool = False,
    plugin_root: Path | None = None,
) -> dict[str, Any]:
    target = Path(config_path).expanduser().resolve() if config_path else default_config_path()
    if target.exists():
        config = load_config(target)
    else:
        config = default_config()
        config["_config_path"] = str(target)
    root = Path(task_root).expanduser().resolve() if task_root else Path(config.get("task_root") or (Path.home() / "AStudioTasks"))
    config, detected = apply_detected_paths(config, root)
    root.mkdir(parents=True, exist_ok=True)
    saved = save_config(config, target)
    result: dict[str, Any] = {
        "ok": True,
        "config": str(saved),
        "task_root": str(root),
        "detected": detected,
        "settings": {key: value for key, value in config.items() if not key.startswith("_")},
    }
    if install:
        if str((config.get("qce") or {}).get("adapter") or "") == "framework":
            result["qce_framework"] = ensure_framework_runtime(config)
        else:
            result["qce_runtime"] = ensure_runtime(config)
        result["wechat_runtime"] = ensure_wechat_runtime(config)
        result["pdf_runtime"] = ensure_pdf_runtime(config)
    if shortcuts and plugin_root:
        result["shortcuts"] = create_shortcuts(plugin_root)
    return result
