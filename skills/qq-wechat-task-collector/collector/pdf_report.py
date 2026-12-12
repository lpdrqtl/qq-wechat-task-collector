from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from . import __version__
from .layout import (
    GROUP_PDF,
    TASK_PDF,
    group_internal_dir,
    hide_path,
    task_attachment_summary_path,
    task_flow_path,
    task_info_path,
    task_internal_dir,
    task_resource_dir,
    task_source_path,
)
from .runtime import ensure_pdf_runtime, runtime_status
from .schedule import _schedule_summary
from .util import markdown_file_link, now_iso, safe_name, write_json

SKILL_ROOT = Path(__file__).resolve().parents[1]
PDF_SCRIPT = SKILL_ROOT / "vendor" / "any2pdf" / "md2pdf.py"
DEFAULT_THEME = "warm-academic"


def _pdf_config(config: dict[str, Any]) -> dict[str, Any]:
    value = config.get("pdf") or {}
    result = {
        "enabled": value.get("enabled", True),
        "theme": str(value.get("theme") or DEFAULT_THEME),
        "author": str(value.get("author") or "QQ微信任务搜集器"),
        "watermark": str(value.get("watermark") or ""),
        "include_task_pdfs": bool(value.get("include_task_pdfs", True)),
        "create_delivery_index": bool(value.get("create_delivery_index", True)),
        "page_size": str(value.get("page_size") or "A4"),
        "toc": bool(value.get("toc", True)),
    }
    return result


def _run_md2pdf(
    markdown_path: Path,
    pdf_path: Path,
    *,
    title: str,
    subtitle: str,
    stats_line: str,
    stats_line2: str,
    config: dict[str, Any],
    toc: bool,
    cover: bool = True,
) -> None:
    pdf = _pdf_config(config)
    runtime = ensure_pdf_runtime(config)
    python = Path(runtime["python"])
    if not PDF_SCRIPT.is_file():
        raise RuntimeError(f"PDF 组件缺失：{PDF_SCRIPT}")
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    args = [
        str(python),
        str(PDF_SCRIPT),
        "--input",
        str(markdown_path),
        "--output",
        str(pdf_path),
        "--title",
        title,
        "--subtitle",
        subtitle,
        "--author",
        pdf["author"],
        "--theme",
        pdf["theme"],
        "--page-size",
        pdf["page_size"],
        "--cover",
        "true" if cover else "false",
        "--toc",
        "true" if toc else "false",
        "--header-title",
        title,
        "--stats-line",
        stats_line,
        "--stats-line2",
        stats_line2,
        "--edition-line",
        f"QQ微信任务搜集器 {__version__}",
    ]
    if pdf["watermark"]:
        args.extend(["--watermark", pdf["watermark"]])
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    completed = subprocess.run(
        args,
        cwd=str(SKILL_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
        env=env,
    )
    if completed.returncode != 0:
        raise RuntimeError(f"PDF 生成失败：{completed.stderr[-1600:] or completed.stdout[-1600:]}")
    if not pdf_path.is_file() or pdf_path.stat().st_size < 1024:
        raise RuntimeError(f"PDF 生成后文件无效：{pdf_path}")


def _read_text(path: Path, fallback: str = "") -> str:
    if not path.is_file():
        return fallback
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return f"{fallback}\n\n读取失败：{exc}"


def _flatten_markdown(text: str) -> str:
    lines: list[str] = []
    for line in text.splitlines():
        match = re.match(r"^(#{1,6})\s+(.*)$", line)
        if match:
            lines.append(f"**{match.group(2).strip()}**")
        else:
            lines.append(line)
    return "\n".join(lines).strip()


def _scope_lines(analysis: dict[str, Any]) -> list[str]:
    source = analysis.get("source") or {}
    range_info = source.get("range") or {}
    stats = analysis.get("stats") or {}
    filter_stats = source.get("filter_stats") or analysis.get("filter_stats") or {}
    lines: list[str] = []
    if range_info.get("start") or range_info.get("end"):
        timezone = range_info.get("timezone") or "Asia/Shanghai"
        lines.append(
            f"- 采集范围：{range_info.get('start') or '未指定'} 至 "
            f"{range_info.get('end') or '未指定'}（含结束日，{timezone}）"
        )
    message_count = stats.get("message_count", source.get("message_count"))
    if message_count is not None:
        lines.append(f"- 纳入消息：{message_count} 条")
    if filter_stats:
        lines.append(
            "- 过滤统计：输入 {input} 条，保留 {kept} 条，丢弃 {dropped} 条，模式 {mode}".format(
                input=filter_stats.get("input_count", "—"),
                kept=filter_stats.get("kept_count", "—"),
                dropped=filter_stats.get("dropped_count", "—"),
                mode=filter_stats.get("filter_mode", "—"),
            )
        )
    warnings = analysis.get("warnings") or []
    if warnings:
        lines.append("- 提取提示：" + "；".join(str(item) for item in warnings))
    return lines


def _query_lines(task_dir: Path) -> list[str]:
    path = task_internal_dir(task_dir) / "资料清单.json"
    if not path.is_file():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ["- 资料清单读取失败，请查看 `.internal/资料清单.json`。"]
    queries = payload.get("queries") or []
    if not queries:
        return ["- 当前没有需要额外检索的资料。"]
    return [f"- [ ] 检索：{query}" for query in queries]


def _task_markdown(
    task: dict[str, Any],
    task_dir: Path,
    group: str,
    event: dict[str, Any] | None = None,
    analysis: dict[str, Any] | None = None,
) -> str:
    event = event or {}
    analysis = analysis or {}
    title = str(task.get("title") or "未命名任务")
    due = str(task.get("due") or "待确认")
    start = str(event.get("start") or "待确认")
    priority = {"high": "高", "medium": "中", "low": "低"}.get(
        str(event.get("priority") or ""), "中"
    )
    confidence = float(event.get("confidence") or 0)
    status = str(event.get("status") or "candidate")
    folder = markdown_file_link("打开任务文件夹", task_dir)
    source = markdown_file_link("来源消息.md", task_source_path(task_dir))
    flow = markdown_file_link("任务初步流程书.md", task_flow_path(task_dir))
    attachments = markdown_file_link("附件摘要.md", task_attachment_summary_path(task_dir))
    resources = markdown_file_link("资料索引", task_resource_dir(task_dir) / "资料索引.md")
    lines = [
        f"> 群聊：{group}　｜　截止：{due}　｜　本文件合并任务状态、证据、附件和资料。",
        "",
        "### 采集范围",
        "",
    ]
    scope = _scope_lines(analysis)
    lines.extend(scope or ["- 采集范围未提供。"])
    lines.extend([
        "",
        "### 本地跳转",
        "",
        f"- {folder}",
        f"- {source}",
        f"- {flow}",
        f"- {attachments}",
        f"- {resources}",
        "",
        "### 任务状态",
        "",
        f"- 开始：{start}",
        f"- 截止：{due}",
        f"- 优先级：{priority}",
        f"- 状态：{status}",
        f"- 提取置信度：{confidence:.2f}",
        "",
        "### 附件状态",
        "",
    ])
    attachment_rows = task.get("attachments") or []
    if not attachment_rows:
        lines.append("本次没有可用附件。")
    for record in attachment_rows:
        lines.append(
            f"- {record.get('name', '未命名附件')}：{record.get('status', 'unknown')}"
            f"（{record.get('saved_path') or record.get('reason', '')}）"
        )
    sections = [
        ("来源消息", task_source_path(task_dir), "来源消息暂缺。"),
        ("附件摘要", task_attachment_summary_path(task_dir), "本次没有可用附件摘要。"),
        ("资料索引", task_resource_dir(task_dir) / "资料索引.md", "本次没有补充资料。"),
        ("任务初步流程书", task_flow_path(task_dir), "流程书暂缺。"),
    ]
    for heading, path, fallback in sections:
        body = _flatten_markdown(_read_text(path, fallback))
        lines.extend(["", f"### {heading}", "", body])
    lines.extend(["", "### 资料检索建议", ""])
    lines.extend(_query_lines(task_dir))
    return "\n".join(lines)


def _schedule_markdown(
    schedule_md: Path,
    notices_md: Path,
    built: dict[str, Any],
    task_pdfs: dict[str, str],
    analysis: dict[str, Any],
    group: str,
) -> str:
    body = _read_text(schedule_md, f"# {group} 日程安排\n")
    notices = _flatten_markdown(_read_text(notices_md, "本次没有需要单独提示的重要事项。"))
    notices = re.sub(r"^\*\*[^\n]*\*\*\s*", "", notices, count=1).strip()
    lines = [body.strip(), "", "## 重要事项与通知", "", notices or "本次没有需要单独提示的重要事项。"]
    lines.extend(["", "## 任务简报索引", ""])
    task_rows = [task for task in built.get("tasks", []) if Path(str(task.get("folder") or "")).is_dir()]
    if not task_rows:
        lines.append("本次范围内没有需要建立任务简报的任务。")
    for task in task_rows:
        task_dir = Path(str(task.get("folder") or ""))
        pdf_path = task_pdfs.get(str(task.get("event_id") or task_dir.name))
        folder_link = markdown_file_link("打开任务文件夹", task_dir)
        if pdf_path:
            lines.append(
                f"- {task.get('title') or task_dir.name}："
                f"{markdown_file_link('任务简报 PDF', Path(pdf_path))} · {folder_link}"
            )
        else:
            lines.append(f"- {task.get('title') or task_dir.name}：{folder_link}")
    scope = _scope_lines(analysis)
    lines.extend(["", "## 采集范围与过滤统计", ""])
    lines.extend(scope or ["- 采集范围未提供。"])
    return "\n".join(lines).rstrip() + "\n"


def render_pdf_bundle(
    rows: list[dict[str, str]],
    analysis: dict[str, Any],
    built: dict[str, Any],
    schedule_dir: Path,
    *,
    group: str,
    config: dict[str, Any],
) -> dict[str, Any]:
    pdf_cfg = _pdf_config(config)
    if not pdf_cfg["enabled"]:
        return {"enabled": False}
    summary = _schedule_summary(rows)
    group_root = Path(built["group_root"])
    internal = group_internal_dir(group_root)
    internal.mkdir(parents=True, exist_ok=True)
    schedule_md = schedule_dir / "日程安排.md"
    notices_md = schedule_dir / "重要事项.md"
    schedule_pdf = group_root / GROUP_PDF
    task_pdfs: dict[str, str] = {}
    if pdf_cfg["include_task_pdfs"]:
        events_by_id = {str(event.get("id")): event for event in analysis.get("events", [])}
        build_dir = schedule_dir / ".pdf-build"
        build_dir.mkdir(parents=True, exist_ok=True)
        try:
            for task in built.get("tasks", []):
                task_dir = Path(str(task.get("folder") or ""))
                if not task_dir.is_dir():
                    continue
                temp_md = build_dir / f"{safe_name(str(task.get('title') or '任务'), 40)}.md"
                event = events_by_id.get(str(task.get("event_id") or ""))
                temp_md.write_text(
                    _task_markdown(task, task_dir, group, event, analysis), encoding="utf-8"
                )
                task_pdf = task_dir / TASK_PDF
                try:
                    _run_md2pdf(
                        temp_md,
                        task_pdf,
                        title=f"{task.get('title') or '未命名任务'} · 任务简报",
                        subtitle=f"截止：{task.get('due') or '待确认'}",
                        stats_line=f"QQ微信任务搜集器 · {group}",
                        stats_line2="本地证据、附件摘要与执行流程",
                        config=config,
                        toc=False,
                        cover=False,
                    )
                    task_pdfs[str(task.get("event_id") or task_dir.name)] = str(task_pdf)
                    info_path = task_info_path(task_dir)
                    info = {}
                    if info_path.is_file():
                        try:
                            info = json.loads(info_path.read_text(encoding="utf-8"))
                        except (OSError, json.JSONDecodeError):
                            info = {}
                    info["folder_uri"] = task_dir.resolve().as_uri()
                    info["pdf_report"] = str(task_pdf)
                    info["pdf_generated_at"] = now_iso(config.get("timezone", "Asia/Shanghai"))
                    write_json(info_path, info)
                    hide_path(task_dir / ".internal")
                finally:
                    temp_md.unlink(missing_ok=True)
        finally:
            try:
                build_dir.rmdir()
            except OSError:
                pass
    combined_md = schedule_dir / "日程总览.md"
    combined_md.write_text(
        _schedule_markdown(schedule_md, notices_md, built, task_pdfs, analysis, group),
        encoding="utf-8",
    )
    stats = (
        f"任务 {summary['tasks']} · 活动 {summary['events']} · "
        f"未来7天 {summary['next7']} · 逾期 {summary['overdue']}"
    )
    stats2 = f"待确认 {summary['pending']} · 未定日期 {summary['undated']} · 共 {summary['total']} 项"
    _run_md2pdf(
        combined_md,
        schedule_pdf,
        title=f"{group} 日程总览",
        subtitle="从群聊通知提取的任务、活动与截止日期",
        stats_line=stats,
        stats_line2=stats2,
        config=config,
        toc=pdf_cfg["toc"],
    )
    legacy_pdf = schedule_dir / "日程安排.pdf"
    if legacy_pdf.is_file():
        legacy_pdf.unlink(missing_ok=True)
    delivery_index = ""
    if pdf_cfg["create_delivery_index"]:
        index_path = internal / "交付索引.md"
        lines = [
            f"# {group} 交付索引",
            "",
            f"- {markdown_file_link('日程总览 PDF', schedule_pdf)}",
            f"- {markdown_file_link('日程数据 Markdown', schedule_md)}",
            f"- {markdown_file_link('日程安排 XLSX', schedule_dir / '日程安排.xlsx')}",
            f"- {markdown_file_link('日程安排 ICS', schedule_dir / '日程安排.ics')}",
            "",
            "## 任务文件夹",
            "",
        ]
        for task in built.get("tasks", []):
            task_dir = Path(str(task.get("folder") or ""))
            if not task_dir.is_dir():
                continue
            pdf_path = task_pdfs.get(str(task.get("event_id") or task_dir.name))
            lines.append(f"### {task.get('title') or '未命名任务'}")
            lines.append("")
            lines.append(f"- {markdown_file_link('打开任务文件夹', task_dir)}")
            if pdf_path:
                lines.append(f"- {markdown_file_link('任务简报 PDF', Path(pdf_path))}")
            lines.append(f"- {markdown_file_link('来源消息', task_source_path(task_dir))}")
            lines.append(f"- {markdown_file_link('任务初步流程书', task_flow_path(task_dir))}")
            lines.append(f"- {markdown_file_link('附件摘要', task_attachment_summary_path(task_dir))}")
            lines.append("")
        index_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
        delivery_index = str(index_path)
    hide_path(internal)
    return {
        "enabled": True,
        "schedule_pdf": str(schedule_pdf),
        "task_pdfs": task_pdfs,
        "delivery_index": delivery_index,
        "runtime": runtime_status(config).get("pdf", {}),
    }
