# Claude 固定出口 Skill

为 Claude 桌面端、Claude Code CLI 和指定浏览器中的 Claude 网页配置同一个固定公网 IP。出口不符、专用代理故障或校验超时时，守卫关闭现有隧道并拒绝新连接。支持以 Clash Mi、Clash Verge Rev 或其他兼容的代理客户端作为第一跳。

## 安装

从 [Releases](https://github.com/gptchongzhi/claude-fixed-egress/releases) 下载 `claude-fixed-egress.zip`，解压后把 `claude-fixed-egress` 文件夹放入 Codex 的 `skills` 目录。默认路径是 macOS 的 `~/.codex/skills` 或 Windows 的 `%USERPROFILE%\.codex\skills`。如果设置了 `CODEX_HOME`，使用该目录下的 `skills`。

在 Codex 中调用 `$claude-fixed-egress`，并告诉它你使用的代理软件和目标公网 IP。首次部署会检查系统、上游端口和防绕过能力。之后切换到已登记的出口只需提供新 IP。

## 部署与验收

- [Skill 说明](SKILL.md)
- [共同配置和断线验收](references/deployment.md)
- [Windows 10/11 部署](references/windows.md)

严格断线保护须在目标电脑上验收三个入口的出站限制。Windows 计划任务和出站限制需要在目标 Windows 机器验证。
