[CmdletBinding()]
param(
    [string]$Python = ".\\.venv\\Scripts\\python.exe",
    [switch]$Incremental
)

$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
$pythonPath = if ([System.IO.Path]::IsPathRooted($Python)) {
    $Python
} else {
    Join-Path $repoRoot $Python
}
$scriptPath = Join-Path $repoRoot "src\\scv2_dashboard.py"
$outputPath = Join-Path $repoRoot "SCV2-Dashboard.exe"
$workPath = Join-Path $repoRoot ".build\\pyinstaller-work"
$distPath = Join-Path $repoRoot ".build\\pyinstaller-dist"
$specPath = Join-Path $repoRoot ".build\\pyinstaller-spec"

if (-not (Test-Path -LiteralPath $pythonPath -PathType Leaf)) {
    throw "Python environment not found: $pythonPath. Create .venv and install requirements-build.txt."
}

& $pythonPath -c "import numpy, pyqtgraph, PySide6, serial, PyInstaller"
if ($LASTEXITCODE -ne 0) {
    throw "Dashboard build dependencies are missing. Install requirements-build.txt."
}

foreach ($target in @($workPath, $distPath, $specPath)) {
    $resolved = [System.IO.Path]::GetFullPath($target)
    $buildRoot = [System.IO.Path]::GetFullPath((Join-Path $repoRoot ".build")) + [System.IO.Path]::DirectorySeparatorChar
    if (-not $resolved.StartsWith($buildRoot, [System.StringComparison]::OrdinalIgnoreCase)) { throw "Build cleanup escaped workspace: $resolved" }
}

if (-not $Incremental) {
    Remove-Item -LiteralPath $workPath -Recurse -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $distPath -Recurse -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $specPath -Recurse -Force -ErrorAction SilentlyContinue
}
[string[]]$cleanArgs = @()
if (-not $Incremental) { $cleanArgs = @('--clean') }

& $pythonPath -m PyInstaller `
    --noconfirm `
    @cleanArgs `
    --onefile `
    --windowed `
    --name "SCV2-Dashboard" `
    --add-data "$repoRoot\firmware;firmware" `
    --add-data "$repoRoot\assets;assets" `
    --workpath $workPath `
    --distpath $distPath `
    --specpath $specPath `
    $scriptPath
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller failed to build the dashboard."
}

# Close every dashboard window first so active recordings can flush normally.
# Only SCV2 dashboard processes are targeted; never stop generic Python apps.
$replacedExecutables = @([System.IO.Path]::GetFullPath($outputPath),
    [System.IO.Path]::GetFullPath((Join-Path $distPath 'SCV2-Dashboard.exe')))
$dashboardProcesses = @(Get-Process -ErrorAction SilentlyContinue | Where-Object {
    $_.ProcessName -like 'SCV2-Dashboard*' -and $_.Path -in $replacedExecutables
})
foreach ($dashboardProcess in $dashboardProcesses) {
    try { [void]$dashboardProcess.CloseMainWindow() } catch { }
}
foreach ($dashboardProcess in $dashboardProcesses) {
    try {
        if (-not $dashboardProcess.WaitForExit(5000)) {
            Stop-Process -Id $dashboardProcess.Id -Force -ErrorAction Stop
            $dashboardProcess.WaitForExit()
        }
    } catch {
        if (Get-Process -Id $dashboardProcess.Id -ErrorAction SilentlyContinue) { throw }
    }
}

Copy-Item -LiteralPath (Join-Path $distPath "SCV2-Dashboard.exe") -Destination $outputPath -Force
$selfTest = Start-Process -FilePath $outputPath -ArgumentList "--self-test" -Wait -PassThru -WindowStyle Hidden
if ($selfTest.ExitCode -ne 0) {
    throw "The packaged dashboard failed its self-test."
}

$digest = (Get-FileHash -LiteralPath $outputPath -Algorithm SHA256).Hash.ToLowerInvariant()
Set-Content -LiteralPath ($outputPath + '.sha256') -Value ($digest + '  SCV2-Dashboard.exe') -Encoding ASCII
Write-Host "Portable dashboard created: $outputPath"
