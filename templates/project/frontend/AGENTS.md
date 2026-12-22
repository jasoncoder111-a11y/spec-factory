# {{project}} 화면 지시

루트 `AGENTS.md`를 먼저 따른다. 오버엔지니어링 금지. 이슈와 지침에 있는 기능만 정확하게 구현한다.

- 화면은 Django 템플릿 + htmx로 만든다. Node 빌드 도구는 쓰지 않는다.
- 외부 주소를 참조하지 않는다. CDN 금지. htmx·CSS·글꼴은 `static/`에 파일로 포함한다.
- 템플릿은 `<앱>/<화면>.html`, htmx 부분 화면은 `_` 접두어를 붙인다.
- 템플릿 안에 업무 규칙을 두지 않는다. 렌더링은 views만 한다.
- 사용자 문구는 한국어 존댓말 한 가지로 통일한다.
- 모든 대화와 보고는 한국어로 한다.

## 화면 모양 (공통 디자인)

모양은 `static/css/app.css`, 공통 동작은 `static/js/app.js`가 맡는다. 템플릿에는 의미 있는 HTML만 쓴다.

- `base.html`의 `<head>`에서 `vendor/pretendard/pretendard.css`, `vendor/htmx/htmx.min.js`(defer), `css/app.css`, `js/app.js`(defer)를 이 순서로 읽는다. 인라인 `<style>`과 `style=` 속성은 쓰지 않는다.
- 주 메뉴는 `<header>` 안 `<nav aria-label="주 메뉴">`에 두고, 지금 화면의 링크에 `aria-current="page"`를 붙인다.
- 클래스는 아래 보조 클래스만 쓴다. 새 클래스를 만들지 않는다.
  - 단추 줄: `<p class="actions">`, 그 안의 주 동작 단추에 `primary`.
  - 상태 표시: `<span class="badge">`에 `ok`·`warn`·`danger`·`info` 중 하나.
  - 표 열: `<th>`와 `<td>`에 같은 클래스를 붙인다. `code`(관리번호·코드, 왼쪽), `date`(날짜·시각, 가운데), `num`(수량·건수, 오른쪽), `state`(상태 표시, 가운데), `act`(동작 단추, 가운데), `wide`(남는 폭을 받는 글 열, 표마다 하나). 클래스가 없는 열은 왼쪽 정렬 글 열이다.
  - 그 밖: `error`, `empty`, `muted`, `disabled`.
- 입력 폼은 `<p>` 하나에 `<label>` 하나와 입력 하나, 오류는 그 아래 `<span class="error">`로 둔다. 값만 보여 주는 줄은 `<p><strong>제목</strong> <span>값</span></p>`로 쓴다. 단추 줄은 폼의 마지막 `<p>`다.
- htmx로 여는 입력 폼에는 `hx-post`와 `aria-label`(폼 제목)을 붙인다. 제목은 `aria-label`로 그려진다.
- 오류 알림은 `role="alert"`, 안내는 `role="status"`를 붙인다.
- 색·간격을 바꿔야 하면 `app.css` 맨 위 변수만 고친다.
