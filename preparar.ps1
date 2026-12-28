$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Runtime = Join-Path $Root "runtime"
$Target = Join-Path $Runtime "python"
$Python = Join-Path $Target "python.exe"
$Version = "3.12.10"
$EmbedUrl = "https://www.python.org/ftp/python/$Version/python-$Version-embed-amd64.zip"
$GetPipUrl = "https://bootstrap.pypa.io/get-pip.py"

function Test-Python([string]$Exe) {
    if (-not (Test-Path $Exe)) { return $false }
    try {
        & $Exe -c "import sys; print(sys.executable)" | Out-Null
        return $LASTEXITCODE -eq 0
    } catch {
        return $false
    }
}

$existing = @(
    (Join-Path $Root ".venv\Scripts\python.exe"),
    $Python
)
foreach ($exe in $existing) {
    if (Test-Python $exe) { exit 0 }
}

New-Item -ItemType Directory -Force -Path $Runtime | Out-Null
$zipPath = Join-Path $Runtime "python-embed.zip"
Invoke-WebRequest -Uri $EmbedUrl -OutFile $zipPath
if (Test-Path $Target) { Remove-Item -Recurse -Force $Target }
Expand-Archive -Path $zipPath -DestinationPath $Target -Force
Remove-Item $zipPath -Force

$pth = Get-ChildItem -Path $Target -Filter "python*._pth" | Select-Object -First 1
if (-not $pth) { throw "O Python baixado veio incompleto." }
$text = Get-Content -Raw $pth.FullName
$text = $text.Replace("#import site", "import site")
if ($text -notmatch "import site") { $text += "`r`nimport site`r`n" }
Set-Content -Path $pth.FullName -Value $text -Encoding ASCII

$getPip = Join-Path $Runtime "get-pip.py"
Invoke-WebRequest -Uri $GetPipUrl -OutFile $getPip
& $Python $getPip
if ($LASTEXITCODE -ne 0) { throw "Não foi possível preparar o instalador do Python." }
Remove-Item $getPip -Force
