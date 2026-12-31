#Requires -Version 7.0
<#
.SYNOPSIS
    清理本项目旧容器、旧镜像与 Docker 构建缓存（默认仅预演，不删除任何数据）。

.DESCRIPTION
    只处理白名单内的资源，绝不按通配符清理整个 Docker：
      - 旧版 c-p compose 栈的 6 个容器与 3 个自建镜像（c-p-api / c-p-worker / c-p-web）
      - 已退出的 program-v2-* 旧容器及其 2 个镜像
      - 可选：旧的 flexiv_massage:candidate-* 历史候选镜像（-IncludeLegacyCandidates）
      - 可选：悬空镜像与 Docker 构建缓存（-PruneDangling / -PruneBuildCache）
      - 可选：c-p 项目的命名卷（-PurgeProjectVolumes，默认不删，避免误删数据）
    其他正在运行的业务栈（cplead1218 QA 栈、sub2api、new-api、yudao、rmq 等）不会被触碰。

.EXAMPLE
    pwsh -NoProfile -File scripts/cleanup-legacy-docker.ps1
    pwsh -NoProfile -File scripts/cleanup-legacy-docker.ps1 -Execute -IncludeLegacyCandidates -PruneDangling -PruneBuildCache
#>
param(
    [switch]$Execute,
    [switch]$IncludeLegacyCandidates,
    [switch]$PruneDangling,
    [switch]$PruneBuildCache,
    [switch]$PurgeProjectVolumes,
    [switch]$Json
)

$ErrorActionPreference = 'Stop'
$script:actions = [System.Collections.Generic.List[object]]::new()

function Add-Action {
    param([string]$Kind, [string]$Target, [string]$Result)
    $entry = [ordered]@{ kind = $Kind; target = $Target; result = $Result }
    $script:actions.Add([pscustomobject]$entry) | Out-Null
    if (-not $Json) { Write-Host ("[{0}] {1} -> {2}" -f $Kind, $Target, $Result) }
}

function Invoke-Docker {
    param([string[]]$Arguments)
    $output = & docker @Arguments 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw "docker $($Arguments -join ' ') 失败（exit $LASTEXITCODE）：$output"
    }
    return ($output | Out-String).Trim()
}

function Test-DockerAvailable {
    try { & docker version --format '{{.Server.Version}}' *> $null; return ($LASTEXITCODE -eq 0) } catch { return $false }
}

if (-not (Test-DockerAvailable)) {
    Write-Error 'Docker 不可用或 Docker Desktop 未启动，无法执行清理。'
    exit 1
}

$composeContainers = @(
    'c-p-api-1', 'c-p-worker-1', 'c-p-web-1',
    'c-p-db-1', 'c-p-redis-1', 'c-p-minio-1'
)
$legacyStoppedContainers = @('program-v2-h5', 'program-v2-sim')
$projectImages = @('c-p-api:latest', 'c-p-worker:latest', 'c-p-web:latest')
$legacyImages = @('massage-v2-h5-preview:p2', 'massage-v2-verify:p2', 'massage-v2-verify:py310')
$projectVolumes = @('c-p_pgdata', 'c-p_redisdata', 'c-p_miniodata')

$allContainers = @()
try { $allContainers = @(docker ps -a --format '{{.Names}}') } catch { throw "读取容器列表失败：$_" }

# 1. 旧版 c-p compose 栈（运行中则先停再删）
foreach ($name in $composeContainers) {
    if ($allContainers -notcontains $name) { Add-Action 'container' $name 'not-found'; continue }
    if (-not $Execute) { Add-Action 'container' $name 'would-remove'; continue }
    try {
        Invoke-Docker @('rm', '-f', $name) | Out-Null
        Add-Action 'container' $name 'removed'
    } catch {
        Add-Action 'container' $name ("failed: " + $_.Exception.Message)
    }
}

# 2. 已退出的 program-v2-* 旧容器（运行中不删，防止误杀）
$running = @()
try { $running = @(docker ps --format '{{.Names}}') } catch { $running = @() }
foreach ($name in $legacyStoppedContainers) {
    if ($allContainers -notcontains $name) { Add-Action 'container' $name 'not-found'; continue }
    if ($running -contains $name) { Add-Action 'container' $name 'skipped-running'; continue }
    if (-not $Execute) { Add-Action 'container' $name 'would-remove'; continue }
    try {
        Invoke-Docker @('rm', $name) | Out-Null
        Add-Action 'container' $name 'removed'
    } catch {
        Add-Action 'container' $name ("failed: " + $_.Exception.Message)
    }
}

# 3. 项目自建镜像与旧 program 镜像（有容器引用时 docker 会拒绝，不强制）
$imagesToRemove = @($projectImages + $legacyImages)
$existingImages = @()
try { $existingImages = @(docker images --format '{{.Repository}}:{{.Tag}}') } catch { $existingImages = @() }
foreach ($image in $imagesToRemove) {
    if ($existingImages -notcontains $image) { Add-Action 'image' $image 'not-found'; continue }
    if (-not $Execute) { Add-Action 'image' $image 'would-remove'; continue }
    try {
        Invoke-Docker @('rmi', $image) | Out-Null
        Add-Action 'image' $image 'removed'
    } catch {
        Add-Action 'image' $image ("failed: " + $_.Exception.Message)
    }
}

# 4. 可选：旧 flexiv_massage:candidate-* 候选镜像
if ($IncludeLegacyCandidates) {
    $candidates = @($existingImages | Where-Object { $_ -match '^flexiv_massage:candidate-' } | Sort-Object -Unique)
    foreach ($image in $candidates) {
        if (-not $Execute) { Add-Action 'image' $image 'would-remove'; continue }
        try {
            Invoke-Docker @('rmi', $image) | Out-Null
            Add-Action 'image' $image 'removed'
        } catch {
            Add-Action 'image' $image ("failed: " + $_.Exception.Message)
        }
    }
    if ($candidates.Count -eq 0) { Add-Action 'image' 'flexiv_massage:candidate-*' 'not-found' }
}

# 5. 可选：悬空镜像
if ($PruneDangling) {
    if (-not $Execute) {
        Add-Action 'image-prune' 'dangling' 'would-prune'
    } else {
        try {
            Invoke-Docker @('image', 'prune', '-f') | Out-Null
            Add-Action 'image-prune' 'dangling' 'pruned'
        } catch {
            Add-Action 'image-prune' 'dangling' ("failed: " + $_.Exception.Message)
        }
    }
}

# 6. 可选：Docker 构建缓存
if ($PruneBuildCache) {
    if (-not $Execute) {
        Add-Action 'builder-prune' 'build-cache' 'would-prune'
    } else {
        try {
            Invoke-Docker @('builder', 'prune', '-af') | Out-Null
            Add-Action 'builder-prune' 'build-cache' 'pruned'
        } catch {
            Add-Action 'builder-prune' 'build-cache' ("failed: " + $_.Exception.Message)
        }
    }
}

# 7. 可选：c-p 项目命名卷（默认保留，避免误删数据）
if ($PurgeProjectVolumes) {
    $volumes = @()
    try { $volumes = @(docker volume ls --format '{{.Name}}') } catch { $volumes = @() }
    foreach ($vol in $projectVolumes) {
        if ($volumes -notcontains $vol) { Add-Action 'volume' $vol 'not-found'; continue }
        if (-not $Execute) { Add-Action 'volume' $vol 'would-remove'; continue }
        try {
            Invoke-Docker @('volume', 'rm', $vol) | Out-Null
            Add-Action 'volume' $vol 'removed'
        } catch {
            Add-Action 'volume' $vol ("failed: " + $_.Exception.Message)
        }
    }
}

$summary = [ordered]@{
    mode = if ($Execute) { 'execute' } else { 'dry-run' }
    actions = $script:actions.Count
    removed = @($script:actions | Where-Object { $_.result -in @('removed', 'pruned') }).Count
    failed = @($script:actions | Where-Object { $_.result -like 'failed:*' }).Count
}
if ($Json) {
    [pscustomobject]@{ summary = $summary; actions = $script:actions } | ConvertTo-Json -Depth 5
} else {
    Write-Host ("完成：{0}，共 {1} 项，删除/清理 {2} 项，失败 {3} 项" -f $summary.mode, $summary.actions, $summary.removed, $summary.failed)
}
if ($summary.failed -gt 0) { exit 2 }
