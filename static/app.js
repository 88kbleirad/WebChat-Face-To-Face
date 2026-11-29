/* Giao diện dùng chung: chọn theme, badge (lời mời + tin chưa đọc), heartbeat online.
   Không dùng thư viện ngoài để chạy được offline. */
(function () {
  "use strict";

  // ---------- Chọn giao diện ----------
  var themeBtn = document.getElementById("theme-btn");
  var themeMenu = document.getElementById("theme-menu");

  function closeMenu() {
    if (themeMenu) themeMenu.hidden = true;
  }

  if (themeBtn && themeMenu) {
    themeBtn.addEventListener("click", function (event) {
      event.stopPropagation();
      themeMenu.hidden = !themeMenu.hidden;
    });

    themeMenu.addEventListener("click", function (event) {
      var item = event.target.closest(".theme-item");
      if (!item) return;
      var name = item.dataset.themeName;
      document.documentElement.dataset.theme = name;
      try {
        localStorage.setItem("webchat-theme", name);
      } catch (e) { /* chế độ riêng tư: chỉ đổi trong phiên này */ }
      closeMenu();
    });

    document.addEventListener("click", closeMenu);
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape") closeMenu();
    });
  }

  // CSRF token cho các request fetch (Flask kiểm tra với mọi POST/PATCH/DELETE)
  window.webchatCsrfToken = function () {
    var meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.content : "";
  };

  // ---------- Xác nhận form bằng data-confirm ----------
  // CSP không cho handler inline (onclick/onsubmit), nên mọi form cần xác nhận chỉ cần
  // thuộc tính data-confirm="câu hỏi"; một listener bắt ở pha capture là đủ.
  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (!form || !form.dataset || !form.dataset.confirm) return;
    if (!window.confirm(form.dataset.confirm)) {
      event.preventDefault();
      event.stopImmediatePropagation();
    }
  }, true);

  // ---------- Badge: lời mời kết bạn + tin nhắn chưa đọc ----------
  var notifBadge = document.getElementById("notif-badge");
  var unreadBadge = document.getElementById("unread-badge");

  function showCount(element, count) {
    if (!element) return;
    if (count > 0) {
      element.textContent = String(count);
      element.hidden = false;
    } else {
      element.hidden = true;
    }
  }

  function refreshBadges() {
    fetch("/api/notifications/count", { headers: { Accept: "application/json" } })
      .then(function (res) { return res.ok ? res.json() : null; })
      .then(function (data) {
        if (!data) return;
        showCount(notifBadge, data.pending);
        showCount(unreadBadge, data.unread);
      })
      .catch(function () { /* mất mạng: giữ nguyên badge cũ */ });
  }

  // Realtime: server đẩy số vừa đổi (`badge` event) -> vẽ ngay, không chờ nhịp 10 giây.
  // Nhịp dưới đây vẫn chạy làm lưới an toàn (mất sự kiện, trang không mở được socket).
  window.webchatApplyBadge = function (data) {
    if (!data) return;
    if (typeof data.pending === "number") showCount(notifBadge, data.pending);
    if (typeof data.unread === "number") showCount(unreadBadge, data.unread);
  };

  // ---------- Heartbeat: giữ "đang hoạt động" đúng ----------
  function beat() {
    fetch("/api/presence", {
      method: "POST",
      headers: { "X-CSRF-Token": window.webchatCsrfToken(), Accept: "application/json" }
    }).catch(function () { /* mất mạng: nhịp sau thử lại */ });
  }

  if (notifBadge || unreadBadge) {
    refreshBadges();
    setInterval(refreshBadges, 10000);
    beat();
    setInterval(beat, 60000);
  }
})();