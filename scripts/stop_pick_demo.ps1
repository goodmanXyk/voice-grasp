$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$pidFile = Join-Path $root "logs\pick_demo_pids.json"
$visionPython = "C:\Users\admin\miniconda3\envs\sam3\python.exe"
$yoloxPython = "C:\Users\admin\miniconda3\envs\yolox\python.exe"
$tmsPython = Join-Path $root ".venv-tms\Scripts\python.exe"

$expectedScripts = @{
    asr = "/mnt/d/dongmeng/voice/asr_service.py"
    tms = (Join-Path $root "tms\start.py")
    camera = (Join-Path $root "camera_vision\camera_server.py")
    grasp = (Join-Path $root "grasp_vision\grasp_service.py")
    agent = (Join-Path $root "agent\agent_server.py")
    worker = (Join-Path $root "robot_worker\worker_supervisor.py")
}
$serviceScripts = @{
    tms = @("start.py")
    camera = @("camera_server.py")
    grasp = @("grasp_service.py")
    agent = @("agent_server.py")
    worker = @("worker_supervisor.py", "worker.py")
}

function Stop-ProcessTree([int]$ProcessId) {
    $children = Get-CimInstance Win32_Process -Filter "ParentProcessId = $ProcessId" -ErrorAction SilentlyContinue
    foreach ($child in $children) { Stop-ProcessTree ([int]$child.ProcessId) }
    Stop-Process -Id $ProcessId -Force -ErrorAction SilentlyContinue
}

function Test-ExpectedServiceProcess($process, [string]$service) {
    if (-not $process) { return $false }
    $commandLine = [string]$process.CommandLine
    if (-not $commandLine) { return $false }

    if ($service -eq "tms-api") {
        return ($process.ExecutablePath -ieq $tmsPython) -and
            ($commandLine -match "uvicorn") -and
            ($commandLine -match "app\.main:app") -and
            ($commandLine -match "--port\s+8100")
    }
    if ($service -eq "tms-frontend") {
        return ([string]$process.Name -ieq "node.exe") -and
            ($commandLine -match "next") -and
            ($commandLine -match "start") -and
            ($commandLine -match "3100") -and
            ($commandLine -match "192\.168\.10\.243")
    }

    if ($service -eq "asr") {
        return ($commandLine.IndexOf($expectedScripts.asr, [System.StringComparison]::OrdinalIgnoreCase) -ge 0)
    }

    $expectedExecutable = if ($service -eq "tms") {
        $tmsPython
    } elseif ($service -eq "grasp") {
        $yoloxPython
    } else {
        $visionPython
    }
    if ($process.ExecutablePath -ine $expectedExecutable) { return $false }
    foreach ($scriptName in $serviceScripts[$service]) {
        if ($commandLine.IndexOf($scriptName, [System.StringComparison]::OrdinalIgnoreCase) -ge 0) {
            return $true
        }
    }
    return $false
}

function Get-StopRootProcess($process, [string]$service) {
    $rootProcess = $process
    $parentId = [int]$process.ParentProcessId
    while ($parentId -gt 0) {
        $parent = Get-CimInstance Win32_Process -Filter "ProcessId = $parentId" -ErrorAction SilentlyContinue
        if (-not $parent) { break }

        $promoteToSupervisor = (
            $service -eq "worker" -and
            (Test-ExpectedServiceProcess $parent "worker") -and
            ([string]$parent.CommandLine -match "worker_supervisor\.py")
        )
        $promoteToTmsLauncher = (
            $service -in @("tms-api", "tms-frontend") -and
            (Test-ExpectedServiceProcess $parent "tms")
        )
        if ($promoteToSupervisor -or $promoteToTmsLauncher) {
            $rootProcess = $parent
            $parentId = [int]$parent.ParentProcessId
            continue
        }
        break
    }
    return $rootProcess
}

$items = $null
if (Test-Path -LiteralPath $pidFile) {
    try { $items = Get-Content -Raw -LiteralPath $pidFile | ConvertFrom-Json }
    catch { Write-Warning "Could not read demo PID file: $_" }
} else {
    Write-Host "No demo PID file; falling back to verified project listeners."
}

if ($items) {
    foreach ($property in @($items.PSObject.Properties)) {
        $service = [string]$property.Name
        if (-not $expectedScripts.ContainsKey($service)) {
            Write-Warning "Skipping unknown PID entry: $service"
            continue
        }
        $process = Get-CimInstance Win32_Process -Filter "ProcessId = $([int]$property.Value)" -ErrorAction SilentlyContinue
        if ($process) {
            if (-not (Test-ExpectedServiceProcess $process $service)) {
                Write-Warning "Skipping PID $($process.ProcessId) for ${service}: executable or command line does not match."
                continue
            }
            Stop-ProcessTree ([int]$process.ProcessId)
            Write-Host "Stopped $service process tree at PID $($process.ProcessId)"
        }
    }
}

# A previous stop may have removed the PID file while leaving independently
# launched service processes behind. Recheck known demo ports and stop only a
# listener whose executable and command line identify it as this project.
$portServices = @(
    @{ Port = 8000; Service = "camera" },
    @{ Port = 1233; Service = "grasp" },
    @{ Port = 8100; Service = "tms-api" },
    @{ Port = 3100; Service = "tms-frontend" },
    @{ Port = 8200; Service = "agent" },
    @{ Port = 8500; Service = "worker" }
)
foreach ($entry in $portServices) {
    $listeners = Get-NetTCPConnection -State Listen -LocalPort $entry.Port -ErrorAction SilentlyContinue
    foreach ($ownerId in @($listeners | Select-Object -ExpandProperty OwningProcess -Unique)) {
        $process = Get-CimInstance Win32_Process -Filter "ProcessId = $([int]$ownerId)" -ErrorAction SilentlyContinue
        if (-not $process) { continue }
        if (Test-ExpectedServiceProcess $process $entry.Service) {
            $stopRoot = Get-StopRootProcess $process $entry.Service
            Stop-ProcessTree ([int]$stopRoot.ProcessId)
            Write-Host "Stopped orphaned $($entry.Service) listener on port $($entry.Port), PID $($process.ProcessId), root PID $($stopRoot.ProcessId)"
        } else {
            Write-Warning "Port $($entry.Port) is owned by a process that does not match this demo; leaving PID $ownerId untouched."
        }
    }
}

wsl -u root -e pkill -f /mnt/d/dongmeng/voice/asr_service.py 2>$null
if (Test-Path -LiteralPath $pidFile) { Remove-Item -LiteralPath $pidFile -Force }
