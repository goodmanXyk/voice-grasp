#Requires -Version 5.1
<#
    install_torch_cn.ps1 -- fetch the cu128 torch/torchvision wheels over HTTP and install them.

    Why this exists (measured on this host, 2026-12-09):
      download.pytorch.org   0.17 MB/s  -> 3.05 GB would take ~5 hours
      mirrors.aliyun.com     0.08 MB/s  -> unusable
      mirror.sjtu.edu.cn    13.52 MB/s  -> ~4 minutes      <-- use this

    Why not `pip install --index-url <mirror>`:
      The mirrored directories are a FLAT file listing (no PEP 503 `<index>/<project>/`
      sub-pages), so pip cannot use them as an index. We therefore curl the two wheels
      and let pip install the local files; dependencies still come from a normal PyPI
      mirror (default: aliyun).

    ASCII-only on purpose (encoding safety under Windows PowerShell 5.1).

    Examples:
      conda activate yolox
      powershell.exe -NoProfile -ExecutionPolicy Bypass -File yolox\scripts\install_torch_cn.ps1
      powershell.exe -NoProfile -ExecutionPolicy Bypass -File yolox\scripts\install_torch_cn.ps1 -DryRun
#>
[CmdletBinding()]
param(
    # 默认用当前激活的 conda 环境；没激活就显式传 -EnvRoot
    [string]$EnvRoot   = $env:CONDA_PREFIX,
    # 轮子缓存放在仓库根的 wheels\（已在 .gitignore 里，不进 git）
    [string]$WheelsDir = (Join-Path (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path 'wheels'),
    [string]$Mirror    = 'https://mirror.sjtu.edu.cn/pytorch-wheels/cu128',
    [string]$PypiIndex = 'https://mirrors.aliyun.com/pypi/simple',
    [string[]]$Wheels  = @(
        'torch-2.7.1+cu128-cp312-cp312-win_amd64.whl',
        'torchvision-0.22.1+cu128-cp312-cp312-win_amd64.whl'
    ),
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
$ProgressPreference    = 'SilentlyContinue'
$env:PIP_DISABLE_PIP_VERSION_CHECK = '1'

$py = Join-Path $EnvRoot 'python.exe'
if (-not (Test-Path $py)) { throw ("python.exe not found: {0}" -f $py) }
if (-not (Test-Path $WheelsDir)) { New-Item -ItemType Directory -Path $WheelsDir -Force | Out-Null }

function Invoke-Native {
    param([string]$FilePath, [string[]]$Arguments = @())
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        # `| Out-Host` is load-bearing: without it the child process' stdout would
        # leak into this function's return value and $rc becomes a string array.
        & $FilePath @Arguments | Out-Host
        $code = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $prev
    }
    return $code
}

Write-Host ('=' * 70) -ForegroundColor Cyan
Write-Host ' Step 1/3  download wheels from the fast mirror' -ForegroundColor Cyan
Write-Host ('=' * 70) -ForegroundColor Cyan
Write-Host ("    source : {0}" -f $Mirror) -ForegroundColor DarkGray
Write-Host ("    target : {0}" -f $WheelsDir) -ForegroundColor DarkGray

$localPaths = @()
foreach ($w in $Wheels) {
    $out = Join-Path $WheelsDir $w
    $localPaths += $out
    $encoded = $w -replace '\+', '%2B'
    $url = "$Mirror/$encoded"

    if ((Test-Path $out) -and ((Get-Item $out).Length -gt 1MB)) {
        Write-Host ("    [skip] already present: {0} ({1:N2} GB)" -f $w, ((Get-Item $out).Length / 1GB)) -ForegroundColor DarkGray
        continue
    }
    if ($DryRun) {
        Write-Host ("    [dry-run] curl.exe -L --fail -o `"{0}`" `"{1}`"" -f $out, $url) -ForegroundColor Yellow
        continue
    }

    Write-Host ("    downloading {0} ..." -f $w) -ForegroundColor DarkGray
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    # -C - resumes a partial file; --retry rides out mirror hiccups.
    $rc = Invoke-Native -FilePath 'curl.exe' -Arguments @(
        '-L', '--fail', '--retry', '5', '--retry-delay', '3', '-C', '-', '-o', $out, $url
    )
    $sw.Stop()
    if ($rc -ne 0) { throw ("download failed (curl exit {0}): {1}" -f $rc, $url) }
    $len = (Get-Item $out).Length
    Write-Host ("    ok: {0:N2} GB in {1:N1}s ({2:N1} MB/s)" -f ($len / 1GB), $sw.Elapsed.TotalSeconds, ($len / 1MB / [math]::Max($sw.Elapsed.TotalSeconds, 0.1))) -ForegroundColor Green
}

if (-not $DryRun) {
    # A cu128 torch wheel is ~3 GB; anything under 2 GB means a truncated download.
    $torchWheel = $localPaths | Where-Object { $_ -match '\\torch-' } | Select-Object -First 1
    if ($torchWheel -and (Test-Path $torchWheel)) {
        $gb = (Get-Item $torchWheel).Length / 1GB
        if ($gb -lt 2.0) { throw ("torch wheel looks truncated: {0:N2} GB ({1})" -f $gb, $torchWheel) }
    }
}

Write-Host ''
Write-Host ('=' * 70) -ForegroundColor Cyan
Write-Host ' Step 2/3  pip install the local wheels' -ForegroundColor Cyan
Write-Host ('=' * 70) -ForegroundColor Cyan
$installArgs = @('-m', 'pip', 'install', '--no-cache-dir', '-i', $PypiIndex) + $localPaths
if ($DryRun) {
    Write-Host ("    [dry-run] python " + ($installArgs -join ' ')) -ForegroundColor Yellow
}
else {
    Write-Host ("    > python " + ($installArgs -join ' ')) -ForegroundColor DarkGray
    $rc = Invoke-Native -FilePath $py -Arguments $installArgs
    if ($rc -ne 0) { throw ("pip install failed (exit {0})" -f $rc) }
}

Write-Host ''
Write-Host ('=' * 70) -ForegroundColor Cyan
Write-Host ' Step 3/3  verify the GPU kernels actually run' -ForegroundColor Cyan
Write-Host ('=' * 70) -ForegroundColor Cyan
if ($DryRun) {
    Write-Host '    [dry-run] verification skipped' -ForegroundColor Yellow
}
else {
    # NOTE: do not inline python code with `-c "..."` here -- PowerShell 5.1 strips
    # the double quotes when passing args to a native exe and the snippet arrives
    # mangled (`print("a", b)` becomes `print(a, b)`). Use a real .py file instead.
    $selftest = Join-Path $PSScriptRoot 'torch_selftest.py'
    if (-not (Test-Path $selftest)) { throw ("missing helper: {0}" -f $selftest) }
    $rc = Invoke-Native -FilePath $py -Arguments @($selftest)
    if ($rc -ne 0) {
        Write-Host '    torch reports no usable GPU. See docs\02-install.md for the cu128/cu129/cu130 fallback.' -ForegroundColor Red
        exit 1
    }
}

Write-Host ''
Write-Host 'install_torch_cn.ps1: DONE' -ForegroundColor Green
