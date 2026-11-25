# -*- coding: utf-8 -*-
<#
.SYNOPSIS
    xMOD-AAE 本地服务的 Windows 启停助手（P5-01）。

.DESCRIPTION
    只做四件事：start / stop / status / logs。状态文件与日志都放在数据目录里，
    不写注册表、不装服务、不开防火墙端口（默认仅监听 127.0.0.1）。

    start 用当前用户身份后台启动 xmod-aae（python -m xmod_aae），把 stdout/stderr
    写到 <数据目录>/logs/，并把 pid / 端口 / 访问 URL 记到 <数据目录>/.release-run.json。
    URL 里的 token 是一次性本机访问令牌，能读该文件的人就能打开页面。

.PARAMETER Action
    start | stop | status | logs（缺省 status）

.PARAMETER Python
    解释器路径；缺省优先仓库 .venv/Scripts/python.exe，其次 PATH 里的 python。
    用安装好的发布包时，指向那个 venv 的 python 即可。

.PARAMETER DataDir
    数据目录；缺省 %APPDATA%/xMOD-AAE。

.PARAMETER Port
    端口；0 = 由服务自动选择（默认）。

.EXAMPLE
    .\scripts\p5\xmod-aae.ps1 start
    .\scripts\p5\xmod-aae.ps1 status
    .\scripts\p5\xmod-aae.ps1 logs -Tail 80
    .\scripts\p5\xmod-aae.ps1 stop
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet("start", "stop", "status", "logs")]
    [string]$Action = "status",

    [string]$Python = "",
    [string]$DataDir = "",
    [int]$Port = 0,
    [int]$Tail = 40
)

$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
if (-not $DataDir) {
    $DataDir = Join-Path $env:APPDATA "xMOD-AAE"
}
New-Item -ItemType Directory -Force $DataDir | Out-Null
$DataDir = (Resolve-Path $DataDir).Path
$StateFile = Join-Path $DataDir ".release-run.json"
$LogDir = Join-Path $DataDir "logs"

function Resolve-Python {
    if ($Python) {
        if (-not (Test-Path $Python)) { throw "解释器不存在：$Python" }
        return (Resolve-Path $Python).Path
    }
    $local = Join-Path $RepoRoot ".venv/Scripts/python.exe"
    if (Test-Path $local) { return $local }
    $command = Get-Command python -ErrorAction SilentlyContinue
    if ($command) { return $command.Source }
    throw "找不到 python：用 -Python 指定解释器"
}

function Read-State {
    if (-not (Test-Path $StateFile)) { return $null }
    try {
        return Get-Content $StateFile -Raw | ConvertFrom-Json
    } catch {
        return $null
    }
}

function Test-Alive([int]$ProcessId) {
    if (-not $ProcessId) { return $false }
    $process = Get-Process -Id $ProcessId -ErrorAction SilentlyContinue
    return [bool]$process
}

function Get-Health([string]$Url) {
    try {
        $response = Invoke-WebRequest -Uri "${Url}/api/health" -UseBasicParsing -TimeoutSec 3
        if ($response.StatusCode -eq 200) { return $response.Content }
    } catch {
        return $null
    }
    return $null
}

switch ($Action) {
    "start" {
        $state = Read-State
        if ($state -and (Test-Alive ([int]$state.pid))) {
            Write-Host "已在运行：pid=$($state.pid) url=$($state.url)"
            return
        }
        $exe = Resolve-Python
        New-Item -ItemType Directory -Force $LogDir | Out-Null
        $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
        $outLog = Join-Path $LogDir "server-$stamp.out.log"
        $errLog = Join-Path $LogDir "server-$stamp.err.log"
        $arguments = @("-m", "xmod_aae", "--no-browser", "--data-dir", $DataDir, "--port", "$Port")
        $process = Start-Process -FilePath $exe -ArgumentList $arguments -WindowStyle Hidden -RedirectStandardOutput $outLog -RedirectStandardError $errLog -PassThru

        $deadline = (Get-Date).AddSeconds(60)
        $url = $null
        while ((Get-Date) -lt $deadline) {
            if (-not (Test-Alive $process.Id)) { break }
            if (Test-Path $errLog) {
                $text = Get-Content $errLog -Raw -ErrorAction SilentlyContinue
                if ($text -match "服务已启动：(http://[^\s]+)") {
                    $url = $Matches[1]
                    break
                }
            }
            Start-Sleep -Milliseconds 400
        }
        if (-not $url) {
            $hint = ""
            if (Test-Path $errLog) { $hint = (Get-Content $errLog -Raw).Trim() }
            if (Test-Alive $process.Id) { Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue }
            throw "启动失败：没有读到服务地址。$hint"
        }

        $base = ($url -split "\?")[0].TrimEnd("/")
        $healthy = $null
        $healthDeadline = (Get-Date).AddSeconds(30)
        while ((Get-Date) -lt $healthDeadline) {
            $healthy = Get-Health $base
            if ($healthy) { break }
            Start-Sleep -Milliseconds 400
        }
        if (-not $healthy) {
            Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
            throw "启动失败：服务没有响应 $base/api/health"
        }

        $record = [pscustomobject]@{
            pid       = $process.Id
            port      = ([uri]$base).Port
            url       = $url
            dataDir   = $DataDir
            outLog    = $outLog
            errLog    = $errLog
            startedAt = (Get-Date).ToString("o")
        }
        $record | ConvertTo-Json | Set-Content -Path $StateFile -Encoding UTF8
        Write-Host "已启动：pid=$($record.pid) url=$url"
        Write-Host "日志：$errLog"
    }
    "stop" {
        $state = Read-State
        if (-not $state) { Write-Host "没有运行记录（$StateFile）"; return }
        $targets = @([int]$state.pid)
        if ($state.errLog -and (Test-Path $state.errLog)) {
            # venv 的 python.exe 是启动器，真正的服务进程是它拉起的子进程；
            # uvicorn 会在日志里写下自己的 pid，用它把整棵树都停掉。
            $logText = Get-Content $state.errLog -Raw -ErrorAction SilentlyContinue
            foreach ($match in [regex]::Matches($logText, "Started server process \[(\d+)\]")) {
                $targets += [int]$match.Groups[1].Value
            }
        }
        $stopped = @()
        foreach ($target in ($targets | Select-Object -Unique)) {
            if (Test-Alive $target) {
                Stop-Process -Id $target -Force -ErrorAction SilentlyContinue
                $stopped += $target
            }
        }
        Start-Sleep -Milliseconds 500
        if ($stopped.Count -gt 0) {
            Write-Host ("已停止：pid=" + ($stopped -join ","))
        } else {
            Write-Host "进程已不在：pid=$($state.pid)"
        }
        Remove-Item $StateFile -Force -ErrorAction SilentlyContinue
    }
    "status" {
        $state = Read-State
        if (-not $state) { Write-Host "未运行（无 $StateFile）"; return }
        $alive = Test-Alive ([int]$state.pid)
        $base = ([uri]$state.url).GetLeftPart("Authority")
        $health = if ($alive) { Get-Health $base } else { $null }
        Write-Host "pid=$($state.pid) alive=$alive health=$([bool]$health) url=$($state.url)"
        if ($state.errLog) { Write-Host "日志：$($state.errLog)" }
    }
    "logs" {
        $state = Read-State
        $path = if ($state -and $state.errLog) { $state.errLog } else { $null }
        if (-not $path -or -not (Test-Path $path)) {
            $latest = Get-ChildItem $LogDir -Filter "server-*.err.log" -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1
            if ($latest) { $path = $latest.FullName }
        }
        if (-not $path -or -not (Test-Path $path)) { Write-Host "没有日志（$LogDir）"; return }
        Get-Content $path -Tail $Tail
    }
}