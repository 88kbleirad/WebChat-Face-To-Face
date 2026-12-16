/* Trạng thái trang chat — KHÔNG chạm DOM, KHÔNG gọi mạng.
 *
 * Bốn nhóm, đúng theo ranh giới cần tách:
 *   1. con trỏ phân trang (lastId/firstId) và mốc "đã đọc" của người kia;
 *   2. trạng thái soạn tin (mode/editId/replyTo);
 *   3. sổ thao tác gửi tin (pendingOps/finishedOps/resumeOp) — nền của việc gửi lại
 *      không sinh tin thứ hai;
 *   4. trạng thái kênh realtime (socket, vòng poll, cờ realtimeReady).
 *
 * render.js dùng các hàm thuần ở đây để cập nhật con trỏ sau khi thêm tin;
 * boot.js điều phối trạng thái soạn tin và kênh kết nối. Thuộc tính DOM giữ hợp đồng
 * với HTML từ server và dùng để tránh vẽ lại bong bóng không đổi.
 */

export const POLL_MS = 2000; // nhịp poll dự phòng: tin tới người kia trong ≤ 3 giây

export function createState(box) {
  return {
    // 1. phân trang
    peerId: Number(box.dataset.peer), // số: sự kiện WebSocket kiểm kiểu chặt như API HTTP
    meId: Number(box.dataset.me),
    lastId: Number(box.dataset.lastId || 0),
    firstId: Number(box.dataset.firstId || 0),
    peerLastRead: Number(box.dataset.peerLastRead || 0),
    emojis: readEmojis(box),

    // 2. soạn tin
    mode: "send", // "send" | "edit"
    editId: null,
    replyTo: null,
    lastTypingAt: 0,

    // 3. thao tác gửi tin
    pendingOps: {}, // opId -> {body, reply_to}: chưa được server xác nhận
    finishedOps: {}, // opId -> true: tin đã hiện trên DOM
    resumeOp: null, // thao tác vừa khôi phục từ bong bóng lỗi -> giữ nguyên mã
    imageOpId: null, // mã thao tác của ảnh đang gửi dở (giữ qua các lần thử lại)

    // 4. realtime
    socket: null,
    pollTimer: null,
    typingTimer: null,
    realtimeReady: false,
    // Số thứ tự thao tác cảm xúc theo từng bong bóng: mạng chậm làm phản hồi cũ về sau thì
    // phản hồi đó bị bỏ qua, không ghi đè trạng thái mới hơn.
    reactionSeq: {},
  };
}

/* Danh sách emoji cho phép do server cấp (db.VALID_REACTIONS) — một nguồn duy nhất. */
export function readEmojis(box) {
  try {
    return JSON.parse(box.dataset.emoji || "[]");
  } catch (err) {
    return [];
  }
}

/* Ghi nhận một tin đã có trên DOM vào con trỏ phân trang. */
export function noteMessage(state, message) {
  if (message.id > state.lastId) state.lastId = message.id;
  if (message.id < state.firstId || !state.firstId) state.firstId = message.id;
}

/* Tin cũ chèn lên đầu: chỉ mốc dưới đổi (mốc trên đã đúng). */
export function notePrepended(state, message) {
  if (message.id < state.firstId || !state.firstId) state.firstId = message.id;
  if (message.id > state.lastId) state.lastId = message.id;
}

export function nextReactionSeq(state, messageId) {
  const seq = (state.reactionSeq[messageId] || 0) + 1;
  state.reactionSeq[messageId] = seq;
  return seq;
}

export function isLatestReaction(state, messageId, seq) {
  return seq === state.reactionSeq[messageId];
}

/* Mã thao tác gửi tin (client_op_id): server chỉ tạo MỘT tin cho một mã, nên gửi lại
   đúng mã là cách duy nhất an toàn khi phản hồi HTTP bị mất. */
export function newOpId() {
  if (window.crypto && typeof window.crypto.randomUUID === "function") {
    return window.crypto.randomUUID();
  }
  // Đủ 8–64 ký tự thuộc [A-Za-z0-9_-] theo hợp đồng của server.
  return "op-" + Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 10);
}

export function clearCompose(state) {
  state.mode = "send";
  state.editId = null;
  state.replyTo = null;
}
