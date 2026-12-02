# 部署和换绑

## 建立专用出口

- 桌面端、CLI 和指定网页窗口统一接入 HTTP 守卫。同机部署用 `http://127.0.0.1:<守卫端口>`，独立 VM 用宿主隔离网卡的受限转发地址。守卫连到专用 Mihomo HTTP 入口，后者只路由到一个固定出口。专用实例关闭 TUN、局域网监听和控制器。系统代理和日常节点独立使用。
- 要经订阅节点访问固定代理时，按用户提供的实际软件确认正在监听的本机端口。Clash Mi 和 Clash Verge Rev 可用 HTTP 或 mixed 入口。FlClash、v2rayN 和其他客户端按当前版本和生效的监听设置确认 HTTP、mixed 或 SOCKS5。探测该入口能连固定代理的接入地址与端口，用 `dialer-proxy` 配置第一跳。使用 SOCKS5-only 入口时加 `--first-hop-protocol socks5`。受认证的第一跳由本机私密配置提供凭据。只有 TUN 的客户端，需验证专用后端到固定代理确实经过已选择的上游；若做不到，告知客户端需要开放受控本机代理入口。用户明确规定第一跳时保持该约束，确认端口不会反向指回守卫。[Clash Mi 入站](https://clashmi.app/wiki/inbound) · [Clash Verge Rev 配置](https://github.com/clash-verge-rev/clash-verge-rev.github.io/blob/main/docs/guide/config.md) · [Mihomo 链式代理](https://wiki.metacubex.one/en/config/proxies/dialer-proxy/)
- 首次部署检查端口占用。在已有部署保留守卫对客户端暴露的端口。识别硬编码的期望公网 IP、现有多条末跳和切换脚本里的自检值。只更新受管 Claude 路径中同一出口绑定；共用的路由若服务其他应用，建独立专用实例。
- 本机私有登记文件使用 UTF-8 JSON，按公网地址登记。macOS 文件权限使用 `0600`。Windows 使用 [私有 NTFS 目录](windows.md#准备-windows-宿主)。例中地址仅示意。供货方的接入地址和对外出口允许不同。只在提供的协议明确为 HTTPS 代理时启用到代理本身的 TLS；端口号不决定协议。服务商提供 TLS 名称时可填 `sni`。认证与 endpoint 绑定，勿将旧凭据试送到未经确认的新地址。

```json
{
  "203.0.113.10": {
    "server": "proxy.example.com",
    "port": 443,
    "protocol": "https",
    "username": "provider-issued username",
    "password": "provider-issued password"
  }
}
```

登记文件通过本机已有的密钥库或安全输入生成，控制读取权限。具体凭据、账号信息和带认证的 URL 不进入 Skill、终端参数、命令历史、日志、验证输出或共享文件。若服务商授权不需要用户名和密码，两个字段均可省略。

- 使用 Python 3.11+ 和现有可信 Mihomo 核心。在用户本机的私有目录下，用全新的候选目录生成配置。脚本只写候选，换绑事务由调用方执行。以下命令从 Skill 根目录运行。把变量替换为真实路径和选定端口；启用链路时给生成命令加 `--first-hop-port <稳定的一跳端口>`。

```bash
python3 scripts/prepare.py --ip "$EXIT_IP" --registry "$REGISTRY" --out "$CANDIDATE" \
  --listen-port "$GUARD_PORT" --upstream-port "$BACKEND_PORT"
"$MIHOMO" -t -d "$CANDIDATE" -f "$CANDIDATE/mihomo.yaml"
```

- 上线前先应用客户端防绕过规则，确认受保护的客户端只允许连守卫地址和 TCP 端口。初次配置正常出口仍关闭或客户端停止时接线。换绑时可用未占用的两个端口做候选探测；明确要求立即换绑时，先停旧守卫并断开旧隧道。停止守卫再切专用后端，避免探针检查了一个后端而业务流量走另一个。把两份验收过的配置作为同一版本提交，保留权限受控的旧版本用于明确授权的回滚。
- macOS 通过两个用户级 LaunchAgent 常驻。服务参数使用本机绝对路径，后端 `ProgramArguments` 为 `[mihomo, "-d", 私有运行目录, "-f", 当前配置目录/mihomo.yaml]`，守卫为 `[python3, "-B", Skill内的scripts/egress_guard.py, 当前配置目录/guard.json]`。用 `RunAtLoad` 和 `KeepAlive`，分别配置专用标签。准备版本时使用同一目录指针，通过同文件系统上的原子重命名更新。切换时 `launchctl bootout` 旧守卫、旧后端，确认客户端端口已停和旧连接已释放，再切版本并 `bootstrap` 专用后端，最后 `bootstrap` 守卫。任何启动或验证失败都保持守卫断开，保留防绕过规则。只操作这两个服务。遇有现有名称或端口冲突，先定位实际进程和应用范围。

## 绑定客户端和封堵绕过

- **Claude Code CLI** 在用户配置的 `env` 合并 `HTTP_PROXY`、`HTTPS_PROXY` 及相应小写变量到同一个 HTTP 入口。检查项目或托管配置、shell 注入和实际进程代理优先级。清除对 Claude、模型 API 和第三方网关的 `NO_PROXY` 匹配，同时检查大、小写版本和通配符。原有鉴权、`ANTHROPIC_BASE_URL` 和模型设置保留。现有会话需重新启动方可使用新入口。防绕过覆盖 CLI 本体、启动器和代它联网的本机子进程。[Claude Code 网络配置](https://code.claude.com/docs/en/network-config)
- **Claude 桌面端** 优先沿用已验证生效的应用启动方式。否则为支持 Electron 参数的版本配置专用启动器，给实际应用进程传 `--proxy-server=http://127.0.0.1:<守卫端口>` 及前述进程级 HTTP 代理环境。分别验证主进程、网络辅助进程、登录、自动更新、本地推理网关和内置 Code。桌面启动参数需以实际连接为准，Electron 代理参数不足以约束原生更新器和独立子进程。防绕过策略保持开启，默认保留自动更新，完整报告被策略阻断的功能。[Electron 参数](https://www.electronjs.org/docs/latest/api/command-line-switches/) · [Claude 桌面管理](https://support.claude.com/en/articles/12622667-enterprise-configuration-for-claude-desktop)
- **Claude 网页端** 默认用用户选定的专用窗口或独立浏览器实例。比特浏览器用自定义 HTTP 代理，填写当前运行环境能访问的守卫地址和端口。用本地 API 时先读取目标窗口 ID，根据当前文档做局部更新，只动目标窗口；开启网络不通时停止打开（支持时）。Chrome 可用专用进程和独立 `--user-data-dir` 配合固定服务器代理。检查该次启动的实际进程、代理设置、扩展/PAC、例外与 QUIC/WebRTC。普通浏览器继续按用户指定的范围工作。若要求其他浏览器也无法从别的 IP 访问 Claude，需要为那些入口落实托管的 URL 限制或同等网络隔离，并逐个验收。[比特浏览器本地 API](https://doc.bitbrowser.cn/api-jie-kou-wen-dang/liu-lan-qi-jie-kou) · [Chromium 代理行为](https://chromium.googlesource.com/chromium/src.git/+/refs/heads/lkgr/net/docs/proxy.md)
- **严格防绕过** 用设备现有的出站过滤或网络隔离，为实际受管客户端和代理其请求的帮助进程只允许到守卫的 TCP 连接，拒绝其他本地代理入口、IPv4/IPv6 外网、UDP/QUIC 及替代解析路径。系统全局代理、应用参数和 `NO_PROXY` 本身只负责选路。以实测覆盖为准，尤其是能否拦截同机端口、系统转接服务、由 Claude 拉起的工具，以及切换节点后规则是否仍有效。若按进程的规则无法覆盖，通过专用 VM/等效隔离环境运行三个客户端。来宾仅接 host-only 网络，禁止 NAT、桥接及转发到外网。宿主可在此私网接口用 ACL 只向受管来宾提供转发到守卫的唯一 TCP 入口，守卫和后端仍监听宿主回环。若当前机器没有任何可验证的防绕过能力，保持受管入口关闭或明确报告尚未达到严格模式。[出站过滤规则参考](https://help.obdev.at/littlesnitch7/rules-edit)

## 验证

1. **基准。** 运行下方命令。两个独立 HTTPS 服务均须经守卫返回同一目标 IP，开启证书校验。用具有固定出口承诺的服务商，外部查 IP 测的是这两条去往探针的连接。另核对实际目标连接的路由，关注服务商是否为特定站点另行选路。第三方网关到下一跳由网关自身控制。

   ```bash
   python3 -B scripts/egress_guard.py "$ACTIVE_CONFIG/guard.json" --check
   ```

2. **正常连接。** 在无账号操作的前提下，用专用浏览器打开中性查 IP 地址。通过进程连接记录确认真实的桌面端、CLI 和浏览器均只连接守卫地址及端口。确有要求保持某个 Claude 客户端关闭时不要启动它，记录其运行时未验。若用户许可切换订阅节点，按相同方法测试每种上游，确保末跳不变。
3. **故障注入。** 只动专用路径。可在隔离副本停专用后端、用不符的期望值模拟换 IP、或中断探针，持续观察一个已有的长连接和新连接。同时从受管环境尝试不带代理的 HTTPS、另一个本机代理端口、IPv6 和 UDP，验证均被策略拒绝。切换期间确认普通网络仍可用。现有生产连接不宜中断时，用隔离服务先验证守卫逻辑并记录哪些应用故障路径尚待验收。
4. **恢复。** 恢复候选的真实配置。上一轮失败后，守卫可短暂复用失败结果；下次重试会重新校验，通过后才允许连接。运行基准核验并报告每个入口、目标 IP、故障时是否断线和实际检测时延。

附带守卫的默认值为新连接最多复用 1 秒内发起的成功校验；有活动隧道时，从最近一轮校验开始计时，2 秒后发起下一轮，每个探针最多 3 秒。发现失败即撤销、主动关闭存量隧道；探针挂起、休眠唤醒或证据过期时，成功证据的使用上限为 6 秒。无活动连接时由下一次连接触发校验。阻断的是网络连接，窗口和离线缓存仍可能可见。
