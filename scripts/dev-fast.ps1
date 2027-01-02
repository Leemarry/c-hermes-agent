<#
.SYNOPSIS
  c-p 四档分级快速验证与按需容器部署脚本（0 档快发 / 1 档单功能锁 / 2 档公共波及面；3 档全量请用 scripts/verify-all.ps1）。

.DESCRIPTION
  面向日常高频开发迭代（20-90 秒内完成），避免改小功能时耗 12 分钟跑全量回归：
    - 0 档 (-DeployOnly)：仅跑改动层静态检查（ruff / tsc）+ 重编改动的 Docker 服务容器。
    - 1 档 (-Feature F11 / 或自动仅命中单功能)：静态检查 + 5 秒防丢失与边界门禁 + 仅跑该功能在 config/feature-catalog.json 绑定的测试锁。
    - 2 档 (-Changed 命中公共地基如 auth/deps/models/platform-defaults/api.ts)：1 档 + 自动拉出受波及功能测试锁 + 按需前端构建。
    - 加 -Deploy：测试绿后只重编受影响的 Docker 服务（api/worker/harness/web/hermes-agent/massage-store），绝不无脑全栈重编。

.EXAMPLE
  .\scripts\dev-fast.ps1 -DeployOnly
  .\scripts\dev-fast.ps1 -Feature F11 -Deploy
  .\scripts\dev-fast.ps1 -Changed -Deploy
  .\scripts\dev-fast.ps1 -Changed -DryRun
#>
[CmdletBinding()]
param(
  [string[]]$Feature = @(),
  [switch]$Changed,
  [switch]$DeployOnly,
  [switch]$Deploy,
  [switch]$DryRun,
  [string]$DatabaseUrl = $env:CP_TEST_DATABASE_URL,
  [string]$RedisUrl = $env:CP_TEST_REDIS_URL
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$TmpRoot = Join-Path $Root '.tmp\dev-fast'
$PytestTmp = Join-Path $TmpRoot 'pytest'
$OriginalTemp = $env:TEMP
$OriginalTmp = $env:TMP
$KernelPython = Join-Path $Root 'kernel\.venv\Scripts\python.exe'
$KernelRuff = Join-Path $Root 'kernel\.venv\Scripts\ruff.exe'
$HarnessPython = Join-Path $Root 'harness\.venv\Scripts\python.exe'
$CatalogPath = Join-Path $Root 'config\feature-catalog.json'

if (-not $DeployOnly -and $Feature.Count -eq 0 -and -not $Changed) {
  $Changed = $true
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

function Resolve-TestDatabase {
  if ($DatabaseUrl) { return $DatabaseUrl }
  try {
    $inspect = docker inspect cplead1218-db-1 --format '{{json .Config.Env}}' 2>$null
    if ($LASTEXITCODE -eq 0 -and $inspect) {
      $vars = $inspect | ConvertFrom-Json
      $pw = ($vars | Where-Object { $_ -like 'POSTGRES_PASSWORD=*' } | Select-Object -First 1)
      if ($pw) {
        $pw = $pw.Substring('POSTGRES_PASSWORD='.Length)
        return "postgresql+asyncpg://drawer_hub:$pw@127.0.0.1:15433/cp_regression_test"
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

function Get-ChangedFiles {
  Push-Location -LiteralPath $Root
  $prevEap = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  try {
    $tracked = @(git -c core.safecrlf=false diff --name-only HEAD 2>$null | Where-Object { $_ -is [string] })
    $staged = @(git -c core.safecrlf=false diff --cached --name-only 2>$null | Where-Object { $_ -is [string] })
    $untracked = @(git -c core.safecrlf=false ls-files --others --exclude-standard 2>$null | Where-Object { $_ -is [string] })
    $all = @($tracked + $staged + $untracked) | Where-Object { $_ -and $_.Trim() } | ForEach-Object { ($_ -replace '\\', '/').Trim() } | Sort-Object -Unique
    return @($all)
  } finally {
    $ErrorActionPreference = $prevEap
    Pop-Location
  }
}

function Invoke-Step([string]$Label, [string]$WorkDir, [scriptblock]$Action) {
  Write-Host ("`n==> {0}" -f $Label) -ForegroundColor Cyan
  if ($DryRun) {
    Write-Host "    [DRY-RUN] skipped execution" -ForegroundColor DarkGray
    return
  }
  Push-Location -LiteralPath $WorkDir
  $prevEap = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  try {
    & $Action
    $code = $LASTEXITCODE
    if ($code -ne 0) {
      throw "步骤失败：$Label (exit=$code)"
    }
  } finally {
    $ErrorActionPreference = $prevEap
    Pop-Location
  }
}

$catalog = Get-Content -LiteralPath $CatalogPath -Raw -Encoding UTF8 | ConvertFrom-Json
$changedFiles = Get-ChangedFiles

# 识别改动涉及的服务层
$touchKernel = $false; $touchHarness = $false; $touchWeb = $false; $touchHermes = $false; $touchBiz = $false; $touchConfig = $false; $touchShared = $false
foreach ($f in $changedFiles) {
  if ($f -like 'kernel/*') { $touchKernel = $true }
  elseif ($f -like 'harness/*') { $touchHarness = $true }
  elseif ($f -like 'web-console/*') { $touchWeb = $true }
  elseif ($f -like 'integrations/hermes-drawer-hub/*') { $touchHermes = $true }
  elseif ($f -like 'business-services/massage_store/*') { $touchBiz = $true }
  elseif ($f -like 'config/*') { $touchConfig = $true }
  elseif ($f -like 'shared-libs/*') { $touchShared = $true }
}

# 判定是否触及公共地基（自动升级 2 档）
$sharedCorePatterns = @(
  '^kernel/app/core/',
  '^kernel/app/api/deps\.py$',
  '^kernel/app/models/',
  '^kernel/alembic/',
  '^config/platform-defaults\.json$',
  '^shared-libs/',
  '^web-console/src/lib/api\.ts$',
  '^web-console/src/app/page\.tsx$'
)
$isSharedCoreTouched = $false
foreach ($f in $changedFiles) {
  foreach ($pat in $sharedCorePatterns) {
    if ($f -match $pat) { $isSharedCoreTouched = $true; break }
  }
}

# 匹配受影响功能集合
$selectedFeatureIds = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)
foreach ($fid in $Feature) {
  foreach ($part in ($fid -split ',')) {
    $clean = $part.Trim().ToUpperInvariant()
    if ($clean) { [void]$selectedFeatureIds.Add($clean) }
  }
}

if ($Changed -and $selectedFeatureIds.Count -eq 0) {
  foreach ($feat in $catalog.features) {
    $hit = $false
    foreach ($f in $changedFiles) {
      foreach ($ff in $feat.anchors.frontend_files) {
        if ($f -eq $ff) { $hit = $true; break }
      }
      if ($hit) { break }
      foreach ($tl in $feat.anchors.test_locks) {
        if ($f -eq $tl) { $hit = $true; break }
      }
      if ($hit) { break }
      if ($f -like 'kernel/app/api/routes/*' -or $f -like 'kernel/app/services/*') {
        $stem = [System.IO.Path]::GetFileNameWithoutExtension($f).ToLowerInvariant() -replace '(_service|_routes|s)$', ''
        if ($stem.Length -ge 4) {
          foreach ($rt in $feat.anchors.backend_routes) {
            if ($rt.ToLowerInvariant().Contains($stem)) { $hit = $true; break }
          }
        }
      }
      if ($hit) { break }
    }
    if ($hit) { [void]$selectedFeatureIds.Add($feat.id) }
  }
  if ($touchConfig) { [void]$selectedFeatureIds.Add('F25') }
  if ($touchShared) { [void]$selectedFeatureIds.Add('F18') }
}

# 收集对应锁测试
$kernelTests = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)
$harnessTests = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)
$webTests = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)
$bizTests = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)

foreach ($feat in $catalog.features) {
  if ($selectedFeatureIds.Contains($feat.id)) {
    foreach ($tl in $feat.anchors.test_locks) {
      if ($tl -like 'kernel/tests/*') { [void]$kernelTests.Add($tl.Substring('kernel/'.Length)) }
      elseif ($tl -like 'harness/tests/*') { [void]$harnessTests.Add($tl.Substring('harness/'.Length)) }
      elseif ($tl -like 'web-console/*') { [void]$webTests.Add($tl.Substring('web-console/'.Length)) }
      elseif ($tl -like 'business-services/massage_store/*') { [void]$bizTests.Add($tl.Substring('business-services/massage_store/'.Length)) }
    }
  }
}

# 直接改动到的测试文件也一并纳入
foreach ($f in $changedFiles) {
  if ($f -like 'kernel/tests/test_*.py') { [void]$kernelTests.Add($f.Substring('kernel/'.Length)) }
  elseif ($f -like 'harness/tests/test_*.py') { [void]$harnessTests.Add($f.Substring('harness/'.Length)) }
  elseif ($f -like 'web-console/src/components/__tests__/*.test.mjs') { [void]$webTests.Add($f.Substring('web-console/'.Length)) }
  elseif ($f -like 'business-services/massage_store/tests/test_*.py') { [void]$bizTests.Add($f.Substring('business-services/massage_store/'.Length)) }
}

$tier = if ($DeployOnly) { '0 档（快速打包部署）' } elseif ($isSharedCoreTouched) { '2 档（公共地基波及面快检）' } else { '1 档（单功能精准快检）' }
$deployServices = [System.Collections.Generic.List[string]]::new()
if ($touchKernel -or $touchConfig -or $touchShared) { $deployServices.Add('api'); $deployServices.Add('worker') }
if ($touchHarness -or $touchConfig -or $touchShared) { $deployServices.Add('harness') }
if ($touchWeb) { $deployServices.Add('web') }
if ($touchHermes -or $touchConfig) { $deployServices.Add('hermes-agent') }
if ($touchBiz) { $deployServices.Add('massage-store') }
$uniqueDeploy = @($deployServices | Select-Object -Unique)

Write-Host "== c-p 分级快检与按需部署 ==" -ForegroundColor Green
Write-Host ("档位：{0}" -f $tier)
Write-Host ("命中功能：{0}" -f $(if ($selectedFeatureIds.Count -gt 0) { ($selectedFeatureIds | Sort-Object) -join ', ' } else { '（仅基础静态+防丢门禁）' }))
Write-Host ("改动文件数：{0}；按需部署容器：{1}" -f $changedFiles.Count, $(if ($uniqueDeploy.Count -gt 0) { $uniqueDeploy -join ', ' } else { '无' }))

$sw = [System.Diagnostics.Stopwatch]::StartNew()
New-Item -ItemType Directory -Force -Path $TmpRoot, $PytestTmp | Out-Null
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONIOENCODING = 'utf-8'

try {
  # 1) 静态检查（3 秒级）
  if ($touchKernel -or $touchShared -or $selectedFeatureIds.Count -gt 0 -or (-not $DeployOnly -and -not $touchWeb -and -not $touchHarness)) {
    Invoke-Step 'Kernel ruff 静态检查' (Join-Path $Root 'kernel') {
      & $KernelRuff check app tests --no-cache
    }
  }
  if ($touchWeb -or $webTests.Count -gt 0) {
    $env:TEMP = $OriginalTemp; $env:TMP = $OriginalTmp
    Invoke-Step 'web-console TypeScript 检查 (tsc)' (Join-Path $Root 'web-console') {
      npx tsc --noEmit
    }
  }

  # 2) 非 0 档：必跑 5 秒防丢功能 + 三层边界安检门
  if (-not $DeployOnly) {
    $env:PYTHONPATH = Join-Path $Root 'kernel'
    $env:TEMP = $PytestTmp; $env:TMP = $PytestTmp
    $env:ENABLED_BIZ = ''
    $env:SKIP_STARTUP_BOOTSTRAP = '1'
    $db = Resolve-TestDatabase
    $redis = Resolve-TestRedis
    if ($db -and (Test-SafeTestDbUrl $db)) { $env:DATABASE_URL = $db }
    if ($redis) { $env:REDIS_URL = $redis }

    Invoke-Step '5 秒红线快检（三层边界 + 25 功能防丢失台账）' (Join-Path $Root 'kernel') {
      & $KernelPython -m pytest tests\test_biz_boundary.py tests\test_feature_catalog_integrity.py -q --tb=short -p no:cacheprovider
    }

    # 3) 按影响面跑对应功能测试锁
    $filteredKernel = [string[]]@($kernelTests | Where-Object { $_ -ne 'tests/test_biz_boundary.py' -and $_ -ne 'tests/test_feature_catalog_integrity.py' } | Sort-Object)
    if ($filteredKernel.Count -gt 0) {
      if (-not $db -or -not (Test-SafeTestDbUrl $db) -or -not $redis) {
        Write-Host "[WARN] 未检测到专用 *_test 库或 Redis，跳过需库的 Kernel 定向测试：$($filteredKernel -join ', ')" -ForegroundColor Yellow
      } else {
        $kArgs = @('-m', 'pytest') + $filteredKernel + @('-q', '--tb=short', '-p', 'no:cacheprovider')
        Invoke-Step ("Kernel 定向功能锁 (" + $filteredKernel.Count + " 文件)") (Join-Path $Root 'kernel') {
          & $KernelPython @kArgs
        }
      }
    }

    if ($harnessTests.Count -gt 0 -or $touchHarness) {
      $env:PYTHONPATH = Join-Path $Root 'harness'
      $hTargets = if ($harnessTests.Count -gt 0) { [string[]]@($harnessTests | Sort-Object) } else { [string[]]@('tests') }
      $hArgs = @('-m', 'pytest') + $hTargets + @('-q', '--tb=short', '-p', 'no:cacheprovider')
      Invoke-Step ("Harness 定向测试 (" + ($hTargets -join ', ') + ")") (Join-Path $Root 'harness') {
        & $HarnessPython @hArgs
      }
    }

    if ($bizTests.Count -gt 0 -or $touchBiz) {
      $env:PYTHONPATH = Join-Path $Root 'business-services\massage_store'
      $bTargets = if ($bizTests.Count -gt 0) { [string[]]@($bizTests | Sort-Object) } else { [string[]]@('tests') }
      $bArgs = @('-m', 'pytest') + $bTargets + @('-q', '--tb=short', '-p', 'no:cacheprovider')
      Invoke-Step '业务服务定向测试' (Join-Path $Root 'business-services\massage_store') {
        & $KernelPython @bArgs
      }
    }

    $env:TEMP = $OriginalTemp; $env:TMP = $OriginalTmp
    if ($webTests.Count -gt 0) {
      $wTargets = [string[]]@($webTests | Sort-Object)
      $wArgs = @('--test') + $wTargets
      Invoke-Step ("web-console 定向单测 (" + $wTargets.Count + " 文件)") (Join-Path $Root 'web-console') {
        & node @wArgs
      }
    }

    if ($isSharedCoreTouched -and $touchWeb) {
      Invoke-Step '2 档前端生产构建验证' (Join-Path $Root 'web-console') {
        npm run build
      }
    }
  }

  # 4) 按需增量部署改动的容器
  if ($Deploy -or $DeployOnly) {
    $env:TEMP = $OriginalTemp; $env:TMP = $OriginalTmp
    if ($uniqueDeploy.Count -eq 0) {
      Write-Host "`n==> 无需重编容器（未检测到服务代码改动）" -ForegroundColor DarkGray
    } else {
      $composeArgs = @('compose')
      if ($uniqueDeploy -contains 'hermes-agent') { $composeArgs += @('--profile', 'hermes-agent') }
      $composeArgs += @('up', '-d', '--build')
      $composeArgs += $uniqueDeploy
      Invoke-Step ("增量重编并重启容器：" + ($uniqueDeploy -join ', ')) $Root {
        & docker @composeArgs
      }
    }
  }

  $sw.Stop()
  Write-Host ("`n[PASS] {0} 完成，耗时 {1:N1} 秒。" -f $tier, $sw.Elapsed.TotalSeconds) -ForegroundColor Green
  exit 0
} finally {
  $env:TEMP = $OriginalTemp; $env:TMP = $OriginalTmp
  Remove-Item -LiteralPath $TmpRoot -Recurse -Force -ErrorAction SilentlyContinue
}
