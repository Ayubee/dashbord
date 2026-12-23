/* Qarzdorlik sahifasi: mijozlar qarzi, uchirilgan pullar, to'lov va'dasi, Excel. Davomat ma'lumoti bu yerda ishlatilmaydi. */
/* ---------- QARZDORLIK sahifasi */
var dqOn = "";   // tanlangan o'tgan kun (bo'sh — bugun, jonli)
let DQ = null, dqSeq = 0, dqCur = null, dqDays = 1, dqCard = "", dqVdSub = "", dqBy = "jav", dqFlat = false;
const dqGOpen = new Set();   // ochilgan agent/javobgar guruhlari
let dqSel = null;            // belgilash rejimi: Map(ckey → mijoz nomi); null — rejim o'chiq
const dqOpen = c => c.left > 0.005;
// kurs: so'mdagi qarzlarni $da ham ko'rsatish (faqat admin; shu qurilmada saqlanadi)
let dqKurs = 0, dqUsdOn = false;
try{ dqKurs = +localStorage.getItem("dq-kurs") || 0; dqUsdOn = localStorage.getItem("dq-usd") === "1"; }catch(e){}
const dqConv = () => vdAdmin && dqUsdOn && dqKurs > 0;
const dqUz$ = v => dqConv() && v > 0.005 ? `<small class="cv">≈ ${usd(v / dqKurs)} $</small>` : "";
const dqKursSave = () => { try{ localStorage.setItem("dq-kurs", dqKurs || ""); localStorage.setItem("dq-usd", dqUsdOn ? "1" : ""); }catch(e){} };
$("dqKurs").value = dqKurs ? String(dqKurs) : "";
$("dqKurs").oninput = () => {
  dqKurs = parseFloat($("dqKurs").value.replace(/[\s\u00a0]/g, "").replace(",", ".")) || 0;
  dqKursSave(); if (dqUsdOn) renderDq();
};
$("dqUsd").onclick = () => {
  if (!dqUsdOn && !(dqKurs > 0)){ $("dqKurs").focus(); return toast("Avval kursni kiriting (1 $ necha so'm)"); }
  dqUsdOn = !dqUsdOn; dqKursSave(); renderDq();
};
// filtrlar — bitta tugma, ichida bo'limlar (bosilsa variantlari ochiladi); qiymat yashirin <select>larda turadi
const DQ_FM = [["dqJav", () => dqBy === "agent" ? "Agent" : "Javobgar"], ["dqHol", () => "Holat"], ["dqSrc", () => "Manba"],
  ["dqCur", () => "Valyuta"], ["dqMud", () => "To'lov muddati"], ["dqVd", () => "To'lov va'dasi"]];
const DQ_FID = ["dqJav", "dqHol", "dqSrc", "dqCur", "dqMud", "dqVd"];   // filtr tanlovlari
// qoldiq summasi bo'yicha filtr: mijozning shu valyutadagi hamma qarzi yig'indisi solishtiriladi
let dqSumMin = 0, dqSumMax = 0;
const dqSumOn = () => dqSumMin > 0 || dqSumMax > 0;
const dqSumMatn = () => !dqSumOn() ? "Hammasi" : `${dqSumMin ? sum(dqSumMin) : "0"} – ${dqSumMax ? sum(dqSumMax) : "…"} ${$("dqCur").value === "usd" ? "$" : "so'm"}`;
const dqTozala = () => { DQ_FID.forEach(id => $(id).value = ""); dqSumMin = dqSumMax = 0; };
const dqMudOk = (c, f) => { if (!f) return true; if (!c.srok) return f === "yoq"; const n = dayDiff(dqRef(), c.srok);
  return f === "otgan" ? n < 0 : f === "bugun" ? n === 0 : f === "hafta" ? n > 0 && n <= 7 : f === "keyin" ? n > 7 : false; };
let dqFmSec = "";
// jadval ustuni sarlavhasini bosib saralash: 1-bosish — summalar kattadan, matn/sana A→Z; 2-bosish — teskari; 3-bosish — odatiy
let dqSortK = "", dqSortD = 1;
try{ const v = JSON.parse(localStorage.getItem("dq-sort") || "null"); if (v && v.k){ dqSortK = v.k; dqSortD = v.d === -1 ? -1 : 1; } }catch(e){}
const dqColl = new Intl.Collator("uz", {numeric: true, sensitivity: "base"});
const DQ_SORT = {
  client: {t: "s", f: c => c.client}, src: {t: "s", f: c => SRC_N[c.source] || c.source},
  who: {t: "s", f: (c, ag) => ag ? c.agent : c.javobgar}, holat: {t: "s", f: c => c.holat},
  odate: {t: "d", f: c => c.odate}, srok: {t: "d", f: c => c.srok},
  base: {t: "a", f: c => c.base}, total: {t: "a", f: c => c.total}, pct: {t: "n", f: c => c.base ? c.total / c.base : 0},
  left: {t: "a", f: c => c.left}, paid: {t: "a", f: c => c.paid}, promise: {t: "d", f: c => c.promise}, comment: {t: "s", f: c => c.comment}};
// summalar: kurs kiritilgan bo'lsa $ so'mga o'girib solishtiriladi, aks holda so'm qatorlari avval, keyin $
const dqAmt = (c, v) => c.currency === "usd" && dqKurs > 0 ? v * dqKurs : v;
function dqCmp(k, ag){
  const def = DQ_SORT[k];
  return (a, b) => {
    if (def.t === "a"){
      if (a.currency !== b.currency && !(dqKurs > 0)) return a.currency === "uzs" ? -1 : 1;
      return dqSortD * (dqAmt(a, def.f(a)) - dqAmt(b, def.f(b)));
    }
    if (def.t === "n") return dqSortD * (def.f(a) - def.f(b));
    const x = String(def.f(a, ag) || "").trim(), y = String(def.f(b, ag) || "").trim();
    const ex = !x || x.startsWith("—"), ey = !y || y.startsWith("—");
    if (ex || ey) return ex - ey;                       // bo'shlar doim oxirida
    return dqSortD * (def.t === "d" ? (x < y ? -1 : x > y ? 1 : 0) : dqColl.compare(x, y));
  };
}
function dqSortClick(k){
  const first = ["a", "n"].includes(DQ_SORT[k].t) ? -1 : 1;
  if (dqSortK !== k){ dqSortK = k; dqSortD = first; }
  else if (dqSortD === first) dqSortD = -first;
  else { dqSortK = ""; dqSortD = 1; }
  try{ localStorage.setItem("dq-sort", JSON.stringify({k: dqSortK, d: dqSortD})); }catch(e){}
  renderDq();
}
function renderFm(){
  const list = DQ_FM.filter(([id]) => id !== "dqVd" || vdAdmin), n = list.filter(([id]) => $(id).value).length + (dqSumOn() ? 1 : 0);
  $("dqFmBtn").innerHTML = `☰ Filtrlar${n ? `<span class="fmn">${n}</span>` : ""}`; $("dqFmBtn").classList.toggle("on", !!n);
  const pop = $("dqFmPop"); if (pop.hidden) return;
  pop.innerHTML = list.map(([id, lab]) => { const el = $(id), op = dqFmSec === id, cur = el.value && el.selectedIndex >= 0 ? el.options[el.selectedIndex].textContent : "Hammasi";
    return `<div class="fmsec"><button type="button" class="fmh" data-fs="${id}"><span class="ar">${op ? "▾" : "▸"}</span><span>${lab()}</span><span class="fmv${el.value ? " on" : ""}">${esc(cur)}</span></button>
      ${op ? `<div class="fml">${[...el.options].map(o => `<button type="button" data-fo="${esc(o.value)}" class="${o.value === el.value ? "on" : ""}">${esc(o.value ? o.textContent : "Hammasi")}</button>`).join("")}</div>` : ""}</div>`; }).join("")
    + `<div class="fmsec"><button type="button" class="fmh" data-fs="sum"><span class="ar">${dqFmSec === "sum" ? "▾" : "▸"}</span><span>Qoldiq summasi</span><span class="fmv${dqSumOn() ? " on" : ""}">${dqSumMatn()}</span></button>
      ${dqFmSec === "sum" ? `<div class="fmsum"><input class="inp" id="dqSmin" inputmode="decimal" placeholder="dan" aria-label="Summa: dan" value="${dqSumMin || ""}"><input class="inp" id="dqSmax" inputmode="decimal" placeholder="gacha" aria-label="Summa: gacha" value="${dqSumMax || ""}"><button type="button" class="btn sm" id="dqSok">Qo'llash</button><small class="muted">${$("dqCur").value === "usd" ? "Dollardagi" : "So'mdagi"} qarzlar bo'yicha. Valyutani yuqorida almashtiring.</small></div>` : ""}</div>`
    + (n ? `<button type="button" class="link fmclr" id="dqFmClr">✕ Filtrlarni tozalash</button>` : "");
  pop.querySelectorAll("[data-fs]").forEach(b => b.onclick = () => { dqFmSec = dqFmSec === b.dataset.fs ? "" : b.dataset.fs; renderFm(); });
  pop.querySelectorAll("[data-fo]").forEach(b => b.onclick = () => { $(dqFmSec).value = b.dataset.fo; dqFmSec = ""; renderDq(); });
  if ($("dqSok")){
    const son = id => Math.max(0, parseFloat($(id).value.replace(/[\s\u00a0]/g, "").replace(",", ".")) || 0);
    const ok = () => { const a = son("dqSmin"), b = son("dqSmax"); if (b && b < a) return toast("«Gacha» summasi «dan»dan kichik bo'lmasin");
      dqSumMin = a; dqSumMax = b; if (dqSumOn() && !$("dqCur").value) $("dqCur").value = "uzs"; dqFmSec = ""; renderDq(); };
    $("dqSok").onclick = ok; for (const id of ["dqSmin", "dqSmax"]) $(id).onkeydown = e => { if (e.key === "Enter"){ e.preventDefault(); ok(); } };
  }
  if ($("dqFmClr")) $("dqFmClr").onclick = () => { dqTozala(); dqFmSec = ""; renderDq(); };
}
const dqFmClose = () => { $("dqFmPop").hidden = true; dqFmSec = ""; };
$("dqFmBtn").onclick = () => { const p = $("dqFmPop"); if (p.hidden){ p.hidden = false; renderFm(); popFit(p); } else dqFmClose(); };
$("dqFmPop").addEventListener("click", e => e.stopPropagation());
document.addEventListener("click", e => { if (!$("dqFmPop").hidden && !$("dqFm").contains(e.target)) dqFmClose(); });
document.addEventListener("keydown", e => { if (e.key === "Escape" && !$("dqFmPop").hidden) dqFmClose(); });
const dqAg = c => c.agent || "— (ko'rsatilmagan)";
const dqWho = c => dqBy === "agent" ? dqAg(c) : c.javobgar;
function dqJavFill(){
  const ag = dqBy === "agent";
  fillSel("dqJav", ag ? "Hamma agentlar" : "Hamma javobgarlar", DQ ? [...new Set(DQ.clients.map(dqWho))].sort((a, b) => a.localeCompare(b)) : []);
  $("dqJav").title = ag ? "Agent bo'yicha" : "Javobgar bo'yicha";
  $$("#dqBy [data-by]").forEach(b => b.classList.toggle("on", b.dataset.by === dqBy)); $("dqByS").checked = ag;
}
$("dqByS").onchange = () => { dqBy = $("dqByS").checked ? "agent" : "jav"; $("dqJav").value = ""; dqGOpen.clear(); dqJavFill(); renderDq(); };
const DQ_PER = {1: "Bugun", 7: "7 kunda", 15: "15 kunda", 30: "1 oyda"};
// davr nomi: o'tgan kun tanlangan bo'lsa — «14.12 kuni», «14.12 gacha 7 kunda»
const dqPer = () => !dqOn ? DQ_PER[dqDays] || "Bugun" : dqDays === 1 ? `${ddmm(dqOn).slice(0, 5)} kuni` : `${ddmm(dqOn).slice(0, 5)} gacha ${DQ_PER[dqDays]}`;
// davr boshidan nusxa bo'lmasa — haqiqiy sanalar: «13.12 – 22.12»
const dqPerD = () => dqDays > 1 && DQ && DQ.from > DQ.from_want ? `${ddmm(DQ.from).slice(0, 5)} – ${ddmm(dqRef()).slice(0, 5)}` : dqPer();
const dqOwnSet = () => new Set((DQ && DQ.own) || []);
// bazadagi yozuv (kalit) o'zgarmaydi, ekranda to'g'ri imloda ko'rsatiladi
const HOL_N = {Unmaydigon: "Unmaydigan", Nomalum: "Noma'lum"}, holN = h => HOL_N[h] || h || "";
const SRC_N = {salesdoc: "SalesDoc", qolda: "Qo'lda", garnier: "Garnier", linko: "Linko"};
const dqPc = (p, s) => s ? (p / s * 100).toFixed(1).replace(".", ",") + "%" : "—";
let dqReT = 0;
// shu oyda to'langan: alohida so'rov — sekin kelsa yoki xato bo'lsa, ro'yxat kutib qolmaydi
let dqOyMa = null, dqOySeq = 0;
async function loadOyTolov(){
  const seq = ++dqOySeq;
  let d; try{ d = await j("/api/dq/oy" + (dqOn ? "?date=" + dqOn : "")); }catch(e){ if (e.message === "auth") return; d = {ok: false, xato: e.message}; }
  if (seq !== dqOySeq) return;
  if (d.errors && !d.ok && d.qolda && d.n) d.errors.push(`qo'lda kiritilgani ${mny(d.qolda.uzs, "uzs")} · ${mny(d.qolda.usd, "usd")}`);
  dqOyMa = d; if (DQ && !DQ.error) renderDq();
}
async function loadDq(fresh){
  clearTimeout(dqReT);
  const seq = ++dqSeq;
  $("dqUpd").textContent = "Yuklanmoqda…";
  if (!DQ) $("dqBody").innerHTML = `<div class="skel" role="status" aria-label="Yuklanmoqda">${"<i></i>".repeat(7)}</div>`;
  loadOyTolov();
  try{
    const d = await j("/api/dq?days=" + dqDays + (dqOn ? "&date=" + dqOn : "") + (fresh === true ? "&fresh=1" : ""));
    if (seq !== dqSeq) return;
    xatoQutisi("dqXato", "");
    DQ = d; vdAdmin = !!d.admin; $("dqKursBox").hidden = !vdAdmin; vdIndex(); if (!vdAdmin) $("dqVd").value = "";
    $("dqNot").hidden = d.connected !== false;
    const fErr = Object.values(d.firms || {}).filter(x => x.connected && x.error).map(x => `${x.name}: ${x.error} — ${x.name} qarzlari oxirgi olingan holat bo'yicha`);
    if (d.kirim && d.kirim.errors && d.kirim.errors.length) fErr.push(`Kirim summa (to'lovlar): ${d.kirim.errors.join("; ")}${d.kirim.ok ? "" : " — qarz kamayishidan hisoblandi"}`);
    fErr.push(...(d.notes || []), ...(d.davr || []));
    const ikki = v => ["uzs", "usd"].filter(x => v[x] > 0.005).map(x => mny(v[x], x)).join(" · ");
    if (d.yoqolgan && d.yoqolgan.n) fErr.push(`SalesDoc'dan o'chirilgan yoki bekor qilingan ${d.yoqolgan.n} ta yuk «uchirildi» ichida ko'rinyapti, lekin to'lov emas: ${ikki(d.yoqolgan)}`);
    if (d.ortiq && d.ortiq.n) fErr.push(`Ortiqcha to'lov (SalesDoc): ${d.ortiq.n} ta mijoz · ${ikki(d.ortiq)}`);
    if (d.late && d.late.n) fErr.push(`Shu sanali, lekin keyin kiritilgan yuklar (hisobga kirmagan): ${d.late.n} ta · ${["uzs", "usd"].filter(x => d.late[x] > 0.005).map(x => mny(d.late[x], x)).join(" · ")}`);
    const dup = d.clients.filter(c => c.dup); if (dup.length) fErr.push(`Takror bo'lishi mumkin: ${[...new Set(dup.map(c => c.client))].join(", ")}`);
    if (d.refreshing && !dqOn) dqReT = setTimeout(dqAgain, 9000);
    const eslat = [d.error || "", ...fErr].filter(Boolean);
    $("dqErr").hidden = !eslat.length; $("dqErr").open = !!d.error;
    $("dqErr").innerHTML = `<summary><b>${eslat.length} ta eslatma</b><span>${esc(eslat[0] || "")}</span></summary><ul>${eslat.map(x => `<li>${esc(x)}</li>`).join("")}</ul>`;
    if (d.empty && d.connected !== false) $("dqErr").innerHTML = "<summary><b>Boshlang'ich holat yo'q</b></summary> <b>Excel'dan yuklash</b> tugmasi bilan qarzdorlik Excel'ini yuklang (faqat sales varag'i olinadi).";
    if (d.base_day) $("dqOnIn").min = d.base_day;
    $("dqUpd").textContent = d.end_at ? `Excel: ${d.base_label}${d.upd_at ? ` (yangilangan ${fmtDT2(d.upd_at)})` : ""} → ${d.on ? `${ddmm(d.on)} kun oxiri` : `hozir ${hm(d.end_at)}`}` + (dqDays > 1 && d.from ? ` · davr: ${ddmm(d.from).slice(0, 5)} – ${d.on ? ddmm(d.on).slice(0, 5) : "bugun"}${d.from > d.from_want ? " (oldingi kunlar nusxasi yo'q)" : ""}` : "") : "";
    dqJavFill();
    fillSel("dqHol", "Hamma holatlar", [...new Set(d.clients.map(c => c.holat || "— (ko'rsatilmagan)"))].sort());
    for (const o of $("dqHol").options) if (o.value) o.textContent = holN(o.value);
    fillSel("dqSrc", "Hamma manbalar", [...new Set(d.clients.map(c => SRC_N[c.source] || c.source))].sort());
    $("dqJavList").innerHTML = (d.javobgars || []).map(n => `<option value="${esc(n)}">`).join("");
    $("dqAgList").innerHTML = [...new Set(d.clients.flatMap(c => [c.agent, c.agent0]).filter(Boolean))].sort((a, b) => a.localeCompare(b)).map(n => `<option value="${esc(n)}">`).join("");
    $("dqfHol").innerHTML = '<option value="">—</option>' + (d.holats || []).map(h => `<option value="${esc(h)}">${esc(holN(h))}</option>`).join("");
    renderDq();
  }catch(e){ if (seq === dqSeq && e.message !== "auth"){
    $("dqUpd").textContent = DQ ? "Ekrandagi ma'lumot eskirgan" : "";
    if (!DQ) $("dqBody").innerHTML = "";
    xatoQutisi("dqXato", `Qarzdorlikni yuklab bo'lmadi. ${e.message}`, () => loadDq(fresh)); } }
}
// yangisi fonda olinayotgan bo'lsa — tayyor bo'lgach jadval o'zi yangilanadi (oyna ochiq yoki yozilayotgan paytda emas)
function dqAgain(){
  if (dqOn || document.hidden) return;
  if (document.querySelector("[id^='m'].open") || document.activeElement && /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName)){ dqReT = setTimeout(dqAgain, 9000); return; }
  loadDq();
}
// sana tugmasi (faqat Qarzdorlikda): o'tgan kunni tanlash; bugun tanlansa — jonli holat
// brauzerning o'z kalendari o'rniga: o'zbekcha, sana tugmasi ostida ochiladi;
// tanlash mumkin: Excel boshlang'ich kunidan bugungacha
let dqCalM = "";   // ko'rsatilayotgan oy: "YYYY-MM"
const CAL_M = ["Yanvar", "Fevral", "Mart", "Aprel", "May", "Iyun", "Iyul", "Avgust", "Sentabr", "Oktabr", "Noyabr", "Dekabr"];
function dqCalPos(){
  const p = $("dqCal"), r = $("todayTxt").getBoundingClientRect(), W = document.documentElement.clientWidth, w = p.offsetWidth;
  p.style.top = Math.round(r.bottom + 6) + "px";
  p.style.left = Math.round(Math.max(8, Math.min(r.right - w, W - w - 8))) + "px";
}
function dqCalRender(){
  const t = today || localToday(), mn = $("dqOnIn").min || "", sel = dqOn || t;
  const [y, m] = dqCalM.split("-").map(Number), first = new Date(y, m - 1, 1), nd = new Date(y, m, 0).getDate();
  const lead = (first.getDay() + 6) % 7;   // dushanbadan boshlanadi
  const ym = k => `${k.getFullYear()}-${String(k.getMonth() + 1).padStart(2, "0")}`;
  const prev = ym(new Date(y, m - 2, 1)), next = ym(new Date(y, m, 1));
  let cells = "";
  for (let i = 0; i < lead; i++) cells += '<span class="cd x"></span>';
  for (let d = 1; d <= nd; d++){
    const v = `${dqCalM}-${String(d).padStart(2, "0")}`, off = v > t || (mn && v < mn) || (v < t && !!DQ && !!DQ.snap_days && !DQ.snap_days.includes(v));
    cells += `<button type="button" class="cd${v === sel ? " on" : ""}${v === t ? " td" : ""}" data-d="${v}"${off ? ` disabled${v < t && !(mn && v < mn) ? ' title="Bu kun uchun nusxa yo\'q"' : ""}` : ""}>${d}</button>`;
  }
  $("dqCal").innerHTML = `<div class="ch"><button type="button" data-m="${prev}" title="Oldingi oy"${mn && prev < mn.slice(0, 7) ? " disabled" : ""}>‹</button>
    <b>${CAL_M[m - 1]} ${y}</b><button type="button" data-m="${next}" title="Keyingi oy"${next > t.slice(0, 7) ? " disabled" : ""}>›</button></div>
    <div class="cg">${["Du", "Se", "Ch", "Pa", "Ju", "Sh", "Ya"].map(w => `<span class="cw">${w}</span>`).join("")}${cells}</div>
    <div class="cf"><span>${mn ? `${ddmm(mn)} dan bugungacha` : "Bugungacha"}</span><button type="button" data-d="${t}">Bugun</button></div>`;
  $("dqCal").querySelectorAll("[data-m]").forEach(b => b.onclick = e => { e.stopPropagation(); dqCalM = b.dataset.m; dqCalRender(); });
  $("dqCal").querySelectorAll("[data-d]").forEach(b => b.onclick = e => { e.stopPropagation(); dqCalClose(); $("dqOnIn").value = b.dataset.d; $("dqOnIn").onchange(); });
}
function dqCalClose(){ $("dqCal").hidden = true; }
$("todayTxt").onclick = e => {
  e.stopPropagation();
  if (!$("dqCal").hidden) return dqCalClose();
  dqCalM = (dqOn || today || localToday()).slice(0, 7);
  $("dqCal").hidden = false; dqCalRender(); dqCalPos();
};
// sarlavha paneli (blur/transform) ichida «fixed» buziladi — kalendar body'ga ko'chiriladi
document.body.appendChild($("dqCal"));
$("dqCal").onclick = e => e.stopPropagation();
document.addEventListener("click", () => { if (!$("dqCal").hidden) dqCalClose(); });
document.addEventListener("keydown", e => { if (e.key === "Escape" && !$("dqCal").hidden) dqCalClose(); });
addEventListener("resize", () => { if (!$("dqCal").hidden) dqCalPos(); });
addEventListener("scroll", () => { if (!$("dqCal").hidden) dqCalPos(); }, {passive: true});
$("dqOnIn").onchange = () => {
  const v = $("dqOnIn").value, t = today || localToday();
  const nv = !v || v >= t ? "" : v < ($("dqOnIn").min || "") ? $("dqOnIn").min : v;
  $("dqOnIn").style.pointerEvents = "";
  if (nv === dqOn) return; dqOn = nv; dateChip(); loadDq();
};
$("dqOnClr").onclick = () => { if (!dqOn) return; dqOn = ""; dateChip(); loadDq(); };
const fmtDT2 = t => /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(t || "") ? `${t.slice(8,10)}.${t.slice(5,7)} ${t.slice(11,16)}` : (t || "");
/* ---- To'lov va'dasi (faqat admin; server boshqalarga yubormaydi) */
const UZ_OY = ["Yanvar","Fevral","Mart","Aprel","May","Iyun","Iyul","Avgust","Sentabr","Oktabr","Noyabr","Dekabr"];
const UZ_OYDA = ["Yanvarda","Fevralda","Martda","Aprelda","Mayda","Iyunda","Iyulda","Avgustda","Sentabrda","Oktabrda","Noyabrda","Dekabrda"];
const dayDiff = (a, b) => Math.round((new Date(b + "T12:00:00") - new Date(a + "T12:00:00")) / 864e5);
let VD = {}, vdAdmin = false, vdCur = null;
const vdKey = c => c.source + "|" + c.ckey;
const vdOf = c => VD[vdKey(c)] || null;
const dqRef = () => dqOn || today || localToday();   // Qarzdorlikda hamma muddat shu sanadan sanaladi (o'tgan kun tanlansa — o'sha kun)
const dqRefT = (a, b) => dqOn ? b + ddmm(dqOn).slice(0, 5) : a;   // «bugun» yoki «20.12»
const vdKind = v => { const t = dqRef(); return !v ? "" : v.sana === t ? "today" : v.sana < t ? "late" : "future"; };
function vdBadge(v){
  if (!v) return "";
  const k = vdKind(v), txt = k === "today" ? dqRefT("📅 Bugun pul beradi", "📅 Va'da ") : k === "late" ? `📅 Va'da ${ddmm(v.sana)} edi` : `📅 ${ddmm(v.sana)}`;
  const tip = (v.izoh ? v.izoh + "\n" : "") + (v.excel ? "Jadvaldagi «Beriladigan sana»dan" : `Qo'ydi: ${v.kim || "—"}${v.qachon ? " · " + fmtDT2(v.qachon) : ""}`);
  return `<span class="vdb ${k === "future" ? "" : k}" title="${esc(tip)}">${txt}</span>`;
}
function vdMatch(c, f){
  const v = vdOf(c); if (!f) return true; if (!v) return false;
  const k = vdKind(v);
  if (f === "any") return true;
  const lateOpen = () => k === "late" && DQ.clients.some(x => vdKey(x) === vdKey(c) && x.left > 0.005);
  if (f === "late") return lateOpen();
  if (f === "today") return k === "today" || lateOpen();     // aytgan kunida bermaganlar — bugungiga qo'shiladi
  return k === f;
}
function renderVdBox(){
  const box = $("dqVdBox"), c = dqCur;
  box.hidden = !vdAdmin || !c; if (box.hidden){ box.innerHTML = ""; return; }
  const v = vdOf(c);
  box.innerHTML = `<div class="vdcard"><div class="vdt"><span>To'lov va'dasi</span>${v ? '<button class="link" type="button" id="vdEdit">O\'zgartirish</button>' : ""}</div>
    ${v ? `<div class="vdd">📅 ${ddmm(v.sana)} ${vdKind(v) === "future" ? `<span class="muted" style="font-size:13px;font-weight:500">${dayDiff(dqRef(), v.sana)} kundan keyin</span>` : vdBadge(v)}</div>${v.izoh ? `<div class="vdi">${esc(v.izoh)}</div>` : ""}
      <div class="vdw">${v.excel ? "Jadvaldagi «Beriladigan sana»dan (Excel yoki shu oynadagi maydon). Alohida va'da qo'yilsa, o'sha ko'rsatiladi." : `Qo'ydi: ${esc(v.kim || "—")}${v.qachon ? " · " + esc(fmtDT2(v.qachon)) : ""}`}</div>`
      : `<button class="btn ghost full" type="button" id="vdEdit">📅 Pul beradigan sanani belgilash</button>`}</div>`;
  $("vdEdit").onclick = () => openVd(c);
}
function vdFill(sel, items, first){ $(sel).innerHTML = `<option value="">${first}</option>` + items.map(([v, t]) => `<option value="${v}">${t}</option>`).join(""); }
function vdSet(d){ const [y, m, dd] = d ? d.split("-") : ["", "", ""];
  if (y && ![...$("vdY").options].some(o => o.value === y)) $("vdY").insertAdjacentHTML("beforeend", `<option value="${y}">${y}</option>`);
  $("vdY").value = y; $("vdM").value = m ? String(+m) : ""; $("vdD").value = dd ? String(+dd) : ""; vdPreview(); }
function vdRead(){
  const d = +$("vdD").value, m = +$("vdM").value, y = +$("vdY").value;
  if (!d || !m || !y) return {err: "Sanani to'g'ri kiriting (kun, oy, yil)"};
  const last = new Date(y, m, 0).getDate();
  if (d > last) return {err: `${UZ_OYDA[m - 1]} ${d}-kun yo'q` + (m === 2 && d === 29 ? ` (${y} kabisa yili emas)` : "")};
  return {v: `${y}-${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}`};
}
function vdPreview(){
  const r = vdRead(), el = $("vdPrev");
  if (r.err){ el.textContent = $("vdD").value && $("vdM").value && $("vdY").value ? "⚠ " + r.err : ""; el.style.color = r.err && $("vdY").value ? "var(--red)" : ""; return; }
  const n = dayDiff(localToday(), r.v);
  el.style.color = ""; el.textContent = uzDate(r.v) + " · " + (n === 0 ? "bugun" : n === 1 ? "ertaga" : n > 0 ? `${n} kundan keyin` : `${-n} kun oldin`);
}
async function openVd(c){
  vdCur = c; const v = vdOf(c), y = new Date().getFullYear();
  $("vdSub").textContent = `${c.client} · ${SRC_N[c.source] || c.source}`;
  vdFill("vdD", Array.from({length: 31}, (_, i) => [i + 1, i + 1]), "Kun");
  vdFill("vdM", UZ_OY.map((n, i) => [i + 1, n]), "Oy");
  vdFill("vdY", [y - 1, y, y + 1, y + 2].map(x => [x, x]), "Yil");
  vdSet(v ? v.sana : ""); $("vdIzoh").value = v ? v.izoh || "" : "";
  $("vdDel").hidden = !v || !!v.excel; showErr("vdErr", ""); $("vdJBox").hidden = true;
  openModal("mVd");
  try{
    const h = await j(`/api/dq/vada/jurnal?manba=${encodeURIComponent(c.source)}&ckey=${encodeURIComponent(c.ckey)}`);
    if (vdCur !== c) return;
    $("vdJ").innerHTML = h.rows.map(r => `<li><span class="muted">${esc(fmtDT2(r.qachon))} · ${esc(r.kim)}</span><br>${r.eski ? esc(r.eski) : "<i class='muted'>yo'q</i>"} → ${r.yangi ? esc(r.yangi) : "<i class='muted'>o'chirildi</i>"}</li>`).join("");
    $("vdJBox").hidden = !h.rows.length;
  }catch(e){}
}
async function vdSend(sana){
  const c = vdCur, btn = sana ? $("vdSave") : $("vdDel"); btn.disabled = true; showErr("vdErr", "");
  try{
    const d = await post("/api/dq/vada", {manba: c.source, ckey: c.ckey, client: c.client, sana, izoh: $("vdIzoh").value});
    DQ.vadalar = d.vadalar || []; vdIndex(); closeModal($("mVd")); renderDq(); renderVdBox();
    toast(sana ? "To'lov va'dasi saqlandi" : "Va'da o'chirildi");
  }catch(e){ if (e.message !== "auth") showErr("vdErr", e.message); }
  finally{ btn.disabled = false; }
}
function vdIndex(){
  VD = {}; for (const v of (DQ && DQ.vadalar) || []) VD[v.manba + "|" + v.ckey] = v;
  // jadvaldagi «Beriladigan sana» (Excel'dan yoki mijoz oynasida kiritilgan) — admin alohida va'da qo'ymagan bo'lsa
  for (const c of (DQ && DQ.clients) || []) if (c.promise && !VD[vdKey(c)])
    VD[vdKey(c)] = {manba: c.source, ckey: c.ckey, sana: c.promise, izoh: "", kim: "«Beriladigan sana»", qachon: "", excel: true};
}
for (const id of ["vdD", "vdM", "vdY"]) $(id).onchange = () => { showErr("vdErr", ""); vdPreview(); };
$$("[data-vdq]").forEach(b => b.onclick = () => { showErr("vdErr", ""); vdSet(addDays(localToday(), +b.dataset.vdq)); });
$("vdForm").onsubmit = ev => { ev.preventDefault(); const r = vdRead(); if (r.err) return showErr("vdErr", r.err); vdSend(r.v); };
$("vdDel").onclick = () => { if (confirm("To'lov va'dasi o'chirilsinmi?")) vdSend(""); };

// kartochkalar — bosilsa jadval shu bo'yicha filtrlanadi; so'm va $ bitta kartochkada
const DQ_LATE = 15;   // yuk chiqqan sanadan shuncha kundan ko'p o'tsa — muddati o'tgan
const dqOld = c => !!c.odate && dayDiff(c.odate, dqRef()) > DQ_LATE;
const dqVdLate = c => dqOpen(c) && vdKind(vdOf(c)) === "late";        // va'da / «Beriladigan sana» o'tib ketgan, qarzi hali bor
// «Unadigan · 15 kundan o'tgan»: yuk chiqqaniga 15 kundan ko'p bo'lgan yoki va'dasi o'tib ketgan
const dqLate = c => c.holat === "Unadigan" && (dqOld(c) || dqVdLate(c));
// «Unadigan» qarz uch qismga bo'linadi, har so'm faqat bittasida: va'dasi o'tgan mijozning hamma qarzi — «o'tgan»;
// qolganlarda har bir yuk o'z sanasi bo'yicha: 15 kundan oshgani — «o'tgan», sanasizi — «sanasi yo'q», qolgani — «o'tmagan»
function dqSplit(c){
  if (c.holat !== "Unadigan" || !dqPlain(c) || !dqOpen(c)) return {late: 0, nod: 0, fresh: 0, old: 0};
  const L = c.loads && c.loads.length ? c.loads : [["", c.odate, c.left, c.left, ""]], S = f => L.filter(f).reduce((a, l) => a + l[3], 0);
  const old = Math.min(S(ldLate), c.left), nod = Math.min(S(l => !l[1]), c.left - old);
  if (dqVdLate(c)) return {late: c.left, nod: 0, fresh: 0, old};
  const fr = c.left - old - nod;
  return {late: old, nod, fresh: fr > 0.02 ? fr : 0, old};
}
const DQ_PART = ["late", "nod", "fresh", "vd", "tom"];
const dqKAmt = (k, c) => k === "vd" ? dqExp(c, dqRef()).amt : k === "tom" ? dqExp(c, addDays(dqRef(), 1)).amt : !DQ_PART.includes(k) ? c.left : k === "late" && dqCard === "late" && dqVdSub === "old" ? dqSplit(c).old : dqSplit(c)[k];
// shu kartochka tanlanganda jadval, Excel va PDF ham faqat tegishli qismni ko'rsatadi (full — mijozning jami qarzi)
function dqPart(c){
  const k = dqCard, v = dqKAmt(k, c), all = k === "late" && dqVdLate(c) && dqVdSub !== "old";
  if (Math.abs(v - c.left) < 0.02) return c;
  if (k === "vd" || k === "tom") return {...c, _o: c, full: c.left, left: v, loads: (c.loads || []).filter(dqExp(c, k === "vd" ? dqRef() : addDays(dqRef(), 1)).f)};
  return {...c, _o: c, full: c.left, left: v, loads: (c.loads || []).filter(l => all || (k === "late" ? ldLate(l) : k === "nod" ? !l[1] : l[1] && !ldLate(l)))};
}
// «Kutilayotgan summa» — day kuni kutiladigan pul: 1) va'da / «Beriladigan sana» shu kun bo'lsa — mijozning hamma qarzi
// (va'dasi boshqa kunga bo'lsa — o'sha kuni); 2) va'dasi yo'q — to'lov muddati shu kun bo'lgan yuklar;
// 3) muddati ham yo'q yuk — chiqqaniga aynan 15 kun bo'lganda
function dqExp(c, day){
  const v = vdOf(c);
  if (!dqOpen(c)) return {amt: 0, kind: ""};
  if (v) return v.sana === day ? {amt: c.left, kind: "today", all: true} : {amt: 0, kind: ""};
  const L = c.loads && c.loads.length ? c.loads : [["", c.odate, c.left, c.left, c.srok]];
  const f = l => l[4] ? l[4] === day : !!l[1] && dayDiff(l[1], day) === DQ_LATE;
  const amt = Math.min(L.filter(f).reduce((a, l) => a + l[3], 0), c.left);
  return amt > 0.005 ? {amt, kind: "d15", f} : {amt: 0, kind: ""};
}
const dqExpKind = c => dqExp(c, dqRef()).kind;
// holat kartochkalari (unadigan / unmaydigan) — o'zimizning do'konlar va hodimlar qarzisiz (ular alohida)
const dqPlain = c => !dqOwnSet().has(c.ckey) && !c.staff;
// kirim (SalesDoc / Garnier «Оплаты клиентов») — filtr bo'lmasa jami, filtr bo'lsa — ko'rinayotgan mijozlarniki
const dqKirimOn = () => !!(DQ && DQ.kirim && DQ.kirim.ok);
const DQ_CARDS = [
  ["all", () => "Umumiy qarzdorlik", "red", () => true],
  ["own", () => "O'zimizning do'konlar", "orange", c => dqOwnSet().has(c.ckey)],
  ["staff", () => "Xodimlar qarzi", "orange", c => !!c.staff && !dqOwnSet().has(c.ckey)],
  ["bad", () => "Unmaydigan", "red", c => dqPlain(c) && c.holat === "Unmaydigon"],
  ["good", () => "Unadigan", "teal", c => dqPlain(c) && c.holat === "Unadigan"],
  ["late", () => `Unadigan · ${DQ_LATE} kundan o'tgan`, "red", c => dqKAmt("late", c) > 0.005 && (dqCard !== "late" || dqVdSub !== "vl" || dqVdLate(c))],
  ["nod", () => "Unadigan · sanasi yo'q", "orange", c => dqKAmt("nod", c) > 0.005],
  ["fresh", () => `Unadigan · ${DQ_LATE} kun o'tmagan`, "teal", c => dqKAmt("fresh", c) > 0.005],
  ["vd", () => "Kutilayotgan summa", "yel", c => { const k = dqExpKind(c); return !!k && (dqCard !== "vd" || !dqVdSub || k === dqVdSub); }],
  // bugun — «Kirim summa», boshqa davr yoki sana tanlansa — «Kirim summa · 7 kunda» kabi
  ["paid", () => dqPer() === "Bugun" ? "Kirim summa" : `Kirim summa · ${dqPerD()}`, "green", c => dqKirimOn() ? c.kirim > 0.005 : c.paid > 0.005],
  ["closed", () => "Qarzini uchirayotganlar", "green", c => c.total > 0.005],
  ["tom", () => dqOn ? `${ddmm(addDays(dqOn, 1)).slice(0, 5)} da kutilayotgan` : "Ertaga kutilayotgan", "yel", c => dqKAmt("tom", c) > 0.005],
];
const DQ_CARD_TIP = {all: "Hamma qolgan qarz", late: `Holati «Unadigan»: ${DQ_LATE} kundan oshgan yuklar qoldig'i; va'dasi / «Beriladigan sana»si o'tib ketgan mijozning hamma qarzi`,
  nod: "Holati «Unadigan», yuk chiqqan sanasi kiritilmagan qarz — muddati o'tgan-o'tmagani noma'lum",
  fresh: `Holati «Unadigan»: ${DQ_LATE} kundan oshmagan yuklar qoldig'i (va'dasi o'tmagan mijozlar)`, vd: `Va'da yoki «Beriladigan sana» bugun; va'dasi yo'q bo'lsa — to'lov muddati bugun bo'lgan yuklar; muddati ham yo'q bo'lsa — chiqqaniga bugun ${DQ_LATE}-kun bo'lgan yuklar`,
  bad: "Holati «Unmaydigan» (o'zimizning do'konlar va xodimlar qarzisiz)", good: "Holati «Unadigan» yoki holati belgilanmagan (o'zimizning do'konlar va xodimlar qarzisiz)",
  own: "O'zimizning do'konlar — alohida", staff: "Nomida «иш хаки» (ish haqi) bor yoki javobgari «Hodimlar» bo'lgan mijozlar",
  paid: "Tanlangan davrda SalesDoc va Garnier «Оплаты клиентов»ga tushgan to'lovlar", tom: "Ertaga kutiladigan pul: va'dasi, to'lov muddati yoki yukning 15-kuni ertaga",
  closed: "Excel kunidan (12-dekabr) beri qarzini uchirib kelayotgan mijozlar: qancha edi va qancha qoldi. Qarzi to'liq yopilganlar ham shu yerda"};
function dqCardOk(c){ const k = DQ_CARDS.find(x => x[0] === dqCard); return !k || k[3](c); }
function dqRows(withCard = true){
  if (!DQ) return [];
  // qarzi 0 bo'lganlar faqat «Qarzi yopilganlar» kartochkasida (va «berilgan pullar»da — bugun to'liq uchirganlar)
  if (withCard) return dqRows(false).filter(c => dqCardOk(c) && (dqOpen(c) || dqCard === "closed" || dqCard === "paid")).map(c => DQ_PART.includes(dqCard) ? dqPart(c) : c);
  const jv = $("dqJav").value, hl = $("dqHol").value, sr = $("dqSrc").value, cu = $("dqCur").value, vf = vdAdmin ? $("dqVd").value : "";
  const md = $("dqMud").value, jami = new Map(), jk = c => dqMk(c) + "|" + c.currency;
  if (dqSumOn()) DQ.clients.forEach(c => jami.set(jk(c), (jami.get(jk(c)) || 0) + c.left));
  const sOk = c => { if (!dqSumOn()) return true; const v = jami.get(jk(c)); return v >= dqSumMin && (!dqSumMax || v <= dqSumMax); };
  return DQ.clients.filter(c => dqMudOk(c, md) && sOk(c) && (!jv || dqWho(c) === jv) && (!hl || (c.holat || "— (ko'rsatilmagan)") === hl)
    && (!sr || (SRC_N[c.source] || c.source) === sr) && (!cu || c.currency === cu) && vdMatch(c, vf) && qm(c.client, c.javobgar, c.agent, c.tel, c.comment));
}
// yashiriladigan ustunlar (Mijoz va Qoldi doim ko'rinadi); shu qurilmada saqlanadi
const DQ_COLS_OPT = [["src", "Manba"], ["who", "Javobgar / Agent"], ["holat", "Holati"], ["odate", "Yuk chiqqan"], ["srok", "To'lov muddati"],
  ["base", "Boshlang'ich qarz"], ["total", "Uchirildi"], ["pct", "Uchdi (%)"], ["paid", "Bugun / davrda uchgan"], ["promise", "Beriladigan sana"], ["comment", "Izoh"]];
const DQ_COL_N = {client: 1, src: 2, who: 3, holat: 4, odate: 5, srok: 6, base: 7, total: 8, pct: 9, left: 10, paid: 11, promise: 12, comment: 13};
let dqHide = new Set();
try{ dqHide = new Set(JSON.parse(localStorage.getItem("dq-hide") || "[]").filter(k => DQ_COL_N[k] && k !== "client" && k !== "left")); }catch(e){}
function dqHideApply(){
  let st = $("dqHideCss"); if (!st){ st = document.createElement("style"); st.id = "dqHideCss"; document.head.appendChild(st); }
  // ustun yashirilsa jadval butun kenglikka cho'zilmaydi — qolgan ustunlar yonma-yon turadi
  st.textContent = !dqHide.size ? "" : [...dqHide].map(k => `#dqBody .tablewrap:not(.dqlt) tr>:nth-child(${DQ_COL_N[k]}):not([colspan])`).join(",") + "{display:none}"
    + "#dqBody .tablewrap:not(.dqlt) table{width:auto;min-width:min(560px,100%)} @media (min-width:761px){ #dqBody .tablewrap td.dqcl{min-width:200px} }";
  $("dqCmBtn").innerHTML = `👁 Ustunlar${dqHide.size ? `<span class="fmn">−${dqHide.size}</span>` : ""}`;
}
function renderCm(){
  const pop = $("dqCmPop");
  pop.innerHTML = DQ_COLS_OPT.map(([k, t]) => `<label><input type="checkbox" data-ck="${k}"${dqHide.has(k) ? "" : " checked"}>${t}</label>`).join("")
    + (dqHide.size ? `<button type="button" class="link fmclr" id="dqCmAll">Hammasini ko'rsatish</button>` : "");
  pop.querySelectorAll("[data-ck]").forEach(i => i.onchange = () => { if (i.checked) dqHide.delete(i.dataset.ck); else dqHide.add(i.dataset.ck); dqCmSave(); });
  if ($("dqCmAll")) $("dqCmAll").onclick = () => { dqHide.clear(); dqCmSave(); };
}
function dqCmSave(){ try{ localStorage.setItem("dq-hide", JSON.stringify([...dqHide])); }catch(e){} dqHideApply(); renderCm(); }
// ochiladigan menyu ekran chetidan chiqib ketmasin (aks holda sahifa yonga suriladi)
function popFit(p){
  p.style.left = "0px"; p.style.right = "auto";
  const r = p.getBoundingClientRect(), W = document.documentElement.clientWidth, over = r.right - (W - 8);
  if (over > 0) p.style.left = Math.round(-Math.min(over, r.left - 8)) + "px";
}
addEventListener("resize", () => { for (const id of ["dqCmPop", "dqFmPop"]) if ($(id) && !$(id).hidden) popFit($(id)); });
$("dqCmBtn").onclick = () => { const p = $("dqCmPop"); p.hidden = !p.hidden; if (!p.hidden){ renderCm(); popFit(p); } };
$("dqCmPop").addEventListener("click", e => e.stopPropagation());
document.addEventListener("click", e => { if (!$("dqCmPop").hidden && !$("dqCm").contains(e.target)) $("dqCmPop").hidden = true; });
document.addEventListener("keydown", e => { if (e.key === "Escape") $("dqCmPop").hidden = true; });
dqHideApply();
function dqHead(ag, per){
  const H = [["client", "Mijoz"], ["src", "Manba"], ["who", ag ? "Agent" : "Javobgar"], ["holat", "Holati"], ["odate", "Yuk chiqqan", "SalesDoc: «Дата отгрузки»"],
    ["srok", "To'lov muddati", "SalesDoc: «Срок оплаты»"], ["base", "Boshlang'ich qarz"], ["total", "Uchirildi"], ["pct", "Uchdi"], ["left", "Qoldi"],
    ["paid", per], ["promise", "Beriladigan sana"], ["comment", "Izoh"]];
  return H.map(([k, t, tip]) => { const on = dqSortK === k, num = ["a", "n"].includes(DQ_SORT[k].t);
    return `<th class="dqsort${num ? " num" : ""}${on ? " on" : ""}" data-sk="${k}" title="${tip ? esc(tip) + "\n" : ""}Bosing — saralash">${t}<span class="sa">${on ? (dqSortD === 1 ? "▲" : "▼") : "⇅"}</span></th>`; }).join("");
}
// «Kutilayotgan tushum» — keyingi 7 / 30 kun, hozirgi ochiq yuklar bo'yicha (taxminiy)
let dqFcN = 7;
function dqForecast(all, curs){
  const T = {uzs: 0, usd: 0}, rows = [];
  for (let i = 1; i <= dqFcN; i++){
    const day = addDays(dqRef(), i), s = {uzs: 0, usd: 0}, n = new Set();
    all.forEach(c => { const v = dqExp(c, day).amt; if (v > 0.005){ s[c.currency] += v; n.add(dqMk(c)); } });
    curs.forEach(x => T[x] += s[x]); rows.push([day, s, n.size]);
  }
  const m = (v, x) => v > 0.005 ? mny(v, x) : '<span class="muted">—</span>';
  return `<div class="card dqfc"><div class="dqgbar"><b>Kutilayotgan tushum</b><span class="muted">taxminiy · ${dqOn ? ddmm(dqOn) + " holati" : "hozirgi ochiq yuklar"} bo'yicha</span><span class="sp"></span>
    <div class="seg">${[7, 30].map(k => `<button type="button" data-fc="${k}" class="${dqFcN === k ? "on" : ""}">${k} kun</button>`).join("")}</div></div>
    <div class="ordwrap"><table class="ordt"><thead><tr><th>Kun</th>${curs.map(x => `<th class="num">${x === "usd" ? "$" : "So'm"}</th>`).join("")}<th class="num">Mijoz</th></tr></thead><tbody>
    ${rows.map(([d, s, n]) => `<tr><td>${uzDate(d)}</td>${curs.map(x => `<td class="num">${m(s[x], x)}</td>`).join("")}<td class="num">${n || '<span class="muted">—</span>'}</td></tr>`).join("")}
    <tr><td><b>Jami</b></td>${curs.map(x => `<td class="num"><b>${m(T[x], x)}</b></td>`).join("")}<td></td></tr></tbody></table></div></div>`;
}
// bir xil nomli mijoz (so'm / $, SalesDoc / Garnier / Linko / qo'lda) — jadvalda bitta qator, bosilsa ichi ochiladi.
// Ma'lumot birlashtirilmaydi, faqat ko'rinishi. Nom oxiridagi «(9828)» kabi kod hisobga olinmaydi.
const dqMOpen = new Set();
function dqMk(c){ const m = /\((\d+)\)\s*$/.exec(c.client || ""); return m && c.ckey.length > m[1].length && c.ckey.endsWith(m[1]) ? c.ckey.slice(0, -m[1].length) : c.ckey; }
function dqUnits(l){ const M = new Map(); l.forEach(c => { const k = dqMk(c); M.has(k) ? M.get(k).push(c) : M.set(k, [c]); }); return [...M]; }
function renderDq(){
  const box = $("dqBody");
  $("dqClr").hidden = !DQ_FID.some(id => $(id).value) && !dqSumOn() && !$("q").value.trim() && !dqCard;
  renderFm();
  $("dqUsd").classList.toggle("on", dqConv()); $("dqUsd").textContent = dqConv() ? "✕ $da ko'rsatish" : "💱 $da ko'rsatish";
  if (!DQ || DQ.connected === false || DQ.error){ box.innerHTML = ""; return; }
  const all = dqRows(false), rows = dqRows(), T = {uzs: {base: 0, total: 0, left: 0, paid: 0, n: 0}, usd: {base: 0, total: 0, left: 0, paid: 0, n: 0}};
  all.forEach(c => { const t = T[c.currency]; t.base += c.base; t.total += c.total; t.left += c.left; t.paid += c.paid; t.n++; });
  const cu = $("dqCur").value, curs = ["uzs", "usd"].filter(c => !cu || cu === c);
  const un = c => c === "usd" ? "$" : "so'm", fmt = (v, c) => c === "usd" ? usd(v) : sum(v);
  const card = ([k, label, col, f]) => {
    const l = k === "all" ? all : all.filter(f), pd = k === "paid", s = {uzs: 0, usd: 0}, n = new Set();
    const cl = k === "closed", edi = {uzs: 0, usd: 0}, kir = pd && dqKirimOn();
    l.forEach(c => { const v = kir ? c.kirim : pd ? c.paid : dqKAmt(k, c); if (v > 0.005 || cl){ s[c.currency] += v; n.add(dqMk(c)); if (cl) edi[c.currency] += c.base; } });
    const filt = DQ_FID.some(id => $(id).value) || dqSumOn() || $("q").value.trim();
    if (kir && !filt){ s.uzs = DQ.kirim.uzs; s.usd = DQ.kirim.usd; }
    if ((k === "own" || k === "staff") && !l.length) return "";
    const on = k === "all" ? !dqCard : dqCard === k;
    // so'm va $ — bir qatorda yonma-yon (joy yetmasa pastga tushadi)
    const vals = `<div class="vv">${curs.map((x, i) => `<div class="${i ? "v2" : "v sm"}${s[x] > 0.005 ? "" : " z"}">${fmt(s[x], x)}<small>${un(x)}</small></div>`).join("")}</div>`;
    const vdN = x => new Set(all.filter(c => dqExpKind(c) === x && (x === "today" || c.left > 0.005)).map(dqMk)).size;
    const sub = k === "vd" && !(dqCard === k && dqVdSub) ? `${n.size} ta mijoz · sanasi ${dqRefT("bugun", "")} ${vdN("today")} · muddati ${dqRefT("bugun", "")} ${vdN("d15")}` :
      k === "late" && !(dqCard === k && dqVdSub) ? `${n.size} ta mijoz · va'dada bermagan ${new Set(l.filter(dqVdLate).map(dqMk)).size}` :
      kir ? `${filt ? n.size + " ta mijoz" : DQ.kirim.n + " ta to'lov"} · ${Object.keys(DQ.kirim.src).join(" + ")}` :
      cl ? `${n.size} ta mijoz · edi ${curs.map(x => `${fmt(edi[x], x)} ${un(x)}`).join(" · ")} · yopilgan ${dqUnits(l).filter(([, u]) => u.every(c => !dqOpen(c))).length}` : k === "all" ? `${n.size} ta mijoz · uchirildi ${curs.map(x => `${fmt(T[x].total, x)} ${un(x)}`).join(" · ")}` : `${n.size} ta ${k === "staff" ? "xodim" : k === "own" ? "do'kon" : "mijoz"}`;
    // yuk sanasi yo'q qarz — alohida kartochka emas, «Unadigan» ichida bosiladigan qator
    let nodL = "";
    if (k === "good"){
      const nl = all.filter(c => dqKAmt("nod", c) > 0.005), ns = {uzs: 0, usd: 0};
      nl.forEach(c => ns[c.currency] += dqKAmt("nod", c));
      if (nl.length || dqCard === "nod") nodL = `<span class="nodl${dqCard === "nod" ? " on" : ""}" data-cf="nod" title="${esc(DQ_CARD_TIP.nod)}">sanasi yo'q ${new Set(nl.map(dqMk)).size} ta: ${curs.map(x => `${fmt(ns[x], x)} ${un(x)}`).join(" · ")}</span>`;
    }
    return `<div class="card stat${on ? " cf-on" : ""}" data-cf="${k}" title="${esc(DQ_CARD_TIP[k] || "")}${DQ_CARD_TIP[k] ? "\n" : ""}Bosing — jadvalni shu bo'yicha filtrlash" style="color:var(--${col})">
      <div class="l">${label()}</div>${vals}${dqConv() && curs.includes("uzs") ? `<div class="cv2">so'mi ≈ ${usd(s.uzs / dqKurs)} $</div>${curs.includes("usd") ? `<div class="cv2"><b>Jami ≈ ${usd(s.uzs / dqKurs + s.usd)} $</b></div>` : ""}` : ""}<div class="s2">${sub}${nodL}</div></div>`;
  };
  // ustunma-ustun to'ldiriladi: Umumiy (2 qator balandlikda) | do'konlar/hodimlar | unmaydigan/unadigan |
  // 15 kundan o'tgan/o'tmagan | bugun beriladigan/berilgan | yopilganlar
  const DQ_ORDER = ["own", "staff", "bad", "good", "late", "fresh", "vd", "paid", "closed", "tom"];
  // asosiy ko'rsatkichlar: jami qarz, qarzdorlar, muddati o'tgan, shu oyda to'langan
  const och = all.filter(dqOpen), qn = new Set(och.map(dqMk)).size, cn = x => new Set(och.filter(c => c.currency === x).map(dqMk)).size;
  const kech = {uzs: 0, usd: 0}, kechN = new Set(); all.forEach(c => { const v = dqSplit(c).late; if (v > 0.005){ kech[c.currency] += v; kechN.add(dqMk(c)); } });
  const juft = o => `<div class="vv">${curs.map((x, i) => `<div class="v${i ? " v2b" : ""}${o[x] > 0.005 ? "" : " z"}">${fmt(o[x], x)}<small>${un(x)}</small></div>`).join("")}</div>`;
  const oy = dqOyMa, bosh = `<div class="stats dqbosh">
    <div class="card stat${dqCard ? "" : " cf-on"}" data-cf="all" style="color:var(--red)" title="Hamma qolgan qarz. Bosing — kartochka filtrini olib tashlash"><div class="l">Jami qarz</div>${juft({uzs: T.uzs.left, usd: T.usd.left})}${dqConv() && curs.length > 1 ? `<div class="cv2"><b>Jami ≈ ${usd(T.uzs.left / dqKurs + T.usd.left)} $</b></div>` : ""}<div class="s2">boshlang'ich qarzdan uchirildi: ${curs.map(x => mny(T[x].total, x)).join(" · ")}</div></div>
    <div class="card stat"><div class="l">Qarzdorlar soni</div><div class="v">${sum(qn)}<small>ta mijoz</small></div><div class="s2">${curs.map(x => `${x === "usd" ? "dollarda" : "so'mda"} ${cn(x)} ta`).join(" · ")}</div></div>
    <div class="card stat${dqCard === "late" ? " cf-on" : ""}" data-cf="late" style="color:var(--orange)" title="${esc(DQ_CARD_TIP.late)}"><div class="l">Muddati o'tgan qarz</div>${juft(kech)}<div class="s2">${kechN.size} ta mijoz · yuk chiqqaniga ${DQ_LATE} kundan oshgan yoki va'dasi o'tgan</div></div>
    <div class="card stat" style="color:var(--green)" title="Oy boshidan tushgan haqiqiy to'lovlar. Filtrlarga bog'liq emas"><div class="l">Shu oyda to'langan</div>${!oy ? '<div class="v z">…</div><div class="s2">yuklanmoqda</div>' : !oy.ok ? `<div class="v z">—</div><div class="s2" title="${esc(oy.xato || (oy.errors || []).join("\n"))}">SalesDoc'dan to'lovlar kelmadi. <a class="link dqoyq">Qayta urinish</a></div>`
      : `${juft(oy)}<div class="s2">${ddmm(oy.from)} – ${ddmm(oy.to)} · ${oy.n} ta to'lov${oy.errors.length ? ` · to'liq emas: ${esc(oy.errors.join("; "))}` : ""}${oy.yoq.length ? ` · ${oy.yoq.join(", ")} kirmagan` : ""}</div>`}</div></div>`;
  const cards = `${bosh}<div class="stats dqstats dqcols">${DQ_ORDER.map(k => card(DQ_CARDS.find(x => x[0] === k))).join("")}</div>`;
  const zero = c => `<span class="muted">${mny(0, c)}</span>`;   // $ — 0,00 $
  const cv = (c, v) => c.currency === "uzs" ? dqUz$(v) : "";
  const VSUB = {vd: ["Kutilayotgan summa", [["", "Hammasi"], ["today", "📅 Sanasi " + dqRefT("bugun", "")], ["d15", `⏰ Yuk muddati ${dqRefT("bugun", "")}`]]],
    late: [`${DQ_LATE} kundan o'tgan`, [["", "Hammasi"], ["old", `⏰ Yuk chiqqaniga ${DQ_LATE} kundan oshgan`], ["vl", "⚠️ Aytgan kunida bermaganlar"]]]}[dqCard];
  const vdSeg = !VSUB ? "" : `<div class="dqsub"><span class="muted">${VSUB[0]}:</span><div class="seg" id="dqVdSub">${VSUB[1]
    .map(([v, t]) => `<button type="button" data-vs="${v}" class="${dqVdSub === v ? "on" : ""}">${t}</button>`).join("")}</div></div>` + (dqCard === "vd" ? dqForecast(all, curs) : "");
  // agent/javobgar bo'yicha guruhlar (ro'yxatdan tanlanmagan, qidiruv yo'q) — bosilsa mijozlari ochiladi
  const canGroup = !$("dqJav").value && !$("q").value.trim() && dqCard !== "closed", grouped = canGroup && !dqFlat;
  const showAg = grouped ? dqBy === "jav" : $("dqJav").value ? dqBy === "jav" : dqBy === "agent";
  if (dqSortK && DQ_SORT[dqSortK]) rows.sort(dqCmp(dqSortK, showAg));
  const per = dqPer(), gWho = dqBy === "agent" ? "Agentlar" : "Javobgarlar";
  const unit = ([mk, u], gk) => {
    if (u.length === 1) return row(u[0]);
    const id = gk + "\u0001" + mk, op = dqMOpen.has(id), one = f => { const v = [...new Set(u.map(f).filter(x => x && !String(x).startsWith("—")))]; return v; };
    const S = (f, cls) => curs.filter(x => u.some(c => c.currency === x)).map(x => { const v = u.reduce((a, c) => a + (c.currency === x ? f(c) || 0 : 0), 0); return `<div${cls ? ` style="color:var(--${v > 0.005 ? cls : "muted"})"` : ""}>${mny(v, x)}</div>`; }).join("");
    const od = one(c => c.odate).sort()[0], sr = one(c => c.srok).sort()[0], pr = one(c => c.promise).sort()[0], who = one(c => showAg ? c.agent : c.javobgar), hl = one(c => c.holat), keys = [...new Set(u.map(c => c.ckey))], pk = dqSel && keys.every(k => dqSel.has(k));
    const pc = curs.filter(x => u.some(c => c.currency === x)).map(x => { const l = u.filter(c => c.currency === x), b = l.reduce((a, c) => a + c.base, 0), t = l.reduce((a, c) => a + c.total, 0); return `<div>${t > 0.005 ? dqPc(t, b) : '<span class="muted">0%</span>'}</div>`; }).join("");
    return `<tr class="dqm${op ? " open" : ""}${pk ? " dqpick" : ""}" data-m="${esc(id)}" data-mk="${esc(keys.join("|"))}" style="cursor:pointer" title="${dqSel ? "Bosing — belgilash / belgini olish" : op ? "Bosing — yopish" : "Bosing — ichini ko'rish"}">
      <td class="dqcl">${dqSel ? `<input type="checkbox" class="dqck" tabindex="-1"${pk ? " checked" : ""}>` : ""}<span class="mar">${op ? "▾" : "▸"}</span><b>${esc(u[0].client)}</b> <span class="mcn">${u.length} ta</span>${u.some(c => c.dup) ? '<div style="font-size:12px;color:var(--orange)">⚠ takror bo\'lishi mumkin</div>' : ""}</td>
      <td>${one(c => SRC_N[c.source] || c.source).map(x => `<span class="pill">${esc(x)}</span>`).join(" ")}</td><td>${who.map(esc).join("<br>") || '<span class="muted">—</span>'}</td><td>${hl.map(h => esc(holN(h))).join("<br>") || '<span class="muted">—</span>'}</td>
      <td class="dqd">${od ? ddmm(od) : '<span class="muted">—</span>'}</td><td class="dqd">${sr ? ddmm(sr) : '<span class="muted">—</span>'}</td>
      <td class="num">${S(c => c.base)}</td><td class="num">${S(c => c.total, "teal")}</td><td class="num">${pc}</td><td class="num strong">${S(c => c.left, "red")}</td><td class="num">${S(c => c.paid, "green")}</td>
      <td class="num">${pr ? ddmm(pr) : '<span class="muted">—</span>'}</td><td style="max-width:260px;white-space:normal;font-size:12.5px">${one(c => c.comment).map(esc).join("<br>")}</td></tr>`
      + (op ? u.map(c => row(c, true)).join("") : ""); };
  const row = (c, sub) => { const late = c.promise && c.promise < dqRef() && c.left > 0.005;
        const pk = dqSel && dqSel.has(c.ckey);
        return `<tr data-dq="${DQ.clients.indexOf(c._o || c)}" class="${pk ? "dqpick " : ""}${sub === true ? "dqsubr" : ""}" style="cursor:pointer" title="${dqSel ? "Bosing — belgilash / belgini olish" : `Bosing — izoh, sana, javobgar${c.source !== "salesdoc" ? ", uchirilgan summa" : ""}`}">
        <td class="dqcl">${dqSel ? `<input type="checkbox" class="dqck" tabindex="-1"${pk ? " checked" : ""}>` : ""}<b>${esc(c.client)}</b>${c.tel ? `<div class="muted" style="font-size:12px">${esc(c.tel)}</div>` : ""}${c.dup ? `<div style="font-size:12px;color:var(--orange)" title="Bitta buyurtma ikki qarz qatorida turibdi: ${esc(c.dup)}. Tekshirib, birini tuzating">⚠ takror bo'lishi mumkin</div>` : ""}${vdAdmin && vdOf(c) ? `<div>${vdBadge(vdOf(c))}</div>` : ""}</td>
        <td>${c.source === "salesdoc" ? '<span class="pill">SalesDoc</span>' : c.sync ? (c.source === "qolda" && c.sync_src ? `<span class="pill" title="Excel'da qo'lda edi — ${esc(SRC_N[c.sync_src] || c.sync_src)}'da shu mijozning buyurtmasi topildi, qoldig'i o'sha yerdan">Qo'lda → ${esc(SRC_N[c.sync_src] || c.sync_src)} ⟳</span>` : `<span class="pill" title="${esc(SRC_N[c.source] || c.source)} tizimidan avtomatik">${esc(SRC_N[c.source] || c.source)} ⟳</span>`) : `<span class="pill p-term" title="Qo'lda: uchirilgan summa mijoz oynasida yoziladi">${esc(SRC_N[c.source] || c.source)}</span>`}</td>
        <td>${showAg ? (c.agent ? esc(c.agent) : '<span class="muted">ko\'rsatilmagan</span>') : c.javobgar.startsWith("—") ? '<span class="muted">belgilanmagan</span>' : esc(c.javobgar)}</td>
        <td>${c.holat ? `<span class="${c.holat === "Unmaydigon" ? "bad" : c.holat === "Nomalum" ? "muted" : ""}">${esc(holN(c.holat))}</span>` : '<span class="muted">—</span>'}</td>
        <td class="dqd">${dqOdate(c)}</td><td class="dqd">${dqSrok(c)}</td>
        <td class="num">${mny(c.base, c.currency)}${cv(c, c.base)}${c.new_base > 0.005 ? `<small class="muted" title="Excel kunidan keyin chiqqan yuklar (SalesDoc / Garnier / Linko'dan)">shundan yangi yuk ${mny(c.new_base, c.currency)}</small>` : ""}${c.old_base > 0.005 ? `<small class="muted" title="Excel'ga kirmagan eski yuklar (yil boshidan, SalesDoc / Garnier / Linko'dan)">${c.old_base >= c.base - 0.005 ? "Excel'da yo'q · eski yuk" : "shundan Excel'da yo'q eski yuk " + mny(c.old_base, c.currency)}</small>` : ""}</td>
        <td class="num">${c.total > 0.005 ? `<b style="color:var(--teal)">${mny(c.total, c.currency)}</b>${cv(c, c.total)}` : zero(c.currency)}</td>
        <td class="num">${c.total > 0.005 ? dqPc(c.total, c.base) : '<span class="muted">0%</span>'}</td>
        <td class="num strong" style="color:${c.left > 0.005 ? "var(--red)" : "var(--teal)"}">${c.left > 0.005 ? mny(c.left, c.currency) + cv(c, c.left) + (c.full ? `<small class="muted" style="display:block;font-weight:500" title="Mijozning jami qolgan qarzi">jami ${mny(c.full, c.currency)}</small>` : "") : mny(0, c.currency) + " ✓"}</td>
        <td class="num">${c.paid > 0.005 ? `<b style="color:var(--green)">${mny(c.paid, c.currency)}</b>${cv(c, c.paid)}` : '<span class="muted">—</span>'}</td>
        <td class="num ${late ? "bad" : ""}">${c.promise ? ddmm(c.promise) + (late ? " ⚠" : "") : '<span class="muted">—</span>'}</td>
        <td style="max-width:260px;white-space:normal;font-size:12.5px">${esc(c.comment)}</td></tr>`; };
  let body = "", more = 0, gN = 0;
  if (grouped){
    const G = new Map();
    rows.forEach(c => { const k = dqWho(c);
      if (!G.has(k)) G.set(k, {k, l: [], left: {uzs: 0, usd: 0}, n: new Set()});
      const g = G.get(k); g.l.push(c); g.left[c.currency] += c.left; if (c.left > 0.005 || c.paid > 0.005) g.n.add(dqMk(c)); });
    // yig'ilgan foiz: boshlang'ich qarzdan qanchasi uchirildi — qarzi to'liq yopilgan mijozlar ham hisobga kiradi
    const PC = new Map();
    dqRows(false).filter(dqCardOk).forEach(c => { const k = dqWho(c);
      if (!PC.has(k)) PC.set(k, {base: {uzs: 0, usd: 0}, tot: {uzs: 0, usd: 0}});
      const p = PC.get(k); p.base[c.currency] += c.base; p.tot[c.currency] += c.total; });
    const key = g => dqKurs > 0 ? g.left.uzs + g.left.usd * dqKurs : g.left.uzs;
    // guruhlar: «Mijoz» bo'yicha saralansa — nomi bo'yicha, «Qoldi» bo'yicha — qarzi bo'yicha, aks holda ko'p qarz tepada
    const gs = [...G.values()].sort((a, b) => dqSortK === "client" ? (a.k.startsWith("—") - b.k.startsWith("—")) || dqSortD * dqColl.compare(a.k, b.k)
      : dqSortK === "left" ? dqSortD * (key(a) - key(b)) || dqSortD * (a.left.usd - b.left.usd)
      : key(b) - key(a) || b.left.usd - a.left.usd || a.k.localeCompare(b.k));
    gs.forEach(g => { g.u = dqUnits(g.l); g.l = g.u.flatMap(x => x[1]); });     // Excel va PDF'da ham bir xil nomlilar yonma-yon
    gN = gs.length; dqPrG = new Map(gs.map(g => [g.k, g]));
    body = gs.map(g => { const op = dqGOpen.has(g.k);
      const nm = g.k.startsWith("—") ? `<span class="muted">${dqBy === "agent" ? "Agent ko'rsatilmagan" : "Javobgar belgilanmagan"}</span>` : esc(g.k);
      const conv = dqConv() && g.left.uzs > 0.005 ? `<span class="gcv">jami ≈ ${usd(g.left.uzs / dqKurs + g.left.usd)} $</span>` : "";
      const am = (v, x) => `<b class="ga c-${x}${v > 0.005 ? "" : " z"}">${x === "usd" ? usd(v) : sum(v)}<small>${x === "usd" ? "$" : "so'm"}</small></b>`;
      // so'm va $ — har biri o'z ustunida (bo'sh bo'lsa joyi qoladi), hamma qatorda tekis turadi
      const col = v => { const sl = curs.map(x => v[x] > 0.005 ? am(v[x], x) : `<b class="ga c-${x} e"></b>`);
        if (curs.every(x => !(v[x] > 0.005))) sl[0] = am(0, curs[0]);
        return sl.join("") + conv; };
      const pc = PC.get(g.k), pcs = curs.map(x => { const b = pc ? pc.base[x] : 0, t = pc ? pc.tot[x] : 0;
        if (!(b > 0.005)) return `<b class="gpv e"></b>`;
        const r = Math.max(0, Math.min(100, t / b * 100)), un = x === "usd" ? "$" : "so'm";
        return `<b class="gpv" title="${un}: ${x === "usd" ? usd(b) : sum(b)} ${un} qarzdan ${x === "usd" ? usd(t) : sum(t)} ${un} yig'ildi"><i style="--p:${r.toFixed(1)}%"></i>${dqPc(t, b)}<small>${un}</small></b>`; });
      const gp = `<span class="gp"><span class="glb">Yig'di</span>${pcs.join("")}</span>`;
      return `<tr class="dqg${op ? " open" : ""}" data-g="${esc(g.k)}" title="${op ? "Bosing — yopish" : "Bosing — mijozlarini ko'rsatish"}"><td colspan="13"><div class="dqgh"><span class="gn">${dqSel ? `<input type="checkbox" class="dqck" data-gsel="${esc(g.k)}" title="Shu guruhdagi hamma mijozlarni belgilash"${g.l.every(c => dqSel.has(c.ckey)) ? " checked" : ""}>` : ""}<span class="ar">${op ? "▾" : "▸"}</span><b>${nm}</b><span class="gc">${g.n.size || g.l.length} ta mijoz</span></span>
        <span class="gl"><span class="glb">Qoldi</span>${col(g.left)}</span>${gp}${vdAdmin ? `<button type="button" class="gpr gmv" data-mv="${esc(g.k)}" title="Shu ${dqBy === "agent" ? "agentning" : "javobgarning"} hamma mijozlarini boshqasiga o'tkazish">✎ O'tkazish</button>` : ""}<button type="button" class="gpr gxl" data-xl="${esc(g.k)}" title="Faqat shu ${dqBy === "agent" ? "agent" : "javobgar"} mijozlarini Excel (.xlsx) qilib yuklab olish">⬇ Excel</button><button type="button" class="gpr gpd" data-pr="${esc(g.k)}" title="Faqat shu ${dqBy === "agent" ? "agent" : "javobgar"} mijozlarini chop etish yoki PDF qilib saqlash">🖨 PDF</button></div></td></tr>`
        + (op ? g.u.map(x => unit(x, g.k)).join("") : ""); }).join("");
  } else {
    const U = dqUnits(rows), shown = U.slice(0, 400); more = U.length - shown.length;
    body = shown.map(x => unit(x, "")).join("");
  }
  const ld = dqLoads ? dqLdView(rows) : null;
  const bar = !canGroup ? `<div class="dqgbar">${dqLvSeg()}</div>` : `<div class="dqgbar">${dqLvSeg()}<span class="muted">${grouped ? `${gWho} bo'yicha · ${gN} ta — ismni bosing, mijozlari ochiladi${dqGOpen.size ? ` · <a class="link" id="dqGClose" style="padding:0;min-height:0;display:inline">hammasini yopish</a>` : ""}` : "Hamma mijozlar ro'yxati"}</span><span class="sp"></span>
    <label class="switch dqsw" title="${gWho} bo'yicha guruhlar yoki hamma mijozlar bitta jadvalda"><b class="${grouped ? "on" : ""}">${gWho} bo'yicha</b><input type="checkbox" id="dqFlat"${grouped ? "" : " checked"}><span></span><b class="${grouped ? "" : "on"}">Mijozlar jadvali</b></label></div>`;
  box.innerHTML = `${cards}${vdSeg}
    ${ld ? ld.html : `<div class="card tablecard">${bar}<div class="tablewrap"><table><thead><tr>${dqHead(showAg, per)}</tr></thead><tbody>
      ${body || `<tr class="empty"><td colspan="13">${DQ.clients.length ? `Filtrga mos qarz topilmadi. <a class="link dqtoz">Filtrlarni tozalash</a>` : "Qarz yo'q"}</td></tr>`}
    </tbody></table></div>${more > 0 ? `<div class="muted" style="padding:10px 16px;font-size:12.5px">Yana ${more} ta — qidiruv yoki filtr bilan toping.</div>` : ""}</div>`}`;
  box.querySelectorAll("[data-lv]").forEach(b => b.onclick = () => { dqLoads = b.dataset.lv === "1"; renderDq(); });
  if (ld) dqLdBind(box, ld);
  box.querySelectorAll(".dqtoz").forEach(a => a.onclick = () => $("dqClr").click());
  box.querySelectorAll(".dqoyq").forEach(a => a.onclick = e => { e.stopPropagation(); loadOyTolov(); });
  box.querySelectorAll("tr.dqg").forEach(tr => tr.onclick = () => { const k = tr.dataset.g; if (dqGOpen.has(k)) dqGOpen.delete(k); else dqGOpen.add(k); renderDq(); });
  box.querySelectorAll("[data-mv]").forEach(b => b.onclick = e => { e.stopPropagation(); dqMvOpen(b.dataset.mv); });
  box.querySelectorAll("[data-xl]").forEach(b => b.onclick = e => { e.stopPropagation(); const g = dqPrG.get(b.dataset.xl); if (g) dqXlsx(g, b); });
  box.querySelectorAll("[data-pr]").forEach(b => b.onclick = e => { e.stopPropagation(); const g = dqPrG.get(b.dataset.pr); if (g) dqPrint(g); });
  box.querySelectorAll("th[data-sk]").forEach(th => th.onclick = () => dqSortClick(th.dataset.sk));
  dqHeadPin(); dqGW();
  if ($("dqFlat")) $("dqFlat").onchange = () => { dqFlat = $("dqFlat").checked; renderDq(); };
  if ($("dqGClose")) $("dqGClose").onclick = () => { dqGOpen.clear(); renderDq(); };
  box.querySelectorAll("tr[data-m]").forEach(tr => tr.onclick = () => { const id = tr.dataset.m;
    if (dqSel){ const ks = tr.dataset.mk.split("|"), all = ks.every(k => dqSel.has(k)); ks.forEach(k => all ? dqSel.delete(k) : dqSel.set(k, (DQ.clients.find(c => c.ckey === k) || {}).client || k)); }
    else if (dqMOpen.has(id)) dqMOpen.delete(id); else dqMOpen.add(id);
    renderDq(); });
  box.querySelectorAll("[data-fc]").forEach(b => b.onclick = () => { dqFcN = +b.dataset.fc; renderDq(); });
  box.querySelectorAll("[data-dq]").forEach(tr => tr.onclick = () => { const c = DQ.clients[+tr.dataset.dq];
    if (!dqSel) return openDq(c);
    if (dqSel.has(c.ckey)) dqSel.delete(c.ckey); else dqSel.set(c.ckey, c.client);
    renderDq(); });
  box.querySelectorAll("[data-gsel]").forEach(i => i.onclick = e => { e.stopPropagation(); const g = dqPrG.get(i.dataset.gsel); if (!g) return;
    if (g.l.every(c => dqSel.has(c.ckey))) g.l.forEach(c => dqSel.delete(c.ckey)); else g.l.forEach(c => dqSel.set(c.ckey, c.client));
    renderDq(); });
  dqSelBar(rows);
  box.querySelectorAll("[data-vs]").forEach(b => b.onclick = () => { dqVdSub = b.dataset.vs; renderDq(); });
  box.querySelectorAll("[data-cf]").forEach(el => el.onclick = e => { e.stopPropagation(); const k = el.dataset.cf; dqCard = k === "all" || dqCard === k ? "" : k; dqVdSub = ""; renderDq(); });
}
for (const id of DQ_FID) $(id).onchange = () => renderDq();
// --- «Yuklar bo'yicha»: har bir ochiq yuk alohida qatorda. Qoldilar yig'indisi mijoz qarziga teng (c.loads — serverdan).
// Kartochka va filtrlar mijoz bo'yicha ishlaydi; muddat (15 kun) esa shu yerda yukning o'z sanasidan tanlanadi.
let dqLoads = false, dqLdAge = "", dqLdK = "d", dqLdD = 1;
const ldAge = l => l[1] ? dayDiff(l[1], dqRef()) : null, ldLate = l => (ldAge(l) ?? -1) > DQ_LATE;
// [kalit, sarlavha, tur, qiymat(c, l), katak(c, l), yashirish kaliti, Excel kengligi]
const DQ_LD = [
  ["client", "Mijoz", "s", c => c.client, null, "", 34],
  ["src", "Manba", "s", c => SRC_N[c.source] || c.source, c => `<span class="pill">${esc(SRC_N[c.source] || c.source)}</span>`, "src", 11],
  ["d", "Yuk chiqqan", "d", (c, l) => l[1], (c, l) => l[1] ? ddmm(l[1]) : "—", "odate", 12],
  ["age", "Necha kun", "a", (c, l) => ldAge(l), (c, l) => l[1] ? `<span class="${ldLate(l) ? "bad" : ""}">${ldAge(l)} kun</span>` : "—", "odate", 10],
  ["s", "Yuk summasi", "u", (c, l) => l[2], (c, l) => mny(l[2], c.currency), "base", 17],
  ["p", "To'langan", "u", (c, l) => Math.max(l[2] - l[3], 0), (c, l) => l[2] - l[3] > 0.005 ? mny(l[2] - l[3], c.currency) : "—", "total", 15],
  ["l", "Qoldi", "u", (c, l) => l[3], (c, l) => `<b style="color:var(--red)">${mny(l[3], c.currency)}</b>`, "", 17],
  ["jav", "Javobgar", "s", c => c.javobgar.startsWith("—") ? "" : c.javobgar, null, "who", 22],
  ["ag", "Agent", "s", c => c.agent || "", null, "who", 22],
  ["holat", "Holati", "s", c => holN(c.holat), null, "holat", 13],
  ["srok", "To'lov muddati", "d", (c, l) => l[4], (c, l) => l[4] ? ddmm(l[4]) : "—", "srok", 13],
  ["promise", "Beriladigan sana", "d", c => c.promise || "", c => c.promise ? ddmm(c.promise) : "—", "promise", 14],
  ["comment", "Izoh", "s", c => c.comment || "", null, "comment", 60],
];
const dqLvSeg = () => `<div class="seg" id="dqLvSeg"><button type="button" data-lv="" class="${dqLoads ? "" : "on"}" title="Har bir mijoz — bitta qator, hamma yuklari jamlangan">Mijozlar</button><button type="button" data-lv="1" class="${dqLoads ? "on" : ""}" title="Har bir ochiq yuk alohida qatorda: sana, necha kun bo'lgani va o'z qoldig'i">📦 Yuklar</button></div>`;
function dqLdView(rows){
  const all = rows.flatMap(c => (c.loads || []).map(l => [c, l]));
  const C = DQ_LD.filter(x => !x[5] || !dqHide.has(x[5])), col = DQ_LD.find(x => x[0] === dqLdK), money = col[2] === "u";
  const list = all.filter(([, l]) => !dqLdAge || (dqLdAge === "nod" ? !l[1] : dqLdAge === "late" ? ldLate(l) : !!l[1] && !ldLate(l)));
  list.sort((a, b) => {
    if (money && a[0].currency !== b[0].currency) return a[0].currency === "uzs" ? -1 : 1;
    const x = col[3](...a), y = col[3](...b), ex = x === "" || x == null, ey = y === "" || y == null;
    return ex || ey ? ex - ey : dqLdD * (typeof x === "number" ? x - y : dqColl.compare(x, y)) || dqColl.compare(a[0].client, b[0].client);
  });
  const tot = l => { const t = {uzs: 0, usd: 0}; l.forEach(([c, x]) => t[c.currency] += x[3]); return ["uzs", "usd"].filter(k => t[k] > 0.005).map(k => mny(t[k], k)).join(" · ") || "0"; };
  const late = all.filter(([, l]) => ldLate(l)), fresh = all.filter(([, l]) => l[1] && !ldLate(l)), nod = all.filter(([, l]) => !l[1]), num = x => x[2] === "u" || x[2] === "a";
  const shown = list.slice(0, 400);
  const html = `<div class="card tablecard"><div class="dqgbar">${dqLvSeg()}<div class="seg" id="dqLdSeg">${[["", "Hamma yuklar", all], ["late", `${DQ_LATE} kundan o'tgan`, late], ["fresh", `${DQ_LATE} kun o'tmagan`, fresh], ...(nod.length || dqLdAge === "nod" ? [["nod", "Sanasi yo'q", nod]] : [])]
      .map(([k, t, l]) => `<button type="button" data-la="${k}" class="${dqLdAge === k ? "on" : ""}">${t} (${l.length})</button>`).join("")}</div>
      <span class="muted">Qoldi: <b style="color:var(--red)">${tot(list)}</b></span><span class="sp"></span>
      <button type="button" class="btn ghost sm" id="dqLdXl"${list.length ? "" : " disabled"} title="Shu ro'yxatdagi yuklarni Excel (.xlsx) qilib yuklab olish">⬇ Excel</button></div>
    <div class="tablewrap dqlt"><table><thead><tr>${C.map(x => `<th class="dqsort${num(x) ? " num" : ""}${dqLdK === x[0] ? " on" : ""}" data-lk="${x[0]}" title="Bosing — saralash">${x[1]}<span class="sa">${dqLdK === x[0] ? (dqLdD === 1 ? "▲" : "▼") : "⇅"}</span></th>`).join("")}</tr></thead><tbody>
    ${shown.map(([c, l]) => `<tr data-dq="${DQ.clients.indexOf(c._o || c)}"${dqSel && dqSel.has(c.ckey) ? ' class="dqpick"' : ""} style="cursor:pointer">${C.map(x => x[0] === "client"
      ? `<td class="dqcl">${dqSel ? `<input type="checkbox" class="dqck" tabindex="-1"${dqSel.has(c.ckey) ? " checked" : ""}>` : ""}<b>${esc(c.client)}</b></td>`
      : `<td class="${num(x) ? "num" : ""}">${x[4] ? x[4](c, l) : esc(x[3](c, l)) || '<span class="muted">—</span>'}</td>`).join("")}</tr>`).join("") || `<tr class="empty"><td colspan="${C.length}">Ochiq yuk topilmadi</td></tr>`}
    </tbody></table></div>${list.length > shown.length ? `<div class="muted" style="padding:10px 16px;font-size:12.5px">Yana ${list.length - shown.length} ta — qidiruv yoki filtr bilan toping. Excel'ga hammasi tushadi.</div>` : ""}</div>`;
  return {html, list, C};
}
function dqLdBind(box, ld){
  box.querySelectorAll("[data-la]").forEach(b => b.onclick = () => { dqLdAge = b.dataset.la; renderDq(); });
  box.querySelectorAll("[data-lk]").forEach(b => b.onclick = () => { const k = b.dataset.lk; if (dqLdK === k) dqLdD = -dqLdD; else { dqLdK = k; dqLdD = DQ_LD.find(x => x[0] === k)[2] === "u" || k === "age" ? -1 : 1; } renderDq(); });
  $("dqLdXl").onclick = () => {
    const C = [...ld.C]; C.splice(C.findIndex(x => x[0] === "s" || x[0] === "p" || x[0] === "l"), 0, ["cur", "Valyuta", "s", c => c.currency === "usd" ? "$" : "so'm", null, "", 8]);
    const foot = ["uzs", "usd"].filter(k => ld.list.some(([c]) => c.currency === k)).map(k => { const l = ld.list.filter(([c]) => c.currency === k);
      return C.map((x, i) => i === 0 ? `Jami (${k === "usd" ? "$" : "so'm"}) — ${l.length} ta yuk` : x[0] === "cur" ? (k === "usd" ? "$" : "so'm") : x[2] === "u" ? l.reduce((a, r) => a + x[3](...r), 0) : ""); });
    dqXlsxSave(dqLdAge === "late" ? `Yuklar ${DQ_LATE} kundan o'tgan` : dqLdAge === "fresh" ? `Yuklar ${DQ_LATE} kun o'tmagan` : dqLdAge === "nod" ? "Yuklar sanasi yo'q" : "Yuklar",
      C.map(x => [x[1], x[2] === "a" ? "n" : x[2], x[6]]), ld.list.map(r => C.map(x => x[3](...r) ?? "")), foot, $("dqLdXl"));
  };
}
// mijoz oynasi: hozirgi hamma ochiq yuklari (SalesDoc, Garnier, Linko)
function dqLdBox(c){
  const L = c.loads || [], box = $("dqLdBox"); box.hidden = !L.length;
  box.innerHTML = !L.length ? "" : `<div class="sec" style="margin-top:16px">Ochiq yuklar — ${L.length} ta</div><div class="ordwrap"><table class="ordt"><thead><tr><th>Yuk chiqqan</th><th>Necha kun</th><th class="num">Yuk summasi</th><th class="num">Qoldi</th></tr></thead><tbody>
    ${L.map(l => `<tr><td>${l[1] ? ddmm(l[1]) : "—"}</td><td class="${ldLate(l) ? "bad" : ""}">${l[1] ? ldAge(l) + " kun" : "—"}</td><td class="num">${mny(l[2], c.currency)}</td><td class="num" style="color:var(--red)">${mny(l[3], c.currency)}</td></tr>`).join("")}
    ${L.length > 1 ? `<tr><td colspan="3"><b>Jami</b></td><td class="num"><b>${mny(L.reduce((a, l) => a + l[3], 0), c.currency)}</b></td></tr>` : ""}</tbody></table></div>`;
}
// --- ko'p mijozni belgilash: hammasiga bir yo'la beriladigan sana va/yoki izoh
function dqSelBar(rows){
  const bar = $("dqSelBar"); $("dqSelBtn").classList.toggle("on", !!dqSel);
  $("dqSelBtn").textContent = dqSel ? "✕ Belgilashni tugatish" : "☑ Belgilash";
  if (!dqSel){ bar.hidden = true; return; }
  const vis = [...new Set(rows.map(c => c.ckey))], allOn = vis.length > 0 && vis.every(k => dqSel.has(k));
  bar.hidden = false;
  bar.innerHTML = `<span><b>${dqSel.size}</b> ta mijoz belgilandi</span>
    <button type="button" class="link" id="dqsAll">${allOn ? "Ko'rinayotganlardan belgini olish" : `Ko'rinayotganlarni belgilash (${vis.length})`}</button>
    ${dqSel.size ? `<button type="button" class="link" id="dqsNone">Tozalash</button>` : ""}
    <button type="button" class="btn sm ghost" id="dqsXl"${dqSel.size ? "" : " disabled"} title="Faqat belgilangan mijozlarni Excel (.xlsx) qilib yuklab olish">⬇ Excel</button>
    <button type="button" class="btn sm" id="dqsGo"${dqSel.size ? "" : " disabled"}>📅 Sana / izoh kiritish</button>`;
  $("dqsAll").onclick = () => { if (allOn) vis.forEach(k => dqSel.delete(k)); else rows.forEach(c => dqSel.set(c.ckey, c.client)); renderDq(); };
  if ($("dqsNone")) $("dqsNone").onclick = () => { dqSel.clear(); renderDq(); };
  $("dqsGo").onclick = dqBulkOpen;
  $("dqsXl").onclick = () => { const l = dqSelRows(rows); if (l.length) dqXlsx({k: dqSel.size === 1 ? l[0].client : `Belgilangan ${dqSel.size} ta mijoz`, l, both: true}, $("dqsXl")); };
}
// belgilangan mijozlarning qatorlari: jadvalda ko'rinayotgani (tartibi bilan); belgilangandan keyin filtr yashirgan
// mijoz ham tushib qolmaydi — ochiq qarzlari (qarzi yopilgan bo'lsa — hamma qatori) oxiriga qo'shiladi
function dqSelRows(rows){
  const l = rows.filter(c => dqSel.has(c.ckey)), seen = new Set(l.map(c => c.ckey)), rest = DQ.clients.filter(c => dqSel.has(c.ckey) && !seen.has(c.ckey));
  const open = new Set(rest.filter(dqOpen).map(c => c.ckey));
  return [...l, ...rest.filter(c => dqOpen(c) || !open.has(c.ckey))];
}
$("dqSelBtn").onclick = () => { dqSel = dqSel ? null : new Map(); renderDq(); };
let dqbPm = "keep", dqbCm = "add";
function dqbMode(){
  $$("#dqbPm [data-pm]").forEach(b => b.classList.toggle("on", b.dataset.pm === dqbPm));
  $$("#dqbCm [data-cm]").forEach(b => b.classList.toggle("on", b.dataset.cm === dqbCm));
  $("dqbProm").hidden = dqbPm !== "set"; $("dqbCom").hidden = !["add", "set"].includes(dqbCm);
  const n = dqSel ? dqSel.size : 0;
  $("dqbPromInfo").textContent = dqbPm === "set" ? `${n} ta mijozning beriladigan sanasi shu kunga o'zgaradi` : dqbPm === "clear" ? `⚠ ${n} ta mijozning beriladigan sanasi o'chiriladi` : "";
  $("dqbComInfo").textContent = dqbCm === "add" ? "Eski izoh o'chmaydi — yangi matn uning ostiga qo'shiladi" : dqbCm === "set" ? `⚠ ${n} ta mijozning eski izohi shu matn bilan almashtiriladi`
    : dqbCm === "clear" ? `⚠ ${n} ta mijozning izohi o'chiriladi` : "";
  showErr("dqbErr", "");
}
$$("#dqbPm [data-pm]").forEach(b => b.onclick = () => { dqbPm = b.dataset.pm; dqbMode(); if (dqbPm === "set") $("dqbProm").focus(); });
$$("#dqbCm [data-cm]").forEach(b => b.onclick = () => { dqbCm = b.dataset.cm; dqbMode(); if (!$("dqbCom").hidden) $("dqbCom").focus(); });
function dqBulkOpen(){
  if (!dqSel || !dqSel.size) return;
  dqbPm = "keep"; dqbCm = "add"; $("dqbProm").value = ""; $("dqbCom").value = "";
  const names = [...dqSel.values()];
  $("dqbTitle").textContent = `${dqSel.size} ta mijoz`;
  $("dqbSub").textContent = "Belgilangan hamma mijozlarga bir yo'la yoziladi";
  $("dqbList").innerHTML = "<b>Mijozlar:</b> " + names.slice(0, 300).map(esc).join(" · ") + (names.length > 300 ? ` · … yana ${names.length - 300} ta` : "");
  dqbMode(); openModal("mDqBulk");
}
$("dqbForm").onsubmit = async ev => {
  ev.preventDefault(); showErr("dqbErr", "");
  if (!dqSel || !dqSel.size) return;
  const b = {clients: [...dqSel].map(([ckey, client]) => ({ckey, client}))}, lost = [];
  if (dqbPm === "set"){ if (!$("dqbProm").value) return showErr("dqbErr", "Sanani tanlang"); b.promise = $("dqbProm").value; }
  if (dqbPm === "clear"){ b.promise = ""; lost.push("beriladigan sanasi"); }
  const com = $("dqbCom").value.trim();
  if (dqbCm === "add" && com){ b.comment = com; b.comment_mode = "add"; }
  if (dqbCm === "set"){ if (!com) return showErr("dqbErr", "Izoh matnini yozing"); b.comment = com; b.comment_mode = "set"; lost.push("eski izohi (yangisi bilan almashtiriladi)"); }
  if (dqbCm === "clear"){ b.comment_mode = "clear"; lost.push("izohi"); }
  if (!("promise" in b) && !b.comment_mode) return showErr("dqbErr", "Sana yoki izohni kiriting");
  if (lost.length && !confirm(`${dqSel.size} ta mijozning ${lost.join(" va ")} o'chadi. Davom etilsinmi?`)) return;
  const btn = $("dqbBtn"); btn.disabled = true;
  try{
    const r = await post("/api/dq/meta/bulk", b);
    closeModal($("mDqBulk")); toast(`${r.n} ta mijozga saqlandi`); dqSel = null; loadDq();
  }catch(e){ if (e.message !== "auth") showErr("dqbErr", e.message); }
  finally{ btn.disabled = false; }
};
$("dqClr").onclick = () => { dqTozala(); dqCard = ""; dqVdSub = ""; qReset(); renderDq(); };
$$("#dqDays [data-days]").forEach(b => b.onclick = () => {
  dqDays = +b.dataset.days; $$("#dqDays [data-days]").forEach(x => x.classList.toggle("on", x === b)); loadDq(); });
// yuk chiqqan sana (SalesDoc «Дата отгрузки») va to'lov muddati («Срок оплаты»)
// bitta javobgar/agent mijozlari — chop etish / PDF (brauzerning «PDF sifatida saqlash»i).
// Jadvaldagi joriy filtr, saralash va yashirilgan ustunlar hisobga olinadi.
let dqPrG = new Map();
// bitta javobgar/agentning hamma mijozlarini boshqasiga o'tkazish (faqat admin)
let dqMv = null;
function dqMvOpen(k){
  const ag = dqBy === "agent", n = new Set(DQ.clients.filter(c => dqWho(c) === k).map(c => c.ckey)).size;
  const nm = k.startsWith("—") ? (ag ? "Agent ko'rsatilmaganlar" : "Javobgar belgilanmaganlar") : k;
  dqMv = {by: dqBy, from: k};
  $("dqMvTitle").textContent = `«${nm}» mijozlarini o'tkazish`;
  $("dqMvSub").textContent = `${n} ta mijoz (filtrdan qat'i nazar, hammasi) boshqa ${ag ? "agentga" : "javobgarga"} o'tadi. Qarz summalari o'zgarmaydi.`;
  $("dqMvL").textContent = ag ? "Yangi agent" : "Yangi javobgar";
  $("dqMvTo").value = ""; $("dqMvTo").setAttribute("list", ag ? "dqAgList" : "dqJavList");
  showErr("dqMvErr", ""); openModal("mDqMv"); setTimeout(() => $("dqMvTo").focus(), 50);
}
$("dqMvForm").onsubmit = async ev => {
  ev.preventDefault(); showErr("dqMvErr", "");
  const to = $("dqMvTo").value.trim(), btn = $("dqMvBtn");
  if (!to) return showErr("dqMvErr", "Kimga o'tkazilishini yozing");
  if (!confirm(`Hamma mijozlar «${to}»ga o'tkazilsinmi?`)) return;
  btn.disabled = true;
  try{
    const r = await post("/api/dq/reassign", {...dqMv, to});
    closeModal($("mDqMv")); dqGOpen.clear(); toast(`${r.n} ta mijoz «${r.to}»ga o'tkazildi`); loadDq();
  }catch(e){ if (e.message !== "auth") showErr("dqMvErr", e.message); }
  finally{ btn.disabled = false; }
};
// guruh qatori ko'rinadigan kenglikda — PDF tugmalari o'ng chetda bitta ustun bo'lib turadi
function dqGW(){
  const w = document.querySelector("#dqBody .tablewrap"), t = w && w.querySelector("table");
  if (t) $("dqBody").style.setProperty("--dqgw", Math.min(w.clientWidth, t.offsetWidth) + "px");
}
addEventListener("resize", () => dqGW());
// guruh jadvali ustunlari: [kalit, sarlavha, PDF katagi, jami kaliti, Excel turi, Excel qiymati, Excel kengligi]
// both — aralash ro'yxat (belgilangan mijozlar): agent ham, javobgar ham
function dqGCols(ag, per, both){
  const amt = k => c => c[k] || 0;
  return [
    ["client", "Mijoz", c => `<b>${esc(c.client)}</b>${c.tel ? `<div class="m">${esc(c.tel)}</div>` : ""}`, "", "s", c => c.client, 34],
    ["tel", "Telefon", null, "", "s", c => c.tel || "", 16],
    ["src", "Manba", c => esc(SRC_N[c.source] || c.source), "", "s", c => SRC_N[c.source] || c.source, 11],
    ["who", ag ? "Agent" : "Javobgar", c => esc(ag ? (c.agent || "—") : (c.javobgar.startsWith("—") ? "—" : c.javobgar)), "", "s", c => ag ? (c.agent || "") : (c.javobgar.startsWith("—") ? "" : c.javobgar), 22],
    ...(both ? [["jav", "Javobgar", null, "", "s", c => c.javobgar.startsWith("—") ? "" : c.javobgar, 22]] : []),
    ["holat", "Holati", c => esc(holN(c.holat) || "—"), "", "s", c => holN(c.holat), 13],
    ["odate", "Yuk chiqqan", c => c.odate ? ddmm(c.odate) : "—", "", "d", c => c.odate || "", 12],
    ["srok", "To'lov muddati", c => c.srok ? ddmm(c.srok) : "—", "", "d", c => c.srok || "", 13],
    ["cur", "Valyuta", null, "", "s", c => c.currency === "usd" ? "$" : "so'm", 8],
    ["base", "Boshlang'ich qarz", c => mny(c.base, c.currency), "base", "u", amt("base"), 17],
    ["total", "Uchirildi", c => mny(c.total, c.currency), "total", "u", amt("total"), 15],
    ["pct", "Uchdi", c => c.total > 0.005 ? dqPc(c.total, c.base) : "0%", "", "s", c => c.total > 0.005 ? dqPc(c.total, c.base) : "0%", 8],
    ["left", "Qoldi", c => `<b>${mny(c.left, c.currency)}</b>`, "left", "u", amt("left"), 17],
    ["paid", per, c => c.paid > 0.005 ? mny(c.paid, c.currency) : "—", "paid", "u", amt("paid"), 15],
    ["promise", "Beriladigan sana", c => c.promise ? ddmm(c.promise) : "—", "", "d", c => c.promise || "", 14],
    ["comment", "Izoh", c => esc(c.comment), "", "s", c => c.comment || "", 60],
  ].filter(x => !dqHide.has(x[0] === "tel" ? "client" : x[0] === "cur" ? "__" : x[0] === "jav" ? "who" : x[0]));
}
const dqGWho = g => g.k.startsWith("—") ? (dqBy === "agent" ? "Agent ko'rsatilmagan" : "Javobgar belgilanmagan") : g.k;
// bitta javobgar/agent mijozlari — Excel (.xlsx), PDF bilan bir xil: joriy filtr, saralash, yashirilgan ustunlar
async function dqXlsx(g, btn){
  const ag = g.both || dqBy === "jav", C = dqGCols(ag, dqPer(), g.both), cl = g.l, who = dqGWho(g);
  const rows = cl.map(c => C.map(x => x[5](c)));
  const curs = ["uzs", "usd"].filter(x => cl.some(c => c.currency === x));
  const foot = curs.map(x => C.map((col, i) => i === 0 ? `Jami (${x === "usd" ? "$" : "so'm"}) — ${cl.filter(c => c.currency === x).length} ta`
    : col[0] === "cur" ? (x === "usd" ? "$" : "so'm") : col[3] ? cl.filter(c => c.currency === x).reduce((a, c) => a + (c[col[3]] || 0), 0) : ""));
  return dqXlsxSave(who, C.map(x => [x[1], x[4], x[6]]), rows, foot, btn);
}
async function dqXlsxSave(who, cols, rows, foot, btn){
  const d = dqOn || localToday();
  if (btn) btn.disabled = true;
  try{
    const r = await api("/api/dq/group.xlsx", {method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({name: who, cols, rows, foot})});
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || "Xato " + r.status);
    const url = URL.createObjectURL(await r.blob()), a = document.createElement("a");
    a.href = url; a.download = `qarzdorlik_${who.replace(/[\\/:*?"<>|]+/g, "_")}_${ddmm(d)}.xlsx`;
    document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 5000);
  }catch(e){ if (e.message !== "auth") toast(e.message); }
  finally{ if (btn) btn.disabled = false; }
}
function dqPrint(g){
  const ag = dqBy === "jav", who = dqGWho(g);
  const per = dqPer(), d = dqOn || localToday(), cl = g.l;
  const C = dqGCols(ag, per).filter(x => x[2]);
  const T = {uzs: {}, usd: {}};
  cl.forEach(c => C.forEach(x => { if (x[3]) T[c.currency][x[3]] = (T[c.currency][x[3]] || 0) + (c[x[3]] || 0); }));
  const curs = ["uzs", "usd"].filter(x => cl.some(c => c.currency === x));
  const num = k => ["base", "total", "pct", "left", "paid"].includes(k);
  const tot = curs.map(x => `<tr class="t"><td></td>${C.map((col, i) => `<td class="${num(col[0]) ? "n" : ""}">${i === 0 ? `Jami (${x === "usd" ? "$" : "so'm"})` : col[3] ? mny(T[x][col[3]] || 0, x) : ""}</td>`).join("")}</tr>`).join("");
  const sumL = curs.map(x => `<b>${mny(T[x].left ?? cl.filter(c => c.currency === x).reduce((a, c) => a + c.left, 0), x)}</b>`).join(" · ");
  const card = dqCard ? (DQ_CARDS.find(x => x[0] === dqCard) || [])[1] : null;
  const filt = [card ? card() : "", ...["dqHol", "dqSrc", "dqCur", "dqVd"].map(id => $(id).value ? $(id).selectedOptions[0].textContent : "")].filter(Boolean).join(" · ");
  const title = `Qarzdorlik — ${who} — ${ddmm(d)}`;
  const html = `<!DOCTYPE html><html lang="uz"><head><meta charset="utf-8"><title>${esc(title)}</title><style>
    @page{size:A4 landscape;margin:12mm}
    *{box-sizing:border-box} body{font:12px/1.4 -apple-system,Segoe UI,Roboto,Arial,sans-serif;color:#111;margin:0;padding:16px}
    h1{font-size:20px;margin:0 0 4px} .s{color:#555;margin:0 0 12px} .s b{color:#c0392b}
    table{width:100%;border-collapse:collapse} th,td{border:1px solid #ccc;padding:5px 7px;text-align:left;vertical-align:top}
    th{background:#f1f1f1;font-size:11px;text-transform:uppercase;letter-spacing:.03em} td.n,th.n{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}
    td.i{color:#888;width:28px;text-align:right} .m{color:#777;font-size:11px} tr.t td{background:#f7f7f7;font-weight:700}
    thead{display:table-header-group} tr{page-break-inside:avoid} .f{margin-top:10px;color:#888;font-size:10.5px}
    @media print{body{padding:0}}
  </style></head><body>
    <h1>${esc(who)}</h1>
    <p class="s">${ag ? "Javobgar" : "Agent"} · ${dqUnits(cl).length} ta mijoz · qolgan qarz: ${sumL || "0"}<br>Sana: ${ddmm(d)} · davr: ${esc(per)}${filt ? ` · filtr: ${esc(filt)}` : ""}</p>
    <table><thead><tr><th class="n">№</th>${C.map(x => `<th class="${num(x[0]) ? "n" : ""}">${esc(x[1])}</th>`).join("")}</tr></thead>
    <tbody>${cl.map((c, i) => `<tr><td class="i">${i + 1}</td>${C.map(x => `<td class="${num(x[0]) ? "n" : ""}">${x[2](c)}</td>`).join("")}</tr>`).join("")}${tot}</tbody></table>
    <div class="f">Chop etildi: ${new Date().toLocaleString("ru-RU")}</div>
  </body></html>`;
  // yangi oyna; bloklansa — yashirin iframe orqali
  let w = window.open("", "_blank"), fr = null;
  if (!w){ fr = document.createElement("iframe"); fr.style.cssText = "position:fixed;width:0;height:0;border:0;right:0;bottom:0"; document.body.appendChild(fr); w = fr.contentWindow; }
  w.document.open(); w.document.write(html); w.document.close();
  setTimeout(() => { try { w.focus(); w.print(); } catch (e) {} if (fr) setTimeout(() => fr.remove(), 60000); }, 350);
}
// mijoz oynasidagi «Holati»: ro'yxatda yo'q eski qiymat (hodimlardagi «Nomalum») saqlashda o'chib ketmasin
function dqHolSet(h){
  const s = $("dqfHol"); s.querySelectorAll("[data-x]").forEach(o => o.remove());
  if (h && ![...s.options].some(o => o.value === h)){ const o = new Option(holN(h), h); o.dataset.x = "1"; s.add(o); }
  s.value = h || "";
}
function dqOdate(c){
  if (!c.odate) return '<span class="muted">—</span>';
  return ddmm(c.odate) + (c.odate_last && c.odate_last !== c.odate ? `<small>oxirgisi ${ddmm(c.odate_last)}</small>` : "");
}
function dqSrok(c){
  if (!c.srok) return '<span class="muted">—</span>';
  const n = dayDiff(c.srok, dqRef());
  return n > 0 && c.left > 0.005 ? `<span class="bad">${ddmm(c.srok)}</span><small class="bad">${n} kun o'tdi</small>`
    : ddmm(c.srok) + (n === 0 ? `<small>${dqRefT("bugun", "")}</small>` : n < 0 ? `<small>${-n} kun qoldi</small>` : "");
}
// mijoz oynasi: SalesDoc buyurtmalari va sana bo'yicha uchirilgan pullar (fakt)
async function dqOrders(c){
  const box = $("dqOrdBox"); dqLdBox(c);
  box.hidden = c.source !== "salesdoc"; box.innerHTML = "";
  $("dqForm").style.maxWidth = box.hidden && $("dqLdBox").hidden ? "" : "660px";
  if (box.hidden) return;
  box.innerHTML = '<div class="sec" style="margin-top:4px">Yuklar va to\'lov muddati</div><div class="muted" style="font-size:13px">Yuklanmoqda…</div>';
  try{
    const d = await j(`/api/dq/orders?ckey=${encodeURIComponent(c.ckey)}&source=${c.source}&currency=${c.currency}${dqOn ? "&date=" + dqOn : ""}`);
    if (dqCur !== c) return;
    const t = dqRef();
    box.innerHTML = `<div class="sec" style="margin-top:4px">Yuklar va to'lov muddati${d.firm ? " · " + esc(d.firm) : ""}</div>
      <div class="ordwrap"><table class="ordt"><thead><tr><th>Yuk chiqqan</th><th>To'lov muddati</th><th class="num">Qarz (Excel)</th><th class="num">Uchirildi</th><th class="num">Qoldi</th></tr></thead><tbody>
      ${d.orders.map(o => `<tr><td>${ddmm(o.odate)}</td>
        <td class="${o.overdue ? "bad" : ""}">${o.srok ? ddmm(o.srok) + (o.overdue ? ` · ${dayDiff(o.srok, t)} kun o'tdi` : "") : '<span class="muted">—</span>'}</td>
        <td class="num">${mny(o.base, c.currency)}</td>
        <td class="num" style="color:var(--teal)">${o.paid > 0.005 ? mny(o.paid, c.currency) : '<span class="muted">0</span>'}</td>
        <td class="num" style="color:${o.left > 0.005 ? "var(--red)" : "var(--teal)"}">${o.left > 0.005 ? mny(o.left, c.currency) : "0 ✓"}</td></tr>`).join("")
        || '<tr><td colspan="5" class="muted">Buyurtma yo\'q</td></tr>'}</tbody></table></div>
      <div class="sec" style="margin-top:14px">Uchirilgan pullar (fakt, sana bo'yicha)</div>
      ${d.pays.length ? `<ul class="facts">${d.pays.map(p => `<li><span>${uzDate(p.date)}</span><span class="muted">${(o => o.length > 3 ? o.length + " ta yuk bo'yicha" : o.map(x => "yuk " + ddmm(x)).join(", "))([...new Set(p.orders)])}</span><b>${mny(p.amount, c.currency)}</b></li>`).join("")}</ul>`
        : `<div class="muted" style="font-size:13px">${ddmm(d.base_day)} dan beri uchirilgan pul yo'q.</div>`}`;
  }catch(e){ if (dqCur === c) box.innerHTML = `<div class="ferr" style="display:block">${esc(e.message)}</div>`; }
}
$("dqRefresh").onclick = () => loadDq(true);
$("dqGo").onclick = () => { location.href = "/sozlamalar#salesdoc"; };
// bir oylik haqiqiy to'lovlar (SalesDoc / Garnier): oylar bo'yicha varaqlanadi
async function dqTolovlar(c, oy){
  const box = $("dqTolBox"); box.hidden = !["salesdoc", "garnier"].includes(c.source); if (box.hidden) return;
  const bu = (today || localToday()).slice(0, 7), nom = `${UZ_OY[+oy.slice(5) - 1]} ${oy.slice(0, 4)}`, tizim = SRC_N[c.source];
  const chiz = ich => { box.innerHTML = `<div class="sec dqtolh" style="margin-top:14px"><span>${tizim}'dagi to'lovlar</span><span class="oyn"><button type="button" class="ibtn" data-oy="${addMonths(oy, -1)}" title="Oldingi oy">←</button><b>${nom}</b><button type="button" class="ibtn" data-oy="${addMonths(oy, 1)}" title="Keyingi oy"${oy >= bu ? " disabled" : ""}>→</button></span></div>${ich}
    <div class="muted" style="font-size:12px;margin-top:6px">Yangi to'lov ${tizim}'da kiritiladi va shu yerga o'zi keladi.</div>`;
    box.querySelectorAll("[data-oy]").forEach(b => b.onclick = () => dqTolovlar(c, b.dataset.oy)); };
  box.dataset.oy = oy; chiz('<div class="muted" style="font-size:13px">Yuklanmoqda…</div>');
  const mos = () => dqCur === c && box.dataset.oy === oy;
  try{
    const d = await j(`/api/dq/tolovlar?client=${encodeURIComponent(c.client)}&source=${c.source}&currency=${c.currency}&oy=${oy}`);
    if (!mos()) return;
    const sana = v => /^\d{4}-\d{2}-\d{2}/.test(v || "") ? ddmm(v) : esc(v || "—");
    chiz(d.rows.length ? `<ul class="facts">${d.rows.map(p => `<li><span>${sana(p.date)}</span><b>${mny(p.amount, c.currency)}</b></li>`).join("")}<li><span><b>Jami</b></span><b>${mny(d.rows.reduce((a, p) => a + p.amount, 0), c.currency)}</b></li></ul>`
      : '<div class="muted" style="font-size:13px">Bu oyda to\'lov yo\'q.</div>');
  }catch(e){ if (mos() && e.message !== "auth") chiz(`<div class="ferr" style="display:block">To'lovlarni yuklab bo'lmadi. ${esc(e.message)}</div>`); }
}
async function openDq(c){
  dqCur = c;
  $("dqTitle").textContent = c.client;
  $("dqSub").textContent = `${SRC_N[c.source] || c.source} · boshlang'ich ${mny(c.base, c.currency)} · uchirildi ${mny(c.total, c.currency)} · qoldi ${mny(c.left, c.currency)}${c.tel ? " · " + c.tel : ""}`;
  $("dqfAg").value = c.agent || ""; $("dqfAg0").textContent = c.agent0 && c.agent0 !== c.agent ? `SalesDoc/Excel'da: ${c.agent0} · bo'sh qoldirilsa — o'shanga qaytadi` : "";
  $("dqfJav").value = c.javobgar.startsWith("—") ? "" : c.javobgar; dqHolSet(c.holat); $("dqfProm").value = c.promise || ""; $("dqfCom").value = c.comment || "";
  showErr("dqfErr", ""); showErr("dqpErr", "");
  for (const id of ["dqfJav", "dqfAg", "dqfHol"]){ $(id).disabled = !isAdmin; $(id).title = isAdmin ? "" : "Buni faqat admin o'zgartiradi"; }
  $("dqNomlar").hidden = !c.nomlar; if (c.nomlar) $("dqNomlar").textContent = `Excel'da bir necha xil yozilgan nom bitta mijoz deb olingan: ${c.nomlar.join(" · ")}. Bular boshqa-boshqa mijoz bo'lsa, Excel'da nomini aniqroq yozing.`;
  renderVdBox(); dqOrders(c); dqTolovlar(c, dqRef().slice(0, 7));
  const manual = c.source !== "salesdoc" && !c.sync;   // Garnier/Linko ulangan bo'lsa — o'sha tizimdan
  $("dqPayBox").hidden = !manual;
  if (manual){
    dqpRid = "";
    $("dqpAmt").value = ""; $("dqpNote").value = ""; $("dqpDate").value = today; $("dqpDate").max = today;
    $("dqpAmtL").textContent = `Uchirilgan summa (${c.currency === "usd" ? "$" : "so'm"})`;
    dqPays();
  }
  openModal("mDq");
}
let dqpRid = "";      // shu to'lovning takrorlanmas belgisi: qayta yuborilsa ham server bitta yozadi
async function dqPays(){
  const c = dqCur; $("dqpList").innerHTML = "";
  try{
    const h = await j(`/api/dq/history?ckey=${encodeURIComponent(c.ckey)}`);
    const ps = h.pays.filter(p => p.source === c.source && p.currency === c.currency);
    $("dqpList").innerHTML = ps.map(p => `<li><span style="font-size:16px">✓</span><b>${mny(p.amount, p.currency)} <span class="tp">· ${ddmm(p.date)}${p.note ? " · " + esc(p.note) : ""} · ${esc(p.by || "")}</span></b><button class="btn danger sm" data-adm type="button" data-pdel="${p.id}">O'chirish</button></li>`).join("")
      || `<li><span class="muted">Hali uchirilgan summa kiritilmagan.</span></li>`;
    const del = (h.ochirilgan || []).filter(p => p.source === c.source && p.currency === c.currency);
    if (del.length) $("dqpList").insertAdjacentHTML("beforeend", del.map(p => `<li><span class="muted" style="font-size:12.5px"><s>${mny(p.amount, p.currency)} · ${ddmm(p.date)}</s> — o'chirdi: ${esc(p.del_by || "")}, ${fmtDT2(p.del_at)}</span></li>`).join(""));
    $("dqpList").querySelectorAll("[data-pdel]").forEach(b => b.onclick = async () => {
      if (!confirm("Bu yozuvni o'chirasizmi?")) return;
      try{ await post("/api/dq/pay/del", {id: +b.dataset.pdel}); dqPays(); loadDq(); }catch(e){ showErr("dqpErr", e.message); }
    });
  }catch(e){ if (e.message !== "auth") showErr("dqpErr", `To'lovlar tarixini yuklab bo'lmadi. ${e.message}`); }
}
$("dqForm").onsubmit = async ev => {
  ev.preventDefault(); showErr("dqfErr", "");
  const c = dqCur, btn = $("dqfBtn");
  btn.disabled = true;
  try{
    await post("/api/dq/meta", {ckey: c.ckey, client: c.client, javobgar: $("dqfJav").value, agent: $("dqfAg").value, agent0: c.agent0 || "", holat: $("dqfHol").value,
      promise: $("dqfProm").value, comment: $("dqfCom").value});
    closeModal($("mDq")); toast("Saqlandi"); loadDq();
  }catch(e){ if (e.message !== "auth") showErr("dqfErr", e.message); }
  finally{ btn.disabled = false; }
};
async function dqPayYubor(ortiqcha){
  showErr("dqpErr", ""); const c = dqCur, btn = $("dqpBtn");
  btn.disabled = true; dqpRid = dqpRid || `${Date.now()}-${Math.random().toString(36).slice(2)}`;
  try{
    const r = await api("/api/dq/pay", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({ckey: c.ckey, source: c.source,
      currency: c.currency, amount: $("dqpAmt").value, date: $("dqpDate").value, note: $("dqpNote").value, rid: dqpRid, ortiqcha})});
    const d = await r.json().catch(() => ({}));
    if (r.status === 409 && d.ortiqcha && !ortiqcha){
      if (confirm(`${d.error}\n\nOrtiqcha to'lov qilib kiritilsinmi?`)) return await dqPayYubor(true);
      return;
    }
    if (!r.ok) throw new Error(d.error || "Xato " + r.status);
    dqpRid = ""; $("dqpAmt").value = ""; $("dqpNote").value = ""; toast("Uchirilgan summa kiritildi"); dqPays(); loadDq();
  }catch(e){ if (e.message !== "auth") showErr("dqpErr", e.message); }
  finally{ btn.disabled = false; }
}
$("dqpBtn").onclick = () => dqPayYubor(false);
for (const id of ["dqpAmt", "dqpDate"]) $(id).addEventListener("input", () => { dqpRid = ""; });   // boshqa to'lov — boshqa belgi
let dqiMode = "upd";
function dqiSetMode(m){
  dqiMode = m; $$("#dqiMode [data-m]").forEach(b => b.classList.toggle("on", b.dataset.m === m));
  $("dqiUpdTxt").hidden = m !== "upd"; $("dqiDateF").hidden = $("dqiNewTxt").hidden = m === "upd";
  $("dqiBtn").textContent = m === "upd" ? "Yangilash" : "Boshidan yuklash";
}
$$("#dqiMode [data-m]").forEach(b => b.onclick = () => { showErr("dqiErr", ""); dqiSetMode(b.dataset.m); });
$("dqImp").onclick = () => {
  $("dqiFile").value = ""; $("dqiDate").value = addDays(today, -1); $("dqiDate").max = today;
  const has = !!(DQ && DQ.base_label); $("dqiMode").hidden = !has; dqiSetMode(has ? "upd" : "new");
  showErr("dqiErr", ""); $("dqiRes").innerHTML = ""; openModal("mDqImp");
};
$("dqiForm").onsubmit = async ev => {
  ev.preventDefault(); showErr("dqiErr", ""); $("dqiRes").innerHTML = "";
  const f = $("dqiFile").files[0];
  if (!f) return showErr("dqiErr", "Excel faylni tanlang");
  const upd = dqiMode === "upd";
  if (!upd && !$("dqiDate").value) return showErr("dqiErr", "Excel qaysi kunning holati ekanini tanlang");
  if (!upd && !confirm("Boshlang'ich holat qayta yuklansinmi? Qarz summalari va hisob shu Excel'dan qaytadan boshlanadi (kunlik nusxalar o'chadi).")) return;
  const btn = $("dqiBtn"), old = btn.textContent; btn.disabled = true; btn.textContent = upd ? "Yuklanmoqda…" : "Yuklanmoqda… (SalesDoc bilan solishtirilmoqda, ~1 daqiqa)";
  try{
    const b64 = await new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(String(r.result).split(",")[1] || ""); r.onerror = () => no(new Error("Fayl o'qilmadi")); r.readAsDataURL(f); });
    const d = await post("/api/dq/import", upd ? {file: b64, update: true} : {file: b64, date: $("dqiDate").value});
    const ch = d.changes, chTxt = ch ? [["javobgar", "javobgari o'zgargan mijoz"], ["promise", "beriladigan sanasi o'zgargan mijoz"],
      ["comment", "izohi to'ldirilgan mijoz"], ["kept", "dashboard'dagi qiymati saqlangan mijoz"]]
      .filter(([k]) => ch[k]).map(([k, t]) => `${ch[k]} ta ${t}`).join(", ") : "";
    $("dqiRes").innerHTML = `<b class="ok">✓ ${upd ? "Yangilandi — tarix saqlandi" : "Yuklandi"}</b> — «${esc(d.sheet)}» varag'i, ${d.rows} qator, ${d.clients} mijoz.<br>`
      + (upd ? `O'zgarishlar: ${chTxt || "yo'q (Excel avvalgidek)"}.<br>Qarz summalari, uchirilgan summalar va to'lov va'dalari o'zgarmadi.<br>` : "")
      + (d.missing_count ? `<span class="muted">Qarzlar ro'yxatida yo'q ${d.missing_count} mijoz (o'tkazib yuborildi): ${d.missing.map(esc).join(", ")}</span><br>` : "")
      + Object.entries(d.sources).map(([k, v]) => `${esc(k)}: ${v.rows} qator · ${sum(v.uzs)} so'm · ${usd(v.usd)} $`).join("<br>")
      + `<br>Boshlang'ich holat: ${esc(d.label)}.`
      + (d.odd_count ? `<br><span class="bad">SalesDoc'da mijozi bor, lekin sanasi mos kelmagan ${d.odd_count} qator — qo'lda yuritiladigan qilib qo'shildi, tekshiring:</span><br>` + d.odd.map(esc).join("<br>") : "");
    loadDq();
  }catch(e){ if (e.message !== "auth") showErr("dqiErr", e.message); }
  finally{ btn.disabled = false; btn.textContent = old; }
};

/* ---------- SalesDoc: uchirilgan qarzlar Excel */
function spPer(k){
  let a = today, b = today;
  if (k === "yday") a = b = addDays(today, -1);
  if (k === "week") a = addDays(today, -6);
  if (k === "month") a = today.slice(0, 7) + "-01";
  if (k === "pmonth"){ b = addDays(today.slice(0, 7) + "-01", -1); a = b.slice(0, 7) + "-01"; }
  if (k === "year") a = today.slice(0, 4) + "-01-01";
  return [a, b];
}
function spMark(){
  const f = $("spFrom").value, t = $("spTo").value;
  $$("#spPer button").forEach(b => { const [a, e] = spPer(b.dataset.x); b.classList.toggle("on", a === f && e === t); });
}
$$("#spPer button").forEach(b => b.onclick = () => { const [a, e] = spPer(b.dataset.x); $("spFrom").value = a; $("spTo").value = e; spMark(); });
for (const id of ["spFrom", "spTo"]) $(id).onchange = () => { if ($("spTo").value && $("spTo").value < $("spFrom").value) $("spTo").value = $("spFrom").value; spMark(); };
const openSdPaid = async () => {
  $("spFrom").max = $("spTo").max = today; $("spFrom").value = $("spTo").value = today; spMark();
  showErr("spErr", ""); $("spInfo").textContent = ""; openModal("mSdPaid");
  try{
    const d = await j("/api/sdpaid");
    if (!d.connected) return $("spInfo").innerHTML = `<span class="bad">SalesDoc ulanmagan — Sozlamalar → SalesDoc.</span>`;
    if (d.first) $("spTo").min = d.first;
    $("spInfo").innerHTML = d.first ? `Boshlang'ich holat: ${esc(d.label || "")}. Hisob ${ddmm(d.first)} dan boshlab bor (har kuni 00:05 da kun boshi holati saqlanadi).`
      : `Boshlang'ich holat yo'q — avval «Excel'dan yuklash» bilan qarzdorlik Excel'ini yuklang.`;
    if (d.error) $("spInfo").innerHTML += `<br><span class="bad">Oxirgi xato: ${esc(d.error)}</span>`;
  }catch(e){}
};
$("dqXls").onclick = openSdPaid;
$("spForm").onsubmit = async ev => {
  ev.preventDefault(); showErr("spErr", "");
  const f = $("spFrom").value, t = $("spTo").value;
  if (!f || !t || t < f) return showErr("spErr", "Sanalarni to'g'ri tanlang");
  if (t > today) return showErr("spErr", "Kelajakdagi kunni tanlab bo'lmaydi");
  const btn = $("spBtn"), old = btn.textContent;
  btn.disabled = true; btn.textContent = "Tayyorlanmoqda… (SalesDoc'dan o'qilmoqda)";
  try{
    const r = await api(`/api/sdpaid.xlsx?from=${f}&to=${t}`);
    if (!r.ok || !(r.headers.get("Content-Type") || "").includes("spreadsheet")){
      const d = await r.json().catch(() => ({})); throw new Error(d.error || ("Xato " + r.status));
    }
    const url = URL.createObjectURL(await r.blob()), a = document.createElement("a");
    a.href = url; a.download = `uchirilgan_qarzlar_${f}${t !== f ? "_" + t : ""}.xlsx`;
    document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 60000);
    closeModal($("mSdPaid")); toast("Excel fayl yuklandi");
  }catch(e){ if (e.message !== "auth") showErr("spErr", e.message); }
  finally{ btn.disabled = false; btn.textContent = old; }
};
// tepadagi sana: bosilsa kun tanlanadi va qarzdorlik o'sha kun oxiri holatida ko'rinadi
function dateChip(){
  const el = $("todayTxt");
  el.classList.add("pick"); el.classList.toggle("past", !!dqOn);
  el.innerHTML = dqOn ? `<span>📅 ${sanaHtml(dqOn)}<span class="hk"> holati</span></span>` : today ? `<span>${sanaHtml(today)}</span>` : "";
  el.title = "Bosing — qaysi kundagi qarzdorlik va o'sha kuni qancha uchganini ko'rish";
  $("dqOnClr").hidden = !dqOn;
}
// Qarzdorlik jadvali: ustun nomlari qidiruv qatori ostida qotib turadi
function dqHeadPin(){
  const th = document.querySelector("#dqBody thead"); if (!th || th.offsetParent === null) return;
  const tb = th.closest("table"), r = tb.getBoundingClientRect(), h = th.getBoundingClientRect().height;
  const lim = topBar.classList.contains("stuck") ? Math.max(0, topBar.getBoundingClientRect().bottom) : 0;
  const y = Math.max(0, Math.min(lim - r.top, r.height - h - 50));
  th.classList.toggle("fl", y > 0);
  const v = y > 0 ? `translateY(${Math.round(y)}px)` : "";
  th.querySelectorAll("th").forEach(c => c.style.transform = v);
}

/* ---------- ishga tushirish */
async function boshla(){
  dateChip(); loadDq();
  bellSora(); timers.push(setInterval(() => { if (pollOk("bell", 30000)) bellSora(); }, 30000));
  timers.push(setInterval(dqAgain, 300000));      // sahifa ochiq tursa, raqamlar 5 daqiqada o'zi yangilanadi
  // yarim tunda «bugun» yangilansin, sessiya tugasa kirish oynasi chiqsin
  timers.push(setInterval(async () => {
    if (document.hidden) return;
    try{
      const s = await holatOl();
      if (!s.authed) return showAuth(false);
      if (s.today !== today){ today = s.today; dateChip(); if (!dqOn) loadDq(); }
    }catch(e){}
  }, 60000));
}
sahifaOch({
  nav: "dq", sarlavha: "Qarzdorlik", boshla,
  qidir: () => renderDq(), qidiruvMatni: () => "Mijoz, javobgar, telefon yoki izoh...", surildi: dqHeadPin,
});
