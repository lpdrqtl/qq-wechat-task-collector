# 发布说明 · QQ微信任务搜集器 1.2.0

本文件说明 1.2.0 的打包、发布和安装方式。任何令牌、Cookie、聊天内容或本机账号信息都不得写入仓库与发布包。

## 渠道

- GitHub 源码与 Release：`https://github.com/lpdrqtl/qq-wechat-task-collector`
- GitHub v1.2.0：`https://github.com/lpdrqtl/qq-wechat-task-collector/releases/tag/v1.2.0`
- SkillHub registry：`https://skill.xfyun.cn`

## 构建

```powershell
python scripts\package_plugin.py --include-tests
python scripts\build_skillhub_package.py
```

产物：

```text
release/qq-wechat-task-collector-1.2.0.zip
release/skillhub/qq-wechat-task-collector-1.2.0-skillhub.zip
```

AStudio 插件包内置 QCE 运行时。SkillHub 限制单文件 10 MiB，因此 SkillHub 轻量包省略 `qce-windows-bundle.tar.zst`；`exporters install` 会从 `vendor/windows-bundle.json` 固定的 GitHub Release 地址下载到用户运行时目录，并校验大小与 SHA-256。

## GitHub Release

Release 必须包含：

```text
qq-wechat-task-collector-1.2.0.zip
qce-windows-bundle.tar.zst
```

第二个资产用于 SkillHub 轻量包首次安装运行时。

## SkillHub

```powershell
npm install -g @astron-team/skillhub
skillhub login --no-open --registry https://skill.xfyun.cn
skillhub whoami
skillhub publish "release/skillhub/qq-wechat-task-collector" `
  --namespace <可写命名空间> --visibility public
```

也可以通过网页 `https://skill.xfyun.cn/dashboard/publish` 上传 ZIP。发布账号必须至少是目标 TEAM 命名空间的成员；Global 是平台只读空间。若账号没有任何可写命名空间，需要平台管理员创建或邀请。

## 安全检查

发布前运行：

```powershell
rg -n "sk_[A-Za-z0-9]|ghp_|gho_|BEGIN .*PRIVATE KEY" .
```

确认：

- 只有 1.2.0 发布资产，没有历史版本 ZIP。
- ZIP 和 Git 历史不含聊天导出、真实群名、UIN、Cookie、令牌或本机用户目录。
- `vendor/snowcat-v8/` 不存在；V8 默认关闭，只能由用户显式安装并恢复。
- SkillHub 轻量包最大单文件不超过 10 MiB，文件数不超过 100。
