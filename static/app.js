/* Giao diện dùng chung: chọn theme, badge (lời mời + tin chưa đọc), heartbeat online.
   Không dùng thư viện ngoài để chạy được offline. */
(function () {
  "use strict";

  // ---------- Chọn giao diện ----------
  var themeBtn = document.getElementById("theme-btn");
  var themeMenu = document.getElementById("theme-menu");

  function closeMenu() {
    if (themeMenu) themeMenu.hidden = true;
    if (themeBtn) themeBtn.setAttribute("aria-expanded", "false");
  }

  if (themeBtn && themeMenu) {
    themeBtn.addEventListener("click", function (event) {
      event.stopPropagation();
      themeMenu.hidden = !themeMenu.hidden;
      themeBtn.setAttribute("aria-expanded", String(!themeMenu.hidden));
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
      if (event.key === "Escape" && !themeMenu.hidden) {
        closeMenu();
        themeBtn.focus();
      }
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
  // Có hai nơi hiện cùng một số: thanh trên (desktop) và thanh tab đáy (di động), nên
  // chọn theo `data-badge` thay vì theo id — thêm nơi hiển thị mới không phải sửa JS.
  function badgesOf(kind) {
    return document.querySelectorAll('[data-badge="' + kind + '"]');
  }

  function showCount(kind, count) {
    var nodes = badgesOf(kind);
    for (var i = 0; i < nodes.length; i += 1) {
      if (count > 0) {
        nodes[i].textContent = String(count);
        nodes[i].hidden = false;
      } else {
        nodes[i].hidden = true;
      }
    }
  }

  function refreshBadges() {
    fetch("/api/notifications/count", { headers: { Accept: "application/json" } })
      .then(function (res) { return res.ok ? res.json() : null; })
      .then(function (data) {
        if (!data) return;
        showCount("pending", data.pending);
        showCount("unread", data.unread);
      })
      .catch(function () { /* mất mạng: giữ nguyên badge cũ */ });
  }

  // Realtime: server đẩy số vừa đổi (`badge` event) -> vẽ ngay, không chờ nhịp 10 giây.
  // Nhịp dưới đây vẫn chạy làm lưới an toàn (mất sự kiện, trang không mở được socket).
  window.webchatApplyBadge = function (data) {
    if (!data) return;
    if (typeof data.pending === "number") showCount("pending", data.pending);
    if (typeof data.unread === "number") showCount("unread", data.unread);
  };

  // ---------- Heartbeat: giữ "đang hoạt động" đúng ----------
  function beat() {
    fetch("/api/presence", {
      method: "POST",
      headers: { "X-CSRF-Token": window.webchatCsrfToken(), Accept: "application/json" }
    }).catch(function () { /* mất mạng: nhịp sau thử lại */ });
  }

  if (badgesOf("pending").length || badgesOf("unread").length) {
    refreshBadges();
    setInterval(refreshBadges, 10000);
    beat();
    setInterval(beat, 60000);
  }

  // Thanh tab có thể cao hơn khi tên mục xuống dòng hoặc có vùng an toàn của máy.
  var tabbar = document.querySelector(".tabbar");
  if (tabbar && window.ResizeObserver) {
    new ResizeObserver(function () {
      var height = tabbar.getBoundingClientRect().height;
      if (height > 0) document.body.style.setProperty("--tabbar-height", height + "px");
    }).observe(tabbar);
  }

  // ---------- Mất mạng: thanh báo + giữ nhịp tim ----------
  // Trạng thái "đang gửi dở" đã có trong trang chat (bong bóng lỗi + nút Thử lại); ở đây
  // chỉ nói cho người dùng biết VÌ SAO, và tự gỡ khi mạng trở lại.
  var offlineBanner = document.getElementById("offline-banner");

  function showOffline(isOffline) {
    if (!offlineBanner) return;
    offlineBanner.hidden = !isOffline;
  }

  if (offlineBanner) {
    showOffline(navigator.onLine === false);
    window.addEventListener("offline", function () { showOffline(true); });
    window.addEventListener("online", function () {
      showOffline(false);
      refreshBadges();
    });
  }

  // ---------- Ảnh đính kèm: xem lớn (lightbox), ảnh lỗi + thử lại ----------
  // Không dùng handler inline: CSP chỉ cho script ngoài + nonce, nên mọi thứ ở đây bắt bằng
  // delegation (click/keydown trên document) và listener 'error' ở pha capture.
  var lightbox = null;       // lớp phủ đang mở
  var lightboxOrigin = null; // ảnh đã mở lớp phủ (để trả focus về khi đóng)

  // Ảnh nhỏ hơn 24 px mỗi cạnh (1×1, 10×10, 23×23 …) không phải mục bấm được: không gắn
  // `role=button`/`tabindex`, không con trỏ zoom, bấm vào cũng không mở lightbox. Hộp ảnh vẫn
  // giữ đúng kích thước hiển thị `display_*` của server (không phóng to).
  var ZOOM_MIN_PX = 24;

  function isZoomable(img) {
    var size = imageReservedSize(img);
    return size.width >= ZOOM_MIN_PX && size.height >= ZOOM_MIN_PX;
  }

  function imageReservedSize(img) {
    var width = parseInt(img.getAttribute("width") || "0", 10);
    var height = parseInt(img.getAttribute("height") || "0", 10);
    if (width >= 1 && height >= 1) return { width: width, height: height };
    var box = img.getBoundingClientRect();
    var measuredWidth = Math.round(box.width);
    var measuredHeight = Math.round(box.height);
    if (measuredWidth >= 160 && measuredHeight >= 60) {
      return { width: measuredWidth, height: measuredHeight };
    }
    // Ảnh cũ chưa có kích thước trong DB: chưa từng vẽ được nên không biết tỉ lệ — dùng hộp
    // mặc định thay vì để hộp co lại thành dải chữ alt ~216×23.
    return { width: 240, height: 180 };
  }

  function markImageFailed(img) {
    if (img.dataset.imageFailed === "1") return;
    img.dataset.imageFailed = "1";
    var size = imageReservedSize(img); // đo TRƯỚC khi ẩn ảnh
    var box = document.createElement("div");
    box.className = "msg-image-error";
    // Hộp nhỏ cần đủ chỗ cho thông báo/nút; tỉ lệ giúp chiều cao co theo khung hẹp.
    var width = Math.max(size.width, 160);
    box.style.width = width + "px";
    box.style.aspectRatio = width + " / " + size.height;
    box.setAttribute("role", "status");
    var text = document.createElement("span");
    text.className = "msg-image-error-text";
    text.textContent = "Không tải được ảnh";
    var retry = document.createElement("button");
    retry.type = "button";
    retry.className = "mini msg-image-retry";
    retry.tabIndex = img.closest('#bubbles[role="list"]') ? -1 : 0;
    retry.textContent = "Thử lại";
    retry.addEventListener("click", function () { retryImage(img, box); });
    box.append(text, retry);
    img.hidden = true;
    img.style.display = "none"; // .msg-image có display:block nên phải tắt hẳn bằng style
    img.after(box);
  }

  function retryImage(img, box) {
    var base = img.dataset.imageSrc || img.getAttribute("src") || "";
    img.dataset.imageSrc = base;
    var attempt = (parseInt(img.dataset.imageAttempt || "0", 10) || 0) + 1;
    img.dataset.imageAttempt = String(attempt);
    delete img.dataset.imageFailed;
    img.hidden = false;
    img.style.display = "";
    box.remove();
    // Thêm tham số để trình duyệt chắc chắn gửi lại request (URL cũ có thể đã hỏng trong cache).
    img.src = base + (base.indexOf("?") === -1 ? "?" : "&") + "retry=" + attempt;
  }

  function closeLightbox() {
    if (!lightbox) return;
    document.removeEventListener("keydown", onLightboxKeydown, true);
    lightbox.remove();
    lightbox = null;
    var origin = lightboxOrigin;
    lightboxOrigin = null;
    if (origin && document.contains(origin)) origin.focus();
  }

  function onLightboxKeydown(event) {
    if (!lightbox) return;
    if (event.key === "Escape") {
      event.preventDefault();
      closeLightbox();
      return;
    }
    if (event.key !== "Tab") return;
    // Giữ Tab trong lớp phủ: chỉ có nút đóng và link "Mở ảnh gốc".
    var focusables = lightbox.querySelectorAll("button, a[href]");
    if (!focusables.length) return;
    var first = focusables[0];
    var last = focusables[focusables.length - 1];
    var active = document.activeElement;
    if (event.shiftKey && (active === first || !lightbox.contains(active))) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && (active === last || !lightbox.contains(active))) {
      event.preventDefault();
      first.focus();
    }
  }

  function openLightbox(img) {
    if (lightbox || img.hidden || img.dataset.imageFailed === "1") return;
    var src = img.currentSrc || img.src;
    if (!src) return;
    var overlay = document.createElement("div");
    overlay.className = "lightbox";
    overlay.setAttribute("role", "dialog");
    overlay.setAttribute("aria-modal", "true");
    overlay.setAttribute("aria-label", "Xem ảnh đính kèm");

    var big = document.createElement("img");
    big.className = "lightbox-img";
    big.alt = img.alt || "Ảnh đính kèm";
    big.src = src;

    var close = document.createElement("button");
    close.type = "button";
    close.className = "lightbox-close";
    close.setAttribute("aria-label", "Đóng ảnh");
    close.textContent = "✕";

    var open = document.createElement("a");
    open.className = "lightbox-open";
    open.href = src;
    open.target = "_blank";
    open.rel = "noopener noreferrer";
    open.textContent = "Mở ảnh gốc";

    overlay.append(big, close, open);
    document.body.append(overlay);
    lightbox = overlay;
    lightboxOrigin = img;
    document.addEventListener("keydown", onLightboxKeydown, true);
    overlay.addEventListener("click", function (event) {
      if (event.target === overlay) closeLightbox(); // bấm nền (không bấm vào ảnh/nút/link)
    });
    close.addEventListener("click", closeLightbox);
    close.focus();
  }

  function decorateImage(img) {
    if (!img || img.dataset.imageDecorated === "1") return;
    img.dataset.imageDecorated = "1";
    img.dataset.imageSrc = img.getAttribute("src") || "";
    if (isZoomable(img)) {
      img.dataset.imageZoom = "1";
      img.classList.add("can-zoom");
      img.tabIndex = img.closest('#bubbles[role="list"]') ? -1 : 0;
      img.setAttribute("role", "button");
      if (!img.getAttribute("aria-label")) img.setAttribute("aria-label", "Xem lớn ảnh đính kèm");
    } else {
      // Ảnh tí hon: giữ nguyên hộp `display_*`, chỉ bỏ hết dấu hiệu "bấm được".
      delete img.dataset.imageZoom;
      img.classList.remove("can-zoom");
      img.removeAttribute("tabindex");
      img.removeAttribute("role");
      img.removeAttribute("aria-label");
    }
    // Ảnh có thể đã lỗi TRƯỚC khi script này chạy: sự kiện 'error' đã trôi qua, nên kiểm trạng thái.
    if (img.complete && img.naturalWidth === 0) markImageFailed(img);
  }

  function decorateImages(root) {
    var scope = root || document;
    if (scope.querySelectorAll) {
      var images = scope.querySelectorAll("img.msg-image");
      for (var i = 0; i < images.length; i += 1) decorateImage(images[i]);
    }
  }

  // 'error' của <img> không nổi bọt: bắt ở pha capture.
  document.addEventListener("error", function (event) {
    var target = event.target;
    if (target && target.tagName === "IMG" && target.classList.contains("msg-image")) {
      markImageFailed(target);
    }
  }, true);

  document.addEventListener("click", function (event) {
    var target = event.target;
    if (!target || target.tagName !== "IMG" || !target.classList.contains("msg-image")) return;
    if (target.dataset.imageZoom !== "1") return;
    openLightbox(target);
  });

  document.addEventListener("keydown", function (event) {
    if (event.key !== "Enter" && event.key !== " ") return;
    var target = event.target;
    if (!target || target.tagName !== "IMG" || !target.classList.contains("msg-image")) return;
    if (target.dataset.imageZoom !== "1") return;
    event.preventDefault();
    openLightbox(target);
  });

  decorateImages(document);
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", function () { decorateImages(document); });
  }
  var bubbles = document.getElementById("bubbles");
  if (bubbles && window.MutationObserver) {
    // Tin mới do polling/WebSocket dựng sau khi trang tải: canh ảnh mới để chừa chỗ + bắt lỗi.
    new MutationObserver(function (records) {
      for (var i = 0; i < records.length; i += 1) {
        var added = records[i].addedNodes;
        for (var j = 0; j < added.length; j += 1) {
          var node = added[j];
          if (node.nodeType !== 1) continue;
          if (node.tagName === "IMG" && node.classList.contains("msg-image")) decorateImage(node);
          else decorateImages(node);
        }
      }
    }).observe(bubbles, { childList: true, subtree: true });
  }
})();