"""Ảnh lỗi: đo thật hai phía bong bóng, khung hẹp và retry bằng pointer."""
import io
import json
import os
from pathlib import Path

import pytest
from PIL import Image

import app as webapp
from conftest import TEST_DB, _admin_connection_scope, be_friends, make_user
from test_image_display import _login, _upload
from test_realtime_browser import _is_poll, _wait_ready, live_server  # noqa: F401

ENGINES = ("chromium", "firefox", "webkit")
WIDTHS = (320, 768, 1280, 375)
SHAPES = (
    ("landscape", 400, 300), ("normal", 300, 200), ("portrait", 300, 2000),
    ("small", 50, 50), ("thin-wide", 4000, 10), ("thin-tall", 10, 4000),
    ("legacy", 300, 200),
)
MEASURE = """(ids) => {
  const rect = n => { const b = n.getBoundingClientRect();
    return {x:b.x,y:b.y,width:b.width,height:b.height,right:b.right,bottom:b.bottom}; };
  const intersection = (a,b) => Math.max(0,Math.min(a.right,b.right)-Math.max(a.x,b.x)) *
    Math.max(0,Math.min(a.bottom,b.bottom)-Math.max(a.y,b.y));
  const doc = document.scrollingElement, messages = document.querySelector('#messages');
  return {documentOverflow:doc.scrollWidth-doc.clientWidth,
    messagesOverflow:messages.scrollWidth-messages.clientWidth,
    items:ids.map(id => {
      const msg=document.querySelector('.msg[data-id="'+id+'"]');
      const img=msg.querySelector('img.msg-image'), box=msg.querySelector('.msg-image-error');
      const result={id,side:msg.classList.contains('msg-me')?'mine':'peer',
        message:rect(msg),image:rect(img),naturalWidth:img.naturalWidth,hidden:img.hidden};
      if (!box) return result;
      const b=rect(box),t=rect(box.querySelector('span')),button=rect(box.querySelector('button'));
      const meta=rect(msg.querySelector('.meta')), actions=rect(msg.querySelector('.msg-actions'));
      return Object.assign(result,{error:b,text:t,button,
        spillX:Math.max(0,b.x-t.x,t.right-b.right,b.x-button.x,button.right-b.right),
        spillY:Math.max(0,b.y-t.y,t.bottom-b.bottom,b.y-button.y,button.bottom-b.bottom),
        buttonMetaOverlap:intersection(button,meta),buttonActionsOverlap:intersection(button,actions),
        textMetaOverlap:intersection(t,meta),textActionsOverlap:intersection(t,actions)});
    })};
}"""


def _open_chat(page, base, peer, polls):
    response = page.goto(f"{base}/chat/{peer}")
    assert response.status == 200 and page.url == f"{base}/chat/{peer}"
    _wait_ready(page, polls)


def _wait_images(page, cases, *, failed):
    for mid in cases:
        message = page.locator(f'.msg[data-id="{mid}"]')
        message.scroll_into_view_if_needed()
        if failed:
            message.locator(".msg-image-error").wait_for(state="visible")
        else:
            page.wait_for_function(
                "id => { const i=document.querySelector('.msg[data-id=\"'+id+'\"] img');"
                "return i && i.complete && i.naturalWidth>0; }", arg=mid,
            )


def _save_evidence(engine, measurements, retries, violations):
    directory = os.getenv("IMAGE_ERROR_EVIDENCE_DIR")
    if directory:
        root = Path(directory)
        root.mkdir(parents=True, exist_ok=True)
        (root / f"{engine}.json").write_text(json.dumps({
            "measurements": measurements, "retries": retries, "violations": violations,
        }, ensure_ascii=False, indent=2), encoding="utf-8")


@pytest.mark.parametrize("engine", ENGINES)
def test_failed_images_fit_reserved_space_and_retry_with_pointer(
    engine, tmp_path, monkeypatch, live_server,
):
    """Tệp thiếu không được đè chữ/nút; ảnh lớn giữ chỗ theo kích thước đã render."""
    root = tmp_path / "uploads"
    monkeypatch.setenv("UPLOAD_DIR", str(root))
    an = make_user("a@example.com", "Người xem A")
    binh = make_user("b@example.com", "Người kia B")
    be_friends(an["id"], binh["id"])
    cases = {}
    for side, email, peer in (("mine", "a@example.com", binh["id"]),
                              ("peer", "b@example.com", an["id"])):
        with webapp.app.test_client() as client:
            assert _login(client, email).status_code == 302
            for name, width, height in SHAPES:
                buffer = io.BytesIO()
                Image.new("RGB", (width, height), (80, 140, 170)).save(buffer, format="PNG")
                response = _upload(client, peer, buffer.getvalue(), name + ".png")
                assert response.status_code == 201, response.get_data(as_text=True)
                mid = response.get_json()["message"]["id"]
                cases[mid] = {"shape": name, "side": side}
                if name == "legacy":
                    with _admin_connection_scope() as conn, conn.cursor() as cursor:
                        cursor.execute(
                            f"UPDATE `{TEST_DB}`.message_attachments SET width=NULL,height=NULL"
                            " WHERE message_id=%s", (mid,),
                        )
    files = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}
    api = pytest.importorskip("playwright.sync_api", exc_type=ImportError)
    measurements, retries, violations = [], [], []
    with api.sync_playwright() as playwright:
        try:
            browser = getattr(playwright, engine).launch()
        except api.Error as exc:
            pytest.skip(f"không mở được {engine}: {exc}")
        try:
            context = browser.new_context(viewport={"width": 1280, "height": 900})
            page = context.new_page()
            polls = []
            page.on("request", lambda req: polls.append(req.url) if _is_poll(req) else None)
            page.goto(live_server + "/login")
            page.fill("input[name=email]", "a@example.com")
            page.fill("input[name=password]", "matkhau123")
            page.click("button[type=submit]")
            page.wait_for_url(live_server + "/", wait_until="load")
            for width in WIDTHS:
                page.set_viewport_size({"width": width, "height": 900})
                for path, data in files.items():
                    path.write_bytes(data)
                _open_chat(page, live_server, binh["id"], polls)
                _wait_images(page, cases, failed=False)
                healthy = page.evaluate(MEASURE, list(cases))
                before = {item["id"]: item for item in healthy["items"]}
                for path in files:
                    path.unlink()
                _open_chat(page, live_server, binh["id"], polls)
                _wait_images(page, cases, failed=True)
                failed = page.evaluate(MEASURE, list(cases))
                assert len(failed["items"]) == len(cases) == 14
                for state in (healthy, failed):
                    for item in state["items"]:
                        item.update(cases[item["id"]])
                measurements.append({"viewport": width, "healthy": healthy, "failed": failed})
                for metric in ("documentOverflow", "messagesOverflow"):
                    if failed[metric] > 0:
                        violations.append((width, metric, failed[metric]))
                for item in failed["items"]:
                    label = (width, item["side"], item["shape"])
                    box, msg = item["error"], item["message"]
                    assert item["hidden"] and item["image"]["width"] == 0
                    for metric in ("spillX", "spillY", "buttonMetaOverlap", "buttonActionsOverlap",
                                   "textMetaOverlap", "textActionsOverlap"):
                        if item[metric] > 0.5:
                            violations.append((*label, metric, round(item[metric], 2)))
                    if box["x"] < msg["x"] - 0.5 or box["right"] > msg["right"] + 0.5:
                        violations.append((*label, "error outside message"))
                    original = before[item["id"]]["image"]
                    if item["shape"] in ("landscape", "normal"):
                        for dimension in ("width", "height"):
                            if abs(box[dimension] - original[dimension]) > 1:
                                violations.append((*label, "reserved " + dimension,
                                                   round(original[dimension], 2), round(box[dimension], 2)))
                directory = os.getenv("IMAGE_ERROR_EVIDENCE_DIR")
                if directory:
                    for side in ("mine", "peer"):
                        for shape in ("small", "landscape", "thin-wide", "thin-tall"):
                            mid = next(mid for mid, case in cases.items()
                                       if case == {"shape": shape, "side": side})
                            message = page.locator(f'.msg[data-id="{mid}"]')
                            if width == 375:
                                message.screenshot(path=str(Path(directory) /
                                    f"{engine}-{width}-{side}-{shape}.png"))
                _save_evidence(engine, measurements, retries, violations)
            # Giữ resize trên cùng DOM: hộp lớn phải co lại theo viewport, không giữ cao desktop.
            page.set_viewport_size({"width": 768, "height": 900})
            page.set_viewport_size({"width": 320, "height": 900})
            resized = page.evaluate(MEASURE, list(cases))
            for item in resized["items"]:
                if cases[item["id"]]["shape"] == "landscape":
                    box = item["error"]
                    if abs(box["height"] - box["width"] * 3 / 4) > 1:
                        violations.append(("resize", cases[item["id"]]["side"], box))
            _save_evidence(engine, measurements, retries, violations)
            assert not violations, f"{engine}: hộp lỗi vi phạm bố cục: {violations}"
            page.set_viewport_size({"width": 375, "height": 900})
            for path, data in files.items():
                path.write_bytes(data)
            for mid, case in cases.items():
                message = page.locator(f'.msg[data-id="{mid}"]')
                message.scroll_into_view_if_needed()
                message.locator(".msg-image-retry").click(timeout=8000)
                page.wait_for_function(
                    "id => { const i=document.querySelector('.msg[data-id=\"'+id+'\"] img');"
                    "return i && !i.hidden && i.complete && i.naturalWidth>0; }", arg=mid,
                )
                assert message.locator(".msg-image-error").count() == 0
                retries.append({**case, "loaded": True})
            _save_evidence(engine, measurements, retries, violations)
        finally:
            browser.close()
