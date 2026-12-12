from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .daterange import DateRange
from .ingest import _normalize_json_message, ingest_path
from .resources import download_url
from .runtime import ensure_wechat_runtime, wechat_source_dir
from .util import now_iso, safe_name, write_json


def _payload(response: Any) -> Any:
    if isinstance(response, dict):
        for key in ("data", "result"):
            if key in response and response[key] is not None:
                return response[key]
    return response


def qce_request(
    base_url: str,
    path: str,
    token: str,
    *,
    method: str = "GET",
    body: dict[str, Any] | None = None,
    timeout: int = 30,
) -> Any:
    url = base_url.rstrip("/") + "/" + path.lstrip("/")
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    headers = {"Accept": "application/json", "User-Agent": "AStudio-QQWeChatTaskCollector/1.0"}
    if token:
        headers["X-Access-Token"] = token
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        raise RuntimeError(f"QCE API HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(
            f"无法连接 QCE {base_url}: {exc}。"
            "若使用内置包，请先运行 exporters start-qce 并在弹出的控制台完成 QQ 登录。"
        ) from exc


def resolve_qce_group(base_url: str, token: str, preset: dict[str, Any], timeout: int = 30) -> dict[str, Any]:
    code = str(preset.get("group_code") or "").strip()
    name = str(preset.get("group_name") or "").strip()
    if code:
        return {"groupCode": code, "groupName": name or code}
    data = _payload(qce_request(base_url, "/api/groups?page=1&limit=2000", token, timeout=timeout))
    groups = data.get("groups", data.get("groupList", data)) if isinstance(data, dict) else data
    if isinstance(groups, dict):
        groups = groups.get("list") or groups.get("items") or []
    groups = [group for group in (groups or []) if isinstance(group, dict)]
    exact = [group for group in groups if str(group.get("groupName") or "").strip() == name]
    if len(exact) == 1:
        return exact[0]
    partial = [group for group in groups if name and name.casefold() in str(group.get("groupName") or "").casefold()]
    if len(partial) == 1:
        return partial[0]
    if len(partial) > 1:
        names = "、".join(str(group.get("groupName")) for group in partial[:10])
        raise ValueError(f"群名 {name} 匹配到多个群，请在预设中填写 group_code：{names}")
    raise ValueError(f"未找到群聊 {name}；请确认 QQ 已登录、QCE 正在运行并刷新群列表")


def export_qce(
    config: dict[str, Any],
    preset: dict[str, Any],
    *,
    date_window: DateRange,
    token: str,
) -> dict[str, Any]:
    from .qq_login import resolve_qce_token

    if not token:
        token, token_source = resolve_qce_token(config)
    else:
        token_source = "argument"
    if not token:
        raise RuntimeError(
            "缺少 QCE 访问令牌。请先运行 exporters start-qce；"
            "插件会自动读取 %USERPROFILE%\\.qq-chat-exporter\\security.json，"
            "也可用 QCE_ACCESS_TOKEN 环境变量显式提供。"
        )
    qce = config.get("qce", {})
    tz_name = config.get("timezone", "Asia/Shanghai")
    base_url = str(qce.get("base_url") or "http://127.0.0.1:40653")
    timeout = int(qce.get("timeout_seconds", 30))
    group = resolve_qce_group(base_url, token, preset, timeout)
    group_code = str(
        group.get("groupCode")
        or group.get("group_code")
        or group.get("groupId")
        or preset.get("group_code")
    )
    group_name = str(group.get("groupName") or preset.get("group_name") or group_code)
    if not group_code:
        raise ValueError("QCE 群聊缺少 groupCode")
    start_ts, end_ts = date_window.unix_bounds(tz_name)
    # QCE 6.4.x 的 filter 使用毫秒时间戳；传秒会被当成 1970 年并回翻全部历史。
    start_ms = start_ts * 1000
    end_ms = end_ts * 1000 - 1
    messages: list[dict[str, Any]] = []
    seen: set[str] = set()
    page = 1
    max_messages = int(preset.get("max_messages", 5000))
    while len(messages) < max_messages:
        body = {
            "peer": {
                "chatType": int(qce.get("chat_type", 2)),
                "peerUid": group_code,
                "peerUin": group_code,
                "peerName": group_name,
            },
            "filter": {"startTime": start_ms, "endTime": end_ms},
            "page": page,
            "pageIndex": page,
            "limit": 200,
            "pageSize": 200,
        }
        response = qce_request(base_url, "/api/messages/fetch", token, method="POST", body=body, timeout=timeout)
        data = _payload(response) or {}
        if not isinstance(data, dict):
            data = {"messages": data}
        batch = (
            data.get("messages")
            or data.get("msgList")
            or data.get("messageList")
            or data.get("list")
            or []
        )
        if isinstance(batch, dict):
            batch = batch.get("list") or batch.get("items") or []
        if not batch:
            break
        added = 0
        for raw in batch:
            if not isinstance(raw, dict):
                continue
            message = _normalize_json_message(raw, Path.cwd())
            if not message:
                continue
            identity = message.get("id") or f"{message.get('timestamp')}|{message.get('sender')}|{message.get('text')[:80]}"
            if identity in seen:
                continue
            seen.add(identity)
            messages.append(message)
            added += 1
        has_next = bool(
            data.get("hasNext")
            or data.get("hasMore")
            or data.get("has_next")
            or data.get("nextPage")
        )
        if not has_next or added == 0:
            break
        page = int(data.get("nextPage") or data.get("next_page") or page + 1)
        if page > 100:
            break
    messages.sort(key=lambda item: item["timestamp"])
    before_filter = len(messages)
    messages = [item for item in messages if date_window.contains_iso(item["timestamp"], tz_name)]
    return {
        "schema_version": 2,
        "platform": "qq",
        "group": {"name": group_name, "id": group_code, "preset": preset.get("alias", "")},
        "range": {**date_window.to_dict(), "timezone": tz_name},
        "exported_at": now_iso(tz_name),
        "source": {
            "type": "qce_api",
            "base_url": base_url,
            "windows_runtime": True,
            "qce_version": "6.4.3",
            "token_source": token_source,
        },
        "message_count": len(messages),
        "filter_stats": {
            "input_count": before_filter,
            "kept_count": len(messages),
            "dropped_count": before_filter - len(messages),
            "server_filtered": True,
            "client_verified": True,
            "start_timestamp": start_ts,
            "end_timestamp": end_ts - 1,
            "start_timestamp_ms": start_ms,
            "end_timestamp_ms": end_ms,
            "timestamp_unit": "seconds; qce_filter_unit=milliseconds",
        },
        "messages": messages,
        "warnings": [],
    }


def qce_file_resolver(config: dict[str, Any], group_code: str, token: str):
    from .qq_login import resolve_qce_token

    qce = config.get("qce", {})
    base_url = str(qce.get("base_url") or "http://127.0.0.1:40653").rstrip("/")
    timeout = int(qce.get("timeout_seconds", 30))
    if not token:
        token, _ = resolve_qce_token(config)
    cache: dict[str, dict[str, Any]] = {}

    def list_files() -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {}
        endpoints = (
            f"/api/groups/{group_code}/files",
            f"/api/groups/{group_code}/files/list",
            f"/api/groups/{group_code}/file/list",
        )
        for endpoint in endpoints:
            try:
                for page in range(20):
                    query = urllib.parse.urlencode({"folderId": "/", "startIndex": page * 100, "fileCount": 100})
                    data = _payload(qce_request(base_url, f"{endpoint}?{query}", token, timeout=timeout)) or {}
                    files = data.get("files") or data.get("fileList") or data.get("list") or [] if isinstance(data, dict) else []
                    if isinstance(files, dict):
                        files = files.get("list") or files.get("items") or []
                    for item in files:
                        if isinstance(item, dict) and item.get("fileName"):
                            result[str(item["fileName"])] = item
                    if len(files) < 100:
                        break
                if result:
                    return result
            except Exception:
                continue
        return result

    def resolve(attachment: dict[str, Any], destination: Path) -> dict[str, Any]:
        if not cache:
            cache.update(list_files())
        info = cache.get(str(attachment.get("name") or ""), {})
        file_id = str(attachment.get("fileId") or info.get("fileId") or info.get("file_id") or "").strip()
        if not file_id:
            return {"status": "missing", "name": attachment.get("name"), "reason": "群文件中未找到同名文件"}
        try:
            data = _payload(qce_request(
                base_url,
                f"/api/groups/{group_code}/files/download",
                token,
                method="POST",
                body={"fileId": file_id},
                timeout=timeout,
            )) or {}
            url = data.get("downloadUrl") or data.get("fileUrl") or data.get("url")
            if not url:
                return {"status": "failed", "name": attachment.get("name"), "reason": "QCE 未返回下载地址"}
            if str(url).startswith("/"):
                url = base_url + str(url)
            result = download_url(
                str(url),
                destination,
                max_mb=int(config.get("download", {}).get("max_file_mb", 50)),
                headers={"X-Access-Token": token},
                allow_private=True,
            )
            result.update({"name": attachment.get("name"), "fileId": file_id})
            result["saved_path"] = result.get("path")
            return result
        except Exception as exc:
            return {"status": "failed", "name": attachment.get("name"), "reason": str(exc)}

    return resolve


def _cleanup_wechat_sensitive_cache() -> dict[str, Any]:
    root = Path(tempfile.gettempdir()) / "wechat-chat-export-sensitive"
    last_error = ""
    for attempt in range(6):
        if not root.exists():
            return {"ok": True, "removed": True, "path": str(root)}
        try:
            shutil.rmtree(root)
            return {"ok": True, "removed": True, "path": str(root)}
        except FileNotFoundError:
            return {"ok": True, "removed": True, "path": str(root)}
        except OSError as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            time.sleep(0.5 * (attempt + 1))
    return {"ok": False, "removed": False, "path": str(root), "error": last_error}


def export_wechat(
    config: dict[str, Any],
    preset: dict[str, Any],
    *,
    date_window: DateRange,
) -> dict[str, Any]:
    wechat = config.get("wechat", {})
    runtime = ensure_wechat_runtime(config)
    python = Path(runtime["wechat_python"])
    source = wechat_source_dir()
    tz_name = config.get("timezone", "Asia/Shanghai")
    configured_export = str(wechat.get("export_dir") or "").strip()
    export_root = (
        Path(configured_export).expanduser()
        if configured_export
        else Path(config.get("_config_path") or ".").parent / "wechat-export"
    )
    export_root.mkdir(parents=True, exist_ok=True)
    session_name = str(preset.get("group_name") or "")
    if not session_name:
        raise ValueError("微信预设必须填写 group_name")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    export_dir = export_root / f"{safe_name(session_name, 40)}_{stamp}"
    export_dir.mkdir(parents=True, exist_ok=True)
    args = [str(python), str(source / "cli.py"), session_name, "--out", str(export_dir)]
    if wechat.get("export_images", False):
        args.append("--images")
    if wechat.get("export_files", True):
        args.append("--files")
    if wechat.get("export_voices", False):
        args.append("--voices")
    if wechat.get("export_videos", False):
        args.append("--videos")
    if wechat.get("transcribe_voices", False):
        args.append("--transcribe-voices")
    if wechat.get("db_dir"):
        args.extend(["--db-dir", str(Path(wechat["db_dir"]).expanduser())])
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    completed = subprocess.run(
        args,
        cwd=str(source),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=int(wechat.get("timeout_seconds", 1800)),
        check=False,
        env=env,
    )
    cache_cleanup = _cleanup_wechat_sensitive_cache()
    if completed.returncode != 0:
        raise RuntimeError(
            f"Windows 微信导出失败（{completed.returncode}）：{completed.stderr[-1200:]}"
            f"；敏感缓存清理：{cache_cleanup}"
        )
    candidates = sorted(export_dir.rglob("chat_full_parsed.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not candidates:
        raise RuntimeError(f"微信导出完成但未找到 chat_full_parsed.json：{export_dir}")
    json_path = candidates[0]
    doc = ingest_path(
        json_path,
        platform="wechat",
        group_name=session_name,
        group_id=session_name,
        preset_alias=preset.get("alias", ""),
        start=date_window.start,
        end=date_window.end,
        tz_name=tz_name,
    )
    doc["schema_version"] = 3
    doc["range"] = {**date_window.to_dict(), "timezone": tz_name}
    doc["source"] = {
        "type": "wechat_windows_native",
        "upstream": "zhuzhangxue/wechat-chat-export",
        "version": "1.4.0",
        "python": str(python),
        "json": str(json_path),
        "output_dir": str(export_dir),
        "stdout": completed.stdout[-2000:],
        "stderr": completed.stderr[-2000:],
        "cache_cleanup": cache_cleanup,
    }
    doc["warnings"].append(
        "Windows 微信导出器先导出完整会话，再由插件按闭区间日期过滤；它直接读取本机 Windows 微信 4.1.12+ 数据，不使用 iTunes 备份。"
    )
    return doc
