# Windows 部署

本页适用于 Windows 10/11 上的 Claude 桌面端、原生 Windows Claude Code 和指定浏览器。脚本使用 Python 3.11+、可信的 Windows Mihomo 可执行文件和 Windows PowerShell 5.1。Claude Code 若运行在 WSL，还需对其所在环境验证可达的守卫地址和出站隔离。WSL 的 `localhost` 和网络边界需按实际网络模式确认。

## 准备 Windows 宿主

1. 从用户指定的客户端确认当前订阅节点及运行中的本机代理端口。可用 `Get-NetTCPConnection -State Listen` 核对端口与进程。Clash Mi、Clash Verge Rev 或其他软件的端口以本机实际值为准。用实际入口协议探测固定代理的接入地址。确认软件切换节点、重启或更换端口后的行为。
2. 在用户本机的 NTFS 上使用专用私有目录，例如 `%LOCALAPPDATA%\ClaudeFixedEgress`。通过下方命令创建新目录并移除继承，授权当前用户、SYSTEM 和本机 Administrators，再存放出口登记和专用配置。已有目录先检查 ACL 和内容，保留可复用的已验收配置。Python 准备脚本会拒绝非私有登记文件和目标路径。

   ```powershell
   $state = Join-Path $env:LOCALAPPDATA 'ClaudeFixedEgress'
   if (Test-Path -LiteralPath $state) { throw 'Inspect the existing private directory first.' }
   New-Item -Path $state -ItemType Directory | Out-Null
   $sid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
   icacls.exe $state /inheritance:r /grant:r "*${sid}:(OI)(CI)F" '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F'
   if ($LASTEXITCODE -ne 0) { throw 'Unable to set the private directory ACL.' }
   New-Item -Path (Join-Path $state 'run') -ItemType Directory | Out-Null
   ```

   登记文件从已授权的来源生成，继承该目录 ACL。配置、备份和运行数据留在私有树内。[Windows ACL](https://learn.microsoft.com/en-us/windows-server/administration/windows-commands/icacls)

3. 使用真实的 `python.exe` 和 `mihomo.exe` 绝对路径。以下 PowerShell 命令从 Skill 根目录运行。先按现场设定 `$Python`、`$Mihomo`、`$ExitIP`、`$Registry`、`$Candidate`、`$GuardPort` 和 `$BackendPort`。用候选目录和专用服务，使用上游时加入 `--first-hop-port`；本机只有 SOCKS5 入口时同时加 `--first-hop-protocol socks5`。

   ```powershell
   & $Python -B .\scripts\prepare.py --ip $ExitIP --registry $Registry --out $Candidate --listen-port $GuardPort --upstream-port $BackendPort
   if ($LASTEXITCODE -ne 0) { throw 'Candidate generation failed.' }
   & $Mihomo -t -d $Candidate -f (Join-Path $Candidate 'mihomo.yaml')
   if ($LASTEXITCODE -ne 0) { throw 'Mihomo configuration failed validation.' }
   ```

## 防止客户端绕过守卫

- **原生运行。** 已有按应用出站控制时，允许受管进程只连 `127.0.0.1:$GuardPort` 的 TCP。策略覆盖桌面端及其助手、更新器、登录进程、CLI 和实际子进程、专用浏览器及网络服务。拒绝其他本机代理端口、直接 IPv4/IPv6、UDP/QUIC 和代替客户端联网的系统服务路径。使用 `Get-Process`、`Get-AppxPackage` 和连接或过滤记录定位实际程序，检查 Windows 安装包更新后路径是否变化。一个广泛的 Windows Firewall 阻止规则会压过与之重叠的允许规则。已有过滤器能否覆盖这些流量须以正反测试为准。[Windows Firewall 规则优先级](https://learn.microsoft.com/windows/security/operating-system-security/network-security/windows-firewall/rules)
- **隔离运行。** 若原生规则不能覆盖上述路径，在受控的 Windows VM 里运行三个客户端，Clash、守卫和 Mihomo 留在宿主。Hyper-V 可用时为该 VM 建独立的 Internal 交换机。只接一张 VM 网卡，宿主和来宾设静态 IPv4。来宾无默认网关和 DNS，禁用外部、默认 NAT、第二网卡和可代理网络的宿主集成。宿主不在此接口启用 NAT、ICS 或转发。下列命令使用管理员 PowerShell，先确认网络和虚拟交换机范围，再将变量设为专用 VM 名、唯一内部网卡名、静态来宾地址和宿主地址，以及守卫端口。

   ```powershell
   $nic = Get-VMNetworkAdapter -VMName $VmName -Name $VmNicName
   if (@($nic).Count -ne 1) { throw 'Identify the isolated guest adapter first.' }
   Add-VMNetworkAdapterExtendedAcl -VMNetworkAdapter $nic -Direction Outbound -Action Deny -RemoteIPAddress ANY -Weight 100
   Add-VMNetworkAdapterExtendedAcl -VMNetworkAdapter $nic -Direction Inbound -Action Deny -RemoteIPAddress ANY -Weight 100
   Add-VMNetworkAdapterExtendedAcl -VMNetworkAdapter $nic -Direction Outbound -Action Allow -LocalIPAddress $GuestAddress -RemoteIPAddress $HostAddress -RemotePort "$GuardPort" -Protocol TCP -Weight 200 -Stateful $true
   Get-VMNetworkAdapterExtendedAcl -VMNetworkAdapter $nic
   ```

   宿主确认内部地址只绑定专用接口，该地址和端口空闲，入站默认阻止且没有覆盖该端口的宽泛允许规则。只将内部接口的这个端口转发到宿主回环守卫。来宾客户端使用 `http://<HostAddress>:<GuardPort>`。

   ```powershell
   New-NetFirewallRule -Name 'ClaudeFixedEgress-Guest' -DisplayName 'Claude fixed egress guest only' -Direction Inbound -Action Allow -Protocol TCP -LocalAddress $HostAddress -LocalPort $GuardPort -RemoteAddress $GuestAddress -InterfaceAlias $HostInterfaceAlias | Out-Null
   netsh.exe interface portproxy add v4tov4 "listenaddress=$HostAddress" "listenport=$GuardPort" "connectaddress=127.0.0.1" "connectport=$GuardPort" protocol=tcp
   if ($LASTEXITCODE -ne 0) { throw 'Unable to create the isolated guest forward.' }
   ```

   检查活动监听和交换机 ACL，实测来宾只能连这一个 TCP 地址和端口，其他主机访问该端口失败。Windows Home 可用已授权的其他 host-only 虚拟化方案，提供等效隔离并完成同一组测试。Hyper-V 条件不满足或设备策略不允许修改时，严格部署停在这里，保留现有防绕过状态。[Hyper-V 系统要求](https://learn.microsoft.com/en-us/windows-server/virtualization/hyper-v/get-started/install-hyper-v) · [虚拟交换机 ACL](https://learn.microsoft.com/en-us/windows-server/virtualization/hyper-v/create-security-policies-extended-port-access-control-lists) · [Windows TCP 转发](https://learn.microsoft.com/windows-server/administration/windows-commands/netsh-interface)

## 登录启动与更换 IP

1. 保持 Claude 客户端隔离或关闭，把已验证候选移到专用稳定路径，例如 `$state\active`。在同一 Windows 用户下注册两个任务，启动身份默认为当前用户且使用有限权限。计划任务可从登录后自动启动。已有同名任务时先核对实际指向。它们始终读取同一活动目录。

   ```powershell
   $active = Join-Path $state 'active'
   $runtime = Join-Path $state 'run'
   .\scripts\windows-tasks.ps1 -Python $Python -Mihomo $Mihomo -ActiveConfig $active -RuntimeDirectory $runtime
   Start-ScheduledTask -TaskName 'ClaudeFixedEgress-Backend'
   # Verify the backend loopback listener belongs to the dedicated Mihomo instance first.
   Start-ScheduledTask -TaskName 'ClaudeFixedEgress-Guard'
   & $Python -B .\scripts\egress_guard.py (Join-Path $active 'guard.json') --check
   ```

   用 `Get-ScheduledTask`、`Get-ScheduledTaskInfo` 和 `Get-NetTCPConnection` 验证任务及监听归属。守卫即使先于后端启动，也会在成功校验前阻断流量。[Windows 计划任务身份](https://learn.microsoft.com/en-us/powershell/module/scheduledtasks/new-scheduledtaskprincipal)

2. 换 IP 时后台任务和客户端入口继续使用原端口。准备完整候选并校验。先禁用并停止守卫任务，再禁用并停止专用后端任务，确认对应进程、监听和旧隧道均已停止。只动这两个任务。将整个活动目录移至私有备份路径，再把候选目录改名为活动路径。两次目录操作期间任务始终禁用。启用并启动后端任务，确认监听归属后启用并启动守卫任务，运行 `--check`。校验失败时停止并禁用守卫，保留已生效的防绕过策略。重试或回滚使用同一停机顺序，旧 IP 仅在用户明确要求时恢复。

## 客户端接入和验收

- **Claude Code** 在 Windows 用户目录的 `.claude\settings.json` 中合并代理设置。检查用户、项目、进程和托管环境，Windows 进程环境变量按不区分大小写处理。重启会话后核对进程的实际连接。第三方网关和认证配置保留。
- **Claude 桌面端** 核对安装来源和实际启动方式。对当前版本确认 Chromium 代理参数和进程级 HTTP 代理的生效范围。隔离 VM 里可将 Windows 手动代理设到守卫，供遵循系统代理的组件使用。核对自动代理、PAC、原生网络辅助进程和更新器。宿主日常 Windows 代理由现有软件管理。[Windows 手动代理](https://support.microsoft.com/en-us/windows/experience/connectivity-networking/use-a-proxy-server-in-windows)
- **浏览器** 只绑定指定窗口或独立浏览器实例，按 [共同规则](deployment.md#绑定客户端和封堵绕过) 配置。验证浏览器代理地址与运行位置一致，普通浏览器的范围遵循用户设定。
- **验收** 执行 [共同验收](deployment.md#验证)。用 Windows 自带的 `curl.exe` 和连接或防火墙记录跑正反用例。显式走守卫访问中性 HTTPS 探针应返回指定 IP，使用 `--noproxy "*"` 的直接访问及访问其他本机代理均应失败。再测试 IPv6、UDP、后台启动、上游切换和守卫停机。从真实受管范围观测所有三个客户端及其相关进程。若无 Windows 实机或管理员权限，记录尚未完成的验收。
