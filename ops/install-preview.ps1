# Install for the current Windows user, using the existing preview database and CLI login.
[CmdletBinding()]
param(
    [Parameter(Mandatory)] [string] $VercelEntry,
    [Parameter(Mandatory)] [string] $Team
)
$ErrorActionPreference = "Stop"
$repo = (Resolve-Path "$PSScriptRoot/..").Path
$preview = (Resolve-Path "$repo/rust-api/target/scholarbench-preview").Path
$python = (Resolve-Path "$repo/.venv/Scripts/pythonw.exe").Path
$script = (Resolve-Path "$PSScriptRoot/preview.py").Path
$link = Get-Content -LiteralPath "$repo/frontend/.vercel/project.json" -Raw | ConvertFrom-Json
if ($link.projectName -ne "scholarbench" -or !$link.projectId) {throw "Check the linked Vercel project"}
foreach ($path in @("$preview/gateway.secret", "$preview/library.sqlite3", "$env:LOCALAPPDATA/ScholarBench/qdrant",
                    "$repo/rust-api/target/release/rag-ingest-api.exe", "$repo/rust-api/target/scholarbench-qdrant/qdrant.exe")) {
    if (!(Test-Path -LiteralPath $path)) {throw "Missing preview dependency $path"}
}
if ((Split-Path -Leaf $VercelEntry) -ne "vercel.exe") {throw "Use the native Vercel CLI executable"}
$config = @{
    vercel = (Resolve-Path -LiteralPath $VercelEntry).Path
    cloudflared = (Get-Command cloudflared.exe).Source
    ollama = (Get-Command ollama.exe).Source
    team = $Team
    projectId = $link.projectId
}
$config | ConvertTo-Json | Set-Content -LiteralPath "$preview/monitor.json" -Encoding utf8
$startup = [Environment]::GetFolderPath("Startup")
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut((Join-Path $startup "ScholarBench Preview.lnk"))
$shortcut.TargetPath = $python
$shortcut.WorkingDirectory = $repo
$shortcut.Arguments = '"' + $script + '"'
$shortcut.Description = "Start ScholarBench services and reconnect the protected Vercel preview"
$shortcut.Save()
Start-Process -FilePath $python -ArgumentList $shortcut.Arguments -WorkingDirectory $repo -WindowStyle Hidden
Write-Output "Installed ScholarBench Preview for this Windows user. See $preview/monitor.log."
