<#
.SYNOPSIS
  c-p 三层独立架构一键回归脚本（Kernel / Harness / 业务服务 / Web 控制台 / 部署配置）。

.DESCRIPTION
  兼容 Windows PowerShell 5.1 与 PowerShell 7+（无 pwsh 环境也可直接运行）。
  严格按仓库当前目录名运行：
    kernel/                         企业底座 Kernel（使用 kernel\.venv）
    harness/                        独立 Agent Harness 服务（使用 harness\.venv）
    business-services/massage_store/  按摩门店独立业务服务（含独立 Vite 前端）
    web-console/                    底座 Web 控制台

  数据库安全红线：
    所有真实数据库测试仅允许连接库名以 _test 或 -test 结尾的专用测试库，绝不连开发库或线上库。
    - Kernel 全量测试：通过 -DatabaseUrl / CP_TEST_DATABASE_URL 与 -RedisUrl / CP_TEST_REDIS_URL 传入，
      或自动探测本机 QA 容器 cplead1218-db-1 / cplead1218-redis-1。
    - Harness 真 PG 测试：通过 -HarnessDatabaseUrl / HARNESS_DATABASE_URL 传入；
      未显式传入但已提供 Kernel 测试库时，自动派生同实例的 drawer_hub_harness_test。
      脚本会先对 Harness 测试库执行 alembic upgrade head，并同时注入 HARNESS_TEST_DATABASE_URL
      （去除 +asyncpg / +psycopg 后缀的 postgresql:// DSN）。

  收紧后的退出码语义：
    0 = 全部档位 PASS、无 FAIL、无 SKIP、全量真库测试无意外 skipped
    1 = 存在 FAIL（或全量真库档位存在意外 skipped）
    2 = 无 FAIL 但存在 SKIP / 缺真库（汇总标 INCOMPLETE，严禁假通过）

.PARAMETER DatabaseUrl
  Kernel 专用测试库 SQLAlchemy URL（asyncpg），库名必须以 _test 或 -test 结尾。

.PARAMETER HarnessDatabaseUrl
  Harness 专用测试库 SQLAlchemy URL（asyncpg），库名必须以 _test 或 -test 结尾。

.PARAMETER RedisUrl
  Kernel 测试 Redis URL（使用独立 db 编号，避免污染开发库）。

.PARAMETER SkipFrontend
  跳过 web-console（tsc / 单测 / build / verify:build）与业务服务独立前端构建。

.PARAMETER SkipBusiness
  跳过业务服务测试与独立前端构建。

.PARAMETER SkipKernelFull
  跳过耗时较长的 Kernel 全量数据库回归（仍运行边界测试与 ruff；汇总将标 INCOMPLETE 并 exit 2）。

.PARAMETER SkipHarnessPg
  跳过 Harness 真实 PostgreSQL 检查点与恢复测试（汇总将标 INCOMPLETE 并 exit 2）。

.PARAMETER KeepTemp
  验证结束后保留 .tmp/verify 下的日志与 pytest 临时目录。
#>
[CmdletBinding()]
param(
  [string]$DatabaseUrl = $env:CP_TEST_DATABASE_URL,
  [string]$HarnessDatabaseUrl = $env:HARNESS_DATABASE_URL,
  [string]$RedisUrl = $env:CP_TEST_REDIS_URL,
  [switch]$SkipFrontend,
  [switch]$SkipBusiness,
  [switch]$SkipKernelFull,
  [switch]$SkipHarnessPg,
  [switch]$KeepTemp
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$TmpRoot = Join-Path $Root '.tmp\verify'
$PytestTmp = Join-Path $TmpRoot 'pytest'
$OriginalTemp = $env:TEMP
$OriginalTmp = $env:TMP
$KernelPython = Join-Path $Root 'kernel\.venv\Scripts\python.exe'
$KernelRuff = Join-Path $Root 'kernel\.venv\Scripts\ruff.exe'
$HarnessPython = Join-Path $Root 'harness\.venv\Scripts\python.exe'
$Results = [System.Collections.Generic.List[object]]::new()

function Add-Result([string]$Name, [string]$Status, [string]$Detail = '') {
  $script:Results.Add([pscustomobject]@{ Step = $Name; Status = $Status; Detail = $Detail })
  $color = switch ($Status) {
    'PASS' { 'Green' }
    'FAIL' { 'Red' }
    'SKIP' { 'Yellow' }
    'INCOMPLETE' { 'Magenta' }
    default { 'Cyan' }
  }
  Write-Host ("[{0}] {1} {2}" -f $Status, $Name, $Detail) -ForegroundColor $color
}

function Invoke-Logged([string]$Name, [string]$WorkDir, [scriptblock]$Action) {
  $log = Join-Path $TmpRoot ($Name + '.log')
  Write-Host ("[START] {0}" -f $Name) -ForegroundColor DarkGray
  Push-Location -LiteralPath $WorkDir
  $prevEap = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  $lines = [System.Collections.Generic.List[string]]::new()
  $writer = [System.IO.StreamWriter]::new($log, $false, [System.Text.UTF8Encoding]::new($false))
  $writer.AutoFlush = $true
  try {
    & $Action 2>&1 | ForEach-Object {
      $line = $_.ToString()
      $lines.Add($line)
      $writer.WriteLine($line)
      if ($Name -ne 'kernel-full' -or $line -match '^(FAILED|ERROR|===|\d+ passed|\d+ failed|\d+ skipped)') {
        Write-Host $line
      }
    }
    $code = $LASTEXITCODE
    return [pscustomobject]@{ Code = $code; Output = ($lines -join "`n"); Log = $log }
  } catch {
    $errText = ($_ | Out-String)
    $writer.WriteLine($errText)
    Write-Host $errText
    return [pscustomobject]@{ Code = 1; Output = $errText; Log = $log }
  } finally {
    $writer.Dispose()
    $ErrorActionPreference = $prevEap
    Pop-Location
  }
}

function Get-DbName([string]$Url) {
  if (-not $Url) { return '' }
  $noQuery = ($Url -split '\?', 2)[0]
  $idx = $noQuery.LastIndexOf('/')
  if ($idx -lt 0) { return '' }
  return $noQuery.Substring($idx + 1).Trim().ToLowerInvariant()
}

function Test-SafeTestDbUrl([string]$Url) {
  $name = Get-DbName $Url
  return ($name.EndsWith('_test') -or $name.EndsWith('-test'))
}

function ConvertTo-PsycopgDsn([string]$Url) {
  foreach ($prefix in @('postgresql+asyncpg://', 'postgresql+psycopg://', 'postgres+psycopg://')) {
    if ($Url.StartsWith($prefix)) {
      return 'postgresql://' + $Url.Substring($prefix.Length)
    }
  }
  return $Url
}

function Get-PytestSummary([string]$Text) {
  $passed = 0; $failed = 0; $skipped = 0; $errors = 0
  $lines = @($Text -split "`r?`n")
  for ($i = $lines.Count - 1; $i -ge 0; $i--) {
    $line = $lines[$i].Trim()
    if ($line -match '(\d+\s+(passed|failed|skipped|error|errors))') {
      if ($line -match '(\d+)\s+passed') { $passed = [int]$matches[1] }
      if ($line -match '(\d+)\s+failed') { $failed = [int]$matches[1] }
      if ($line -match '(\d+)\s+skipped') { $skipped = [int]$matches[1] }
      if ($line -match '(\d+)\s+errors?') { $errors = [int]$matches[1] }
      return [pscustomobject]@{ Passed = $passed; Failed = $failed; Skipped = $skipped; Errors = $errors; Raw = $line }
    }
  }
  return [pscustomobject]@{ Passed = 0; Failed = 0; Skipped = 0; Errors = 0; Raw = '' }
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

function Resolve-HarnessTestDatabase([string]$KernelDbUrl) {
  if ($HarnessDatabaseUrl) { return $HarnessDatabaseUrl }
  if ($env:HARNESS_TEST_DATABASE_URL) {
    $raw = $env:HARNESS_TEST_DATABASE_URL
    if ($raw.StartsWith('postgresql://')) {
      return 'postgresql+asyncpg://' + $raw.Substring('postgresql://'.Length)
    }
    return $raw
  }
  if ($KernelDbUrl -and (Test-SafeTestDbUrl $KernelDbUrl)) {
    $parts = $KernelDbUrl -split '\?', 2
    $base = $parts[0]
    $idx = $base.LastIndexOf('/')
    if ($idx -gt 0) {
      $derived = $base.Substring(0, $idx + 1) + 'drawer_hub_harness_test'
      if ($parts.Count -eq 2) { $derived += '?' + $parts[1] }
      return $derived
    }
  }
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
if (-not (Test-Path -LiteralPath $KernelPython)) {
  Write-Host "找不到 Kernel 虚拟环境：$KernelPython；请先创建 kernel/.venv 并安装依赖（pip install -e .[dev]）。" -ForegroundColor Red
  exit 2
}
if (-not (Test-Path -LiteralPath $HarnessPython)) {
  Write-Host "找不到 Harness 虚拟环境：$HarnessPython；请先创建 harness/.venv 并安装依赖（pip install -e .[dev]）。" -ForegroundColor Red
  exit 2
}

$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONIOENCODING = 'utf-8'

Write-Host "== c-p 三层回归验证 ==" -ForegroundColor Cyan
Write-Host "仓库根目录：$Root"
Write-Host "Kernel Python：$KernelPython"
Write-Host "Harness Python：$HarnessPython"

# 1) 目录清理检查
$oldPaths = @('backend', 'frontend', 'biz', 'packages', 'plugins', 'services')
$badDirs = @()
foreach ($p in $oldPaths) {
  if (Test-Path -LiteralPath (Join-Path $Root $p)) { $badDirs += $p }
}
if ($badDirs.Count -eq 0) { Add-Result '目录清理检查' 'PASS' '旧顶层目录不存在' }
else { Add-Result '目录清理检查' 'FAIL' ("仍残留：" + ($badDirs -join ', ')) }

# 2) docker compose 配置校验
$r = Invoke-Logged 'compose-config' $Root { docker compose config -q }
if ($r.Code -eq 0) { Add-Result 'compose 配置校验' 'PASS' }
else { Add-Result 'compose 配置校验' 'FAIL' 'docker compose config -q 失败' }

# 3) Kernel ruff 静态检查（使用 kernel/pyproject.toml 里的 E/F/W 规则）
if (-not (Test-Path -LiteralPath $KernelRuff)) {
  Add-Result 'Kernel ruff 检查' 'FAIL' "找不到 $KernelRuff（请在 kernel/.venv 安装 dev 依赖）"
} else {
  $r = Invoke-Logged 'kernel-ruff' (Join-Path $Root 'kernel') {
    & $KernelRuff check app tests --statistics --no-cache
  }
  if ($r.Code -eq 0) {
    Add-Result 'Kernel ruff 检查' 'PASS' '0 errors'
  } else {
    $summaryLine = (($r.Output -split "`r?`n") | Where-Object { $_ -match '^Found \d+ error' } | Select-Object -Last 1)
    if (-not $summaryLine) { $summaryLine = "exit=$($r.Code)" }
    Add-Result 'Kernel ruff 检查' 'FAIL' $summaryLine
  }
}

# 4) Kernel 边界测试（不需要数据库）
$env:PYTHONPATH = Join-Path $Root 'kernel'
$env:TEMP = $PytestTmp
$env:TMP = $PytestTmp
$env:ENABLED_BIZ = ''
$env:SKIP_STARTUP_BOOTSTRAP = '1'
$r = Invoke-Logged 'kernel-boundary' (Join-Path $Root 'kernel') {
  & $KernelPython -m pytest tests\test_biz_boundary.py -q --tb=short -p no:cacheprovider
}
$sum = Get-PytestSummary $r.Output
if ($r.Code -eq 0 -and $sum.Skipped -eq 0) {
  Add-Result 'Kernel 边界测试' 'PASS' ("{0} passed" -f $sum.Passed)
} else {
  Add-Result 'Kernel 边界测试' 'FAIL' ("exit=$($r.Code) {0}" -f $sum.Raw)
}

# 5) Kernel 全量测试（需要 *_test/-test 专用测试库 + Redis）
$db = Resolve-TestDatabase
$redis = Resolve-TestRedis
if ($SkipKernelFull) {
  Add-Result 'Kernel 全量测试' 'SKIP' '-SkipKernelFull'
} elseif (-not $db) {
  Add-Result 'Kernel 全量测试' 'SKIP' '未提供专用测试库（-DatabaseUrl / CP_TEST_DATABASE_URL / QA 容器）'
} elseif (-not (Test-SafeTestDbUrl $db)) {
  Add-Result 'Kernel 全量测试' 'FAIL' ("拒绝执行：库名 '" + (Get-DbName $db) + "' 必须以 _test 或 -test 结尾")
} elseif (-not $redis) {
  Add-Result 'Kernel 全量测试' 'SKIP' '未提供测试 Redis（-RedisUrl / CP_TEST_REDIS_URL / QA 容器）'
} else {
  $env:DATABASE_URL = $db
  $env:REDIS_URL = $redis
  $r = Invoke-Logged 'kernel-full' (Join-Path $Root 'kernel') {
    & $KernelPython -m pytest tests -q --tb=short -p no:cacheprovider
  }
  $sum = Get-PytestSummary $r.Output
  $detail = "{0} passed / {1} failed / {2} skipped / {3} errors" -f $sum.Passed, $sum.Failed, $sum.Skipped, $sum.Errors
  if ($r.Code -eq 0 -and $sum.Skipped -eq 0) {
    Add-Result 'Kernel 全量测试' 'PASS' $detail
  } elseif ($r.Code -eq 0 -and $sum.Skipped -gt 0) {
    Add-Result 'Kernel 全量测试' 'FAIL' ("存在意外跳过：$detail")
  } else {
    Add-Result 'Kernel 全量测试' 'FAIL' ("exit=$($r.Code) $detail")
  }
}

# 6) Harness 单元测试 + 真实 PostgreSQL 检查点与恢复测试（强制使用 harness\.venv）
$env:PYTHONPATH = Join-Path $Root 'harness'
$prevHarnessDb = $env:HARNESS_DATABASE_URL
$prevHarnessTestDb = $env:HARNESS_TEST_DATABASE_URL
$harnessDb = Resolve-HarnessTestDatabase $db
$harnessPgReady = $false

if ($SkipHarnessPg) {
  Add-Result 'Harness 真 PG 迁移' 'SKIP' '-SkipHarnessPg'
} elseif (-not $harnessDb) {
  Add-Result 'Harness 真 PG 迁移' 'SKIP' '未提供专用测试库（-HarnessDatabaseUrl / HARNESS_DATABASE_URL / -DatabaseUrl）'
} elseif (-not (Test-SafeTestDbUrl $harnessDb)) {
  Add-Result 'Harness 真 PG 迁移' 'FAIL' ("拒绝执行：库名 '" + (Get-DbName $harnessDb) + "' 必须以 _test 或 -test 结尾")
} else {
  $env:HARNESS_DATABASE_URL = $harnessDb
  $env:HARNESS_TEST_DATABASE_URL = ConvertTo-PsycopgDsn $harnessDb
  $r = Invoke-Logged 'harness-alembic' (Join-Path $Root 'harness') {
    & $HarnessPython -m alembic -c alembic.ini upgrade head
  }
  if ($r.Code -eq 0) {
    $harnessPgReady = $true
    Add-Result 'Harness 真 PG 迁移' 'PASS' ("db=" + (Get-DbName $harnessDb))
  } else {
    Add-Result 'Harness 真 PG 迁移' 'FAIL' "alembic upgrade head exit=$($r.Code)"
  }
}

if (-not $harnessPgReady) {
  Remove-Item Env:HARNESS_DATABASE_URL -ErrorAction SilentlyContinue
  Remove-Item Env:HARNESS_TEST_DATABASE_URL -ErrorAction SilentlyContinue
}

$r = Invoke-Logged 'harness' (Join-Path $Root 'harness') {
  # 禁用 pytest cacheprovider：本机 .pytest_cache 路径在部分 Windows 句柄环境下会让 pytest 收尾阶段挂起
  & $HarnessPython -m pytest tests -q --tb=short -p no:cacheprovider
}
$sum = Get-PytestSummary $r.Output
$hDetail = "{0} passed / {1} failed / {2} skipped / {3} errors" -f $sum.Passed, $sum.Failed, $sum.Skipped, $sum.Errors
if ($r.Code -ne 0) {
  Add-Result 'Harness 测试' 'FAIL' ("exit=$($r.Code) $hDetail")
} elseif ($harnessPgReady -and $sum.Skipped -gt 0) {
  Add-Result 'Harness 测试' 'FAIL' ("已提供真 PG 但仍有跳过：$hDetail")
} elseif (-not $harnessPgReady) {
  Add-Result 'Harness 测试（含真 PG 档）' 'SKIP' ("真 PG 未执行，仅单测通过：$hDetail")
} else {
  Add-Result 'Harness 测试（含真 PG 档）' 'PASS' $hDetail
}

if ($null -eq $prevHarnessDb) { Remove-Item Env:HARNESS_DATABASE_URL -ErrorAction SilentlyContinue } else { $env:HARNESS_DATABASE_URL = $prevHarnessDb }
if ($null -eq $prevHarnessTestDb) { Remove-Item Env:HARNESS_TEST_DATABASE_URL -ErrorAction SilentlyContinue } else { $env:HARNESS_TEST_DATABASE_URL = $prevHarnessTestDb }

# 7) 业务服务测试 + 独立前端构建
if ($SkipBusiness) {
  Add-Result '业务服务测试' 'SKIP' '-SkipBusiness'
  Add-Result '业务服务独立前端构建' 'SKIP' '-SkipBusiness'
} else {
  $env:PYTHONPATH = Join-Path $Root 'business-services\massage_store'
  $r = Invoke-Logged 'business-tests' (Join-Path $Root 'business-services\massage_store') {
    & $KernelPython -m pytest tests -q --tb=short -p no:cacheprovider
  }
  $sum = Get-PytestSummary $r.Output
  if ($r.Code -eq 0 -and $sum.Skipped -eq 0) {
    Add-Result '业务服务测试' 'PASS' ("{0} passed" -f $sum.Passed)
  } else {
    Add-Result '业务服务测试' 'FAIL' ("exit=$($r.Code) {0}" -f $sum.Raw)
  }

  # Node/Next 构建必须使用系统原 TEMP，避免被 pytest 临时目录的 Windows 权限/Low 完整性影响。
  $env:TEMP = $OriginalTemp
  $env:TMP = $OriginalTmp

  if ($SkipFrontend) {
    Add-Result '业务服务独立前端构建' 'SKIP' '-SkipFrontend'
  } else {
    $bizWeb = Join-Path $Root 'business-services\massage_store\web'
    if (-not (Test-Path -LiteralPath (Join-Path $bizWeb 'node_modules'))) {
      $inst = Invoke-Logged 'business-web-install' $bizWeb { npm install --no-audit --no-fund }
      if ($inst.Code -ne 0) { Add-Result '业务服务独立前端构建' 'FAIL' 'npm install 失败' }
    }
    if (Test-Path -LiteralPath (Join-Path $bizWeb 'node_modules')) {
      $env:VITE_OUT_DIR = Join-Path $TmpRoot ("biz-web-dist-" + [guid]::NewGuid().ToString('N'))
      $r = Invoke-Logged 'business-web-build' $bizWeb { npm run build }
      Remove-Item Env:VITE_OUT_DIR -ErrorAction SilentlyContinue
      if ($r.Code -eq 0) { Add-Result '业务服务独立前端构建' 'PASS' }
      else { Add-Result '业务服务独立前端构建' 'FAIL' "exit=$($r.Code)" }
    }
  }
}

# 8) web-console 类型检查 + 组件测试 + 生产构建 + 单 Router 校验
$env:TEMP = $OriginalTemp
$env:TMP = $OriginalTmp
if ($SkipFrontend) {
  Add-Result 'web-console 验证' 'SKIP' '-SkipFrontend'
} else {
  $web = Join-Path $Root 'web-console'
  $r = Invoke-Logged 'web-tsc' $web { npx tsc --noEmit }
  if ($r.Code -eq 0) { Add-Result 'web-console tsc' 'PASS' }
  else { Add-Result 'web-console tsc' 'FAIL' "exit=$($r.Code)" }

  $tests = Get-ChildItem -LiteralPath (Join-Path $web 'src\components\__tests__') -Filter '*.test.mjs' -File | Sort-Object Name
  $testFiles = @($tests | ForEach-Object { $_.FullName })
  $r = Invoke-Logged 'web-unit' $web { node --test @testFiles }
  $passLine = (($r.Output -split "`r?`n") | Where-Object { $_ -match '^# pass \d+' -or $_ -match 'pass \d+' } | Select-Object -Last 1)
  $failLine = (($r.Output -split "`r?`n") | Where-Object { $_ -match '^# fail \d+' -or $_ -match 'fail \d+' } | Select-Object -Last 1)
  if ($r.Code -eq 0) {
    Add-Result 'web-console 组件测试' 'PASS' ("{0} files; {1}" -f $testFiles.Count, ($passLine.Trim()))
  } else {
    Add-Result 'web-console 组件测试' 'FAIL' ("exit=$($r.Code) $passLine $failLine")
  }

  $r = Invoke-Logged 'web-build' $web { npm run build }
  if ($r.Code -eq 0) {
    Add-Result 'web-console 构建' 'PASS'
    $vr = Invoke-Logged 'web-verify-build' $web { npm run verify:build }
    if ($vr.Code -eq 0) { Add-Result 'web-console verify:build' 'PASS' '单 Router 运行时校验通过' }
    else { Add-Result 'web-console verify:build' 'FAIL' "exit=$($vr.Code)" }
  } else {
    Add-Result 'web-console 构建' 'FAIL' "exit=$($r.Code)"
    Add-Result 'web-console verify:build' 'SKIP' 'web-console 构建失败，未执行'
  }
}

Write-Host "`n== 汇总 ==" -ForegroundColor Cyan
$Results | Format-Table -AutoSize | Out-Host
$passedCount = @($Results | Where-Object { $_.Status -eq 'PASS' }).Count
$failed = @($Results | Where-Object { $_.Status -eq 'FAIL' })
$skipped = @($Results | Where-Object { $_.Status -eq 'SKIP' })
Write-Host ("PASS={0} FAIL={1} SKIP={2}" -f $passedCount, $failed.Count, $skipped.Count)

if (-not $KeepTemp) {
  Remove-Item -LiteralPath $TmpRoot -Recurse -Force -ErrorAction SilentlyContinue
}

if ($failed.Count -gt 0 -and $skipped.Count -gt 0) {
  Write-Host ("最终状态：FAIL + INCOMPLETE（失败档：{0}；未跑全档：{1}）" -f (($failed | ForEach-Object { $_.Step }) -join '；'), (($skipped | ForEach-Object { $_.Step }) -join '；')) -ForegroundColor Red
  exit 1
}
if ($failed.Count -gt 0) {
  Write-Host ("最终状态：FAIL（失败档：{0}）" -f (($failed | ForEach-Object { $_.Step }) -join '；')) -ForegroundColor Red
  exit 1
}
if ($skipped.Count -gt 0) {
  Write-Host ("最终状态：INCOMPLETE（未跑全档，不得视为通过：{0}）" -f (($skipped | ForEach-Object { $_.Step }) -join '；')) -ForegroundColor Magenta
  exit 2
}
Write-Host '最终状态：PASS（全档通过，无跳过）' -ForegroundColor Green
exit 0
