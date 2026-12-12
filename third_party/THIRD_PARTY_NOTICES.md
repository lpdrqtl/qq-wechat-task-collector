# 第三方组件与许可证

本插件把两个 Windows 原生导出项目作为独立组件使用，不把它们链接进插件代码。

## 1. QCE / NapCat Windows x64

- 项目：qq-chat-exporter
- 版本：6.4.3（NapCat Framework v4.18.42）
- Windows 资产：`NapCat-QCE-Windows-x64-v6.4.3.zip`
- SHA-256：`bf0ef6090398175a0c396dfd46912399c7531b0f35c3c4ffc7a62166ab0a616e`
- 许可证：GPL-3.0
- 许可证原文：`third_party/licenses/qq-chat-exporter-GPL-3.0.txt`
- 固定来源：<https://github.com/shuakami/qq-chat-exporter/releases/tag/v6.4.3>

## 2. WeChat Chat Export for LLM（Windows 4.1.12+）

- 项目：zhuzhangxue/wechat-chat-export
- 版本：1.4.0
- 组件形式：源码 CLI + 独立 Python 3.11/3.12 运行时依赖
- 许可证：Apache-2.0
- 许可证原文：`third_party/licenses/wechat-chat-export-APACHE-2.0.txt`
- 固定来源：<https://github.com/zhuzhangxue/wechat-chat-export/tree/v1.4.0>
- 关键依赖：`wechatauto-replica==1.2.4.4`、`pywin32`、`Pillow`、`zstandard`；依赖许可证随源码目录保留。

该组件直接读取 Windows 微信 4.1.12+ 的本地数据库，不使用 iTunes/Apple Devices 备份，也不包含 iOS 二进制。微信版本升级可能改变密钥与数据库结构，导致上游适配失效。

## 3. SnowCat V8 兼容通道（可选）

- 项目：DandanLLab/SnowCatQQ
- 版本：v6.0.0（2026-11-11）
- 适用：QQ 9.9.37-54395 x64
- 组件：`winmm-v8.dll`、`snowcat-boot.js`、`napcat.mjs`
- 许可证：NapCat Limited Redistribution License
- 许可证原文：`third_party/licenses/snowcat-NAPCCAT-LIMITED.txt`
- 固定来源：<https://github.com/DandanLLab/SnowCatQQ/tree/main/release-tools/build>
- 资产清单与 SHA-256：`vendor/snowcat-v8.json`
- 说明：发布 ZIP 不内置这三个二进制；`exporters install-v8` 首次使用时从上游下载并按清单校验 SHA-256。本地开发目录 `vendor/snowcat-v8/` 不进入发布 ZIP。
- 边界：该组件仅在用户本人已登录、可访问的 QQ 账号上使用；不绕过登录、加密或访问控制。上游许可证限制商业使用和修改后再分发，使用前请阅读原文。

## 4. 分发说明

- 本插件代码采用 MIT；各上游组件保留各自许可证。
- QCE 以独立可执行文件运行；微信组件以独立 Python 进程运行；SnowCat V8 通道作为可选启动适配器，通过 QQ 根目录的 `winmm.dll` 侧加载运行。
- 若要修改、再分发或内嵌上游代码，必须遵守对应 GPL/Apache/NapCat Limited Redistribution 许可证。
- 使用者必须有权访问相关聊天记录；本项目不提供登录绕过或访问控制绕过能力。
