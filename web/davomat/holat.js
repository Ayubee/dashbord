/* Terminallar holati (/api/state): Davomat sahifasi va Terminal, Sozlamalar bo'limlari ishlatadi. Qarzdorlikka ulanmaydi. */
let S = null;
async function pollState(){
  try{
    const s = S = await j("/api/state");
    notifBadge(s);
    if (SAHIFA.holat) SAHIFA.holat(s);
    today = s.today; $("todayTxt").textContent = uzDate(today);
    pollEnd("state", true);
  }catch(e){ pollEnd("state", false); }
}
function termStatus(t){
  if (!t.active) return ["muted", "O'chirib qo'yilgan · tarixi saqlanadi"];
  if (t.connected && t.office && t.last_poll && new Date(S.now) - new Date(t.last_poll) > 120000)
    return ["warn", `Ofis kompyuteri javob bermayapti · oxirgi aloqa ${ago(t.last_poll, S.now)} · yoqilganda o'tishlar o'zi keladi`];
  if (t.connected) return ["ok", `${t.office ? "Ofis kompyuteri orqali" : t.push ? "Internet orqali ulangan" : "Ulangan"} · ${t.last_poll ? ago(t.last_poll, S.now) : ""}`];
  if (t.need_login) return ["bad", "Login/parol kerak"];
  return ["warn", "Ulanmagan"];
}
/* menyudagi qo'ng'iroqcha: yangi bildirishnoma chiqsa xabar beradi */
let ntLastId = null;
function notifBadge(s){
  const n = s.notices_unread || 0, p = s.jobs_pending || 0;
  $("navNotif").hidden = !(n || p); $("navNotif").textContent = n || "⏳";
  const u = s.unlinked;
  $("navUnl").hidden = !u; $("navUnl").textContent = u;
  const last = s.notice_last;
  if (last && ntLastId !== null && last.id > ntLastId && location.pathname !== "/bildirishnomalar")
    toast(`🔔 ${last.ok ? "✓" : "✕"} ${last.title}`, 8000);
  if (last && (ntLastId === null || last.id > ntLastId)) ntLastId = last.id;
  if (ntLastId === null) ntLastId = 0;
}
