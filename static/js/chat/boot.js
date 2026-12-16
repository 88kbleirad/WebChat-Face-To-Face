/* Nối ba tầng lại: sự kiện người dùng -> api (mạng) -> store (trạng thái) -> render (DOM).
 *
 * Đây là chỗ DUY NHẤT biết cả ba. Không có biến toàn cục ẩn: mọi thứ đi qua `view`.
 * Nạp bằng <script type="module"> trong templates/chat.html.
 */

import * as api from "./api.js";
import * as render from "./render.js";
import * as store from "./store.js";

function mount() {
  const dom = render.createDom();
  if (!dom.box || !dom.list || !dom.form) return; // không phải trang chat
  const state = store.createState(dom.box);
  const view = { dom, state };

  /* ------------------------------------------------------------- lỗi & soạn tin -- */

  function fail(text) {
    render.showError(view, text);
  }

  function clearCompose() {
    store.clearCompose(state);
    dom.banner.hidden = true;
    dom.sendBtn.textContent = "Gửi";
  }

  function startReply(node) {
    const text = node.querySelector(".text").textContent;
    state.replyTo = { id: Number(node.dataset.id), text: text.slice(0, 80) };
    state.mode = "send";
    state.editId = null;
    dom.bannerText.textContent = `Đang trả lời: ${state.replyTo.text}`;
    dom.banner.hidden = false;
    dom.input.focus();
  }

  function startEdit(node) {
    const body = node.querySelector(".text").textContent;
    state.mode = "edit";
    state.editId = Number(node.dataset.id);
    state.replyTo = null;
    dom.input.value = body === "Tin nhắn đã bị thu hồi" ? "" : body;
    dom.bannerText.textContent = `Đang sửa tin nhắn #${state.editId}`;
    dom.banner.hidden = false;
    dom.sendBtn.textContent = "Lưu";
    dom.input.focus();
  }

  /* ------------------------------------------------------------------ ghim & thu hồi */

  function doDelete(id) {
    api
      .revokeMessage(state.peerId, id)
      .then((result) => {
        if (result.data.message) render.syncExisting(view, result.data.message);
        else fail(result.data.error || "không thu hồi được tin nhắn");
        if (result.data.pinned) render.renderPinned(view, result.data.pinned);
      })
      .catch((err) => fail(err.message));
  }

  function doPin(node, pinned) {
    api
      .setPin(state.peerId, node.dataset.id, pinned)
      .then((result) => {
        if (!result.ok || !result.data.message) {
          fail(result.data.error || "không đổi được trạng thái ghim");
          return;
        }
        render.syncExisting(view, result.data.message);
        render.renderPinned(view, result.data.pinned);
      })
      .catch((err) => fail(err.message));
  }

  /* -------------------------------------------------------------------- cảm xúc -- */

  // Thả đúng emoji mình đã thả = bỏ cảm xúc (mỗi người một cảm xúc cho mỗi tin)
  function toggleReaction(node, emoji) {
    if (render.myReactionOf(node, state.meId) === emoji) sendReaction(node, "DELETE", null);
    else sendReaction(node, "PUT", emoji);
  }

  function sendReaction(node, method, emoji) {
    const messageId = node.dataset.id;
    const seq = store.nextReactionSeq(state, messageId);
    api
      .setReaction(state.peerId, messageId, method, emoji)
      .then((result) => {
        if (!store.isLatestReaction(state, messageId, seq)) return; // thao tác mới hơn đã đi
        if (!result.ok || !result.data.message) {
          fail(result.data.error || "không thả được cảm xúc");
          return;
        }
        render.syncExisting(view, result.data.message); // vẽ lại bong bóng kèm chip mới
      })
      .catch((err) => {
        if (store.isLatestReaction(state, messageId, seq)) fail(err.message);
      });
  }

  /* ------------------------------------------------------------------ gửi tin ---- */

  function pendingOf(opId) {
    return render.pendingOf(dom.list, opId);
  }

  // Ghép bong bóng "đang gửi" với tin thật do server trả về (đã ghi vào DB)
  function reconcileOp(opId, message) {
    const node = opId ? pendingOf(opId) : null;
    if (node) node.remove();
    if (opId) {
      delete state.pendingOps[opId];
      state.finishedOps[opId] = true; // tin đã lên DOM: phản hồi HTTP muộn về không phải lỗi
      render.clearError(view);
    }
    render.append(view, message);
  }

  function failOp(opId, text) {
    const node = pendingOf(opId);
    if (!node) return;
    node.classList.remove("pending");
    node.classList.add("failed");
    node.querySelector(".state-mark").textContent = `chưa gửi được — ${text}`;
    node.querySelector(".act-retry").hidden = false;
  }

  // Gửi lại đúng thao tác đang lỗi: cùng opId nên không thể sinh tin thứ hai.
  function retryOp(opId) {
    const draft = state.pendingOps[opId];
    if (!draft) return;
    submitOp(opId, draft.body, draft.reply_to);
  }

  // Lấy lại nội dung từ bong bóng lỗi vào ô nhập, GIỮ NGUYÊN mã thao tác: sửa rồi gửi
  // lại vẫn là cùng một thao tác, nên nếu tin đã kịp ghi ở server thì không nhân đôi.
  function restoreDraft(node) {
    const opId = node.dataset.op;
    const draft = state.pendingOps[opId] || { body: node.dataset.draft || "", reply_to: null };
    dom.input.value = draft.body;
    state.resumeOp = { opId, peerId: state.peerId };
    node.remove();
    delete state.pendingOps[opId];
    dom.input.focus();
  }

  function submitOp(opId, body, replyToId) {
    let node = pendingOf(opId);
    if (!node) {
      const empty = document.getElementById("empty-chat");
      if (empty) empty.remove();
      node = render.pendingNode(opId, body);
      dom.list.append(node);
      render.scrollDown(dom.box);
    }
    node.classList.remove("failed");
    node.classList.add("pending");
    node.querySelector(".state-mark").textContent = "đang gửi…";
    node.querySelector(".act-retry").hidden = true;
    state.pendingOps[opId] = { body, reply_to: replyToId };

    const payload = { body, client_op_id: opId };
    if (replyToId) payload.reply_to = replyToId;
    return api
      .sendMessage(state.peerId, payload)
      .then((result) => {
        if (!result.ok || !result.data.message) {
          // Tin đã về qua socket trong lúc chờ phản hồi -> KHÔNG báo lỗi sai.
          if (state.finishedOps[opId]) return;
          const why = result.data.error || "không gửi được tin nhắn";
          failOp(opId, why);
          fail(why);
          return;
        }
        render.clearError(view);
        reconcileOp(opId, result.data.message);
        clearCompose();
      })
      .catch((err) => {
        // Tin đã về qua socket rồi thì phản hồi lỗi/mất không còn ý nghĩa.
        if (state.finishedOps[opId]) return;
        // Mất mạng trước khi có phản hồi: nội dung nằm trong bong bóng lỗi, mã thao tác
        // được giữ nguyên nên "Thử lại" không tạo tin thứ hai.
        failOp(opId, err.message);
        fail(err.message);
      });
  }

  dom.form.addEventListener("submit", (event) => {
    event.preventDefault();
    const body = dom.input.value.trim();
    if (!body) return;

    if (state.mode === "edit" && state.editId) {
      // sửa tin: đường cũ (đã có id), không cần mã thao tác
      const messageId = state.editId;
      dom.input.value = "";
      dom.sendBtn.disabled = true;
      api
        .editMessage(state.peerId, messageId, body)
        .then((result) => {
          if (!result.ok || !result.data.message) {
            fail(result.data.error || "không sửa được tin nhắn");
            return;
          }
          render.syncExisting(view, result.data.message);
          render.clearError(view);
          clearCompose();
        })
        .catch((err) => fail(err.message))
        .then(() => {
          dom.sendBtn.disabled = false;
          dom.input.focus();
        });
      return;
    }

    const opId =
      state.resumeOp && state.resumeOp.peerId === state.peerId ? state.resumeOp.opId : store.newOpId();
    state.resumeOp = null;
    const replyToId = state.replyTo ? state.replyTo.id : null;
    dom.input.value = "";
    dom.sendBtn.disabled = true;
    submitOp(opId, body, replyToId).then(() => {
      dom.sendBtn.disabled = false;
      dom.input.focus();
    });
  });

  /* ------------------------------------------------------------------ gửi ảnh ---- */

  function uploadImage() {
    const file = dom.imageInput.files && dom.imageInput.files[0];
    if (!file) return;
    const data = new FormData();
    data.append("image", file);
    // Giữ nguyên mã thao tác qua các lần thử lại để gửi lại không tạo tin thứ hai.
    if (!state.imageOpId) state.imageOpId = store.newOpId();
    data.append("client_op_id", state.imageOpId);
    dom.imageBtn.disabled = true;
    api
      .uploadImage(state.peerId, data)
      .then((result) => {
        if (!result.ok || !result.data.message) {
          // Giữ nguyên tệp đã chọn + mã thao tác: người dùng bấm gửi lại là gửi lại
          // ĐÚNG thao tác cũ, không sinh tin thứ hai.
          fail(result.data.error || "không gửi được ảnh");
          return;
        }
        render.clearError(view);
        clearCompose();
        render.append(view, result.data.message);
        state.imageOpId = null; // xong thao tác -> lần gửi sau dùng mã mới
      })
      .catch((err) => fail(err.message))
      .then(() => {
        if (!state.imageOpId) dom.imageInput.value = ""; // chỉ xoá lựa chọn khi đã gửi được
        dom.imageBtn.disabled = false;
      });
  }

  if (dom.imageBtn && dom.imageInput) {
    dom.imageBtn.addEventListener("click", () => dom.imageInput.click());
    dom.imageInput.addEventListener("change", uploadImage);
  }

  /* --------------------------------------------------------------- ack "đã nhận" -- */

  function ackDelivered(ids) {
    // Ack "đã nhận" chỉ có nghĩa khi có kênh realtime đang mở; không có socket thì thôi
    // (tin vẫn ở trạng thái "đã gửi" — không tuyên bố điều chưa có bằng chứng).
    if (!ids.length || !state.realtimeReady || !state.socket || !state.socket.connected) return;
    ids.forEach((id) => {
      state.socket.emit("delivered", { peer_id: state.peerId, message_id: id });
    });
  }

  function markRead() {
    if (state.realtimeReady && state.socket && state.socket.connected) {
      state.socket.emit("read", { peer_id: state.peerId });
    } else {
      api.markRead(state.peerId).catch(() => {});
    }
  }

  /* -------------------------------------------------------------- vòng poll ------- */

  function poll() {
    api
      .pollMessages(state.peerId, state.lastId)
      .then((result) => {
        if (result.status === 403) {
          stopPolling();
          fail("Bạn không còn là bạn bè với người này — hãy tải lại trang.");
          return;
        }
        if (!result.ok || !result.data) return;
        const data = result.data;
        let added = 0;
        const fromPeer = [];
        (data.messages || []).forEach((message) => {
          if (appendIncoming(message)) added += 1;
          if (message.sender_id !== state.meId) fromPeer.push(message.id);
        });
        (data.recent || []).forEach((message) => render.syncExisting(view, message));
        render.renderPinned(view, data.pinned);
        ackDelivered(fromPeer); // xác nhận đã nhận cho những tin lấy được qua HTTP
        if (added) api.markRead(state.peerId).catch(() => {});
        render.setTyping(view, data.peer_typing);
        render.setOnline(view, data.peer_online);
        render.applySeen(view, data.peer_last_read_id);
      })
      .catch(() => {
        /* mất mạng: thử lại ở nhịp sau */
      });
  }

  /* Dùng chung cho cả poll và socket: một đường vẽ duy nhất cho tin mới. */
  function appendIncoming(message) {
    const opId =
      message.client_op_id && pendingOf(message.client_op_id) ? message.client_op_id : null;
    const added = render.append(view, message);
    if (opId) reconcileOp(opId, message);
    else if (added && message.sender_id !== state.meId) {
      render.announce(view, `Tin nhắn mới: ${message.attachment ? "Ảnh đính kèm" : message.body}`);
    }
    return added;
  }

  function startPolling() {
    if (state.pollTimer) return;
    poll();
    state.pollTimer = setInterval(poll, store.POLL_MS);
  }

  function stopPolling() {
    if (!state.pollTimer) return;
    clearInterval(state.pollTimer);
    state.pollTimer = null;
  }

  /* ------------------------------------------------------------- realtime --------- */

  // Người kia báo "đang nhập": hiện rồi tự tắt sau 6 giây (đúng cửa sổ is_typing của DB)
  function noteTyping() {
    render.setTyping(view, true);
    clearTimeout(state.typingTimer);
    state.typingTimer = setTimeout(() => render.setTyping(view, false), 6000);
  }

  // Sự kiện realtime -> đúng các hàm vẽ đang dùng, không có đường vẽ thứ hai
  const realtimeEvents = {
    "message:new": (data) => {
      const added = appendIncoming(data.message);
      if (data.message.sender_id !== state.meId) {
        // Ack "đã nhận" ngay khi tin hiện lên máy này — đây là bằng chứng duy nhất cho
        // trạng thái delivered mà người gửi thấy.
        ackDelivered([data.message.id]);
        if (added) markRead();
      }
    },
    // Người kia xác nhận đã nhận tin của mình -> cập nhật bong bóng (thêm "Đã nhận")
    "message:delivered": (data) => render.syncExisting(view, data.message),
    "message:updated": (data) => {
      render.syncExisting(view, data.message);
      if (data.pinned) render.renderPinned(view, data.pinned);
    },
    read: (data) => render.applySeen(view, data.last_read_id),
    typing: (data) => {
      if (data.user_id !== state.meId) noteTyping();
    },
    presence: (data) => {
      if (data.user_id !== state.meId) render.setOnline(view, data.online);
    },
    // Số badge trên thanh điều hướng do server đẩy (dùng chung hàm với trang khác)
    badge: (data) => {
      if (typeof window.webchatApplyBadge === "function") window.webchatApplyBadge(data);
    },
    ready: () => {
      render.setConnection(view, "Đã kết nối trực tiếp");
      // Server đã cho vào room: giờ mới an toàn để tắt vòng poll.
      state.realtimeReady = true;
      poll(); // bắt kịp tin lỡ trong lúc chờ
      stopPolling();
    },
    "conversation:closed": () => {
      state.realtimeReady = false;
      stopPolling();
      if (state.socket) {
        state.socket.disconnect();
        state.socket = null;
      }
      render.setConnection(view, "Hội thoại đã đóng");
      fail("Bạn không còn là bạn bè với người này — hãy tải lại trang.");
    },
    error: (data) => fail(data.error || "lỗi realtime"),
  };

  function openRealtime() {
    if (typeof window.io !== "function") {
      // không tải được client -> chỉ dùng vòng poll
      render.setConnection(view, "Đang kiểm tra tin nhắn mỗi 2 giây");
      startPolling();
      return;
    }
    state.socket = api.createSocket({
      peerId: state.peerId,
      events: realtimeEvents,
      onConnect: (transport) => {
        dom.box.dataset.transport = transport;
      },
      onDisconnect: () => {
        render.setConnection(view, "Kết nối bị gián đoạn — đang kiểm tra tin nhắn mỗi 2 giây");
        state.realtimeReady = false;
        startPolling();
      },
    });
  }

  /* ------------------------------------------------------------------ sự kiện ------ */

  dom.list.addEventListener("click", (event) => {
    const button = event.target.closest("button");
    if (!button) {
      // Bấm vào bong bóng gửi lỗi = lấy lại nội dung vào ô nhập (giữ nguyên mã thao tác).
      const failed = event.target.closest(".msg.failed");
      if (failed) restoreDraft(failed);
      return;
    }
    const node = button.closest(".msg");
    if (!node) return;
    if (button.classList.contains("act-retry")) retryOp(node.dataset.op);
    else if (button.classList.contains("act-reply")) startReply(node);
    else if (button.classList.contains("act-react")) {
      const picker = render.togglePicker(view, node);
      // Mở bằng bàn phím (detail = 0) thì đưa focus vào lựa chọn đầu tiên.
      if (picker && event.detail === 0) {
        const first = picker.querySelector("button");
        if (first) first.focus();
      }
    } else if (button.classList.contains("act-edit")) startEdit(node);
    else if (button.classList.contains("act-pin")) doPin(node, node.dataset.pinned !== "1");
    else if (button.classList.contains("act-del")) doDelete(Number(node.dataset.id));
    else if (button.classList.contains("pick-emoji") || button.classList.contains("reaction-chip")) {
      toggleReaction(node, button.dataset.emoji);
    }
  });

  /* Bàn phím: mỗi bong bóng là MỘT điểm dừng Tab. Enter/Space mở hàng nút của nó,
     ←/→/Home/End đi giữa các nút, Escape quay về bong bóng. */
  dom.list.addEventListener("keydown", (event) => {
    const node = event.target.closest(".msg");
    if (!node) return;
    if (event.target === node) {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        render.focusFirstControl(node);
      }
      return;
    }
    if (event.key === "Escape") {
      event.preventDefault();
      node.focus();
      return;
    }
    if (["ArrowRight", "ArrowLeft", "Home", "End"].indexOf(event.key) >= 0) {
      event.preventDefault();
      render.moveFocus(node, event.target, event.key);
    }
  });

  dom.bannerCancel.addEventListener("click", () => {
    dom.input.value = "";
    clearCompose();
    dom.input.focus();
  });

  // Bấm một mục trong thanh "Đã ghim" -> cuộn tới đúng tin nhắn đó
  dom.pinnedBar.addEventListener("click", (event) => {
    const button = event.target.closest(".pinned-jump");
    if (!button) return;
    const node = render.existing(dom.list, button.dataset.id);
    if (node) node.scrollIntoView({ block: "center" });
  });

  dom.input.addEventListener("input", () => {
    const now = Date.now();
    if (now - state.lastTypingAt < 3000) return; // chỉ báo tối đa mỗi 3 giây
    state.lastTypingAt = now;
    if (state.realtimeReady && state.socket && state.socket.connected) {
      state.socket.emit("typing", { peer_id: state.peerId });
    } else {
      api.pingTyping(state.peerId).catch(() => {});
    }
  });

  dom.input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      dom.form.requestSubmit();
    }
  });

  let hasMore = dom.box.dataset.hasMore === "1";
  render.setLoadMoreBusy(dom, false, hasMore);
  dom.loadMore.addEventListener("click", () => {
    if (dom.loadMore.disabled) return;
    render.setLoadMoreBusy(dom, true, hasMore);
    api
      .fetchOlder(state.peerId, state.firstId)
      .then((result) => {
        if (!result.ok || !result.data) {
          throw new Error("Không tải được tin cũ. Vui lòng thử lại.");
        }
        const previousHeight = dom.box.scrollHeight;
        for (let index = result.data.messages.length - 1; index >= 0; index -= 1) {
          render.prepend(view, result.data.messages[index]);
        }
        hasMore = !!result.data.has_more;
        render.setLoadMoreBusy(dom, false, hasMore);
        render.clearError(view);
        dom.box.scrollTop += dom.box.scrollHeight - previousHeight; // giữ nguyên vị trí đang xem
      })
      .catch((err) => {
        render.setLoadMoreBusy(dom, false, hasMore);
        fail(err.message);
      });
  });

  /* ------------------------------------------------------------------ khởi động --- */

  render.setTyping(view, dom.box.dataset.typing === "1");
  render.applySeen(view, state.peerLastRead);
  render.scrollDown(dom.box);

  startPolling(); // dự phòng chạy ngay; socket nối xong sẽ tắt vòng poll
  openRealtime();
}

mount();
