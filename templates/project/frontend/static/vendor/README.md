# 화면 자원 (vendor)

외부 주소(CDN)를 쓰지 않으려고 화면 자원을 파일로 넣어 둔다 (BR-24, AC-17.2). 새 자원은 허용 목록 안에서만, 사람 승인으로만 넣는다 (NFR-08, BR-13).

| 자원 | 버전 | 라이선스 | 파일 |
| --- | --- | --- | --- |
| htmx | 2.0.11 | 0BSD | `htmx/htmx.min.js`, `htmx/LICENSE` |
| Pretendard | 1.3.9 | OFL-1.1 | `pretendard/Pretendard-Regular.woff2`, `pretendard/Pretendard-Bold.woff2`, `pretendard/pretendard.css`, `pretendard/LICENSE` |

템플릿에서는 `{% static 'vendor/htmx/htmx.min.js' %}`, `{% static 'vendor/pretendard/pretendard.css' %}`로 부른다.
