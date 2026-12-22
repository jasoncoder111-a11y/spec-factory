"""묶인 앱의 반입 묶음 정보 (T-28, F-17, AC-17.4, API-C01). 값은 모두 지어낸 것이다.

구현이 맞춰야 할 인터페이스 (backend/config/settings/base.py)
  release_info(path: Path) -> dict[str, str]
      build.ps1 이 묶음 안에 쓰는 packaging/release.json(schema "sf.release-info.v1": project,
      version, commit, kit_sha256, bundle_sha256, built_at)을 읽는다. UTF-8 이고 PowerShell 이 쓴
      BOM 이 있어도 읽는다. 파일이 없거나 JSON 이 깨졌거나 schema 가 다르면 빈 dict 를 돌려준다
      (조용히 실패하고 앱은 뜬다). 값이 있으면 packaged 설정만 APP_VERSION·COMMIT_SHA·
      BUNDLE_SHA256 을 그 값으로 덮어쓴다 (base 의 값은 그대로, 정보 화면은 빈 값을 "없음"으로).
"""

import json
import re
import tempfile
from pathlib import Path
from unittest import TestCase

from config.settings import base
from config.settings.base import release_info

BACKEND = Path(__file__).resolve().parents[4]
SETTINGS = BACKEND / "config" / "settings"
BUNDLE_SHA = "ab" * 32
COMMIT = "0123456789abcdef0123456789abcdef01234567"
BODY = {
    "schema": "sf.release-info.v1",
    "project": "sample-app",
    "version": "1.2.3",
    "commit": COMMIT,
    "kit_sha256": "cd" * 32,
    "bundle_sha256": BUNDLE_SHA,
    "built_at": "2027-02-12T10:30:00+09:00",
}


class ReleaseInfoTests(TestCase):
    def _path(self, content: bytes | None) -> Path:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "release.json"
        if content is not None:
            path.write_bytes(content)
        return path

    def test_valid_file_returns_fields(self) -> None:
        """T-28: 정상 파일은 version·commit·bundle_sha256 등을 돌려준다."""
        info = release_info(self._path(json.dumps(BODY).encode("utf-8")))
        self.assertEqual(info["version"], "1.2.3")
        self.assertEqual(info["commit"], COMMIT)
        self.assertEqual(info["bundle_sha256"], BUNDLE_SHA)
        self.assertEqual(info["schema"], "sf.release-info.v1")

    def test_file_with_utf8_bom_is_read(self) -> None:
        """T-28: PowerShell 이 BOM 을 붙여 써도 읽는다."""
        raw = b"\xef\xbb\xbf" + json.dumps(BODY, ensure_ascii=False).encode("utf-8")
        self.assertEqual(release_info(self._path(raw))["bundle_sha256"], BUNDLE_SHA)

    def test_missing_file_gives_empty_dict(self) -> None:
        """T-28: 파일이 없으면(개발 환경·묶음 아님) 빈 dict."""
        self.assertEqual(release_info(self._path(None)), {})

    def test_broken_json_gives_empty_dict(self) -> None:
        """T-28: JSON 이 깨졌으면 예외 없이 빈 dict."""
        for raw in ("{깨진 json".encode(), b"", b"\xff\xfe\x00", b"[1, 2]", b"null"):
            with self.subTest(raw=raw):
                self.assertEqual(release_info(self._path(raw)), {})

    def test_other_schema_gives_empty_dict(self) -> None:
        """T-28: schema 가 다르거나 없으면 빈 dict."""
        for schema in ("sf.release-info.v2", "", None):
            with self.subTest(schema=schema):
                body = {**BODY, "schema": schema}
                self.assertEqual(release_info(self._path(json.dumps(body).encode())), {})
        without = {k: v for k, v in BODY.items() if k != "schema"}
        self.assertEqual(release_info(self._path(json.dumps(without).encode())), {})

    def test_directory_instead_of_file_gives_empty_dict(self) -> None:
        """T-28: 경로가 폴더여도 앱은 뜬다."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.assertEqual(release_info(Path(folder.name)), {})


class SettingsWiringTests(TestCase):
    def test_base_settings_keep_empty_build_values(self) -> None:
        """T-28: 개발 설정(base)은 빌드 값을 비워 둔다. 덮어쓰기는 packaged 만 한다."""
        self.assertEqual(base.COMMIT_SHA, "")
        self.assertEqual(base.BUNDLE_SHA256, "")

    def test_packaged_settings_overwrite_build_values_from_release_json(self) -> None:
        """T-28: packaged.py 가 release_info(REPO_DIR/packaging/release.json)로 APP_VERSION·
        COMMIT_SHA·BUNDLE_SHA256 을 덮는다 (설정 모듈 재로딩은 데이터 폴더를 만들어 읽어서 확인)."""
        text = (SETTINGS / "packaged.py").read_text(encoding="utf-8")
        self.assertIn("release_info", text)
        self.assertRegex(text, r"release\.json")
        for name in ("APP_VERSION", "COMMIT_SHA", "BUNDLE_SHA256"):
            self.assertTrue(re.search(rf"^\s*{name}\s*=", text, flags=re.M), name)

    def test_dev_settings_do_not_read_release_json(self) -> None:
        """T-28: 개발 설정은 release.json 을 읽지 않는다."""
        self.assertNotIn("release.json", (SETTINGS / "dev.py").read_text(encoding="utf-8"))
