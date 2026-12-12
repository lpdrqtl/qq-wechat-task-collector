from __future__ import annotations

import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .runtime import RuntimeErrorWithHint, runtime_status
from .util import now_iso, read_json, write_json

UIN_RE = re.compile(r"(?<!\d)([1-9]\d{4,11})(?!\d)")
LOGIN_LOG_RE = re.compile(r"(?:self_id[\"']?\s*[:=]\s*[\"']?)(\d{5,12})", re.I)
QQ_CONFIG_RE = re.compile(r"^(?:napcat|onebot11|napcat_protocol)_(\d{5,12})\.json$", re.I)
COMMON_QQ_PATHS = (
    Path(r"C:\Program Files\Tencent\QQNT\QQ.exe"),
    Path(r"C:\Program Files (x86)\Tencent\QQNT\QQ.exe"),
)


def _run_hidden(args: list[str], timeout: int = 15) -> subprocess.CompletedProcess:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
        creationflags=flags,
    )


def qce_dir(config: dict[str, Any]) -> Path:
    return Path(runtime_status(config)["qce_dir"])


def _qce_config_dir(config: dict[str, Any]) -> Path:
    return qce_dir(config) / "config"


def detect_qq_path(config: dict[str, Any]) -> Path | None:
    configured = str((config.get("qce") or {}).get("qq_path") or "").strip()
    if configured and Path(configured).is_file():
        return Path(configured)
    saved = _qce_config_dir(config) / "qq_path.txt"
    if saved.is_file():
        try:
            text = saved.read_text(encoding="utf-8-sig").strip().strip('"')
            if text and Path(text).is_file():
                return Path(text)
        except OSError:
            pass
    try:
        import winreg

        for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            for subkey in (
                r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\QQ",
                r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\QQ",
            ):
                try:
                    with winreg.OpenKey(root, subkey) as key:
                        value, _ = winreg.QueryValueEx(key, "UninstallString")
                except OSError:
                    continue
                candidate = Path(str(value).strip().strip('"')).parent / "QQ.exe"
                if candidate.is_file():
                    return candidate
    except Exception:
        pass
    local = os.environ.get("LOCALAPPDATA", "")
    candidates = list(COMMON_QQ_PATHS)
    if local:
        candidates.insert(2, Path(local) / "Programs" / "Tencent" / "QQNT" / "QQ.exe")
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def qq_version_info(qq_path: Path | None) -> dict[str, Any]:
    if not qq_path or not qq_path.is_file():
        return {"version": "", "build_version": "", "package_json": ""}
    candidates: list[Path] = []
    direct = qq_path.parent / "resources" / "app" / "package.json"
    if direct.is_file():
        candidates.append(direct)
    versions = qq_path.parent / "versions"
    if versions.is_dir():
        candidates.extend(
            sorted(versions.glob("*/resources/app/package.json"), reverse=True)
        )
    for package in candidates:
        try:
            data = json.loads(package.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            continue
        return {
            "version": str(data.get("version") or ""),
            "build_version": str(data.get("buildVersion") or ""),
            "package_json": str(package),
        }
    return {"version": "", "build_version": "", "package_json": ""}


def qq_processes() -> list[dict[str, Any]]:
    try:
        completed = _run_hidden(["tasklist", "/FI", "IMAGENAME eq QQ.exe", "/FO", "CSV", "/NH"])
    except (OSError, subprocess.TimeoutExpired):
        return []
    processes: list[dict[str, Any]] = []
    for line in completed.stdout.splitlines():
        parts = [item.strip('"') for item in line.strip().split('","')]
        if len(parts) < 2 or parts[0].casefold() != "qq.exe":
            continue
        try:
            processes.append({"pid": int(parts[1]), "name": parts[0]})
        except ValueError:
            continue
    return processes


def qq_process_command_lines() -> list[str]:
    if os.name != "nt":
        return []
    command = (
        "Get-CimInstance Win32_Process -Filter \"Name='QQ.exe'\" "
        "| Select-Object -ExpandProperty CommandLine"
    )
    try:
        completed = _run_hidden(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
            timeout=12,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [line.strip() for line in completed.stdout.splitlines() if line.strip()]


def qq_data_roots(config: dict[str, Any]) -> list[Path]:
    roots: list[Path] = []
    configured = str((config.get("qce") or {}).get("qq_data_dir") or "").strip()
    if configured:
        roots.append(Path(configured).expanduser())
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    appdata = Path(os.environ.get("APPDATA", ""))
    localappdata = Path(os.environ.get("LOCALAPPDATA", ""))
    roots.extend([
        home / "Documents" / "Tencent Files",
        appdata / "Tencent" / "QQ",
        appdata / "Tencent" / "QQNT",
        localappdata / "Tencent" / "QQNT",
    ])
    for drive in ("C:", "D:", "E:"):
        roots.append(Path(drive + "/Tencent Files"))
        roots.append(Path(drive + "/qq文件"))
    unique: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        try:
            key = str(root.resolve()).casefold()
        except OSError:
            continue
        if key in seen or not root.is_dir():
            continue
        seen.add(key)
        unique.append(root)
    return unique

def _add_candidate(
    found: dict[str, dict[str, Any]],
    uin: str,
    source: str,
    weight: int,
    mtime: float = 0.0,
) -> None:
    uin = str(uin or "").strip()
    if not UIN_RE.fullmatch(uin):
        return
    current = found.get(uin)
    item = {"uin": uin, "source": source, "weight": weight, "mtime": mtime}
    if current is None or (weight, mtime) > (current["weight"], current["mtime"]):
        found[uin] = item


def _scan_qq_data_dirs(config: dict[str, Any], found: dict[str, dict[str, Any]]) -> None:
    for root in qq_data_roots(config):
        try:
            children = list(root.iterdir())
        except OSError:
            continue
        for child in children:
            if not child.is_dir() or not UIN_RE.fullmatch(child.name):
                continue
            try:
                mtime = child.stat().st_mtime
            except OSError:
                mtime = 0.0
            _add_candidate(found, child.name, f"qq_data:{root}", 60, mtime)
        nested = root / "nt_qq"
        if nested.is_dir():
            try:
                for child in nested.iterdir():
                    if child.is_dir() and UIN_RE.fullmatch(child.name):
                        _add_candidate(found, child.name, f"qq_data:{nested}", 62, child.stat().st_mtime)
            except OSError:
                pass


def _scan_qce_configs(config: dict[str, Any], found: dict[str, dict[str, Any]]) -> None:
    directory = _qce_config_dir(config)
    if not directory.is_dir():
        return
    for path in directory.glob("*.json"):
        match = QQ_CONFIG_RE.match(path.name)
        if not match:
            continue
        try:
            mtime = path.stat().st_mtime
        except OSError:
            mtime = 0.0
        _add_candidate(found, match.group(1), f"qce_config:{path.name}", 82, mtime)


def _scan_qce_logs(config: dict[str, Any], found: dict[str, dict[str, Any]]) -> None:
    directory = qce_dir(config) / "logs"
    if not directory.is_dir():
        return
    logs = sorted(directory.glob("*.log"), key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True)[:4]
    for path in logs:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")[-2_000_000:]
            mtime = path.stat().st_mtime
        except OSError:
            continue
        for match in LOGIN_LOG_RE.finditer(text):
            _add_candidate(found, match.group(1), f"qce_log:{path.name}", 70, mtime)


def qq_uin_candidates(config: dict[str, Any]) -> list[dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    configured = str((config.get("qce") or {}).get("qq_uin") or "").strip()
    if configured:
        _add_candidate(found, configured, "config:qce.qq_uin", 100, time.time())
    for env_name in ("QWTC_QQ_UIN", "NAPCAT_QUICK_ACCOUNT"):
        value = os.environ.get(env_name, "").strip()
        if value:
            _add_candidate(found, value, f"env:{env_name}", 95, time.time())
    _scan_qce_configs(config, found)
    _scan_qce_logs(config, found)
    for line in qq_process_command_lines():
        for match in re.finditer(r"(?:--uin|--account|-q)\s+(\d{5,12})", line, re.I):
            _add_candidate(found, match.group(1), "qq_process", 90, time.time())
    _scan_qq_data_dirs(config, found)
    items = sorted(found.values(), key=lambda item: (item["weight"], item["mtime"]), reverse=True)
    for item in items:
        item["mtime"] = round(float(item["mtime"]), 0)
    return items


def detect_qq_login(config: dict[str, Any]) -> dict[str, Any]:
    qq_path = detect_qq_path(config)
    version = qq_version_info(qq_path)
    processes = qq_processes()
    candidates = qq_uin_candidates(config)
    chosen = candidates[0] if candidates else {}
    return {
        "ok": True,
        "qq_installed": bool(qq_path),
        "qq_path": str(qq_path) if qq_path else "",
        "qq_version": version.get("version", ""),
        "qq_build": version.get("build_version", ""),
        "qq_package_json": version.get("package_json", ""),
        "qq_running": bool(processes),
        "qq_pids": [item["pid"] for item in processes],
        "uin": chosen.get("uin", ""),
        "uin_source": chosen.get("source", ""),
        "candidates": candidates[:8],
        "quick_login_ready": bool(qq_path and chosen),
        "checked_at": now_iso(),
    }


def stop_qq(timeout_seconds: int = 12) -> dict[str, Any]:
    before = qq_processes()
    if not before:
        return {"stopped": False, "reason": "not_running", "pids": []}
    _run_hidden(["taskkill", "/IM", "QQ.exe", "/T"], timeout=15)
    deadline = time.monotonic() + max(3, timeout_seconds // 2)
    while time.monotonic() < deadline and qq_processes():
        time.sleep(0.5)
    forced = False
    if qq_processes():
        forced = True
        _run_hidden(["taskkill", "/IM", "QQ.exe", "/F", "/T"], timeout=15)
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline and qq_processes():
            time.sleep(0.5)
    remaining = qq_processes()
    return {
        "stopped": not remaining,
        "forced": forced,
        "before_pids": [item["pid"] for item in before],
        "remaining_pids": [item["pid"] for item in remaining],
    }


def ensure_qq_closed(config: dict[str, Any], *, restart: bool = True) -> dict[str, Any]:
    if not qq_processes():
        return {"stopped": False, "reason": "not_running"}
    if not restart:
        raise RuntimeErrorWithHint(
            "QQ 正在运行，而 NapCat 注入必须在 QQ 启动前完成。"
            "请先手动退出 QQ 后重试；若确需自动重启，显式使用 --restart-qq（会中断当前 QQ，不推荐）。"
        )
    result = stop_qq(int((config.get("qce") or {}).get("qq_stop_timeout_seconds", 12)))
    if not result.get("stopped"):
        raise RuntimeErrorWithHint(f"无法退出正在运行的 QQ：{result}")
    return result


def write_qce_autologin(config: dict[str, Any], uin: str) -> Path | None:
    if not uin:
        return None
    path = _qce_config_dir(config) / "webui.json"
    data = read_json(path, {}) or {}
    if not isinstance(data, dict):
        data = {}
    data["autoLoginAccount"] = str(uin)
    write_json(path, data)
    return path

def security_config_path() -> Path:
    override = os.environ.get("QCE_CONFIG_DIR", "").strip()
    if override:
        return Path(override).expanduser() / "security.json"
    return Path.home() / ".qq-chat-exporter" / "security.json"


def resolve_qce_token(config: dict[str, Any]) -> tuple[str, str]:
    qce = config.get("qce") or {}
    env_name = str(qce.get("token_env") or "QCE_ACCESS_TOKEN")
    env_token = os.environ.get(env_name, "").strip()
    if env_token:
        return env_token, f"env:{env_name}"
    if qce.get("auto_token", True):
        path = security_config_path()
        data = read_json(path, {}) or {}
        token = str(data.get("accessToken") or "").strip() if isinstance(data, dict) else ""
        if token:
            os.environ[env_name] = token
            return token, f"security:{path}"
    return "", "missing"


def qce_health(config: dict[str, Any], timeout: int = 5) -> dict[str, Any]:
    qce = config.get("qce") or {}
    base_url = str(qce.get("base_url") or "http://127.0.0.1:40653").rstrip("/")
    last_error = ""
    for path in ("/health", "/api/health"):
        try:
            request = urllib.request.Request(
                base_url + path,
                headers={"Accept": "application/json", "User-Agent": "AStudio-QQWeChatTaskCollector/1.0"},
            )
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = response.read().decode("utf-8", errors="replace")[:1000]
                return {
                    "ok": 200 <= response.status < 300,
                    "status": response.status,
                    "url": base_url + path,
                    "body": body,
                }
        except urllib.error.HTTPError as exc:
            last_error = f"HTTP {exc.code}"
            if exc.code not in (404, 405):
                return {"ok": False, "status": exc.code, "url": base_url + path, "error": last_error}
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            last_error = str(exc)
    return {"ok": False, "status": 0, "url": base_url, "error": last_error}


def _qce_json_request(
    config: dict[str, Any],
    path: str,
    token: str,
    *,
    timeout: int | None = None,
) -> tuple[int, Any]:
    qce = config.get("qce") or {}
    base_url = str(qce.get("base_url") or "http://127.0.0.1:40653").rstrip("/")
    request = urllib.request.Request(
        base_url + path,
        headers={
            "Accept": "application/json",
            "User-Agent": "AStudio-QQWeChatTaskCollector/1.0",
            "X-Access-Token": token,
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout or int(qce.get("timeout_seconds", 30))) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        try:
            body = json.loads(detail)
        except json.JSONDecodeError:
            body = {"error": detail[:500]}
        return exc.code, body


def qce_login_state(config: dict[str, Any], timeout: int = 8) -> dict[str, Any]:
    token, source = resolve_qce_token(config)
    if not token:
        return {"logged_in": False, "reason": "missing_token", "token_source": source}
    try:
        status, body = _qce_json_request(config, "/api/groups?page=1&limit=5", token, timeout=timeout)
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        return {"logged_in": False, "reason": "not_running", "error": str(exc), "token_source": source}
    if status in (401, 403):
        return {"logged_in": False, "reason": "token_rejected", "status": status, "token_source": source}
    if status == 503:
        return {"logged_in": False, "reason": "standalone_mode", "status": status, "token_source": source}
    if not 200 <= status < 300:
        return {"logged_in": False, "reason": "http_error", "status": status, "body": body, "token_source": source}
    data = body.get("data", body.get("result", body)) if isinstance(body, dict) else body
    groups = data.get("groups", data.get("groupList", data)) if isinstance(data, dict) else data
    if isinstance(groups, dict):
        groups = groups.get("list") or groups.get("items") or []
    count = len(groups) if isinstance(groups, list) else 0
    return {"logged_in": True, "group_count": count, "token_source": source}


def qce_log_tail(config: dict[str, Any], lines: int = 120) -> str:
    directory = qce_dir(config) / "logs"
    if not directory.is_dir():
        return ""
    logs = sorted(directory.glob("*.log"), key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True)
    if not logs:
        return ""
    try:
        return "\n".join(logs[0].read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
    except OSError:
        return ""


def wait_for_qce(config: dict[str, Any], *, timeout_seconds: int = 60, poll_seconds: float = 2.0) -> dict[str, Any]:
    deadline = time.monotonic() + max(5, timeout_seconds)
    health: dict[str, Any] = {}
    login: dict[str, Any] = {}
    while time.monotonic() < deadline:
        health = qce_health(config)
        if health.get("ok"):
            login = qce_login_state(config)
            if login.get("logged_in"):
                return {"ready": True, "logged_in": True, "health": health, "login": login, "log_tail": qce_log_tail(config, 40)}
        time.sleep(max(0.5, poll_seconds))
    tail = qce_log_tail(config)
    login_failed = "快速登录失败" in tail or "快速登录错误" in tail or "快速登录异常" in tail
    qr_required = "二维码登录" in tail or "扫码" in tail or login_failed
    return {
        "ready": bool(health.get("ok")),
        "logged_in": False,
        "login_mode": "qr_required" if qr_required else "unknown",
        "health": health,
        "login": login,
        "log_tail": tail[-4000:],
    }


def stop_qce(config: dict[str, Any]) -> dict[str, Any]:
    directory = qce_dir(config)
    processes = []
    for image in ("qce-server.exe", "NapCatWinBootMain.exe"):
        try:
            completed = _run_hidden(["tasklist", "/FI", f"IMAGENAME eq {image}", "/FO", "CSV", "/NH"])
        except (OSError, subprocess.TimeoutExpired):
            continue
        for line in completed.stdout.splitlines():
            parts = [item.strip('"') for item in line.strip().split('","')]
            if len(parts) >= 2 and parts[0].casefold() == image.casefold():
                try:
                    processes.append({"image": image, "pid": int(parts[1])})
                except ValueError:
                    pass
    for item in processes:
        _run_hidden(["taskkill", "/PID", str(item["pid"]), "/F", "/T"], timeout=15)
    return {"ok": True, "stopped": processes, "qce_dir": str(directory)}


