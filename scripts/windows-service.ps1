<#
.SYNOPSIS
  Installs/controls PsyCortex as a Windows Service, so it survives logoff/reboot without a
  PowerShell window staying open.

.DESCRIPTION
  Wraps `<repo>\.venv\Scripts\python.exe -m uvicorn psycortex.main:app` using NSSM
  (https://nssm.cc/) — a plain Python console process has no native Windows Service protocol
  support, NSSM supplies it. Install NSSM first (e.g. `choco install nssm`, or download the
  binary and pass -NssmPath).

  Run this from an elevated (Administrator) PowerShell — service install/start/stop all require
  it.

.PARAMETER Action
  install | start | stop | restart | uninstall | status

.PARAMETER BindHost
  Interface uvicorn listens on. Default 0.0.0.0 (reachable from other machines on the company
  network — the point of running this as a service instead of `uvicorn --reload` in a terminal).
  Use 127.0.0.1 to keep it local-machine-only.

.EXAMPLE
  .\scripts\windows-service.ps1 -Action install
  .\scripts\windows-service.ps1 -Action start
  .\scripts\windows-service.ps1 -Action status
#>

param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("install", "start", "stop", "restart", "uninstall", "status")]
    [string]$Action,

    [string]$ServiceName = "PsyCortex",
    [string]$NssmPath = "nssm",
    [string]$BindHost = "0.0.0.0",
    [int]$Port = 8000
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$PythonExe = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$LogDir = Join-Path $RepoRoot "data\service-logs"
$EnvFile = Join-Path $RepoRoot ".env"

function Assert-Nssm {
    if (-not (Get-Command $NssmPath -ErrorAction SilentlyContinue)) {
        throw "NSSM not found ('$NssmPath'). Install it first (e.g. 'choco install nssm') or pass -NssmPath <caminho para nssm.exe>."
    }
}

function Test-AuthConfigured {
    if (-not (Test-Path $EnvFile)) { return $false }
    $line = Select-String -Path $EnvFile -Pattern '^AUTH_PASSWORD=(.+)$' -ErrorAction SilentlyContinue
    return [bool]$line
}

switch ($Action) {
    "install" {
        Assert-Nssm
        if (-not (Test-Path $PythonExe)) {
            throw "venv não encontrado em $PythonExe — crie-o primeiro: py -3.12 -m venv .venv; .venv\Scripts\python.exe -m pip install -e `".[dev]`""
        }
        New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

        & $NssmPath install $ServiceName $PythonExe "-m" "uvicorn" "psycortex.main:app" "--host" $BindHost "--port" $Port
        & $NssmPath set $ServiceName AppDirectory $RepoRoot
        & $NssmPath set $ServiceName AppStdout (Join-Path $LogDir "stdout.log")
        & $NssmPath set $ServiceName AppStderr (Join-Path $LogDir "stderr.log")
        & $NssmPath set $ServiceName AppRotateFiles 1
        & $NssmPath set $ServiceName AppRotateBytes 10485760
        & $NssmPath set $ServiceName Start SERVICE_AUTO_START
        & $NssmPath set $ServiceName AppStopMethodSkip 0

        Write-Host "Serviço '$ServiceName' instalado (bind $BindHost`:$Port). Inicie com: .\scripts\windows-service.ps1 -Action start"

        if ($BindHost -ne "127.0.0.1" -and $BindHost -ne "localhost" -and -not (Test-AuthConfigured)) {
            Write-Warning "BindHost é '$BindHost' (acessível pela rede) mas AUTH_PASSWORD não está definido em .env — a instância ficará sem nenhuma autenticação para quem alcançar a porta $Port. Configure AUTH_USERNAME/AUTH_PASSWORD antes de divulgar o endereço para o time."
        }
    }
    "start"     { Start-Service -Name $ServiceName; Get-Service -Name $ServiceName }
    "stop"      { Stop-Service -Name $ServiceName; Get-Service -Name $ServiceName }
    "restart"   { Restart-Service -Name $ServiceName; Get-Service -Name $ServiceName }
    "status"    { Get-Service -Name $ServiceName }
    "uninstall" {
        Assert-Nssm
        Stop-Service -Name $ServiceName -ErrorAction SilentlyContinue
        & $NssmPath remove $ServiceName confirm
    }
}
