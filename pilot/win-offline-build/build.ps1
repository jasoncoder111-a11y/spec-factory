# T-04 Windows 오프라인 빌드 시험 (인터넷을 끊은 Windows PC에서 실행).
# 순서: 무결성 확인 → Python 펼치기 → 오프라인 설치 → Django 검사 → PyInstaller one-folder 빌드
#       → 실행 시험 → 결과(result 폴더) 남기기. PRD F-15, AC-15.1의 축소판이다.
# 사용: build.bat 더블클릭, 또는 powershell -ExecutionPolicy Bypass -File build.ps1 [-VerifyOnly]
# 종료 코드: 0 통과, 1 실패
[CmdletBinding()]
param(
    [switch]$VerifyOnly
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$Kit = $PSScriptRoot
$Work = Join-Path $Kit "work"
$Result = Join-Path $Kit "result"
$Report = Join-Path $Result "build-result.txt"

function Write-Step([string]$Message) {
    Write-Host ""
    Write-Host "== $Message" -ForegroundColor Cyan
}

function Invoke-Native([string]$Exe, [string[]]$Arguments) {
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "명령 실패(종료 코드 $LASTEXITCODE): $Exe $($Arguments -join ' ')"
    }
}

function Test-Integrity {
    $sums = Join-Path $Kit "SHA256SUMS"
    if (-not (Test-Path $sums)) { throw "SHA256SUMS가 없습니다" }
    $count = 0
    foreach ($line in Get-Content -Encoding UTF8 $sums) {
        if ($line -notmatch '^([0-9a-f]{64})\s+(.+)$') { continue }
        $expected = $Matches[1]
        $file = Join-Path $Kit $Matches[2]
        if (-not (Test-Path $file)) { throw "파일이 없습니다: $($Matches[2])" }
        $actual = (Get-FileHash -Algorithm SHA256 -LiteralPath $file).Hash.ToLowerInvariant()
        if ($actual -ne $expected) { throw "해시 불일치: $($Matches[2])" }
        $count++
    }
    Write-Host "[통과] ${count}개 파일 해시 일치"
}

function Expand-Python {
    $nupkg = Get-ChildItem (Join-Path $Kit "python") -Filter "python.*.nupkg" | Select-Object -First 1
    if ($null -eq $nupkg) { throw "python 폴더에 nupkg가 없습니다" }
    $zip = Join-Path $Work "python.zip"
    $dest = Join-Path $Work "python"
    Copy-Item -LiteralPath $nupkg.FullName -Destination $zip
    Expand-Archive -LiteralPath $zip -DestinationPath $dest
    return (Join-Path $dest "tools\python.exe")
}

function Test-Package([string]$Exe) {
    $portFile = Join-Path $Work "port.txt"
    $proc = Start-Process -FilePath $Exe -ArgumentList "--no-browser", "--port-file", "`"$portFile`"" -PassThru
    try {
        $deadline = (Get-Date).AddSeconds(60)
        while (-not (Test-Path $portFile)) {
            if ($proc.HasExited) { throw "패키지가 바로 끝났습니다(종료 코드 $($proc.ExitCode))" }
            if ((Get-Date) -gt $deadline) { throw "60초 안에 서버가 뜨지 않았습니다" }
            Start-Sleep -Milliseconds 500
        }
        Start-Sleep -Seconds 1
        $port = (Get-Content $portFile -Raw).Trim()
        $resp = Invoke-WebRequest -UseBasicParsing -TimeoutSec 15 "http://127.0.0.1:$port/health/"
        if ($resp.Content -notmatch '^ok \d+') { throw "응답이 다릅니다: $($resp.Content)" }
        Write-Host "[통과] http://127.0.0.1:$port/health/ → $($resp.Content)"
        return $resp.Content
    }
    finally {
        if (-not $proc.HasExited) { Stop-Process -Id $proc.Id -Force }
    }
}

function Save-Result([string]$PythonExe, [string]$Health) {
    $dist = Join-Path $Work "dist\hello"
    $zip = Join-Path $Result "hello-win64.zip"
    Compress-Archive -Path $dist -DestinationPath $zip -Force
    $zipHash = (Get-FileHash -Algorithm SHA256 $zip).Hash.ToLowerInvariant()
    $exeHash = (Get-FileHash -Algorithm SHA256 (Join-Path $dist "hello.exe")).Hash.ToLowerInvariant()
    $os = Get-CimInstance Win32_OperatingSystem
    @(
        "T-04 Windows 오프라인 빌드 시험 결과",
        "시각: $(Get-Date -Format s)",
        "PC: $env:COMPUTERNAME / $($os.Caption) $($os.Version)",
        "Python: $(& $PythonExe --version 2>&1)",
        "실행 시험: $Health",
        "hello.exe SHA256: $exeHash",
        "hello-win64.zip SHA256: $zipHash"
    ) | Set-Content -Encoding UTF8 $Report
    Write-Host "[통과] 결과: $Report"
}

function Invoke-Build {
    if (Test-Path $Work) { Remove-Item -Recurse -Force $Work }
    New-Item -ItemType Directory -Force $Work | Out-Null

    Write-Step "2/6 Python 펼치기 (설치 없음)"
    $basePython = Expand-Python
    $venv = Join-Path $Work "venv"
    Invoke-Native $basePython @("-m", "venv", $venv)
    $py = Join-Path $venv "Scripts\python.exe"

    Write-Step "3/6 오프라인 설치 (--no-index --require-hashes)"
    Invoke-Native $py @("-m", "pip", "install", "--disable-pip-version-check", "--no-index",
        "--find-links", (Join-Path $Kit "wheels"), "--require-hashes",
        "-r", (Join-Path $Kit "requirements.txt"))

    Write-Step "4/6 Django 검사"
    Push-Location (Join-Path $Kit "app")
    try {
        Invoke-Native $py @("manage.py", "check")

        Write-Step "5/6 PyInstaller one-folder 빌드"
        Invoke-Native $py @("-m", "PyInstaller", "--noconfirm", "--clean",
            "--distpath", (Join-Path $Work "dist"), "--workpath", (Join-Path $Work "build"), "hello.spec")
    }
    finally { Pop-Location }

    Write-Step "6/6 실행 시험"
    $health = Test-Package (Join-Path $Work "dist\hello\hello.exe")
    Save-Result $py $health
    Write-Host ""
    Write-Host "[통과] 빌드 시험 끝" -ForegroundColor Green
    Write-Host "다음: result\hello-win64.zip을 Python 없는 PC로 옮겨 CHECKLIST.md 4단계를 하세요"
}

New-Item -ItemType Directory -Force $Result | Out-Null
Start-Transcript -Path (Join-Path $Result "build-log.txt") -Force | Out-Null
$code = 0
try {
    Write-Step "1/6 무결성 확인 (SHA256SUMS)"
    Test-Integrity
    if (-not $VerifyOnly) { Invoke-Build }
}
catch {
    $code = 1
    Write-Host ""
    Write-Host "[실패] $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "다음: result\build-log.txt를 USB로 가져와 공유하세요 (백신 차단이면 CHECKLIST.md 기록 칸에 적기)"
}
finally {
    Stop-Transcript | Out-Null
}
exit $code
