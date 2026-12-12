# QQ微信任务搜集器 1.2.1 · 项目说明

## 1. 产品定位

QQ微信任务搜集器是一个面向 AStudio 的本地优先插件。它把用户有权访问的 QQ/微信群聊，按指定日期范围转换成可执行工作区：

1. 可追溯的日程表（XLSX、CSV、Markdown、ICS）。
2. 按 `任务名_截止日期` 命名的任务文件夹。
3. 群内附件归档、文档文本抽取和附件摘要。
4. 任务初步流程书、资料检索建议和待确认清单。
5. 本地设置界面与首次运行自动检测。

产品不提供登录破解、数据库解密或访问控制绕过。自动抽取结果只是候选，必须保留证据并由用户复核。

## 2. 目标与非目标

### 目标

- 指定群聊、指定日期范围可重复导出。
- 任务与活动分离：会议/讲座/组会只进日程，任务才建文件夹。
- 每条事项至少关联一条消息 ID、时间、发送人和原文。
- 附件下载/复制失败时明确记录 `missing/failed/blocked`，不伪造成功。
- 首次运行自动检测 QQ/微信入口、数据目录和 Python，降低目标电脑配置成本。
- 本地设置界面可完成工作目录、预设、启动/停止 QCE 和打开输出目录。

### 非目标

- 不自动提交作业、报名或发送群消息。
- 不保证图片、语音、扫描 PDF 的语义完整；OCR/ASR 为后续能力。
- 不把外部网页内容当作群聊原文。
- 不承诺跨平台 GUI；当前以 Windows 10/11 x64 为主。

## 3. 总体架构

```mermaid
flowchart LR
  A[QQ / QCE（Framework / 可选 V8）] --> C[导出适配层]
  B[Windows 微信 4.x + 原生 CLI] --> C
  L[本地 JSON/HTML/TXT] --> C
  S[本地设置界面 / setup 自动检测] --> C
  C --> D[标准化消息 JSON]
  D --> E[规则提取器]
  E --> F[analysis.json 候选事件]
  F --> G[人工/AI 复核]
  G --> H[任务工作区生成器]
  H --> I[日程 XLSX/CSV/MD/ICS]
  H --> J[任务文件夹]
  J --> K[附件归档 + 文本抽取]
  G --> M[资料检索建议]
  M --> N[外部资料登记]
  N --> J
```

### 模块职责

| 模块 | 职责 |
|---|---|
| `collector/bootstrap.py` | 首次运行检测 QQ/微信入口、数据目录、Python，写入配置，创建快捷方式 |
| `collector/qq_login.py` | QQ 路径/版本/UIN 检测、快速登录参数、QCE 令牌读取、登录状态 |
| `collector/qq_v8.py` | 可选 V8 兼容层的下载、校验、安装、恢复和临时启动 |
| `collector/exporter.py` | QCE API、微信 CLI 调用、日期过滤、附件下载 |
| `collector/ingest.py` | JSON/HTML/TXT 标准化、发送者前缀和 QCE elements 清洗 |
| `collector/extract.py` | 任务/活动分类、日期抽取、证据、资料建议 |
| `collector/workspace.py` | 任务文件夹、流程书、AI 上下文、附件/资料目录 |
| `collector/resources.py` | 附件复制/下载、文档文本抽取、资料登记 |
| `collector/schedule.py` | XLSX/CSV/MD/ICS 日程和重要事项 |
| `collector/settings_ui.py` | 本地设置页面和动作 API |
| `collector/cli.py` | 命令编排、参数校验、错误输出 |

## 4. 首次运行自动适配

`python collector.py setup --task-root "<任务目录>"` 执行：

1. 通过注册表、Program Files、LocalAppData 和已保存配置查找 `QQ.exe`。
2. 读取 QQ 版本、UIN 和本地数据目录；优先使用 `Documents/Tencent Files`、`AppData/Tencent/QQ`、各盘 `Tencent Files` / `qq文件`。
3. 查找 `Weixin.exe` 和 `<微信数据目录>/<账号>/db_storage`，选择最近使用的账号。
4. 查找 Python 3.11/3.12；如果已有微信 venv，优先使用 venv。
5. 写入 `qce.qq_path`、`qce.qq_uin`、`qce.qq_data_dir`、`wechat.db_dir`、`wechat.export_dir`、`wechat.python`。
6. 默认写入安全适配器：`adapter=qce`、`restart_qq=false`、`v8_auto_install=false`。
7. 默认在桌面和开始菜单创建“QQ微信任务搜集器”快捷方式；可用 `--no-shortcuts` 关闭。

目标电脑不需要预先填写本机绝对路径。配置仍可由 `configure` 或设置界面覆盖。

## 5. 日期范围语义

- `--from/--to`：闭区间，结束日包含全天；内部按 `[start 00:00, end+1 00:00)` 过滤。
- `--range`：`today`、`last7d`、`last30d`、`this-week`、`this-month`、`last-month`、`last60d`、`lastNd`。
- `--days N`：最近 N 天（含今天）。
- 默认 `last30d`；`--from/--to` 优先于 `--range`，`--days` 优先于预设。

QQ 的 QCE 6.4.x `/api/messages/fetch` 使用 **Unix 毫秒** `filter.startTime/endTime`；适配器按毫秒传参，`filter_stats` 同时保留秒和毫秒字段。微信上游没有日期参数，插件先导出完整会话，再按日期过滤，`server_filtered=false`。

## 6. QQ 适配

### 默认路径

- QCE 6.4.3 Windows x64，启动本地 API `http://127.0.0.1:40653`。
- QQ 9.9.37+ 的 `start-qce` 默认 `adapter=framework`；旧版 QQ 使用 `adapter=qce`。
- 群列表、消息、群文件分别调用 `/api/groups`、`/api/messages/fetch`、`/api/groups/{群号}/files`。
- QCE 令牌优先从环境变量读取，其次从 `%USERPROFILE%\.qq-chat-exporter\security.json` 读取，只放当前进程内存。

### QQ 9.9.37+ 与 Framework 兼容通道

QCE 6.4.3 的原生 `NapCatWinBootMain` 注入在 QQ 9.9.37-54395 会触发“QQ 文件已损坏”。插件改用上游同版本 Framework 包：

- `napiLoader.bat + napimain.exe + napiloader.dll` 启动 QQ，不修改 `package.json`。
- Framework 包固定大小和 SHA-256，首次安装从上游 Release 下载并校验。
- 实测健康检查为 200，能够复用本机 QQ 登录态、返回群列表并调用消息接口。
- 原生 adapter 在检测到 9.9.37+ 时会在注入前拒绝，避免再次触发损坏提示。

### V8 实验备选

只有 Framework 仍失败时才评估 V8。V8 会侧加载 `winmm-v8.dll` 到 QQ 根目录，使用后必须 `exporters restore-qq`；默认配置不会自动安装或关闭 QQ。

## 7. 微信适配

- 内置 Windows 微信 4.1.12+ 原生 CLI，直接读取本地数据库，不使用 iOS/iTunes 备份。
- 需要微信已登录并运行；`setup` 自动检测 `<账号>/db_storage`。
- 输出 `chat_full_parsed.json`；插件按日期过滤。
- 微信 `sender_username`（如 `25984982278805650@openim`）出现在正文开头时剥离。
- 上游 CLI 退出后重试清理 `%TEMP%\wechat-chat-export-sensitive`；`contact__contact.db` 短时占用不会让成功导出被判失败。
- `wechat.export_dir` 为空时默认写到 `config.json` 同级的 `wechat-export/`。

## 8. 任务与活动

- `kind=task`：作业、项目、实验、论文、比赛、报名等需要交付的事项，建立任务文件夹。
- `kind=event`：会议、组会、讲座、考试、面试、培训、活动等，只进入日程。
- `confidence < 0.75`、`status=pending_confirmation` 或缺 `due` 的事项标为待确认。
- 同一通知拆成多条时合并为一个事件，保留全部 `evidence`。
- 缺失日期、负责人、地点或提交入口不得编造。

## 9. 工作区结构

用户可见层只有群目录的 `日程总览.pdf` 和每个任务文件夹的 `任务简报.pdf`；机器数据、证据和附件全部进入 `.internal` 隐藏目录。

```text
<task_root>/<群名>/
├─ 日程总览.pdf
├─ .internal/
│  ├─ schedule/日程安排.xlsx|csv|md|ics
│  ├─ schedule/重要事项.md
│  ├─ schedule/日程总览.md
│  ├─ runs/<run_id>/messages.json|analysis.json|run_manifest.json
│  └─ 交付索引.md
└─ 任务名_YYYY-MM-DD/
   ├─ 任务简报.pdf
   └─ .internal/
      ├─ 任务信息.json
      ├─ 来源消息.md
      ├─ 任务初步流程书.md
      ├─ 附件摘要.md
      ├─ attachments_index.json
      ├─ 附件/
      ├─ 资料/
      ├─ 资料清单.json
      ├─ AI上下文.json
      └─ AI生成提示.md
```

`.internal/附件/`、`.internal/资料/` 即使为空也会创建。人工编辑过的 `任务初步流程书.md` 不会被自动覆盖，生成版写入 `.generated.md`。Windows 上 `.internal` 同时设置 Hidden 属性；点号命名保证在 macOS/Linux 也默认隐藏。

旧版 1.1.0 的 `_日程/`、`_运行记录/`、`交付索引.md` 和任务根目录 Markdown 在下次运行时自动迁移到 `.internal`，不删除证据。

### 9.1 PDF 交付

PDF 渲染使用 vendored `lovstudio/any2pdf` 1.1.2（MIT），由独立 `pdf-venv` 中的 `reportlab` 驱动：

- `日程总览.pdf`：合并日程表、重要事项与通知、任务简报索引、采集范围和过滤统计，带封面、目录和统计摘要。
- `任务文件夹/任务简报.pdf`：合并任务状态、本地跳转、来源消息、附件摘要、资料索引、资料检索建议、执行流程和风险清单。
- `.internal/交付索引.md`：内部索引，列出 PDF、XLSX/ICS 和每个任务的本地文件。
- 任务文件夹、来源消息、流程书、附件摘要均使用 `file://` 可点击链接。
- PDF 主题、作者、水印、目录和任务简报开关可在设置界面或 `configure` 中调整。

## 10. 设置界面

`python collector.py settings` 或双击 `launch-settings.bat` 启动本地页面：

- 展示任务目录、QQ 客户端/登录态、QCE 健康、微信客户端/数据目录。
- 设置工作目录、默认范围、QCE 地址/适配器/QQ 号、微信导出目录/Python。
- 管理群聊预设。
- 启动/停止 QCE、自动检测 QQ/微信、安装/恢复 V8、打开任务目录/最新日程/QCE 面板。
- 仅监听 `127.0.0.1`；每次启动生成随机令牌；POST 校验 `X-QWTC-Token` 和 `Origin`；不向前端返回 QCE 令牌。

## 11. 隐私与安全

- 聊天记录、附件和资料只在本机处理。
- 不索要或输出 QQ/微信密码、令牌、Cookie 或数据库密钥。
- 外部资料默认关闭，必须显式 `--allow-external`；阻止可执行文件和私网 SSRF。
- 任务根目录不能位于插件源码目录内。
- 只处理用户本人有权访问的聊天和文件；不绕过登录、加密或访问控制。

## 12. 测试与验收

```powershell
python -m unittest discover -s tests -p "test_*.py" -v
python "skills/.system/plugin-creator/scripts/validate_plugin.py" .
python "skills/.system/skill-creator/scripts/quick_validate.py" skills/qq-wechat-task-collector
python scripts/package_plugin.py --include-tests
```

验收重点：

- 日期范围闭区间、`range`、`filter_stats` 正确。
- QCE 过滤使用毫秒，不触发全量历史回翻。
- 微信 `export_dir` 为空时输出到配置同级目录，敏感缓存清理可重试。
- 任务文件夹包含 `附件/`、`资料/`、`资料清单.json` 等要求文件。
- 低置信度/缺日期事项标记待确认。
- 插件清单、Skill 校验、ZIP 哈希通过。

## 13. 发布

- 插件版本：`1.2.1`。
- AStudio 发布包：`release/qq-wechat-task-collector-1.2.1.zip`，附 `SHA256SUMS.txt`；内置 QCE 运行时。
- SkillHub 发布包：`release/skillhub/qq-wechat-task-collector-1.2.1-skillhub.zip`；受平台 10 MiB 单文件限制，省略 QCE 大包，首次 `exporters install` 从固定 GitHub Release 下载并校验 SHA-256。
- 发布 ZIP 不内置 V8 受限二进制；首次 `install-v8` 从上游下载并按 `vendor/snowcat-v8.json` 校验。
- GitHub / SkillHub 发布需要目标账号授权；发布前确认仓库地址、可见性和 marketplace 条目。SkillHub 发布还需要至少一个可写 TEAM 命名空间。

## 14. 后续路线

- 跨运行增量任务状态和去重。
- OCR/ASR 处理图片、语音和扫描件。
- 引用消息/合并转发解析。
- 人工确认界面和日历双向同步。
- 资料检索来源评分与更稳定的 Windows 微信版本适配。
