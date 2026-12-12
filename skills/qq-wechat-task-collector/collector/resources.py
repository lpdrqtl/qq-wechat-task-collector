from __future__ import annotations

import json
import mimetypes
import re
import shutil
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from .layout import task_attachment_dir, task_internal_dir, task_resource_dir
from .util import clip_text, safe_name, sha256_file, unique_path, write_json

DOC_EXTS = {".pdf", ".docx", ".xlsx", ".pptx", ".txt", ".md", ".csv", ".json", ".html", ".htm", ".xml", ".py", ".java", ".cpp"}
ARCHIVE_EXTS = {".zip"}


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _zip_text(path: Path, prefix: str, tags: set[str], limit: int = 12000) -> str:
    parts: list[str] = []
    with zipfile.ZipFile(path) as archive:
        infos = [info for info in archive.infolist() if info.filename.startswith(prefix) and info.filename.endswith(".xml")]
        total = 0
        for info in infos:
            if info.file_size > 20 * 1024 * 1024:
                continue
            total += info.file_size
            if total > 60 * 1024 * 1024:
                break
            try:
                root = ET.fromstring(archive.read(info))
            except ET.ParseError:
                continue
            for node in root.iter():
                if _local_name(node.tag) in tags and node.text:
                    text = node.text.strip()
                    if text:
                        parts.append(text)
            if sum(len(part) for part in parts) > limit * 2:
                break
    return "\n".join(parts)[:limit]


def extract_text(path: Path, limit: int = 12000) -> str:
    suffix = path.suffix.casefold()
    if suffix == ".docx":
        return _zip_text(path, "word/document.xml".rsplit("/", 1)[0] + "/", {"t"}, limit)
    if suffix == ".pptx":
        return _zip_text(path, "ppt/slides/slide", {"t"}, limit)
    if suffix == ".xlsx":
        try:
            import openpyxl  # type: ignore

            workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
            rows: list[str] = []
            for sheet in workbook.worksheets[:8]:
                rows.append(f"## {sheet.title}")
                for row in sheet.iter_rows(values_only=True):
                    values = [str(value) for value in row if value not in (None, "")]
                    if values:
                        rows.append(" | ".join(values))
                    if sum(len(line) for line in rows) > limit * 2:
                        break
            return "\n".join(rows)[:limit]
        except Exception:
            return _zip_text(path, "xl/", {"t"}, limit)
    if suffix == ".pdf":
        try:
            from pypdf import PdfReader  # type: ignore

            reader = PdfReader(str(path))
            texts = [(page.extract_text() or "") for page in reader.pages[:40]]
            return "\n".join(texts)[:limit]
        except Exception as exc:
            return f"[PDF 未能解析：{exc}]"
    if suffix in (".txt", ".md", ".csv", ".json", ".html", ".htm", ".xml", ".py", ".java", ".cpp"):
        raw = path.read_bytes()[: limit * 4]
        for encoding in ("utf-8-sig", "utf-8", "gb18030"):
            try:
                text = raw.decode(encoding)
                if suffix in (".html", ".htm"):
                    text = re.sub(r"<script.*?</script>|<style.*?</style>", " ", text, flags=re.I | re.S)
                    text = re.sub(r"<[^>]+>", " ", text)
                return re.sub(r"[ \t]+", " ", text)[:limit]
            except UnicodeDecodeError:
                continue
        return ""
    if suffix == ".zip":
        names: list[str] = []
        with zipfile.ZipFile(path) as archive:
            for info in archive.infolist()[:80]:
                names.append(f"{info.filename} ({info.file_size} bytes)")
        return "ZIP 内容清单：\n" + "\n".join(names)
    return ""


BLOCKED_EXTS = {".exe", ".msi", ".bat", ".cmd", ".ps1", ".vbs", ".scr", ".com", ".dll", ".jar"}


def _is_private_host(host: str) -> bool:
    import ipaddress
    import socket

    if host.casefold() in ("localhost", "127.0.0.1", "::1"):
        return True
    try:
        addresses = {item[4][0] for item in socket.getaddrinfo(host, None)}
    except OSError:
        return True
    for address in addresses:
        try:
            ip = ipaddress.ip_address(address)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                return True
        except ValueError:
            return True
    return False


def download_url(
    url: str,
    destination: Path,
    *,
    max_mb: int = 50,
    headers: dict[str, str] | None = None,
    allowed_hosts: list[str] | None = None,
    allow_private: bool = False,
) -> dict[str, Any]:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return {"status": "blocked", "url": url, "reason": "仅允许 http/https URL"}
    host = parsed.hostname.casefold()
    allowlist = [item.casefold() for item in (allowed_hosts or []) if item]
    if allowlist and not any(host == item or host.endswith("." + item) for item in allowlist):
        return {"status": "blocked", "url": url, "reason": "主机不在 allowed_hosts"}
    if _is_private_host(host) and not allow_private:
        return {"status": "blocked", "url": url, "reason": "默认禁止访问本机或私网地址"}
    request = urllib.request.Request(url, headers={"User-Agent": "AStudio-QQWeChatTaskCollector/1.0", **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            final_url = response.geturl()
            length = int(response.headers.get("Content-Length") or 0)
            if length > max_mb * 1024 * 1024:
                return {"status": "blocked", "url": url, "reason": f"文件超过 {max_mb}MB"}
            name = Path(urllib.parse.unquote(parsed.path)).name
            disposition = response.headers.get("Content-Disposition", "")
            match = re.search(r"filename\*?=(?:UTF-8''|\")?([^\";]+)", disposition, flags=re.I)
            if match:
                name = urllib.parse.unquote(match.group(1)).strip()
            name = safe_name(name or "下载文件", 100)
            if Path(name).suffix.casefold() in BLOCKED_EXTS:
                return {"status": "blocked", "url": url, "reason": "拒绝保存可执行文件"}
            destination.mkdir(parents=True, exist_ok=True)
            target = unique_path(destination / name)
            written = 0
            with target.open("wb") as handle:
                while chunk := response.read(1024 * 1024):
                    written += len(chunk)
                    if written > max_mb * 1024 * 1024:
                        handle.close()
                        target.unlink(missing_ok=True)
                        return {"status": "blocked", "url": url, "reason": f"文件超过 {max_mb}MB"}
                    handle.write(chunk)
            return {
                "status": "downloaded",
                "url": url,
                "final_url": final_url,
                "path": str(target),
                "size": written,
                "sha256": sha256_file(target),
            }
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return {"status": "failed", "url": url, "reason": str(exc)}


def _looks_like_file(url: str) -> bool:
    suffix = Path(urllib.parse.urlparse(url).path).suffix.casefold()
    return suffix in DOC_EXTS | ARCHIVE_EXTS


def materialize_attachments(
    event: dict[str, Any],
    task_dir: Path,
    *,
    download_config: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    file_resolver=None,
) -> dict[str, Any]:
    cfg = download_config or {}
    file_dir = task_attachment_dir(task_dir)
    records: list[dict[str, Any]] = []
    for item in event.get("attachments", []):
        record = dict(item)
        local = Path(str(item.get("path") or ""))
        if local.is_file():
            file_dir.mkdir(parents=True, exist_ok=True)
            target = unique_path(file_dir / safe_name(item.get("name") or local.name, 110))
            shutil.copy2(local, target)
            record.update({"status": "copied", "saved_path": str(target), "size": target.stat().st_size, "sha256": sha256_file(target)})
        elif item.get("url"):
            result = download_url(
                str(item["url"]),
                file_dir,
                max_mb=int(cfg.get("max_file_mb", 50)),
                headers=headers,
                allowed_hosts=cfg.get("allowed_hosts", []),
                allow_private=bool(cfg.get("allow_private", False)),
            )
            record.update(result)
            record["saved_path"] = result.get("path")
        elif file_resolver is not None:
            file_dir.mkdir(parents=True, exist_ok=True)
            result = file_resolver(item, file_dir)
            record.update(result)
            record["saved_path"] = result.get("saved_path") or result.get("path")
        else:
            record["status"] = "missing"
        records.append(record)
    for link in event.get("links", []):
        if not _looks_like_file(link):
            continue
        result = download_url(
            link,
            file_dir,
            max_mb=int(cfg.get("max_file_mb", 50)),
            headers=headers,
            allowed_hosts=cfg.get("allowed_hosts", []),
            allow_private=bool(cfg.get("allow_private", False)),
        )
        result["name"] = Path(urllib.parse.urlparse(link).path).name
        result["saved_path"] = result.get("path")
        records.append(result)
    summaries: list[str] = ["# 附件摘要\n"]
    for record in records:
        path = Path(str(record.get("saved_path") or ""))
        summaries.append(f"## {record.get('name') or path.name}")
        summaries.append(f"- 状态：{record.get('status')}")
        if record.get("sha256"):
            summaries.append(f"- SHA-256：`{record['sha256']}`")
        if path.is_file():
            text = extract_text(path)
            summaries.append(f"- 本地路径：`{path}`")
            summaries.append("\n```text\n" + (text.strip() or "[未提取到文本，可能是扫描件或二进制格式]") + "\n```\n")
        elif record.get("reason"):
            summaries.append(f"- 未获取原因：{record['reason']}")
        summaries.append("")
    internal = task_internal_dir(task_dir)
    write_json(internal / "attachments_index.json", records)
    summary_path = internal / "附件摘要.md"
    summary_path.write_text("\n".join(summaries), encoding="utf-8")
    return {"records": records, "summary_path": str(summary_path)}


def attach_resource(
    task_dir: Path,
    url: str,
    *,
    title: str = "",
    purpose: str = "",
    allow_external: bool = False,
    max_mb: int = 50,
) -> dict[str, Any]:
    if not allow_external:
        raise ValueError("外部资料下载需显式传入 --allow-external，并确认来源可公开访问")
    resource_dir = task_resource_dir(task_dir)
    result = download_url(url, resource_dir, max_mb=max_mb, allow_private=False)
    result["title"] = title or Path(urllib.parse.urlparse(url).path).name
    result["purpose"] = purpose
    index_path = resource_dir / "资料索引.json"
    index = json.loads(index_path.read_text(encoding="utf-8")) if index_path.exists() else []
    if result.get("path"):
        result["excerpt"] = clip_text(extract_text(Path(result["path"])), 800)
    index.append(result)
    write_json(index_path, index)
    lines = ["# 补充资料索引\n"]
    for item in index:
        lines.append(f"## {item.get('title')}")
        lines.append(f"- 来源：{item.get('url')}")
        lines.append(f"- 用途：{item.get('purpose') or '待确认'}")
        lines.append(f"- 状态：{item.get('status')}")
        if item.get("sha256"):
            lines.append(f"- SHA-256：`{item['sha256']}`")
        if item.get("excerpt"):
            lines.append("\n> " + item["excerpt"].replace("\n", "\n> "))
        lines.append("")
    (resource_dir / "资料索引.md").write_text("\n".join(lines), encoding="utf-8")
    return result
