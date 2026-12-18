#!/usr/bin/env bash
# T-04 빌드 묶음 만들기 (맥북, 인터넷 연결 상태에서 실행).
# 결과 폴더를 USB에 그대로 복사해 Windows PC에서 build.bat을 실행한다.
# 사용: ./make-kit.sh [결과 폴더]   (기본: ./kit)
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
OUT="${1:-$HERE/kit}"
PYTHON="${PYTHON:-python3}"

# Windows용 Python: python.org가 nuget.org에 올리는 공식 패키지(설치 없이 압축만 풀어 쓴다).
PY_NUGET_VERSION="3.15.3"
PY_NUGET_SHA256="eab0df8436d8edef599d8fabdc24364698441c26e066aa8428d29dba0c6de7b4"
PY_NUGET_URL="https://api.nuget.org/v3-flatcontainer/python/${PY_NUGET_VERSION}/python.${PY_NUGET_VERSION}.nupkg"

sha256() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1
  else shasum -a 256 "$1" | cut -d' ' -f1; fi
}

if [ -e "$OUT" ]; then
  echo "[실패] 결과 폴더가 이미 있습니다: $OUT (지우거나 다른 경로를 주세요)" >&2
  exit 3
fi
mkdir -p "$OUT/wheels" "$OUT/python"

echo "[1/4] Windows x64 · CPython 3.15용 wheel 받기 (해시 확인)"
"$PYTHON" -m pip download --disable-pip-version-check \
  --only-binary=:all: --platform win_amd64 --python-version 3.15 --implementation cp \
  --require-hashes -r "$HERE/requirements.txt" -d "$OUT/wheels"

echo "[2/4] Windows용 Python ${PY_NUGET_VERSION} 받기"
nupkg="$OUT/python/python.${PY_NUGET_VERSION}.nupkg"
curl -fsSL -o "$nupkg" "$PY_NUGET_URL"
actual="$(sha256 "$nupkg")"
if [ "$actual" != "$PY_NUGET_SHA256" ]; then
  echo "[실패] Python 패키지 해시 불일치: $actual" >&2
  exit 1
fi

echo "[3/4] 시험 앱·스크립트 복사"
mkdir -p "$OUT/app/hello"
cp "$HERE"/app/*.py "$HERE"/app/hello.spec "$OUT/app/"
cp "$HERE"/app/hello/*.py "$OUT/app/hello/"
cp "$HERE"/requirements.txt "$HERE"/build.ps1 "$HERE"/build.bat "$HERE"/CHECKLIST.md "$HERE"/README.md "$OUT/"

echo "[4/4] SHA256SUMS 쓰기"
( cd "$OUT" && find . -type f ! -name SHA256SUMS | sed 's|^\./||' | LC_ALL=C sort |
  while read -r f; do echo "$(sha256 "$f")  $f"; done > SHA256SUMS )

echo "[통과] 빌드 묶음: $OUT ($(find "$OUT" -type f | wc -l | tr -d ' ')개 파일)"
echo "다음: 폴더를 USB에 복사하고 CHECKLIST.md 2단계부터 따라 하세요"
