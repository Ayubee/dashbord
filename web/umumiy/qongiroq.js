/* Qo'ng'iroqcha: qidiruv yonidagi bildirishnomalar oynasi (hamma sahifada bir xil).
   Terminalga yetib bormagan Face ID lar navbati va ularning natijasi. */
$("qForm").insertAdjacentHTML("afterend", `<div class="bell" id="bell">
  <button class="chip bellb" id="bellBtn" type="button" aria-label="Bildirishnomalar" title="Bildirishnomalar" aria-haspopup="dialog" aria-expanded="false" aria-controls="bellPop"><svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"/></svg><i class="badge-n" id="bellN" hidden></i></button>
  <div class="bellp" id="bellPop" role="dialog" aria-label="Bildirishnomalar" hidden>
    <div class="bellh"><b>Bildirishnomalar</b><button class="link" id="ntRefresh" type="button">↻ Yangilash</button></div>
    <div class="banner warn" id="ntErr" hidden></div>
    <div id="ntBody"></div>
  </div></div>`);
let NT = null, ntSig = "", ntLastId = null, ntOxirgi = 0;
const ntVaqt = t => t ? `${t.slice(8,10)}.${t.slice(5,7)} ${t.slice(11,16)}` : "";
const bellOchiq = () => !$("bellPop").hidden;
function bellOch(){ $("bellPop").hidden = false; $("bellBtn").setAttribute("aria-expanded", "true"); loadNotif(); }
function bellYop(){ $("bellPop").hidden = true; $("bellBtn").setAttribute("aria-expanded", "false"); }
$("bellBtn").onclick = () => bellOchiq() ? bellYop() : bellOch();
document.addEventListener("click", e => { if (bellOchiq() && e.target.isConnected && !e.target.closest("#bell, #toast, [data-gonotif]")) bellYop(); });
document.addEventListener("keydown", e => { if (e.key === "Escape" && bellOchiq()){ bellYop(); $("bellBtn").focus(); } });
$("ntRefresh").onclick = () => loadNotif();
$("toast").addEventListener("click", () => { if ($("toast").dataset.bell) bellOch(); });

/* qisqa holat keldi: belgi, ochiq oyna va yangi xabar */
function bellHolat(s){
  const n = s.notices_unread || 0, p = s.jobs_pending || 0;
  $("bellN").hidden = !(n || p); $("bellN").textContent = n > 99 ? "99+" : n || "⏳";
  $("bellBtn").title = n ? `Bildirishnomalar: ${n} ta yangi` : p ? `Navbatda ${p} ta Face ID` : "Bildirishnomalar";
  if (bellOchiq() && !document.hidden && `${p}|${s.notice_max || 0}` !== ntSig) loadNotif();
  const last = s.notice_last;
  if (last && ntLastId !== null && last.id > ntLastId && !bellOchiq()){ toast(`🔔 ${last.ok ? "✓" : "✕"} ${last.title}`, 8000); $("toast").dataset.bell = "1"; }
  if (last && (ntLastId === null || last.id > ntLastId)) ntLastId = last.id;
  if (ntLastId === null) ntLastId = 0;
}
// terminal holatini so'ramaydigan sahifa (Qarzdorlik) uchun
async function bellSora(){ try{ bellHolat(await j("/api/notices/brief")); pollEnd("bell", true); }catch(e){ pollEnd("bell", false); } }

async function loadNotif(){
  const n = ++ntOxirgi;
  if (!NT) $("ntBody").innerHTML = `<p class="muted bellq">Yuklanmoqda…</p>`;
  try{ const d = await j("/api/notices"); if (n !== ntOxirgi) return; NT = d; $("ntErr").hidden = true; }
  catch(e){ if (e.message !== "auth" && n === ntOxirgi){ $("ntErr").hidden = false; $("ntErr").textContent = "Yuklab bo'lmadi: " + e.message; if (!NT) $("ntBody").innerHTML = ""; } return; }
  renderNotif();
  ntSig = `${NT.pending.length}|${NT.notices.length ? NT.notices[0].id : 0}`;
  if (NT.unread && bellOchiq()){
    try{ await post("/api/notices/seen"); }catch(e){ return; }
    $("bellN").textContent = "⏳"; $("bellN").hidden = !NT.pending.length;
  }
}
function renderNotif(){
  const now = NT.now;
  const nomi = p => p.kind === "delete" ? "Terminaldan o'chirish" : p.edit ? "Ism/yuzni yangilash" : "Face ID ro'yxatdan o'tkazish";
  const pend = NT.pending.map(p => `<li>
    <div class="av sq">${av("job" + p.id, p.name || p.emp, p.photo ? `/jobphoto/${p.id}` : "data:,")}</div>
    <div class="nb"><div class="nt">${esc(p.name || "ID " + p.emp)} <span class="muted">· ID ${esc(p.emp)}</span></div>
      <div class="ns">${nomi(p)} · ${esc(p.terminal)} · ${ntVaqt(p.created)} (${ago(p.created, now)})${p.by ? " · " + esc(p.by) : ""}${p.attempts ? ` · ${p.attempts} marta urinildi` : ""}</div>
      <div class="nr ${p.busy ? "ok" : "warn"}">${p.busy ? "● Hozir terminalga yozilmoqda…" : "⏳ " + esc(p.reason || "Navbatda, tez orada yuboriladi")}</div>
      ${p.busy ? "" : `<button class="btn ghost sm" type="button" data-jcancel="${p.id}">Bekor qilish</button>`}</div></li>`).join("");
  const nots = NT.notices.map(n => `<li class="${n.seen ? "" : "new"}">
    <span class="ic ${n.ok ? "y" : "n"}">${n.ok ? "✓" : "✕"}</span>
    ${n.photo ? `<div class="av sq">${av("job" + n.job_id, n.title, `/jobphoto/${n.job_id}`)}</div>` : ""}
    <div class="nb"><div class="nt">${esc(n.title)}</div>
      ${n.text ? `<div class="nr ${n.ok ? "muted" : "bad"}">${n.ok ? "" : "Sababi: "}${esc(n.text)}</div>` : ""}
      <div class="ns">${ntVaqt(n.created)} · ${ago(n.created, now)}</div></div></li>`).join("");
  $("ntBody").innerHTML = `
    ${pend ? `<div class="bells">Navbatda · ${NT.pending.length} ta</div><ul class="nlist">${pend}</ul>
      <p class="tmnote">Ofis kompyuteri va terminal ulanishi bilan o'zi yuboriladi. 14 kun ichida yetib bormasa, bekor bo'ladi va shu yerda yoziladi.</p>` : ""}
    ${nots ? `${pend ? `<div class="bells">Natijalar</div>` : ""}<ul class="nlist">${nots}</ul>` : pend ? "" : `<p class="muted bellq">Hali bildirishnoma yo'q. Face ID terminalga yozilganda yoki xato bo'lganda shu yerda chiqadi.</p>`}`;
  $("ntBody").querySelectorAll("[data-jcancel]").forEach(b => b.onclick = async () => {
    const p = NT.pending.find(x => x.id === +b.dataset.jcancel);
    if (!confirm(`${p.name || "ID " + p.emp} — ${nomi(p).toLowerCase()} navbatdan olib tashlansinmi?\n\nTerminalga yuborilmaydi.`)) return;
    b.disabled = true;
    try{ await post("/api/jobs/cancel", {id: p.id}); }catch(e){ alert(e.message); }
    loadNotif(); if (SAHIFA.navbatOzgardi) SAHIFA.navbatOzgardi();
  });
}
