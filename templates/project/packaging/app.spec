# {{project}} PyInstaller 빌드 설정 (T-27, 아키텍처 §9.1). one-folder 로 묶는다.
# 실행: build.ps1 의 빌드 단계가 부른다 (pyinstaller --noconfirm --clean packaging/app.spec, 소스 최상위에서)
# SPECPATH, Analysis, PYZ, EXE, COLLECT 는 PyInstaller 가 넣어 주는 이름이다.
# 묶음 안의 배치는 저장소와 같다: frontend/, packaging/notices.json. 설정의 REPO_DIR 이 _MEIPASS 를 가리킨다.
import json
import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).parent
BACKEND = ROOT / "backend"
# apps·config 를 찾고, PyInstaller 의 Django 후크가 배포 설정을 읽게 한다.
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.packaged")


def _not_test(name: str) -> bool:
    return ".tests" not in name and not name.endswith(".tests")


# __init__.py 가 없는 앱 폴더(이름공간 패키지)는 "apps" 하나로 모으면 빠지므로 앱마다 모은다.
APPS = sorted(p.name for p in (BACKEND / "apps").iterdir() if (p / "apps.py").exists())
hidden = (
    [name for app in APPS for name in collect_submodules(f"apps.{app}", filter=_not_test)]
    + collect_submodules("config")
    + collect_submodules("rest_framework")
    + collect_submodules("drf_spectacular")
    + collect_submodules("waitress")
)

datas = [
    (str(ROOT / "frontend" / "templates"), "frontend/templates"),
    (str(ROOT / "frontend" / "static"), "frontend/static"),
]
# 오픈소스 고지 파일이 없거나 깨졌으면 빌드를 멈춘다 (A11-01). 정보 화면이 빈 목록이 되지 않게.
# packaging/notices.json 에는 배포 의존성(base.txt)·화면 자원·글꼴·CPython 의 고지가 들어 있다.
# 의존성을 더하거나 버전을 바꾸면 name·version·license·text 를 함께 고친다 (sf build-kit 도 읽는다).
notices = ROOT / "packaging" / "notices.json"
try:
    entries = json.loads(notices.read_text(encoding="utf-8"))
except (OSError, ValueError) as exc:
    raise SystemExit(f"오픈소스 고지 파일을 읽을 수 없습니다: {notices} ({exc})") from None
if not isinstance(entries, list) or not entries or not all(
    isinstance(e, dict) and e.get("name") and e.get("license") and e.get("text") for e in entries
):
    raise SystemExit(f"오픈소스 고지 파일 형식이 맞지 않습니다 (name·license·text 목록): {notices}")
datas.append((str(notices), "packaging"))
for package in ("django", "rest_framework", "drf_spectacular", "tzdata"):
    datas += collect_data_files(package)

a = Analysis(
    [str(ROOT / "packaging" / "launcher.py")],
    pathex=[str(BACKEND)],
    datas=datas,
    hiddenimports=hidden,
    excludes=["tkinter", "pytest", "_pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="{{project}}",
    console=True,
    upx=False,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    upx=False,
    name="{{project}}",
)
