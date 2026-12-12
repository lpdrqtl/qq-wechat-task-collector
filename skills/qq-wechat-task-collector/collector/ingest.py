from __future__ import annotations

import json
import re
from datetime import date, datetime, time
from pathlib import Path
from typing import Any, Iterable

from .util import (
    SCHEMA_VERSION,
    clip_text,
    date_range,
    now_iso,
    parse_date,
    parse_datetime,
    safe_name,
    tzinfo,
    write_json,
)

URL_RE = re.compile(r"https?://[^\s<>()\]\[\"']+", re.I)
DATE_RE = re.compile(
    r"(?<!\d)(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})日?"
    r"|(?<!\d)(\d{1,2})月(\d{1,2})日"
    r"|(?<![\d:])(\d{1,2})[/-](\d{1,2})(?![\d:])"
)
TIME_RE = re.compile(r"(?<!\d)([01]?\d|2[0-3])[:：]([0-5]\d)(?!\d)")


def _first(mapping: dict[str, Any], keys: Iterable[str], default: Any = None) -> Any:
    for key in keys:
        value = mapping.get(key)
        if value not in (None, "", [], {}):
            return value
    return default


def _has_nonempty_key(node: Any, keys: tuple[str, ...], depth: int = 0) -> bool:
    if depth > 5 or node is None:
        return False
    if isinstance(node, dict):
        for key in keys:
            if key in node and node[key]:
                return True
        return any(_has_nonempty_key(value, keys, depth + 1) for value in node.values())
    if isinstance(node, list):
        return any(_has_nonempty_key(item, keys, depth + 1) for item in node)
    return False


def _flat_text(value: Any, depth: int = 0) -> str:
    if depth > 6 or value is None:
        return ""
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            try:
                parsed = json.loads(stripped)
            except json.JSONDecodeError:
                parsed = None
            if isinstance(parsed, dict):
                for key in ("prompt", "title", "summary", "desc", "text"):
                    if parsed.get(key):
                        return _flat_text(parsed[key], depth + 1)
        return value
    if isinstance(value, (int, float, bool)):
        return str(value)
    if isinstance(value, list):
        parts = [_flat_text(item, depth + 1) for item in value]
        return "\n".join(part for part in parts if part.strip())
    if isinstance(value, dict):
        for key in ("content", "text", "plainText", "summary", "title", "fileName"):
            if key in value:
                candidate = _flat_text(value[key], depth + 1)
                if candidate.strip():
                    return candidate
        parts = [_flat_text(item, depth + 1) for item in value.values()]
        return "\n".join(part for part in parts if part.strip())
    return ""


def _attachments_from(value: Any, base_dir: Path | None = None) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    def add(name: str, path: str = "", url: str = "", size: Any = None) -> None:
        name = (name or "").strip()
        path = (path or "").strip()
        url = (url or "").strip()
        if not any((name, path, url)):
            return
        if path and base_dir and not Path(path).is_absolute():
            path = str((base_dir / path).resolve())
        key = (name or Path(path).name, path or url)
        if key in seen:
            return
        seen.add(key)
        item: dict[str, Any] = {"name": name or Path(path).name or "未命名附件"}
        if path:
            item["path"] = path
        if url:
            item["url"] = url
        if isinstance(size, (int, float)):
            item["size"] = int(size)
        found.append(item)

    def walk(node: Any, depth: int = 0) -> None:
        if depth > 7 or node is None:
            return
        if isinstance(node, list):
            for item in node:
                walk(item, depth + 1)
            return
        if not isinstance(node, dict):
            return
        name = _first(node, ("fileName", "filename", "name", "title"))
        path = _first(node, ("localPath", "filePath", "path", "savedPath"))
        url = _first(node, ("downloadUrl", "url", "fileUrl", "remoteUrl"))
        size = _first(node, ("fileSize", "size", "bytes"))
        kind = str(_first(node, ("type", "elementType", "msgType", "fileType"), "")).casefold()
        looks_file = any(k in node for k in ("fileName", "filename", "filePath", "fileSize", "downloadUrl"))
        if isinstance(name, str) and (looks_file or "file" in kind or "文件" in kind):
            add(name, str(path or ""), str(url or ""), size)
        for child in node.values():
            if isinstance(child, (dict, list)):
                walk(child, depth + 1)

    walk(value)
    return found


def _qce_elements_text(elements: list[Any]) -> str:
    parts: list[str] = []
    for element in elements:
        if not isinstance(element, dict):
            continue
        text_element = element.get("textElement")
        if isinstance(text_element, dict) and text_element.get("content"):
            parts.append(str(text_element["content"]))
        file_element = element.get("fileElement")
        if isinstance(file_element, dict) and file_element.get("fileName"):
            parts.append(f"[文件] {file_element['fileName']}")
        pic_element = element.get("picElement")
        if isinstance(pic_element, dict):
            parts.append(str(pic_element.get("summary") or "[图片]"))
        ark_element = element.get("arkElement")
        if isinstance(ark_element, dict):
            raw_content = ark_element.get("content")
            parsed: Any = None
            if isinstance(raw_content, str):
                try:
                    parsed = json.loads(raw_content)
                except json.JSONDecodeError:
                    parsed = None
            if isinstance(parsed, dict):
                for key in ("prompt", "title", "desc", "summary"):
                    if parsed.get(key):
                        parts.append(str(parsed[key]))
                        break
    return "\n".join(part for part in parts if part.strip())


def _normalize_json_message(raw: dict[str, Any], base_dir: Path) -> dict[str, Any] | None:
    stamp_raw = _first(
        raw,
        ("timestamp", "msgTime", "time", "senderTime", "createTime", "msgTimeMs", "date"),
    )
    stamp = parse_datetime(stamp_raw)
    if not stamp:
        return None
    sender_obj = raw.get("sender") if isinstance(raw.get("sender"), dict) else {}
    sender = _first(
        raw,
        ("sender", "senderName", "sendMemberName", "senderNickname", "nickname", "sender_name", "from"),
        _first(sender_obj, ("nickname", "card", "name", "remark"), ""),
    )
    sender_id = _first(
        raw,
        ("senderUid", "senderUin", "senderId", "uid", "uin", "user_id"),
        _first(sender_obj, ("uid", "uin", "user_id"), ""),
    )
    elements = raw.get("elements")
    if isinstance(elements, list):
        text = _qce_elements_text(elements).strip()
    else:
        content = _first(raw, ("text", "content", "message", "msgContent", "plainText", "element"))
        text = _flat_text(content).strip()
    sender_username = str(raw.get("sender_username") or "").strip()
    if sender_username:
        prefix = sender_username + ":"
        if text.startswith(prefix):
            text = text[len(prefix):].lstrip()
    text = re.sub(r"^\d{8,}@openim:\s*", "", text, flags=re.I).strip()
    attachments = _attachments_from(raw, base_dir)
    links = list(dict.fromkeys(URL_RE.findall(text)))
    raw_type = str(_first(raw, ("type", "msgType", "messageType", "elementType"), "")).casefold()
    card = _has_nonempty_key(raw, ("arkElement", "structMsgElement", "markdownElement"))
    if attachments:
        kind = "file"
    elif card:
        kind = "card"
    elif links:
        kind = "link"
    elif any(word in raw_type for word in ("system", "notice", "revoke", "recall")):
        kind = "system"
    elif any(word in raw_type for word in ("image", "photo", "video", "emoji")):
        kind = "media"
    else:
        kind = "text"
    return {
        "id": str(_first(raw, ("id", "msgId", "message_id", "msgSeq", "seq"), "")),
        "timestamp": stamp.isoformat(timespec="seconds"),
        "sender": clip_text(str(sender or "未知成员"), 80),
        "sender_id": str(sender_id or ""),
        "type": kind,
        "text": text,
        "attachments": attachments,
        "links": links,
        "source": {"platform": "json", "raw_type": raw_type},
    }


def _html_text(fragment: str) -> str:
    import html

    clean = re.sub(r"<br\s*/?>", "\n", fragment, flags=re.I)
    clean = re.sub(r"<[^>]+>", "", clean)
    return html.unescape(clean).strip()


def _parse_wechat_html(path: Path) -> list[dict[str, Any]]:
    import html

    raw = path.read_text(encoding="utf-8", errors="replace")
    blocks = re.split(r'(?=<div class="msg\s)', raw, flags=re.I)
    messages: list[dict[str, Any]] = []
    for block in blocks[1:]:
        start = re.search(r'<div class="msg\s[^>]*>', block, flags=re.I)
        if not start:
            continue
        head = start.group(0)
        msg_id = re.search(r'msgid="([^"]*)"', head, flags=re.I)
        msg_type = re.search(r'msgtype="([^"]*)"', head, flags=re.I)
        nt = re.search(r'<div class="nt-box">(.*?)</div>', block, flags=re.I | re.S)
        nt_html = nt.group(1) if nt else ""
        sender_match = re.search(r'class="dspname[^"]*"[^>]*>(.*?)</span>', nt_html, flags=re.I | re.S)
        sender = _html_text(sender_match.group(1)) if sender_match else "未知成员"
        time_match = re.search(r"(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})", nt_html)
        stamp = parse_datetime(time_match.group(1)) if time_match else None
        if not stamp:
            continue
        body = re.search(r'<div class="content-box">(.*?)</div>\s*</div>', block, flags=re.I | re.S)
        body_html = body.group(1) if body else block
        texts = re.findall(r"<pre[^>]*>(.*?)</pre>", body_html, flags=re.I | re.S)
        text = "\n".join(_html_text(item) for item in texts).strip()
        if not text:
            text = _html_text(body_html)[:1000]
        links: list[str] = []
        attachments: list[dict[str, Any]] = []
        for anchor in re.findall(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', body_html, flags=re.I | re.S):
            href, label = anchor
            href = html.unescape(href).strip()
            if not href or href.startswith(("#", "javascript:")):
                continue
            if href.lower().startswith(("http://", "https://")):
                links.append(href)
            elif not re.search(r"\.(png|jpe?g|gif|webp|svg)(\?|$)", href, flags=re.I):
                candidate = (path.parent / href).resolve()
                attachments.append({"name": _html_text(label) or Path(href).name, "path": str(candidate)})
        raw_type = (msg_type.group(1) if msg_type else "").casefold()
        kind = "file" if attachments else ("link" if links else ("media" if raw_type in ("3", "43", "video", "image") else "text"))
        if raw_type in ("10000", "system"):
            kind = "system"
        messages.append({
            "id": msg_id.group(1) if msg_id else "",
            "timestamp": stamp.isoformat(timespec="seconds"),
            "sender": clip_text(sender, 80),
            "sender_id": "",
            "type": kind,
            "text": text,
            "attachments": attachments,
            "links": list(dict.fromkeys(links)),
            "source": {"platform": "wechat", "raw_type": raw_type},
        })
    messages.sort(key=lambda item: item["timestamp"])
    return messages


def _parse_wechat_text(path: Path) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    pattern = re.compile(r"^(.+?)\s+\((\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\):\s?(.*)$")
    for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        match = pattern.match(line)
        if not match:
            continue
        sender, stamp_raw, text = match.groups()
        stamp = parse_datetime(stamp_raw)
        if not stamp:
            continue
        links = list(dict.fromkeys(URL_RE.findall(text)))
        messages.append({
            "id": "",
            "timestamp": stamp.isoformat(timespec="seconds"),
            "sender": clip_text(sender, 80),
            "sender_id": "",
            "type": "link" if links else "text",
            "text": text,
            "attachments": [],
            "links": links,
            "source": {"platform": "wechat", "raw_type": "text"},
        })
    return messages


def _group_name_from_html(path: Path) -> str:
    raw = path.read_text(encoding="utf-8", errors="replace")[:10000]
    match = re.search(r'<span class="sname">(.*?)</span>', raw, flags=re.I | re.S)
    return _html_text(match.group(1)) if match else ""


def _find_wechat_index(path: Path) -> Path:
    if path.is_file():
        return path
    candidates = sorted(path.rglob("index.html"), key=lambda p: p.stat().st_size, reverse=True)
    if not candidates:
        candidates = sorted(path.rglob("*.html"), key=lambda p: p.stat().st_size, reverse=True)
    if not candidates:
        candidates = sorted(path.rglob("*.txt"), key=lambda p: p.stat().st_size, reverse=True)
    if not candidates:
        raise FileNotFoundError(f"目录中没有找到微信导出 HTML/TXT：{path}")
    return candidates[0]


def ingest_path(
    input_path: str | Path,
    *,
    platform: str = "auto",
    group_name: str = "",
    group_id: str = "",
    preset_alias: str = "",
    start: date | None = None,
    end: date | None = None,
    tz_name: str = "Asia/Shanghai",
) -> dict[str, Any]:
    path = Path(input_path).expanduser().resolve()
    if not path.exists():
        raise FileNotFoundError(f"输入不存在：{path}")
    platform = platform.casefold()
    messages: list[dict[str, Any]] = []
    source_type = "unknown"
    inferred_group = group_name
    if path.is_dir() or path.suffix.casefold() in (".html", ".htm"):
        target = _find_wechat_index(path) if platform in ("auto", "wechat") else path
        if target.suffix.casefold() == ".txt":
            messages = _parse_wechat_text(target)
            source_type = "wechat_text"
        else:
            messages = _parse_wechat_html(target)
            source_type = "wechat_html"
            inferred_group = inferred_group or _group_name_from_html(target)
        base = target.parent.name
    elif path.suffix.casefold() == ".json":
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
        raw_messages = payload.get("messages") or payload.get("data", {}).get("messages") or []
        if isinstance(raw_messages, dict):
            raw_messages = list(raw_messages.values())
        messages = [m for raw in raw_messages if isinstance(raw, dict) for m in [_normalize_json_message(raw, path.parent)] if m]
        if any(key in payload for key in ("chat_type", "chat_name", "exporter_version")):
            source_type = "wechat_json"
        elif "messages" in payload:
            source_type = "qce_json"
        else:
            source_type = "generic_json"
        inferred_group = inferred_group or str(
            payload.get("chat_name") or payload.get("groupName") or payload.get("group", {}).get("name") or ""
        )
        base = path.stem
    elif path.suffix.casefold() in (".txt", ".log"):
        messages = _parse_wechat_text(path)
        source_type = "wechat_text"
        base = path.stem
    else:
        raise ValueError(f"不支持的输入格式：{path.suffix}")
    messages.sort(key=lambda item: item["timestamp"])
    input_count = len(messages)
    filter_mode = "none"
    if start and end:
        range_start, range_end = date_range(start, end)
        messages = [
            m for m in messages
            if range_start <= datetime.fromisoformat(m["timestamp"]) < range_end
        ]
        filter_mode = "client_date_range"
    inferred_group = inferred_group or base
    range_payload = {
        "start": start.isoformat() if start else None,
        "end": end.isoformat() if end else None,
        "days": (end - start).days + 1 if start and end else None,
        "inclusive_end": True,
        "timezone": tz_name,
    }
    doc = {
        "schema_version": 2,
        "platform": "wechat" if "wechat" in source_type else "qq",
        "group": {"name": inferred_group, "id": group_id, "preset": preset_alias},
        "range": range_payload,
        "exported_at": now_iso(tz_name),
        "source": {"type": source_type, "path": str(path)},
        "message_count": len(messages),
        "filter_stats": {
            "input_count": input_count,
            "kept_count": len(messages),
            "dropped_count": input_count - len(messages),
            "filter_mode": filter_mode,
            "server_filtered": False,
            "client_verified": filter_mode != "none",
        },
        "messages": messages,
        "warnings": [],
    }
    return doc


def save_ingest(doc: dict[str, Any], output: Path) -> Path:
    write_json(output, doc)
    return output
