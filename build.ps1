# Windows 10/11, .NET Framework 4.x. No downloads.
param([switch]$Laboratorio)
$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    $base = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319'
    $compiler = Join-Path $base 'csc.exe'
    if (-not (Test-Path -LiteralPath $compiler)) { throw 'Serve .NET Framework 4.x a 64 bit.' }
    & $compiler /nologo /target:exe /codepage:65001 "/reference:$base\WPF\UIAutomationClient.dll" "/reference:$base\WPF\UIAutomationTypes.dll" "/reference:$base\WPF\WindowsBase.dll" /reference:System.Web.Extensions.dll /reference:System.Drawing.dll /out:DesktopBridge.exe DesktopBridge.cs
    if ($LASTEXITCODE) { throw 'DesktopBridge build failed' }
    & $compiler /nologo /target:winexe /codepage:65001 /reference:System.Drawing.dll /reference:System.Windows.Forms.dll /out:IndicatorePC.exe IndicatorePC.cs
    if ($LASTEXITCODE) { throw 'IndicatorePC build failed' }
    if ($Laboratorio) {
        New-Item -ItemType Directory -Force -Path 'prove' | Out-Null
        & $compiler /nologo /target:exe /codepage:65001 /reference:System.Drawing.dll /reference:System.Windows.Forms.dll /out:prove\Laboratorio.exe Laboratorio.cs
        if ($LASTEXITCODE) { throw 'Laboratorio build failed' }
    }
    Write-Output 'Jarvis Desktop ready.'
} finally { Pop-Location }
