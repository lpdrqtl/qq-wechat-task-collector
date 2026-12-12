# 发布说明 · QQ微信任务搜集器 1.0.0

本目录是发布前源码。发布需要目标平台的账号授权；不要把令牌写进仓库或本文件。

## GitHub

仓库建议名：`qq-wechat-task-collector`。

```powershell
git init -b main
git config user.name "QQ微信任务搜集器"
git config user.email "noreply@users.noreply.github.com"
git add .
git commit -m "QQ微信任务搜集器 1.0.0"
git remote add origin https://github.com/<owner>/qq-wechat-task-collector.git
git push -u origin main
```

然后在 GitHub 创建 `v1.0.0` Release，上传：

```text
release/qq-wechat-task-collector-1.0.0.zip
```

`release/*.zip` 和 `release/skillhub/` 默认不进入 Git 历史，作为 Release/Registry 资产发布。

## SkillHub

SkillHub 默认 registry：`https://skill.xfyun.cn`。

```powershell
npm install -g @astron-team/skillhub
skillhub login --token sk_xxx --registry https://skill.xfyun.cn
skillhub whoami
```

发布已扁平化的 SkillHub 包：

```powershell
skillhub publish "release/skillhub/qq-wechat-task-collector" `
  --namespace <namespace> `
  --visibility public
```

也可以上传：

```text
release/skillhub/qq-wechat-task-collector-1.0.0-skillhub.zip
```

如果 SkillHub 的附件策略拒绝 `.tar.zst` 运行时包，可先发布轻量 Skill（同一 `SKILL.md` 和 `collector/` 代码），把完整 Windows 运行时放到 GitHub Release，并在安装说明中指向 GitHub Release。

## 凭据与安全检查

- 不把 `~/.skillhub/credentials.json`、GitHub Token、QCE Token、Cookie 或微信数据库密钥写入仓库。
- 发布前运行：

```powershell
rg -n "sk_[A-Za-z0-9]|ghp_|gho_|C:\\Users|E:\\homework|D:\\qq" .
```

- 确认 `release/` 中只有 1.0.0 资产，没有历史版本 ZIP。
- 确认 `vendor/snowcat-v8/` 不存在；V8 实验通道由 `install-v8` 按 `vendor/snowcat-v8.json` 从上游下载并校验。

## 当前阻塞

- GitHub：本机保存的 `gho_` 凭据已失效，GitHub API 返回 401；内置浏览器未登录 GitHub。
- SkillHub：本机没有 `~/.skillhub/credentials.json`，内置浏览器显示未登录。

完成一次登录或提供新的 Token 后，即可按上面的命令发布。
