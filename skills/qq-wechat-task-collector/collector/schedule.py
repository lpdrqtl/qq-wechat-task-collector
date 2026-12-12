from __future__ import annotations

import csv
import html
import re
import zipfile
from datetime import date, datetime, timedelta, timezone as dt_timezone
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from .layout import task_attachment_summary_path, task_flow_path, task_source_path
from .util import markdown_file_link, parse_datetime, write_json

COLUMNS = [
    ("开始日期", "start_date"),
    ("开始时间", "start_time"),
    ("截止日期", "due_date"),
    ("截止时间", "due_time"),
    ("活动安排", "title"),
    ("类型", "kind"),
    ("优先级", "priority"),
    ("负责人/相关人", "owners"),
    ("群聊", "group"),
    ("状态", "status"),
    ("任务文件夹", "folder"),
    ("来源消息", "message_id"),
    ("来源时间", "evidence_time"),
    ("证据摘要", "quote"),
    ("备注", "notes"),
]


def _split(value: str | None) -> tuple[str, str]:
    if not value:
        return "", ""
    stamp = parse_datetime(value)
    if not stamp:
        return "", ""
    return stamp.date().isoformat(), stamp.strftime("%H:%M")


def build_rows(
    analysis: dict[str, Any],
    *,
    task_root: Path,
    prep_days: int = 7,
    task_dirs: dict[str, str] | None = None,
) -> list[dict[str, str]]:
    group = str(analysis.get("source", {}).get("group", {}).get("name") or "群聊")
    rows: list[dict[str, str]] = []
    for event in analysis.get("events", []):
        due_dt = parse_datetime(event.get("due"))
        start_dt = parse_datetime(event.get("start"))
        if not start_dt and due_dt:
            start_dt = (due_dt - timedelta(days=prep_days)).replace(hour=9, minute=0)
        start_date, start_time = _split(start_dt.isoformat() if start_dt else "")
        due_date, due_time = _split(due_dt.isoformat() if due_dt else "")
        if event.get("all_day"):
            start_time = due_time = "全天"
        evidence = (event.get("evidence") or [{}])[0]
        folder = ""
        folder_path = ""
        folder_uri = ""
        if event.get("kind") == "task":
            from .util import safe_name

            suffix = due_date or "未定截止"
            folder = (task_dirs or {}).get(event.get("id"), f"{safe_name(event.get('title', ''), 44)}_{suffix}")
            folder_path = str((task_root / folder).resolve())
            folder_uri = Path(folder_path).as_uri()
        notes = []
        if not due_date:
            notes.append("截止日期待人工确认")
        if event.get("confidence", 0) < 0.75:
            notes.append(f"置信度 {event.get('confidence', 0):.2f}")
        rows.append({
            "start_date": start_date,
            "start_time": start_time,
            "due_date": due_date,
            "due_time": due_time,
            "title": event.get("title", ""),
            "kind": "任务" if event.get("kind") == "task" else "活动",
            "priority": {"high": "高", "medium": "中", "low": "低"}.get(event.get("priority", ""), "中"),
            "owners": "",
            "group": group,
            "status": "待确认" if not due_date or event.get("confidence", 0) < 0.75 else "待开始",
            "folder": folder,
            "folder_path": folder_path,
            "folder_uri": folder_uri,
            "message_id": evidence.get("message_id", ""),
            "evidence_time": evidence.get("timestamp", ""),
            "quote": evidence.get("quote", ""),
            "notes": "；".join(notes),
        })
    rows.sort(key=lambda row: (row["due_date"] or "9999", row["start_date"] or "9999", row["title"]))
    return rows


def _write_csv(rows: list[dict[str, str]], path: Path) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow([label for label, _ in COLUMNS])
        for row in rows:
            writer.writerow([row.get(key, "") for _, key in COLUMNS])


def _schedule_summary(rows: list[dict[str, str]]) -> dict[str, int]:
    today = date.today()
    soon = today + timedelta(days=7)
    tasks = [row for row in rows if row.get("kind") == "任务"]
    events = [row for row in rows if row.get("kind") == "活动"]
    due_rows = [row for row in rows if row.get("due_date")]
    overdue = [row for row in due_rows if row["due_date"] < today.isoformat()]
    upcoming = [row for row in due_rows if today.isoformat() <= row["due_date"] <= soon.isoformat()]
    return {
        "total": len(rows),
        "tasks": len(tasks),
        "events": len(events),
        "overdue": len(overdue),
        "next7": len(upcoming),
        "pending": sum(1 for row in rows if row.get("status") == "待确认"),
        "undated": sum(1 for row in rows if not row.get("due_date")),
    }


def _write_markdown(rows: list[dict[str, str]], path: Path, group: str) -> None:
    summary = _schedule_summary(rows)
    lines = [
        f"# {group} 日程安排",
        "",
        f"> 共 {summary['total']} 项；任务 {summary['tasks']} 项、活动 {summary['events']} 项。"
        f"逾期 {summary['overdue']} 项、未来 7 天 {summary['next7']} 项、待确认 {summary['pending']} 项。",
        "",
        "## 总览",
        "",
        "| 开始 | 截止 | 活动安排 | 类型 | 优先级 | 状态 | 任务文件夹 |",
        "|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        start = " ".join(x for x in (row["start_date"], row["start_time"]) if x)
        due = " ".join(x for x in (row["due_date"], row["due_time"]) if x)
        folder_cell = (
            markdown_file_link("打开任务文件夹", row["folder_path"])
            if row.get("folder_path")
            else "—"
        )
        values = (start, due, row["title"], row["kind"], row["priority"], row["status"], folder_cell)
        lines.append(
            "| " + " | ".join(str(value).replace("|", "\\|") for value in values) + " |"
        )
    task_rows = [row for row in rows if row.get("kind") == "任务"]
    lines.extend(["", "## 任务文件夹", ""])
    if not task_rows:
        lines.append("本次范围内没有识别到需要建立文件夹的任务。")
    for row in task_rows:
        folder = Path(row["folder_path"])
        lines.extend([
            f"### {row['title']}",
            "",
            f"- 截止：{row['due_date'] or '待确认'} {row['due_time']}",
            f"- 状态：{row['status']}；优先级：{row['priority']}",
            f"- 本地目录：{markdown_file_link('打开任务文件夹', folder)}",
            f"- 证据：{markdown_file_link('来源消息', task_source_path(folder))} · "
            f"{markdown_file_link('任务初步流程书', task_flow_path(folder))} · "
            f"{markdown_file_link('附件摘要', task_attachment_summary_path(folder))}",
        ])
        if row.get("quote"):
            lines.append(f"- 原文摘要：{row['quote']}")
        if row.get("notes"):
            lines.append(f"- 待办提示：{row['notes']}")
        lines.append("")
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def _col(index: int) -> str:
    value = ""
    while index:
        index, rem = divmod(index - 1, 26)
        value = chr(65 + rem) + value
    return value


def _minimal_xlsx(rows: list[dict[str, str]], path: Path) -> None:
    headers = [label for label, _ in COLUMNS]
    sheet_rows = []
    for row_idx, values in enumerate([headers] + [[row.get(key, "") for _, key in COLUMNS] for row in rows], start=1):
        cells = []
        for col_idx, value in enumerate(values, start=1):
            ref = f"{_col(col_idx)}{row_idx}"
            style = ' s="1"' if row_idx == 1 else ""
            cells.append(f'<c r="{ref}" t="inlineStr"{style}><is><t>{escape(str(value))}</t></is></c>')
        sheet_rows.append(f'<row r="{row_idx}">{"".join(cells)}</row>')
    widths = "".join(
        f'<col min="{idx}" max="{idx}" width="{width}" customWidth="1"/>'
        for idx, width in enumerate([12, 10, 12, 10, 42, 8, 8, 16, 20, 10, 36, 22, 20, 60, 26], start=1)
    )
    sheet = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
        f"<cols>{widths}</cols><sheetData>{''.join(sheet_rows)}</sheetData>"
        '<autoFilter ref="A1:O1"/></worksheet>'
    )
    styles = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="2"><font><sz val="10"/><name val="Microsoft YaHei"/></font>'
        '<font><b/><color rgb="FFFFFFFF"/><sz val="10"/><name val="Microsoft YaHei"/></font></fonts>'
        '<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FF1F4E79"/><bgColor indexed="64"/></patternFill></fill></fills>'
        '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/></cellXfs>'
        '</styleSheet>'
    )
    files = {
        "[Content_Types].xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
            '</Types>'
        ),
        "_rels/.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            '</Relationships>'
        ),
        "xl/workbook.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="日程安排" sheetId="1" r:id="rId1"/></sheets></workbook>'
        ),
        "xl/_rels/workbook.xml.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
            '</Relationships>'
        ),
        "xl/worksheets/sheet1.xml": sheet,
        "xl/styles.xml": styles,
    }
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)


def _write_xlsx(rows: list[dict[str, str]], path: Path) -> None:
    try:
        import openpyxl  # type: ignore
        from openpyxl.styles import Alignment, Font, PatternFill

        workbook = openpyxl.Workbook()
        sheet = workbook.active
        sheet.title = "日程安排"
        headers = [label for label, _ in COLUMNS]
        sheet.append(headers)
        for row in rows:
            sheet.append([row.get(key, "") for _, key in COLUMNS])
        fill = PatternFill("solid", fgColor="1F4E79")
        for cell in sheet[1]:
            cell.fill = fill
            cell.font = Font(color="FFFFFF", bold=True)
            cell.alignment = Alignment(horizontal="center", vertical="center")
        widths = [12, 10, 12, 10, 42, 8, 8, 16, 20, 10, 36, 22, 20, 60, 26]
        for index, width in enumerate(widths, start=1):
            sheet.column_dimensions[openpyxl.utils.get_column_letter(index)].width = width
        for row_idx, row in enumerate(sheet.iter_rows(min_row=2), start=2):
            for cell in row:
                cell.alignment = Alignment(vertical="top", wrap_text=True)
            folder_uri = rows[row_idx - 2].get("folder_uri") if row_idx - 2 < len(rows) else ""
            if folder_uri:
                folder_cell = sheet.cell(row=row_idx, column=11)
                folder_cell.hyperlink = folder_uri
                folder_cell.style = "Hyperlink"
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = f"A1:O{max(1, sheet.max_row)}"
        workbook.save(path)
    except Exception:
        _minimal_xlsx(rows, path)


def _ics_escape(value: str) -> str:
    return str(value).replace("\\", "\\\\").replace("\n", "\\n").replace(",", "\\,").replace(";", "\\;")


def _write_ics(rows: list[dict[str, str]], path: Path, timezone: str) -> None:
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//AStudio//Group Task Miner//CN", "CALSCALE:GREGORIAN"]
    for index, row in enumerate(rows, start=1):
        lines.append("BEGIN:VEVENT")
        lines.append(f"UID:gtm-{index}-{row['message_id'] or 'item'}@astudio.local")
        lines.append(f"DTSTAMP:{datetime.now(dt_timezone.utc).strftime('%Y%m%dT%H%M%SZ')}")
        if row["start_date"]:
            if row["start_time"] == "全天":
                lines.append(f"DTSTART;VALUE=DATE:{row['start_date'].replace('-', '')}")
            else:
                clock = row["start_time"].replace(":", "") or "0900"
                lines.append(f"DTSTART;TZID={timezone}:{row['start_date'].replace('-', '')}T{clock}00")
        if row["due_date"]:
            if row["due_time"] == "全天":
                end = (datetime.strptime(row["due_date"], "%Y-%m-%d") + timedelta(days=1)).strftime("%Y%m%d")
                lines.append(f"DTEND;VALUE=DATE:{end}")
            else:
                clock = row["due_time"].replace(":", "") or "2359"
                lines.append(f"DTEND;TZID={timezone}:{row['due_date'].replace('-', '')}T{clock}00")
        lines.append(f"SUMMARY:{_ics_escape(row['title'])}")
        lines.append(f"DESCRIPTION:{_ics_escape('群聊：' + row['group'] + '；证据：' + row['quote'])}")
        lines.append(f"LOCATION:{_ics_escape(row['group'])}")
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    path.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")


def render_schedule(rows: list[dict[str, str]], output_dir: Path, *, group: str, timezone: str) -> dict[str, str]:
    output_dir.mkdir(parents=True, exist_ok=True)
    xlsx = output_dir / "日程安排.xlsx"
    csv_path = output_dir / "日程安排.csv"
    md_path = output_dir / "日程安排.md"
    ics_path = output_dir / "日程安排.ics"
    _write_xlsx(rows, xlsx)
    _write_csv(rows, csv_path)
    _write_markdown(rows, md_path, group)
    _write_ics(rows, ics_path, timezone)
    write_json(output_dir / "schedule.json", rows)
    return {
        "xlsx": str(xlsx),
        "csv": str(csv_path),
        "markdown": str(md_path),
        "ics": str(ics_path),
    }


def render_notices(analysis: dict[str, Any], output_dir: Path) -> Path:
    notices = analysis.get("important_notices", [])
    lines = ["# 重要事项与通知", "", f"共 {len(notices)} 条候选；原文与消息 ID 用于追溯。", ""]
    for item in notices:
        lines.append(f"## {item.get('timestamp', '')} · {item.get('sender', '')}")
        lines.append(f"- 消息 ID：`{item.get('message_id', '')}`")
        if item.get("links"):
            lines.append("- 链接：" + " ".join(item["links"]))
        if item.get("attachments"):
            lines.append("- 附件：" + "、".join(a.get("name", "") for a in item["attachments"]))
        lines.append("\n> " + str(item.get("text", "")).replace("\n", "\n> ") + "\n")
    path = output_dir / "重要事项.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path
