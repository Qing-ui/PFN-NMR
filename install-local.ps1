param(
    [string]$PythonExe,
    [string]$AssetsFrom,
    [string]$CatalogPath,
    [string]$Wheelhouse = (Join-Path $PSScriptRoot 'wheels'),
    [switch]$CopyWeights,
    [switch]$Cuda,
    [switch]$Interactive
)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot

$envDir = Join-Path $root '.venv'
$localPython = Join-Path $envDir 'Scripts/python.exe'
$versionCheck = "import sys; raise SystemExit(sys.platform != 'win32' or sys.version_info[:2] != (3, 12) or sys.maxsize <= 2**32)"
if($Interactive) { Add-Type -AssemblyName System.Windows.Forms }

function Test-PfnPython([string]$Executable, [string[]]$Prefix = @()) {
    if(-not $Executable -or -not (Test-Path -LiteralPath $Executable -PathType Leaf)) { return $false }
    try {
        & $Executable @Prefix -c $versionCheck 2>$null | Out-Null
        return $LASTEXITCODE -eq 0
    } catch { return $false }
}

function Find-PfnPython {
    $launcher = Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if($launcher -and (Test-PfnPython $launcher.Source @('-3.12'))) {
        return @{Executable=$launcher.Source; Prefix=@('-3.12')}
    }
    $paths = @(Get-Command python.exe -CommandType Application -All -ErrorAction SilentlyContinue |
        Where-Object Source -NotLike '*\Microsoft\WindowsApps\python.exe' | ForEach-Object Source)
    foreach($key in 'HKCU:\Software\Python\PythonCore\3.12\InstallPath','HKLM:\Software\Python\PythonCore\3.12\InstallPath') {
        $entry = Get-ItemProperty -LiteralPath $key -ErrorAction SilentlyContinue
        if($entry -and $entry.ExecutablePath) { $paths += $entry.ExecutablePath }
    }
    $paths += Join-Path $env:LOCALAPPDATA 'Programs/Python/Python312/python.exe'
    foreach($path in $paths | Select-Object -Unique) {
        if(Test-PfnPython $path) { return @{Executable=$path; Prefix=@()} }
    }
}

function Select-PfnPython {
    $winget = Get-Command winget.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if($winget) {
        $choice = [Windows.Forms.MessageBox]::Show(
            '未找到 64 位 Python 3.12。点“是”通过 Windows 程序包管理器安装，点“否”选择已有的 python.exe。',
            'PFN-NMR 安装', 'YesNoCancel', 'Information')
        if($choice -eq 'Cancel') { return }
        if($choice -eq 'Yes') {
            & $winget.Source install --id Python.Python.3.12 --exact --source winget --scope user | Out-Host
            if($LASTEXITCODE -eq 0) {
                $runtime = Find-PfnPython
                if($runtime) { return $runtime }
            }
            [Windows.Forms.MessageBox]::Show(
                '自动安装未检测到 Python 3.12。可以选择已安装的 python.exe，或取消后手动安装。',
                'PFN-NMR 安装', 'OK', 'Information') | Out-Null
        }
    }
    $dialog = New-Object Windows.Forms.OpenFileDialog
    try {
        $dialog.Title = '选择 64 位 Python 3.12 的 python.exe'
        $dialog.Filter = 'Python (python.exe)|python.exe'
        if($dialog.ShowDialog() -eq 'OK') { return @{Executable=$dialog.FileName; Prefix=@()} }
    } finally { $dialog.Dispose() }
}

if(-not (Test-Path -LiteralPath $localPython)) {
    $runtime = if($PythonExe) { @{Executable=(Get-Command $PythonExe -CommandType Application).Source; Prefix=@()} }
               else { Find-PfnPython }
    if(-not $runtime -and $Interactive) { $runtime = Select-PfnPython }
    if(-not $runtime -or -not (Test-PfnPython $runtime.Executable $runtime.Prefix)) {
        throw '需要 Windows 的 64 位 Python 3.12。安装后重试，或在安装器内选择 python.exe。'
    }
    $exe = $runtime.Executable
    $prefix = $runtime.Prefix
    & $exe @prefix -m venv $envDir
    if($LASTEXITCODE -ne 0) { throw '创建虚拟环境失败。' }
}
& $localPython -c $versionCheck
if($LASTEXITCODE -ne 0) { throw '该目录中的虚拟环境需要 64 位 Python 3.12。' }
$pipSource = @('--index-url', 'https://pypi.org/simple')
if(Test-Path -LiteralPath $Wheelhouse -PathType Container) {
    $pipSource = @('--no-index', '--find-links', (Resolve-Path -LiteralPath $Wheelhouse).Path)
} elseif($PSBoundParameters.ContainsKey('Wheelhouse')) {
    throw '找不到指定的离线依赖目录。'
}
& $localPython -m pip --isolated install --disable-pip-version-check @pipSource --no-deps --only-binary=:all: -r (Join-Path $root 'requirements-local.lock.txt')
if($LASTEXITCODE -ne 0) { throw '依赖安装失败，请检查网络或指定的离线依赖目录。' }
if($Cuda) {
    & $localPython -m pip --isolated install --disable-pip-version-check --only-binary=:all: --no-deps --index-url 'https://download.pytorch.org/whl/cu128' 'torch==2.8.0+cu128'
    if($LASTEXITCODE -ne 0) { throw 'NVIDIA CUDA 依赖安装失败，请检查 PyTorch 下载连接。' }
}
& $localPython -m pip check
if($LASTEXITCODE -ne 0) { throw '依赖版本检查失败。' }

function Select-PfnFolder([string]$Description) {
    $dialog = New-Object Windows.Forms.FolderBrowserDialog
    try {
        $dialog.Description = $Description
        $dialog.ShowNewFolderButton = $false
        if($dialog.ShowDialog() -eq 'OK') { return $dialog.SelectedPath }
    } finally { $dialog.Dispose() }
}

function Resolve-PfnModelSource([string]$Directory) {
    $path = (Resolve-Path -LiteralPath $Directory).Path
    if ((Split-Path -Leaf $path) -ieq 'models') { $path = Split-Path -Parent $path }
    return $path
}

function Connect-PfnAssets([string]$ModelDirectory, [string]$LibraryDirectory) {
    if(-not $ModelDirectory -and -not $LibraryDirectory) { return }
    $assetArgs = @('--root', $root, 'link-assets')
    if($ModelDirectory) {
        $assets = Resolve-PfnModelSource $ModelDirectory
        $assetArgs += @('--source', $assets)
        if($CopyWeights -or ($Interactive -and [IO.Path]::GetPathRoot($root) -ne [IO.Path]::GetPathRoot($assets))) {
            $assetArgs += '--copy-weights'
        }
    }
    if($LibraryDirectory) { $assetArgs += @('--catalog', (Resolve-Path -LiteralPath $LibraryDirectory).Path) }
    $env:PYTHONUTF8 = '1'
    & $localPython -X utf8 -B (Join-Path $root 'tools/local-delivery.py') @assetArgs
    if($LASTEXITCODE -ne 0) { throw '连接失败。请检查选择的文件夹和窗口中的提示。' }
}

if($AssetsFrom -or $CatalogPath) {
    Connect-PfnAssets $AssetsFrom $CatalogPath
} elseif($Interactive -and [Windows.Forms.MessageBox]::Show(
    '有已准备好的模型或 COCONUT 谱库时，选择“是”连接。选择“否”可先打开程序，之后再双击 Install-PFN-NMR.cmd 补配。',
    '连接已有资源', 'YesNo', 'Question') -eq 'Yes') {
    do {
        $models = Select-PfnFolder '选择 models 文件夹或包含它的目录。没有权重时可点“取消”。'
        $catalog = $null
        if(-not (Test-Path -LiteralPath (Join-Path $root 'storage/coconut-catalog.json'))) {
            $existingCatalog = $false
            if($models) {
                $sourceConfig = Join-Path (Resolve-PfnModelSource $models) 'storage/coconut-catalog.json'
                if(Test-Path -LiteralPath $sourceConfig) {
                    try {
                        $path = (Get-Content -Raw -LiteralPath $sourceConfig -Encoding UTF8 | ConvertFrom-Json).path
                        $existingCatalog = Test-Path -LiteralPath (Join-Path $path 'catalog.sqlite') -PathType Leaf
                    } catch { $existingCatalog = $false }
                }
            }
            if(-not $existingCatalog) {
                $catalog = Select-PfnFolder '选择同时包含 catalog.sqlite 和 manifest.json 的 COCONUT 谱库目录。可点“取消”稍后连接。'
            }
        }
        try {
            Connect-PfnAssets $models $catalog
            break
        } catch {
            $retry = [Windows.Forms.MessageBox]::Show(
                "所选资产未能连接。请查看安装窗口的提示，重试可更换目录。取消可稍后连接。",
                '资源连接', 'RetryCancel', 'Warning')
        }
    } while($retry -eq 'Retry')
}

$env:PYTHONPATH = Join-Path $root 'src'
& $localPython -X utf8 -B -m pfn_nmr.doctor --root $root
if($LASTEXITCODE -ne 0) { throw '启动诊断未通过。' }
if($Cuda) {
    & $localPython -X utf8 -B -m pfn_nmr.inference_device
    if($LASTEXITCODE -ne 0) { throw 'CUDA 版 PyTorch 无法加载，请检查运行环境。' }
}
Write-Host '本机安装完成。双击 PFN-NMR.cmd 启动。'


