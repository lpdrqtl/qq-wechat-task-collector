# 数据契约

## 1. 标准化消息 `messages.json`

```json
{
  "schema_version": 2,
  "platform": "qq",
  "group": {"name": "群名", "id": "群号", "preset": "别名"},
  "range": {"start": "2026-09-01", "end": "2026-12-31", "days": 122, "inclusive_end": true, "timezone": "Asia/Shanghai"},
  "filter_stats": {"input_count": 1000, "kept_count": 420, "dropped_count": 580, "filter_mode": "server+client", "server_filtered": true, "client_verified": true, "start_timestamp": 1788192000, "end_timestamp": 1798732799, "start_timestamp_ms": 1788192000000, "end_timestamp_ms": 1798732799999, "timestamp_unit": "seconds; qce_filter_unit=milliseconds"},
  "exported_at": "2026-09-01T10:00:00+08:00",
  "source": {"type": "qce_api", "path": "...", "adapter": "snowcat-v8", "qce_version": "6.4.3"},
  "message_count": 2,
  "messages": [
    {
      "id": "消息 ID",
      "timestamp": "2026-09-01T10:00:00+08:00",
      "sender": "昵称",
      "sender_id": "可选",
      "type": "text|file|link|system|media|card",
      "text": "原文",
      "attachments": [
        {"name": "文件名.docx", "path": "本地路径", "url": "可选", "size": 123}
      ],
      "links": ["https://..."],
      "source": {"platform": "qce", "raw_type": "1"}
    }
  ],
  "warnings": []
}
```

约束：

- `timestamp` 必须带时区，缺失时按配置时区解释。
- 日期范围结束日为闭区间；内部过滤为 `[start 00:00, end+1 00:00)`。
- `filter_stats` 必须区分 `server_filtered` 与 `client_verified`；微信模式通常前者为 false。
- `range` 必须保存 `days` 与 `inclusive_end`，便于复核。
- `text` 保留原始标点与换行；清洗只用于展示字段。
- 没有本地路径或 URL 的附件允许 `missing`，不得伪造 `saved_path`。
- 媒体消息不参与任务抽取，除非同时包含文字要求。
- `type=card` 表示 QQ 小程序/Ark/结构化卡片；默认不参与任务抽取，避免把分享卡片误建为任务。
- QCE 6.4.x 的 `filter.startTime/endTime` 使用 **毫秒**；`start_timestamp`/`end_timestamp` 仍保留秒，`start_timestamp_ms`/`end_timestamp_ms` 记录实际请求值，`timestamp_unit` 说明单位。
- `source.adapter` 记录 `snowcat-v8`、`qce` 或 `wechat_windows_native`，不记录令牌。

## 2. 分析结果 `analysis.json`

```json
{
  "schema_version": 1,
  "events": [
    {
      "id": "evt_...",
      "kind": "task|event",
      "title": "简短标题",
      "summary": "原文摘要",
      "start": "2026-09-20T09:00+08:00",
      "due": "2026-10-01T23:59+08:00",
      "all_day": false,
      "confidence": 0.83,
      "priority": "high|medium|low",
      "status": "candidate|pending_confirmation",
      "evidence": [
        {"message_id": "m1", "timestamp": "...", "sender": "...", "quote": "原文"}
      ],
      "attachments": [],
      "links": []
    }
  ],
  "important_notices": [],
  "material_queries": [],
  "warnings": [],
  "stats": {}
}
```

`kind=task` 才建立任务文件夹；会议、考试、讲座等用 `event`。事件可以有 `due`（结束时间），但不是交付任务。

## 3. 日期与时间规则

- 绝对日期：`2026-09-01`、`2026/9/1`、`2026年9月1日`。
- 月日：`9月1日`、`9/1`；如果已过去 60 天，按下一个年度解释。
- 相对日期：今天、明天、后天、大后天、本周X、下周X。
- 时刻：`18:30`、`下午6点半`、`晚上8点`。
- 截止语义优先于开始语义；`从…开始`、`…开始` 识别为开始。
- 只有日期没有时刻：任务截止默认 `23:59`，活动开始默认 `09:00`。
- 多个日期：带“截止/提交/之前”的作为截止，带“开始/从”的作为开始。
- 缺截止日期的任务仍保留，`due=null`，日程状态为“待确认”。

禁止：

- 用消息发送时间代替任务截止时间。
- 把“今天/明天”解释成运行脚本的日期；必须相对消息时间计算。
- 为补全表格而猜测年份、时区或时刻。

## 4. 任务文件夹

路径：

```text
<task_root>/<群名>/<safe_title>_<due_date>/
```

- `due_date` 为 `YYYY-MM-DD`；缺失时为 `未定截止`。
- `safe_title` 最长 44 字符，替换 Windows 非法字符，保留中文。
- 同一 `event_id` 重跑复用原文件夹；不同事件同名同日时追加 `_2`。
- 不得把任务文件夹写到 `task_root` 之外；符号链接和 `..` 必须拒绝。

## 5. 日程字段

| 列 | 含义 |
|---|---|
| 开始日期/时间 | 明确开始时间，或截止前 `default_prep_days` 天的 09:00 建议启动 |
| 截止日期/时间 | 原文截止时间；缺失为空白 |
| 活动安排 | 任务或活动标题 |
| 类型 | 任务/活动 |
| 优先级 | 高/中/低 |
| 状态 | 待确认/待开始 |
| 任务文件夹 | 相对 `task_root` 的路径 |
| 来源消息/时间/证据摘要 | 追溯字段，不得清空 |

日程同时输出 PDF、XLSX、CSV、Markdown、ICS。PDF 是首选交付格式，任务行链接到本地任务文件夹；每个任务另生成 `任务简报.pdf`。ICS 使用 `TZID=Asia/Shanghai` 或配置时区；全天事项用 `VALUE=DATE`。
