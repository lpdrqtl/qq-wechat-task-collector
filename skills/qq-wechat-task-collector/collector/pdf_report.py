from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from . import __version__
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


def _task_markdown(
    task: dict[str, Any],
    task_dir: Path,
    group: str,
    event: dict[str, Any] | None = None,
) -> str:
    event = event or {}
    title = str(task.get("title") or "未命名任务")
    due = str(task.get("due") or "待确认")
    start = str(event.get("start") or "待确认")
    priority = {"high": "高", "medium": "中", "low": "低"}.get(
        str(event.get("priority") or ""), "中"
    )
    confidence = float(event.get("confidence") or 0)
    status = str(event.get("status") or "candidate")
    folder = markdown_file_link("打开任务文件夹", task_dir)
    source = markdown_file_link("来源消息.md", task_dir / "来源消息.md")
    flow = markdown_file_link("任务初步流程书.md", task_dir / "任务初步流程书.md")
    attachments = markdown_file_link("附件摘要.md", task_dir / "附件摘要.md")
    resources = markdown_file_link("资料索引", task_dir / "资料" / "资料索引.md")
    lines = [
        f"> 群聊：{group}　｜　截止：{due}　｜　本文件是任务的可打印摘要。",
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
        "### 原始证据",
        "",
    ]
    evidence = event.get("evidence") or []
    if not evidence:
        lines.append("暂无可追溯证据，请查看来源消息文件。")
    for item in evidence[:10]:
        quote = str(item.get("quote") or "").strip()
        if len(quote) > 600:
            quote = quote[:600] + "…"
        lines.append(
            f"- `{item.get('timestamp', '')}` {item.get('sender', '')}"
            f"（消息 `{item.get('message_id', '')}`）：{quote}"
        )
    lines.extend(["", "### 附件状态", ""])
    attachment_rows = task.get("attachments") or []
    if not attachment_rows:
        lines.append("本次没有可用附件。")
    for record in attachment_rows[:20]:
        lines.append(
            f"- {record.get('name', '未命名附件')}：{record.get('status', 'unknown')}"
            f"（{record.get('saved_path') or record.get('reason', '')}）"
        )
    summary = _read_text(task_dir / "附件摘要.md", "本次没有可用附件摘要。")
    if len(summary) > 4000:
        summary = summary[:4000] + "\n\n…完整内容见本地附件摘要。"
    lines.extend(["", "### 附件摘要节选", "", summary])
    lines.extend([
        "",
        "### 执行流程",
        "",
        "| 阶段 | 关键动作 |",
        "|---|---|",
        "| 确认要求 | 核对群聊原文、交付格式、负责人和验收标准。 |",
        "| 资料准备 | 收集模板、官方说明或参考案例，并记录来源。 |",
        "| 主体执行 | 按交付物拆分工作，保留过程记录与版本。 |",
        "| 自检修订 | 按验收标准逐项检查遗漏和风险。 |",
        "| 提交参加 | 完成提交、签到或现场参加，并留存回执。 |",
        "",
        "### 风险与待确认",
        "",
        "- [ ] 日期、时区或提交入口是否与原文一致。",
        "- [ ] 图片、语音或转发消息中是否还有补充要求。",
        "- [ ] 附件是否为最终版本。",
        "- [ ] 已完成事项是否记录了提交回执。",
        "",
    ])
    return "\n".join(lines)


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
    schedule_md = schedule_dir / "日程安排.md"
    schedule_pdf = schedule_dir / "日程安排.pdf"
    stats = (
        f"任务 {summary['tasks']} · 活动 {summary['events']} · "
        f"未来7天 {summary['next7']} · 逾期 {summary['overdue']}"
    )
    stats2 = f"待确认 {summary['pending']} · 未定日期 {summary['undated']} · 共 {summary['total']} 项"
    _run_md2pdf(
        schedule_md,
        schedule_pdf,
        title=f"{group} 任务日程",
        subtitle="从群聊通知提取的任务、活动与截止日期",
        stats_line=stats,
        stats_line2=stats2,
        config=config,
        toc=pdf_cfg["toc"],
    )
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
                temp_md.write_text(_task_markdown(task, task_dir, group, event), encoding="utf-8")
                task_pdf = task_dir / "任务简报.pdf"
                try:
                    _run_md2pdf(
                        temp_md,
                        task_pdf,
                        title=f"{task.get('title') or '未命名任务'} · 任务简报",
                        subtitle=f"截止：{task.get('due') or '待确认'}",
                        stats_line=f"群聊任务搜集器 · {group}",
                        stats_line2="本地证据、附件摘要与执行流程",
                        config=config,
                        toc=False,
                        cover=False,
                    )
                    task_pdfs[str(task.get("event_id") or task_dir.name)] = str(task_pdf)
                    info_path = task_dir / "任务信息.json"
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
                finally:
                    temp_md.unlink(missing_ok=True)
        finally:
            try:
                build_dir.rmdir()
            except OSError:
                pass
    delivery_index = ""
    if pdf_cfg["create_delivery_index"]:
        index_path = Path(built["group_root"]) / "交付索引.md"
        lines = [
            f"# {group} 交付索引",
            "",
            f"- {markdown_file_link('日程总览 PDF', schedule_pdf)}",
            f"- {markdown_file_link('日程安排 Markdown', schedule_md)}",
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
            lines.append(f"- {markdown_file_link('来源消息', task_dir / '来源消息.md')}")
            lines.append(f"- {markdown_file_link('任务初步流程书', task_dir / '任务初步流程书.md')}")
            lines.append(f"- {markdown_file_link('附件摘要', task_dir / '附件摘要.md')}")
            lines.append("")
        index_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
        delivery_index = str(index_path)
    return {
        "enabled": True,
        "schedule_pdf": str(schedule_pdf),
        "task_pdfs": task_pdfs,
        "delivery_index": delivery_index,
        "runtime": runtime_status(config).get("pdf", {}),
    }
