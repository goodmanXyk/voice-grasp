#Requires -Version 5.1
<#
    setup_yolox.ps1 -- install YOLOX into a conda env on Windows (cu128 / sm_120 Blackwell).

    Tailored for: Windows 11 + RTX 5060 Laptop (8 GB, sm_120) + conda env "yolox" (Python 3.12).

    Why cu128 and not the default PyPI torch:
      * PyPI / mirror "torch" wheels for Windows are CPU-only (2.15.0 = 121 MB vs cu128 = 3.05 GB).
      * cu130+ needs driver >= 580; this box has 577.12 (CUDA 12.9) -> cu128 or cu129 only.
      * sm_120 kernels first shipped in torch 2.7.0 + cu128.

    Why no CUDA Toolkit / MSVC:
      * yolox\setup.py line 49: `if sys.platform != "win32"` -> yolox._C is never built on Windows.

    This script is idempotent: safe to re-run. ASCII-only on purpose (encoding safety).

    Examples:
      conda activate yolox
      powershell -ExecutionPolicy Bypass -File yolox\scripts\setup_yolox.ps1
      powershell -ExecutionPolicy Bypass -File yolox\scripts\setup_yolox.ps1 -SkipTorch
      powershell -ExecutionPolicy Bypass -File yolox\scripts\setup_yolox.ps1 -DryRun
#>
[CmdletBinding()]
param(
    # 默认用当前激活的 conda 环境；没激活就显式传 -EnvRoot "C:\...\envs\yolox"
    [string]$EnvRoot    = $env:CONDA_PREFIX,
    # YOLOX 源码根目录 = 本脚本上一级（yolox\）
    [string]$RepoRoot   = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path,
    [string]$TorchSpec  = 'torch==2.7.1+cu128',
    [string]$TvSpec     = 'torchvision==0.22.1+cu128',
    [string]$TorchIndex = 'https://download.pytorch.org/whl/cu128',
    [string]$PypiIndex  = 'https://mirrors.aliyun.com/pypi/simple',
    [switch]$SkipTorch,
    [switch]$SkipDemo,
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
$ProgressPreference    = 'SilentlyContinue'
$env:PIP_DISABLE_PIP_VERSION_CHECK = '1'

$script:Py = Join-Path $EnvRoot 'python.exe'
$script:StepNo = 0

function Write-Step {
    param([string]$Text)
    $script:StepNo++
    Write-Host ''
    Write-Host ('=' * 70) -ForegroundColor DarkGray
    Write-Host ("[{0}] {1}" -f $script:StepNo, $Text) -ForegroundColor Cyan
    Write-Host ('=' * 70) -ForegroundColor DarkGray
}

function Write-Note {
    param([string]$Text)
    Write-Host ("    " + $Text) -ForegroundColor DarkGray
}

function Invoke-Native {
    <#
      PowerShell 5.1 pitfall: with $ErrorActionPreference='Stop', ANY stderr output
      from a native exe (pip warnings, curl progress) becomes a terminating
      NativeCommandError and kills the script. So downgrade to 'Continue' for the
      duration of the call and judge success by $LASTEXITCODE only.
      Returns the exit code.
    #>
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [string[]]$Arguments = @()
    )
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        # `| Out-Host` is load-bearing: without it the child process' stdout would
        # leak into this function's return value and the exit code check breaks.
        & $FilePath @Arguments | Out-Host
        $code = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $prev
    }
    return $code
}

function Invoke-Py {
    <# Run the env python with arguments; stop on non-zero exit. #>
    param([string[]]$Arguments)
    $shown = "python " + ($Arguments -join ' ')
    if ($DryRun) {
        Write-Host ("    [dry-run] " + $shown) -ForegroundColor Yellow
        return
    }
    Write-Host ("    > " + $shown) -ForegroundColor DarkGray
    $code = Invoke-Native -FilePath $script:Py -Arguments $Arguments
    if ($code -ne 0) {
        throw ("command failed (exit {0}): python {1}" -f $code, ($Arguments -join ' '))
    }
}

# ---------------------------------------------------------------- preflight
Write-Step 'Preflight: check the conda env and repo'

if (-not (Test-Path $script:Py)) {
    throw ("python.exe not found: {0}`n先 conda activate yolox（或显式传 -EnvRoot）；环境不存在就先建: conda create -n yolox python=3.12" -f $script:Py)
}
if (-not (Test-Path $RepoRoot)) {
    throw ("repo not found: {0}" -f $RepoRoot)
}
if (-not (Test-Path (Join-Path $RepoRoot 'setup.py'))) {
    throw ("{0} does not look like the YOLOX repo (setup.py missing)" -f $RepoRoot)
}

Write-Note ("env python : " + $script:Py)
Write-Note ("repo root  : " + $RepoRoot)
Write-Note ("torch spec : {0} / {1}" -f $TorchSpec, $TvSpec)
Write-Note ("torch index: " + $TorchIndex)

if (-not $DryRun) {
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $verOut = @(& $script:Py -c "import sys; print(sys.version.split()[0])")
        $verCode = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $prevEap
    }
    if ($verCode -ne 0) {
        throw ("cannot run the env python: " + ($verOut -join ' '))
    }
    $verStr = ($verOut -join '').Trim()
    Write-Note ("python ver : " + $verStr)
    if ($verStr -notmatch '^3\.12') {
        Write-Warning ("python is not 3.12 -- wheels in this guide were verified for cp312")
    }
}

Push-Location $RepoRoot
try {
    # ------------------------------------------------------------ torch
    if ($SkipTorch) {
        Write-Step 'Skip torch install (-SkipTorch)'
    }
    else {
        Write-Step 'Install PyTorch cu128 (about 3.05 GB download, be patient)'
        Write-Note 'Measured on this host: download.pytorch.org 0.17 MB/s (~5 h), SJTU mirror 13.5 MB/s (~4 min).'
        Write-Note 'If this is too slow, kill it and run instead:'
        Write-Note '  powershell.exe -NoProfile -ExecutionPolicy Bypass -File yolox\scripts\install_torch_cn.ps1'
        Write-Note 'then re-run this script with -SkipTorch.'
        Write-Note 'Note: the CN mirrors are a FLAT listing, so they cannot be used as --index-url.'
        Write-Note 'The +cu128 local version prevents pip from picking the CPU wheel.'
        Invoke-Py @(
            '-m', 'pip', 'install',
            '--index-url', $TorchIndex,
            '--extra-index-url', $PypiIndex,
            $TorchSpec, $TvSpec
        )
    }

    # ------------------------------------------------------------ verify torch
    Write-Step 'Verify torch sees the GPU and can launch real kernels'
    if ($DryRun) {
        Write-Host '    [dry-run] torch sanity check skipped' -ForegroundColor Yellow
    }
    else {
        # NOTE: do not inline python code with `-c "..."` here -- PowerShell 5.1
        # strips the double quotes when passing args to a native exe and the
        # snippet arrives mangled. A real .py file sidesteps that entirely.
        $selftest = Join-Path $RepoRoot 'scripts\torch_selftest.py'
        if (-not (Test-Path $selftest)) { throw ("missing helper: {0}" -f $selftest) }
        $rc = Invoke-Native -FilePath $script:Py -Arguments @($selftest)
        if ($rc -ne 0) {
            throw 'torch cannot use the GPU -- see docs\02-install.md'
        }
    }

    # ------------------------------------------------------------ deps
    Write-Step 'Install YOLOX runtime dependencies'
    Invoke-Py @(
        '-m', 'pip', 'install', '-i', $PypiIndex,
        # 装 contrib 版（是 opencv-python 的超集）：pick/ 和上游 demo 都能用，
        # 避免两个 cv2 发行包同时装、互相覆盖文件
        'opencv-contrib-python', 'loguru', 'tqdm', 'thop', 'tabulate', 'psutil',
        'pycocotools', 'onnx', 'onnxruntime', 'tensorboard', 'wheel'
    )
    Write-Note 'tensorboard is NOT optional: yolox\core\trainer.py:11 imports it at module level.'
    Write-Note 'The demo runs without it, but tools\train.py fails with ModuleNotFoundError.'

    # ------------------------------------------------------------ yolox itself
    Write-Step 'Install YOLOX in editable mode (no compile on Windows)'
    Write-Note '--no-deps avoids the pinned onnx-simplifier==0.4.10 drag-in.'
    Write-Note '--no-build-isolation uses the setuptools already in the env.'
    Invoke-Py @('-m', 'pip', 'install', '-e', '.', '--no-deps', '--no-build-isolation')

    # ------------------------------------------------------------ health check
    Write-Step 'Run environment health check (real GPU kernel test)'
    $checker = Join-Path $RepoRoot 'scripts\check_env.py'
    if (Test-Path $checker) {
        Invoke-Py @($checker)
    }
    else {
        Write-Warning ("check_env.py not found at {0} -- skipped" -f $checker)
    }

    # ------------------------------------------------------------ demo
    if ($SkipDemo) {
        Write-Step 'Skip smoke test (-SkipDemo)'
    }
    else {
        Write-Step 'Download yolox_s.pth and run the image demo'
        $wdir = Join-Path $RepoRoot 'pretrained'
        if (-not (Test-Path $wdir)) { New-Item -ItemType Directory -Path $wdir -Force | Out-Null }
        $pth = Join-Path $wdir 'yolox_s.pth'
        $url = 'https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_s.pth'

        if ((Test-Path $pth) -and ((Get-Item $pth).Length -gt 60MB)) {
            Write-Note ('weights already present: ' + $pth)
        }
        elseif ($DryRun) {
            Write-Host ('    [dry-run] curl.exe -L -o {0} {1}' -f $pth, $url) -ForegroundColor Yellow
        }
        else {
            Write-Note ('downloading ' + $url)
            if (Get-Command curl.exe -ErrorAction SilentlyContinue) {
                $rc = Invoke-Native -FilePath 'curl.exe' -Arguments @('-L', '--fail', '--retry', '3', '-o', $pth, $url)
                if ($rc -ne 0) { throw ('weight download failed (curl exit {0})' -f $rc) }
            }
            else {
                Invoke-WebRequest -Uri $url -OutFile $pth
            }
            Write-Note ('saved ' + $pth)
        }

        Write-Note 'NOTE: --device must be set explicitly; demo defaults to cpu.'
        Invoke-Py @(
            'tools\demo.py', 'image',
            '-f', 'exps/default/yolox_s.py',
            '-c', $pth,
            '--path', 'assets\dog.jpg',
            '--conf', '0.25',
            '--nms', '0.45',
            '--device', 'gpu',
            '--save_result'
        )

        if (-not $DryRun) {
            $res = Get-ChildItem (Join-Path $RepoRoot 'YOLOX_outputs\yolox_s\vis_res') -Recurse -File -ErrorAction SilentlyContinue |
                Sort-Object LastWriteTime -Descending | Select-Object -First 1
            if ($res) {
                Write-Host ''
                Write-Host ('    result image: ' + $res.FullName) -ForegroundColor Green
            }
            else {
                Write-Warning 'no result image found under YOLOX_outputs\yolox_s\vis_res'
            }
        }
    }
}
finally {
    Pop-Location
}

# ---------------------------------------------------------------- summary
Write-Host ''
Write-Host ('=' * 70) -ForegroundColor Green
Write-Host ' DONE' -ForegroundColor Green
Write-Host ('=' * 70) -ForegroundColor Green
Write-Note 'Next steps:'
Write-Note '  demo  : python tools\demo.py image -f exps/default/yolox_s.py -c pretrained\yolox_s.pth --path assets\dog.jpg --device gpu --save_result'
Write-Note '  train : python tools\train.py -f exps/default/yolox_s.py -d 1 -b 16 --fp16 -o'
Write-Note '  eval  : python tools\eval.py -f exps/default/yolox_s.py -c pretrained\yolox_s.pth -b 16 -d 1 --conf 0.001 --fp16 --fuse'
Write-Note '  onnx  : python tools\export_onnx.py -f exps/default/yolox_s.py -c pretrained\yolox_s.pth --output-name yolox_s.onnx --no-onnxsim'
Write-Note ''
    Write-Note 'Full guide: docs\02-install.md'
