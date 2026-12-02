[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Python,
    [Parameter(Mandatory = $true)][string]$Mihomo,
    [Parameter(Mandatory = $true)][string]$ActiveConfig,
    [Parameter(Mandatory = $true)][string]$RuntimeDirectory
)

$ErrorActionPreference = 'Stop'

function Resolve-FilePath([string]$Path) {
    $item = Get-Item -LiteralPath $Path
    if ($item -isnot [System.IO.FileInfo]) { throw "Expected a file at $Path" }
    return $item.FullName
}

$pythonPath = Resolve-FilePath $Python
$mihomoPath = Resolve-FilePath $Mihomo
if ([IO.Path]::GetExtension($pythonPath) -ne '.exe' -or
    [IO.Path]::GetExtension($mihomoPath) -ne '.exe') {
    throw 'Use the real Python and Mihomo executables.'
}

$runtime = Get-Item -LiteralPath $RuntimeDirectory
if ($runtime -isnot [System.IO.DirectoryInfo]) { throw 'Expected a private runtime directory.' }
$backendConfig = Resolve-FilePath (Join-Path $ActiveConfig 'mihomo.yaml')
$guardConfig = Resolve-FilePath (Join-Path $ActiveConfig 'guard.json')
$guardScript = Resolve-FilePath (Join-Path $PSScriptRoot 'egress_guard.py')

$backendTask = 'ClaudeFixedEgress-Backend'
$guardTask = 'ClaudeFixedEgress-Guard'
foreach ($task in @($backendTask, $guardTask)) {
    if (Get-ScheduledTask -TaskPath '\' -TaskName $task -ErrorAction SilentlyContinue) {
        throw "Scheduled task $task already exists. Use the existing tasks for IP changes."
    }
}

$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

$backendArgs = '-d "{0}" -f "{1}"' -f $runtime.FullName, $backendConfig
$guardArgs = '-B "{0}" "{1}"' -f $guardScript, $guardConfig
$backendAction = New-ScheduledTaskAction -Execute $mihomoPath -Argument $backendArgs
$guardAction = New-ScheduledTaskAction -Execute $pythonPath -Argument $guardArgs
$common = @{ TaskPath = '\'; Principal = $principal; Trigger = $trigger; Settings = $settings }

$backendRegistered = $false
try {
    Register-ScheduledTask @common -TaskName $backendTask -Action $backendAction | Out-Null
    $backendRegistered = $true
    Register-ScheduledTask @common -TaskName $guardTask -Action $guardAction | Out-Null
} catch {
    if ($backendRegistered) {
        Unregister-ScheduledTask -TaskPath '\' -TaskName $backendTask -Confirm:$false
    }
    throw
}

Write-Output 'Registered the dedicated tasks. Start them after applying the outbound policy.'
