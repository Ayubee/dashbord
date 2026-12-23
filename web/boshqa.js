/* Sozlamalar (/sozlamalar) va Terminallar (/terminallar) sahifalari — bitta fayl, manzilga qarab ajraladi.
   Davomat (/davomat) va Qarzdorlik (/qarzdorlik) alohida sahifalarda. */
/* ================= SOZLAMALAR ================= */
let curTab = "", ST = null;
const TER = location.pathname.startsWith("/terminallar");
document.title = $("pageTitle").textContent = TER ? "Terminallar" : "Sozlamalar";
$("viewSettings").classList.toggle("ter", TER);
$$(".snav button").forEach(b => b.hidden = (b.dataset.sah === "terminallar") !== TER);
$$(".snav button").forEach(b => b.onclick = () => openTab(b.dataset.st));
// manzildagi bo'lim (/sozlamalar#match); admin bo'limi bo'lsa va ruxsat bo'lmasa — birinchi ochiq bo'lim
function manzilOch(){
  const t = location.hash.slice(1);
  if (!TER && (t === "holat" || t === "terminals")) return location.replace("/terminallar#" + t);   // eski xatcho'plar
  const bor = t => { const b = $$(".snav button").find(b => b.dataset.st === t); return b && !b.hidden && (isAdmin || !("adm" in b.dataset)); };
  openTab([t, curTab, "holat", "staff"].find(bor));
}
addEventListener("hashchange", () => { if (me) manzilOch(); });
function openTab(t){
  curTab = t;
  $$(".snav button").forEach(b => b.classList.toggle("on", b.dataset.st === t));
  $$("[data-pane]").forEach(p => p.hidden = p.dataset.pane !== t);
  if (location.hash !== "#" + t) history.replaceState(null, "", "#" + t);   // yangilansa — shu bo'lim ochiladi
  ({terminals: loadTerms, holat: () => { tmMore = 40; loadTerm(); }, staff: loadStaff, match: loadStaff, telegram: loadTg, salesdoc: loadSd, oyliklar: loadOy, accounts: loadUsers, general: loadGeneral, calendar: loadCal, backup: () => {}})[t]?.();
}

/* --- kalendar */
const WDAYS = [["0","Du"],["1","Se"],["2","Ch"],["3","Pa"],["4","Ju"],["5","Sh"],["6","Ya"]];   // server: 0=Dushanba
let CAL = null;
async function loadCal(){ paintCal(await j("/api/calendar")); }
function paintCal(c){
  CAL = c;
  $("calWeek").innerHTML = WDAYS.map(([v, t]) => `<label><input type="checkbox" value="${v}"${c.weekly_off.includes(+v) ? " checked" : ""}> ${t}</label>`).join("");
  $("calWeek").querySelectorAll("input").forEach(i => i.onchange = async () => {
    const wk = [...$("calWeek").querySelectorAll("input:checked")].map(x => +x.value);
    try{ paintCal(await post("/api/calendar/settings", {weekly_off: wk})); }catch(e){ showErr("calErr", e.message); }
  });
  const now = today || "";
  const days = c.days.slice().sort((a, b) => (a.date < now) - (b.date < now) || (a.date < now ? b.date.localeCompare(a.date) : a.date.localeCompare(b.date)));
  $("calList").innerHTML = days.map(x => `<li><span class="pill ${x.kind === "holiday" ? "p-late" : "p-off"}">${x.kind === "holiday" ? "🎉 Bayram" : "🌿 Dam olish"}</span>
    <b>${esc(uzDate(x.date))}${x.name ? ` <span class="muted">· ${esc(x.name)}</span>` : ""}${x.date < now ? ' <span class="tp">(o\'tgan)</span>' : ""}</b>
    <button class="btn danger sm" data-cdel="${x.date}">O'chirish</button></li>`).join("") || `<li class="muted">Hali kun qo'shilmagan</li>`;
  $("calList").querySelectorAll("[data-cdel]").forEach(b => b.onclick = async () => {
    try{ paintCal(await post("/api/calendar/day", {date: b.dataset.cdel, kind: ""})); }catch(e){ showErr("calErr", e.message); }
  });
  $("rsList").innerHTML = c.reasons.map((x, i) => `<span>${esc(x)}<button type="button" data-rdel="${i}" title="O'chirish">×</button></span>`).join("") || `<span class="muted">Sabab yo'q</span>`;
  $("rsList").querySelectorAll("[data-rdel]").forEach(b => b.onclick = async () => {
    const rs = CAL.reasons.filter((_, i) => i !== +b.dataset.rdel);
    try{ paintCal(await post("/api/calendar/settings", {reasons: rs})); }catch(e){ showErr("rsErr", e.message); }
  });
}
$("calForm").onsubmit = async ev => {
  ev.preventDefault(); showErr("calErr", "");
  try{ paintCal(await post("/api/calendar/day", {date: $("calDate").value, kind: $("calKind").value, name: $("calName").value}));
    $("calName").value = ""; }
  catch(e){ showErr("calErr", e.message); }
};
$("rsForm").onsubmit = async ev => {
  ev.preventDefault(); showErr("rsErr", "");
  const x = $("rsName").value.trim(); if (!x) return;
  try{ paintCal(await post("/api/calendar/settings", {reasons: [...CAL.reasons, x]})); $("rsName").value = ""; }
  catch(e){ showErr("rsErr", e.message); }
};

/* --- terminallar */
let TERMS = [];
async function loadTerms(){
  TERMS = (await j("/api/terminals")).terminals;
  $("termList").innerHTML = TERMS.map(t => {
    const [cls, txt] = termStatus(t);
    return `<div class="titem${t.active ? "" : " off"}"><h3>${esc(t.name)}</h3>
      <div class="meta"><span class="${cls}" style="display:inline-flex;align-items:center;gap:6px;font-weight:600"><span class="dot"></span>${esc(txt)}</span><br>
      ${esc(t.host)}:${t.port} · login: ${esc(t.username)}${t.model ? "<br>" + esc(t.model) : ""}<br>
      o'tishlar: ${t.events_total} · terminaldagi ID lar: ${t.users_total}
      ${t.error && t.active ? `<br><span class="bad">${esc(t.error)}</span>` : ""}</div>
      <div class="acts"><button class="btn ghost sm" data-edit="${t.id}">Tahrirlash</button><button class="btn ghost sm" data-act="${t.id}">${t.active ? "O'chirib qo'yish" : "Yoqish"}</button><button class="btn danger sm" data-del="${t.id}">O'chirish</button></div></div>`;
  }).join("") || `<p class="muted">Hali terminal yo'q. "+ Terminal qo'shish" tugmasini bosing.</p>`;
  $("termList").querySelectorAll("[data-edit]").forEach(b => b.onclick = () => termForm(TERMS.find(t => t.id == b.dataset.edit)));
  $("termList").querySelectorAll("[data-act]").forEach(b => b.onclick = async () => {
    const t = TERMS.find(x => x.id == b.dataset.act);
    if (t.active && !confirm(`"${t.name}" terminalini o'chirib qo'yasizmi?\n\nServer unga ulanmaydi, lekin ${t.events_total} ta eski o'tish hisobotlarda qoladi. Keyin "Yoqish" bilan qaytarish mumkin.`)) return;
    b.disabled = true;
    try{ await post("/api/terminals/active", {id: t.id, active: !t.active}); }catch(e){ alert(e.message); }
    loadTerms(); pollState();
  });
  $("termList").querySelectorAll("[data-del]").forEach(b => b.onclick = async () => {
    const t = TERMS.find(x => x.id == b.dataset.del);
    if (!confirm(`"${t.name}" terminalini o'chirasizmi?\n\nDiqqat: bu terminaldan kelgan barcha o'tishlar (${t.events_total} ta) ham dashboarddan o'chadi. Buni qaytarib bo'lmaydi.`)) return;
    await post("/api/terminals/delete", {id: t.id}); loadTerms(); pollState();
  });
}
let editTerm = null;
function termForm(t){
  editTerm = t || null;
  $("tfTitle").textContent = t ? `${t.name} — tahrirlash` : "Terminal qo'shish";
  $("tfName").value = t ? t.name : ""; $("tfHost").value = t ? t.host : ""; $("tfPort").value = t ? t.port : 80;
  $("tfUser").value = t ? t.username : ""; $("tfPass").value = "";
  $("tfPass").placeholder = t ? "O'zgartirmaslik uchun bo'sh qoldiring" : "Terminal paroli";
  showErr("tfErr", ""); $("tfFound").innerHTML = ""; openModal("mTerm"); setTimeout(() => $("tfName").focus(), 50);
}
$("tfFind").onclick = async () => {
  const b = $("tfFind"); b.disabled = true; b.textContent = "Qidirilmoqda…";
  $("tfFound").innerHTML = "";
  try{
    const d = await post("/api/terminals/discover");
    $("tfFound").innerHTML = d.devices.map((x, i) => `<li><div class="grow"><b>${esc(x.ip)}</b>${x.port !== 80 ? ":" + x.port : ""} · ${esc(x.model || "Hikvision")}
        <small>MAC ${esc(x.mac)}${x.terminal ? " · dashboardda: " + esc(x.terminal) : ""}${x.activated ? "" : " · faollashtirilmagan"}</small></div>
        <button class="btn ghost sm" type="button" data-pick="${i}">Tanlash</button></li>`).join("")
      || `<li><div class="grow">Tarmoqda Hikvision qurilmasi topilmadi.<small>Terminal yoqilgan va shu kompyuter bilan bitta routerga ulanganini tekshiring.</small></div></li>`;
    $("tfFound").querySelectorAll("[data-pick]").forEach(p => p.onclick = () => {
      const x = d.devices[+p.dataset.pick]; $("tfHost").value = x.ip; $("tfPort").value = x.port;
      if (!$("tfName").value.trim() && x.terminal) $("tfName").value = x.terminal;
      $("tfFound").innerHTML = "";
    });
  }catch(e){ showErr("tfErr", e.message); }
  finally{ b.disabled = false; b.textContent = "🔍 Tarmoqdan terminalni qidirish"; }
};
$("addTerm").onclick = () => termForm(null);
$("termForm").onsubmit = async ev => {
  ev.preventDefault();
  const btn = $("tfBtn"); btn.disabled = true; btn.textContent = "Terminalga ulanilmoqda…"; showErr("tfErr", "");
  try{
    await post("/api/terminals/save", {id: editTerm ? editTerm.id : null, name: $("tfName").value.trim(), host: $("tfHost").value.trim(),
      port: $("tfPort").value, username: $("tfUser").value.trim(), password: $("tfPass").value});
    $("tfPass").value = ""; closeModal($("mTerm")); loadTerms(); pollState();
  }catch(e){ showErr("tfErr", e.message); }
  finally{ btn.disabled = false; btn.textContent = "Ulanib, saqlash"; }
};

/* --- xodimlar va moslash */
async function loadStaff(){
  ST = await j("/api/staff");
  // xodimlar
  $("staffBody").innerHTML = ST.staff.map(s => `<tr class="row" data-id="${s.id}">
    <td><div class="who"><div class="av">${av("s" + s.id, s.name)}</div><b>${esc(s.name)}</b></div></td>
    <td>${esc(s.code) || '<span class="muted">—</span>'}</td><td>${esc(s.tdept || s.dept) || '<span class="muted">—</span>'}</td>
    <td><div class="chips">${s.links.map(l => `<span class="pill p-term">${esc(l.terminal)} · ID ${esc(l.emp)}</span>`).join("") || '<span class="pill p-unl">bog\'lanmagan</span>'}</div></td>
    <td style="text-align:right"><button class="btn danger sm" data-adm data-sdel="${s.id}">O'chirish</button></td></tr>`).join("")
    || `<tr class="empty"><td colspan="5">Hali xodim yo'q. "+ Xodim qo'shish" yoki "Moslash" bo'limidagi avtomatik bog'lashdan foydalaning.</td></tr>`;
  $("staffBody").querySelectorAll("tr.row").forEach(tr => tr.onclick = e => { if (!e.target.closest("[data-sdel]")) staffForm(ST.staff.find(s => s.id == tr.dataset.id)); });
  $("staffBody").querySelectorAll("[data-sdel]").forEach(b => b.onclick = async () => {
    const s = ST.staff.find(x => x.id == b.dataset.sdel);
    if (!confirm(`"${s.name}" xodimini o'chirasizmi? (O'tishlar o'chmaydi — ID lar bog'lanmagan bo'lib qoladi.)`)) return;
    await post("/api/staff/delete", {id: s.id}); loadStaff(); pollState();
  });
  $("deptList").innerHTML = [...new Set(ST.staff.map(s => s.dept).filter(Boolean))].map(d => `<option value="${esc(d)}">`).join("");
  // moslash
  const only = $("onlyUnl").checked;
  const staffOpts = sel => `<option value="">— bog'lanmagan —</option><option value="new">+ Yangi xodim yaratish</option>` +
    ST.staff.map(s => `<option value="${s.id}" ${s.id === sel ? "selected" : ""}>${esc(s.name)}${s.code ? " (" + esc(s.code) + ")" : ""}</option>`).join("");
  $("matchBody").innerHTML = ST.term_users.filter(u => !only || !u.staff_id).map(u => `<tr>
    <td>${tpill(u.terminal)}</td><td class="num">${esc(u.emp)}</td><td>${esc(u.name) || '<span class="muted">—</span>'}${u.dept ? `<small class="muted" style="display:block">${esc(u.dept)}</small>` : ""}</td>
    <td><select class="sel" style="min-width:230px" data-t="${u.terminal_id}" data-e="${esc(u.emp)}">${staffOpts(u.staff_id)}</select>
    ${u.staff_id ? "" : '<span class="pill p-unl" style="margin-left:6px">bog\'lanmagan</span>'}</td>
    <td style="text-align:right;white-space:nowrap">${termActive(u.terminal_id) ? `<button class="btn ghost sm" type="button" data-enr="${u.terminal_id}|${esc(u.emp)}" title="Ism yoki yuz rasmini yangilash">📷 Yuz</button>
      <button class="btn danger sm" data-adm type="button" data-tdel="${u.terminal_id}|${esc(u.emp)}" title="Terminaldan o'chirish">Terminaldan o'chirish</button>` : ""}</td></tr>`).join("")
    || `<tr class="empty"><td colspan="5">${only ? "Hamma ID lar bog'langan ✓" : "Terminallardan hali ID kelmadi"}</td></tr>`;
  const pend = (ST.pending || []).filter(p => p.kind === "enroll" && !p.edit);
  if (pend.length) $("matchBody").insertAdjacentHTML("afterbegin", pend.map(p => `<tr>
    <td>${tpill(p.terminal)}</td><td class="num">${esc(p.emp)}</td><td>${esc(p.name)}</td>
    <td><span class="pill p-unl">⏳ terminalga yetib bormagan — navbatda</span></td>
    <td style="text-align:right"><button class="btn ghost sm" type="button" data-gonotif>Bildirishnomalar</button></td></tr>`).join(""));
  $("matchBody").querySelectorAll("[data-gonotif]").forEach(b => b.onclick = bellOch);
  const tu = v => { const [t, e] = v.split("|"); return ST.term_users.find(u => u.terminal_id === +t && u.emp === e); };
  $("matchBody").querySelectorAll("[data-enr]").forEach(b => b.onclick = () => enrollForm(tu(b.dataset.enr)));
  $("matchBody").querySelectorAll("[data-tdel]").forEach(b => b.onclick = async () => {
    const u = tu(b.dataset.tdel);
    if (!confirm(`${u.name || "ID " + u.emp} (${u.terminal}, ID ${u.emp}) terminaldan o'chirilsinmi?\n\nU endi terminaldan o'ta olmaydi. Dashboarddagi eski o'tishlari saqlanib qoladi.`)) return;
    b.disabled = true;
    try{ const d = await post("/api/terminals/person/delete", {terminal_id: u.terminal_id, emp: u.emp}); b.textContent = "Ofis kompyuteri bajaryapti…";
      const q = await waitJob(d); if (q) queuedToast(`${u.name || "ID " + u.emp} ni o'chirish`, q); }
    catch(e){ alert(e.message); }
    loadStaff(); pollState();
  });
  $("matchBody").querySelectorAll("select").forEach(s => s.onchange = async () => {
    await post("/api/staff/link", {terminal_id: +s.dataset.t, emp: s.dataset.e, staff_id: s.value === "new" ? "new" : (s.value ? +s.value : null)});
    loadStaff(); pollState();
  });
}
$("onlyUnl").onchange = loadStaff;
$("manualIdBtn").onclick = () => {
  const f = $("manualId"); f.hidden = !f.hidden;
  $("miTerm").innerHTML = (ST ? ST.terminals.filter(t => t.active !== false) : []).map(t => `<option value="${t.id}">${esc(t.name)}</option>`).join("");
  showErr("miErr", ""); if (!f.hidden) $("miEmp").focus();
};
$("manualId").onsubmit = async ev => {
  ev.preventDefault(); showErr("miErr", "");
  try{
    await post("/api/terminals/user/add", {terminal_id: +$("miTerm").value, emp: $("miEmp").value.trim(), name: $("miName").value.trim()});
    $("miEmp").value = $("miName").value = ""; $("manualId").hidden = true; $("onlyUnl").checked = true; loadStaff(); pollState();
  }catch(e){ showErr("miErr", e.message); }
};
$("autoLink").onclick = async () => {
  const d = await post("/api/staff/autolink");
  $("autoMsg").textContent = `✓ ${d.linked} ta mavjud xodimga ulandi, ${d.created} ta yangi xodim yaratildi`;
  loadStaff(); pollState();
};
let editStaff = null;
function staffForm(s){
  editStaff = s || null;
  $("sfTitle").textContent = s ? "Xodimni tahrirlash" : "Xodim qo'shish";
  $("sfName").value = s ? s.name : ""; $("sfCode").value = s ? s.code : ""; $("sfDept").value = s ? s.dept : "";
  const mine = {}; (s ? s.links : []).forEach(l => mine[l.terminal_id] = l.emp);
  $("sfLinks").innerHTML = ST.terminals.map(t => {
    const opts = ST.term_users.filter(u => u.terminal_id === t.id && (!u.staff_id || (s && u.staff_id === s.id)));
    return `<label class="field"><span>${esc(t.name)} terminalidagi ID</span><select data-tid="${t.id}">
      <option value="">— yo'q —</option>${opts.map(u => `<option value="${esc(u.emp)}" ${mine[t.id] === u.emp ? "selected" : ""}>ID ${esc(u.emp)}${u.name ? " — " + esc(u.name) : ""}</option>`).join("")}</select></label>`;
  }).join("") || `<p class="muted">Avval terminal qo'shing.</p>`;
  showErr("sfErr", ""); openModal("mStaff"); setTimeout(() => $("sfName").focus(), 50);
}
$("addStaff").onclick = () => staffForm(null);
$("staffForm").onsubmit = async ev => {
  ev.preventDefault(); showErr("sfErr", "");
  const links = [...$("sfLinks").querySelectorAll("select")].filter(s => s.value).map(s => ({terminal_id: +s.dataset.tid, emp: s.value}));
  try{
    await post("/api/staff/save", {id: editStaff ? editStaff.id : null, name: $("sfName").value.trim(), code: $("sfCode").value.trim(), dept: $("sfDept").value.trim(), links});
    closeModal($("mStaff")); loadStaff(); pollState();
  }catch(e){ showErr("sfErr", e.message); }
};
// ism tanlanganda — xodim ismi bo'sh bo'lsa, terminaldagi ismni qo'yish
$("sfLinks").addEventListener("change", e => {
  if (e.target.tagName === "SELECT" && !$("sfName").value.trim() && e.target.value){
    const u = ST.term_users.find(u => u.terminal_id === +e.target.dataset.tid && u.emp === e.target.value);
    if (u && u.name) $("sfName").value = u.name;
  }
});

/* --- terminalga odam + Face ID */
const termActive = tid => { const t = (ST && ST.terminals || []).find(t => t.id === tid); return !t || t.active !== false; };
let enrEdit = null, enrPhoto = null, enrStream = null;
function nextEmp(tid){
  const nums = ST.term_users.concat((ST.pending || []).filter(p => p.kind === "enroll"))
    .filter(u => u.terminal_id === tid && /^\d+$/.test(u.emp)).map(u => +u.emp);
  return String(nums.length ? Math.max(...nums) + 1 : 1);
}
function enrSetPhoto(dataUrl){
  enrPhoto = dataUrl;
  $("enBox").innerHTML = dataUrl ? `<img src="${dataUrl}" alt="">` : `<span>Yuz rasmi<br>yo'q</span>`;
}
function enrStopCam(){
  if (enrStream){ enrStream.getTracks().forEach(t => t.stop()); enrStream = null; }
  $("enShot").hidden = true; $("enCam").textContent = "📷 Kamera";
}
// rasmni terminal qabul qiladigan JPEG ga keltirish: ≤ 800px, ≤ ~180 KB
function toJpeg(src, mirror){
  const w0 = src.videoWidth || src.naturalWidth, h0 = src.videoHeight || src.naturalHeight;
  const k = Math.min(1, 800 / Math.max(w0, h0));
  const c = document.createElement("canvas"); c.width = Math.round(w0 * k); c.height = Math.round(h0 * k);
  const g = c.getContext("2d");
  if (mirror){ g.translate(c.width, 0); g.scale(-1, 1); }
  g.drawImage(src, 0, 0, c.width, c.height);
  let q = .9, url = c.toDataURL("image/jpeg", q);
  while (url.length * .75 > 180 * 1024 && q > .4){ q -= .1; url = c.toDataURL("image/jpeg", q); }
  return url;
}
function enrollForm(u){
  enrEdit = u || null; enrStopCam(); showErr("enErr", "");
  const terms = ST.terminals.filter(t => t.active !== false);
  if (!terms.length){ alert("Avval ishlab turgan terminal qo'shing («Terminallar» bo'limi)."); return; }
  $("enTitle").textContent = u ? `${u.name || "ID " + u.emp} — ism / yuzni yangilash` : "Terminalga Face ID qo'shish";
  $("enTerm").innerHTML = terms.map(t => `<option value="${t.id}">${esc(t.name)}</option>`).join("");
  $("enTerm").value = u ? u.terminal_id : terms[0].id; $("enTerm").disabled = !!u;
  $("enName").value = u ? u.name : "";
  $("enEmp").value = u ? u.emp : nextEmp(+$("enTerm").value); $("enEmp").readOnly = !!u;
  enrDepts(+$("enTerm").value, u ? u.dept : "");
  $("enStaffF").hidden = !!(u && u.staff_id);
  $("enStaff").innerHTML = `<option value="new">+ Yangi xodim sifatida qo'shish</option><option value="">— bog'lamaslik —</option>` +
    ST.staff.map(s => `<option value="${s.id}">${esc(s.name)}${s.code ? " (" + esc(s.code) + ")" : ""}</option>`).join("");
  enrSetPhoto(null);
  if (u) $("enBox").innerHTML = `<img src="/face/${encodeURIComponent("t" + u.terminal_id + "-" + u.emp)}?v=${Date.now()}" alt="" onerror="this.replaceWith(Object.assign(document.createElement('span'),{innerHTML:'Yangi rasm<br>ixtiyoriy'}))">`;
  $("enBtn").textContent = u ? "Saqlash" : "Terminalga yozish";
  openModal("mEnroll"); setTimeout(() => $("enName").focus(), 50);
}
$("addEnroll").onclick = () => enrollForm(null);
// terminaldagi departamentlar ("Департамент") — ro'yxat terminaldan olinadi
function enrDepts(tid, curName){
  const t = (ST.terminals || []).find(t => t.id === tid), gs = (t && t.groups) || [];
  $("enDeptF").hidden = !gs.length;
  $("enDept").innerHTML = `<option value="">— departamentni tanlang —</option>` + gs.map(g => `<option value="${g[0]}">${esc(g[1])}</option>`).join("");
  const cur = gs.find(g => g[1] === curName);
  $("enDept").value = cur ? cur[0] : "";
}
$("enTerm").onchange = () => { if (!enrEdit) $("enEmp").value = nextEmp(+$("enTerm").value); enrDepts(+$("enTerm").value, ""); };
$("enPick").onclick = () => { enrStopCam(); $("enFile").click(); };
$("enFile").onchange = () => {
  const f = $("enFile").files[0]; $("enFile").value = "";
  if (!f) return;
  const img = new Image();
  img.onload = () => { enrSetPhoto(toJpeg(img)); URL.revokeObjectURL(img.src); };
  img.onerror = () => showErr("enErr", "Bu faylni rasm sifatida ochib bo'lmadi");
  img.src = URL.createObjectURL(f);
};
$("enCam").onclick = async () => {
  if (enrStream){ enrStopCam(); enrSetPhoto(enrPhoto); return; }
  showErr("enErr", "");
  try{
    enrStream = await navigator.mediaDevices.getUserMedia({video: {facingMode: "user", width: {ideal: 1280}}, audio: false});
  }catch(e){ showErr("enErr", "Kamerani ochib bo'lmadi. Kamerasi bor qurilmada oching yoki \"Fayl\" orqali rasm tanlang."); return; }
  const v = document.createElement("video"); v.autoplay = true; v.playsInline = true; v.muted = true; v.srcObject = enrStream;
  $("enBox").innerHTML = ""; $("enBox").appendChild(v);
  $("enShot").hidden = false; $("enCam").textContent = "✕ Yopish";
};
$("enShot").onclick = () => {
  const v = $("enBox").querySelector("video");
  if (!v || !v.videoWidth) return;
  const url = toJpeg(v, true); enrStopCam(); enrSetPhoto(url);
};
$("mEnroll").addEventListener("click", e => { if (e.target.closest("[data-close]") || e.target === $("mEnroll")) enrStopCam(); });
// server (bulut) terminalga o'zi ulana olmaydi — buyruqni ofis kompyuteri bajaradi; natijasini kutamiz
// Face ID qo'shish/o'chirish: ofis kompyuteri yoki terminal yo'q bo'lsa — xato emas, navbatda qoladi.
// Qaytaradi: null — bajarildi; matn — navbatda qoldi (sababi)
async function waitJob(d, onWait){
  if (!d || !d.queued) return null;
  if (d.reason) return d.reason;
  const t0 = Date.now();
  while (Date.now() - t0 < 60000){
    await new Promise(r => setTimeout(r, 2000));
    let s;
    try{ s = await j(`/api/jobs/${d.job}`); }catch(e){ if (e.message === "auth") throw e; continue; }
    if (s.status === "done") return null;
    if (s.status === "error") throw new Error(s.error || "Terminal buyruqni bajarmadi");
    if (s.reason) return s.reason;
    onWait && onWait(s.taken);
  }
  return "Javob hali kelmadi";
}
function queuedToast(what, reason){
  toast(`⏳ ${what} navbatga qo'yildi. Sabab: ${reason}. Hammasi joyiga tushgach o'zi terminalga yuboriladi — natijasi «Bildirishnomalar» bo'limida chiqadi.`, 9000);
}
$("enrForm").onsubmit = async ev => {
  ev.preventDefault(); showErr("enErr", "");
  if (!$("enDeptF").hidden && !$("enDept").value){ showErr("enErr", "Departamentni tanlang — xodim qaysi bo'limda ishlaydi"); $("enDept").focus(); return; }
  const btn = $("enBtn"), label = btn.textContent;
  btn.disabled = true; btn.textContent = "Terminalga yozilmoqda…";
  try{
    const d = await post("/api/terminals/person", {terminal_id: +$("enTerm").value, emp: $("enEmp").value.trim(), name: $("enName").value.trim(),
      photo: enrPhoto, edit: !!enrEdit, group_id: $("enDeptF").hidden ? null : +$("enDept").value, staff_id: $("enStaffF").hidden ? null : ($("enStaff").value === "new" ? "new" : ($("enStaff").value ? +$("enStaff").value : null))});
    btn.textContent = "Ofis kompyuteriga yuborildi…";
    const q = await waitJob(d, taken => btn.textContent = taken ? "Ofis kompyuteri terminalga yozmoqda…" : "Ofis kompyuteri kutilmoqda…");
    enrStopCam(); closeModal($("mEnroll")); await loadStaff(); pollState();
    if (q) queuedToast(`${$("enName").value.trim() || "Xodim"} (ID ${$("enEmp").value.trim()})`, q);
  }catch(e){ showErr("enErr", e.message); loadStaff(); }
  finally{ btn.disabled = false; btn.textContent = label; }
};

/* --- zaxira */
$("bkUp").onclick = () => { showErr("bkErr", ""); $("bkFile").click(); };
$("bkFile").onchange = async () => {
  const f = $("bkFile").files[0]; $("bkFile").value = "";
  if (!f) return;
  if (!confirm(`"${f.name}" zaxirasidan tiklansinmi?\n\nShu dashboarddagi HAMMA ma'lumot zaxiradagisi bilan almashtiriladi. Keyin zaxiradagi login/parol bilan kirasiz.`)) return;
  const b = $("bkUp"); b.disabled = true; b.textContent = "Tiklanmoqda…";
  try{
    const r = await fetch("/api/backup/restore", {method: "POST", headers: {"Content-Type": "application/zip"}, body: f});
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.error || ("Xato " + r.status));
    showOk("bkOk", "✓ Tiklandi. Endi zaxiradagi login/parol bilan kiring…");
    setTimeout(() => location.reload(), 2000);
  }catch(e){ showErr("bkErr", e.message); }
  finally{ b.disabled = false; b.textContent = "⬆️ Zaxira faylini tanlash va tiklash"; }
};

/* --- foydalanuvchilar */
async function loadUsers(){
  const d = await j("/api/users");
  $("uList").innerHTML = d.users.map(u => `<li><div class="av">${av("u" + u.username, u.username, "data:,")}</div>
    <b>${esc(u.username)}${u.username === d.me ? ' <span class="muted">(siz)</span>' : ""}${u.admin ? ' <span class="pill">admin</span>' : ""}</b>
    ${d.me_admin ? `<button class="btn ghost sm" data-uadm="${esc(u.username)}" data-on="${u.admin ? 0 : 1}" title="Admin sozlamalarni o'zgartiradi va adminlarni belgilaydi">${u.admin ? "Admin emas qilish" : "Admin qilish"}</button>` : ""}
    ${u.username === d.me ? "" : `<button class="btn danger sm" data-udel="${esc(u.username)}">O'chirish</button>`}</li>`).join("");
  isAdmin = !!d.me_admin; paintAdmin();
  $("uList").querySelectorAll("[data-uadm]").forEach(b => b.onclick = async () => {
    try{ await post("/api/users/admin", {username: b.dataset.uadm, admin: b.dataset.on === "1"}); loadUsers(); }catch(e){ showErr("uErr", e.message); }
  });
  $("uList").querySelectorAll("[data-udel]").forEach(b => b.onclick = async () => {
    if (!confirm(`"${b.dataset.udel}" foydalanuvchisini o'chirasizmi?`)) return;
    try{ await post("/api/users/delete", {username: b.dataset.udel}); loadUsers(); }catch(e){ showErr("uErr", e.message); }
  });
}
$("uAdd").onsubmit = async ev => {
  ev.preventDefault(); showErr("uErr", "");
  try{ const u = $("nuUser").value.trim(); await post("/api/users/add", {username: u, password: $("nuPass").value});
    showOk("uOk", `"${u}" qo'shildi`); $("nuUser").value = $("nuPass").value = ""; loadUsers(); }
  catch(e){ showErr("uErr", e.message); }
};
$("uPw").onsubmit = async ev => {
  ev.preventDefault(); showErr("pwErr", "");
  try{ await post("/api/users/password", {old_password: $("pwOld").value, password: $("pwNew").value});
    $("pwOld").value = $("pwNew").value = ""; showOk("pwOk", "Parol almashtirildi"); }
  catch(e){ showErr("pwErr", e.message); }
};

/* ---------- terminal holati: tanilmagan yuzlar, nosozliklar, soat, eshik */
let TM = null, tmDays = 30, tmMore = 40, tmLog = 25, tmMsg = {};
const tmSay = (k, h) => { tmMsg[k] = {h, at: Date.now()}; const el = $(k); if (el) el.innerHTML = h; };
const fmtDTs = t => t ? `${t.slice(8,10)}.${t.slice(5,7)} ${t.slice(11,19)}` : "";
const DOOR_MODE = {1:"Uxlash rejimi", 2:"Doim ochiq", 3:"Doim yopiq", 4:"Oddiy"};
const DOOR_ASK = {open:"Eshik bir martaga ochilsin (bir necha soniyadan keyin o'zi qulflanadi)?",
  close:"Eshik yopilib, oddiy holatga qaytsinmi?",
  alwaysOpen:"Eshik DOIM OCHIQ holatga o'tsinmi? Uni qaytarmaguningizcha hamma kira oladi.",
  alwaysClose:"Eshik DOIM YOPIQ holatga o'tsinmi? Uni qaytarmaguningizcha hech kim (Face ID bilan ham) kira olmaydi."};
function tmTerms(){
  const ts = (S ? S.terminals : []).filter(t => t.active), el = $("tmSel"), v = el.value;
  const opts = ts.map(t => `<option value="${t.id}">${esc(t.name)}</option>`).join("");
  if (el.dataset.sig !== opts){ el.innerHTML = opts; el.dataset.sig = opts; if (v) el.value = v; }
  el.hidden = ts.length < 2;
  return el.value || (ts[0] && ts[0].id) || "";
}
async function loadTerm(){
  const id = tmTerms();
  if (!id){ $("tmBody").innerHTML = `<div class="card pad muted">Hali terminal qo'shilmagan. «Terminallar ro'yxati»da qo'shing.</div>`; return; }
  try{ TM = await j(`/api/term/overview?terminal=${id}&days=${tmDays}`); $("tmErr").hidden = true; renderTerm(); }
  catch(e){ if (e.message !== "auth"){ $("tmErr").textContent = "Ma'lumot olinmadi: " + e.message; $("tmErr").hidden = false; } }
}
$("tmSel").onchange = () => { tmMore = 40; tmLog = 25; loadTerm(); };
$("tmRefresh").onclick = () => loadTerm();
$$("#tmDays button").forEach(b => b.onclick = () => { tmDays = +b.dataset.d; tmMore = 40; $$("#tmDays button").forEach(x => x.classList.toggle("on", x === b)); loadTerm(); });
const tmKeep = k => tmMsg[k] && Date.now() - tmMsg[k].at < 60000 ? tmMsg[k].h : "";
function renderTerm(){
  const d = TM, h = d.health || {}, c = d.clock || {}, n = d.counts || {}, now = d.now;
  const stale = s => s && new Date(now) - new Date(s) > 5 * 60000;
  const online = d.connected && !(d.office && stale(d.last_poll));
  $("tmUpd").textContent = h.at ? `holat: ${ago(h.at, now)}` : "";
  const per = tmDays === 1 ? "bugun" : `${tmDays} kunda`;
  const stat = (cls, l, v, s) => `<div class="card stat" style="color:var(--${cls})"><div class="l">${l}</div><div class="v">${v}</div><div class="muted" style="font-size:12px;margin-top:4px">${s}</div></div>`;
  const unk = d.log.filter(x => x.kind === "unknown"), sys = d.log.filter(x => x.kind !== "unknown");
  // korpus signali har safar terminal yoqilganda chiqyaptimi?
  const pons = d.log.filter(x => x.kind === "power_on").map(x => +new Date(x.time));
  const tam = d.log.filter(x => x.kind === "tamper");
  const tamBoot = tam.filter(x => pons.some(p => { const t = +new Date(x.time); return t >= p && t - p < 180000; })).length;
  const lastTam = tam[0];
  let html = `<div class="stats">
    ${stat(online ? "teal" : "red", "Holati", online ? "Onlayn" : "Oflayn", d.last_poll ? "oxirgi aloqa " + ago(d.last_poll, now) : esc(d.error || "aloqa yo'q"))}
    ${stat("orange", `Tanilmagan yuz · ${per}`, n.unknown || 0, `tanilgan o'tishlar: ${d.passed}`)}
    ${stat("red", `Wi-Fi uzildi · ${per}`, n.net_off || 0, "marta")}
    ${stat("lime", `Qayta yoqildi · ${per}`, n.power_on || 0, "marta (tok uzilishi yoki o'chib-yonish)")}
  </div>`;
  if (d.office && stale(d.last_poll)) html += `<div class="banner warn">Ofis kompyuteri ${ago(d.last_poll, now)} javob bermayapti — quyidagi holat o'sha paytdagi. Kompyuter yoqilganda o'zi yangilanadi.</div>`;
  const tiles = unk.slice(0, tmMore).map(x => `<a class="tmph" href="/logphoto/${x.id}" target="_blank" rel="noopener" title="Kattaroq ko'rish">${x.photo ? `<img loading="lazy" alt="" src="/logphoto/${x.id}" onerror="this.outerHTML='<div class=np>Rasm yo\\'q</div>'">` : `<div class="np">Rasm yo'q</div>`}<span>${fmtDTs(x.time)}</span></a>`).join("");
  html += `<div class="sg2 top"><div class="col">
    <div class="card pad"><div class="tmh"><h3>🚫 Tanilmagan yuzlar</h3><span class="muted" style="font-size:12px">${unk.length} ta · ${per}</span></div>
      ${tiles ? `<div class="tmgrid">${tiles}</div>` : `<div class="muted" style="padding:20px 0;text-align:center">Bu davrda tanilmagan urinish yo'q ✓</div>`}
      ${unk.length > tmMore ? `<div style="text-align:center;margin-top:12px"><button class="btn ghost sm" id="tmMoreBtn">Yana ko'rsatish (${unk.length - tmMore})</button></div>` : ""}
      <p class="tmnote">Bazada yo'q odam yoki yuzi tanilmagan urinish. Ba'zilari xodimning o'zi bo'lishi mumkin — yuz birinchi urinishda tanilmay, keyingisida tanilgan bo'lsa. Telegram'ga ogohlantirish: Sozlamalar → Telegram bot.</p></div>
    <div class="card pad"><div class="tmh"><h3>📋 Hodisalar jurnali</h3><span class="muted" style="font-size:12px">${sys.length} ta · ${per}</span></div>
      <div class="tablewrap"><table><thead><tr><th>Vaqt</th><th>Hodisa</th></tr></thead><tbody>${sys.slice(0, tmLog).map(x => `<tr><td class="num">${fmtDTs(x.time)}</td><td><span class="${x.kind === "tamper" || x.kind === "net_off" ? "warn" : x.kind === "door" ? "ok" : ""}">${esc(x.label)}</span>${x.by ? ` <span class="muted">· ${esc(x.by)}</span>` : ""}</td></tr>`).join("") || `<tr class="empty"><td colspan="2">Bu davrda hodisa yo'q</td></tr>`}</tbody></table></div>
      ${sys.length > tmLog ? `<div style="text-align:center;margin-top:10px"><button class="btn ghost sm" id="tmLogBtn">Hammasini ko'rsatish (yana ${sys.length - tmLog})</button></div>` : ""}</div>
  </div><div class="col">
    <div class="card pad"><div class="tmh"><h3>📟 ${esc(d.terminal.name)}</h3><span class="${online ? "ok" : "bad"}" style="font-size:12.5px;font-weight:600">● ${online ? "onlayn" : "oflayn"}</span></div>
      <dl class="kv">
        <dt>Wi-Fi</dt><dd class="${h.wifi === "connect" ? "ok" : h.wifi ? "bad" : ""}">${h.wifi === "connect" ? "Ulangan" : h.wifi ? "Uzilgan" : "—"}</dd>
        <dt>Eshik rejimi</dt><dd class="${h.door === 2 ? "warn" : h.door === 3 ? "bad" : ""}">${DOOR_MODE[h.door] || "—"}</dd>
        <dt>Qulf</dt><dd>${h.door_lock === 0 ? "Yopiq" : h.door_lock === 1 ? "Ochiq" : "—"}</dd>
        <dt>Korpus signali</dt><dd class="${lastTam ? "warn" : ""}">${lastTam ? `${tam.length} marta · oxirgisi ${fmtDT(lastTam.time)}` : "yo'q"}</dd>
        <dt>Xodimlar</dt><dd>${h.users ?? "—"}</dd>
        <dt>Yuz · barmoq · karta</dt><dd>${h.faces ?? "—"} · ${h.fingers ?? "—"} · ${h.cards ?? "—"}</dd>
        <dt>IP manzil</dt><dd>${esc(h.ip || d.terminal.host)}</dd>
        <dt>Model</dt><dd>${esc(h.model || "—")}</dd>
        <dt>Proshivka</dt><dd>${esc(h.firmware || "—")}</dd>
      </dl>
      ${tam.length && tamBoot >= tam.length / 2 ? `<p class="tmnote">⚠️ Korpus signali deyarli har safar terminal yoqilganda chiqyapti (${tamBoot}/${tam.length}). Terminal devordagi tagligiga (kronshteyn) to'liq o'tirmagan bo'lishi mumkin — mahkamlab qo'ying.</p>` : ""}
      ${(n.power_on || 0) >= 5 ? `<p class="tmnote">ℹ️ Terminal tez-tez qayta yoqilyapti — tok manbai yoki adapterni tekshiring.</p>` : ""}
    </div>
    <div class="card pad"><div class="tmh"><h3>🕒 Soat</h3><span class="muted" style="font-size:12px">${c.checked ? "tekshirildi " + ago(c.checked, now) : ""}</span></div>
      <dl class="kv">
        <dt>Farq</dt><dd class="${Math.abs(c.drift || 0) >= 3 ? "warn" : "ok"}">${c.drift == null ? "—" : c.drift === 0 ? "aniq ✓" : `${Math.abs(c.drift)} soniya ${c.drift > 0 ? "oldinda" : "orqada"}`}</dd>
        <dt>Oxirgi to'g'rilash</dt><dd>${c.synced ? `${fmtDT(c.synced)}${c.drift_before ? ` (${Math.abs(c.drift_before)} s ${c.drift_before > 0 ? "oldinda" : "orqada"} edi)` : ""}` : "—"}</dd>
      </dl>
      ${c.error ? `<p class="tmnote bad">${esc(c.error)}</p>` : ""}
      <p class="tmnote">Soat har 30 daqiqada tekshiriladi va 3 soniyadan ko'p farq qilsa o'zi to'g'rilanadi (internet vaqti bilan solishtirib).</p>
      <button class="btn ghost sm" data-adm id="tmClock" style="margin-top:10px">🕒 Hozir to'g'rilash</button> <span class="muted" id="tmClockMsg" style="font-size:12.5px">${tmKeep("tmClockMsg")}</span>
    </div>
    <div class="card pad"><div class="tmh"><h3>🚪 Eshik</h3><span class="muted" style="font-size:12px">${DOOR_MODE[h.door] ? "hozir: " + DOOR_MODE[h.door].toLowerCase() : ""}</span></div>
      <div class="doorbtns" data-adm>
        <button class="btn" data-door="open">🔓 Ochish</button>
        <button class="btn ghost" data-door="close">🔒 Yopish / oddiy</button>
        <button class="btn ghost" data-door="alwaysOpen">Doim ochiq</button>
        <button class="btn ghost" data-door="alwaysClose">Doim yopiq</button>
      </div>
      <div class="muted" id="tmDoorMsg" style="font-size:12.5px;margin-top:10px">${tmKeep("tmDoorMsg")}</div>
      <p class="tmnote">Faqat terminalga elektr qulf ulangan bo'lsa ishlaydi. "Doim ochiq/yopiq"dan chiqish uchun "Yopish / oddiy"ni bosing. Har bir buyruq kim bergani bilan jurnalga yoziladi.</p>
    </div>
  </div></div>`;
  $("tmBody").innerHTML = html;
  if ($("tmMoreBtn")) $("tmMoreBtn").onclick = () => { tmMore += 80; renderTerm(); };
  if ($("tmLogBtn")) $("tmLogBtn").onclick = () => { tmLog = 1e9; renderTerm(); };
  $("tmClock").onclick = async () => {
    const b = $("tmClock"); b.disabled = true; tmSay("tmClockMsg", "To'g'rilanmoqda…");
    try{ const r = await post("/api/term/clock", {terminal_id: d.terminal.id}); await waitJob(r, t => tmSay("tmClockMsg", t ? "Ofis kompyuteri to'g'rilamoqda…" : "Ofis kompyuteri kutilmoqda…"));
      tmSay("tmClockMsg", `<span class="ok">✓ Soat to'g'rilandi</span>`); setTimeout(loadTerm, r.queued ? 22000 : 300); }
    catch(e){ tmSay("tmClockMsg", `<span class="bad">${esc(e.message)}</span>`); } finally{ b.disabled = false; }
  };
  $("tmBody").querySelectorAll("[data-door]").forEach(b => b.onclick = async () => {
    const cmd = b.dataset.door;
    if (!confirm(DOOR_ASK[cmd])) return;
    const all = $("tmBody").querySelectorAll("[data-door]"); all.forEach(x => x.disabled = true);
    tmSay("tmDoorMsg", "Buyruq yuborilmoqda…");
    try{ const r = await post("/api/term/door", {terminal_id: d.terminal.id, cmd});
      await waitJob(r, t => tmSay("tmDoorMsg", t ? "Ofis kompyuteri bajarmoqda…" : "Ofis kompyuteri kutilmoqda…"));
      tmSay("tmDoorMsg", `<span class="ok">✓ Bajarildi</span>`); setTimeout(loadTerm, r.queued ? 22000 : 1500); }
    catch(e){ tmSay("tmDoorMsg", `<span class="bad">${esc(e.message)}</span>`); }
    finally{ all.forEach(x => x.disabled = false); }
  });
}

/* --- telegram */
let TG = null;
const fmtDT = t => t ? `${t.slice(8,10)}.${t.slice(5,7)} ${t.slice(11,16)}` : "";
function tgForm(){
  return {enabled: $("tgOn").checked, chats: TG.chats, skip_repeat: $("tgSkip").checked, alerts: $("tgAlerts").checked,
    sd_debt: $("tgSdDebt").checked, sd_debt_time: $("tgSdTime").value || "21:00",
    terminals: (() => { const b = [...$("tgTerms").querySelectorAll("input")]; const on = b.filter(x => x.checked).map(x => +x.value);
      return on.length === b.length ? [] : on; })()};
}
function paintTg(){
  $("tgOn").checked = TG.enabled; $("tgOnTxt").textContent = TG.enabled ? "Yoqilgan" : "O'chiq";
  $("tgTokLbl").textContent = TG.has_token ? `Bot tokeni (saqlangan: ${TG.token_hint})` : "Bot tokeni";
  $("tgTok").placeholder = TG.has_token ? "Almashtirish uchun yangi tokenni qo'ying" : "123456789:AAH...";
  $("tgBot").innerHTML = TG.bot ? `<span class="ok" style="font-weight:600">✓ Bot ulangan:</span> <a href="https://t.me/${esc(TG.bot)}" target="_blank" rel="noopener">@${esc(TG.bot)}</a>` : "";
  $("tgChats").innerHTML = TG.chats.map((c, i) => `<li><span style="font-size:18px">💬</span><b>${esc(c.title)} <span class="tp">· ${esc(c.id)}</span></b><label class="check" title="Kelish va ketish xabarlari"><input type="checkbox" data-ctur="davomat" data-ci="${i}"${c.davomat === false ? "" : " checked"}> Davomat</label>
    <label class="check" title="Kunlik uchirilgan qarzlar hisoboti"><input type="checkbox" data-ctur="qarz" data-ci="${i}"${c.qarz === false ? "" : " checked"}> Qarz</label><button class="btn danger sm" data-cdel="${i}">Olib tashlash</button></li>`).join("")
    || `<li><span class="muted">Hali chat qo'shilmagan — xabarlar hech qayerga yuborilmaydi.</span></li>`;
  $("tgChats").querySelectorAll("[data-cdel]").forEach(b => b.onclick = () => { TG.chats.splice(+b.dataset.cdel, 1); saveTg("Chat olib tashlandi"); });
  $("tgChats").querySelectorAll("[data-ctur]").forEach(x => x.onchange = () => { TG.chats[+x.dataset.ci][x.dataset.ctur] = x.checked; saveTg("Saqlandi"); });
  const all = !TG.terminals.length;
  $("tgTerms").innerHTML = (S ? S.terminals : []).map(t => `<label class="check"><input type="checkbox" value="${t.id}" ${all || TG.terminals.includes(t.id) ? "checked" : ""}> ${esc(t.name)}</label>`).join("") || `<span class="muted">Terminal yo'q</span>`;
  $("tgSkip").checked = TG.skip_repeat; $("tgAlerts").checked = TG.alerts !== false;
  $("tgSdDebt").checked = TG.sd_debt !== false; $("tgSdTime").value = TG.sd_debt_time || "21:00";
  const warn = TG.enabled && (!TG.has_token || !TG.chats.length);
  $("stTg").hidden = !warn;
  $("tgStat").innerHTML = [
    TG.sent ? `Bu ishga tushgandan beri yuborildi: <b>${TG.sent}</b> ta xabar${TG.last_ok ? " · oxirgisi " + fmtDT(TG.last_ok) : ""}` : "",
    TG.queue ? `Navbatda: ${TG.queue}` : "",
    TG.last_error ? `<span class="bad">Oxirgi xato: ${esc(TG.last_error)}</span>` : "",
    warn ? `<span class="bad">Bot yoqilgan, lekin ${!TG.has_token ? "token" : "chat"} kiritilmagan.</span>` : ""].filter(Boolean).join("<br>");
}
async function loadTg(){ TG = await j("/api/telegram"); $("tgFound").innerHTML = ""; paintTg(); }
$("tgSdNow").onclick = async () => {
  showErr("tgErr", ""); const b = $("tgSdNow"), old = b.textContent; b.disabled = true; b.textContent = "Yuborilmoqda…";
  try{ if (await saveTg()){ const d = await post("/api/sdpaid/send", {date: today});
    showOk("tgOk", `✓ Bugungi uchirilgan qarzlar hisoboti ${d.sent} ta chatga yuborildi`); if (d.error) showErr("tgErr", d.error); } }
  catch(e){ if (e.message !== "auth") showErr("tgErr", e.message); }
  finally{ b.disabled = false; b.textContent = old; }
};
async function saveTg(okMsg, extra){
  showErr("tgErr", "");
  try{ const d = await post("/api/telegram/save", {...tgForm(), ...(extra || {})}); TG = d; paintTg(); if (okMsg) showOk("tgOk", okMsg); return true; }
  catch(e){ showErr("tgErr", e.message); loadTg().catch(() => {}); return false; }
}
$("tgTokForm").onsubmit = e => { e.preventDefault(); $("tgTokSave").click(); };   // tokenni yozib Enter bosilsa — saqlash
$("tgTokSave").onclick = async () => {
  const token = $("tgTok").value.trim(); if (!token) return showErr("tgErr", "Tokenni kiriting");
  const b = $("tgTokSave"); b.disabled = true; b.textContent = "Tekshirilmoqda…";
  const ok = await saveTg("Token saqlandi", {token, enabled: TG.has_token ? $("tgOn").checked : true});
  if (ok) $("tgTok").value = "";
  b.disabled = false; b.textContent = "Saqlash";
};
$("tgOn").onchange = () => saveTg($("tgOn").checked ? "Bot yoqildi" : "Bot o'chirildi");
$("tgSave").onclick = () => saveTg("Saqlandi");
$("tgFind").onclick = async () => {
  const b = $("tgFind"); b.disabled = true; showErr("tgErr", "");
  try{
    const d = await post("/api/telegram/find_chats");
    const have = new Set(TG.chats.map(c => c.id));
    const list = d.chats.filter(c => !have.has(c.id));
    $("tgFound").innerHTML = list.map(c => `<li><span style="font-size:18px">${c.type === "shaxsiy" ? "👤" : c.type === "kanal" ? "📢" : "👥"}</span><b>${esc(c.title)} <span class="tp">· ${esc(c.type)} · ${esc(c.id)}</span></b><button class="btn sm" data-add="${esc(c.id)}" data-title="${esc(c.title)}">+ Qo'shish</button></li>`).join("")
      || `<li><span class="muted">${d.chats.length ? "Topilgan chatlarning hammasi qo'shilgan." : `Hech narsa topilmadi. Telegram'da ${d.bot ? "@" + esc(d.bot) : "botingiz"}ga <b>/start</b> yozing (yoki guruhda xabar yozing) va yana bosing.`}</span></li>`;
    $("tgFound").querySelectorAll("[data-add]").forEach(x => x.onclick = () => { TG.chats.push({id: x.dataset.add, title: x.dataset.title}); x.closest("li").remove(); saveTg("Chat qo'shildi"); });
  }catch(e){ showErr("tgErr", e.message); }
  finally{ b.disabled = false; }
};
$("tgManualAdd").onclick = () => {
  const id = $("tgManual").value.trim(); if (!id) return;
  TG.chats.push({id, title: id}); $("tgManual").value = ""; saveTg("Chat qo'shildi");
};
$("tgTest").onclick = async () => {
  const b = $("tgTest"); b.disabled = true; b.textContent = "Yuborilmoqda…"; showErr("tgErr", "");
  try{ if (await saveTg()){ const d = await post("/api/telegram/test"); showOk("tgOk", `✓ Sinov xabari ${d.sent} ta chatga yuborildi — Telegram'ni tekshiring`); loadTg(); } }
  catch(e){ showErr("tgErr", e.message); }
  finally{ b.disabled = false; b.textContent = "✈️ Sinov xabari yuborish"; }
};

/* --- salesdoc */
function paintSd(d){
  $("sdOn").hidden = !d.connected;
  $("sdInfo").textContent = [d.username ? d.username + " @ " + d.host : "", d.connected_at ? "· ulangan: " + fmtDT(d.connected_at) : ""].filter(Boolean).join(" ");
  if (d.host) $("sdHost").value = d.host;
  if (d.username && !$("sdUser").value) $("sdUser").value = d.username;
  $("sdPassLbl").textContent = d.connected ? "Parol (saqlangan — almashtirish uchun yangisini yozing)" : "Parol";
  $("sdBtn").textContent = d.connected ? "Saqlash" : "Ulash";
}
async function loadSd(){ paintSd(await j("/api/salesdoc")); loadFirms(); }
/* --- Garnier (alohida SalesDoc) va Linko (app.linko.uz) — qarzdorlik uchun */
const FIRM_TXT = {
  garnier: {host: "SalesDoc manzili", ph: "rafiqgarnier.salesdoc.io", user: "SalesDoc logini", hint: "Garnier SalesDoc saytiga qaysi login va parol bilan kirsangiz, shuni yozing."},
  linko: {host: "Server", ph: "babystill", user: "Linko logini", hint: "app.linko.uz kirish oynasidagi «Сервер», login va parol. SMS kod so'raydigan akkaunt bilan ulab bo'lmaydi."},
};
function paintFirms(d){
  $("firmBox").innerHTML = Object.values(d).map(x => { const t = FIRM_TXT[x.firm] || FIRM_TXT.garnier;
    return `<form class="card" data-firm="${x.firm}" autocomplete="off" style="max-width:560px;padding:16px 18px;margin:0 0 14px">
      <h3 style="margin:0 0 6px">${esc(x.name)} ${x.connected ? '<span class="ok" style="font-size:13px;font-weight:600">✓ ulangan</span>' : '<span class="muted" style="font-size:13px">ulanmagan</span>'}</h3>
      ${x.connected ? `<p class="muted" style="margin:0 0 10px;font-size:12.5px">${esc(x.username)} @ ${esc(x.host)} · ${x.clients} ta mijoz topildi${x.ok_at ? " · oxirgi ma'lumot: " + esc(fmtDT(x.ok_at)) : ""}</p>` : `<p class="muted" style="margin:0 0 10px;font-size:12.5px">${t.hint}</p>`}
      ${x.error ? `<p class="bad" style="margin:0 0 10px;font-size:12.5px">⚠ ${esc(x.error)}</p>` : ""}
      <label class="field"><span>${t.host}</span><input name="host" value="${esc(x.host || "")}" autocapitalize="off" spellcheck="false" placeholder="${t.ph}"></label>
      <div class="row2">
        <label class="field"><span>Login</span><input name="username" value="${esc(x.username || "")}" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="${t.user}"></label>
        <label class="field"><span>${x.connected ? "Parol (saqlangan — almashtirish uchun yangisini yozing)" : "Parol"}</span><input name="password" type="password" autocomplete="new-password"></label>
      </div>
      <button class="btn" type="submit">${x.connected ? "Saqlash" : "Ulash"}</button>
      ${x.connected ? '<button class="btn danger sm" type="button" data-off style="margin-left:8px">Uzish</button>' : ""}
      <div class="ferr"></div><div class="okmsg"></div></form>`; }).join("");
  $("firmBox").querySelectorAll("form[data-firm]").forEach(fm => {
    const f = fm.dataset.firm, nm = d[f].name, err = fm.querySelector(".ferr"), ok = fm.querySelector(".okmsg");
    fm.onsubmit = async ev => {
      ev.preventDefault(); err.textContent = ""; ok.textContent = "";
      const b = fm.querySelector("[type=submit]"), txt = b.textContent; b.disabled = true; b.textContent = "Tekshirilmoqda… (1-2 daqiqa)";
      try{
        const r = await post("/api/firms/save", {firm: f, host: fm.host.value.trim(), username: fm.username.value.trim(), password: fm.password.value});
        paintFirms({...d, [f]: r});
        const fm2 = $("firmBox").querySelector(`form[data-firm="${f}"]`);
        fm2.querySelector(".okmsg").textContent = `✓ ${nm} ulandi: ${r.found} ta mijoz, ${r.open} ta ochiq qarz topildi`;
      }catch(e){ if (e.message !== "auth"){ err.textContent = e.message; b.textContent = txt; } }
      finally{ b.disabled = false; }
    };
    const off = fm.querySelector("[data-off]");
    if (off) off.onclick = async () => {
      if (!confirm(`${nm} ulanishini uzasizmi? (Login/parol dashboarddan o'chiriladi; ${nm} mijozlari yana qo'lda hisoblanadi.)`)) return;
      try{ const r = await post("/api/firms/save", {firm: f, disconnect: true}); paintFirms({...d, [f]: r}); }
      catch(e){ if (e.message !== "auth") err.textContent = e.message; }
    };
  });
}
async function loadFirms(){ try{ paintFirms(await j("/api/firms")); }catch(e){} }
$("sdForm").onsubmit = async ev => {
  ev.preventDefault(); showErr("sdErr", "");
  const username = $("sdUser").value.trim(), password = $("sdPass").value, host = $("sdHost").value.trim();
  if (!username) return showErr("sdErr", "Loginni kiriting");
  const b = $("sdBtn"), txt = b.textContent; b.disabled = true; b.textContent = "Tekshirilmoqda…";
  try{ const d = await post("/api/salesdoc/save", {host, username, password}); $("sdPass").value = ""; paintSd(d); showOk("sdOk", "✓ SalesDoc ulandi"); }
  catch(e){ showErr("sdErr", e.message); b.textContent = txt; }
  finally{ b.disabled = false; }
};
$("sdOff").onclick = async () => {
  if (!confirm("SalesDoc ulanishini uzasizmi? (Login/parol dashboarddan o'chiriladi, SalesDoc'dagi ma'lumotlarga hech narsa qilinmaydi.)")) return;
  paintSd(await post("/api/salesdoc/save", {disconnect: true})); $("sdUser").value = "";
};

/* --- oyliklar API */
const OY_FN = {emp: "Xodim ID", name: "Ism", time: "Vaqt", date: "Sana", status: "Kirdi/ketdi", serial: "Tartib raqami", rid: "Yozuv ID", photo: "Rasm", verify: "Usul", term: "Terminal"};
function oyAuthUi(){
  const a = $("oyAuth").value;
  $("oyHdrF").hidden = a !== "header"; $("oyPrmF").hidden = a !== "query"; $("oyKeyF").hidden = a === "none";
}
$("oyAuth").onchange = oyAuthUi;
function oyFields(f){
  return f ? Object.entries(f).map(([k, v]) => `<span class="tp" style="margin-right:10px">${esc(OY_FN[k] || k)}: <b>${esc(v)}</b></span>`).join("") : "";
}
function paintOy(d){
  $("oyOn").hidden = !d.connected;
  $("stOy").hidden = !(d.connected && d.last_error);
  const st = d.last_error ? `· ⚠ ${d.last_error}` : d.last_ok ? `· oxirgi tekshiruv ${fmtDT(d.last_ok)}, ${d.last_rows} ta yozuv, ${d.last_added} ta yangi` : "";
  $("oyInfo").textContent = [d.terminal ? "→ " + d.terminal : "", d.connected_at ? "· ulangan: " + fmtDT(d.connected_at) : "", st].filter(Boolean).join(" ");
  $("oyTerm").innerHTML = (S.terminals || []).map(t => `<option value="${t.id}">${esc(t.name)}</option>`).join("");
  if (d.terminal_id) $("oyTerm").value = d.terminal_id;
  if (d.url) $("oyUrl").value = d.url;
  if (d.auth) $("oyAuth").value = d.auth;
  if (d.header) $("oyHdr").value = d.header;
  if (d.param) $("oyPrm").value = d.param;
  if (d.interval) $("oyInt").value = d.interval;
  $("oyTg").checked = !!d.notify;
  $("oyKeyLbl").textContent = d.has_key ? `API kaliti (saqlangan ${d.key_hint} — almashtirish uchun yangisini yozing)` : "API kaliti (token)";
  $("oyBackF").hidden = !!d.connected;
  $("oyBtn").textContent = d.connected ? "Saqlash" : "Ulash";
  oyAuthUi();
  if (d.connected && d.fields && !$("oyPrev").dataset.test) $("oyPrev").innerHTML = `<div class="muted" style="font-size:12.5px;margin-bottom:6px">Aniqlangan maydonlar:</div>${oyFields(d.fields)}`;
}
async function loadOy(){ paintOy(await j("/api/oyliklar")); }
function oyBody(){
  return {url: $("oyUrl").value.trim(), auth: $("oyAuth").value, key: $("oyKey").value.trim(), header: $("oyHdr").value.trim(),
          param: $("oyPrm").value.trim(), terminal_id: +$("oyTerm").value, interval: +$("oyInt").value,
          notify: $("oyTg").checked, backfill: +$("oyBack").value};
}
$("oyTest").onclick = async () => {
  showErr("oyErr", ""); $("oyPrev").innerHTML = "";
  const b = $("oyTest"), txt = b.textContent; b.disabled = true; b.textContent = "Tekshirilmoqda…";
  try{
    const d = await post("/api/oyliklar/test", oyBody());
    $("oyPrev").dataset.test = "1";
    const st = {checkIn: "Kirdi", checkOut: "Ketdi", breakIn: "Kirdi", breakOut: "Ketdi", overtimeIn: "Kirdi", overtimeOut: "Ketdi"};
    $("oyPrev").innerHTML = `<div class="okmsg" style="display:block">✓ API ishladi — oxirgi 7 kunda ${d.rows} ta o'tish topildi</div>
      <div style="margin:8px 0">${oyFields(d.fields)}</div>
      ${Object.keys(d.terminals || {}).length ? `<div style="margin:0 0 8px;font-size:13px">Terminallar: ${Object.entries(d.terminals).map(([a, b]) => `<span class="tp" style="margin-right:10px">oyliklarda «${esc(a)}» → bizda <b>${esc(b)}</b></span>`).join("")}</div>` : ""}
      ${d.sample.length ? `<div class="tablewrap"><table><thead><tr><th>ID</th><th>Ism</th><th>Vaqt</th><th>Terminal</th><th>Kirdi/ketdi</th><th>Rasm</th></tr></thead><tbody>${
        d.sample.map(e => `<tr><td class="num">${esc(e.emp)}</td><td>${esc(e.name) || '<span class="muted">—</span>'}</td><td class="num">${esc(fmtDT(e.time))}</td><td>${esc(e.term)}</td><td>${st[e.status] || '<span class="muted">—</span>'}</td><td>${e.photo ? "✓" : '<span class="muted">—</span>'}</td></tr>`).join("")
      }</tbody></table></div>` : ""}`;
  }catch(e){ showErr("oyErr", e.message); }
  finally{ b.disabled = false; b.textContent = txt; }
};
$("oyForm").onsubmit = async ev => {
  ev.preventDefault(); showErr("oyErr", "");
  const b = $("oyBtn"), txt = b.textContent; b.disabled = true; b.textContent = "Ulanmoqda…";
  try{
    const d = await post("/api/oyliklar/save", oyBody());
    $("oyKey").value = ""; delete $("oyPrev").dataset.test; paintOy(d);
    showOk("oyOk", `✓ Saqlandi — ${d.last_added || 0} ta yangi o'tish olindi`); pollState();
  }catch(e){ showErr("oyErr", e.message); b.textContent = txt; }
  finally{ b.disabled = false; }
};
$("oyNow").onclick = async () => {
  showErr("oyStErr", "");
  const b = $("oyNow"), txt = b.textContent; b.disabled = true; b.textContent = "Yuklanmoqda…";
  try{ const d = await post("/api/oyliklar/sync", {days: +$("oyDays").value}); paintOy(d); showOk("oyStOk", `✓ ${d.added} ta yangi o'tish qo'shildi`); pollState(); }
  catch(e){ showErr("oyStErr", e.message); loadOy(); }
  finally{ b.disabled = false; b.textContent = txt; }
};
$("oyOff").onclick = async () => {
  if (!confirm("Oyliklar ulanishini uzasizmi? (Kalit dashboarddan o'chiriladi. Olingan o'tishlar qoladi, oyliklardagi ma'lumotlarga hech narsa qilinmaydi.)")) return;
  delete $("oyPrev").dataset.test; $("oyPrev").innerHTML = ""; $("oyUrl").value = "";
  paintOy(await post("/api/oyliklar/save", {disconnect: true}));
};

/* --- ish vaqti */
function loadGeneral(){ $("gWs").value = S.work_start; $("gGap").value = S.repeat_gap_seconds; $("gShift").value = S.max_shift_hours || 20; }
$("genForm").onsubmit = async ev => {
  ev.preventDefault(); showErr("gErr", "");
  try{ await post("/api/settings", {work_start: $("gWs").value, repeat_gap_seconds: $("gGap").value, max_shift_hours: $("gShift").value}); showOk("gOk", "Saqlandi"); pollState(); }
  catch(e){ showErr("gErr", e.message); }
};

/* ---------- ishga tushirish */
function holatKeldi(s){ const u = s.unlinked; $("stUnl").hidden = !u; $("stUnl").textContent = u; }
async function boshla(){
  await pollState();
  manzilOch();
  const stat = () => { if (pollOk("state", 5000)) pollState(); };
  document.onvisibilitychange = () => { if (!document.hidden && me) stat(); };
  timers.push(setInterval(stat, 5000), setInterval(() => { if (curTab === "holat" && !document.hidden) loadTerm(); }, 30000));
}
sahifaOch({
  nav: TER ? "terminallar" : "settings", sarlavha: TER ? "Terminallar" : "Sozlamalar", boshla, holat: holatKeldi,
  navbatOzgardi: () => { pollState(); if (ST) loadStaff(); },
});
