from __future__ import annotations

import hashlib
import re
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from .util import SCHEMA_VERSION, clip_text, now_iso, parse_datetime, tzinfo

TASK_WORDS = (
    "作业", "任务", "项目", "提交", "截止", "ddl", "deadline", "报告", "论文",
    "实验", "分组", "答辩", "比赛", "报名", "打卡", "问卷", "考核", "课程设计",
)
EVENT_WORDS = ("会议", "讲座", "分享", "活动", "考试", "面试", "宣讲", "培训", "组会", "直播", "签到", "路演")
NOTICE_WORDS = ("通知", "重要", "务必", "提醒", "@全体成员", "@所有人", "请各位", "请大家", "注意")
DIRECTIVE_WORDS = ("请", "需", "需要", "务必", "必须", "记得", "提交", "完成", "参加", "报名", "截止")
STRONG_DUE = ("截止", "截至", "ddl", "deadline", "提交", "交稿", "之前", "前完成")
FILE_EXTS = {
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".md",
    ".csv", ".zip", ".rar", ".7z", ".py", ".ipynb", ".java", ".cpp", ".c", ".h",
}
ABS_DATE_RE = re.compile(
    r"(?<![\d/])((?:20\d{2})[年./-](\d{1,2})[月./-](\d{1,2})日?)"
    r"|(?<![\d/])(?:(\d{1,2})月(\d{1,2})日)"
    r"|(?<![\d/])(\d{1,2})/(\d{1,2})(?![\d/])"
)
REL_DATE_RE = re.compile(
    r"(今天|明天|后天|大后天|今晚|明晚|"
    r"(?:(?:本|这|下)周|(?:本|这|下)星期)[一二三四五六日天]|"
    r"周[一二三四五六日天]|星期[一二三四五六日天])"
)
CLOCK_RE = re.compile(
    r"(?<!\d)(?:([01]?\d|2[0-3])[:：]([0-5]\d))"
    r"|(?:(上午|下午|晚上|晚|中午|早上)\s*(\d{1,2})\s*点(半|(\d{1,2})分?)?)"
)


def _nearest_date(raw: str, anchor: date) -> date | None:
    try:
        if re.match(r"20\d{2}", raw):
            parts = re.findall(r"\d+", raw)
            return date(int(parts[0]), int(parts[1]), int(parts[2]))
        parts = re.findall(r"\d+", raw)
        if len(parts) < 2:
            return None
        month, day = int(parts[0]), int(parts[1])
        candidate = date(anchor.year, month, day)
        if candidate < anchor - timedelta(days=60):
            candidate = date(anchor.year + 1, month, day)
        return candidate
    except ValueError:
        return None


def _relative_date(token: str, anchor: date) -> date:
    if token in ("今天", "今晚"):
        return anchor
    if token in ("明天", "明晚"):
        return anchor + timedelta(days=1)
    if token == "后天":
        return anchor + timedelta(days=2)
    if token == "大后天":
        return anchor + timedelta(days=3)
    weekdays = "一二三四五六日"
    target = weekdays.index(token[-1].replace("天", "日"))
    monday = anchor - timedelta(days=anchor.weekday())
    if token.startswith(("下周", "下星期")):
        return monday + timedelta(days=7 + target)
    if token.startswith(("本周", "这周", "本星期", "这星期")):
        return anchor + timedelta(days=target - anchor.weekday())
    offset = target - anchor.weekday()
    if offset < 0:
        offset += 7
    return anchor + timedelta(days=offset)


def _dates_in(text: str, anchor: date) -> list[dict[str, Any]]:
    tokens: list[dict[str, Any]] = []
    for match in ABS_DATE_RE.finditer(text):
        value = _nearest_date(match.group(1) or match.group(0), anchor)
        if value:
            tokens.append({"date": value, "start": match.start(), "end": match.end(), "raw": match.group(0)})
    for match in REL_DATE_RE.finditer(text):
        tokens.append({
            "date": _relative_date(match.group(1), anchor),
            "start": match.start(),
            "end": match.end(),
            "raw": match.group(1),
        })
    tokens.sort(key=lambda item: item["start"])
    return tokens


def _clock_near(text: str, pos: int, fallback: time) -> time:
    window = text[max(0, pos - 24): pos + 40]
    match = CLOCK_RE.search(window)
    if not match:
        return fallback
    if match.group(1):
        return time(int(match.group(1)), int(match.group(2)))
    hour = int(match.group(4))
    marker = match.group(3)
    if marker in ("下午", "晚上", "晚") and hour < 12:
        hour += 12
    if marker == "中午" and hour < 11:
        hour += 12
    minute = 30 if match.group(5) == "半" else int(match.group(6) or 0)
    try:
        return time(hour, minute)
    except ValueError:
        return fallback


def _classify_date(text: str, token: dict[str, Any], only: bool, fallback_due: bool) -> str:
    before = text[max(0, token["start"] - 12): token["start"]]
    after = text[token["end"]: token["end"] + 12]
    if before.rstrip().endswith(("从", "于")) or any(word in after[:8] for word in ("开始", "启动", "开幕")):
        return "start"
    due_context = (before[-8:] + " " + after[:10]).casefold()
    if any(word.casefold() in due_context for word in STRONG_DUE):
        return "due"
    if re.search(r"(?:点|:)\s*\d{0,2}\s*前", after[:16]):
        return "due"
    if only and fallback_due:
        return "due"
    return "start"


def _clean_title(text: str, attachments: list[dict[str, Any]]) -> str:
    clean = re.sub(r"https?://\S+", " ", text)
    clean = re.sub(r"@\S+\s*", "", clean)
    clean = re.sub(r"\[(图片|表情|语音|视频|文件|链接)\]", " ", clean)
    clean = re.sub(r"\s+", " ", clean).strip(" \n\t-—|")
    meeting = re.search(r"会议主题[:：]\s*([^#\n]{2,50})", clean)
    if meeting:
        return clip_text(meeting.group(1).strip(" 。；;"), 48)
    event_head = re.match(r"^((?:项目)?(?:组会|会议|讲座|分享会|活动|考试|面试|宣讲|培训|直播|路演|答辩))[：:，,\s]", clean)
    if event_head:
        return event_head.group(1)
    clean = re.sub(r"^【([^】]{2,30})】", r"\1：", clean)
    clean = re.sub(r"^关于(.+?)的通知[：:]?\s*", r"\1：", clean)
    explicit = re.search(r"(?:任务|作业|实验|项目|活动|会议|讲座|比赛|报告)\s*[:：]\s*([^。；;\n]{2,60})", clean)
    if explicit:
        candidate = explicit.group(1)
        candidate = re.split(r"[，,]\s*(?:请|截止|于|在|时间|地点)", candidate, maxsplit=1)[0]
        return clip_text(candidate.strip("《》【】 "), 48)
    subject_text = re.sub(r"^(通知|提醒|重要通知)\s*[:：]\s*", "", clean)
    about = re.match(r"^关于(.+?)的通知[：:]?\s*", subject_text)
    if about and len(about.group(1).strip()) >= 4:
        return clip_text(about.group(1).strip("《》【】 "), 48)
    directive = re.search(r"请[^。！？!?\n；;]{2,80}", clean)
    if directive:
        first = directive.group(0).strip()
    else:
        first = re.split(r"[。！？!?\n；;]", clean, maxsplit=1)[0].strip()
    if len(first) < 4 and attachments:
        stem = Path(attachments[0]["name"]).stem
        if stem:
            first = stem
    first = re.split(r"[：:]\s*(?:请|务必|于|在)", first, maxsplit=1)[0].strip()
    first = re.sub(r"^(通知|提醒|重要通知)\s*[:：]\s*", "", first)
    first = re.sub(r"^关于(.+?)的通知[：:]?\s*", r"\1", first)
    first = re.sub(r"^(请|麻烦)(大家|各位|同学们?)?\s*(于|在)?\s*", "", first)
    first = re.sub(r"^(大家好|各位同学好|同学们好|各位好)[，,。:：\s]*", "", first)
    first = re.sub(r"的同学(?=[，,]|$)", "", first)
    first = re.sub(r"[，,]\s*(?:请|麻烦)?\s*(?:在|于)?\s*(?:20\d{2}[年./-])?\d{1,2}[月./-]\d{1,2}日?.*$", "", first)
    first = re.sub(r"(于|在)\s*20\d{2}[年./-]\d{1,2}[月./-]\d{1,2}日?.*$", "", first)
    stripped = re.sub(
        r"^(?:20\d{2}[年./-])?\d{1,2}[月./-]\d{1,2}日?(?:\s*\d{1,2}[:：]\d{2})?\s*(?:前|之前)?\s*(?:提交|完成|上交)?\s*",
        "",
        first,
    )
    if len(stripped.strip(" ，,。:：")) >= 4:
        first = stripped
    first = re.sub(r"[，,]\s*(?:截止|截至|ddl|deadline).*$", "", first, flags=re.I)
    if len(first) > 32:
        first = re.split(r"[，,]", first, maxsplit=1)[0]
    first = re.sub(r"(前|之前)\s*(提交|完成|上交).*$", r"\1\2", first)
    if re.fullmatch(r"重要通知|通知|提醒", first.strip(" ，,。:：")):
        first = ""
    if len(first.strip(" ，,。:：")) < 2:
        submitted = re.search(r"(?:提交|完成|上交)\s*([^，,。；;\n]{2,30})", clean)
        if submitted:
            first = submitted.group(1)
    return clip_text(first.strip(" ，,。:："), 48) or "未命名事项"


def _candidate_from_message(message: dict[str, Any]) -> dict[str, Any] | None:
    text = str(message.get("text") or "").strip()
    if not text or message.get("type") == "system" and len(text) > 600:
        return None
    if message.get("type") == "card" or '"bizsrc"' in text or "com.tencent.miniapp" in text:
        return None
    folded = text.casefold()
    task_hit = any(word.casefold() in folded for word in TASK_WORDS)
    event_hit = any(word.casefold() in folded for word in EVENT_WORDS)
    notice_hit = any(word.casefold() in folded for word in NOTICE_WORDS)
    directive_hit = any(word.casefold() in folded for word in DIRECTIVE_WORDS)
    attachments = [a for a in message.get("attachments", []) if a.get("name")]
    if not (task_hit or event_hit or notice_hit):
        return None
    if not (directive_hit or attachments or any(word in folded for word in ("截止", "ddl", "deadline"))):
        return None
    if message.get("type") == "file" and not directive_hit and len(text.strip()) <= 120:
        return None
    anchor_dt = parse_datetime(message.get("timestamp"))
    if not anchor_dt:
        return None
    tokens = _dates_in(text, anchor_dt.date())
    strong_delivery = any(
        word.casefold() in folded
        for word in ("提交", "截止", "ddl", "deadline", "作业", "报告", "论文", "实验", "比赛", "报名", "打卡", "问卷", "答辩")
    )
    is_task = (task_hit or bool(attachments)) and not (event_hit and not strong_delivery)
    start_at: datetime | None = None
    due_at: datetime | None = None
    for index, token in enumerate(tokens):
        role = _classify_date(text, token, len(tokens) == 1, is_task)
        fallback = time(23, 59) if role == "due" else time(9, 0)
        clock = _clock_near(text, token["end"], fallback)
        value = datetime.combine(token["date"], clock, tzinfo=tzinfo())
        if role == "due" and due_at is None:
            due_at = value
        elif role == "start" and start_at is None:
            start_at = value
    if start_at and due_at and start_at > due_at:
        # 同一通知里后续的“赛题发布/路演”不能被当成报名截止任务的开始时间。
        start_at = None
    if is_task and due_at and not start_at:
        start_at = (due_at - timedelta(days=5)).replace(hour=9, minute=0)
    if is_task and start_at and not due_at and len(tokens) == 1:
        due_at = start_at.replace(hour=23, minute=59)
    if not is_task and event_hit and start_at and not due_at:
        due_at = start_at + timedelta(hours=2)
    score = 0.4
    score += 0.16 if task_hit else 0
    score += 0.12 if event_hit else 0
    score += 0.18 if tokens else 0
    score += 0.1 if any(word in folded for word in ("截止", "ddl", "deadline")) else 0
    score += 0.06 if "@全体" in text or "@所有人" in text else 0
    score += 0.05 if attachments else 0
    score += 0.04 if directive_hit else 0
    score = round(min(score, 0.98), 2)
    kind = "task" if is_task else "event"
    return {
        "id": "evt_" + hashlib.sha1(
            f"{message.get('id')}|{text}|{start_at}|{due_at}".encode("utf-8")
        ).hexdigest()[:12],
        "kind": kind,
        "title": _clean_title(text, attachments),
        "summary": clip_text(text, 240),
        "start": start_at.isoformat(timespec="minutes") if start_at else None,
        "due": due_at.isoformat(timespec="minutes") if due_at else None,
        "all_day": not bool(tokens and CLOCK_RE.search(text)),
        "confidence": score,
        "priority": "high" if score >= 0.8 else ("medium" if score >= 0.6 else "low"),
        "status": "pending_confirmation" if score < 0.75 or not due_at else "candidate",
        "evidence": [{
            "message_id": message.get("id", ""),
            "timestamp": message.get("timestamp"),
            "sender": message.get("sender", ""),
            "quote": clip_text(text, 320),
        }],
        "attachments": attachments,
        "links": message.get("links", []),
    }


def _link_nearby_files(candidates: list[dict[str, Any]], messages: list[dict[str, Any]]) -> None:
    file_messages = [m for m in messages if m.get("type") == "file" and m.get("attachments")]
    for candidate in candidates:
        cue = (candidate.get("summary") or "").casefold()
        if not any(word in cue for word in ("附件", "文件", "模板", "资料", "见群")):
            continue
        anchor = parse_datetime(candidate["evidence"][0].get("timestamp"))
        if not anchor:
            continue
        linked = 0
        for message in file_messages:
            stamp = parse_datetime(message.get("timestamp"))
            if not stamp or abs((stamp - anchor).total_seconds()) > 36 * 3600:
                continue
            names = {item.get("name") for item in candidate.get("attachments", [])}
            for item in message["attachments"]:
                if item.get("name") not in names:
                    candidate.setdefault("attachments", []).append(item)
                    names.add(item.get("name"))
            candidate["evidence"].append({
                "message_id": message.get("id", ""),
                "timestamp": message.get("timestamp"),
                "sender": message.get("sender", ""),
                "quote": "文件消息：" + "、".join(item.get("name", "") for item in message["attachments"]),
            })
            linked += 1
            if linked >= 3:
                break


def _merge_candidates(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    for item in candidates:
        key = (re.sub(r"\W+", "", item["title"]).casefold(), str(item.get("due") or ""))
        if key not in merged:
            merged[key] = item
            continue
        target = merged[key]
        target["confidence"] = max(target["confidence"], item["confidence"])
        target["attachments"] = target.get("attachments", []) + item.get("attachments", [])
        target["links"] = list(dict.fromkeys(target.get("links", []) + item.get("links", [])))
        known = {ev["message_id"] for ev in target.get("evidence", [])}
        target["evidence"].extend(ev for ev in item["evidence"] if ev["message_id"] not in known)
        if not target.get("due") and item.get("due"):
            target["due"] = item["due"]
    result = list(merged.values())
    result.sort(key=lambda item: (item.get("due") or "9999", -item["confidence"], item["title"]))
    return result


def _material_queries(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result = []
    for event in events:
        base = re.sub(r"[【】《》]", "", event["title"])[:40]
        queries = [
            f"{base} 官方 说明 要求",
            f"{base} 模板 提交 规范",
            f"{base} 截止日期 注意事项",
        ]
        if any(word in event["title"] for word in ("实验", "代码", "编程", "项目")):
            queries.insert(1, f"{base} 示例代码 文档")
        result.append({
            "event_id": event["id"],
            "title": event["title"],
            "queries": queries,
            "existing_links": event.get("links", []),
            "policy": "仅下载可公开访问的官方或原始来源；记录 URL、检索时间和用途。",
        })
    return result


def _important_notices(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    notices: list[dict[str, Any]] = []
    for message in messages:
        text = str(message.get("text") or "")
        folded = text.casefold()
        hits = [word for word in NOTICE_WORDS if word.casefold() in folded]
        if not hits and not message.get("attachments"):
            continue
        score = 1 + len(hits)
        if "@全体" in text or "@所有人" in text:
            score += 3
        if any(word in folded for word in ("截止", "ddl", "deadline")):
            score += 2
        notices.append({
            "message_id": message.get("id", ""),
            "timestamp": message.get("timestamp"),
            "sender": message.get("sender", ""),
            "score": score,
            "text": clip_text(text, 360),
            "attachments": message.get("attachments", []),
            "links": message.get("links", []),
        })
    notices.sort(key=lambda item: (-item["score"], item["timestamp"]))
    return notices[:40]


def analyze(doc: dict[str, Any], *, preset: dict[str, Any] | None = None) -> dict[str, Any]:
    preset = preset or {}
    messages = doc.get("messages", [])
    candidates = [c for message in messages if (c := _candidate_from_message(message))]
    _link_nearby_files(candidates, messages)
    events = _merge_candidates(candidates)
    for event in events:
        name = event["title"].casefold()
        for keyword in preset.get("priority_keywords", []):
            if keyword.casefold() in name:
                event["priority"] = "high"
                event["confidence"] = round(min(0.99, event["confidence"] + 0.04), 2)
                break
    notices = _important_notices(messages)
    warnings: list[str] = []
    if not messages:
        warnings.append("指定日期范围内没有消息，或导出格式无法识别。")
    if any(not item.get("due") for item in events if item["kind"] == "task"):
        warnings.append("部分任务未识别到明确截止日期，需人工确认。")
    if any(item["confidence"] < 0.6 for item in events):
        warnings.append("存在低置信度候选事项，不得直接当作已确认事实。")
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": now_iso(doc.get("range", {}).get("timezone", "Asia/Shanghai")),
        "source": {
            "platform": doc.get("platform"),
            "group": doc.get("group", {}),
            "range": doc.get("range", {}),
            "message_count": len(messages),
            "filter_stats": doc.get("filter_stats", {}),
            "source": doc.get("source", {}),
        },
        "events": events,
        "important_notices": notices,
        "material_queries": _material_queries(events),
        "warnings": warnings,
        "stats": {
            "message_count": len(messages),
            "candidate_count": len(events),
            "task_count": sum(1 for item in events if item["kind"] == "task"),
            "event_count": sum(1 for item in events if item["kind"] == "event"),
            "notice_count": len(notices),
        },
        "review_policy": {
            "evidence_required": True,
            "do_not_invent_dates": True,
            "confirm_low_confidence": True,
        },
    }
