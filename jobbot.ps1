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
        if (-not (Get-Command node.exe -ErrorAction SilentlyContinue) -or
            -not (Get-Command npm.cmd -ErrorAction SilentlyContinue) -or
            [version](& node.exe -p "process.versions.node") -lt [version]"22.12.0") {
            throw "Install Node 22.12 or later with npm before building Job Bot."
        }
        $installed = Test-Path -LiteralPath $executable
        $launcherArgs = @()
        if ($installed) { $Python = $executable }
        elseif (-not $Python) {
            if (Get-Command py.exe -ErrorAction SilentlyContinue) {
                $Python = "py.exe"
                $launcherArgs = @("-3.12")
            } elseif (Get-Command python.exe -ErrorAction SilentlyContinue) {
                $Python = "python.exe"
            } else { throw "Provide Python 3.12 with -Python or install it first." }
        }
        & $Python @launcherArgs -c "import sys; sys.exit(sys.version_info[:2] != (3, 12))"
        if ($LASTEXITCODE) {
            if ($installed) { throw "The project .venv needs Python 3.12. Recreate it with that version." }
            throw "Provide a working Python 3.12 executable with -Python."
        }
        if (-not $installed) {
            & $Python @launcherArgs -m venv .venv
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
        "Stop" { Invoke-JobBotPython -m jobbot --port $Port stop }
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
