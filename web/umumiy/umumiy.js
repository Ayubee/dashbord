/* Umumiy qism: formatlash, API, kirish, menyu, qidiruv qatori, modal, xabar.
   Har sahifa (davomat, terminallar, qarzdorlik, mijozlar, sozlamalar) alohida ochiladi va o'z holatini o'zi saqlaydi.
   Sahifa skripti oxirida sahifaOch({...}) chaqiradi. */
let SAHIFA = {nav: "", sarlavha: "Davomat"}, today = null;
const $ = id => document.getElementById(id);
const $$ = s => [...document.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const hm = t => t ? t.slice(11,16) : "";
// kechikish: 40 daq · 1 soat · 1 soat 20 daq
const lateTxt = m => { m = Math.round(m || 0); const h = Math.floor(m / 60), r = m % 60;
  return h ? `${h} soat${r ? ` ${r} daq` : ""}` : `${r} daq`; };
const hms = t => t ? t.slice(11,19) : "";
const hmm = m => `${Math.floor(m/60)}:${String(m%60).padStart(2,"0")}`;
const DAYS = ["yakshanba","dushanba","seshanba","chorshanba","payshanba","juma","shanba"];
const DSHORT = ["Ya","Du","Se","Ch","Pa","Ju","Sh"];
const MONTHS = ["yanvar","fevral","mart","aprel","may","iyun","iyul","avgust","sentabr","oktabr","noyabr","dekabr"];
const COLORS = ["#1f8a7a","#1e6f8f","#3554b5","#8a6a12","#a23a78","#b03a3a","#5b4bb0","#2f7d3a"];
const color = s => { let h = 0; for (const c of String(s)) h = (h * 31 + c.charCodeAt(0)) >>> 0; return COLORS[h % COLORS.length]; };
const initials = n => { const w = String(n || "?").trim().split(/\s+/); return ((w[0]||"?")[0] + (w[1] ? w[1][0] : "")).toUpperCase(); };
// kichik rasm: harfli doira, ustida rasm (bo'lmasa harflar qoladi)
const av = (key, name, src) => `<span class="ini" style="background:${color(key)}">${esc(initials(name))}</span><img alt="" src="${src || "/face/" + encodeURIComponent(key)}" onerror="this.remove()">`;
const ago = (t, now) => { const s = Math.max(0, Math.round((new Date(now) - new Date(t)) / 1000));
  return s < 60 ? `${s} soniya oldin` : s < 3600 ? `${Math.floor(s/60)} daq oldin` : s < 86400 ? `${Math.floor(s/3600)} soat oldin` : `${Math.floor(s/86400)} kun oldin`; };
const KIND = {in:["Keldi","p-in"], out:["Ketdi","p-out"], repeat:["Takror","p-rep"]};
const kpill = k => { const [t,c] = KIND[k] || ["—","p-rep"]; return `<span class="pill ${c}">${t}</span>`; };
const tpill = n => n ? `<span class="pill p-term">${esc(n)}</span>` : "";
function showErr(id, msg){ const e = $(id); e.textContent = msg; e.style.display = msg ? "block" : "none"; }
function showOk(id, msg){ const e = $(id); e.textContent = msg; e.style.display = "block"; setTimeout(() => e.style.display = "none", 3500); }
const uzDate = d => { const x = new Date(d + "T12:00:00"); return `${DAYS[x.getDay()]}, ${x.getDate()}-${MONTHS[x.getMonth()]} ${x.getFullYear()}`; };
// yuqoridagi sana tugmasi: telefonda hafta kuni ko'rinmaydi (qidiruv va qo'ng'iroqcha bilan bir qatorga sig'sin)
const sanaHtml = d => uzDate(d).replace(/^(\S+ )/, '<span class="hk">$1</span>');
const addDays = (d, n) => { const x = new Date(d + "T12:00:00"); x.setDate(x.getDate() + n); return `${x.getFullYear()}-${String(x.getMonth()+1).padStart(2,"0")}-${String(x.getDate()).padStart(2,"0")}`; };
const addMonths = (m, n) => { let [y, mo] = m.split("-").map(Number); mo += n; while (mo > 12){ mo -= 12; y++; } while (mo < 1){ mo += 12; y--; } return `${y}-${String(mo).padStart(2,"0")}`; };

/* ---------- pul, son, sana */
const sum = n => Math.round(n || 0).toLocaleString("ru-RU").replace(/[ ,]/g, " ");
const short = n => { n = n || 0; const a = Math.abs(n);
  return a >= 1e9 ? (n/1e9).toFixed(2).replace(/\.?0+$/, "") + " mlrd" : a >= 1e6 ? (n/1e6).toFixed(1).replace(/\.0$/, "") + " mln" : sum(n); };
const usd = n => (Math.round((n || 0) * 100) / 100).toLocaleString("ru-RU", {minimumFractionDigits: 2, maximumFractionDigits: 2}).replace(/[  ]/g, " ");
const mny = (n, c) => c === "usd" ? usd(n) + " $" : sum(n) + " so'm";
const ddmm = d => d ? d.slice(8,10) + "." + d.slice(5,7) + "." + d.slice(0,4) : "";
const iso = x => `${x.getFullYear()}-${String(x.getMonth()+1).padStart(2,"0")}-${String(x.getDate()).padStart(2,"0")}`;
const localToday = () => iso(new Date());          // telefon/kompyuterning mahalliy sanasi (UTC emas)
const qm = (...v) => { const q = $("q").value.trim().toLowerCase(); return !q || v.some(x => String(x || "").toLowerCase().includes(q)); };
function fillSel(id, first, vals){
  const el = $(id), v = el.value;
  const html = `<option value="">${first}</option>` + vals.map(x => `<option value="${esc(x)}">${esc(x)}</option>`).join("");
  if (el.dataset.sig !== html){ el.innerHTML = html; el.dataset.sig = html; }
  el.value = vals.includes(v) ? v : "";
}

/* ---------- API */
const ALOQA_YOQ = "Server bilan aloqa yo'q. Internetni tekshirib, qayta urinib ko'ring.";
async function api(url, opts={}){
  const r = await fetch(url, {cache:"no-store", ...opts}).catch(() => { throw new Error(ALOQA_YOQ); });
  if (r.status === 401 && !url.startsWith("/api/auth")){ showAuth(false); throw new Error("auth"); }
  return r;
}
async function j(url){
  const r = await api(url);
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || ("Server xatosi " + r.status));
  return r.json();
}
// yuklab bo'lmaganda: nima bo'lgani va «Qayta urinish» tugmasi (eski ma'lumot jim ko'rsatilmaydi)
function xatoQutisi(id, matn, qayta){
  const e = $(id); e.hidden = !matn; if (!matn){ e.innerHTML = ""; return; }
  e.innerHTML = `<span><b>${esc(matn)}</b></span><button type="button" class="btn sm">Qayta urinish</button>`;
  e.querySelector("button").onclick = qayta;
}
async function post(url, body){
  const r = await api(url, {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body||{})});
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.error || ("Xato " + r.status));
  return d;
}

/* ---------- menyu (hamma sahifada bir xil)
   Ikki guruh: Pul (qarzdorlik, mijozlar) va Xodimlar (davomat, terminallar). Guruh bosilsa — uning birinchi bo'limi ochiladi. */
const GURUH = {dq: "pul", mijozlar: "pul", davomat: "xodim", terminallar: "xodim"};
document.querySelector("nav.side").innerHTML = `
  <div class="logo"><svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><circle cx="12" cy="8" r="4"/><path d="M4 21c0-4 3.6-7 8-7s8 3 8 7"/></svg></div>
  <div class="guruh" role="group" aria-label="Bo'limlar guruhi">
    <a href="/qarzdorlik" data-gr="pul" title="Pul"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="6" width="18" height="12" rx="3"/><circle cx="12" cy="12" r="2.6"/><path d="M6.5 12h.01M17.5 12h.01"/></svg><span>Pul</span></a>
    <a href="/davomat" data-gr="xodim" title="Xodimlar"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c0-3.4 2.9-5.5 6.5-5.5s6.5 2.1 6.5 5.5"/><path d="M16 4.8a3.5 3.5 0 0 1 0 6.4M18 14.9c2.1.7 3.5 2.4 3.5 5.1"/></svg><span>Xodimlar</span></a>
  </div>
  <a href="/qarzdorlik" class="nav" data-nav="dq"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v18"/><path d="M17 7.5c0-1.9-2.2-3-5-3s-5 1.1-5 3 2.2 2.8 5 3.4 5 1.6 5 3.6-2.2 3-5 3-5-1.1-5-3"/></svg><span class="tip">Qarzdorlik</span></a>
  <a href="/mijozlar" class="nav" data-nav="mijozlar"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="3" width="15" height="18" rx="3"/><circle cx="11.5" cy="10" r="2.3"/><path d="M7.8 16.5c.3-1.8 1.8-2.8 3.7-2.8s3.4 1 3.7 2.8M19 7h2M19 12h2M19 17h2"/></svg><span class="tip">Mijozlar</span></a>
  <a href="/davomat" class="nav" data-nav="davomat"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="18" height="18" rx="5"/><path d="M8 16v-4M12 16V8M16 16v-6"/></svg><span class="tip">Davomat</span></a>
  <a href="/terminallar" class="nav" data-nav="terminallar"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="5.5" y="2.5" width="13" height="19" rx="3"/><circle cx="12" cy="9" r="2.5"/><path d="M8.5 16.2c.3-1.8 1.7-2.8 3.5-2.8s3.2 1 3.5 2.8"/></svg><span class="tip">Terminallar</span></a>
  <span class="sp"></span>
  <a href="/sozlamalar" class="nav" data-nav="settings"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/></svg><i class="badge-n" id="navUnl" hidden></i><span class="tip">Sozlamalar</span></a>
  <button class="nav" id="navTheme"><svg id="icSun" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg><svg id="icMoon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"/></svg><span class="tip" id="themeTip">Yorug' rejim</span></button>
  <button class="nav" id="navLogout"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M15 4h3a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-3"/><path d="M10 16l-4-4 4-4M6 12h10"/></svg><span class="tip">Chiqish</span></button>`;
function setNav(n){
  // Sozlamalar hech qaysi guruhga kirmaydi: oxirgi ochilgan guruh ko'rinib turadi
  let g = GURUH[n];
  try{ if (g) localStorage.setItem("davomat-guruh", g); else g = localStorage.getItem("davomat-guruh"); }catch(e){}
  if (g !== "pul") g = "xodim";
  $$(".side [data-gr]").forEach(b => b.classList.toggle("on", b.dataset.gr === g));
  $$(".side .nav[data-nav]").forEach(b => { const k = b.dataset.nav; b.classList.toggle("active", k === n); b.hidden = !!GURUH[k] && GURUH[k] !== g; });
}
let isAdmin = false;
// data-adm — faqat admin ko'radigan tugma va bo'limlar (server ham alohida tekshiradi)
function paintAdmin(){ document.body.classList.toggle("oddiy", !isAdmin); }

/* ---------- kirish */
let setupMode = false, me = null, timers = [];
const stopTimers = () => { timers.forEach(clearInterval); timers = []; };
function showAuth(setup){
  stopTimers();
  $$(".modal.open").forEach(m => m.classList.remove("open"));
  setupMode = !!setup;
  $("app").hidden = true; $("auth").hidden = false;
  $("authTitle").textContent = setupMode ? "Xush kelibsiz" : SAHIFA.sarlavha;
  $("authSub").textContent = setupMode ? "Dashboard uchun birinchi administrator login va parolini yarating" : "Davom etish uchun tizimga kiring";
  $("aPass2Wrap").hidden = !setupMode;
  $("aPass").autocomplete = setupMode ? "new-password" : "current-password";
  $("aBtn").textContent = setupMode ? "Yaratish va kirish" : "Kirish";
  $("aUser").value = $("aPass").value = $("aPass2").value = "";
  showErr("aErr", ""); setTimeout(() => $("aUser").focus(), 50);
}
$("authForm").onsubmit = async ev => {
  ev.preventDefault();
  const username = $("aUser").value.trim(), password = $("aPass").value;
  if (!username || !password) return showErr("aErr", "Login va parolni kiriting");
  if (setupMode && password !== $("aPass2").value) return showErr("aErr", "Parollar bir xil emas");
  $("aBtn").disabled = true; showErr("aErr", "");
  try{ const d = await post(setupMode ? "/api/auth/setup" : "/api/auth/login", {username, password}); me = d.user; $("aPass").value = $("aPass2").value = ""; startApp(); }
  catch(e){ showErr("aErr", e.message); }
  finally{ $("aBtn").disabled = false; }
};
/* ---------- yorug' / qorong'i rejim */
function paintThemeBtn(){
  const light = document.documentElement.dataset.theme === "light";
  $("icSun").style.display = light ? "none" : ""; $("icMoon").style.display = light ? "" : "none";
  $("themeTip").textContent = light ? "Qorong'i rejim" : "Yorug' rejim";
}
$("navTheme").onclick = () => {
  const t = document.documentElement.dataset.theme === "light" ? "dark" : "light";
  document.documentElement.dataset.theme = t;
  try{ localStorage.setItem("davomat-theme", t); }catch(e){}
  paintThemeBtn();
};
paintThemeBtn();

$("navLogout").onclick = async () => { try{ await post("/api/auth/logout"); }catch(e){} me = null; showAuth(false); };

/* ---------- davriy so'rovlar */
// oyna ko'rinmayotganda so'rov yuborilmaydi; xato bo'lsa oraliq asta uzayadi (1 daqiqagacha)
const PB = {};
function pollOk(k, every){
  const p = PB[k] = PB[k] || {at: 0, fail: 0}, now = Date.now();
  if (document.hidden || now - p.at < Math.min(every * 2 ** p.fail, 60000) - 200) return false;
  p.at = now; return true;
}
const pollEnd = (k, ok) => { if (PB[k]) PB[k].fail = ok ? 0 : Math.min(PB[k].fail + 1, 6); };

/* ---------- qidiruv */
const reQ = () => { if (SAHIFA.qidir) SAHIFA.qidir(); };
const qPh = () => SAHIFA.qidiruvMatni ? SAHIFA.qidiruvMatni() : "Qidirish...";
$("q").oninput = () => { if ($("q").value && isAutofilled($("q"))) return dropAutofill(); $("qClr").hidden = !$("q").value; reQ(); };
$("qClr").onclick = () => { $("q").value = ""; $("qClr").hidden = true; qTyped = false; reQ(); };
$("qForm").onsubmit = e => { e.preventDefault(); $("q").blur(); };   // Enter / telefondagi "Qidirish" tugmasi sahifani qayta yuklamasin
// Har bo'lim (davomat, qarzdorlik) o'z qidiruvi bilan, bo'sh ochiladi:
// bir bo'limda yozilgan so'z boshqasiga o'tib, "hech narsa topilmadi" qilib qo'ymasin.
function qReset(){ const q = $("q"); q.value = ""; $("qClr").hidden = true; qTyped = false; q.placeholder = qPh(); }
// qidiruv har doim bo'sh ochiladi: brauzer saqlangan loginni (telefon, ssilka...) yozib qo'ysa — tozalanadi.
// Foydalanuvchi o'zi yozgan matnga tegilmaydi.
var qTyped = false;
$("q").value = "";
$("q").addEventListener("keydown", () => { qTyped = true; });
$("q").addEventListener("input", e => { if (e.inputType && e.inputType !== "insertReplacementText") qTyped = true; });   // telefon klaviaturasi / ovoz bilan yozish
$("q").addEventListener("blur", () => { if (!$("q").value) qTyped = false; });
$("q").addEventListener("paste", () => { qTyped = true; });
function unAutofill(){
  const q = $("q");
  if (q.value && !qTyped){ q.value = ""; $("qClr").hidden = true; return true; }
  return false;
}
for (const t of [300, 1200, 3000, 8000]) setTimeout(() => { if (unAutofill()) reQ(); }, t);
document.addEventListener("visibilitychange", () => { if (!document.hidden && unAutofill()) reQ(); });
window.addEventListener("pageshow", () => { if (unAutofill()) reQ(); });   // "orqaga" bilan qaytilganda brauzer tiklagan matn
// Brauzer to'ldirgan bo'lsa (:autofill) — darhol, kutmasdan tozalanadi. CSS dagi qAuto animatsiyasi shuni bildiradi.
const isAutofilled = el => { for (const s of [":autofill", ":-webkit-autofill"]){ try{ if (el.matches(s)) return true; }catch(e){} } return false; };
const dropAutofill = () => { const q = $("q"); if (q.value && isAutofilled(q)){ q.value = ""; $("qClr").hidden = true; qTyped = false; reQ(); } };
$("q").addEventListener("animationstart", e => { if (e.animationName === "qAuto") setTimeout(dropAutofill, 0); });
$("q").addEventListener("change", dropAutofill);

/* ---------- qidiruv qatori pastga surilganda qotib turadi */
const topBar = document.querySelector(".top");
function pinScroll(){
  if (!topBar.classList.contains("pin")) return;
  const t = parseFloat(topBar.style.getPropertyValue("--pin-top")) || 0;
  topBar.classList.toggle("stuck", scrollY > 0 && topBar.getBoundingClientRect().top <= t + 1);
}
function pinCalc(){
  const chip = $("searchChip"), on = !chip.hidden && topBar.offsetParent !== null;
  topBar.classList.toggle("pin", on);
  if (!on){ topBar.classList.remove("stuck"); return; }
  // qidiruvdan yuqoridagi qism (telefonda — sarlavha qatori) tepaga chiqib ketadi
  const pad = parseFloat(getComputedStyle(topBar).paddingTop) || 0;
  const off = chip.getBoundingClientRect().top - topBar.getBoundingClientRect().top - pad;
  topBar.style.setProperty("--pin-top", -Math.max(0, Math.round(off)) + "px");
  pinScroll();
}
let pinRaf = 0;
addEventListener("scroll", () => { if (!pinRaf) pinRaf = requestAnimationFrame(() => { pinRaf = 0; pinScroll(); if (SAHIFA.surildi) SAHIFA.surildi(); }); }, {passive: true});
addEventListener("resize", () => { pinCalc(); if (SAHIFA.surildi) SAHIFA.surildi(); });
new MutationObserver(pinCalc).observe($("searchChip"), {attributes: true, attributeFilter: ["hidden"]});
if (document.fonts) document.fonts.ready.then(pinCalc);
pinCalc();

/* ---------- modallar */
const openModal = id => $(id).classList.add("open");
const closeModal = m => m.classList.remove("open");
$$(".modal").forEach(m => m.addEventListener("click", e => { if (e.target === m || e.target.closest("[data-close]")) closeModal(m); }));
document.addEventListener("keydown", e => { if (e.key === "Escape") $$(".modal.open").forEach(closeModal); });


/* ---------- xabar */
let toastT = null;
function toast(msg, ms){
  const t = $("toast"); t.textContent = msg; t.hidden = false; delete t.dataset.bell;
  clearTimeout(toastT); toastT = setTimeout(() => t.hidden = true, ms || 6000);
}
$("toast").onclick = () => { $("toast").hidden = true; };

/* ---------- ishga tushirish */
const holatOl = async () => (await fetch("/api/auth/status", {cache: "no-store"})).json();
async function startApp(s){
  s = s || await holatOl();
  me = s.user; isAdmin = !!s.admin; today = s.today; paintAdmin();
  $("auth").hidden = true; $("app").hidden = false; requestAnimationFrame(pinCalc);
  $("meAv").textContent = (me || "?")[0]; $("meAv").title = me || "";
  stopTimers(); setNav(SAHIFA.nav); qReset();   // qayta kirganda oldingi qidiruv qolib ketmasin
  await SAHIFA.boshla();
}
async function sahifaOch(o){
  SAHIFA = o;
  try{
    const s = await holatOl();
    if (s.authed) startApp(s); else showAuth(s.setup_needed);
  }catch(e){ showAuth(false); showErr("aErr", "Server bilan aloqa yo'q"); }
}
