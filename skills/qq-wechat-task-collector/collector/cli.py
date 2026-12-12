from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from . import __version__
from .bootstrap import apply_detected_paths, bootstrap, detect_wechat
from .daterange import DateRange, resolve_date_range
from .exporter import export_qce, export_wechat, qce_file_resolver, qce_request
from .extract import analyze
from .ingest import ingest_path, save_ingest
from .layout import (
    migrate_task_layout,
    runs_internal_dir,
    schedule_internal_dir,
    task_info_path,
)
from .pdf_report import render_pdf_bundle
from .qq_login import (
    detect_qq_login,
    qce_health,
    qce_login_state,
    resolve_qce_token,
    stop_qce,
)
from .qq_v8 import ensure_v8_runtime, install_v8_to_qq, restore_qq, v8_status
from .resources import attach_resource
from .runtime import (
    PLUGIN_ROOT,
    ensure_framework_runtime,
    ensure_pdf_runtime,
    ensure_runtime,
    ensure_wechat_runtime,
    runtime_status,
    start_qce,
    verify_bundle,
)
from .schedule import build_rows, render_notices, render_schedule
from .util import (
    default_config,
    default_config_path,
    find_preset,
    load_config,
    now_iso,
    parse_date,
    resolve_within,
    safe_name,
    save_config,
    tzinfo,
    write_json,
)
from .workspace import build_workspace


def emit(data: Any, code: int = 0) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))
    raise SystemExit(code)


def cmd_init(args) -> None:
    path = Path(args.config).expanduser().resolve() if args.config else default_config_path()
    if path.exists() and not args.force:
        emit({"ok": False, "error": f"配置已存在：{path}；如需重建请加 --force"}, 2)
    config = default_config()
    config["_config_path"] = str(path)
    if args.task_root:
        config["task_root"] = str(Path(args.task_root).expanduser().resolve())
    task_root = Path(config["task_root"]).expanduser()
    task_root.mkdir(parents=True, exist_ok=True)
    config, detected = apply_detected_paths(config, task_root)
    saved = save_config(config, path)
    emit({
        "ok": True,
        "config": str(saved),
        "task_root": str(task_root),
        "detected": detected,
        "next": [
            "运行 exporters install 安装 QCE 与 Windows 微信导出运行时",
            "运行 doctor 检查环境",
            "运行 presets add 配置群聊（群名或群号）",
            "设置 QCE_ACCESS_TOKEN 后运行 run --range last30d",
        ],
    })


def cmd_presets(args) -> None:
    config = load_config(Path(args.config) if args.config else None)
    if args.action == "list":
        emit({"ok": True, "presets": config.get("export_presets", [])})
    if args.action == "remove":
        before = config.get("export_presets", [])
        after = [item for item in before if item.get("alias") != args.alias]
        config["export_presets"] = after
        save_config(config)
        emit({"ok": True, "removed": len(before) - len(after)})
    if not args.alias or not args.group_name:
        emit({"ok": False, "error": "add 需要 --alias 和 --group-name"}, 2)
    preset = {
        "alias": args.alias,
        "platform": args.platform,
        "group_name": args.group_name,
        "group_code": args.group_code or "",
        "keywords": [item.strip() for item in (args.keywords or "").split(",") if item.strip()],
        "priority_keywords": [item.strip() for item in (args.priority_keywords or "").split(",") if item.strip()],
        "max_messages": args.max_messages,
    }
    presets = [item for item in config.get("export_presets", []) if item.get("alias") != args.alias]
    presets.append(preset)
    config["export_presets"] = presets
    save_config(config)
    emit({"ok": True, "preset": preset, "config": config.get("_config_path")})


def cmd_configure(args) -> None:
    config = load_config(Path(args.config) if args.config else None)
    if args.task_root:
        root = Path(args.task_root).expanduser().resolve()
        root.mkdir(parents=True, exist_ok=True)
        config["task_root"] = str(root)
    if args.prep_days is not None:
        config["default_prep_days"] = max(1, args.prep_days)
    if getattr(args, "default_range", None):
        resolve_date_range(range_name=args.default_range)
        config["default_range"] = args.default_range
    if getattr(args, "runtime_root", None):
        config["exporters"]["runtime_root"] = str(Path(args.runtime_root).expanduser().resolve())
    if getattr(args, "qce_mode", None):
        config["exporters"]["qce"]["mode"] = args.qce_mode
    if getattr(args, "wechat_mode", None):
        config["exporters"]["wechat"]["mode"] = args.wechat_mode
    if getattr(args, "wechat_python", None):
        config["wechat"]["python"] = str(Path(args.wechat_python).expanduser().resolve())
    if getattr(args, "wechat_db_dir", None):
        config["wechat"]["db_dir"] = str(Path(args.wechat_db_dir).expanduser().resolve())
    if getattr(args, "wechat_media", False):
        config["wechat"]["export_images"] = True
        config["wechat"]["export_files"] = True
    if getattr(args, "wechat_files", False):
        config["wechat"]["export_files"] = True
    if args.qce_base_url:
        config["qce"]["base_url"] = args.qce_base_url
    if args.qce_token_env:
        config["qce"]["token_env"] = args.qce_token_env
    if getattr(args, "qce_qq_uin", None) is not None:
        config["qce"]["qq_uin"] = str(args.qce_qq_uin).strip()
    if getattr(args, "qce_qq_path", None):
        config["qce"]["qq_path"] = str(Path(args.qce_qq_path).expanduser().resolve())
    if getattr(args, "qce_restart_qq", None) is not None:
        config["qce"]["restart_qq"] = bool(args.qce_restart_qq)
    if getattr(args, "qce_auto_token", None) is not None:
        config["qce"]["auto_token"] = bool(args.qce_auto_token)
    if getattr(args, "qce_startup_timeout", None) is not None:
        config["qce"]["startup_timeout_seconds"] = max(10, int(args.qce_startup_timeout))
    if getattr(args, "qce_adapter", None):
        config["qce"]["adapter"] = args.qce_adapter
    if getattr(args, "qce_v8_auto_install", None) is not None:
        config["qce"]["v8_auto_install"] = bool(args.qce_v8_auto_install)
    if getattr(args, "qce_qq_data_dir", None):
        config["qce"]["qq_data_dir"] = str(Path(args.qce_qq_data_dir).expanduser().resolve())
    if args.wechat_export_dir:
        config["wechat"]["export_dir"] = str(Path(args.wechat_export_dir).expanduser())
    if args.max_file_mb is not None:
        config["download"]["max_file_mb"] = max(1, args.max_file_mb)
    if getattr(args, "pdf_theme", None):
        config.setdefault("pdf", {})["theme"] = str(args.pdf_theme)
    if getattr(args, "pdf_author", None):
        config.setdefault("pdf", {})["author"] = str(args.pdf_author)
    if getattr(args, "pdf_watermark", None) is not None:
        config.setdefault("pdf", {})["watermark"] = str(args.pdf_watermark)
    if getattr(args, "pdf_task_pdfs", None) is not None:
        config.setdefault("pdf", {})["include_task_pdfs"] = bool(args.pdf_task_pdfs)
    if getattr(args, "pdf_toc", None) is not None:
        config.setdefault("pdf", {})["toc"] = bool(args.pdf_toc)
    saved = save_config(config)
    safe = {key: value for key, value in config.items() if not key.startswith("_")}
    emit({"ok": True, "config": str(saved), "settings": safe})


def cmd_doctor(args) -> None:
    config = load_config(Path(args.config) if args.config else None)
    checks: list[dict[str, Any]] = []
    checks.append({"name": "Python", "ok": sys.version_info >= (3, 10), "detail": sys.version.split()[0]})
    root = Path(config["task_root"]).expanduser()
    try:
        root.mkdir(parents=True, exist_ok=True)
        probe = root / ".gtm-write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        checks.append({"name": "任务目录可写", "ok": True, "detail": str(root)})
    except OSError as exc:
        checks.append({"name": "任务目录可写", "ok": False, "detail": str(exc)})
    try:
        bundle = verify_bundle()
        checks.append({"name": "内置 Windows 导出器包", "ok": True, "detail": f"{bundle['size']} bytes, {bundle['sha256'][:12]}…"})
    except Exception as exc:
        checks.append({"name": "内置 Windows 导出器包", "ok": False, "detail": str(exc)})
    rt = runtime_status(config)
    checks.append({
        "name": "Windows 运行时已解压",
        "ok": rt["ok"],
        "detail": rt["target"] if rt["ok"] else "运行 exporters install 安装 QCE 与 Windows 微信导出运行时",
    })
    token_env = str(config.get("qce", {}).get("token_env") or "QCE_ACCESS_TOKEN")
    token, token_source = resolve_qce_token(config)
    checks.append({
        "name": "QCE Token",
        "ok": bool(token),
        "detail": token_source if token else f"未找到；可设置 {token_env} 或先启动 QCE 生成 security.json",
    })
    qq = detect_qq_login(config)
    checks.append({
        "name": "QQ 客户端",
        "ok": bool(qq.get("qq_installed")),
        "detail": (
            f"{qq.get('qq_version') or '未知版本'} · {qq.get('qq_path')}"
            if qq.get("qq_installed")
            else "未找到 QQNT；请安装最新 QQ 电脑版"
        ),
    })
    checks.append({
        "name": "QQ 登录态",
        "ok": bool(qq.get("uin")),
        "detail": (
            f"UIN {qq.get('uin')}（{qq.get('uin_source')}）"
            if qq.get("uin")
            else "未发现本机登录记录；首次仍需扫码，之后可快速登录"
        ),
    })
    health = qce_health(config)
    checks.append({
        "name": "QCE 服务",
        "ok": bool(health.get("ok")),
        "detail": health.get("url") if health.get("ok") else health.get("error", "未运行"),
    })
    login = qce_login_state(config) if health.get("ok") else {"logged_in": False, "reason": "not_running"}
    checks.append({
        "name": "QCE 登录",
        "ok": bool(login.get("logged_in")),
        "detail": (
            f"已登录，群列表 {login.get('group_count', 0)} 个"
            if login.get("logged_in")
            else f"未登录：{login.get('reason', 'unknown')}；运行 exporters start-qce 优先快速登录"
        ),
    })
    adapter = str((config.get("qce") or {}).get("adapter") or "qce")
    if adapter == "framework":
        framework = rt.get("framework") or {}
        checks.append({
            "name": "QCE Framework",
            "ok": bool(framework.get("ok")),
            "detail": (
                f"已安装 {framework.get('version', '')} · {framework.get('launcher', '')}"
                if framework.get("ok")
                else "未安装；运行 exporters install 获取 QQ 9.9.37+ 兼容加载器"
            ),
        })
    v8 = v8_status(config)
    checks.append({
        "name": "QQ V8 实验通道",
        "ok": bool(v8.get("installed")),
        "detail": (
            f"已安装（{v8.get('qq', {}).get('qq_version', '')}），实验性；正常使用 QQ 前请 restore-qq"
            if v8.get("installed")
            else "可选，未安装（当前使用 Framework 时不需要 V8）"
        ),
    })
    warnings = []
    if qq.get("qq_installed") and not qq.get("uin"):
        warnings.append("未检测到 QQ 登录记录；首次使用 QCE 仍需扫码一次。")
    if qq.get("qq_running"):
        warnings.append("QQ 正在运行；默认不会自动重启，start-qce 会拒绝并提示手动退出，除非显式 --restart-qq。")
    pdf_runtime = rt.get("pdf") or {}
    checks.append({
        "name": "PDF 交付运行时",
        "ok": bool(pdf_runtime.get("ok")),
        "detail": (
            f"{pdf_runtime.get('python')}（reportlab {pdf_runtime.get('reportlab')}）"
            if pdf_runtime.get("ok")
            else "运行 exporters install 安装独立 PDF venv 和 reportlab"
        ),
    })
    wechat_info = detect_wechat()
    checks.append({
        "name": "微信客户端/数据目录",
        "ok": bool(wechat_info.get("wechat_installed") and wechat_info.get("db_dir")),
        "detail": (
            f"{wechat_info.get('wechat_path')} · {wechat_info.get('db_dir')}"
            if wechat_info.get("db_dir")
            else "未找到 Weixin.exe 或 xwechat_files/<账号>/db_storage；可在 setup 中手动指定"
        ),
    })
    wechat_path = Path(rt["wechat_python"])
    checks.append({
        "name": "Windows 微信导出运行时",
        "ok": rt["wechat_ready"] and wechat_path.is_file(),
        "detail": (
            f"{wechat_path}（Python 3.11/3.12 + wechatauto）"
            if wechat_path.is_file()
            else "运行 exporters install 安装 Windows 微信导出依赖"
        ),
    })
    emit({
        "ok": all(item["ok"] for item in checks[:4]),
        "checks": checks,
        "warnings": warnings,
        "config": config.get("_config_path"),
        "runtime": rt,
        "qq": qq,
        "qce": {"health": health, "login": login, "token_source": token_source},
    })


def _window(args, config: dict[str, Any] | None = None) -> DateRange:
    return resolve_date_range(
        from_value=getattr(args, "start", None),
        to_value=getattr(args, "end", None),
        range_name=getattr(args, "range_name", None) or (config or {}).get("default_range"),
        days=getattr(args, "days", None),
    )


def cmd_ingest(args) -> None:
    config = load_config(Path(args.config) if args.config else None)
    preset = find_preset(config, args.preset) if args.preset else {}
    window = _window(args, config)
    start, end = window.start, window.end
    doc = ingest_path(
        args.input,
        platform=args.platform or preset.get("platform", "auto"),
        group_name=args.group_name or preset.get("group_name", ""),
        group_id=args.group_id or preset.get("group_code", ""),
        preset_alias=args.preset or "",
        start=start,
        end=end,
        tz_name=config.get("timezone", "Asia/Shanghai"),
    )
    output = Path(args.output).expanduser().resolve() if args.output else Path(config["task_root"]) / "_导入" / safe_name(doc["group"]["name"], 40) / f"{start}_{end}.json"
    save_ingest(doc, output)
    emit({"ok": True, "output": str(output), "message_count": doc["message_count"], "group": doc["group"]})


def cmd_analyze(args) -> None:
    config = load_config(Path(args.config) if args.config else None)
    preset = find_preset(config, args.preset) if args.preset else {}
    source = Path(args.input).expanduser().resolve()
    doc = json.loads(source.read_text(encoding="utf-8-sig"))
    result = analyze(doc, preset=preset)
    output = Path(args.output).expanduser().resolve() if args.output else source.with_name(source.stem + ".analysis.json")
    write_json(output, result)
    emit({"ok": True, "output": str(output), "stats": result["stats"], "warnings": result["warnings"]})


def _token(config: dict[str, Any]) -> str:
    token, _ = resolve_qce_token(config)
    return token


def _acquire_doc(
    config: dict[str, Any],
    preset: dict[str, Any],
    window: DateRange,
    input_path: str | None = None,
) -> dict[str, Any]:
    if input_path:
        return ingest_path(
            input_path,
            platform=preset.get("platform", "auto"),
            group_name=preset.get("group_name", ""),
            group_id=preset.get("group_code", ""),
            preset_alias=preset.get("alias", ""),
            start=window.start,
            end=window.end,
            tz_name=config.get("timezone", "Asia/Shanghai"),
        )
    platform = str(preset.get("platform") or "qq").casefold()
    if platform == "qq":
        health = qce_health(config)
        if not health.get("ok"):
            auto_start = bool((config.get("qce") or {}).get("auto_start", True))
            if not auto_start:
                raise RuntimeError(
                    "QCE 未运行。请先运行 exporters start-qce，或在配置中启用 qce.auto_start。"
                )
            started = start_qce(
                config,
                wait_seconds=int((config.get("qce") or {}).get("startup_timeout_seconds", 60)),
            )
            login_state = started.get("login_state") or {}
            if not login_state.get("logged_in"):
                raise RuntimeError(
                    "QCE 已启动但没有完成登录。请在 QCE 面板扫码，或检查本机 QQ 快速登录状态。"
                    f" 详情：{started.get('note')}"
                )
        else:
            login_state = qce_login_state(config)
            if not login_state.get("logged_in"):
                raise RuntimeError(
                    "QCE 正在运行但未登录到 QQ。请运行 exporters start-qce 优先使用本机登录态快速登录，"
                    "或在 QCE 面板扫码。"
                )
        return export_qce(config, preset, date_window=window, token=_token(config))
    if platform == "wechat":
        return export_wechat(config, preset, date_window=window)
    raise ValueError(f"未知平台：{platform}")


def _render_plan(config: dict[str, Any], analysis: dict[str, Any], *, run_dir: Path | None = None) -> dict[str, Any]:
    task_root = Path(config["task_root"]).expanduser().resolve()
    task_root.mkdir(parents=True, exist_ok=True)
    token = _token(config)
    source = analysis.get("source", {})
    group_id = str(source.get("group", {}).get("id") or "")
    resolver = qce_file_resolver(config, group_id, token) if source.get("platform") == "qq" and group_id and token else None
    built = build_workspace(
        analysis,
        task_root,
        download_config=config.get("download", {}),
        file_resolver=resolver,
    )
    rows = build_rows(
        analysis,
        task_root=task_root,
        prep_days=int(config.get("default_prep_days", 7)),
        task_dirs=built.get("task_dirs", {}),
    )
    group_root = Path(built["group_root"])
    schedule_dir = schedule_internal_dir(group_root)
    outputs = render_schedule(
        rows,
        schedule_dir,
        group=str(analysis.get("source", {}).get("group", {}).get("name") or "群聊"),
        timezone=str(config.get("timezone", "Asia/Shanghai")),
    )
    outputs["notices"] = str(render_notices(analysis, schedule_dir))
    pdf_outputs = render_pdf_bundle(
        rows,
        analysis,
        built,
        schedule_dir,
        group=str(analysis.get("source", {}).get("group", {}).get("name") or "群聊"),
        config=config,
    )
    if pdf_outputs.get("schedule_pdf"):
        outputs["primary"] = "pdf"
        outputs["pdf"] = str(pdf_outputs["schedule_pdf"])
        outputs["task_pdfs"] = pdf_outputs.get("task_pdfs", {})
    if pdf_outputs.get("delivery_index"):
        outputs["delivery_index"] = str(pdf_outputs["delivery_index"])
    if run_dir:
        run_dir.mkdir(parents=True, exist_ok=True)
        write_json(run_dir / "analysis.json", analysis)
        write_json(run_dir / "run_manifest.json", {
            "schema_version": 1,
            "generated_at": now_iso(config.get("timezone", "Asia/Shanghai")),
            "group": analysis.get("source", {}).get("group", {}),
            "range": analysis.get("source", {}).get("range", {}),
            "stats": analysis.get("stats", {}),
            "warnings": analysis.get("warnings", []),
            "outputs": outputs,
            "task_dirs": built.get("task_dirs", {}),
        })
    return {"ok": True, "group_root": str(group_root), "tasks": built.get("tasks", []), "outputs": outputs, "rows": len(rows), "warnings": analysis.get("warnings", [])}


def cmd_export(args) -> None:
    config = load_config(Path(args.config) if args.config else None)
    preset = find_preset(config, args.preset)
    window = _window(args, config)
    doc = _acquire_doc(config, preset, window, args.input)
    output = Path(args.output).expanduser().resolve() if args.output else Path(config["task_root"]) / "_导入" / safe_name(doc["group"]["name"], 40) / f"{window.start}_{window.end}.json"
    save_ingest(doc, output)
    emit({
        "ok": True,
        "output": str(output),
        "group": doc["group"],
        "range": doc.get("range"),
        "filter_stats": doc.get("filter_stats"),
        "message_count": doc["message_count"],
        "warnings": doc.get("warnings", []),
    })


def cmd_run(args) -> None:
    config = load_config(Path(args.config) if args.config else None)
    preset = find_preset(config, args.preset)
    window = _window(args, config)
    doc = _acquire_doc(config, preset, window, args.input)
    analysis = analyze(doc, preset=preset)
    group_root = Path(config["task_root"]) / safe_name(doc["group"]["name"], 50)
    run_id = datetime.now(tzinfo(config.get("timezone", "Asia/Shanghai"))).strftime("%Y%m%d-%H%M%S")
    run_dir = runs_internal_dir(group_root) / run_id
    write_json(run_dir / "messages.json", doc)
    result = _render_plan(config, analysis, run_dir=run_dir)
    manifest_path = run_dir / "run_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["filter_stats"] = doc.get("filter_stats", {})
    manifest["range"] = doc.get("range", {})
    write_json(manifest_path, manifest)
    result["run_dir"] = str(run_dir)
    result["message_count"] = doc.get("message_count", 0)
    result["range"] = doc.get("range")
    result["filter_stats"] = doc.get("filter_stats")
    result["analysis"] = str(run_dir / "analysis.json")
    emit(result)


def cmd_plan(args) -> None:
    config = load_config(Path(args.config) if args.config else None)
    analysis = json.loads(Path(args.analysis).expanduser().read_text(encoding="utf-8-sig"))
    emit(_render_plan(config, analysis))


def cmd_attach(args) -> None:
    task_dir = Path(args.task_dir).expanduser().resolve()
    if task_dir.is_dir():
        migrate_task_layout(task_dir)
    if not task_info_path(task_dir).exists():
        emit({"ok": False, "error": "task_dir 不是本插件生成的任务文件夹（缺少 .internal/任务信息.json）"}, 2)
    result = attach_resource(
        task_dir,
        args.url,
        title=args.title,
        purpose=args.purpose,
        allow_external=args.allow_external,
        max_mb=args.max_mb,
    )
    emit({"ok": result.get("status") in ("downloaded", "copied"), "resource": result})


def cmd_exporters(args) -> None:
    config = load_config(Path(args.config) if args.config else None)
    action = args.action
    if action == "verify":
        emit({"ok": True, "bundle": verify_bundle()})
    if action == "status":
        try:
            verified = verify_bundle()
        except Exception as exc:
            verified = {"ok": False, "error": str(exc)}
        health = qce_health(config)
        login = qce_login_state(config) if health.get("ok") else {"logged_in": False, "reason": "not_running"}
        token, token_source = resolve_qce_token(config)
        emit({
            "ok": True,
            "bundle": verified,
            "runtime": runtime_status(config),
            "qq": detect_qq_login(config),
            "qce": {
                "health": health,
                "login": login,
                "token_present": bool(token),
                "token_source": token_source,
            },
        })
    if action == "install":
        adapter = str((config.get("qce") or {}).get("adapter") or "")
        if adapter == "framework":
            qce = ensure_framework_runtime(config, force=args.force)
            framework = qce
        else:
            qce = ensure_runtime(config, force=args.force)
            framework = None
        wechat = ensure_wechat_runtime(config, force=args.force)
        pdf = ensure_pdf_runtime(config, force=args.force)
        emit({
            "ok": True,
            "qce": qce,
            "framework": framework,
            "wechat": wechat,
            "pdf": pdf,
            "message": "QCE、Windows 微信和 PDF 运行时已就绪",
        })
    if action == "install-v8":
        runtime = ensure_v8_runtime(config, force=args.force)
        qq = install_v8_to_qq(config, force_runtime=args.force)
        emit({"ok": True, "runtime": runtime, "qq": qq})
    if action == "v8-status":
        emit(v8_status(config))
    if action == "restore-qq":
        emit(restore_qq(config))
    if action in ("start-qce", "start-standalone"):
        restart_qq = None
        if getattr(args, "restart_qq", None) is not None:
            restart_qq = bool(args.restart_qq)
        emit(start_qce(
            config,
            standalone=action == "start-standalone",
            wait_seconds=getattr(args, "wait_seconds", None),
            restart_qq=restart_qq,
            open_browser=bool(getattr(args, "open", False)),
            adapter=getattr(args, "adapter", None),
        ))
    if action == "stop-qce":
        emit(stop_qce(config))
    if action == "login-status":
        emit({
            "ok": True,
            "health": qce_health(config),
            "login": qce_login_state(config),
            "token_source": resolve_qce_token(config)[1],
        })
    if action == "health":
        emit({"ok": True, "health": qce_health(config)})
    raise ValueError(f"未知 exporters action：{action}")


def cmd_settings(args) -> None:
    from .settings_ui import run_settings_ui

    run_settings_ui(
        port=int(args.port),
        open_browser=not args.no_browser,
        config_path=Path(args.config).expanduser().resolve() if args.config else None,
    )


def cmd_setup(args) -> None:
    result = bootstrap(
        config_path=Path(args.config).expanduser().resolve() if args.config else None,
        task_root=args.task_root,
        install=bool(args.install),
        shortcuts=bool(args.shortcuts),
        plugin_root=PLUGIN_ROOT,
    )
    emit(result)


def cmd_version(_args) -> None:
    emit({"ok": True, "version": __version__, "python": sys.version.split()[0]})


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="qq-wechat-task-collector", description="QQ微信任务搜集器：导出、抽取、归档、日程")
    parser.add_argument("--config", help="配置文件路径；默认使用用户数据目录")
    sub = parser.add_subparsers(dest="command", required=True)

    init = sub.add_parser("init", help="初始化配置与任务目录")
    init.add_argument("--task-root", help="任务根目录")
    init.add_argument("--force", action="store_true", help="覆盖现有配置")
    init.set_defaults(func=cmd_init)

    setup = sub.add_parser("setup", help="自动检测 QQ/微信入口、数据目录并初始化配置")
    setup.add_argument("--task-root", help="任务根目录；省略时使用配置或用户目录")
    setup.add_argument("--install", action="store_true", help="同时解压 QCE 运行时并创建微信 venv")
    setup.add_argument(
        "--shortcuts",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="在桌面和开始菜单创建“QQ微信任务搜集器”快捷方式",
    )
    setup.set_defaults(func=cmd_setup)

    configure = sub.add_parser("configure", help="更新路径与适配器配置")
    configure.add_argument("--task-root")
    configure.add_argument("--prep-days", type=int)
    configure.add_argument("--default-range")
    configure.add_argument("--runtime-root")
    configure.add_argument("--qce-mode", choices=["bundled", "external"])
    configure.add_argument("--wechat-mode", choices=["bundled", "external"])
    configure.add_argument("--wechat-python")
    configure.add_argument("--wechat-db-dir")
    configure.add_argument("--wechat-files", action="store_true")
    configure.add_argument("--wechat-media", action="store_true")
    configure.add_argument("--qce-base-url")
    configure.add_argument("--qce-token-env")
    configure.add_argument("--qce-qq-uin")
    configure.add_argument("--qce-qq-path")
    configure.add_argument("--qce-qq-data-dir")
    configure.add_argument("--qce-restart-qq", action=argparse.BooleanOptionalAction, default=None)
    configure.add_argument("--qce-auto-token", action=argparse.BooleanOptionalAction, default=None)
    configure.add_argument("--qce-startup-timeout", type=int)
    configure.add_argument("--qce-adapter", choices=["auto", "framework", "v8", "qce"])
    configure.add_argument("--qce-v8-auto-install", action=argparse.BooleanOptionalAction, default=None)
    configure.add_argument("--wechat-export-dir")
    configure.add_argument("--max-file-mb", type=int)
    configure.add_argument("--pdf-theme")
    configure.add_argument("--pdf-author")
    configure.add_argument("--pdf-watermark")
    configure.add_argument("--pdf-task-pdfs", action=argparse.BooleanOptionalAction, default=None)
    configure.add_argument("--pdf-toc", action=argparse.BooleanOptionalAction, default=None)
    configure.set_defaults(func=cmd_configure)

    presets = sub.add_parser("presets", help="管理群聊预设")
    presets.add_argument("action", choices=["list", "add", "remove"])
    presets.add_argument("--alias")
    presets.add_argument("--platform", default="qq", choices=["qq", "wechat"])
    presets.add_argument("--group-name")
    presets.add_argument("--group-code")
    presets.add_argument("--keywords", help="逗号分隔的普通关键词")
    presets.add_argument("--priority-keywords", help="逗号分隔的高优先级关键词")
    presets.add_argument("--max-messages", type=int, default=5000)
    presets.set_defaults(func=cmd_presets)

    doctor = sub.add_parser("doctor", help="检查运行环境")
    doctor.set_defaults(func=cmd_doctor)

    exporters = sub.add_parser("exporters", help="管理内置 Windows 导出器")
    exporters.add_argument(
        "action",
        choices=[
            "status",
            "verify",
            "install",
            "start-qce",
            "start-standalone",
            "stop-qce",
            "login-status",
            "health",
            "install-v8",
            "v8-status",
            "restore-qq",
        ],
    )
    exporters.add_argument("--force", action="store_true")
    exporters.add_argument("--wait", dest="wait_seconds", type=int, help="等待 QCE 登录确认的秒数")
    exporters.add_argument("--adapter", choices=["auto", "framework", "v8", "qce"], help="QQ 启动适配器")
    exporters.add_argument(
        "--restart-qq",
        dest="restart_qq",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="QQ 正在运行时是否自动退出并重启 QQ 以完成 NapCat 注入",
    )
    exporters.add_argument("--open", action="store_true", help="登录成功后打开 QCE 面板")
    exporters.set_defaults(func=cmd_exporters)

    settings = sub.add_parser("settings", help="打开本地设置界面")
    settings.add_argument("--port", type=int, default=0, help="监听端口，0 表示自动分配")
    settings.add_argument("--no-browser", action="store_true", help="只启动服务，不自动打开浏览器")
    settings.set_defaults(func=cmd_settings)

    ingest = sub.add_parser("ingest", help="导入已导出的 JSON/HTML/TXT")
    ingest.add_argument("--input", required=True)
    ingest.add_argument("--preset")
    ingest.add_argument("--platform", choices=["auto", "qq", "wechat"], default="auto")
    ingest.add_argument("--group-name")
    ingest.add_argument("--group-id")
    ingest.add_argument("--from", dest="start")
    ingest.add_argument("--to", dest="end")
    ingest.add_argument("--range", dest="range_name", help="today、last7d、last30d、this-week、this-month、last-month")
    ingest.add_argument("--days", type=int, help="最近 N 天（含今天）")
    ingest.add_argument("--output")
    ingest.set_defaults(func=cmd_ingest)

    analyze_cmd = sub.add_parser("analyze", help="分析标准化消息 JSON")
    analyze_cmd.add_argument("--input", required=True)
    analyze_cmd.add_argument("--preset")
    analyze_cmd.add_argument("--output")
    analyze_cmd.set_defaults(func=cmd_analyze)

    export = sub.add_parser("export", help="从 QCE 或微信导出器获取指定日期范围")
    export.add_argument("--preset", required=True)
    export.add_argument("--input", help="可选：直接导入本地导出，不调用导出器")
    export.add_argument("--from", dest="start")
    export.add_argument("--to", dest="end")
    export.add_argument("--range", dest="range_name")
    export.add_argument("--days", type=int)
    export.add_argument("--output")
    export.set_defaults(func=cmd_export)

    run = sub.add_parser("run", help="导出/导入、分析、建任务文件夹、生成日程")
    run.add_argument("--preset", required=True)
    run.add_argument("--input", help="可选：本地导出的 JSON/HTML/TXT")
    run.add_argument("--from", dest="start")
    run.add_argument("--to", dest="end")
    run.add_argument("--range", dest="range_name")
    run.add_argument("--days", type=int)
    run.set_defaults(func=cmd_run)

    plan = sub.add_parser("plan", help="从已有 analysis.json 重新生成任务工作区")
    plan.add_argument("--analysis", required=True)
    plan.set_defaults(func=cmd_plan)

    attach = sub.add_parser("attach-resource", help="把已核验的外部资料加入任务文件夹")
    attach.add_argument("--task-dir", required=True)
    attach.add_argument("--url", required=True)
    attach.add_argument("--title", default="")
    attach.add_argument("--purpose", default="")
    attach.add_argument("--allow-external", action="store_true")
    attach.add_argument("--max-mb", type=int, default=50)
    attach.set_defaults(func=cmd_attach)

    version = sub.add_parser("version", help="显示版本")
    version.set_defaults(func=cmd_version)
    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        args.func(args)
    except SystemExit:
        raise
    except Exception as exc:
        if os.environ.get("QWTC_DEBUG") == "1":
            raise
        emit({"ok": False, "error": str(exc)}, 1)
