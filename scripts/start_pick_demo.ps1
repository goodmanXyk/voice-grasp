param(
    [string]$VisionPython = "C:\Users\admin\miniconda3\envs\sam3\python.exe",
    [string]$YoloxPython = "C:\Users\admin\miniconda3\envs\yolox\python.exe",
    [string]$TmsPython = ""
)

$ErrorActionPreference = "Stop"
if (-not (Test-Path $YoloxPython)) { throw "YOLOX grasp vision Python not found: $YoloxPython (create conda env 'yolox' and install YOLOX deps)" }
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$tmsRoot = Join-Path $root "tms"
if (-not $TmsPython) { $TmsPython = Join-Path $root ".venv-tms\Scripts\python.exe" }
$logDir = Join-Path $root "logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null

foreach ($port in @(8000, 1233, 8100, 3100, 8200, 8500)) {
    $client = [System.Net.Sockets.TcpClient]::new()
    try {
        $connected = $client.ConnectAsync("192.168.10.243", $port).Wait(250) -and $client.Connected
        if ($connected) { throw "Port $port is already in use." }
    } finally { $client.Dispose() }
}

foreach ($port in @(8300)) {
    $client = [System.Net.Sockets.TcpClient]::new()
    try {
        $connected = $client.ConnectAsync("127.0.0.1", $port).Wait(250) -and $client.Connected
        if ($connected) { throw "Port $port is already in use." }
    } finally { $client.Dispose() }
}

$pids = @{}
$pidFile = Join-Path $logDir "pick_demo_pids.json"
function Save-Pids {
    $tempFile = "$pidFile.tmp"
    $pids | ConvertTo-Json | Set-Content -Encoding UTF8 $tempFile
    Move-Item -LiteralPath $tempFile -Destination $pidFile -Force
}
Save-Pids
$voiceItems = @(
    # Browser microphone input is transcribed by the WSL ASR service.
    @{Name="asr"; Python="/opt/offline-ai/envs/asr/bin/python"; Script="/mnt/d/dongmeng/voice/asr_service.py"}
)
foreach ($item in $voiceItems) {
    $process = Start-Process -FilePath "wsl.exe" -ArgumentList @("-u", "root", "-e", $item.Python, $item.Script) -WorkingDirectory $root -WindowStyle Hidden -RedirectStandardOutput (Join-Path $logDir "$($item.Name).log") -RedirectStandardError (Join-Path $logDir "$($item.Name).error.log") -PassThru
    $pids[$item.Name] = $process.Id
    Save-Pids
    Start-Sleep -Milliseconds 800
}

$items = @(
    @{Name="tms"; Python=$TmsPython; Script=(Join-Path $tmsRoot "start.py"); Args=@()},
    @{Name="camera"; Python=$VisionPython; Script=(Join-Path $root "camera_vision\camera_server.py"); Args=@()},
    @{Name="grasp"; Python=$YoloxPython; Script=(Join-Path $root "grasp_vision\grasp_service.py"); Args=@()},
    @{Name="agent"; Python=$VisionPython; Script=(Join-Path $root "agent\agent_server.py"); Args=@()},
    @{Name="worker"; Python=$VisionPython; Script=(Join-Path $root "robot_worker\worker_supervisor.py"); Args=@("--config", (Join-Path $root "robot_worker\config.example.json"))}
)
foreach ($item in $items) {
    $args = @($item.Script) + @($item.Args)
    $process = Start-Process -FilePath $item.Python -ArgumentList $args -WorkingDirectory (Split-Path $item.Script) -WindowStyle Hidden -RedirectStandardOutput (Join-Path $logDir "$($item.Name).log") -RedirectStandardError (Join-Path $logDir "$($item.Name).error.log") -PassThru
    $pids[$item.Name] = $process.Id
    Save-Pids
    Start-Sleep -Milliseconds 700
}

function Wait-HttpReady([string]$Name, [string]$Url, [int]$TimeoutSeconds) {
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $response = Invoke-WebRequest -Uri $Url -TimeoutSec 3 -UseBasicParsing
            if ($response.StatusCode -eq 200) {
                Write-Host "$Name is ready: $Url"
                return $true
            }
        } catch {
            # Services can take several seconds to bind or initialize hardware.
        }
        Start-Sleep -Seconds 1
    }
    Write-Warning "$Name did not report ready within $TimeoutSeconds seconds: $Url"
    return $false
}

# Wait for the RGB-D camera health check before opening Agent. This endpoint
# stays unavailable until the camera has produced fresh frames.
$cameraReady = Wait-HttpReady "Camera" "http://192.168.10.243:8000/health" 60
$agentReady = Wait-HttpReady "Agent" "http://192.168.10.243:8200/health" 30

# tms/start.py opens its own page after the frontend has started.
Start-Process "http://192.168.10.243:8200/"
Write-Host "TMS:   http://192.168.10.243:3100/"
Write-Host "API:   http://192.168.10.243:8100/docs"
Write-Host "Agent: http://192.168.10.243:8200/ (text and voice)"
