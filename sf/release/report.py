"""증거 요약 보고서 summary.html (T-29, F-10, AC-10.3, WF-F09). 순수 함수다.

외부 주소를 부르지 않는 파일 하나다. 스크립트가 없어도 모든 내용이 보이고, 인쇄하면 탭이 차례로
펼쳐진다. 값은 모두 이스케이프한다.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from html import escape
from typing import Any

from sf.release.domain import Component
from sf.release.trace import VERDICT_TEXT, Trace, TraceRow

SECURITY_CHECK, STRUCTURE_CHECK = 7, 5
STAGE_TEXT = {"domain": "도메인정의서", "prd": "PRD", "scenario": "사용자 시나리오",
              "wireframe": "와이어프레임", "architecture": "아키텍처", "erd": "ERD",
              "swagger": "스웨거", "plan": "실행계획", "backend": "백엔드 마감",
              "final": "최종"}  # fmt: skip
_WORDS = {"pass": "통과", "fail": "실패", "warn": "주의", "skipped": "건너뜀",
          "approved": "승인", "rejected": "반려", "allowed": "허용", "conditional": "조건부",
          "unknown": "불명", "forbidden": "금지", "wheel": "라이브러리", "font": "글꼴",
          "static_asset": "화면 자원", "generated_code": "생성 코드", "runtime": "실행",
          "build": "빌드", "gate": "검사", "agent": "에이전트", "human": "사람 작성",
          "A": "추가", "M": "수정", "D": "삭제"}  # fmt: skip
_GATES = {"backend": "백엔드 마감", "e2e": "E2E", "build": "Windows 빌드"}

_CSS = """
:root{--ink:#1c2530;--soft:#5b6673;--line:#d5dbe2;--head:#f1f4f7;--accent:#1d5b8f;
--good:#1e6b41;--bad:#a92d22}
*{box-sizing:border-box}
body{margin:0 auto;max-width:1240px;padding:28px 24px 48px;color:var(--ink);background:#fff;
font:15px/1.6 "Malgun Gothic","Apple SD Gothic Neo","Noto Sans KR",sans-serif}
h1{font-size:24px;line-height:1.35;margin:0}h2{font-size:18px;margin:0 0 12px}
h3{font-size:15px;margin:20px 0 6px}
.sub{color:var(--soft);margin:4px 0 20px}.sub b{color:var(--good)}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(250px,1fr));gap:12px;
margin:0 0 24px}
.card{border:1px solid var(--line);border-radius:6px;padding:12px 16px}
.card dt{color:var(--soft);font-size:13px}.card dd{margin:0 0 4px;font-size:18px;font-weight:700}
.open{border:1px solid var(--line);border-radius:6px;padding:14px 18px;margin:0 0 24px}
.open ul{margin:0;padding-left:20px}
.tabs{display:none;flex-wrap:wrap;gap:4px;border-bottom:1px solid var(--line);margin:0 0 16px}
.js .tabs{display:flex}
.tabs button{font:inherit;color:var(--soft);background:none;border:0;
border-bottom:3px solid transparent;padding:8px 14px;cursor:pointer}
.tabs button[aria-selected=true]{color:var(--accent);border-color:var(--accent);font-weight:700}
.panel{margin:0 0 32px}.js .panel{display:none}.js .panel.on{display:block}
.find{display:none;gap:12px;margin:0 0 12px}.js .find{display:flex}
.find input,.find select{font:inherit;padding:4px 8px;border:1px solid var(--line);
border-radius:4px;margin-left:6px}
.wide{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:13px}
th,td{border:1px solid var(--line);padding:6px 8px;text-align:left;vertical-align:top;
overflow-wrap:anywhere}
th{background:var(--head);white-space:nowrap}
.id{white-space:nowrap}.bad{color:var(--bad);font-weight:700}.good{color:var(--good)}
details summary{cursor:pointer}
footer{border-top:1px solid var(--line);padding-top:12px;color:var(--soft)}
a{color:var(--accent)}
@media print{@page{size:A4 landscape;margin:12mm}
body{max-width:none;padding:0;font-size:11px}table{font-size:9px}
.js .tabs,.js .find{display:none}.js .panel{display:block}.panel{break-before:page}
tr[hidden]{display:table-row!important}tr{break-inside:avoid}thead{display:table-header-group}
.wide{overflow:visible}}
"""
_JS = """
(function(){
var d=document,t=[].slice.call(d.querySelectorAll('.tabs button')),
p=[].slice.call(d.querySelectorAll('.panel'));
d.documentElement.classList.add('js');
function show(n){
t.forEach(function(b,i){b.setAttribute('aria-selected',i===n);b.tabIndex=i===n?0:-1});
p.forEach(function(s,i){s.classList.toggle('on',i===n)})}
t.forEach(function(b,i){b.addEventListener('click',function(){show(i)});
b.addEventListener('keydown',function(e){var s={ArrowRight:1,ArrowLeft:-1}[e.key];
if(s){var n=(i+s+t.length)%t.length;show(n);t[n].focus()}})});
var q=d.getElementById('q'),f=d.getElementById('f'),
r=[].slice.call(d.querySelectorAll('#trace tbody tr'));
function find(){var w=q.value.trim().toLowerCase();r.forEach(function(x){
x.hidden=(w&&x.textContent.toLowerCase().indexOf(w)<0)||(f.value&&x.dataset.v!==f.value)})}
q.addEventListener('input',find);f.addEventListener('change',find);show(0);
window.addEventListener('beforeprint',function(){
[].forEach.call(d.querySelectorAll('details:not(#trace details)'),
function(x){x.open=true})})})();
"""


@dataclass(frozen=True)
class Report:
    """보고서에 넣을 값. gates·approvals·commits·reproduction·diff 는 같은 이름의 JSON 과 같다."""

    project: str
    version: str
    date: str
    commit: str
    trace: Trace
    coverage: float | None
    approved_stages: Sequence[str]
    gates: Sequence[Mapping[str, Any]]
    approvals: Sequence[Mapping[str, Any]]
    commits: Sequence[Mapping[str, str]]
    components: Sequence[Component]
    reproduction: Mapping[str, Any]
    diff: Mapping[str, Any] | None
    unresolved: Sequence[tuple[str, Sequence[str]]]


def local_time(moment: str) -> str:
    """공장 DB 의 시각(ISO 8601)을 이 PC 의 시간대로 `YYYY-MM-DD HH:MM`."""
    return datetime.fromisoformat(moment).astimezone().strftime("%Y-%m-%d %H:%M")


def _e(value: object) -> str:
    return "-" if value is None or value == "" else escape(str(value))


def _word(value: object) -> str:
    text = _e(_WORDS.get(str(value), value))
    kind = {"fail": "bad", "forbidden": "bad", "rejected": "bad", "pass": "good"}.get(str(value))
    return f'<span class="{kind}">{text}</span>' if kind else text


def _table(heads: Sequence[str], rows: Iterable[Sequence[str]], empty: str = "없음") -> str:
    """칸은 이미 이스케이프한 HTML 이다."""
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in rows)
    if not body:
        return f"<p>{_e(empty)}</p>"
    head = "".join(f"<th>{_e(h)}</th>" for h in heads)
    return (f'<div class="wide"><table><thead><tr>{head}</tr></thead>'
            f"<tbody>{body}</tbody></table></div>")  # fmt: skip


def _list(values: Iterable[str], shown: int = 6) -> str:
    """긴 목록은 앞의 몇 개만 보이고 나머지는 접는다 (인쇄할 때 추적표 밖의 것은 펼친다)."""
    cells = [_e(v) for v in values]
    if len(cells) <= shown:
        return "<br>".join(cells) or "-"
    return (f"{'<br>'.join(cells[:shown])}<details><summary>외 {len(cells) - shown}개</summary>"
            f"{'<br>'.join(cells[shown:])}</details>")  # fmt: skip


def _trace_row(row: TraceRow) -> str:
    links = [", ".join(ids) for ids in (row.us, (*row.sc, *row.wf), row.api, row.ent)]
    cells = "".join(f'<td class="id">{_e(v)}</td>' for v in (row.br, row.fr))
    cells += "".join(f"<td>{_e(v)}</td>" for v in links)
    cells += f"<td>{_list(row.code)}</td><td>{_list(row.tests)}</td>"
    kind = {VERDICT_TEXT["pass"]: "good", VERDICT_TEXT["fail"]: "bad"}.get(row.verdict, "")
    cells += f'<td class="id {kind}">{_e(row.verdict)}</td>'
    return f'<tr data-v="{_e(row.verdict)}">{cells}</tr>'


def _trace_panel(report: Report) -> str:
    heads = ("BR", "FR", "US", "시나리오·화면", "API", "ENT", "코드", "시험", "판정")
    head = "".join(f"<th>{h}</th>" for h in heads)
    options = "".join(f'<option value="{v}">{v}</option>' for v in VERDICT_TEXT.values())
    titles = _table(("ID", "이름"), ((_e(i.key), _e(i.title)) for i in report.trace.items
                                     if i.kind in ("FR", "BR")))  # fmt: skip
    return (
        '<div class="find"><label>검색<input id="q" type="search"></label>'
        f'<label>필터<select id="f"><option value="">전체</option>{options}</select></label></div>'
        f'<div class="wide"><table id="trace"><thead><tr>{head}</tr></thead><tbody>'
        + "".join(_trace_row(r) for r in report.trace.rows)
        + "</tbody></table></div><p>접힌 코드 위치와 시험의 전체 목록은 traceability.xlsx 에 "
        "있습니다.</p><h3>요구사항과 업무 규칙</h3>" + titles
    )  # fmt: skip


def _gates_panel(report: Report) -> str:
    parts = []
    for gate in report.gates:
        name = _GATES.get(gate["gate"], gate["gate"])
        parts.append(f"<h3>{_e(name)} 관문 · {_e(gate['run'])} · 커밋 {_e(gate['commit'][:7])} · "
                     f"{_e(gate['finished_at'])}</h3>")  # fmt: skip
        parts.append(_table(
            ("번호", "검사", "도구", "판정", "지표"),
            ((_e(c["no"]), _e(c["name"]), _e(f"{c['tool']} {c['tool_version']}"),
              _word(c["verdict"]), _e(c["metric"])) for c in gate["checks"]),
        ))  # fmt: skip
    return "".join(parts) or "<p>기록 없음</p>"


def _approvals_panel(report: Report) -> str:
    rows = ((_e(STAGE_TEXT.get(a["stage"], a["stage"])), _word(a["decision"]), _e(a["approver"]),
             _e(local_time(a["decided_at"])), _e(a["target"]), _e(a["comment"]),
             "유효" if a["valid"] else "무효") for a in report.approvals)  # fmt: skip
    parts = [_table(("단계", "결정", "승인자", "시각", "대상", "의견", "상태"), rows)]
    for a in report.approvals:
        if a["items"]:
            stage = STAGE_TEXT.get(a["stage"], a["stage"])
            parts.append(f"<h3>{_e(stage)} 수동 확인 항목 · {_e(local_time(a['decided_at']))}</h3>")
            parts.append(_table(("번호", "항목", "결과", "의견"),
                                ((_e(i["no"]), _e(i["text"]), _word(i["result"]),
                                  _e(i["comment"])) for i in a["items"])))  # fmt: skip
    parts.append("<h3>커밋과 작성자</h3>")
    parts.append(_table(("커밋", "날짜", "제목", "작성"),
                        ((_e(c["sha"][:7]), _e(c["date"][:10]), _e(c["subject"]),
                          _word(c["author_kind"])) for c in report.commits)))  # fmt: skip
    return "".join(parts)


def _licenses_panel(report: Report) -> str:
    return _table(
        ("이름", "버전", "라이선스", "종류", "쓰임", "판정", "승인자"),
        ((_e(c.name), _e(c.version), _e(c.license), _word(c.source), _word(c.use),
          _word(c.verdict), _e(c.approved_by)) for c in report.components),
    )  # fmt: skip


def _reproduction_panel(report: Report) -> str:
    facts = report.reproduction
    names = {"commit": "커밋", "python": "Python", "kit_sha256": "빌드 묶음 해시",
             "package_sha256": "패키지 해시", "bundle_sha256": "반입 묶음 해시"}  # fmt: skip
    return "".join((
        _table(("항목", "값"), ((_e(text), _e(facts[key])) for key, text in names.items())),
        "<h3>명세 문서</h3>",
        _table(("파일", "판", "해시"),
               ((_e(d["path"]), _e(d["version"]), _e(d["sha256"])) for d in facts["documents"])),
        "<h3>모델</h3>",
        _table(("이름", "해시", "양자화", "문맥", "라이선스"),
               ((_e(m["name"]), _e(m["hash"]), _e(m["quantization"]), _e(m["context_length"]),
                 _e(m["license"])) for m in facts["models"])),
        f"<h3>프롬프트 판</h3><p>{_e(', '.join(facts['prompt_versions']))}</p>",
        "<h3>도구</h3>",
        _table(("도구", "버전"), ((_e(t["name"]), _e(t["version"])) for t in facts["tools"])),
    ))  # fmt: skip


def _diff_panel(report: Report) -> str:
    diff = report.diff
    if diff is None:
        return "<p>이전 릴리스의 증거 묶음이 없습니다.</p>"
    titles = {i.key: i.title for i in report.trace.items}
    words = {"added": "추가", "removed": "삭제", "changed": "수정"}
    items = [(_e(words[how]), _e(key), _e(titles.get(key)))
             for how in words for key in diff["items"][how]]  # fmt: skip
    tests = [(_e(words[how]), _e(t["id"]), _word(t["before"]), _word(t["after"]))
             for how in words for t in diff["tests"][how]]  # fmt: skip
    return "".join((
        f"<p>{_e(diff['from'])} → {_e(diff['to'])}. 이번 릴리스의 시험은 모두 다시 돌렸습니다.</p>",
        "<h3>바뀐 명세 항목</h3>", _table(("변경", "ID", "이름"), items),
        "<h3>바뀐 시험과 판정</h3>", _table(("변경", "시험", "이전", "이번"), tests),
        "<h3>바뀐 파일</h3>", _table(("변경", "경로"), ((_word(f["status"]), _e(f["path"]))
                                                       for f in diff["files"])),
    ))  # fmt: skip


def _violations(report: Report, number: int) -> str:
    """그 검사를 한 관문이 모두 통과했으면 0. 돈 기록이 없으면 지어내지 않고 기록 없음."""
    found = [c["verdict"] for g in report.gates for c in g["checks"] if c["no"] == number]
    if not found:
        return "기록 없음"
    return "0" if set(found) == {"pass"} else "확인 필요"


def _cards(report: Report) -> str:
    trace = report.trace
    total, tests = trace.requirements, trace.tests
    percent = 100 * (total - len(trace.unreached)) // total if total else 0
    passed = sum(1 for t in tests if t.verdict == "pass")
    coverage = "측정 없음" if report.coverage is None else f"{report.coverage:g}%"
    forbidden = sum(1 for c in report.components if c.verdict == "forbidden")
    human = sum(1 for c in report.commits if c["author_kind"] == "human")
    cards = (
        (("요구사항", str(total)), ("추적", f"{percent}%")),
        (("테스트", f"{passed} 통과"), ("커버리지", coverage)),
        (("보안 높음", _violations(report, SECURITY_CHECK)), ("라이선스 금지", str(forbidden)),
         ("구조 규칙 위반", _violations(report, STRUCTURE_CHECK))),
        (("승인", f"{len(report.approved_stages)}단계 완료"), ("사람 작성 커밋", str(human))),
    )  # fmt: skip
    return "".join(
        '<dl class="card">' + "".join(f"<dt>{k}</dt><dd>{_e(v)}</dd>" for k, v in card) + "</dl>"
        for card in cards
    )


def _unresolved(report: Report) -> str:
    groups = [f"<li>{_e(title)} ({len(rows)})<br>{_list(rows, 3)}</li>"
              for title, rows in report.unresolved if rows]  # fmt: skip
    body = f"<ul>{''.join(groups)}</ul>" if groups else "<p>없음</p>"
    return f'<section class="open"><h2>미해결 사항</h2>{body}</section>'


def report_html(report: Report) -> str:
    """summary.html 전체."""
    panels = (("추적표", _trace_panel), ("관문", _gates_panel), ("승인", _approvals_panel),
              ("라이선스·SBOM", _licenses_panel), ("재현 정보", _reproduction_panel),
              ("이전 버전과 차이", _diff_panel))  # fmt: skip
    tabs = "".join(
        f'<button type="button" role="tab" id="t{n}" aria-controls="p{n}">{name}</button>'
        for n, (name, _) in enumerate(panels)
    )
    sections = "".join(
        f'<section class="panel" role="tabpanel" id="p{n}" aria-labelledby="t{n}">'
        f"<h2>{name}</h2>{draw(report)}</section>" for n, (name, draw) in enumerate(panels)
    )  # fmt: skip
    title = f"증거 요약 · {_e(report.project)} {_e(report.version)}"
    links = " · ".join(f'<a href="{name}">{name}</a>' for name in (
        "traceability.xlsx", "junit/backend.xml", "junit/e2e.xml", "analysis/checks.json",
        "sbom.cdx.json", "approvals.json", "SHA256SUMS"))  # fmt: skip
    return (
        '<!DOCTYPE html>\n<html lang="ko"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
        "style-src 'unsafe-inline'; script-src 'unsafe-inline'\">"
        f"<title>{title}</title><style>{_CSS}</style></head><body>"
        f'<header><h1>{title}</h1><p class="sub">{_e(report.date)} · 커밋 '
        f"{_e(report.commit[:7])} · <b>반입 가능</b></p></header>"
        f'<div class="cards">{_cards(report)}</div>{_unresolved(report)}'
        f'<div class="tabs" role="tablist">{tabs}</div>{sections}'
        f"<footer>원본: {links}</footer><script>{_JS}</script></body></html>\n"
    )
