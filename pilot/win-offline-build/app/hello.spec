# PyInstaller one-folder 명세 (T-04 시험). build.ps1이 app 폴더에서 실행한다.
# Django는 설정 문자열로 모듈을 읽으므로 앱 모듈과 마이그레이션을 명시해 모은다.
from PyInstaller.utils.hooks import collect_submodules

hidden = (
    collect_submodules("hello")
    + collect_submodules("django.contrib.contenttypes.migrations")
    + collect_submodules("django.contrib.auth.migrations")
)

a = Analysis(["launcher.py"], pathex=["."], hiddenimports=hidden)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="hello", console=True)
coll = COLLECT(exe, a.binaries, a.datas, name="hello")
