# {{project}} Windows 빌드 스크립트 (T-27·T-28, PRD F-15·F-17, 7-cli-spec §5 Windows 빌드). 관리자 권한 없이 돈다.
#   묶음(납품용):  powershell -ExecutionPolicy Bypass -File build.ps1 -Kit <묶음 폴더> [-Memo "<빌드 PC 메모>"] [-Out <폴더>]
#                  -Kit 를 생략하면 이 스크립트 폴더에 SHA256SUMS 가 있을 때 그 폴더를 묶음으로 본다.
#   저장소(개발용): powershell -ExecutionPolicy Bypass -File packaging\build.ps1 [-Python "py -3"]
#                  SHA256SUMS 가 없어 무결성은 "없음", 온라인 설치를 허용하고 build-result.json 의 kit_sha256 은 null.
#   시험용:        -Only Integrity  무결성 단계만 하고 끝낸다 (통과 0, 멈춤 1).
# 단계: 1 무결성 → 2 Python → 3 오프라인 설치(--no-index --require-hashes) → 4 관문 → 5 빌드
#       → 6 패키지 실행 시험(검사 17, 네트워크 차단) → 7 결과(package\, package-SHA256SUMS.txt)
#       → 8 반입 묶음(bundle\: 실행 패키지, 설명서, 고지 파일, 증거 요약, SHA256SUMS.txt). 끝에 build-result.json
# 단계가 실패하면 뒤 단계를 하지 않고 종료 1. 그때까지의 결과로 <Out>\build-result.json 을 남긴다.
# 종료 코드: 0 성공, 1 단계 실패, 3 사용 오류(묶음 폴더 없음, 모르는 -Only 값).
# 내부망으로 옮기는 것은 반입 묶음 폴더 하나다. 저장소 방식은 반입 묶음을 만들지 않는다.
param(
    [string]$Kit = "",
    [string]$Memo = "",
    [string]$Out = "",
    [string]$Python = "py -3",
    [string]$Only = ""
)
$ErrorActionPreference = "Stop"
$Project = "{{project}}"
$Total = 8
$Utf8 = New-Object System.Text.UTF8Encoding $false
$Utf8Bom = New-Object System.Text.UTF8Encoding $true  # 메모장에서 바로 여는 .txt
$env:PYTHONIOENCODING = "utf-8"
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

function Exit-Usage([string]$Message) {
    Write-Host "[실패] $Message"
    Write-Host "다음: 매개변수를 고쳐 다시 실행 (7-cli-spec §5)"
    exit 3
}

function Get-FullPath([string]$Path) {
    if (-not [System.IO.Path]::IsPathRooted($Path)) {
        $Path = Join-Path (Get-Location).ProviderPath $Path
    }
    return [System.IO.Path]::GetFullPath($Path).TrimEnd('\', '/')
}

function Get-Sha256([string]$Path) {
    return (Get-FileHash -Algorithm SHA256 -LiteralPath $Path).Hash.ToLowerInvariant()
}

# ---------------------------------------------------------------- 1 무결성 (BR-18)

function Read-Sums([string]$Path, [System.Collections.Generic.List[string]]$Problems) {
    # T-26 형식 `<sha256>  <상대 경로>` 와 시범 옛 형식 `<sha256> *<경로>` 를 읽는다.
    $listed = [ordered]@{}
    foreach ($line in Get-Content -LiteralPath $Path -Encoding UTF8) {
        if (-not $line.Trim()) { continue }
        if ($line -match '^([0-9a-fA-F]{64}) [ *](.+)$') {
            $listed[$Matches[2].Trim().Replace('\', '/')] = $Matches[1].ToLowerInvariant()
        } else {
            $Problems.Add("읽을 수 없는 줄: $line")
        }
    }
    return $listed
}

function Test-KitFiles([string]$KitDir, [string]$OutDir) {
    # 목록의 모든 파일을 대조하고, 목록에 없는 파일(SHA256SUMS 와 -Out 폴더 제외)을 찾는다.
    $problems = New-Object System.Collections.Generic.List[string]
    $sums = Join-Path $KitDir "SHA256SUMS"
    if (-not (Test-Path -LiteralPath $sums -PathType Leaf)) {
        $problems.Add("SHA256SUMS 가 없습니다: $sums")
        return @{ Problems = $problems; Count = 0 }
    }
    $listed = Read-Sums $sums $problems
    foreach ($rel in $listed.Keys) {
        $path = Join-Path $KitDir $rel
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
            $problems.Add("파일이 없습니다: $rel")
        } elseif ((Get-Sha256 $path) -ne $listed[$rel]) {
            $problems.Add("해시가 다릅니다: $rel")
        }
    }
    $outPrefix = $OutDir + [System.IO.Path]::DirectorySeparatorChar
    foreach ($file in Get-ChildItem -LiteralPath $KitDir -Recurse -File -Force) {
        if ($file.FullName.StartsWith($outPrefix, [System.StringComparison]::OrdinalIgnoreCase)) { continue }
        $rel = $file.FullName.Substring($KitDir.Length).TrimStart('\', '/').Replace('\', '/')
        if ($rel -ne "SHA256SUMS" -and -not $listed.Contains($rel)) {
            $problems.Add("목록에 없는 파일: $rel")
        }
    }
    return @{ Problems = $problems; Count = $listed.Count }
}

# ---------------------------------------------------------------- 실행 상태와 결과 파일

$script:StepNo = 0
$script:StepNote = ""
$script:StepState = "통과"
$script:FailedStep = $null
$script:Checks = New-Object System.Collections.Generic.List[object]
$script:PythonVersion = $null
$script:PyInstallerVersion = $null
$script:PackageSha = $null
$script:Bundle = $null
$script:BundleSha = $null
$script:BundleSums = $null
$script:BuiltAt = $null
$script:Network = [ordered]@{ verdict = "skipped"; blocked = 0 }

function Step([string]$Name, [scriptblock]$Body) {
    # 번호 있는 단계 한 줄 (와이어프레임 WF-F08). 실패하면 그 줄에 [실패] 와 까닭을 보이고 멈춘다.
    $script:StepNo++
    $script:StepNote = ""
    $script:StepState = "통과"
    try {
        $null = & $Body
    } catch {
        $script:FailedStep = $Name
        Write-Host ("[{0}/{1}] {2}  [실패] {3}" -f $script:StepNo, $Total, $Name, $_.Exception.Message)
        throw
    }
    Write-Host ("[{0}/{1}] {2}  [{3}] {4}" -f $script:StepNo, $Total, $Name, $script:StepState, $script:StepNote)
}

function Add-Check([int]$No, [string]$Name, [string]$Verdict, [string]$Note) {
    # 같은 번호에 도구가 여럿이면 한 항목으로 합치고 하나라도 실패면 실패다.
    foreach ($check in $script:Checks) {
        if ($check["no"] -eq $No) {
            if ($Verdict -eq "fail") { $check["verdict"] = "fail" }
            if ($Note) { $check["note"] = (@($check["note"], $Note) | Where-Object { $_ }) -join " · " }
            return
        }
    }
    $script:Checks.Add([ordered]@{ no = $No; name = $Name; verdict = $Verdict; note = $Note })
}

function Get-BuiltAt {
    # 빌드 시각은 한 번만 정한다: release.json, 증거 요약, build-result.json 이 같은 값을 쓴다.
    if (-not $script:BuiltAt) {
        $script:BuiltAt = [DateTimeOffset]::Now.ToString("yyyy-MM-dd'T'HH':'mm':'sszzz", [System.Globalization.CultureInfo]::InvariantCulture)
    }
    return $script:BuiltAt
}

function Write-Result([string]$Verdict) {
    New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
    $memoValue = $null
    if ($Memo) { $memoValue = $Memo }
    # 빈 List 를 @() 로 감싸 해시 리터럴에 넣으면 PowerShell 이 오류를 내므로 배열로 바꿔 넣는다.
    $checks = $script:Checks.ToArray()
    $body = [ordered]@{
        schema = "sf.build-result.v2"
        project = $Project
        kit_sha256 = $KitSha
        commit = $Commit
        built_at = Get-BuiltAt
        python = $script:PythonVersion
        pyinstaller = $script:PyInstallerVersion
        package_sha256 = $script:PackageSha
        checks = $checks
        network = $script:Network
        memo = $memoValue
        verdict = $Verdict
        failed_step = $script:FailedStep
        bundle = $script:Bundle
        bundle_sha256 = $script:BundleSha
        bundle_sums = $script:BundleSums
    }
    $json = ConvertTo-Json -InputObject $body -Depth 6
    [System.IO.File]::WriteAllText((Join-Path $OutDir "build-result.json"), $json + "`n", $Utf8)
}

function Invoke-Tool([string]$Exe, [string[]]$ArgList, [string]$Log) {
    # 도구 출력은 로그 파일에 남기고 화면에는 단계 줄만 보인다. 종료 코드와 마지막 줄을 돌려준다.
    $ErrorActionPreference = "Continue"
    try {
        $output = @(& $Exe @ArgList 2>&1 | ForEach-Object { "$_" })
        $code = $LASTEXITCODE
    } catch {
        $output = @("$($_.Exception.Message)")
        $code = -1
    }
    if ($Log) { Add-Content -LiteralPath $Log -Value (@("> $Exe $($ArgList -join ' ')") + $output) -Encoding UTF8 }
    $last = $output | Where-Object { $_.Trim() } | Select-Object -Last 1
    return @{ Code = $code; Last = "$last".Trim() }
}

function Assert-Tool([hashtable]$Result, [string]$What) {
    if ($Result.Code -ne 0) { throw "$What 실패 (종료 코드 $($Result.Code)): $($Result.Last)" }
}

# ---------------------------------------------------------------- 실행 방식과 폴더

if ($Only -and $Only -ne "Integrity") { Exit-Usage "모르는 -Only 값: $Only (Integrity 만 있다)" }
if (-not $Kit -and (Test-Path -LiteralPath (Join-Path $PSScriptRoot "SHA256SUMS") -PathType Leaf)) {
    $Kit = $PSScriptRoot
}
$KitMode = [bool]$Kit
if ($KitMode) {
    if (-not (Test-Path -LiteralPath $Kit -PathType Container)) { Exit-Usage "묶음 폴더가 없습니다: $Kit" }
    $KitDir = Get-FullPath $Kit
    $Src = Join-Path $KitDir "src"
    $Where = "묶음 $KitDir"
} else {
    if ($Only) { Exit-Usage "-Only Integrity 는 묶음 방식(-Kit)에서만 쓴다" }
    $KitDir = $null
    $Src = Get-FullPath (Split-Path -Parent $PSScriptRoot)
    $Where = "저장소 $Src"
}
if ($Out) { $OutDir = Get-FullPath $Out } elseif ($KitMode) { $OutDir = Join-Path $KitDir "out" } else { $OutDir = Join-Path $Src "out" }
$KitSha = $null
$Commit = $null
$Version = "-"
$Venv = Join-Path $OutDir "venv"
$Py = Join-Path $Venv "Scripts\python.exe"
$Scripts = Join-Path $Venv "Scripts"
$Logs = Join-Path $OutDir "logs"
$BasePy = $null
$Exe = Join-Path $OutDir "package\$Project\$Project.exe"
$NetLog = Join-Path $OutDir "net-blocked.log"

function Read-KitInfo {
    # 묶음의 sbom.json: 커밋(build-result.json 의 commit)과 릴리스 버전.
    try {
        $sbom = Get-Content -LiteralPath (Join-Path $KitDir "sbom.json") -Raw -Encoding UTF8 | ConvertFrom-Json
        $script:Commit = $sbom.commit
        if ($sbom.version) { $script:Version = $sbom.version }
    } catch { }
}

function Read-RepoCommit {
    try {
        $head = (& git -C $Src rev-parse HEAD 2>$null)
        if ($LASTEXITCODE -eq 0 -and $head) { $script:Commit = "$head".Trim() }
    } catch { }
}

if ($KitMode) { Read-KitInfo } else { Read-RepoCommit }
$short = "-"
if ($Commit) { $short = $Commit.Substring(0, [Math]::Min(7, $Commit.Length)) }
Write-Host "SpecFactory build · $Project $Version · 커밋 $short · $Where"
Write-Host ""

# ---------------------------------------------------------------- 단계

function Invoke-Integrity {
    if (-not $KitMode) {
        $script:StepState = "주의"
        $script:StepNote = "없음 (SHA256SUMS 없음: 저장소에서 직접 빌드, 공장이 받지 않는 결과)"
        return
    }
    # 멈춰도 공장이 어느 묶음의 결과인지 알 수 있게 SHA256SUMS 파일의 해시를 먼저 적는다.
    $sums = Join-Path $KitDir "SHA256SUMS"
    if (Test-Path -LiteralPath $sums -PathType Leaf) { $script:KitSha = Get-Sha256 $sums }
    $found = Test-KitFiles $KitDir $OutDir
    if ($found.Problems.Count -gt 0) {
        $shown = @($found.Problems | Select-Object -First 5) -join "; "
        $more = ""
        if ($found.Problems.Count -gt 5) { $more = " 외 $($found.Problems.Count - 5)개" }
        throw "$shown$more (아무것도 설치하지 않았습니다, BR-18)"
    }
    $script:StepNote = "SHA256SUMS $($found.Count)개"
}

function Get-PythonVersion([string]$Exe, [string[]]$Prefix) {
    $result = Invoke-Tool $Exe (@($Prefix) + @("-c", "import platform; print(platform.python_version())")) $null
    if ($result.Code -ne 0) { return $null }
    return $result.Last
}

function Invoke-PythonStep {
    New-Item -ItemType Directory -Force -Path $Logs | Out-Null
    if (-not $KitMode) {
        $parts = @($Python -split " " | Where-Object { $_ })
        $rest = @()
        if ($parts.Count -gt 1) { $rest = $parts[1..($parts.Count - 1)] }
        $where = Invoke-Tool $parts[0] ($rest + @("-c", "import sys; print(sys.executable)")) $null
        Assert-Tool $where "Python 찾기 ($Python)"
        $script:BasePy = $where.Last
        $script:PythonVersion = Get-PythonVersion $script:BasePy @()
        $script:StepNote = "$($script:PythonVersion) ($Python)"
        return
    }
    $installer = Get-ChildItem -LiteralPath $KitDir -File -Filter "python-*-amd64.exe" | Select-Object -First 1
    if (-not $installer -or $installer.Name -notmatch '^python-(\d+\.\d+\.\d+)-amd64\.exe$') {
        throw "묶음에 python-<x.y.z>-amd64.exe 가 없습니다"
    }
    $wanted = $Matches[1]
    $pyHome = Join-Path $OutDir "python"
    $script:BasePy = Join-Path $pyHome "python.exe"
    if ((Test-Path -LiteralPath $script:BasePy) -and (Get-PythonVersion $script:BasePy @()) -eq $wanted) {
        $script:PythonVersion = $wanted
        $script:StepNote = "$wanted 이미 있음 (건너뜀) $pyHome"
        return
    }
    # 사용자 범위·조용히 묶음 옆 작업 폴더에 설치한다. PATH·바로 가기·py 런처는 건드리지 않는다.
    $flags = @("/quiet", "InstallAllUsers=0", "TargetDir=`"$pyHome`"", "Include_launcher=0",
        "Include_test=0", "PrependPath=0", "Shortcuts=0")
    $process = Start-Process -FilePath $installer.FullName -ArgumentList $flags -Wait -PassThru
    if ($process.ExitCode -ne 0) { throw "Python $wanted 설치 실패 (종료 코드 $($process.ExitCode))" }
    $installed = Get-PythonVersion $script:BasePy @()
    if ($installed -ne $wanted) { throw "설치된 Python 버전이 다릅니다: $installed (기대 $wanted)" }
    $script:PythonVersion = $wanted
    $script:StepNote = "$wanted 설치 (사용자 범위) $pyHome"
}

function Invoke-Install {
    $log = Join-Path $Logs "install.log"
    if (Test-Path -LiteralPath $Venv) { Remove-Item -Recurse -Force -LiteralPath $Venv }
    Assert-Tool (Invoke-Tool $script:BasePy @("-m", "venv", $Venv) $log) "가상환경 만들기"
    $pip = @("-m", "pip", "install", "--require-virtualenv", "--disable-pip-version-check")
    if ($KitMode) {
        # 인터넷 없이, 해시가 고정된 목록만 설치한다 (BR-18, AC-15.1).
        $lock = Join-Path $KitDir "requirements.lock.txt"
        $pip += @("--no-index", "--find-links", (Join-Path $KitDir "wheelhouse"), "--require-hashes", "-r", $lock)
        $count = "$(@(Get-Content -LiteralPath $lock -Encoding UTF8 | Where-Object { $_ -match '==' }).Count)개"
    } else {
        $pip += @("-r", (Join-Path $Src "backend\requirements\dev.txt"),
            "-r", (Join-Path $Src "packaging\requirements-build.txt"),
            "-r", (Join-Path $Src "e2e\requirements.txt"))
        $count = "온라인 설치 (저장소 방식)"
    }
    Assert-Tool (Invoke-Tool $Py $pip $log) "설치"
    $version = Invoke-Tool $Py @("-m", "PyInstaller", "--version") $null
    if ($version.Code -eq 0) { $script:PyInstallerVersion = $version.Last }
    $script:StepNote = $count
}

function Invoke-Check([int]$No, [string]$Name, [string]$Label, [string]$Tool, [string[]]$ArgList) {
    $result = Invoke-Tool $Tool $ArgList (Join-Path $Logs "gate.log")
    $verdict = "pass"
    if ($result.Code -ne 0) { $verdict = "fail" }
    Add-Check $No $Name $verdict "${Label}: $($result.Last)"
    $shown = "통과"
    if ($verdict -eq "fail") { $shown = "실패" }
    Write-Host ("      검사 {0} {1}  [{2}] {3}" -f $No, $Label, $shown, $result.Last)
}

function Invoke-Gate {
    # PRD §7.2 검사 1~15 가운데 이 PC 에서 도구로 도는 것. 하나라도 실패하면 이 단계가 실패다.
    #   검사 1 테스트, 검사 2 커버리지 80%, 검사 3 린트·형식, 검사 4 타입, 검사 5 레이어 계약·복잡도,
    #   검사 6 마이그레이션 누락·설정 점검, 검사 7 Bandit, 검사 10 라이선스 목록, 검사 14 엑셀 왕복.
    #   검사 8 pip-audit 은 생략(인터넷 필요), 검사 7 Opengrep·9·10 허용 목록 판정·11~13·15 는 맥에서 돈다.
    Push-Location (Join-Path $Src "backend")
    try {
        Invoke-Check 1 "테스트" "pytest" $Py @("-m", "coverage", "run", "-m", "pytest", "-q", "-p", "no:cacheprovider")
        Invoke-Check 2 "커버리지 80" "coverage" $Py @("-m", "coverage", "report", "--fail-under=80")
        Invoke-Check 3 "린트·형식" "ruff check" "$Scripts\ruff.exe" @("check", ".")
        Invoke-Check 3 "린트·형식" "ruff format" "$Scripts\ruff.exe" @("format", "--check", ".")
        Invoke-Check 4 "타입" "mypy" $Py @("-m", "mypy", ".")
        Invoke-Check 5 "계약·복잡도" "lint-imports" "$Scripts\lint-imports.exe" @()
        Invoke-Check 5 "계약·복잡도" "ruff C901·PLR0913·PLR0915" "$Scripts\ruff.exe" @(
            "check", "--select", "C901,PLR0913,PLR0915",
            "--config", "lint.mccabe.max-complexity=10",
            "--config", "lint.pylint.max-args=5",
            "--config", "lint.pylint.max-statements=50", ".")
        Invoke-Check 6 "마이그레이션·설정" "makemigrations --check" $Py @("manage.py", "makemigrations", "--check", "--dry-run")
        Invoke-Check 6 "마이그레이션·설정" "check" $Py @("manage.py", "check", "--fail-level", "WARNING")
        Invoke-Check 7 "보안 정적 분석" "Bandit 높음" $Py @("-m", "bandit", "-q", "-r", ".", "-lll", "-x", "./.venv")
        Invoke-Check 10 "라이선스 목록" "pip-licenses" $Py @("-m", "piplicenses", "--format=markdown")
        $excel = @(Get-ChildItem -Directory -Path "apps\*\tests\excel" -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName })
        if ($excel.Count -gt 0) {
            Invoke-Check 14 "엑셀 왕복" "pytest excel" $Py (@("-m", "pytest", "-q", "-p", "no:cacheprovider") + $excel)
        } else {
            Add-Check 14 "엑셀 왕복" "skipped" "엑셀 왕복 시험 폴더(apps\*\tests\excel)가 없음"
        }
    } finally {
        Pop-Location
    }
    Add-Check 8 "pip-audit" "skipped" "생략: 인터넷 필요 (취약점 자료를 받아야 한다)"
    foreach ($no in 9, 11, 12, 13, 15) { Add-Check $no "맥에서 도는 검사" "skipped" "맥" }
    $failed = @($script:Checks | Where-Object { $_["verdict"] -eq "fail" } | ForEach-Object { "검사 $($_['no'])" })
    $ran = @($script:Checks | Where-Object { $_["verdict"] -ne "skipped" }).Count
    if ($failed.Count -gt 0) { throw "$($failed -join ', ') 실패 (로그 $Logs\gate.log)" }
    $script:StepNote = "검사 ${ran}개 · 생략 1(8 pip-audit, 인터넷 필요) · 맥 5"
}

function Invoke-Build {
    # PyInstaller one-folder. 빌드 중에는 LOCALAPPDATA 를 임시 폴더로 바꿔 이 PC 의 데이터 폴더를 건드리지 않는다.
    $notices = Join-Path $Src "packaging\notices.json"
    if (-not (Test-Path -LiteralPath $notices)) { throw "오픈소스 고지 파일이 없습니다: $notices (A11-01)" }
    $dist = Join-Path $OutDir "package"
    if (Test-Path -LiteralPath $dist) { Remove-Item -Recurse -Force -LiteralPath $dist }
    $buildData = Join-Path $OutDir "build-appdata"
    New-Item -ItemType Directory -Force -Path $buildData | Out-Null
    $saved = $env:LOCALAPPDATA
    $env:LOCALAPPDATA = $buildData
    $clock = [System.Diagnostics.Stopwatch]::StartNew()
    Push-Location $Src
    try {
        $result = Invoke-Tool $Py @("-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", $dist,
            "--workpath", (Join-Path $OutDir "pyinstaller-work"), "packaging\app.spec") (Join-Path $Logs "build.log")
    } finally {
        Pop-Location
        $env:LOCALAPPDATA = $saved
    }
    Assert-Tool $result "PyInstaller"
    if (-not (Test-Path -LiteralPath $Exe)) { throw "실행 파일이 없습니다: $Exe" }
    $script:StepNote = "{0}분 {1}초" -f [int][Math]::Floor($clock.Elapsed.TotalMinutes), $clock.Elapsed.Seconds
}

function Invoke-Smoke {
    # 검사 17 (AC-15.2~15.3): 새 사용자 데이터 폴더로 실행 파일을 띄워 핵심 시나리오 SC-01 E2E 를 돌린다.
    # 실행 파일 환경에 APP_NET_GUARD=1 을 주면 launcher 가 127.0.0.1 밖 연결을 막고 SF_NET_LOG 에 적는다.
    # 브라우저 쪽은 e2e\conftest.py 가 막고 적는다. 서버 주소는 E2E 가 실행 창의 `주소: http://127.0.0.1:<포트>/`
    # 줄로 찾으므로 127.0.0.1 이 아니면 E2E 가 실패한다. 화면 10초 기다림도 E2E 가 한다.
    $scenario = Get-ChildItem -LiteralPath (Join-Path $Src "e2e") -File -Filter "test_sc01*.py" | Select-Object -First 1
    if (-not $scenario) { throw "핵심 시나리오 SC-01 의 E2E 파일(e2e\test_sc01*.py)이 없습니다" }
    $appData = Join-Path $OutDir "smoke-appdata"
    if (Test-Path -LiteralPath $appData) { Remove-Item -Recurse -Force -LiteralPath $appData }
    New-Item -ItemType Directory -Force -Path $appData | Out-Null
    if (Test-Path -LiteralPath $NetLog) { Remove-Item -Force -LiteralPath $NetLog }
    $names = "E2E_PACKAGE", "E2E_SERVER_PYTHON", "APP_NET_GUARD", "SF_NET_LOG", "LOCALAPPDATA"
    $saved = @{}
    foreach ($name in $names) { $saved[$name] = [Environment]::GetEnvironmentVariable($name) }
    $env:E2E_PACKAGE = $Exe
    $env:E2E_SERVER_PYTHON = $Py
    $env:APP_NET_GUARD = "1"
    $env:SF_NET_LOG = $NetLog
    $env:LOCALAPPDATA = $appData
    Push-Location $Src
    try {
        $result = Invoke-Tool $Py @("-m", "pytest", "-q", "-p", "no:cacheprovider", "e2e\$($scenario.Name)") (Join-Path $Logs "smoke.log")
    } finally {
        Pop-Location
        foreach ($name in $names) { [Environment]::SetEnvironmentVariable($name, $saved[$name]) }
    }
    $blocked = 0
    if (Test-Path -LiteralPath $NetLog) { $blocked = @(Get-Content -LiteralPath $NetLog -Encoding UTF8 | Where-Object { $_.Trim() }).Count }
    $script:Network = [ordered]@{ verdict = "pass"; blocked = $blocked }
    if ($blocked -gt 0) { $script:Network["verdict"] = "fail" }
    $verdict = "pass"
    if ($result.Code -ne 0 -or $blocked -gt 0) { $verdict = "fail" }
    $note = "SC-01 E2E $($result.Last) · 외부 연결 $blocked"
    Add-Check 17 "패키지 실행 시험" $verdict $note
    if ($result.Code -ne 0) { throw "패키지 대상 E2E 실패: $($result.Last) (로그 $Logs\smoke.log)" }
    if ($blocked -gt 0) { throw "외부 연결 시도 $blocked 건 ($NetLog)" }
    $script:StepNote = $note
}

function Write-Sums([string]$Dir, [string]$HashFile, [System.Text.Encoding]$Encoding) {
    # 폴더 안 모든 파일의 `<sha256>  <상대 경로>` (T-26 형식, 경로순)를 쓰고 파일 수를 돌려준다.
    $rows = New-Object System.Collections.Generic.List[string]
    $files = Get-ChildItem -LiteralPath $Dir -Recurse -File -Force | ForEach-Object {
        [pscustomobject]@{ Rel = $_.FullName.Substring($Dir.Length).TrimStart('\', '/').Replace('\', '/'); Path = $_.FullName }
    }
    foreach ($file in ($files | Sort-Object -Property Rel -CaseSensitive)) {
        $rows.Add("$(Get-Sha256 $file.Path)  $($file.Rel)")
    }
    [System.IO.File]::WriteAllText($HashFile, (($rows -join "`n") + "`n"), $Encoding)
    return $rows.Count
}

function Invoke-Results {
    # 패키지 파일별 해시 목록. 이 파일의 해시가 package_sha256.
    $hashFile = Join-Path $OutDir "package-SHA256SUMS.txt"
    $count = Write-Sums (Join-Path $OutDir "package\$Project") $hashFile $Utf8
    $script:PackageSha = Get-Sha256 $hashFile
    $script:StepNote = "파일 ${count}개"
}

# ---------------------------------------------------------------- 8 반입 묶음 (T-28, F-17)

function Format-When($Value) {
    # 공장 기록의 시각(ISO 8601)을 이 PC 의 시간대로 보인다. PowerShell 7 은 JSON 의 시각을 미리 바꿔 준다.
    $culture = [System.Globalization.CultureInfo]::InvariantCulture
    if ($Value -is [datetime]) { $when = [DateTimeOffset]$Value } else { $when = [DateTimeOffset]::Parse("$Value", $culture) }
    return $when.ToLocalTime().ToString("yyyy-MM-dd HH':'mm zzz", $culture)
}

function Get-EvidenceText($Summary) {
    # 묶음 시점 요약(evidence-summary.json, 맥)과 이번 Windows 빌드 결과를 한국어 한 장으로 합친다.
    $verdicts = @{ pass = "통과"; fail = "실패"; warn = "주의"; skipped = "생략" }
    $memoText = "-"
    if ($Memo) { $memoText = $Memo }
    $lines = New-Object System.Collections.Generic.List[string]
    $lines.Add("$Project $Version 증거 요약")
    $lines.Add("커밋 $Commit")
    $lines.Add("빌드 시각 $(Get-BuiltAt)")
    $lines.Add("빌드 PC $memoText")
    $lines.Add("")
    $lines.Add("[맥 단계: 승인]")
    foreach ($a in $Summary.approvals) {
        $lines.Add("  $($a.stage) 승인  $($a.approver)  $(Format-When $a.decided_at)  커밋 $($a.commit)")
    }
    $lines.Add("")
    $lines.Add("[맥 단계: 관문]")
    if (@($Summary.gates).Count -eq 0) { $lines.Add("  기록 없음") }
    foreach ($g in $Summary.gates) {
        $lines.Add("  $($g.gate) 관문 통과  $($g.run)  $(Format-When $g.finished_at)  커밋 $($g.commit)")
        foreach ($c in $g.checks) { $lines.Add("    검사 $($c.no) $($c.name)  [$($verdicts[$c.verdict])]") }
    }
    $lines.Add("")
    $count = $Summary.licenses.summary
    $lines.Add("[라이선스]")
    $lines.Add("  허용 $($count.allowed) · 조건부 $($count.conditional)(승인 $($count.approved)) · 불명 $($count.unknown) · 금지 $($count.forbidden)")
    foreach ($e in $Summary.licenses.exceptions) {
        $lines.Add("  예외 $($e.name)  $($e.license)  승인 $($e.approved_by) $($e.approved_on)")
    }
    $lines.Add("")
    $lines.Add("[Windows 빌드]")
    foreach ($c in ($script:Checks | Sort-Object { $_["no"] })) {
        $lines.Add("  검사 $($c['no']) $($c['name'])  [$($verdicts[$c['verdict']])] $($c['note'])")
    }
    $lines.Add("  막은 외부 연결 $($script:Network['blocked'])건")
    $lines.Add("  Python $($script:PythonVersion) · PyInstaller $($script:PyInstallerVersion)")
    $lines.Add("  패키지 해시 목록의 sha256 $($script:PackageSha)")
    $lines.Add("")
    $lines.Add("전체 증거 묶음(추적표·시험 결과)은 공장 sf evidence 가 따로 만든다.")
    return ($lines -join "`n") + "`n"
}

function Write-Bundle([string]$Dir) {
    # 순서가 중요하다: 해시 목록을 만든 다음에 그 목록의 해시를 담은 release.json 을 쓴다.
    # 그래서 SHA256SUMS.txt 에는 자신과 release.json 만 빠진다 (설명서 README.txt 에 적혀 있다).
    $release = Join-Path $KitDir "release"
    New-Item -ItemType Directory -Force -Path $Dir | Out-Null
    $app = Join-Path $Dir $Project
    Copy-Item -Recurse -LiteralPath (Join-Path $OutDir "package\$Project") -Destination $app
    $internal = Join-Path $app "_internal"
    if (-not (Test-Path -LiteralPath $internal -PathType Container)) { throw "패키지에 _internal 폴더가 없습니다: $internal" }
    foreach ($name in "README.txt", "THIRD_PARTY_NOTICES.txt", "licenses") {
        Copy-Item -Recurse -LiteralPath (Join-Path $release $name) -Destination (Join-Path $Dir $name)
    }
    $summary = Get-Content -LiteralPath (Join-Path $release "evidence-summary.json") -Raw -Encoding UTF8 | ConvertFrom-Json
    [System.IO.File]::WriteAllText((Join-Path $Dir "EVIDENCE-SUMMARY.txt"), (Get-EvidenceText $summary), $Utf8Bom)
    $sums = Join-Path $Dir "SHA256SUMS.txt"
    $null = Write-Sums $Dir $sums $Utf8Bom
    $sha = Get-Sha256 $sums
    $info = [ordered]@{
        schema = "sf.release-info.v1"
        project = $Project
        version = $Version
        commit = $Commit
        kit_sha256 = $KitSha
        bundle_sha256 = $sha
        built_at = Get-BuiltAt
    }
    $packaging = Join-Path $internal "packaging"
    New-Item -ItemType Directory -Force -Path $packaging | Out-Null
    [System.IO.File]::WriteAllText((Join-Path $packaging "release.json"), (ConvertTo-Json -InputObject $info) + "`n", $Utf8)
    return $sha
}

function Invoke-Bundle {
    # 내부망으로 옮길 폴더 하나 (AC-17.1~17.4). 만들다 멈추면 덜 된 폴더를 지운다.
    if (-not $KitMode) {
        $script:StepState = "주의"
        $script:StepNote = "없음 (저장소 방식: 반입 묶음을 만들지 않음)"
        return
    }
    if (-not $Commit -or $Version -eq "-") { throw "묶음의 sbom.json 에서 커밋과 버전을 읽지 못했습니다" }
    $name = "$Project-$Version-win64"
    $dir = Join-Path (Join-Path $OutDir "bundle") $name
    if (Test-Path -LiteralPath $dir) { Remove-Item -Recurse -Force -LiteralPath $dir }
    try {
        $sha = Write-Bundle $dir
    } catch {
        if (Test-Path -LiteralPath $dir) { Remove-Item -Recurse -Force -LiteralPath $dir -ErrorAction SilentlyContinue }
        throw
    }
    $script:Bundle = $name
    $script:BundleSha = $sha
    # 반입 묶음의 파일별 해시 목록을 맥으로 가져간다 (T-29, 증거 묶음의 반입 목록). ReadAllText 가 BOM 을 뺀다.
    $script:BundleSums = [System.IO.File]::ReadAllText((Join-Path $dir "SHA256SUMS.txt"), $Utf8)
    $script:StepNote = "설명서 · 고지 파일 · 증거 요약 · 해시 목록"
}

$verdict = "fail"
try {
    Step "무결성" { Invoke-Integrity }
    if ($Only -eq "Integrity") {
        Write-Host ""
        Write-Host "다음: 무결성만 확인했습니다 (-Only Integrity). 전체 빌드는 -Only 없이"
        exit 0
    }
    Step "Python" { Invoke-PythonStep }
    Step "오프라인 설치" { Invoke-Install }
    Step "관문" { Invoke-Gate }
    Step "빌드" { Invoke-Build }
    Step "패키지 실행 시험" { Invoke-Smoke }
    Step "결과" { Invoke-Results }
    Step "반입 묶음" { Invoke-Bundle }
    $verdict = "pass"
} catch {
    if (-not $script:FailedStep) {
        $script:FailedStep = "결과"
        Write-Host "[실패] $($_.Exception.Message)"
    }
}
$resultFile = Join-Path $OutDir "build-result.json"
Write-Result $verdict
Write-Host ""
if ($verdict -eq "pass") {
    Write-Host "패키지: $(Join-Path $OutDir "package\$Project")\ (해시 목록 $(Join-Path $OutDir 'package-SHA256SUMS.txt'))"
    if ($script:Bundle) {
        $bundleDir = Join-Path (Join-Path $OutDir "bundle") $script:Bundle
        Write-Host "반입 묶음: $bundleDir\ (SHA256SUMS.txt 해시 $($script:BundleSha.Substring(0, 12))…)"
    }
    Write-Host "빌드 결과: $resultFile → USB 로 맥북에 가져가 sf evidence --import"
    if ($script:Bundle) { Write-Host "반입 묶음 폴더를 내부망으로 옮긴다" }
    if (-not $KitMode) { Write-Host "주의: 저장소 방식 결과(kit_sha256 null)는 공장이 받지 않습니다" }
    exit 0
}
Write-Host "빌드 결과: $resultFile (멈춘 단계: $($script:FailedStep))"
Write-Host "다음: build-result.json 을 USB 로 맥북에 가져가 sf evidence --import 로 기록하고 고칠 이슈를 만든다"
exit 1
