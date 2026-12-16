/* Tầng mạng của trang chat — không chạm DOM, không giữ trạng thái.
 *
 * Mọi lời gọi HTTP và Socket.IO đi qua đây. Đầu vào là dữ liệu thuần, đầu ra là
 * Promise của dữ liệu thuần (`{ok, status, data}`), nên tầng này thay được bằng bản
 * giả trong test mà không cần trình duyệt.
 */

export function jsonHeaders() {
  return {
    "Content-Type": "application/json",
    "X-CSRF-Token": window.webchatCsrfToken(),
    Accept: "application/json",
  };
}

export function call(path, options) {
  const opts = options || {};
  opts.headers = jsonHeaders();
  return fetch(path, opts);
}

/* Bóc `{ok, status, data}` một lần cho mọi lời gọi JSON (trước đây lặp 6 lần inline). */
export function sendJson(path, options) {
  return call(path, options).then((res) =>
    res
      .json()
      .catch(() => ({}))
      .then((data) => ({ ok: res.ok, status: res.status, data }))
  );
}

export function sendMessage(peerId, payload) {
  return sendJson(`/api/messages/${peerId}`, { method: "POST", body: JSON.stringify(payload) });
}

export function editMessage(peerId, messageId, body) {
  return sendJson(`/api/messages/${peerId}/${messageId}`, {
    method: "PATCH",
    body: JSON.stringify({ body }),
  });
}

export function revokeMessage(peerId, messageId) {
  return sendJson(`/api/messages/${peerId}/${messageId}`, { method: "DELETE" });
}

export function setPin(peerId, messageId, pinned) {
  return sendJson(`/api/messages/${peerId}/${messageId}/pin`, {
    method: pinned ? "POST" : "DELETE",
  });
}

export function setReaction(peerId, messageId, method, emoji) {
  const options = { method };
  if (method === "PUT") options.body = JSON.stringify({ emoji });
  return sendJson(`/api/messages/${peerId}/${messageId}/reaction`, options);
}

export function markRead(peerId) {
  return call(`/api/messages/${peerId}/read`, { method: "POST" });
}

export function pingTyping(peerId) {
  return call(`/api/typing/${peerId}`, { method: "POST" });
}

/* Vòng poll dự phòng: trả cả `status` để phân biệt 403 (hết là bạn bè). */
export function pollMessages(peerId, afterId) {
  return call(`/api/messages/${peerId}?after=${afterId}`).then((res) => {
    if (!res.ok) return { ok: false, status: res.status, data: null };
    return res.json().then((data) => ({ ok: true, status: res.status, data }));
  });
}

export function fetchOlder(peerId, beforeId) {
  return call(`/api/messages/${peerId}?before=${beforeId}`).then((res) => {
    if (!res.ok) return { ok: false, status: res.status, data: null };
    return res.json().then((data) => ({ ok: true, status: res.status, data }));
  });
}

/* Gửi ảnh: multipart, KHÔNG dùng call() vì FormData cần trình duyệt tự đặt Content-Type. */
export function uploadImage(peerId, formData) {
  return fetch(`/api/messages/${peerId}/image`, {
    method: "POST",
    headers: { "X-CSRF-Token": window.webchatCsrfToken(), Accept: "application/json" },
    body: formData,
  }).then((res) =>
    res
      .json()
      .catch(() => ({}))
      .then((data) => ({ ok: res.ok, status: res.status, data }))
  );
}

/* Kênh realtime. boot.js quyết định khi nào nối/ngắt; ở đây chỉ là phần "nói chuyện"
   với Socket.IO: nối, xin vào room, và chuyển sự kiện cho người xử lý. */
export function createSocket(handlers) {
  const socket = window.io({ transports: ["websocket", "polling"] });
  socket.on("connect", () => {
    const engine = socket.io && socket.io.engine;
    handlers.onConnect((engine && engine.transport && engine.transport.name) || "");
    // Chờ `ready` rồi mới tắt poll: socket nửa sống mà tắt poll thì tin sẽ mất.
    socket.emit("join", { peer_id: handlers.peerId });
  });
  socket.on("disconnect", () => handlers.onDisconnect());
  socket.on("connect_error", () => handlers.onDisconnect());
  Object.keys(handlers.events || {}).forEach((name) => {
    socket.on(name, (data) => handlers.events[name](data));
  });
  return socket;
}
