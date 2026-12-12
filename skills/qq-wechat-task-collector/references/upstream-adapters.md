# 上游导出器适配说明

## 1. QQ：qq-chat-exporter（QCE）

- 仓库：<https://github.com/shuakami/qq-chat-exporter>
- 许可证：GPL-3.0
- 适配版本：`v6.4.3`。Windows 原生包为 `NapCat-QCE-Windows-x64-v6.4.3.zip`；QQ 9.9.37+ 使用同版本的 `NapCat-Framework-QCE-v6.4.3.zip`。
- 运行方式：Framework 解压后运行 `napiLoader.bat`；默认本地服务 `http://127.0.0.1:40653`。
- 插件通过 `runtime.py` 校验并解压运行时包，不修改上游源码，只调用本地 HTTP API。完整插件包内置原生包；SkillHub 轻量包按 `vendor/windows-bundle.json` 的固定 Release URL 下载到用户运行时目录并校验 SHA-256。Framework 运行时按需从同一上游 Release 下载并校验。

### 认证

QCE 支持 `X-Access-Token`、`Authorization: Bearer` 或 `?token=`。本插件使用请求头：

```http
X-Access-Token: <由用户在本机设置的环境变量>
```

令牌来源为 QCE 控制台输出。禁止把令牌写入 `config.json`、消息文件、日志或对话。

### 已实现的端点

| 目的 | 请求 |
|---|---|
| 健康检查 | `GET /health` |
| 群列表 | `GET /api/groups?page=1&limit=2000` |
| 拉取消息 | `POST /api/messages/fetch` |
| 群文件列表 | `GET /api/groups/{groupCode}/files?folderId=/&startIndex=0&fileCount=100` |
| 获取下载地址 | `POST /api/groups/{groupCode}/files/download` |

消息请求体：

```json
{
  "peer": {"chatType": 2, "peerUid": "群号", "peerUin": "群号"},
  "filter": {"startTime": 1788192000000, "endTime": 1798732799999},
  "page": 1,
  "limit": 200
}
```

`startTime/endTime` 是 **Unix 毫秒**（QCE 6.4.x 前端行为）；1.0.0 已修正。传秒会被当成 1970 年并从最新消息一路回翻，表现为超时。`chatType=2` 为群聊。响应按 `hasNext` 分页，消息按时间升序整理。

### 限制

- QCE 的独立模式可能对实时桥接接口返回 `503 STANDALONE_MODE`；此时用 QCE 网页导出 JSON/HTML，再 `run --input`。
- 群文件接口目前从根目录列举；深层目录文件可能无法自动映射，需在 QCE 网页下载后手工放入 `附件/`。
- 下载链接可能是临时地址；失败时保留 `missing/failed` 状态，不伪造成功。
- QCE 版本升级可能改变字段；适配器对常见字段做宽松解析，仍应在 `doctor` 后用真实群测试。

## 2. 微信：zhuzhangxue/wechat-chat-export（Windows 4.1.12+）

- 仓库：<https://github.com/zhuzhangxue/wechat-chat-export>
- 许可证：Apache-2.0
- 内置版本：`v1.4.0`，源码位于 `vendor/wechat-windows/source/`。
- 数据来源：Windows 微信 4.1.12+ 本机数据库；需要微信已登录并保持运行。
- 输出：TXT、Markdown、`chat_full_parsed.json`；可选图片、文件、语音、视频。
- 不使用 iTunes/Apple Devices 备份，不包含 iOS 二进制。

### 命令行

```text
python cli.py <群名或好友备注> --out <目录> [--images] [--files] [--voices] [--videos]
python cli.py --all --limit 20
```

插件默认执行：

```text
python cli.py <预设 group_name> --out <run目录> --files
```

微信项目本身没有日期范围参数。插件先导出完整会话，再由 `DateRange` 按 `[start 00:00, end+1 00:00)` 过滤 `chat_full_parsed.json`，并在 `filter_stats` 标记 `server_filtered=false`。

### JSON 结构

上游输出：

```json
{
  "exporter_version": "1.4.0",
  "chat_type": "group",
  "chat_name": "群名",
  "messages": [
    {
      "local_id": 123,
      "type": "文本",
      "sender": "成员昵称",
      "time": "2026-09-10 08:30:00",
      "content": "原文",
      "media": {"kind": "file", "path": "media/files/xxx.docx"}
    }
  ]
}
```

插件把 `time`、`sender`、`content`、`media.path` 映射到统一消息模型；媒体路径相对会话目录解析。

1.0.0 修复：

- `wechat.export_dir` 为空时，输出目录改为 `config.json` 同级的 `wechat-export/`，不再因为 `Path("")` 被当成当前工作目录而找不到 `chat_full_parsed.json`。
- 上游 CLI 退出后，插件会重试清理 `%TEMP%\wechat-chat-export-sensitive`；`contact__contact.db` 的短时占用不会再让成功的导出被判失败。
- 微信 `sender_username`（如 `25984982278805650@openim`）出现在正文开头时会剥离，避免标题变成数字 ID。

### 限制

- 只支持 Windows 微信 4.x；微信 3.x 不支持。
- 微信更新可能改变密钥提取或数据库结构，需升级上游适配。
- 依赖 Python 3.11/3.12 和 `wechatauto-replica==1.2.4.4`、`pywin32`；首次安装需要下载依赖。
- 本地媒体只有在本机缓存或可解密时才能导出；失败状态不能伪装成成功。
- 只处理用户本人已登录、可访问的数据，不绕过访问控制。

## 2.1 QQ 9.9.37+ Framework 兼容通道（默认）

QQ 9.9.37-54395 会拒绝 QCE 6.4.3 原生 `NapCatWinBootMain` 注入，表现为弹窗“文件已损坏，请重新安装 QQ”。上游 Issue #719/#730 仍处于打开状态，最新 QCE 发布仍是 6.4.3。

上游同版本提供的 Framework 包使用 `napimain.exe + napiloader.dll + nativeLoader.cjs`，不修改 QQ 的 `package.json`，已实测可在 9.9.37-54395 启动服务、复用本机登录态并返回群列表。

```text
适配器：framework
下载：NapCat-Framework-QCE-v6.4.3.zip
SHA-256：a455f6420f78b3fc141625d6d82b84aeabc0377c4b528b34f848cdb44cecca78
启动：napiLoader.bat <QQ.exe路径>
健康检查：http://127.0.0.1:40653/health
```

插件在 `vendor/windows-bundle.json` 固定上游地址和哈希，首次安装下载到用户运行时目录；QQ 9.9.37+ 的原生 QCE 路径会在注入前被拒绝，避免再次触发“文件已损坏”。

## 2.2 QQ 9.9.37+ V8 兼容通道（实验备选）

QQ 9.9.27 起把 Electron 入口放到 `versions\<版本>\resources\app\package.json`。原生 QCE 原生 launcher 在 9.9.37 会被 QQ 完整性检查拒绝；Framework 是首选。若 Framework 也失败，才评估 V8。

1.0.0 的 `snowcat-v8` 适配器按 DandanLLab/SnowCatQQ v6.0.0 的 V8 通道工作：

1. 在 QQ 根目录放置 `winmm.dll`（`winmm-v8.dll` 代理）、`snowcat-boot.js`、`napcat.mjs`；
2. 把 QCE 插件复制为 `plugins/snowcat-plugin-qce`（SnowCat 白名单 ID），并把 `package.json.name` 改为同名；
3. 复制 `qce-server.exe` 和 `node_modules`；
4. 写入 `config/plugins.json`，启动 `QQ.exe --enable-logging -q <UIN>`；
5. QCE 插件在 NapCat 内启动 `/api/messages/fetch`。

不修改 QQ 的 `package.json`。`exporters install-v8` 从 `vendor/snowcat-v8.json` 读取文件、SHA-256 和来源；发布 ZIP 不内置受限二进制，首次使用时下载校验。`exporters restore-qq` 可按 `.gtm-v8-installed.json` 恢复 `winmm.dll`、调试 DLL 和创建的文件。

**重要风险**：V8 的 `winmm.dll` 会留在 QQ 根目录，正常双击启动 QQ 时也会加载 `napcat.mjs`。没有 launcher 管道时，NapCat 可能抛 `EPIPE: broken pipe` 并弹 “A JavaScript error occurred in the main process”。因此 1.0.0 默认 `adapter=qce`，V8 只在明确知情时显式使用；使用完立即 `restore-qq`，再正常打开 QQ。

## 3. 兼容策略

| 输入 | 处理 |
|---|---|
| QCE API 响应 | 宽松字段映射为标准化消息 |
| QCE JSON 导出 | `messages`/`data.messages`，支持 `elements` |
| Windows 微信 JSON | `chat_full_parsed.json` 的 `messages/time/sender/content/media` |
| 微信 HTML 目录 | 选择最大的 `index.html`（兼容旧导出） |
| 微信 Text | 解析 `发送人 (YYYY-MM-DD HH:MM:SS):正文` |
| 其他 JSON | 识别常见 `text/content/msgTime/sender` 字段 |

无法识别的格式必须报错，不得静默生成空日程来掩盖失败。

## 4. Windows 运行时分发

- `vendor/qce-windows-bundle.tar.zst`：完整插件包中的 QCE Windows x64 原生包；SkillHub 轻量包省略此大文件，SHA-256 和固定下载地址仍记录在 `vendor/windows-bundle.json`。
- `vendor/windows-bundle.json.framework`：QQ 9.9.37+ 的 Framework 包地址、大小和 SHA-256；首次 `exporters install` 或 Framework 启动时按需下载。
- `vendor/wechat-windows/source/`：Windows 微信 CLI 源码与最小依赖清单。
- `exporters install`：准备 QCE 原生/Framework 压缩包（缺失时从固定 GitHub Release 下载并校验），解压运行时，创建独立 Python 3.11/3.12 venv 并安装微信依赖。
- `exporters status`：显示 QCE 目录、启动脚本、微信源码/venv 路径。
- `exporters start-qce`：启动完整 QCE；QCE 9.9.37+ 使用 `--adapter framework`，旧版可用 `qce`。只有显式 `--adapter v8` 才启用实验性 V8 通道，使用后必须 `restore-qq`。
- `exporters install-v8`：按 `vendor/snowcat-v8.json` 下载/校验并安装 V8 实验通道；`v8-status` 查看状态；`restore-qq` 恢复 QQ 原始启动。
- `exporters start-standalone`：QCE 独立浏览模式，不能导出新记录。
- 微信不需要常驻进程；每次 `run` 直接调用独立 venv 的 Python CLI。
- 运行时不写回插件目录；更新版本时通过 `--force` 重新解压/安装。
