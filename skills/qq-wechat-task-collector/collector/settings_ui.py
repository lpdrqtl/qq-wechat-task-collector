from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import __version__
from .bootstrap import bootstrap, detect_wechat
from .daterange import resolve_date_range
from .qq_login import detect_qq_login, qce_health, qce_login_state, resolve_qce_token
from .qq_v8 import v8_status
from .runtime import PLUGIN_ROOT, runtime_status
from .util import default_config_path, load_config, now_iso, save_config

_CLI_CANDIDATES = (
    PLUGIN_ROOT / "scripts" / "collector.py",
    PLUGIN_ROOT / "skills" / "qq-wechat-task-collector" / "scripts" / "collector.py",
)
CLI = next((path for path in _CLI_CANDIDATES if path.is_file()), _CLI_CANDIDATES[0])
HTML_FILE = Path(__file__).with_name("settings_ui.html")
JOBS: dict[str, dict[str, Any]] = {}
JOBS_LOCK = threading.Lock()


def _json_default(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f"not JSON serializable: {type(value)!r}")


def _latest_schedule(task_root: Path) -> str:
    if not task_root.is_dir():
        return ""
    candidates: list[Path] = []
    for pattern in (
        "**/.internal/schedule/日程安排.xlsx",
        "**/.internal/schedule/日程安排.md",
        "**/_日程/日程安排.xlsx",
        "**/_日程/日程安排.md",
    ):
        candidates.extend(task_root.glob(pattern))
    if not candidates:
        return ""
    return str(max(candidates, key=lambda item: item.stat().st_mtime))


def _latest_pdf(task_root: Path) -> str:
    if not task_root.is_dir():
        return ""
    candidates: list[Path] = []
    for pattern in (
        "**/日程总览.pdf",
        "**/.internal/schedule/日程总览.pdf",
        "**/.internal/schedule/日程安排.pdf",
        "**/_日程/日程安排.pdf",
    ):
        candidates.extend(task_root.glob(pattern))
    if not candidates:
        return ""
    return str(max(candidates, key=lambda item: item.stat().st_mtime))


def _run_cli(args: list[str], timeout: int = 1800) -> dict[str, Any]:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    started = time.time()
    try:
        completed = subprocess.run(
            [sys.executable, str(CLI), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            cwd=str(PLUGIN_ROOT),
            env=env,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        return {
            "ok": False,
            "returncode": -1,
            "error": f"命令超时（{timeout}s）",
            "stdout": (exc.stdout or "")[-8000:] if isinstance(exc.stdout, str) else "",
            "stderr": (exc.stderr or "")[-8000:] if isinstance(exc.stderr, str) else "",
            "seconds": round(time.time() - started, 1),
        }
    result: Any = None
    text = completed.stdout.strip()
    if text:
        try:
            result = json.loads(text)
        except json.JSONDecodeError:
            start = text.find("{")
            end = text.rfind("}")
            if 0 <= start < end:
                try:
                    result = json.loads(text[start:end + 1])
                except json.JSONDecodeError:
                    result = None
    return {
        "ok": completed.returncode == 0 and (not isinstance(result, dict) or result.get("ok", True)),
        "returncode": completed.returncode,
        "stdout": completed.stdout[-12000:],
        "stderr": completed.stderr[-12000:],
        "result": result,
        "seconds": round(time.time() - started, 1),
    }


def _start_job(args: list[str], label: str) -> str:
    job_id = uuid.uuid4().hex[:12]
    with JOBS_LOCK:
        JOBS[job_id] = {
            "id": job_id,
            "label": label,
            "status": "running",
            "started_at": now_iso(),
            "finished_at": "",
            "result": None,
        }

    def worker() -> None:
        result = _run_cli(args)
        with JOBS_LOCK:
            JOBS[job_id]["status"] = "done" if result.get("ok") else "failed"
            JOBS[job_id]["finished_at"] = now_iso()
            JOBS[job_id]["result"] = result

    threading.Thread(target=worker, daemon=True).start()
    return job_id


def _safe_config(config: dict[str, Any]) -> dict[str, Any]:
    data = {key: value for key, value in config.items() if not key.startswith("_")}
    data["qce"] = {key: value for key, value in (data.get("qce") or {}).items() if "token" not in key.casefold()}
    return data


def _check_task_root(value: str) -> Path:
    if not value:
        raise ValueError("任务根目录不能为空")
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise ValueError("任务根目录必须是绝对路径")
    resolved = path.resolve()
    plugin_root = PLUGIN_ROOT.resolve()
    if resolved == plugin_root or plugin_root in resolved.parents:
        raise ValueError("任务根目录不能放在插件源码目录内，请选择独立目录")
    resolved.mkdir(parents=True, exist_ok=True)
    probe = resolved / ".gtm-write-test"
    probe.write_text("ok", encoding="utf-8")
    probe.unlink()
    return resolved


def _loopback_url(value: str) -> str:
    text = value.strip().rstrip("/")
    if not text:
        return ""
    parsed = urllib.parse.urlparse(text)
    if parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("QCE 地址必须是本机 http://127.0.0.1:端口 或 http://localhost:端口")
    return text


def _update_config(payload: dict[str, Any], config_path: Path | None) -> dict[str, Any]:
    config = load_config(config_path)
    text_fields = {
        "task_root": "task_root",
        "wechat_export_dir": "wechat.export_dir",
        "wechat_python": "wechat.python",
        "qce_base_url": "qce.base_url",
        "qce_qq_uin": "qce.qq_uin",
        "qce_qq_path": "qce.qq_path",
        "qce_qq_data_dir": "qce.qq_data_dir",
        "runtime_root": "exporters.runtime_root",
        "pdf_theme": "pdf.theme",
        "pdf_author": "pdf.author",
        "pdf_watermark": "pdf.watermark",
    }
    for key, dotted in text_fields.items():
        if key not in payload:
            continue
        value = str(payload.get(key) or "").strip()
        if dotted == "task_root":
            value = str(_check_task_root(value))
        elif dotted == "qce.base_url":
            value = _loopback_url(value) or "http://127.0.0.1:40653"
        elif dotted == "qce.qq_uin" and value and not re.fullmatch(r"[1-9]\d{4,11}", value):
            raise ValueError("QQ 号必须是 5–12 位数字")
        elif dotted == "qce.qq_path" and value:
            value = str(Path(value).expanduser().resolve())
        elif dotted == "qce.qq_data_dir" and value:
            value = str(Path(value).expanduser().resolve())
        elif dotted == "exporters.runtime_root" and value:
            value = str(Path(value).expanduser().resolve())
        target = config
        parts = dotted.split(".")
        for part in parts[:-1]:
            target = target.setdefault(part, {})
        target[parts[-1]] = value
    if "default_range" in payload:
        value = str(payload.get("default_range") or "last30d").strip()
        resolve_date_range(range_name=value)
        config["default_range"] = value
    if "default_prep_days" in payload:
        config["default_prep_days"] = max(1, min(365, int(payload.get("default_prep_days") or 7)))
    if "max_file_mb" in payload:
        config.setdefault("download", {})["max_file_mb"] = max(1, min(2048, int(payload.get("max_file_mb") or 50)))
    qce = config.setdefault("qce", {})
    for key in ("restart_qq", "auto_token", "auto_start", "v8_auto_install"):
        payload_key = f"qce_{key}"
        if payload_key in payload:
            qce[key] = bool(payload.get(payload_key))
    if str(payload.get("qce_adapter") or "") in ("auto", "framework", "v8", "qce"):
        qce["adapter"] = str(payload["qce_adapter"])
    if "qce_startup_timeout" in payload:
        qce["startup_timeout_seconds"] = max(10, min(300, int(payload.get("qce_startup_timeout") or 60)))
    pdf = config.setdefault("pdf", {})
    for key in ("include_task_pdfs", "create_delivery_index", "toc"):
        payload_key = f"pdf_{key}"
        if payload_key in payload:
            pdf[key] = bool(payload.get(payload_key))
    saved = save_config(config, config_path)
    config["_config_path"] = str(saved)
    return {"config": str(saved), "settings": _safe_config(config)}


def _open_path(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"路径不存在：{path}")
    os.startfile(str(path))  # type: ignore[attr-defined]
    return {"ok": True, "opened": str(path)}


def _status(config_path: Path | None) -> dict[str, Any]:
    config = load_config(config_path)
    rt = runtime_status(config)
    qq = detect_qq_login(config)
    health = qce_health(config)
    login = qce_login_state(config) if health.get("ok") else {"logged_in": False, "reason": "not_running"}
    token, token_source = resolve_qce_token(config)
    task_root = Path(config["task_root"])
    return {
        "ok": True,
        "version": __version__,
        "config_path": str(config.get("_config_path") or default_config_path()),
        "plugin_root": str(PLUGIN_ROOT),
        "python": sys.version.split()[0],
        "config": _safe_config(config),
        "runtime": rt,
        "qq": qq,
        "qce": {
            "health": health,
            "login": login,
            "token_present": bool(token),
            "token_source": token_source,
        },
        "v8": v8_status(config),
        "wechat_detect": detect_wechat(),
        "presets": config.get("export_presets", []),
        "latest_schedule": _latest_schedule(task_root),
        "latest_pdf": _latest_pdf(task_root),
        "task_root_exists": task_root.is_dir(),
        "checked_at": now_iso(),
    }


def _action(name: str, payload: dict[str, Any], config_path: Path | None) -> dict[str, Any]:
    config = load_config(config_path)
    if name == "bootstrap":
        result = bootstrap(
            config_path=config_path,
            task_root=str(config.get("task_root") or "") or None,
            shortcuts=False,
            plugin_root=PLUGIN_ROOT,
        )
        return {"ok": True, **result}
    if name == "doctor":
        return _run_cli(["doctor"])
    if name == "qce_status":
        return _run_cli(["exporters", "status"])
    if name == "install_exporters":
        return {"ok": True, "job_id": _start_job(["exporters", "install"], "安装 Windows 导出运行时")}
    if name == "install_v8":
        return {"ok": True, "job_id": _start_job(["exporters", "install-v8"], "安装 QQ 9.9.37+ V8 实验通道")}
    if name == "v8_status":
        return _run_cli(["exporters", "v8-status"])
    if name == "restore_qq":
        return _run_cli(["exporters", "restore-qq"])
    if name == "start_qce":
        timeout = max(10, min(300, int(payload.get("timeout") or config.get("qce", {}).get("startup_timeout_seconds", 60))))
        adapter = str(payload.get("adapter") or config.get("qce", {}).get("adapter") or "qce")
        return {
            "ok": True,
            "job_id": _start_job(
                ["exporters", "start-qce", "--wait", str(timeout), "--adapter", adapter],
                "启动 QCE（优先复用本机 QQ 登录态）",
            )
        }
    if name == "stop_qce":
        return _run_cli(["exporters", "stop-qce"])
    if name == "open_task_root":
        return _open_path(_check_task_root(str(config.get("task_root") or "")))
    if name == "open_latest_schedule":
        latest = _latest_schedule(Path(config["task_root"]))
        if not latest:
            raise FileNotFoundError("任务目录中还没有日程文件，请先运行一次群聊任务")
        return _open_path(Path(latest))
    if name == "open_latest_pdf":
        latest = _latest_pdf(Path(config["task_root"]))
        if not latest:
            raise FileNotFoundError("任务目录中还没有 PDF，请先运行一次群聊任务")
        return _open_path(Path(latest))
    if name == "open_config_folder":
        return _open_path(Path(config.get("_config_path") or default_config_path()).parent)
    if name == "open_plugin_folder":
        return _open_path(PLUGIN_ROOT)
    if name == "open_qce":
        token, _ = resolve_qce_token(config)
        base_url = str(config.get("qce", {}).get("base_url") or "http://127.0.0.1:40653").rstrip("/")
        url = base_url + "/qce"
        if token:
            url = base_url + "/qce/auth?token=" + urllib.parse.quote(token)
        webbrowser.open(url)
        return {"ok": True, "opened": True}
    if name in ("run_preset", "export_preset"):
        alias = str(payload.get("alias") or "").strip()
        if not alias:
            raise ValueError("请选择群聊预设")
        command = "run" if name == "run_preset" else "export"
        args = [command, "--preset", alias]
        range_name = str(payload.get("range") or "").strip()
        if range_name:
            args.extend(["--range", range_name])
        if payload.get("from"):
            args.extend(["--from", str(payload["from"])])
        if payload.get("to"):
            args.extend(["--to", str(payload["to"])])
        label = ("运行并生成工作区：" if command == "run" else "仅导出消息：") + alias
        return {"ok": True, "job_id": _start_job(args, label)}
    if name == "add_preset":
        alias = str(payload.get("alias") or "").strip()
        group_name = str(payload.get("group_name") or "").strip()
        if not alias or not group_name:
            raise ValueError("预设别名和群名称不能为空")
        platform = str(payload.get("platform") or "qq").strip()
        if platform not in ("qq", "wechat"):
            raise ValueError("平台必须是 qq 或 wechat")
        args = [
            "presets",
            "add",
            "--alias",
            alias,
            "--platform",
            platform,
            "--group-name",
            group_name,
            "--group-code",
            str(payload.get("group_code") or "").strip(),
            "--keywords",
            str(payload.get("keywords") or "").strip(),
            "--priority-keywords",
            str(payload.get("priority_keywords") or "").strip(),
        ]
        return _run_cli(args)
    if name == "remove_preset":
        alias = str(payload.get("alias") or "").strip()
        if not alias:
            raise ValueError("请选择要删除的预设")
        return _run_cli(["presets", "remove", "--alias", alias])
    raise ValueError(f"不支持的操作：{name}")


class SettingsHandler(BaseHTTPRequestHandler):
    server_version = "QWTGSettings/1.0"
    config_path: Path | None = None
    token: str = ""
    port: int = 0

    def log_message(self, _format: str, *_args: Any) -> None:
        return

    def _json_response(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False, indent=2, default=_json_default).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _token_ok(self) -> bool:
        value = self.headers.get("X-QWTC-Token", "").strip()
        if value and secrets.compare_digest(value, self.token):
            return True
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        return any(secrets.compare_digest(item, self.token) for item in query.get("token", []))

    def _origin_ok(self) -> bool:
        origin = self.headers.get("Origin", "").strip()
        if not origin:
            return True
        parsed = urllib.parse.urlparse(origin)
        return parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost", "::1")

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length > 1_000_000:
            raise ValueError("请求体过大")
        raw = self.rfile.read(length) if length else b"{}"
        data = json.loads(raw.decode("utf-8")) if raw else {}
        if not isinstance(data, dict):
            raise ValueError("请求体必须是 JSON 对象")
        return data

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path in ("/", "/index.html"):
            if not self._token_ok():
                self._json_response(403, {"ok": False, "error": "缺少或无效的本地会话令牌"})
                return
            try:
                html = HTML_FILE.read_text(encoding="utf-8")
            except OSError as exc:
                self._json_response(500, {"ok": False, "error": str(exc)})
                return
            body = html.replace("__QWTC_SESSION__", self.token).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                "img-src 'self' data:; connect-src 'self'",
            )
            self.end_headers()
            self.wfile.write(body)
            return
        if not self._token_ok():
            self._json_response(403, {"ok": False, "error": "缺少或无效的本地会话令牌"})
            return
        try:
            if parsed.path == "/api/status":
                self._json_response(200, _status(self.config_path))
                return
            if parsed.path == "/api/job":
                query = urllib.parse.parse_qs(parsed.query)
                job_id = str((query.get("id") or [""])[0])
                with JOBS_LOCK:
                    job = JOBS.get(job_id)
                if not job:
                    self._json_response(404, {"ok": False, "error": "任务不存在"})
                else:
                    self._json_response(200, {"ok": True, "job": job})
                return
            self._json_response(404, {"ok": False, "error": "未找到接口"})
        except Exception as exc:
            self._json_response(500, {"ok": False, "error": str(exc)})

    def do_POST(self) -> None:  # noqa: N802
        if not self._token_ok() or not self._origin_ok():
            self._json_response(403, {"ok": False, "error": "缺少令牌或来源不被允许"})
            return
        try:
            payload = self._read_json()
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/api/config":
                self._json_response(200, {"ok": True, **_update_config(payload, self.config_path)})
                return
            if parsed.path == "/api/action":
                name = str(payload.get("action") or "").strip()
                if not name:
                    raise ValueError("缺少 action")
                self._json_response(200, _action(name, payload, self.config_path))
                return
            if parsed.path == "/api/preset":
                self._json_response(200, _action("add_preset", payload, self.config_path))
                return
            self._json_response(404, {"ok": False, "error": "未找到接口"})
        except Exception as exc:
            self._json_response(400, {"ok": False, "error": str(exc)})


def run_settings_ui(
    *,
    port: int = 0,
    open_browser: bool = True,
    config_path: Path | None = None,
) -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except AttributeError:
        pass
    token = secrets.token_urlsafe(24)
    target_config = Path(config_path).expanduser().resolve() if config_path else default_config_path()
    if not target_config.exists():
        try:
            bootstrap(config_path=target_config, shortcuts=False, plugin_root=PLUGIN_ROOT)
        except Exception:
            pass
    config_path = target_config
    SettingsHandler.config_path = config_path
    SettingsHandler.token = token
    server = ThreadingHTTPServer(("127.0.0.1", port), SettingsHandler)
    SettingsHandler.port = int(server.server_address[1])
    url = f"http://127.0.0.1:{server.server_address[1]}/?token={urllib.parse.quote(token)}"
    print(json.dumps({
        "ok": True,
        "url": url,
        "port": server.server_address[1],
        "message": "设置界面已启动；关闭此进程即可停止服务。",
    }, ensure_ascii=False, indent=2), flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
