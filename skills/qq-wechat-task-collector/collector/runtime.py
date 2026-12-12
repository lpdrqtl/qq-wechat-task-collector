from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import uuid
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

from . import __version__
from .util import default_home, read_json, sha256_file, write_json

def _resolve_plugin_root() -> Path:
    current = Path(__file__).resolve()
    for parent in current.parents:
        if (parent / "vendor" / "windows-bundle.json").is_file():
            return parent
    # 扁平化 SkillHub 包：collector/ 与 SKILL.md 同级
    return current.parents[1]


PLUGIN_ROOT = _resolve_plugin_root()
BUNDLE_MANIFEST = PLUGIN_ROOT / "vendor" / "windows-bundle.json"


class RuntimeErrorWithHint(RuntimeError):
    pass


def bundle_manifest() -> dict[str, Any]:
    data = read_json(BUNDLE_MANIFEST)
    if not data:
        raise RuntimeErrorWithHint(f"找不到 Windows 运行时清单：{BUNDLE_MANIFEST}")
    return data


def runtime_root(config: dict[str, Any] | None = None) -> Path:
    configured = ((config or {}).get("exporters") or {}).get("runtime_root")
    if configured:
        return Path(configured).expanduser().resolve()
    return default_home() / "runtime"


def _cache_archive(config: dict[str, Any] | None, manifest: dict[str, Any]) -> Path:
    return runtime_root(config) / "downloads" / str(manifest["archive"])


def _find_archive(config: dict[str, Any] | None, manifest: dict[str, Any]) -> Path | None:
    bundled = PLUGIN_ROOT / "vendor" / str(manifest["archive"])
    if bundled.is_file():
        return bundled
    cached = _cache_archive(config, manifest)
    if cached.is_file():
        return cached
    return None


def _download_verified(
    url: str,
    target: Path,
    *,
    expected_size: int,
    expected_sha256: str,
    label: str,
) -> Path:
    if not url:
        raise RuntimeErrorWithHint(f"{label}未随包分发，清单也未提供下载地址")
    if not url.casefold().startswith("https://"):
        raise RuntimeErrorWithHint(f"{label}下载地址必须使用 HTTPS")
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f"{target.name}.{uuid.uuid4().hex}.part")
    request = urllib.request.Request(
        url,
        headers={"User-Agent": f"qq-wechat-task-collector/{__version__}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response, temporary.open("wb") as output:
            total = 0
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > expected_size:
                    raise RuntimeErrorWithHint(f"{label}下载内容超过清单大小")
                output.write(chunk)
        if total != expected_size:
            raise RuntimeErrorWithHint(
                f"{label}下载大小不匹配：收到 {total} 字节，预期 {expected_size} 字节"
            )
        digest = sha256_file(temporary)
        if digest.casefold() != expected_sha256.casefold():
            raise RuntimeErrorWithHint(f"{label}下载包 SHA-256 不匹配")
        os.replace(temporary, target)
        return target
    except RuntimeErrorWithHint:
        raise
    except Exception as exc:
        raise RuntimeErrorWithHint(f"{label}下载失败：{exc}") from exc
    finally:
        temporary.unlink(missing_ok=True)


def _download_bundle(config: dict[str, Any] | None, manifest: dict[str, Any]) -> Path:
    return _download_verified(
        str(manifest.get("download_url") or "").strip(),
        _cache_archive(config, manifest),
        expected_size=int(manifest["size"]),
        expected_sha256=str(manifest["sha256"]),
        label="Windows 运行时",
    )


def verify_bundle(config: dict[str, Any] | None = None, *, download: bool = True) -> dict[str, Any]:
    manifest = bundle_manifest()
    archive = _find_archive(config, manifest)
    if archive is None:
        if not download:
            expected = PLUGIN_ROOT / "vendor" / str(manifest["archive"])
            raise RuntimeErrorWithHint(f"Windows 运行时压缩包不存在：{expected}")
        archive = _download_bundle(config, manifest)
    if archive.stat().st_size != int(manifest["size"]):
        raise RuntimeErrorWithHint("Windows 运行时压缩包大小不匹配")
    digest = sha256_file(archive)
    if digest.casefold() != str(manifest["sha256"]).casefold():
        raise RuntimeErrorWithHint("Windows 运行时压缩包 SHA-256 不匹配")
    return {"ok": True, "archive": str(archive), "sha256": digest, "size": archive.stat().st_size}


def _check_archive_entries(archive: Path) -> None:
    tar = shutil.which("tar") or shutil.which("tar.exe")
    if not tar:
        raise RuntimeErrorWithHint("系统没有 tar，无法解压 Windows 运行时；请安装 Windows 10+ tar")
    result = subprocess.run([tar, "-tf", str(archive)], capture_output=True, text=True, timeout=60)
    if result.returncode != 0:
        raise RuntimeErrorWithHint(f"运行时归档无法读取：{result.stderr[-500:]}")
    for line in result.stdout.splitlines():
        name = line.replace("\\", "/").strip()
        if name.startswith("/") or ".." in Path(name).parts:
            raise RuntimeErrorWithHint(f"运行时归档包含不安全路径：{name}")


def ensure_runtime(config: dict[str, Any] | None = None, *, force: bool = False) -> dict[str, Any]:
    manifest = bundle_manifest()
    verified = verify_bundle(config)
    base = runtime_root(config)
    target = base / f"windows-x64-{manifest['bundle_version']}"
    marker = target / ".ready.json"
    if target.exists() and force:
        resolved = target.resolve()
        root = base.resolve()
        if root not in resolved.parents and resolved != root:
            raise RuntimeErrorWithHint("拒绝清理运行时目录之外的路径")
        shutil.rmtree(resolved)
    if marker.exists():
        try:
            data = json.loads(marker.read_text(encoding="utf-8"))
            if data.get("sha256") == verified["sha256"]:
                return runtime_status(config)
        except (OSError, json.JSONDecodeError):
            pass
    _check_archive_entries(Path(verified["archive"]))
    base.mkdir(parents=True, exist_ok=True)
    staging = base / f".extract-{uuid.uuid4().hex}"
    staging.mkdir(parents=True)
    try:
        tar = shutil.which("tar") or shutil.which("tar.exe")
        result = subprocess.run(
            [tar, "-xf", verified["archive"], "-C", str(staging)],
            capture_output=True,
            text=True,
            timeout=600,
        )
        if result.returncode != 0:
            raise RuntimeErrorWithHint(f"运行时解压失败：{result.stderr[-800:]}")
        if target.exists():
            shutil.rmtree(target)
        staging.rename(target)
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
    write_json(target / ".ready.json", {
        "schema_version": 2,
        "bundle_version": manifest["bundle_version"],
        "sha256": verified["sha256"],
        "extracted_at": datetime.now().isoformat(timespec="seconds"),
    })
    return runtime_status(config)


def _framework_manifest() -> dict[str, Any]:
    data = bundle_manifest().get("framework")
    if not isinstance(data, dict) or not data.get("download_url"):
        raise RuntimeErrorWithHint("Windows 运行时清单缺少 QCE Framework 配置")
    return data


def _framework_archive_path(config: dict[str, Any] | None) -> Path:
    manifest = _framework_manifest()
    return runtime_root(config) / "downloads" / str(manifest["archive"])


def framework_runtime_status(config: dict[str, Any] | None = None) -> dict[str, Any]:
    manifest = _framework_manifest()
    base = runtime_root(config)
    target = base / f"qce-framework-{manifest['version']}"
    launcher = target / str(manifest.get("launcher") or "napiLoader.bat")
    server = target / "qce-server.exe"
    marker = target / ".ready.json"
    return {
        "ok": marker.is_file() and launcher.is_file() and server.is_file(),
        "ready": marker.is_file(),
        "version": str(manifest["version"]),
        "target": str(target),
        "launcher": str(launcher),
        "qce_server": str(server),
        "download_url": str(manifest["download_url"]),
        "sha256": str(manifest["sha256"]),
        "size": int(manifest["size"]),
        "archive": str(_framework_archive_path(config)),
    }


def ensure_framework_runtime(
    config: dict[str, Any] | None = None,
    *,
    force: bool = False,
) -> dict[str, Any]:
    manifest = _framework_manifest()
    status = framework_runtime_status(config)
    target = Path(status["target"])
    base = runtime_root(config)
    if target.exists() and (force or not status["ok"]):
        resolved = target.resolve()
        root = base.resolve()
        if root not in resolved.parents and resolved != root:
            raise RuntimeErrorWithHint("拒绝清理 Framework 运行时目录之外的路径")
        shutil.rmtree(resolved)
    if status["ok"] and not force:
        return status

    archive = _framework_archive_path(config)
    expected_size = int(manifest["size"])
    expected_sha256 = str(manifest["sha256"])
    archive_ok = (
        archive.is_file()
        and archive.stat().st_size == expected_size
        and sha256_file(archive).casefold() == expected_sha256.casefold()
    )
    if not archive_ok:
        archive.unlink(missing_ok=True)
        archive = _download_verified(
            str(manifest["download_url"]),
            archive,
            expected_size=expected_size,
            expected_sha256=expected_sha256,
            label="QCE Framework 运行时",
        )

    base.mkdir(parents=True, exist_ok=True)
    staging = base / f".framework-{uuid.uuid4().hex}"
    staging.mkdir(parents=True)
    try:
        with zipfile.ZipFile(archive) as bundle:
            for info in bundle.infolist():
                name = info.filename.replace("\\", "/").strip()
                if not name or name.endswith("/"):
                    continue
                parts = Path(name).parts
                if name.startswith("/") or ".." in parts or (parts and ":" in parts[0]):
                    raise RuntimeErrorWithHint(f"QCE Framework 包含不安全路径：{name}")
                destination = staging.joinpath(*parts)
                destination.parent.mkdir(parents=True, exist_ok=True)
                with bundle.open(info) as source, destination.open("wb") as output:
                    shutil.copyfileobj(source, output)
        launcher_name = str(manifest.get("launcher") or "napiLoader.bat")
        if not (staging / launcher_name).is_file() or not (staging / "qce-server.exe").is_file():
            raise RuntimeErrorWithHint("QCE Framework 压缩包缺少启动脚本或 qce-server.exe")
        staging.rename(target)
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
    write_json(target / ".ready.json", {
        "schema_version": 1,
        "adapter": "framework",
        "version": str(manifest["version"]),
        "sha256": expected_sha256,
        "extracted_at": datetime.now().isoformat(timespec="seconds"),
    })
    return framework_runtime_status(config)


def wechat_source_dir() -> Path:
    return PLUGIN_ROOT / "vendor" / "wechat-windows" / "source"


def runtime_status(config: dict[str, Any] | None = None) -> dict[str, Any]:
    manifest = bundle_manifest()
    base = runtime_root(config)
    target = base / f"windows-x64-{manifest['bundle_version']}"
    qce_dir = target / "qce" / "NapCat-QCE-Windows-x64"
    qce_launcher = qce_dir / "launcher-user.bat"
    marker = target / ".ready.json"
    source = wechat_source_dir()
    venv = base / "wechat-venv"
    wechat_python = Path(str(((config or {}).get("wechat") or {}).get("python") or venv / "Scripts" / "python.exe"))
    archive = _find_archive(config, manifest) or (PLUGIN_ROOT / "vendor" / str(manifest["archive"]))
    framework = framework_runtime_status(config)
    native_ready = marker.exists() and qce_launcher.is_file()
    return {
        "ok": (native_ready or framework["ok"]) and (source / "cli.py").is_file() and wechat_python.is_file(),
        "ready": native_ready or framework["ready"],
        "runtime_root": str(base),
        "target": str(target),
        "qce_dir": str(qce_dir),
        "qce_launcher": str(qce_launcher),
        "qce_ready": qce_launcher.is_file(),
        "wechat_source_dir": str(source),
        "wechat_python": str(wechat_python),
        "wechat_ready": (source / "cli.py").is_file() and wechat_python.is_file(),
        "bundle": {
            "version": manifest["bundle_version"],
            "sha256": manifest["sha256"],
            "size": manifest["size"],
            "archive": str(archive),
            "download_url": str(manifest.get("download_url") or ""),
        },
        "framework": framework,
        "pdf": pdf_runtime_status(config),
    }


def _python_ok(path: str) -> bool:
    try:
        result = subprocess.run(
            [path, "-c", "import sys; raise SystemExit(0 if sys.version_info[:2] in ((3,11),(3,12)) else 1)"],
            capture_output=True,
            timeout=15,
        )
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _find_wechat_python() -> str:
    configured = os.environ.get("QWTC_WECHAT_PYTHON", "").strip()
    if configured and Path(configured).is_file() and _python_ok(configured):
        return configured
    if sys.version_info[:2] in ((3, 11), (3, 12)) and _python_ok(sys.executable):
        return sys.executable
    py = shutil.which("py")
    if py:
        for version in ("3.12", "3.11"):
            try:
                result = subprocess.run(
                    [py, f"-{version}", "-c", "import sys; print(sys.executable)"],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                candidate = result.stdout.strip().splitlines()[-1] if result.stdout.strip() else ""
                if result.returncode == 0 and candidate and _python_ok(candidate):
                    return candidate
            except (OSError, subprocess.TimeoutExpired):
                continue
        try:
            listing = subprocess.run([py, "-0p"], capture_output=True, text=True, timeout=15)
            for line in listing.stdout.splitlines():
                if "3.12" not in line and "3.11" not in line:
                    continue
                candidate = line.strip().split()[-1]
                if Path(candidate).is_file() and _python_ok(candidate):
                    return candidate
        except (OSError, subprocess.TimeoutExpired):
            pass
    for name in ("python3.12", "python3.11"):
        candidate = shutil.which(name)
        if candidate and _python_ok(candidate):
            return candidate
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    for version in ("Python312", "Python311"):
        candidate = local / "Programs" / "Python" / version / "python.exe"
        if candidate.is_file() and _python_ok(str(candidate)):
            return str(candidate)
    raise RuntimeErrorWithHint(
        "没有找到 Python 3.11/3.12。Windows 微信导出依赖 winsdk，当前 Python 3.14 无可用轮子。"
        "请安装 Python 3.12，或运行 configure --wechat-python <python.exe> 指定兼容解释器。"
    )


def _wechat_imports_ok(python: Path) -> bool:
    if not python.is_file():
        return False
    try:
        result = subprocess.run(
            [str(python), "-c", "import wechatauto, zstandard, PIL, win32ui"],
            cwd=str(wechat_source_dir()),
            capture_output=True,
            timeout=30,
        )
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def ensure_wechat_runtime(config: dict[str, Any], *, force: bool = False) -> dict[str, Any]:
    source = wechat_source_dir()
    if not (source / "cli.py").is_file():
        raise RuntimeErrorWithHint(f"内置 Windows 微信导出源码不完整：{source}")
    configured = str((config.get("wechat") or {}).get("python") or "").strip()
    if configured:
        interpreter = Path(configured).expanduser().resolve()
        if not _wechat_imports_ok(interpreter):
            raise RuntimeErrorWithHint(f"指定的微信 Python 缺少依赖或版本不兼容：{interpreter}")
        return {**runtime_status(config), "wechat_python": str(interpreter)}
    venv = runtime_root(config) / "wechat-venv"
    python = venv / "Scripts" / "python.exe"
    if python.is_file() and not force and _wechat_imports_ok(python):
        return runtime_status(config)
    base = _find_wechat_python()
    if venv.exists() and force:
        resolved = venv.resolve()
        root = runtime_root(config).resolve()
        if root not in resolved.parents and resolved != root:
            raise RuntimeErrorWithHint("拒绝清理微信运行时目录之外的路径")
        shutil.rmtree(resolved)
    venv.parent.mkdir(parents=True, exist_ok=True)
    if not python.is_file():
        completed = subprocess.run([base, "-m", "venv", str(venv)], capture_output=True, text=True, timeout=120)
        if completed.returncode != 0:
            raise RuntimeErrorWithHint(f"创建微信 Python 环境失败：{completed.stderr[-800:]}")
    requirements = source / "requirements-minimal.txt"
    completed = subprocess.run(
        [str(python), "-m", "pip", "install", "--disable-pip-version-check", "-q", "-r", str(requirements), "pywin32"],
        capture_output=True,
        text=True,
        timeout=1200,
    )
    if completed.returncode != 0:
        raise RuntimeErrorWithHint(f"安装微信导出依赖失败：{completed.stderr[-1200:]}")
    if not _wechat_imports_ok(python):
        raise RuntimeErrorWithHint("微信导出依赖安装后仍无法导入 wechatauto/win32ui")
    write_json(venv / ".ready.json", {
        "schema_version": 3,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "base_python": base,
    })
    return runtime_status(config)


def pdf_runtime_status(config: dict[str, Any] | None = None) -> dict[str, Any]:
    base = runtime_root(config)
    venv = base / "pdf-venv"
    python = venv / "Scripts" / "python.exe"
    marker = venv / ".ready.json"
    return {
        "ok": python.is_file() and marker.is_file(),
        "ready": marker.is_file(),
        "venv": str(venv),
        "python": str(python),
        "reportlab": ">=4.0,<5",
    }


def _pdf_imports_ok(python: Path) -> bool:
    if not python.is_file():
        return False
    try:
        completed = subprocess.run(
            [str(python), "-c", "import reportlab; print(reportlab.Version)"],
            capture_output=True,
            timeout=30,
        )
        return completed.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def ensure_pdf_runtime(config: dict[str, Any] | None = None, *, force: bool = False) -> dict[str, Any]:
    status = pdf_runtime_status(config)
    python = Path(status["python"])
    venv = Path(status["venv"])
    if _pdf_imports_ok(python) and not force:
        return status
    base = runtime_root(config)
    if venv.exists() and force:
        resolved = venv.resolve()
        root = base.resolve()
        if root not in resolved.parents and resolved != root:
            raise RuntimeErrorWithHint("拒绝清理 PDF 运行时目录之外的路径")
        shutil.rmtree(resolved)
    if not python.is_file():
        venv.parent.mkdir(parents=True, exist_ok=True)
        completed = subprocess.run(
            [sys.executable, "-m", "venv", str(venv)],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if completed.returncode != 0:
            raise RuntimeErrorWithHint(f"创建 PDF Python 环境失败：{completed.stderr[-800:]}")
    completed = subprocess.run(
        [str(python), "-m", "pip", "install", "--disable-pip-version-check", "-q", "reportlab>=4.0,<5"],
        capture_output=True,
        text=True,
        timeout=900,
    )
    if completed.returncode != 0:
        raise RuntimeErrorWithHint(f"安装 reportlab 失败：{completed.stderr[-1200:]}")
    if not _pdf_imports_ok(python):
        raise RuntimeErrorWithHint("reportlab 安装后仍无法导入")
    write_json(venv / ".ready.json", {
        "schema_version": 1,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "package": "reportlab>=4.0,<5",
        "base_python": sys.executable,
    })
    return pdf_runtime_status(config)


def start_qce(
    config: dict[str, Any],
    *,
    standalone: bool = False,
    wait_seconds: int | None = None,
    restart_qq: bool | None = None,
    open_browser: bool = False,
    adapter: str | None = None,
) -> dict[str, Any]:
    if os.name != "nt":
        raise RuntimeErrorWithHint("内置 QCE 仅支持 Windows")
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
    if standalone:
        status = ensure_runtime(config)
        qce_dir = Path(status["qce_dir"])
        launcher = qce_dir / "start-standalone.bat"
        if not launcher.is_file():
            raise RuntimeErrorWithHint(f"QCE 独立启动脚本不存在：{launcher}")
        process = subprocess.Popen(
            ["cmd.exe", "/d", "/c", str(launcher)],
            cwd=str(qce_dir),
            creationflags=flags,
            close_fds=True,
        )
        return {
            "ok": True,
            "pid": process.pid,
            "mode": "standalone",
            "launcher": str(launcher),
            "url": "http://localhost:40653/qce",
            "login_mode": "standalone",
            "note": "独立模式只浏览已导出记录，不读取新消息。",
        }

    from .qq_login import (
        detect_qq_login,
        ensure_qq_closed,
        qce_health,
        qce_login_state,
        resolve_qce_token,
        wait_for_qce,
        write_qce_autologin,
    )

    login = detect_qq_login(config)
    mode = str(adapter or (config.get("qce") or {}).get("adapter") or "auto").casefold()
    if mode not in ("auto", "framework", "v8", "qce"):
        raise RuntimeErrorWithHint(f"未知 QQ 适配器：{mode}；可选 auto/framework/v8/qce")
    try:
        qq_build = int(str(login.get("qq_build") or "0"))
    except ValueError:
        qq_build = 0
    if mode == "auto":
        # QQ 9.9.37+ rejects NapCatWinBootMain injection with "QQ 文件已损坏".
        # Framework uses the upstream napi loader without editing QQ files.
        mode = "framework" if qq_build >= 54395 else "qce"
    existing_health = qce_health(config)
    if existing_health.get("ok"):
        existing_login = qce_login_state(config)
        if existing_login.get("logged_in"):
            token, token_source = resolve_qce_token(config)
            return {
                "ok": True,
                "already_running": True,
                "mode": "full",
                "adapter": "running",
                "logged_in": True,
                "login_mode": "existing",
                "login": login,
                "login_state": {"logged_in": True, "health": existing_health, "login": existing_login},
                "health": existing_health,
                "token_source": token_source,
                "url": "http://localhost:40653/qce",
                "note": "QCE 已在运行且已登录，本次未重启 QQ。",
            }
    configured_timeout = int((config.get("qce") or {}).get("startup_timeout_seconds", 60))
    timeout = int(wait_seconds if wait_seconds is not None else configured_timeout)
    v8_error = ""
    if mode == "framework":
        framework = ensure_framework_runtime(config)
        qq_path = str(login.get("qq_path") or "").strip()
        if not qq_path or not Path(qq_path).is_file():
            raise RuntimeErrorWithHint("未找到 QQ 安装；QCE Framework 需要 QQNT 客户端")
        policy = bool((config.get("qce") or {}).get("restart_qq", False))
        if restart_qq is not None:
            policy = bool(restart_qq)
        stopped = None
        if login.get("qq_running"):
            stopped = ensure_qq_closed(config, restart=policy)
        launcher = Path(str(framework["launcher"]))
        args = ["cmd.exe", "/d", "/c", str(launcher), qq_path]
        process = subprocess.Popen(
            args,
            cwd=str(launcher.parent),
            creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
            close_fds=True,
        )
        state = wait_for_qce(config, timeout_seconds=max(8, timeout))
        token, token_source = resolve_qce_token(config)
        logged_in = bool(state.get("logged_in"))
        return {
            "ok": True,
            "pid": process.pid,
            "mode": "full",
            "adapter": "framework",
            "launcher": str(launcher),
            "url": "http://localhost:40653/qce",
            "login": login,
            "login_state": state,
            "login_mode": "quick" if logged_in else state.get("login_mode", "qr_required"),
            "logged_in": logged_in,
            "qq_restarted": stopped,
            "token_source": token_source,
            "qq_version": login.get("qq_version", ""),
            "qq_build": login.get("qq_build", ""),
            "framework": framework,
            "v8_error": v8_error,
            "note": (
                "QCE Framework 已使用本机 QQ 登录态，无需扫码。"
                if logged_in
                else "QCE Framework 已启动但尚未确认登录；请在 QCE 面板完成扫码或检查登录状态。"
            ),
        }
    if mode == "v8":
        from .qq_v8 import restore_qq, start_v8

        try:
            v8 = start_v8(
                config,
                uin=str(login.get("uin") or ""),
                timeout_seconds=max(10, timeout),
            )
            if not v8.get("logged_in"):
                restore_qq(config)
                raise RuntimeErrorWithHint(
                    "V8 通道已启动但未完成 QCE 登录，已恢复 QQ 原始启动。"
                    "请确认 QQ 已登录，或改用 --adapter framework。"
                )
            v8["mode"] = "full"
            v8["launcher"] = "snowcat-v8"
            v8["warning"] = (
                "V8 是实验性侧加载；正常使用 QQ 前请运行 exporters restore-qq。"
            )
            return v8
        except Exception as exc:
            v8_error = str(exc)
            try:
                restore_qq(config)
            except Exception:
                pass
            raise
    if mode == "qce" and qq_build >= 54395:
        raise RuntimeErrorWithHint(
            "QCE 6.4.3 的原生 NapCat 注入与 QQ 9.9.37+ 不兼容，QQ 会提示“文件已损坏”。"
            "请改用 --adapter framework（不修改 QQ 文件）或 --adapter v8。"
        )
    status = ensure_runtime(config)
    qce_dir = Path(status["qce_dir"])
    launcher = qce_dir / "launcher-user.bat"
    if not launcher.is_file():
        raise RuntimeErrorWithHint(f"QCE 原生启动脚本不存在：{launcher}")
    policy = bool((config.get("qce") or {}).get("restart_qq", False))
    if restart_qq is not None:
        policy = bool(restart_qq)
    stopped = None
    if login.get("qq_running"):
        stopped = ensure_qq_closed(config, restart=policy)
    uin = str(login.get("uin") or "")
    if uin:
        write_qce_autologin(config, uin)
    qq_path = str(login.get("qq_path") or "").strip()
    if not qq_path or not Path(qq_path).is_file():
        raise RuntimeErrorWithHint("未找到 QQ 安装；QCE 原生 launcher 需要 QQNT 客户端")
    # launcher-user.bat treats its first argument as QQ.exe, so pass the
    # executable before NapCat's standalone -q parameter.
    args = ["cmd.exe", "/d", "/c", str(launcher), qq_path]
    if uin:
        args.extend(["-q", uin])
    process = subprocess.Popen(
        args,
        cwd=str(qce_dir),
        creationflags=flags,
        close_fds=True,
    )
    if not uin:
        timeout = min(timeout, 12)
    state = wait_for_qce(config, timeout_seconds=max(5, timeout))
    token, token_source = resolve_qce_token(config)
    logged_in = bool(state.get("logged_in"))
    login_mode = "quick" if logged_in else state.get("login_mode", "qr_required")
    result = {
        "ok": True,
        "pid": process.pid,
        "mode": "full",
        "adapter": "qce",
        "launcher": str(launcher),
        "url": "http://localhost:40653/qce",
        "login": login,
        "login_state": state,
        "login_mode": login_mode,
        "logged_in": logged_in,
        "qq_restarted": stopped,
        "token_source": token_source,
        "qq_version": login.get("qq_version", ""),
        "qq_build": login.get("qq_build", ""),
        "v8_error": v8_error,
        "note": (
            "已使用本机 QQ 登录态快速登录，无需扫码。"
            if logged_in
            else "QCE 已启动但尚未确认登录；请在 QCE 面板完成扫码或检查快速登录状态。"
        ),
    }
    if open_browser and token:
        import urllib.parse
        import webbrowser

        webbrowser.open(
            "http://127.0.0.1:40653/qce/auth?token=" + urllib.parse.quote(token)
        )
    return result

