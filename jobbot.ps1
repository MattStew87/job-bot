param(
    [Parameter(Position=0)]
    [ValidateSet("Install","Init","Start","Open","Serve","Stop","Health","Dev","Verify","Backup","Restore","ExportStartup","Tools","Tool")]
    [string]$Action = "Health",
    [string]$Python,
    [string]$DataDir,
    [string]$Snapshot,
    [string]$Destination,
    [string]$Tool,
    [Parameter(ValueFromPipeline=$true)][AllowEmptyString()][string]$JsonLine,
    [ValidateRange(1024,65535)][int]$Port = 8787
)
$ErrorActionPreference = "Stop"
Push-Location -LiteralPath $PSScriptRoot
$executable = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
$previousHome = $env:JOB_BOT_HOME
if ($DataDir) { $env:JOB_BOT_HOME = $DataDir }

function Invoke-JobBotPython {
    & $executable @args
    if ($LASTEXITCODE -ne 0) { throw "Job Bot failed with code $LASTEXITCODE." }
}

function Invoke-JobBotNpm {
    & npm.cmd @args
    if ($LASTEXITCODE -ne 0) { throw "npm failed with code $LASTEXITCODE." }
}

function Test-JobBotServer {
    $response = Invoke-JobBotPython -m jobbot --port $Port probe | ConvertFrom-Json
    return $response.ready -eq $true
}

try {
    if ($Action -eq "Install") {
        if (-not (Test-Path -LiteralPath $executable)) {
            if ($Python) { & $Python -m venv .venv }
            elseif (Get-Command py.exe -ErrorAction SilentlyContinue) { & py.exe -3.12 -m venv .venv }
            elseif (Get-Command python.exe -ErrorAction SilentlyContinue) { & python.exe -m venv .venv }
            else { throw "Provide Python 3.12 with -Python or install it first." }
            if ($LASTEXITCODE) { throw "Could not create the virtual environment." }
        }
        Invoke-JobBotPython -m pip install --only-binary=:all: -r requirements.txt
        Invoke-JobBotPython -m pip check
        Invoke-JobBotNpm ci --ignore-scripts --no-fund --no-audit
        Invoke-JobBotNpm run build
        Invoke-JobBotPython -m jobbot init
        return
    }
    if (-not (Test-Path -LiteralPath $executable)) { throw "Run .\jobbot.ps1 Install first." }
    switch ($Action) {
        "Start" {
            if (-not (Test-JobBotServer)) {
                $process = Start-Process -FilePath $executable -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -PassThru -ArgumentList "-m", "jobbot", "--port", "$Port", "serve"
                $limit = [DateTime]::UtcNow.AddSeconds(30)
                while (-not (Test-JobBotServer)) {
                    if ($process.HasExited -or [DateTime]::UtcNow -ge $limit) { throw "Could not start Job Bot. Check the data directory and port or run Serve for details." }
                    Start-Sleep -Milliseconds 300
                }
            }
            Invoke-JobBotPython -m jobbot health
        }
        "Stop" {
            Invoke-JobBotPython -m jobbot --port $Port stop
            $limit = [DateTime]::UtcNow.AddSeconds(30)
            while (Test-JobBotServer) {
                if ([DateTime]::UtcNow -ge $limit) { throw "Worker still running. Check the selected data directory and port." }
                Start-Sleep -Milliseconds 400
            }
        }
        "Dev" { Invoke-JobBotNpm run dev }
        "ExportStartup" { Invoke-JobBotPython -m jobbot --port $Port export-startup }
        "Verify" {
            Invoke-JobBotPython -m tools.verify
        }
        "Restore" {
            if (!$Snapshot -or !$Destination) { throw "Supply -Snapshot and a new -Destination directory." }
            Invoke-JobBotPython -m jobbot restore $Snapshot $Destination
        }
        "Tool" {
            if (!$Tool) { throw "Use -Tool with a tool name and pipe a JSON object." }
            $OutputEncoding = [System.Text.UTF8Encoding]::new($false)
            $input | & $executable -m jobbot tool $Tool --stdin
            if ($LASTEXITCODE) { throw "The tool declined this request." }
        }
        default { Invoke-JobBotPython -m jobbot --port $Port $Action.ToLowerInvariant() }
    }
} finally {
    $env:JOB_BOT_HOME = $previousHome
    Pop-Location
}
