param(
    [string]$Version = "",
    [switch]$SkipRelease
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
# 한글 테스트 출력이 콘솔 코드 페이지와 상관없이 깨지지 않게 한다.
$env:PYTHONUTF8 = "1"

# 버전의 기준은 저장소 루트의 VERSION 파일이다. (기존 워크플로는 실행 인자로
# 기본값을 넘기므로, VERSION 파일이 있으면 그 값을 우선한다.)
$versionFile = Join-Path $Root "VERSION"
if (Test-Path $versionFile) {
    $fileVersion = (Get-Content $versionFile -Raw -Encoding UTF8).Trim().TrimStart("v")
    if ($fileVersion -match '^\d+\.\d+\.\d+$') {
        if ($Version -and $Version -ne $fileVersion) {
            Write-Host "Using VERSION file $fileVersion (parameter was $Version)"
        }
        $Version = $fileVersion
    }
}
if (-not $Version) { $Version = "1.2.0" }

function Run-Native([string]$Label, [scriptblock]$Block) {
    Write-Host "::group::$Label"
    & $Block
    $code = $LASTEXITCODE
    Write-Host "::endgroup::"
    if ($code -ne 0) { throw "$Label failed with exit code $code" }
}

# ---------------------------------------------------------------------------
# 1) Python dependencies
# ---------------------------------------------------------------------------
Run-Native "Install dependencies" {
    python -m pip install --upgrade pip
    if ($LASTEXITCODE -ne 0) { return }
    python -m pip install -r requirements.txt pyinstaller
}
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }

# ---------------------------------------------------------------------------
# 2) Run the full test suite (unit + UI smoke, headless)
# ---------------------------------------------------------------------------
Write-Host "::group::Run tests"
$env:QT_QPA_PLATFORM = "offscreen"
$testFiles = @(
    "test_db.py", "test_smart.py", "test_backup.py",
    "test_share_weather.py", "test_ime.py", "test_init_order.py",
    "test_ui_smoke.py"
)
try {
    foreach ($f in $testFiles) {
        Write-Host "--- $f"
        python $f
        if ($LASTEXITCODE -ne 0) { throw "Test failed: $f (exit $LASTEXITCODE)" }
    }
} finally {
    Remove-Item Env:QT_QPA_PLATFORM -ErrorAction SilentlyContinue
}
Write-Host "All tests passed."
Write-Host "::endgroup::"

# ---------------------------------------------------------------------------
# 3) Build the app as onedir (installer payload: instant start, no _MEI extraction)
# ---------------------------------------------------------------------------
Run-Native "Build CalendarMemo (onedir, optimized)" {
    python -m PyInstaller --noconfirm --clean --distpath dist --workpath build/onedir packaging\CalendarMemo.spec
}

# ---------------------------------------------------------------------------
# 4) Build the portable onefile EXE
# ---------------------------------------------------------------------------
Write-Host "::group::Build CalendarMemo.exe (onefile portable, optimized)"
$env:CM_ONEFILE = "1"
try {
    python -m PyInstaller --noconfirm --clean --distpath dist_portable --workpath build/onefile packaging\CalendarMemo.spec
    $oneCode = $LASTEXITCODE
} finally {
    Remove-Item Env:CM_ONEFILE -ErrorAction SilentlyContinue
}
Write-Host "::endgroup::"
if ($oneCode -ne 0) { throw "onefile build failed with exit code $oneCode" }

$onedirDir = Join-Path $Root "dist\CalendarMemo"
$onedirExe = Join-Path $onedirDir "CalendarMemo.exe"
$portableExe = Join-Path $Root "dist_portable\CalendarMemo.exe"
if (-not (Test-Path $onedirExe)) { throw "Missing $onedirExe" }
if (-not (Test-Path $portableExe)) { throw "Missing $portableExe" }
$distDirSize = (Get-ChildItem $onedirDir -Recurse -File | Measure-Object Length -Sum).Sum
Write-Host ("onedir payload: {0:N0} bytes ({1:N2} MB)" -f $distDirSize, ($distDirSize / 1MB))
Write-Host ("portable exe:   {0:N0} bytes ({1:N2} MB)" -f (Get-Item $portableExe).Length, ((Get-Item $portableExe).Length / 1MB))

function Show-CrashDiagnostics {
    Start-Sleep -Milliseconds 1500
    try {
        $events = Get-WinEvent -FilterHashtable @{LogName = 'Application'} -MaxEvents 60 -ErrorAction Stop |
            Where-Object { $_.Message -match 'CalendarMemo' }
        if ($events) {
            $events | Select-Object -First 4 | ForEach-Object {
                Write-Host ("EVENTLOG[{0}] {1} id={2}: {3}" -f $_.TimeCreated, $_.ProviderName, $_.Id, ($_.Message -replace "`r?`n", " | "))
            }
        } else {
            Write-Host "No matching Application event log entries"
        }
    } catch {
        Write-Host "eventlog query failed: $_"
    }
}

function Invoke-SelfTestWithTimeout([string]$ExePath, [string]$OutFile, [int]$TimeoutSec = 90) {
    $lastError = ""
    foreach ($attempt in 1..6) {
        $platform = if ($attempt % 2) { "offscreen" } else { "minimal" }
        if (Test-Path $OutFile) { Remove-Item $OutFile -Force }
        $env:QT_QPA_PLATFORM = $platform
        try {
            $p = Start-Process -FilePath $ExePath -ArgumentList @("--self-test", "--self-test-out=$OutFile") -PassThru -NoNewWindow
            if (-not $p.WaitForExit($TimeoutSec * 1000)) {
                try { $p.Kill() } catch { }
                Show-CrashDiagnostics
                throw "self-test timed out after $TimeoutSec s on ${platform} (attempt $attempt): $ExePath"
            }
            $code = $p.ExitCode
        } finally {
            Remove-Item Env:QT_QPA_PLATFORM -ErrorAction SilentlyContinue
        }
        $detail = ""
        if (Test-Path $OutFile) { $detail = (Get-Content $OutFile -Raw -Encoding UTF8) }
        if ($code -ne 0) {
            $lastError = "self-test exit code ${code} on ${platform} (attempt $attempt): $ExePath :: $detail"
            Write-Host $lastError
            continue
        }
        if (-not (Test-Path $OutFile)) {
            $lastError = "self-test result file missing on ${platform} (attempt $attempt): $OutFile"
            continue
        }
        $r = Get-Content $OutFile -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($r.ok -ne $true) {
            $lastError = "self-test failed on ${platform} (attempt $attempt): $($r.error) :: $detail"
            continue
        }
        Write-Host ("Self-test OK ({0}, platform={1}, attempt={2}): {3}" -f (Split-Path -Leaf $ExePath), $platform, $attempt, ($r.checks -join ", "))
        return
    }
    throw $lastError
}

Write-Host "::group::Self-test built binaries"
Invoke-SelfTestWithTimeout $onedirExe (Join-Path $env:RUNNER_TEMP "cm_selftest_build_onedir.json")
Invoke-SelfTestWithTimeout $portableExe (Join-Path $env:RUNNER_TEMP "cm_selftest_build_portable.json")
Write-Host "::endgroup::"

# ---------------------------------------------------------------------------
# 5) Locate Inno Setup (preinstalled on windows-latest; choco fallback)
# ---------------------------------------------------------------------------
$iscc = $null
$candidates = @()
if (${env:ProgramFiles(x86)}) {
    $candidates += (Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe")
    $candidates += (Join-Path ${env:ProgramFiles(x86)} "Inno Setup 7\ISCC.exe")
}
if ($env:ProgramFiles) {
    $candidates += (Join-Path $env:ProgramFiles "Inno Setup 6\ISCC.exe")
    $candidates += (Join-Path $env:ProgramFiles "Inno Setup 7\ISCC.exe")
}
foreach ($c in $candidates) {
    if (Test-Path $c) { $iscc = $c; break }
}
if (-not $iscc) {
    Write-Host "Inno Setup not found; installing via choco..."
    choco install innosetup -y --no-progress
    foreach ($c in $candidates) {
        if (Test-Path $c) { $iscc = $c; break }
    }
}
if (-not $iscc) { throw "ISCC.exe not found" }
Write-Host "Using ISCC: $iscc"

# ---------------------------------------------------------------------------
# 6) Compile the Inno Setup installer
# ---------------------------------------------------------------------------
$releaseDir = Join-Path $Root "release"
New-Item -ItemType Directory -Force -Path $releaseDir | Out-Null
$setupExe = Join-Path $releaseDir "CalendarMemo_Setup.exe"
if (Test-Path $setupExe) { Remove-Item $setupExe -Force }
Run-Native "Compile Inno Setup installer" {
    & $iscc "/DMyAppVersion=$Version" (Join-Path $Root "installer\CalendarMemo.iss")
}
if (-not (Test-Path $setupExe)) { throw "Missing $setupExe" }

# ---------------------------------------------------------------------------
# 7) Stage the portable EXE next to the installer
# ---------------------------------------------------------------------------
$portableOut = Join-Path $releaseDir "CalendarMemo.exe"
Copy-Item $portableExe $portableOut -Force

# ---------------------------------------------------------------------------
# 8) End-to-end verification (silent install, shortcuts, self-test, uninstall)
# ---------------------------------------------------------------------------
Write-Host "::group::Verify installer (silent install, self-tests, uninstall)"
& (Join-Path $PSScriptRoot "verify_release.ps1") -SetupExe $setupExe -Version $Version
if ($LASTEXITCODE -ne 0) { throw "verify_release.ps1 failed with exit code $LASTEXITCODE" }
Write-Host "::endgroup::"

# ---------------------------------------------------------------------------
# 9) Release file sizes
# ---------------------------------------------------------------------------
$setupSize = (Get-Item $setupExe).Length
$portableSize = (Get-Item $portableOut).Length
Write-Host "== Release files =="
Get-ChildItem $releaseDir -File | ForEach-Object {
    Write-Host ("{0}`t{1:N0} bytes ({2:N2} MB)" -f $_.Name, $_.Length, ($_.Length / 1MB))
}

if ($SkipRelease) {
    Write-Host "SkipRelease specified; done."
    exit 0
}

# ---------------------------------------------------------------------------
# 10) GitHub Release
# ---------------------------------------------------------------------------
$tag = "v$Version"
$repo = $env:GITHUB_REPOSITORY
if (-not $repo) { throw "GITHUB_REPOSITORY is not set" }
$notesFile = Join-Path $env:RUNNER_TEMP "cm_release_notes.md"
$setupMB = "{0:N1}" -f ($setupSize / 1MB)
$portableMB = "{0:N1}" -f ($portableSize / 1MB)
$notes = @"
달력 메모 (CalendarMemo) v$Version — 반복 선택·시간 표시 형식·분류와 분류/기간별 공유 (Windows 10/11용)

## 다운로드
- **CalendarMemo_Setup.exe** ($setupMB MB) — 권장: 설치 프로그램. 설치 경로 선택, 바탕화면·시작 메뉴 바로가기, Windows 시작 시 자동 실행 옵션, 설정 앱 제거 등록을 지원합니다.
- **CalendarMemo.exe** ($portableMB MB) — 설치 없이 단독 실행하는 포터블 버전
- 일정 데이터는 기존과 같이 %APPDATA%\CalendarMemo 에 저장되며, 설치·업데이트·제거 때 지워지지 않습니다.

## v$Version 변경 사항
- **반복: '반복 없음' / '반복' 체크란**: 새 일정의 기본은 '반복 없음'이고, '반복'을 체크해 저장하면 그 선택과 마지막 반복 설정(매일·매주 등)이 저장되어 다음 새 일정에서도 유지됩니다.
- **시간 칸 클릭 시 전체 선택**: 시작/종료 시간 칸을 클릭하면 내용 전체가 선택되어 바로 덮어쓸 수 있습니다.
- **24시간제 / 12시간제 선택과 저장**: 시간 옆에서 고르며 기본은 24시간제입니다. 12시간제로 바꾸면 시간 입력·달력·일정 카드·상세·알림·공유까지 '오전/오후 2:30' 형식으로 표시되고, 선택은 저장되어 유지됩니다. '오전 9:30', '오후 2:00' 같은 직접 입력도 알아듣습니다.
- **분류(카테고리) 복원·확장**: 업무·회의·의회일정·개인·기념일·기타 기본 분류를 체크박스로 고르고(하나 선택), 분류를 고르면 그 분류의 색이 일정 색으로 연동됩니다. 분류는 추가·이름 변경·색 변경·삭제할 수 있고(일정 창의 '분류 편집' 또는 설정 → 분류·색상), 바꾼 내용은 저장되어 유지됩니다. 기존 일정 데이터·백업과 그대로 호환됩니다.
- **분류별·기간별 공유**: 옵션 → '여러 일정 한 번에 공유'에서 기간(오늘 / 이번 주 / 이번 달 / 직접 기간)과 분류(전체 선택/해제)를 골라 한 파일로 보낼 수 있습니다. 반복 일정은 이 기간에 해당하는 회차만 펼쳐서(또는 반복 규칙 그대로) 공유합니다.
- **공유 표시**: 공유 텍스트·HTML·ICS에 분류가 표시되고 ICS에는 CATEGORIES로 내보내집니다.
"@
Set-Content -Path $notesFile -Value $notes -Encoding UTF8

gh release view $tag --repo $repo *> $null
if ($LASTEXITCODE -eq 0) {
    Write-Host "Release $tag exists; uploading assets with --clobber"
    gh release upload $tag $setupExe $portableOut --repo $repo --clobber
    if ($LASTEXITCODE -ne 0) { throw "gh release upload failed" }
} else {
    gh release create $tag $setupExe $portableOut --repo $repo --target $env:GITHUB_SHA --title "CalendarMemo v$Version" --notes-file $notesFile
    if ($LASTEXITCODE -ne 0) { throw "gh release create failed" }
}

# 기존 'latest' 태그 다운로드 주소도 계속 동작하도록 두 파일을 함께 올린다.
gh release view latest --repo $repo *> $null
if ($LASTEXITCODE -eq 0) {
    gh release upload latest $setupExe $portableOut --repo $repo --clobber
    if ($LASTEXITCODE -ne 0) { throw "gh release upload latest failed" }
} else {
    gh release create latest $setupExe $portableOut --repo $repo --target $env:GITHUB_SHA --title "CalendarMemo 최신 빌드" --notes-file $notesFile
    if ($LASTEXITCODE -ne 0) { throw "gh release create latest failed" }
}
gh release view $tag --repo $repo
