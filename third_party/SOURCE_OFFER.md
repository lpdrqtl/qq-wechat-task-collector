# 上游源代码获取方式

本包分发的组件均以固定版本获取。对应源代码可从以下标签获取：

## QCE 6.4.3

- 仓库：<https://github.com/shuakami/qq-chat-exporter>
- 标签：<https://github.com/shuakami/qq-chat-exporter/tree/v6.4.3>
- 源码归档：<https://github.com/shuakami/qq-chat-exporter/archive/refs/tags/v6.4.3.zip>
- 许可证：GPL-3.0

## WeChat Chat Export for LLM 1.4.0

- 仓库：<https://github.com/zhuzhangxue/wechat-chat-export>
- 标签：<https://github.com/zhuzhangxue/wechat-chat-export/tree/v1.4.0>
- 源码归档：<https://github.com/zhuzhangxue/wechat-chat-export/archive/refs/tags/v1.4.0.zip>
- 许可证：Apache-2.0

## SnowCat V8 v6.0.0（可选兼容层）

- 仓库：<https://github.com/DandanLLab/SnowCatQQ>
- 标签：<https://github.com/DandanLLab/SnowCatQQ/tree/v6.0.0>
- 源码归档：<https://github.com/DandanLLab/SnowCatQQ/archive/refs/tags/v6.0.0.zip>
- 构建产物目录：<https://github.com/DandanLLab/SnowCatQQ/tree/main/release-tools/build>
- 许可证：NapCat Limited Redistribution License（见 `third_party/licenses/snowcat-NAPCCAT-LIMITED.txt`）
- 发布 ZIP 不内置该组件的二进制；`exporters install-v8` 首次使用时从上游下载并按 `vendor/snowcat-v8.json` 校验 SHA-256。

本插件的 `vendor/wechat-windows/source/` 保存了微信 CLI 的上游源码快照及其许可证。QCE 以官方 Windows 发行包形式分发，源代码可通过上述固定标签获取。
