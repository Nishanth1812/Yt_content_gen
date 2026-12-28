<#
.SYNOPSIS
  Registers the daily publish job in Windows Task Scheduler (runs whether or not you are logged on).

.DESCRIPTION
  Not executed by the repo. Run it yourself from an elevated PowerShell:
      powershell -ExecutionPolicy Bypass -File scripts\install_daily_task.ps1 -At 09:00
  You are prompted for your Windows password so the task can run while logged off.
  Remove with:  Unregister-ScheduledTask -TaskName YtContentGenDaily -Confirm:$false
  Preview without registering:  add -WhatIf
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [string]$TaskName = 'YtContentGenDaily',
    [string]$At = '09:00',
    [string]$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path,
    [string]$Python = '',
    [int]$TimeLimitHours = 8
)

if (-not $Python) { $Python = Join-Path $RepoRoot '.venv-impl\Scripts\python.exe' }
if (-not (Test-Path $Python)) { throw "Python not found: $Python" }
$script = Join-Path $RepoRoot 'scripts\daily_publish.py'

# YT_NON_INTERACTIVE makes OAuth fail fast (and alert) instead of opening a browser nobody can see.
$action = New-ScheduledTaskAction -Execute $Python -Argument "`"$script`"" -WorkingDirectory $RepoRoot
$trigger = New-ScheduledTaskTrigger -Daily -At $At
$settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable -WakeToRun -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours $TimeLimitHours) `
    -RestartCount 2 -RestartInterval (New-TimeSpan -Minutes 15)
$task = New-ScheduledTask -Action $action -Trigger $trigger -Settings $settings

if ($PSCmdlet.ShouldProcess($TaskName, "Register daily task at $At")) {
    $cred = Get-Credential -UserName "$env:USERDOMAIN\$env:USERNAME" -Message 'Windows password (lets the task run when logged off)'
    Register-ScheduledTask -TaskName $TaskName -InputObject $task `
        -User $cred.UserName -Password $cred.GetNetworkCredential().Password -Force | Out-Null
    Write-Host "Registered '$TaskName' daily at $At. Test now: Start-ScheduledTask -TaskName $TaskName"
}
