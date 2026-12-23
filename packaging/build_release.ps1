param(
    [string]$Version = "1.1.0",
    [switch]$SkipRelease
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
# 한글 테스트 출력이 콘솔 코드 페이지와 상관없이 깨지지 않게 한다.
$env:PYTHONUTF8 = "1"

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
달력 메모 (CalendarMemo) v$Version — 기능 수정·경량화 및 Windows 설치 프로그램 (Windows 10/11용)

## 다운로드
- **CalendarMemo_Setup.exe** ($setupMB MB) — 권장: 설치 프로그램. 설치 경로 선택, 바탕화면·시작 메뉴 바로가기, Windows 시작 시 자동 실행 옵션, 설정 앱 제거 등록을 지원합니다.
- **CalendarMemo.exe** ($portableMB MB) — 설치 없이 단독 실행하는 포터블 버전
- 일정 데이터는 기존과 같이 %APPDATA%\CalendarMemo 에 저장되며, 설치·업데이트·제거 때 지워지지 않습니다.

## v$Version 변경 사항
- **반복 일정 삭제 옵션**: 반복 일정을 삭제할 때 '이 일정만 삭제' / '이 일정 이후 모두 삭제' / '관련된 일정 모두 삭제' 중에서 고를 수 있습니다.
- **분류·장소 입력칸 제거**: 일정 창과 목록·상세·공유 표시에서 분류와 장소를 걷어냈습니다. 기존 DB·백업과는 그대로 호환됩니다.
- **시간 직접 입력 + 종료 시간 자동 맞춤**: 시간 칸에 09:30, 1430, 14:30 처럼 직접 타이핑할 수 있고, 시작 시간을 정하거나 바꾸면 끝나는 시간이 시작 시간과 같게 자동으로 맞춰집니다 (끝나는 시간만 따로 바꾸면 그 값 유지).
- **제목 입력칸 제거·입력 순서 정리**: 일정 창은 메모 → 시간 → 색상 → 반복·알람 → 첨부파일 순서이고, 창을 열면 바로 메모에 입력할 수 있습니다. 메모 첫 줄(앞부분)이 달력·알람·공유의 제목으로 쓰입니다.
- **경량화·설치 프로그램**: PyInstaller --onedir 본체 + Inno Setup(LZMA2/max) 네이티브 설치 프로그램으로 바꿔 매 실행마다 압축 해제를 기다리던 지연을 없애고 설치 파일 크기를 크게 줄였습니다. 미사용 PyQt6 모듈(QtQuick/Qml/Multimedia/WebEngine/OpenGL/Svg/Sql 등)·Qt DLL·플러그인·번역·불필요 표준 라이브러리를 제외했습니다.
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
