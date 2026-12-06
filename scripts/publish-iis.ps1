<#
.SYNOPSIS
  Publica o PsyCortex pelo IIS na porta 80 (proxy reverso para http://127.0.0.1:8000), para que
  o acesso pela rede use a porta padrão já liberada no firewall em vez da 8000.

.DESCRIPTION
  Cria um site IIS próprio ("DifSec") que só responde pelo nome em -HostHeader — não altera o
  "Default Web Site" nem nenhuma das aplicações dele, e não disputa a porta 80 com sites
  vinculados por IP. O nome precisa existir no DNS interno apontando para esta máquina. Requer o
  módulo Application Request Routing
  (ARR) 3.0; passe -ArrMsi com o caminho do requestRouter_amd64.msi para instalá-lo aqui (a
  instalação pode reiniciar o IIS por alguns segundos). URL Rewrite precisa já estar instalado.

  Rode em um PowerShell elevado (Administrador). Antes de qualquer alteração, grava um backup da
  configuração do IIS (restaurável com: appcmd restore backup <nome>).

.EXAMPLE
  .\scripts\publish-iis.ps1 -ArrMsi C:\caminho\requestRouter_amd64.msi
#>

param(
    [string]$SiteName = "DifSec",
    [string]$BindIp = "*",
    [int]$Port = 80,
    [string]$HostHeader = "difsec.exemplo.com.br",
    [string]$BackendUrl = "http://127.0.0.1:8000",
    [string]$SitePath = "C:\inetpub\difsec",
    [string]$ArrMsi = ""
)

$ErrorActionPreference = "Stop"
$AppCmd = Join-Path $env:windir "system32\inetsrv\appcmd.exe"
$ArrDll = Join-Path $env:ProgramFiles "IIS\Application Request Routing\requestRouter.dll"

& $AppCmd add backup ("antes-{0}-{1}" -f $SiteName, (Get-Date -Format "yyyyMMdd-HHmmss"))

if (-not (Test-Path $ArrDll)) {
    if (-not $ArrMsi -or -not (Test-Path $ArrMsi)) {
        throw "ARR não está instalado. Baixe o ARR 3.0 x64 (https://go.microsoft.com/fwlink/?LinkID=615136) e passe -ArrMsi <caminho do .msi>."
    }
    $install = Start-Process msiexec.exe -ArgumentList "/i", "`"$ArrMsi`"", "/qn", "/norestart" -Wait -PassThru
    if ($install.ExitCode -ne 0) { throw "Instalação do ARR falhou (msiexec exit $($install.ExitCode))." }
}

# preserveHostHeader: o backend enxerga o host que o usuário digitou, não 127.0.0.1:8000.
# timeout de 10 min: o mesmo teto de CLAUDE_BRIDGE_TIMEOUT_SECONDS, para o IIS não cortar antes.
& $AppCmd set config -section:system.webServer/proxy /enabled:"True" /preserveHostHeader:"True" /timeout:"00:10:00" /commit:apphost

New-Item -ItemType Directory -Force -Path $SitePath | Out-Null
@"
<?xml version="1.0" encoding="UTF-8"?>
<configuration>
  <system.webServer>
    <rewrite>
      <rules>
        <rule name="PsyCortexProxy" stopProcessing="true">
          <match url="(.*)" />
          <action type="Rewrite" url="$BackendUrl/{R:1}" />
        </rule>
      </rules>
    </rewrite>
  </system.webServer>
</configuration>
"@ | Set-Content -Path (Join-Path $SitePath "web.config") -Encoding UTF8

if (-not (& $AppCmd list apppool $SiteName)) {
    & $AppCmd add apppool /name:$SiteName /managedRuntimeVersion:""
}
if (-not (& $AppCmd list site $SiteName)) {
    $binding = "http/{0}:{1}:{2}" -f $BindIp, $Port, $HostHeader
    & $AppCmd add site "/name:$SiteName" "/physicalPath:$SitePath" "/bindings:$binding"
    if ($LASTEXITCODE -ne 0) { throw "Falha ao criar o site '$SiteName' (appcmd exit $LASTEXITCODE)." }
    & $AppCmd set app "$SiteName/" "/applicationPool:$SiteName"
    if ($LASTEXITCODE -ne 0) { throw "Falha ao associar o app pool ao site '$SiteName' (appcmd exit $LASTEXITCODE)." }
}
& $AppCmd start site $SiteName
if ($LASTEXITCODE -ne 0) { throw "Falha ao iniciar o site '$SiteName' (appcmd exit $LASTEXITCODE)." }

& $AppCmd list site
Write-Host "Publicado. Teste de outra máquina: http://$(if ($HostHeader) { $HostHeader } else { $BindIp })$(if ($Port -ne 80) { ":$Port" })/"
if ($HostHeader) { Write-Host "O nome '$HostHeader' precisa resolver para o IP desta máquina (registro no DNS interno)." }
