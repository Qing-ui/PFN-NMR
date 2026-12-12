param(
    [ValidateRange(1, 65535)][int]$Port = 8765,
    [switch]$OpenBrowser,
    [switch]$InstallIfNeeded
)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$env:PYTHONPATH = Join-Path $PSScriptRoot 'src'
$env:PYTHONUTF8 = '1'
$env:TABPFN_DISABLE_TELEMETRY = '1'
$env:HF_HUB_OFFLINE = '1'
$pfnPython=Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
$ready = $false
if(Test-Path -LiteralPath $pfnPython) {
    & $pfnPython -X utf8 -B -m pfn_nmr.doctor --root $PSScriptRoot
    $ready = $LASTEXITCODE -eq 0
}
if(-not $ready) {
    if(-not $InstallIfNeeded) { throw '请双击 Install-PFN-NMR.cmd 安装或修复依赖。' }
    & (Join-Path $PSScriptRoot 'install-local.ps1') -Interactive
}
Write-Host 'PFN-NMR 本地科研工作台'
Write-Host "打开 http://127.0.0.1:$Port/ ，按 Ctrl+C 停止服务。"
$serviceOptions = @('--root', $PSScriptRoot, '--port', $Port)
if($OpenBrowser) { $serviceOptions += '--open-browser' }
& $pfnPython -X utf8 -B -m pfn_nmr.service @serviceOptions
exit $LASTEXITCODE

