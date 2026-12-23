param(
    [Parameter(Mandatory = $true)][string]$SetupExe,
    [string]$Version = "1.1.0"
)

$ErrorActionPreference = "Stop"

function Assert-True($condition, [string]$message) {
    if (-not $condition) { throw "VERIFY FAILED: $message" }
}

function Invoke-SilentInstall([string]$exe, [string]$dir) {
    $argList = @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-", "/DIR=`"$dir`"")
    $p = Start-Process -FilePath $exe -ArgumentList $argList -PassThru
    if (-not $p.WaitForExit(240000)) {
        try { $p.Kill() } catch { }
        throw "installer timed out after 240 s: $exe"
    }
    return $p.ExitCode
}

function Invoke-SilentUninstall([string]$dir) {
    $uninst = Join-Path $dir "unins000.exe"
    if (Test-Path $uninst) {
        $p = Start-Process -FilePath $uninst -ArgumentList @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART") -PassThru
        if (-not $p.WaitForExit(120000)) {
            try { $p.Kill() } catch { }
            throw "uninstaller timed out after 120 s: $uninst"
        }
        Assert-True ($p.ExitCode -eq 0) "uninstaller exit code $($p.ExitCode)"
        for ($i = 0; $i -lt 30 -and (Test-Path $dir); $i++) { Start-Sleep -Milliseconds 500 }
    }
}

function Get-RunValue() {
    try {
        return (Get-ItemProperty -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run" -Name "CalendarMemo" -ErrorAction Stop).CalendarMemo
    } catch {
        return $null
    }
}

function Get-UninstallEntry() {
    $entries = Get-ChildItem "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall" -ErrorAction SilentlyContinue |
        ForEach-Object { Get-ItemProperty $_.PSPath -ErrorAction SilentlyContinue } |
        Where-Object { $_.DisplayName -like "*CalendarMemo*" }
    return $entries
}

function Show-CrashDiagnostics {
    Start-Sleep -Milliseconds 1500
    try {
        $events = Get-WinEvent -FilterHashtable @{LogName = 'Application'} -MaxEvents 60 -ErrorAction Stop |
            Where-Object { $_.Message -match 'CalendarMemo' }
        if ($events) {
            $events | Select-Object -First 3 | ForEach-Object {
                Write-Host ("EVENTLOG[{0}] {1} id={2}: {3}" -f $_.TimeCreated, $_.ProviderName, $_.Id, ($_.Message -replace "`r?`n", " | "))
            }
        }
    } catch { }
}

function Invoke-SelfTest([string]$exePath, [string]$outFile) {
    $lastError = ""
    foreach ($attempt in 1..6) {
        $platform = if ($attempt % 2) { "offscreen" } else { "minimal" }
        if (Test-Path $outFile) { Remove-Item $outFile -Force }
        $env:QT_QPA_PLATFORM = $platform
        try {
            $p = Start-Process -FilePath $exePath -ArgumentList @("--self-test", "--self-test-out=$outFile") -PassThru -NoNewWindow
            if (-not $p.WaitForExit(90000)) {
                try { $p.Kill() } catch { }
                Show-CrashDiagnostics
                Assert-True $false "self-test timed out after 90 s on $platform (attempt $attempt): $exePath"
            }
            $code = $p.ExitCode
        } finally {
            Remove-Item Env:QT_QPA_PLATFORM -ErrorAction SilentlyContinue
        }
        $detail = ""
        if (Test-Path $outFile) { $detail = (Get-Content $outFile -Raw -Encoding UTF8) }
        if ($code -ne 0) {
            $lastError = "self-test exit code $code on $platform (attempt $attempt) for $exePath :: $detail"
            Write-Host $lastError
            continue
        }
        if (-not (Test-Path $outFile)) {
            $lastError = "self-test result file missing on $platform (attempt $attempt): $outFile"
            continue
        }
        $result = Get-Content $outFile -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($result.ok -ne $true) {
            $lastError = "self-test not ok on $platform (attempt $attempt): $($result.error) :: $detail"
            continue
        }
        Write-Host ("Self-test OK ({0}, platform={1}, attempt={2}): {3}" -f (Split-Path -Leaf $exePath), $platform, $attempt, ($result.checks -join ", "))
        return $result
    }
    Assert-True $false $lastError
}

$setupFull = (Resolve-Path $SetupExe).Path
$setupLen = (Get-Item $setupFull).Length
Write-Host "Verifying installer: $setupFull ($setupLen bytes)"

# 사용자 데이터는 설치·제거로 지워지지 않아야 한다는 것을 확인할 표시 파일
$dataDir = Join-Path $env:APPDATA "CalendarMemo"
New-Item -ItemType Directory -Force -Path $dataDir | Out-Null
$keepFile = Join-Path $dataDir "verify-keep.txt"
Set-Content -Path $keepFile -Value "keep" -Encoding UTF8

# ---------- Test A: clean silent install -> files / shortcuts / startup / uninstall entry / self-test / uninstall ----------
$dirA = Join-Path $env:RUNNER_TEMP "cm_verify_clean"
if (Test-Path $dirA) { Remove-Item -Recurse -Force $dirA }
Remove-ItemProperty -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run" -Name "CalendarMemo" -ErrorAction SilentlyContinue

$code = Invoke-SilentInstall $setupFull $dirA
Assert-True ($code -eq 0) "clean install exit code $code"
Assert-True (Test-Path (Join-Path $dirA "CalendarMemo.exe")) "CalendarMemo.exe missing"
Assert-True (Test-Path (Join-Path $dirA "_internal")) "_internal folder missing (should be a --onedir install)"
Assert-True (Test-Path (Join-Path $dirA "calendar_memo.ico")) "calendar_memo.ico missing"

$runVal = Get-RunValue
Assert-True ($runVal -eq "`"$(Join-Path $dirA 'CalendarMemo.exe')`" --minimized") "HKCU Run value unexpected: '$runVal'"

$desktopLnk = Join-Path ([Environment]::GetFolderPath("Desktop")) "CalendarMemo.lnk"
Assert-True (Test-Path $desktopLnk) "desktop shortcut missing: $desktopLnk"
$startMenuLnk = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\CalendarMemo\CalendarMemo.lnk"
Assert-True (Test-Path $startMenuLnk) "Start Menu shortcut missing: $startMenuLnk"

$uninstallEntries = Get-UninstallEntry
Assert-True ($uninstallEntries) "uninstall entry (Settings > Apps) missing"
Assert-True (($uninstallEntries | Where-Object { $_.DisplayVersion -eq $Version })) "DisplayVersion is not $Version"

$resultA = Invoke-SelfTest (Join-Path $dirA "CalendarMemo.exe") (Join-Path $env:RUNNER_TEMP "cm_selftest_installed_clean.json")
Write-Host ("Self-test checks: " + ($resultA.checks -join ", "))

Invoke-SilentUninstall $dirA
Assert-True (-not (Test-Path $dirA)) "install dir still exists after uninstall: $dirA"
Assert-True (-not (Test-Path $desktopLnk)) "desktop shortcut still exists after uninstall"
Assert-True (-not (Test-Path $startMenuLnk)) "Start Menu shortcut still exists after uninstall"
Assert-True ($null -eq (Get-RunValue)) "HKCU Run value still exists after uninstall"
Assert-True (-not (Get-UninstallEntry)) "uninstall registry entry still exists after uninstall"
Assert-True (Test-Path $keepFile) "user data under %APPDATA%\CalendarMemo was removed by uninstall"
Write-Host "Test A (clean install / shortcuts / startup / uninstall entry / self-test / uninstall): PASS"

# ---------- Test B: install without the startup task does not leave the Run value ----------
$dirB = Join-Path $env:RUNNER_TEMP "cm_verify_nostartup"
if (Test-Path $dirB) { Remove-Item -Recurse -Force $dirB }
$pB = Start-Process -FilePath $setupFull -ArgumentList @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-", "/MERGETASKS=!startup,!desktopicon,!startmenuicon", "/DIR=`"$dirB`"") -PassThru
if (-not $pB.WaitForExit(240000)) { try { $pB.Kill() } catch { }; throw "installer (no startup task) timed out" }
Assert-True ($pB.ExitCode -eq 0) "no-startup install exit code $($pB.ExitCode)"
Assert-True ($null -eq (Get-RunValue)) "HKCU Run value was written even though the startup task was not selected"
Invoke-SilentUninstall $dirB
Assert-True (-not (Test-Path $dirB)) "install dir still exists after uninstall (no-startup test)"
Write-Host "Test B (install without startup task): PASS"

# ---------- Test C: portable onefile EXE ----------
$portable = Join-Path (Split-Path -Parent $PSScriptRoot) "release\CalendarMemo.exe"
if (Test-Path $portable) {
    $resultC = Invoke-SelfTest $portable (Join-Path $env:RUNNER_TEMP "cm_selftest_portable.json")
    Write-Host ("Self-test checks (portable onefile): " + ($resultC.checks -join ", "))
    Write-Host "Test C (portable onefile self-test): PASS"
}

Remove-Item $keepFile -Force -ErrorAction SilentlyContinue
Write-Host "ALL INSTALLER VERIFICATIONS PASSED"
exit 0
