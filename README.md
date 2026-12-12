# QQ微信任务搜集器 1.2.0

一个面向 AStudio 的本地优先插件：从用户有权访问的 QQ/微信群聊中按日期范围提取作业、项目、会议、报名和截止日期，生成可追溯的日程表、`任务名_截止日期` 任务文件夹、附件摘要和任务初步流程书。1.2.0 集成 any2pdf，用户可见输出只有群目录的 `日程总览.pdf` 和每个任务文件夹的 `任务简报.pdf`；证据、附件、资料和机器数据统一收进点号开头的 `.internal` 隐藏目录。

## 功能

- **QQ Windows 导出**：完整插件包内置 QCE 6.4.3 Windows x64；SkillHub 轻量包在首次安装运行时时从同一 GitHub Release 下载并按 SHA-256 校验。
- **微信 Windows 导出**：内置 Windows 微信 4.1.12+ 原生 CLI，直接读取本机数据库，不使用 iOS/iTunes 备份。
- **日期范围**：`--from/--to`、`--range`、`--days`，结束日为闭区间。
- **任务与活动区分**：任务才建立任务文件夹，会议/讲座/组会只进入日程。
- **证据保留**：每条事项保留消息 ID、时间、发送人和原文引用。
- **附件与资料**：归档群文件，抽取常见文档文本；外部资料需显式 `--allow-external`。
- **PDF 交付**：基于 lovstudio/any2pdf 的 warm-academic 等主题，生成日程总览 PDF 和每个任务的 `任务简报.pdf`，支持封面、目录、表格和可点击本地链接。
- **本地设置界面**：设置工作目录、PDF 主题/作者/水印、群聊预设、QQ/微信参数，启动/停止 QCE，打开任务目录和日程。
- **首次运行自动适配**：自动检测 QQ/WeChat 安装位置、微信数据目录、Python 3.11/3.12，并可在桌面和开始菜单创建“QQ微信任务搜集器”入口。

## 系统要求

- Windows 10/11 x64
- Python 3.10+（微信 CLI 需要 Python 3.11/3.12）
- PDF 输出首次运行会自动创建独立 venv 并安装 `reportlab`（约 5–10 MB）
- 已安装并登录 QQNT（QQ 9.9.x）
- 已安装并登录 Windows 微信 4.1.12+

## 快速开始

```powershell
$SKILL = "<插件目录>\skills\qq-wechat-task-collector"
$CLI = Join-Path $SKILL "scripts\collector.py"

# 1. 自动检测 QQ/微信、数据目录和 Python，并创建快捷方式
python $CLI setup --task-root "$env:USERPROFILE\AStudioTasks"

# 2. 安装/修复 QCE 运行时和微信 Python 运行时
python $CLI exporters install

# 3. 打开本地设置界面
python $CLI settings
# 或双击插件根目录的 launch-settings.bat
```

`setup` 会把检测结果写入配置；不想创建桌面/开始菜单快捷方式时加 `--no-shortcuts`。

SkillHub 分发包不包含 32.8 MB 的 QCE 压缩包（平台单文件上限 10 MiB）。执行 `exporters install` 时，程序从 `vendor/windows-bundle.json` 的固定 GitHub Release 地址下载到用户运行时目录，并校验大小和 SHA-256；完整 AStudio 插件包仍然离线内置该运行时。

## 群聊预设

```powershell
python $CLI presets add --alias "qq-course" --platform qq `
  --group-name "课程通知群" --group-code "123456" `
  --keywords "作业,项目,实验" --priority-keywords "截止,提交"

python $CLI presets add --alias "wx-notice" --platform wechat `
  --group-name "微信通知群" --keywords "通知,报名" --priority-keywords "截止"
```

## 运行

```powershell
# 最近 21 天
python $CLI run --preset "qq-course" --days 21

# 自定义闭区间
python $CLI run --preset "wx-notice" --from 2026-09-01 --to 2026-12-31

# 只导出，不生成工作区
python $CLI export --preset "wx-notice" --range last30d
```

所有导出都会记录 `range` 和 `filter_stats`：

- QQ：QCE 服务端按毫秒过滤，再客户端复核。
- 微信：上游先导出完整会话，再由插件按日期过滤，`server_filtered=false`。

## QQ 兼容性

QQ 9.9.37+ 默认使用 QCE Framework，通过上游 `napiLoader` 启动，不修改 QQ 文件：

```powershell
python $CLI setup --task-root "<任务目录>" --install
python $CLI exporters start-qce --adapter framework --wait 60
```

QCE 6.4.3 的原生 `NapCatWinBootMain` 注入在 QQ 9.9.37-54395 会触发“QQ 文件已损坏”，插件会在注入前拒绝该路径。Framework 包按固定 SHA-256 从上游 Release 获取，并复用本机 QQ 登录态。

V8 只是 Framework 失败后的实验备选，会侧加载 `winmm.dll`：

```powershell
python $CLI exporters install-v8
python $CLI exporters start-qce --adapter v8 --wait 60
python $CLI exporters restore-qq
```

正常使用 QQ 前必须恢复 V8。默认配置不会自动安装或启用 V8。

## 微信兼容性

- 直接读取本机 Windows 微信 4.x 数据库，需要微信已登录并运行。
- 微信数据目录通常为 `%USERPROFILE%\Documents\xwechat_files`；`setup` 会自动检测 `<账号>/db_storage`。
- 上游没有日期参数，插件先导出完整会话，再按日期过滤。
- 如果 `%TEMP%\wechat-chat-export-sensitive` 中的 `contact__contact.db` 仍被占用，插件会重试清理；不会删除微信原始数据库。

## 输出结构

用户可见层只保留两个 PDF：群目录下的 `日程总览.pdf`，以及每个任务文件夹里的 `任务简报.pdf`。原始证据、附件、资料、日程数据和运行日志全部收进点号开头的 `.internal` 目录，并在 Windows 上设置隐藏属性。

```text
<task_root>/<群名>/
├─ 日程总览.pdf                 日程、重要通知、任务简报索引、采集范围与过滤统计
├─ .internal/
│  ├─ schedule/日程安排.xlsx|csv|md|ics
│  ├─ schedule/重要事项.md
│  ├─ schedule/日程总览.md
│  ├─ runs/<run_id>/messages.json|analysis.json|run_manifest.json
│  └─ 交付索引.md
└─ 任务名_YYYY-MM-DD/
   ├─ 任务简报.pdf              合并任务状态、本地跳转、来源消息、附件、资料与流程书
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

旧版 1.1.0 的可见 `_日程/`、`_运行记录/`、`交付索引.md` 和任务根目录 Markdown 会在下一次运行时自动迁移到 `.internal`，不会删除证据或人工编辑过的流程书。

## 常用命令

```powershell
python $CLI setup --task-root "<任务目录>" [--install] [--no-shortcuts]
python $CLI doctor
python $CLI exporters status
python $CLI exporters install
python $CLI exporters start-qce --wait 60
python $CLI exporters stop-qce
python $CLI exporters restore-qq
python $CLI settings
```

## 隐私与安全

- 聊天记录、附件和资料只在本机处理。
- 不索要或输出 QQ/微信密码、令牌、Cookie 或数据库密钥。
- QCE 令牌优先从环境变量读取，其次从本机 `security.json` 读取，只保存在当前进程内存。
- 外部资料默认关闭，必须显式 `--allow-external`；阻止可执行文件和私网 SSRF。
- 只处理用户本人有权访问的聊天和文件，不绕过登录、加密或访问控制。

## 许可证

插件代码采用 MIT。QCE 为 GPL-3.0，Windows 微信导出源码为 Apache-2.0，SnowCat V8 兼容层为 NapCat Limited Redistribution License。详见 `third_party/` 和 `vendor/` 下的许可证与来源说明。
