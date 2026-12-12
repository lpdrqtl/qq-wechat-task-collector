from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .layout import (
    migrate_group_layout,
    migrate_task_layout,
    task_attachment_dir,
    task_attachment_summary_path,
    task_flow_path,
    task_info_path,
    task_internal_dir,
    task_resource_dir,
    task_source_path,
)
from .resources import materialize_attachments
from .util import (
    clip_text,
    now_iso,
    parse_datetime,
    safe_name,
    sha256_file,
    unique_path,
    write_json,
)

GENERATED_MARK = "<!-- QWTC:GENERATED -->"


def _task_folder(group_root: Path, event: dict[str, Any]) -> Path:
    due = (event.get("due") or "")[:10] or "未定截止"
    base = f"{safe_name(event.get('title', '未命名任务'), 44)}_{due}"
    candidate = group_root / base
    if not candidate.exists():
        return candidate
    migrate_task_layout(candidate)
    info_path = task_info_path(candidate)
    if info_path.exists():
        try:
            info = json.loads(info_path.read_text(encoding="utf-8"))
            if info.get("event_id") == event.get("id"):
                return candidate
        except (json.JSONDecodeError, OSError):
            pass
    for index in range(2, 100):
        alternative = group_root / f"{base}_{index}"
        if not alternative.exists():
            return alternative
    return unique_path(group_root / base)


def _phase_rows(event: dict[str, Any]) -> list[tuple[str, str, str]]:
    due = parse_datetime(event.get("due"))
    start = parse_datetime(event.get("start")) or (due - timedelta(days=7) if due else None)
    phases = [
        ("确认要求", "核对群聊原文、交付格式、负责人和验收标准。", 0.0),
        ("资料准备", "收集模板、官方说明、数据集或参考案例，记录来源。", 0.22),
        ("主体执行", "按交付物拆分工作，保留过程记录与版本。", 0.55),
        ("自检修订", "按验收标准逐项检查，处理遗漏和风险。", 0.82),
        ("提交/参加", "完成提交、签到或现场参加，并留存回执。", 1.0),
    ]
    rows = []
    for name, detail, fraction in phases:
        when = ""
        if start and due:
            when = (start + (due - start) * fraction).strftime("%Y-%m-%d %H:%M")
        rows.append((name, when or "待定", detail))
    return rows


def _workflow_doc(event: dict[str, Any], task_dir: Path) -> str:
    evidence = event.get("evidence", [])
    lines = [
        GENERATED_MARK,
        f"# {event.get('title', '未命名任务')} · 任务初步流程书",
        "",
        "> 本文件由群聊记录自动整理。日期、交付要求和责任归属应以原始消息及负责人确认结果为准。",
        "",
        "## 1. 任务结论",
        "",
        f"- 类型：{'任务' if event.get('kind') == 'task' else '活动'}",
        f"- 开始：{event.get('start') or '待确认'}",
        f"- 截止：{event.get('due') or '待确认'}",
        f"- 优先级：{event.get('priority', 'medium')}",
        f"- 提取置信度：{event.get('confidence', 0):.2f}",
        f"- 状态：{event.get('status', 'candidate')}",
        "",
        "## 2. 原始依据",
        "",
    ]
    for item in evidence:
        lines.append(f"- `{item.get('timestamp', '')}` {item.get('sender', '')}：{item.get('quote', '')}")
    lines.extend(["", "## 3. 交付物与验收标准", "", "- [ ] 根据群聊原文列出最终交付物名称、格式、命名规则和提交入口。", "- [ ] 与发布人确认是否存在补充说明、模板或评分标准。", ""])
    lines.extend(["## 4. 已获取材料", ""])
    attachment_index = task_internal_dir(task_dir) / "attachments_index.json"
    if attachment_index.exists():
        try:
            records = json.loads(attachment_index.read_text(encoding="utf-8"))
            for record in records:
                lines.append(f"- {record.get('name')}：{record.get('status')}（{record.get('saved_path') or record.get('reason', '')}）")
        except (json.JSONDecodeError, OSError):
            lines.append("- 附件索引读取失败，请查看 `.internal/attachments_index.json`。")
    if not attachment_index.exists():
        lines.append("- 群聊未提供可保存的附件。")
    resource_index = task_resource_dir(task_dir) / "资料索引.json"
    if resource_index.exists():
        try:
            resources = json.loads(resource_index.read_text(encoding="utf-8"))
            for item in resources:
                lines.append(f"- 外部资料：{item.get('title')}（{item.get('status')}）{item.get('url')}")
        except (json.JSONDecodeError, OSError):
            lines.append("- 外部资料索引读取失败，请查看 `.internal/资料/资料索引.json`。")
    lines.extend(["", "## 5. 资料缺口与检索计划", ""])
    query_path = task_internal_dir(task_dir) / "资料清单.json"
    if query_path.exists():
        try:
            queries = json.loads(query_path.read_text(encoding="utf-8")).get("queries", [])
            for query in queries:
                lines.append(f"- [ ] 检索：{query}")
        except (json.JSONDecodeError, OSError):
            pass
    lines.extend(["", "## 6. 初步执行流程", "", "| 阶段 | 建议日期 | 关键动作 |", "|---|---|---|"])
    for name, when, detail in _phase_rows(event):
        lines.append(f"| {name} | {when} | {detail} |")
    lines.extend([
        "",
        "## 7. 风险与待确认",
        "",
        "- [ ] 日期、时区或提交入口是否与群聊原文一致。",
        "- [ ] 是否存在仅在图片、语音或转发消息中的补充要求。",
        "- [ ] 附件是否为最终版本，是否需要从发布人处重新获取。",
        "- [ ] 外部资料是否来自官方或可核验来源。",
        "",
        "## 8. 下一步",
        "",
        "- [ ] 确认任务负责人和协作人。",
        "- [ ] 将本流程拆成可执行清单并加入个人日历。",
        "- [ ] 在截止前至少留出一次自检和一次缓冲。",
        "",
    ])
    return "\n".join(lines)


def _source_doc(event: dict[str, Any], group: str) -> str:
    lines = [f"# {event.get('title')} · 来源消息", "", f"群聊：{group}", ""]
    for item in event.get("evidence", []):
        lines.extend([
            f"## {item.get('timestamp', '')} · {item.get('sender', '')}",
            f"- 消息 ID：`{item.get('message_id', '')}`",
            "",
            "> " + str(item.get("quote", "")).replace("\n", "\n> "),
            "",
        ])
    if event.get("links"):
        lines.append("## 链接\n")
        lines.extend(f"- {link}" for link in event["links"])
    return "\n".join(lines)


def _write_task_docs(event: dict[str, Any], task_dir: Path, group: str, queries: list[str]) -> None:
    internal = task_internal_dir(task_dir)
    source_path = task_source_path(task_dir)
    source_path.write_text(_source_doc(event, group), encoding="utf-8")
    flowbook = task_flow_path(task_dir)
    content = _workflow_doc(event, task_dir)
    if flowbook.exists() and not flowbook.read_text(encoding="utf-8", errors="replace").startswith(GENERATED_MARK):
        (internal / "任务初步流程书.generated.md").write_text(content, encoding="utf-8")
    else:
        flowbook.write_text(content, encoding="utf-8")
    write_json(internal / "资料清单.json", {
        "task": event.get("title"),
        "queries": queries,
        "rules": [
            "只补充可公开访问的官方文档、原始数据或明确授权的资料。",
            "每个资料记录 URL、用途、获取日期和 SHA-256。",
            "不得把搜索结果摘要当作事实来源。",
        ],
    })
    context = {
        "task": event,
        "group": group,
        "attachment_summary": ".internal/附件摘要.md",
        "source_messages": ".internal/来源消息.md",
        "materials": ".internal/资料/资料索引.md",
        "instruction": "仅基于来源消息和本地材料补全计划；缺失信息明确标注待确认，不得编造日期、人物或交付要求。",
    }
    write_json(internal / "AI上下文.json", context)
    prompt = (
        "请根据 `.internal/AI上下文.json`、`.internal/来源消息.md`、`.internal/附件摘要.md` 和 "
        "`.internal/资料/资料索引.md`，完善 `.internal/任务初步流程书.md`。保留原始引用；"
        "所有新增结论必须能追溯到消息或资料；缺失字段标记为“待确认”；不要改写用户已经人工编辑的文件。"
    )
    (internal / "AI生成提示.md").write_text(prompt + "\n", encoding="utf-8")


def build_workspace(
    analysis: dict[str, Any],
    task_root: Path,
    *,
    download_config: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    file_resolver=None,
) -> dict[str, Any]:
    group = str(analysis.get("source", {}).get("group", {}).get("name") or "群聊")
    group_root = task_root / safe_name(group, 50)
    group_root.mkdir(parents=True, exist_ok=True)
    migrate_group_layout(group_root)
    query_map = {item.get("event_id"): item.get("queries", []) for item in analysis.get("material_queries", [])}
    mapping: dict[str, str] = {}
    tasks: list[dict[str, Any]] = []
    for event in analysis.get("events", []):
        if event.get("kind") != "task":
            continue
        task_dir = _task_folder(group_root, event)
        task_dir.mkdir(parents=True, exist_ok=True)
        migrate_task_layout(task_dir)
        task_attachment_dir(task_dir).mkdir(parents=True, exist_ok=True)
        task_resource_dir(task_dir).mkdir(parents=True, exist_ok=True)
        material_index_json = task_resource_dir(task_dir) / "资料索引.json"
        if not material_index_json.exists():
            write_json(material_index_json, [])
        material_index_md = task_resource_dir(task_dir) / "资料索引.md"
        if not material_index_md.exists():
            material_index_md.write_text("# 补充资料索引\n\n尚未添加外部资料。\n", encoding="utf-8")
        materialized = materialize_attachments(
            event,
            task_dir,
            download_config=download_config,
            headers=headers,
            file_resolver=file_resolver,
        )
        info_path = task_info_path(task_dir)
        created_at = now_iso() if not info_path.exists() else json.loads(info_path.read_text(encoding="utf-8")).get("created_at", now_iso())
        info = {
            "schema_version": 1,
            "event_id": event.get("id"),
            "task": event.get("title"),
            "kind": event.get("kind"),
            "start": event.get("start"),
            "due": event.get("due"),
            "priority": event.get("priority"),
            "confidence": event.get("confidence"),
            "status": event.get("status"),
            "group": group,
            "created_at": created_at,
            "updated_at": now_iso(),
            "attachments": materialized["records"],
        }
        write_json(info_path, info)
        _write_task_docs(event, task_dir, group, query_map.get(event.get("id"), []))
        mapping[event.get("id")] = str(task_dir.relative_to(task_root))
        tasks.append({
            "event_id": event.get("id"),
            "title": event.get("title"),
            "due": event.get("due"),
            "folder": str(task_dir),
            "attachments": materialized["records"],
        })
    return {"group_root": str(group_root), "task_root": str(task_root), "task_dirs": mapping, "tasks": tasks}
