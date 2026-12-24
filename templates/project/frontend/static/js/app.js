/* 공장 공통 화면 동작 (SpecFactory 템플릿 frontend/static/js/app.js)
 * 1. htmx 요청이 실패하면(4xx·5xx·연결 끊김) 화면 위에 알림을 띄운다. 무응답으로 멈추지 않게.
 * 2. 폼을 보내는 동안 같은 폼의 단추를 막아 두 번 보내지 않게 한다.
 * 3. htmx 로 입력 폼이 열리면 그 폼으로 스크롤하고 첫 입력에 초점을 둔다.
 * 4. data-copy="#선택자" 단추는 그 요소의 글자를 클립보드에 복사한다. 못 쓰면 글자를 선택해 준다.
 */
(function () {
  "use strict";

  function notice(text) {
    var main = document.querySelector("main");
    if (!main) return;
    var box = document.getElementById("request-error");
    if (!box) {
      box = document.createElement("p");
      box.id = "request-error";
      box.setAttribute("role", "alert");
      box.className = "error";
      main.insertBefore(box, main.firstChild);
    }
    box.textContent = text;
    box.scrollIntoView({ block: "nearest" });
  }

  document.addEventListener("htmx:responseError", function (event) {
    var status = event.detail.xhr ? event.detail.xhr.status : 0;
    if (status === 422 || status === 400) return; // 업무 규칙·형식 오류는 서버가 폼 안에 보여 준다
    notice("요청을 처리하지 못했습니다 (응답 " + status + "). 잠시 뒤 다시 시도하거나 화면을 새로 고치세요.");
  });
  document.addEventListener("htmx:sendError", function () {
    notice("서버에 연결할 수 없습니다. 프로그램이 실행 중인지 확인한 뒤 화면을 새로 고치세요.");
  });

  function busy(form, on) {
    if (form) form.setAttribute("aria-busy", on ? "true" : "false");
  }
  document.addEventListener("htmx:beforeRequest", function (event) {
    var elt = event.detail.elt;
    if (elt && elt.tagName === "FORM" && elt.method.toLowerCase() === "post") busy(elt, true);
  });
  document.addEventListener("htmx:afterRequest", function (event) {
    var elt = event.detail.elt;
    if (elt && elt.tagName === "FORM") busy(elt, false);
  });
  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (event.defaultPrevented || form.hasAttribute("hx-post") || form.method.toLowerCase() !== "post") return;
    if (form.getAttribute("aria-busy") === "true") { event.preventDefault(); return; }
    busy(form, true); // 페이지가 바뀌므로 다시 풀 필요 없다
  });
  window.addEventListener("pageshow", function () {
    document.querySelectorAll('form[aria-busy="true"]').forEach(function (form) { busy(form, false); });
  });

  function selectText(target) {
    var range = document.createRange();
    range.selectNodeContents(target);
    var sel = window.getSelection();
    sel.removeAllRanges();
    sel.addRange(range);
  }
  document.addEventListener("click", function (event) {
    var button = event.target.closest ? event.target.closest("[data-copy]") : null;
    if (!button) return;
    var target = document.querySelector(button.getAttribute("data-copy"));
    if (!target) return;
    var status = button.nextElementSibling;
    if (!status || status.getAttribute("role") !== "status") {
      status = document.createElement("span");
      status.setAttribute("role", "status");
      status.className = "empty";
      button.insertAdjacentElement("afterend", status);
    }
    function say(text) { window.setTimeout(function () { status.textContent = text; }, 50); }
    var text = target.textContent.trim();
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(
        function () { say(button.getAttribute("data-copy-done")); },
        function () { selectText(target); say(button.getAttribute("data-copy-fail")); }
      );
    } else {
      selectText(target);
      say(button.getAttribute("data-copy-fail"));
    }
  });

  document.addEventListener("htmx:afterSwap", function (event) {
    var form = event.detail.target && event.detail.target.querySelector("form[hx-post][aria-label]");
    if (!form) return;
    form.scrollIntoView({ block: "start", behavior: "smooth" });
    var first = form.querySelector("[aria-invalid=true], input:not([type=hidden]), select, textarea");
    if (first) first.focus({ preventScroll: true });
  });
})();
