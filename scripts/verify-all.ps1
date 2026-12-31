#requires -Version 7.0
<#
.SYNOPSIS
  c-p 三层独立架构一键回归脚本（Kernel / Harness / 业务服务 / Web 控制台 / 部署配置）。

.DESCRIPTION
  严格按仓库当前目录名运行：
    kernel/                 企业底座 Kernel
    harness/                独立 Agent Harness 服务
    business-services/massage_store/  按摩门店独立业务服务（含独立 Vite 前端）
    web-console/            底座 Web 控制台

  Kernel 全量测试需要一个名字里带 test 的专用 PostgreSQL 测试库与 Redis：
    1) 显式传入 -DatabaseUrl / -RedisUrl；或
    2) 设置环境变量 CP_TEST_DATABASE_URL / CP_TEST_REDIS_URL；或
    3) 脚本自动探测本机 QA 容器 cplead1218-db-1 / cplead1218-redis-1（仅当存在时）。
  找不到测试库时，Kernel 只跑不依赖数据库的边界测试，并在汇总里明确标记 SKIP。

.PARAMETER DatabaseUrl
  专用测试库 SQLAlchemy URL（asyncpg），库名必须包含 test。

.PARAMETER RedisUrl
  测试 Redis URL（使用独立 db 编号，避免污染开发库）。

.PARAMETER SkipFrontend
  跳过 web-console 与业务服务独立前端构建。

.PARAMETER SkipBusiness
  跳过业务服务测试与独立前端构建。

.PARAMETER SkipKernelFull
  跳过耗时较长的 Kernel 全量数据库回归（仍会运行边界测试）。

.PARAMETER KeepTemp
  验证结束后保留 .tmp/verify 下的日志与 pytest 临时目录。
#>
[CmdletBinding()]
param(
  [string]$DatabaseUrl = $env:CP_TEST_DATABASE_URL,
  [string]$RedisUrl = $env:CP_TEST_REDIS_URL,
  [switch]$SkipFrontend,
  [switch]$SkipBusiness,
  [switch]$SkipKernelFull,
  [switch]$KeepTemp
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$TmpRoot = Join-Path $Root '.tmp\verify'
$PytestTmp = Join-Path $TmpRoot 'pytest'
$OriginalTemp = $env:TEMP
$OriginalTmp = $env:TMP
$VenvPython = Join-Path $Root 'kernel\.venv\Scripts\python.exe'
$Results = [System.Collections.Generic.List[object]]::new()

function Add-Result([string]$Name, [string]$Status, [string]$Detail = '') {
  $script:Results.Add([pscustomobject]@{ Step = $Name; Status = $Status; Detail = $Detail })
  $color = switch ($Status) { 'PASS' { 'Green' } 'FAIL' { 'Red' } 'SKIP' { 'Yellow' } default { 'Cyan' } }
  Write-Host ("[{0}] {1} {2}" -f $Status, $Name, $Detail) -ForegroundColor $color
}

function Invoke-Logged([string]$Name, [string]$WorkDir, [scriptblock]$Action) {
  $log = Join-Path $TmpRoot ($Name + '.log')
  Push-Location -LiteralPath $WorkDir
  try {
    $output = & $Action 2>&1
    $code = $LASTEXITCODE
    $output | Tee-Object -FilePath $log | Out-Host
    return $code
  } catch {
    $_ | Out-String | Tee-Object -FilePath $log | Out-Host
    return 1
  } finally {
    Pop-Location
  }
}

function Resolve-TestDatabase {
  if ($DatabaseUrl) { return $DatabaseUrl }
  try {
    $inspect = docker inspect cplead1218-db-1 --format '{{json .Config.Env}}' 2>$null
    if ($LASTEXITCODE -eq 0 -and $inspect) {
      $vars = $inspect | ConvertFrom-Json
      $password = ($vars | Where-Object { $_ -like 'POSTGRES_PASSWORD=*' } | Select-Object -First 1)
      if ($password) {
        $password = $password.Substring('POSTGRES_PASSWORD='.Length)
        return "postgresql+asyncpg://drawer_hub:$password@127.0.0.1:15433/cp_regression_test"
      }
    }
  } catch { }
  return ''
}

function Resolve-TestRedis {
  if ($RedisUrl) { return $RedisUrl }
  try {
    $name = docker inspect cplead1218-redis-1 --format '{{.Name}}' 2>$null
    if ($LASTEXITCODE -eq 0 -and $name) { return 'redis://127.0.0.1:16380/15' }
  } catch { }
  return ''
}

New-Item -ItemType Directory -Force -Path $TmpRoot, $PytestTmp | Out-Null
if (-not (Test-Path -LiteralPath $VenvPython)) {
  Write-Host "找不到 Kernel 虚拟环境：$VenvPython；请先创建 kernel/.venv 并安装依赖。" -ForegroundColor Red
  exit 2
}

Write-Host "== c-p 三层回归验证 ==" -ForegroundColor Cyan
Write-Host "仓库根目录：$Root"

# 1) 目录清理检查
$oldPaths = @('backend', 'frontend', 'biz', 'packages', 'plugins', 'services')
$badDirs = @()
foreach ($p in $oldPaths) {
  if (Test-Path -LiteralPath (Join-Path $Root $p)) { $badDirs += $p }
}
if ($badDirs.Count -eq 0) { Add-Result '目录清理检查' 'PASS' '旧顶层目录不存在' }
else { Add-Result '目录清理检查' 'FAIL' ("仍残留：" + ($badDirs -join ', ')) }

# 2) docker compose 配置校验
$composeCode = Invoke-Logged 'compose-config' $Root { docker compose config -q }
if ($composeCode -eq 0) { Add-Result 'compose 配置校验' 'PASS' } else { Add-Result 'compose 配置校验' 'FAIL' 'docker compose config -q 失败' }

# 3) Kernel 边界测试（不需要数据库）
$env:PYTHONPATH = Join-Path $Root 'kernel'
$env:TEMP = $PytestTmp
$env:TMP = $PytestTmp
$env:ENABLED_BIZ = ''
$env:SKIP_STARTUP_BOOTSTRAP = '1'
$code = Invoke-Logged 'kernel-boundary' (Join-Path $Root 'kernel') {
  & $VenvPython -m pytest tests\test_biz_boundary.py -q --tb=short
}
if ($code -eq 0) { Add-Result 'Kernel 边界测试' 'PASS' } else { Add-Result 'Kernel 边界测试' 'FAIL' "exit=$code" }

# 4) Kernel 全量测试（需要专用测试库 + Redis）
$db = Resolve-TestDatabase
$redis = Resolve-TestRedis
if ($SkipKernelFull) {
  Add-Result 'Kernel 全量测试' 'SKIP' '-SkipKernelFull'
} elseif (-not $db) {
  Add-Result 'Kernel 全量测试' 'SKIP' '未提供专用测试库（-DatabaseUrl / CP_TEST_DATABASE_URL / QA 容器）'
} elseif ($db -notmatch 'test') {
  Add-Result 'Kernel 全量测试' 'FAIL' '拒绝执行：测试库名必须包含 test'
} elseif (-not $redis) {
  Add-Result 'Kernel 全量测试' 'SKIP' '未提供测试 Redis（-RedisUrl / CP_TEST_REDIS_URL / QA 容器）'
} else {
  $env:DATABASE_URL = $db
  $env:REDIS_URL = $redis
  $code = Invoke-Logged 'kernel-full' (Join-Path $Root 'kernel') {
    & $VenvPython -m pytest tests -q --tb=short
  }
  if ($code -eq 0) { Add-Result 'Kernel 全量测试' 'PASS' } else { Add-Result 'Kernel 全量测试' 'FAIL' "exit=$code" }
}

# 5) Harness 测试（HTTP-only，不依赖 Kernel DB）
$env:PYTHONPATH = Join-Path $Root 'harness'
$code = Invoke-Logged 'harness' (Join-Path $Root 'harness') {
  # 禁用 pytest cacheprovider：本机 .pytest_cache 路径在部分 Windows 句柄环境下会让 pytest 收尾阶段挂起
  & $VenvPython -m pytest tests -q --tb=short -p no:cacheprovider
}
if ($code -eq 0) { Add-Result 'Harness 测试' 'PASS' } else { Add-Result 'Harness 测试' 'FAIL' "exit=$code" }

# 6) 业务服务测试 + 独立前端构建
if ($SkipBusiness) {
  Add-Result '业务服务测试' 'SKIP' '-SkipBusiness'
} else {
  $env:PYTHONPATH = Join-Path $Root 'business-services\massage_store'
  $code = Invoke-Logged 'business-tests' (Join-Path $Root 'business-services\massage_store') {
    & $VenvPython -m pytest tests -q --tb=short
  }
  if ($code -eq 0) { Add-Result '业务服务测试' 'PASS' } else { Add-Result '业务服务测试' 'FAIL' "exit=$code" }

  # Node/Next 构建必须使用系统原 TEMP，避免被 pytest 临时目录的 Windows 权限/Low 完整性影响。
  $env:TEMP = $OriginalTemp
  $env:TMP = $OriginalTmp

  if ($SkipFrontend) {
    Add-Result '业务服务独立前端构建' 'SKIP' '-SkipFrontend'
  } else {
    $bizWeb = Join-Path $Root 'business-services\massage_store\web'
    if (-not (Test-Path -LiteralPath (Join-Path $bizWeb 'node_modules'))) {
      $installCode = Invoke-Logged 'business-web-install' $bizWeb { npm install --no-audit --no-fund }
      if ($installCode -ne 0) { Add-Result '业务服务独立前端构建' 'FAIL' 'npm install 失败' }
    }
    if (Test-Path -LiteralPath (Join-Path $bizWeb 'node_modules')) {
      # 避开 Windows 编辑器/索引器对旧 dist 目录句柄导致的 EPERM；每次输出到独立临时目录。
      $env:VITE_OUT_DIR = Join-Path $TmpRoot ("biz-web-dist-" + [guid]::NewGuid().ToString('N'))
      $code = Invoke-Logged 'business-web-build' $bizWeb { npm run build }
      Remove-Item Env:VITE_OUT_DIR -ErrorAction SilentlyContinue
      if ($code -eq 0) { Add-Result '业务服务独立前端构建' 'PASS' } else { Add-Result '业务服务独立前端构建' 'FAIL' "exit=$code" }
    }
  }
}

# 7) web-console 类型检查 + 组件测试 + 生产构建
$env:TEMP = $OriginalTemp
$env:TMP = $OriginalTmp
if ($SkipFrontend) {
  Add-Result 'Web 控制台验证' 'SKIP' '-SkipFrontend'
} else {
  $web = Join-Path $Root 'web-console'
  $code = Invoke-Logged 'web-tsc' $web { npx tsc --noEmit }
  if ($code -eq 0) { Add-Result 'web-console tsc' 'PASS' } else { Add-Result 'web-console tsc' 'FAIL' "exit=$code" }

  $tests = Get-ChildItem -LiteralPath (Join-Path $web 'src\components\__tests__') -Filter '*.test.mjs' -File | Sort-Object Name
  $testFiles = @($tests | ForEach-Object { $_.FullName })
  $code = Invoke-Logged 'web-unit' $web { node --test @testFiles }
  if ($code -eq 0) { Add-Result 'web-console 组件测试' 'PASS' } else { Add-Result 'web-console 组件测试' 'FAIL' "exit=$code" }

  $code = Invoke-Logged 'web-build' $web { npm run build }
  if ($code -eq 0) { Add-Result 'web-console 构建' 'PASS' } else { Add-Result 'web-console 构建' 'FAIL' "exit=$code" }
}

Write-Host "`n== 汇总 ==" -ForegroundColor Cyan
$Results | Format-Table -AutoSize | Out-Host
$failed = @($Results | Where-Object { $_.Status -eq 'FAIL' })
$skipped = @($Results | Where-Object { $_.Status -eq 'SKIP' })
Write-Host ("PASS={0} FAIL={1} SKIP={2}" -f @($Results | Where-Object { $_.Status -eq 'PASS' }).Count, $failed.Count, $skipped.Count)

if (-not $KeepTemp) {
  Remove-Item -LiteralPath $TmpRoot -Recurse -Force -ErrorAction SilentlyContinue
}
if ($failed.Count -gt 0) { exit 1 }
exit 0
