param(
    [string]$OutExe = "C:\Tools\eta-mcp\EtaMcp.exe"
)
$ErrorActionPreference = "Stop"

$srcDir = Join-Path $PSScriptRoot "src"
$outDir = Split-Path -Parent $OutExe
$csc = "C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe"
$etaDir = "C:\DuToanEta\ETA"
$wpfDir = "C:\Windows\Microsoft.NET\Framework\v4.0.30319\WPF"

if (-not (Test-Path $outDir)) {
    New-Item -ItemType Directory -Path $outDir -Force | Out-Null
}

$csFiles = Get-ChildItem -Path $srcDir -Filter "*.cs" | ForEach-Object { $_.FullName }
if ($csFiles.Count -eq 0) {
    throw "No .cs files found in $srcDir"
}

$args = @(
    "/nologo",
    "/target:exe",
    "/platform:x86",
    "/optimize+",
    "/utf8output",
    "/out:$outExe",
    "/r:$etaDir\ETACore.dll",
    "/r:$etaDir\ETADat.dll",
    "/r:$etaDir\ETAIO.dll",
    "/r:$etaDir\EtaIOKC.dll",
    "/r:$etaDir\EtaBase.dll",
    "/r:$etaDir\Newtonsoft.Json.dll",
    "/r:$etaDir\DocumentFormat.OpenXml.dll",
    "/r:System.dll",
    "/r:System.Core.dll",
    "/r:System.Data.dll",
    "/r:System.Xml.dll",
    "/r:System.Windows.Forms.dll",
    "/r:$wpfDir\UIAutomationClient.dll",
    "/r:$wpfDir\UIAutomationTypes.dll",
    "/r:$wpfDir\WindowsBase.dll"
) + $csFiles

Write-Host "Compiling $($csFiles.Count) source files to $outExe ..."
& $csc @args
if ($LASTEXITCODE -ne 0) {
    throw "csc.exe failed with exit code $LASTEXITCODE"
}
Write-Host "Build succeeded: $outExe"
