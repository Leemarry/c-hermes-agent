param(
  [string]$Proxy = ""
)

$ErrorActionPreference = "Stop"
$gitArgs = @()
if ($Proxy) {
  $gitArgs += @("-c", "http.proxy=$Proxy", "-c", "https.proxy=$Proxy")
}

Write-Host "Updating upstream NousResearch/hermes-agent submodule..."
git @gitArgs submodule update --init --remote --depth 1 vendor/hermes-agent
if ($LASTEXITCODE -ne 0) {
  exit $LASTEXITCODE
}

$sha = git -C vendor/hermes-agent rev-parse --short HEAD
Write-Host "Updated vendor/hermes-agent to $sha"
Write-Host "Review changes and run: git add vendor/hermes-agent && git commit -m `"chore: bump hermes-agent to $sha`""
