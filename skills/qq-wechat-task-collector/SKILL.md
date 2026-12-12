---
name: qq-wechat-task-collector
description: 从用户有权访问的 QQ/微信群聊中按日期范围提取作业、项目、会议、报名和截止日期，生成证据可追溯的日程表、任务文件夹、附件摘要和任务初步流程书，并使用 any2pdf 输出合并后的日程总览 PDF 与任务简报 PDF。原始证据、附件和资料保存在点号开头的 .internal 隐藏目录。支持 Windows 原生 QQ/微信导出、首次运行自动检测入口、本地设置界面和默认关闭的实验性 V8 通道。仅在用户有权访问的聊天数据上使用。
metadata:
  version: 1.2.0
  display-name: QQ微信任务搜集器
  short-description: 从 QQ/微信群聊提取任务和截止日期，只输出日程总览 PDF 与任务简报 PDF，证据隐藏在 .internal。
---

# QQ微信任务搜集器

把群聊里的通知、作业和项目转成可执行工作区。确定性提取由 `scripts/collector.py` 完成；你负责复核语义、检索必要资料并把结论写清楚。

## 边界

- 只处理用户本人有权访问的聊天与文件；不绕过登录、加密或访问控制。
- 不索要或输出 QQ/微信密码、令牌、Cookie、数据库密钥。QCE 令牌只放在环境变量或当前进程内存中。
- 使用 Windows 原生导出项目：QCE 6.4.3（Windows x64）和 Windows 微信 4.1.12+ CLI。完整插件包内置 QCE；SkillHub 轻量包在首次安装运行时时从清单固定的 GitHub Release 下载并按 SHA-256 校验。许可证、源码地址和资产哈希在 `third_party/` 与 `vendor/`。
- 微信适配器直接读取本机 Windows 微信 4.x 数据库；不使用 iTunes/Apple Devices 备份，也不分发 iOS 导出器。
- 微信导出依赖 Python 3.11/3.12；`exporters install` 会尝试建立独立 venv。
- 自动抽取是候选结果，不是已确认事实。低置信度、缺日期、图片/语音中的要求必须人工确认。
- 外部资料只下载公开、官方或已授权来源；记录 URL、用途和哈希，不把搜索摘要当证据。

## 路径约定

本文件所在目录记为 `SKILL_DIR`，插件根目录为其上两级。所有命令都在 PowerShell 中运行：

```powershell
$SKILL = (Resolve-Path "<本 SKILL.md 所在目录>").Path
$CLI = Join-Path $SKILL "scripts\collector.py"
```

首次使用先读 [references/upstream-adapters.md](references/upstream-adapters.md) 确认导出器状态。修改数据契约或排障时读 [references/data-contract.md](references/data-contract.md)；涉及隐私、证据和验收时读 [references/quality-and-privacy.md](references/quality-and-privacy.md)。

## 工作流

### 1. 首次设置与自动检测

先运行：

```powershell
python $CLI setup --task-root "<任务根目录>"
```

`setup` 会：

1. 从注册表、Program Files、LocalAppData 和已保存配置检测 QQ 安装路径、版本、UIN 和数据目录。
2. 检测 Windows 微信 `Weixin.exe`、`xwechat_files/<账号>/db_storage` 和 Python 3.11/3.12。
3. 写入 `task_root`、QQ/微信路径、默认安全适配器（`qce`、`restart_qq=false`、`v8_auto_install=false`）。
4. 默认在桌面和开始菜单创建“QQ微信任务搜集器”快捷方式；不需要时加 `--no-shortcuts`。

然后安装/修复运行时：

```powershell
python $CLI exporters install
python $CLI doctor
```

如果 QCE 压缩包未随 SkillHub 包分发，`exporters install` 会下载到用户运行时目录并校验清单中的大小与 SHA-256，不会把运行时可执行文件写进任务目录。

任务根目录必须由用户明确给出；不得把聊天记录写进插件源码目录。初始化后 `doctor` 的“任务目录可写”“QQ/微信入口”“导出运行时”检查必须通过。

需要图形界面时：

```powershell
python $CLI settings
# 或双击插件根目录 launch-settings.bat
```

界面只监听 `127.0.0.1`，可设置工作目录、默认日期范围、QQ/微信参数、群聊预设，并提供“自动检测 QQ/微信”“启动 QCE（默认不改 QQ）”“安装/修复 V8 实验通道”“恢复 QQ 原始启动”“打开任务目录/最新日程”等按钮。每次启动会生成随机本地会话令牌，令牌不会写入配置文件。

### 2. 建立群聊预设

```powershell
python $CLI presets add --alias "qq-course" --platform qq `
  --group-name "课程通知群" --group-code "123456" `
  --keywords "作业,项目,实验" --priority-keywords "截止,提交"
```

群号可留空，运行时按完整群名解析；同名群必须提供群号。预设只保存群名、可选群号、关键词，不保存聊天内容。

### 3. 导出并运行

日期范围参数：

```text
--from 2026-09-01 --to 2026-12-31   自定义闭区间，结束日包含全天
--range last7d|last30d|today|this-week|this-month|last-month|last60d
--days 14                            最近 14 天（含今天）
```

不传时使用配置 `default_range`，初始为 `last30d`。`--from/--to` 优先于 `--range`，`--days` 优先于预设。输出必须检查 `range` 和 `filter_stats`。

QQ（QCE Windows x64 / Framework）：

```powershell
python $CLI exporters start-qce --wait 60
python $CLI run --preset "qq-course" --days 21
```

`setup` 检测到 QQ 9.9.37+ 时默认使用 `framework` 适配器：通过 QCE Framework 的 `napiLoader.bat` 启动 QQ，不修改 QQ 文件。QCE 6.4.3 的原生 `NapCatWinBootMain` 注入在 QQ 9.9.37-54395 会触发“QQ 文件已损坏”，适配器会在注入前拒绝该路径并提示改用 Framework。V8 仅保留为实验备选，会侧加载 `winmm.dll`，使用后必须 `exporters restore-qq`。QCE 6.4.3 的 `filter.startTime/endTime` 使用 **Unix 毫秒**；适配器已按毫秒传参，`filter_stats` 同时保留秒和毫秒字段。

微信（内置 Windows 微信 4.1.12+ CLI）：

```powershell
python $CLI run --preset "wx-notice" --days 21
```

先登录 Windows 微信并保持运行。导出器直接读取本机 Windows 微信数据，输出 `chat_full_parsed.json`；它没有日期参数，插件先导出完整会话，再按 `range` 精确过滤，并在 `filter_stats` 标记 `server_filtered=false`。默认导出文件，图片/语音/视频需在配置中显式开启。

本地导出文件仍然支持：

```powershell
python $CLI run --preset "wx-notice" --input "<微信导出目录>" `
  --from 2026-09-01 --to 2026-09-30
```

### 3.1 PDF 交付

默认启用 any2pdf 排版。用户可见层只有两个 PDF：

```text
<群目录>/日程总览.pdf
<任务文件夹>/任务简报.pdf
```

`日程总览.pdf` 合并日程表、重要事项与通知、任务简报索引、采集范围和过滤统计。`任务简报.pdf` 合并任务状态、本地跳转、来源消息、附件摘要、资料索引、资料检索建议和任务初步流程书，内容不得少于旧版分散文件。

原始证据、附件、资料、日程机器数据和运行日志全部放在点号开头的 `.internal` 目录，并在 Windows 上设置隐藏属性。旧版可见的 `_日程/`、`_运行记录/`、`交付索引.md` 和任务根目录 Markdown 会自动迁移。

PDF 主题可在设置界面选择 `warm-academic`、`classic-thesis`、`tufte`、`ieee-journal`、`elegant-book`、`chinese-red`、`ink-wash`、`github-light`、`nord-frost`、`ocean-breeze`。首次运行 `exporters install` 会创建独立 PDF venv 并安装 `reportlab`。

### 4. 复核提取结果

打开运行目录（`.internal` 为隐藏目录）：

```text
<任务根目录>/<群名>/日程总览.pdf
<任务根目录>/<群名>/.internal/runs/<run_id>/analysis.json
<任务根目录>/<群名>/.internal/schedule/日程安排.md
<任务根目录>/<群名>/.internal/schedule/重要事项.md
<任务根目录>/<群名>/.internal/交付索引.md
```

逐项核对 `events`：

- `kind=task` 才建立任务文件夹；`kind=event` 只进日程。
- `confidence < 0.75`、`status=pending_confirmation` 或缺 `due` 的事项必须标为待确认。
- 同一通知被拆成多条时，合并为一个事件，保留所有 `evidence`，不要删除原始引用。
- 只有原文明确写出的日期、负责人、地点才能写成事实；推断内容放入“待确认”。
- 需要修正标题或合并事项时，编辑 `analysis.json` 的 `events`，保留 `evidence` 和 `attachments`，然后重跑：

```powershell
python $CLI plan --analysis "<analysis.json 路径>"
```

`plan` 会按 `任务名_截止日期` 建立或复用任务文件夹，并重新生成日程。`.internal/任务初步流程书.md` 若已被人工编辑（不再以 `QWTC:GENERATED` 开头），不会被覆盖。

### 5. 阅读附件并补充资料

每个任务文件夹的用户可见文件只有 `任务简报.pdf`；其余内容位于 `.internal`：

```text
.internal/任务信息.json
.internal/来源消息.md
.internal/任务初步流程书.md
.internal/附件/
.internal/附件摘要.md
.internal/attachments_index.json
.internal/资料/
.internal/资料清单.json
.internal/AI上下文.json
.internal/AI生成提示.md
```

先读 `.internal/附件摘要.md` 和 `.internal/资料清单.json`。附件文本可能来自 DOCX/XLSX/PPTX/PDF/TXT/HTML；扫描件或压缩包可能没有可用文本，不得假装已读。

需要外部资料时：

1. 按当前环境要求先加载 `web-search-must-use`，再使用搜索。
2. 优先官方文档、原始数据、课程/主办方页面；不要用内容农场或无法核验的转载。
3. 每个任务选 1–3 个真正相关的资料，不为凑数下载。
4. 用插件记录来源并下载：

```powershell
python $CLI attach-resource --task-dir "<任务文件夹>" `
  --url "https://example.edu/course/spec" `
  --title "课程设计规范" --purpose "确认交付格式与评分标准" `
  --allow-external
```

5. 下载后读 `.internal/资料/资料索引.md`，确认状态为 `downloaded`，再运行一次 `plan` 让流程书纳入资料索引。
6. 最后才手工完善 `.internal/任务初步流程书.md`，保留来源与“待确认”标记。

### 6. 交付检查

最终回复必须说明：

- 群聊、平台、实际日期范围和消息数。
- 日程总览 PDF、任务简报 PDF、XLSX/CSV/ICS 与任务文件夹的绝对路径；PDF 中的本地链接是否可点击。
- 任务数、活动数、低置信度条目、缺截止日期条目。
- 附件下载/复制成功、失败、跳过数量；不得把 `missing` 说成已下载。
- 微信模式“整段导出后按日期过滤”的限制。
- 外部资料数量及来源；没有下载就明确说没有。

推荐快速检查：

```powershell
Get-ChildItem "<群目录>" -Force | Select-Object Name,Attributes
Get-Content "<群目录>\.internal\schedule\日程安排.md" -Encoding UTF8
Get-Content "<任务文件夹>\.internal\附件摘要.md" -Encoding UTF8 -TotalCount 60
```

## 常见故障

| 现象 | 处理 |
|---|---|
| 找不到 QQ/微信入口 | 运行 `setup --task-root "<目录>"`；检查 `doctor` 的“QQ 客户端/登录态”“微信客户端/数据目录” |
| QCE 连接失败 | 先 `exporters start-qce`；确认 QQNT 已登录、端口一致；不要猜测令牌 |
| QCE 导出一直超时/从最新消息回翻 | 确认使用毫秒 `filter`；运行 `exporters stop-qce` 后重启，必要时缩小范围 |
| QQ 提示“文件已损坏”/启动即退/EPIPE | QQ 9.9.37+ 不要使用原生 `NapCatWinBootMain`；切到 `--adapter framework`。若此前装过 V8，先 `exporters restore-qq` |
| 已登录仍要求扫码 | Framework 会使用本机 QQ 登录态；检查 UIN 和 QCE `/health`、`/api/groups`。只有 Framework 仍失败时才评估 V8 |
| 微信 `contact.db` 被拒绝访问/敏感缓存清理失败 | 插件会重试清理；确认没有并发导出，检查 `%TEMP%\wechat-chat-export-sensitive`；不要删除微信原始数据库 |
| 微信导出成功但找不到 `chat_full_parsed.json` | 检查 `wechat.export_dir`；为空时默认写到 `config.json` 同级的 `wechat-export/` |
| 微信依赖安装失败 | 需要 Python 3.11/3.12；用 `configure --wechat-python <python.exe>` 指定兼容解释器 |
| 群名匹配多个 | 在预设中补 `--group-code` |
| 附件 `missing` | 在 QCE 群文件或微信导出目录中确认文件仍在；不要把文件名当文件 |

## 示例

用户说“把课程群最近 21 天的作业和项目整理出来”：

1. `python $CLI setup --task-root "<用户目录>"`，再 `exporters install`。
2. `presets add --alias course --platform qq --group-name "课程通知群"`。
3. `exporters start-qce --wait 60`，确认 QCE 登录后运行 `run --preset course --days 21`。
4. 复核 `analysis.json`，合并重复通知，确认截止日期。
5. 读附件摘要，检索课程规范并 `attach-resource`。
6. `plan` 后完善流程书，报告日程、任务文件夹和待确认项。
