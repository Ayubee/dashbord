/* Davomat sahifasi: kunlik ro'yxat, oylik tabel, xodimning o'tishlari, Excel hisobot */
/* ---------- holat */
let mode = "day", viewDate = null, viewMonth = null, data = null, maxId = 0, lastEv = null, tid = "";

// /api/state kelganda (today hali eskisi: yarim tunda kun almashsa ro'yxat ham yangi kunga o'tadi)
function holatKeldi(s){
    $("lateLbl").textContent = `Kechikdi (${s.work_start} dan keyin)`;
    renderTermCards();
  const u = s.unlinked;
  $("unlBanner").hidden = !u; $("unlN").textContent = u;
    const opts = `<option value="">Hamma terminallar</option>` + s.terminals.map(t => `<option value="${t.id}">${esc(t.name)}</option>`).join("");
    for (const id of ["tfilter", "rTerm"]){ const el = $(id), v = el.value; if (el.dataset.sig !== opts){ el.innerHTML = opts; el.dataset.sig = opts; el.value = v; } }
    if (today && s.today !== today && viewDate === today){ viewDate = s.today; $("date").value = viewDate; }
  if (lastEv) $("lastAgo").textContent = ago(lastEv.time, s.now);
}
function renderTermCards(){
  const box = $("cards");
  box.querySelectorAll(".tcard").forEach(e => e.remove());
  const html = S.terminals.filter(t => t.active).map(t => {
    const [cls, txt] = termStatus(t);
    return `<div class="card tcard" data-tid="${t.id}" title="${esc(t.error || "")}">
      <div class="k"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="6" y="2.5" width="12" height="19" rx="2"/><circle cx="12" cy="9" r="2.5"/></svg><b>${esc(t.name)}</b>· ${esc(t.host)}${t.model ? " · " + esc(t.model) : ""}</div>
      <div class="big ${cls}"><span class="dot"></span>${esc(txt)}</div>
      <div class="s">o'tishlar: ${t.events_total}${t.last_event ? " · oxirgisi " + ddmm(t.last_event) + " " + hm(t.last_event) + " (" + ago(t.last_event, S.now) + ")" : ""}</div></div>`;
  }).join("") || `<div class="card tcard" data-tid=""><div class="k">Terminal</div><div class="big warn">Hali terminal qo'shilmagan</div><div class="s">Sozlamalar → Terminallar bo'limida qo'shing</div></div>`;
  box.insertAdjacentHTML("afterbegin", html);
  box.querySelectorAll(".tcard").forEach(c => c.onclick = () => { location.href = "/sozlamalar#terminals"; });
}

/* ---------- oxirgi o'tish */
function showLast(e, flash){
  lastEv = e;
  $("lastPh").innerHTML = av(e.key, e.name, `/photo/${e.id}`);
  $("lastName").textContent = e.name || "Nomsiz";
  $("lastSub").innerHTML = `${kpill(e.kind)}${tpill(e.terminal)}<span>${esc(e.code)}</span>`;
  $("lastTime").textContent = hms(e.time);
  $("lastAgo").textContent = S ? ago(e.time, S.now) : "";
  if (flash){ const c = $("lastCard"); c.classList.remove("flash"); void c.offsetWidth; c.classList.add("flash"); }
}
$("lastCard").onclick = () => { if (lastEv) openPerson(lastEv.key, lastEv.name, lastEv.time.slice(0,10), true); };
async function initFeed(){ const d = await j("/api/feed?after=0"); maxId = d.max_id; if (d.events[0]) showLast(d.events[0], false); }
async function pollFeed(){
  try{
    const d = await j(`/api/feed?after=${maxId}`);
    if (d.events.length){
      maxId = d.max_id; showLast(d.events[d.events.length - 1], true);
      if ((mode === "day" && viewDate === today) || (mode === "month" && viewMonth === today.slice(0,7))) load();
    }
    pollEnd("feed", true);
  }catch(e){ pollEnd("feed", false); }
}

/* ---------- kunlik jadval */
const eyeBtn = `<button class="eye" title="O'tishlar rasmlari"><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg></button>`;
const who = r => `<div class="who"><div class="av">${av(r.key, r.name)}</div><div><b>${esc(r.name || "Nomsiz")}</b><small>${esc(r.code || "")}${r.linked ? "" : ' · <span style="color:var(--orange)">bog\'lanmagan</span>'}</small></div></div>`;
function statusPills(r){
  let h = "";
  if (r.late_min > 0) h += `<span class="pill p-late">⏰ Kechikdi ${lateTxt(r.late_min)}</span>`;
  if (r.no_in) h += `<span class="pill p-noout" title="Faqat «Ketdi» bosilgan. Bosib, kelgan vaqtini qo'shing">Kelishi belgilanmagan</span>`;
  if (r.inside) h += `<span class="pill p-in">● Ishda</span>`;
  else if (r.no_out) h += `<span class="pill p-noout" title="Ketgani terminalda belgilanmagan. Bosib, ketgan vaqtini qo'shing">Ketishi belgilanmagan</span>`;
  else if (r.last_out) h += `<span class="pill p-out">Ketgan</span>`;
  else if (!r.late_min) h += `<span class="pill p-in">Keldi</span>`;
  return h;
}
function absPill(r, dt){
  if (dt) return `<span class="pill p-off">Dam olish</span>`;
  const a = r.absence;
  if (a && a.kind === "excused") return `<span class="pill p-exc">Sababli: ${esc(a.reason)}</span>`;
  if (a && a.kind === "unexcused") return `<span class="pill p-abs">✕ Sababsiz</span>`;
  return r.holat === "pending" ? `<span class="pill p-wait">Hali kelmagan</span>` : `<span class="pill p-abs">✕ Kelmadi</span>`;
}
const ishladi = r => r.no_out && !r.inside ? (r.worked_min ? `${hmm(r.worked_min)}<small>to'liq emas</small>` : `<span class="muted" title="Ketishi belgilanmagan — necha soat ishlagani noma'lum">—</span>`) : hmm(r.worked_min);
const match = r => { const q = $("q").value.trim().toLowerCase(); return !q || [r.name, r.code, r.dept].some(v => String(v||"").toLowerCase().includes(q)); };
// kartochka bosilsa — jadval filtrlanadi; qayta bosilsa — hammasi
let dayF = "";
const DAYF = {
  came:   {label: "Kelganlar",              row: () => true,          absent: () => false},
  late:   {label: "Kechikkanlar",           row: r => r.late_min > 0, absent: () => false},
  inside: {label: "Hozir ishdagilar",       row: r => r.inside,       absent: () => false},
  absent: {label: "Kelmaganlar",            row: () => false,         absent: () => true},
  exc:    {label: "Sababli kelmaganlar",    row: () => false,         absent: r => r.holat === "excused"},
  unx:    {label: "Sababsiz kelmaganlar",   row: () => false,         absent: r => r.holat === "unexcused"},
  noout:  {label: "Ketishi belgilanmagan",  row: r => r.no_out,       absent: () => false},
  noin:   {label: "Kelishi belgilanmagan",  row: r => r.no_in,        absent: () => false},
};
const MONF = {
  late:   {label: "Kechikkanlar",           row: r => r.late_days > 0},
  absent: {label: "Kelmagan kuni borlar",   row: r => r.absent_days > 0},
  exc:    {label: "Sababli kelmaganlar",    row: r => r.excused_days > 0},
  unx:    {label: "Sababsiz kelmaganlar",   row: r => r.unexcused_days > 0},
  noout:  {label: "Ketishi belgilanmagan",  row: r => r.no_out_days > 0},
  full:   {label: "Hamma ish kuni kelgan",  row: r => r.rate === 100},
};
function holatTanlov(){
  const F = mode === "day" ? DAYF : MONF;
  if (!F[dayF]) dayF = "";
  $("fHolat").innerHTML = `<option value="">Hamma holatlar</option>` + Object.entries(F).map(([k, f]) => `<option value="${k}">${f.label}</option>`).join("");
  $("fHolat").value = dayF;
}
const chiz = () => mode === "day" ? renderDay() : renderMonth();
function setDayF(f){ dayF = dayF === f ? "" : f; $("fHolat").value = dayF; chiz(); }
$("fHolat").onchange = () => { dayF = $("fHolat").value; chiz(); };
const topilmadi = F => $("q").value.trim() ? `«${esc($("q").value.trim())}» bo'yicha hech kim topilmadi` : F ? `${F.label}: hech kim yo'q` : "Bu davrga ma'lumot yo'q";
document.querySelectorAll("[data-df]").forEach(c => {
  c.onclick = () => setDayF(c.dataset.df);
  c.onkeydown = e => { if (e.key === "Enter" || e.key === " "){ e.preventDefault(); setDayF(c.dataset.df); } };
});
function renderDay(){
  const d = data; if (!d || !d.stats) return;   // oy rejimiga o'tilgan-u, oylik javob hali kelmagan — eski jadvalga tegilmaydi
  const s = d.stats, pct = v => s.total ? Math.round(v / s.total * 100) + "%" : "0%";
  $("sCame").textContent = `${s.came} / ${s.total}`; $("sLate").textContent = s.late; $("sAbsent").textContent = s.absent + s.pending; $("sInside").textContent = s.inside;
  const dt = d.day_type;
  $("dayBanner").hidden = !dt;
  if (dt) $("dayBanner").innerHTML = `<span>${dt.kind === "holiday" ? "🎉 <b>Bayram</b>" : "🌿 <b>Dam olish kuni</b>"}${dt.name ? " — " + esc(dt.name) : ""}. Kelmaganlar hisobga olinmaydi.</span>`;
  $("absLbl").textContent = dt ? "Kelmadi (dam olish)" : d.date === today ? "Hali kelmagan" : s.excused ? `Kelmadi · ${s.excused} sababli` : "Kelmadi";
  $("sRate").textContent = s.rate === null ? "—" : s.rate + "%";
  $("sRateSub").textContent = s.rate === null ? "dam olish kuni hisoblanmaydi" : d.date === today ? "kun hali tugamagan" : `${s.total} xodimdan ${s.came} tasi keldi`;
  $("bCame").style.width = pct(s.came); $("bLate").style.width = pct(s.late); $("bAbsent").style.width = pct(s.absent + s.pending); $("bInside").style.width = pct(s.inside);
  document.querySelectorAll("[data-df]").forEach(c => { c.classList.toggle("on", c.dataset.df === dayF); c.setAttribute("aria-pressed", c.dataset.df === dayF); });
  const F = DAYF[dayF];
  const rows = [];
  d.rows.filter(match).filter(r => !F || F.row(r)).forEach(r => rows.push(`<tr class="row" data-key="${esc(r.key)}" data-name="${esc(r.name)}">
    <td>${who(r)}</td><td>${esc(r.dept) || '<span class="muted">—</span>'}</td>
    <td class="num strong">${hm(r.first_in) || "—"}<small>${esc(r.first_term)}</small></td>
    <td class="num">${r.inside ? "—" : (hm(r.last_out) || "—")}${!r.inside && r.out_next_day ? `<sup class="nd" title="Ertasi kuni chiqqan">+1</sup>` : ""}${!r.inside && r.last_out_term ? `<small>${esc(r.last_out_term)}</small>` : ""}</td>
    <td class="num">${ishladi(r)}</td><td>${statusPills(r)}</td>
    <td><div class="chips">${r.terminals.map(tpill).join("")}</div></td>
    <td class="num">${r.count}</td><td style="text-align:right">${eyeBtn}</td></tr>`));
  d.absent.filter(match).filter(r => !F || F.absent(r)).forEach(r => rows.push(`<tr class="absent" data-key="${esc(r.key)}" data-name="${esc(r.name)}" title="Bosing — kelgan vaqtini qo'shish"><td>${who(r)}</td><td>${esc(r.dept) || "—"}</td><td>—</td><td>—</td><td>—</td>
    <td>${absPill(r, dt)}</td><td>—</td><td class="num">0</td><td></td></tr>`));
  $("tableWrap").innerHTML = `<table><thead><tr><th>Xodim</th><th>Bo'lim</th><th>Keldi</th><th>Ketdi</th><th>Ishladi</th><th>Holat</th><th>Terminal</th><th>O'tishlar</th><th></th></tr></thead>
    <tbody>${rows.join("") || `<tr class="empty"><td colspan="9">${topilmadi(F)}</td></tr>`}</tbody></table>`;
  if (F){
    const n = document.createElement("div"); n.className = "banner"; n.style.marginBottom = "12px";
    n.innerHTML = `<span>Faqat <b>${F.label.toLowerCase()}</b> ko'rsatilmoqda (${rows.length}) — <a class="link">hammasini ko'rsatish</a></span>`;
    n.querySelector("a").onclick = () => setDayF("");
    $("tableWrap").prepend(n);
  }
  $("tableWrap").querySelectorAll("tr.row,tr.absent[data-key]").forEach(tr => tr.onclick = () => openPerson(tr.dataset.key, tr.dataset.name, d.date));
}

/* ---------- oylik tabel */
function renderMonStats(rows){
  const y = k => rows.reduce((a, r) => a + (r[k] || 0), 0), ish = y("work_days"), kel = y("came_work_days");
  const k = (l, v, sub, rang) => `<div class="card stat"${rang ? ` style="color:var(--${rang})"` : ""}><div class="l">${l}</div><div class="v">${v}</div><div class="sub muted">${sub}</div></div>`;
  $("monStats").innerHTML = k("Davomat foizi", ish ? Math.round(kel / ish * 100) + "%" : "—", ish ? `${sum(ish)} ish kunidan ${sum(kel)} tasida kelgan` : "ish kuni yo'q")
    + k("Kelmagan kunlar", sum(y("absent_days")), `sababli ${y("excused_days")} · sababsiz ${y("unexcused_days")}`, "red")
    + k("Kechikishlar", sum(y("late_days")), `${rows.filter(r => r.late_days).length} xodim`, "orange")
    + k("Ketishi belgilanmagan", sum(y("no_out_days")), "bu kunlarning soati to'liq emas");
}
function renderMonth(){
  const d = data; if (!d || !d.days) return;
  $("dayBanner").hidden = true;
  const F = MONF[dayF], rows = d.rows.filter(match).filter(r => !F || F.row(r));
  renderMonStats(d.rows);
  const dayInfo = [];
  let head = `<th>Xodim</th>`;
  for (let i = 1; i <= d.days; i++){
    const ds = `${d.month}-${String(i).padStart(2,"0")}`, wd = new Date(ds + "T12:00:00").getDay();
    const dt = (d.day_types || {})[String(i)];
    const cls = (dt ? (dt.kind === "holiday" ? "hol" : "we") : "") + (ds === d.today ? " td" : "");
    const tip = dt ? (dt.kind === "holiday" ? "Bayram" : "Dam olish") + (dt.name ? ": " + dt.name : "") : "";
    dayInfo.push({ds, cls, future: ds > d.today, rest: !!dt, tip});
    head += `<th class="${cls}"${tip ? ` title="${esc(tip)}"` : ""}>${i}<small>${DSHORT[wd]}</small></th>`;
  }
  head += `<th>Kun</th><th>Soat</th><th>Kech.</th><th title="Sababli kelmagan kunlar">Sab.</th><th title="Sababsiz kelmagan kunlar">✕</th><th title="Jami kelmagan ish kunlari">Kelm.</th><th title="Ish kunlarining necha foizida kelgan">%</th>`;
  const body = rows.map(r => {
    let tds = `<td>${who(r)}</td>`;
    dayInfo.forEach((di, k) => {
      const v = r.days[String(k + 1)], a = (r.abs || {})[String(k + 1)];
      tds += !v && a ? `<td class="${di.cls} ${a.kind === "excused" ? "c-exc" : "c-unx"}" data-day="${di.ds}" title="${a.kind === "excused" ? "Sababli: " + esc(a.reason) : "Sababsiz"}">${a.kind === "excused" ? "S" : "✕"}</td>`
        : !v ? `<td class="${di.cls} c-none"${di.future || di.rest ? "" : ` data-day="${di.ds}"`}${di.tip ? ` title="${esc(di.tip)}"` : ""}>${di.future || di.rest ? "" : "·"}</td>`
        : `<td class="${di.cls} ${v.late > 0 ? "c-late" : ""}" data-day="${di.ds}" title="${v.in ? "Keldi " + v.in : "Kelishi belgilanmagan"}${v.no_out ? " · Ketishi belgilanmagan" : ""}${v.out ? " · Ketdi " + v.out : ""}${v.late > 0 ? " · " + lateTxt(v.late) + " kechikdi" : ""} · ${v.terms.join(", ")}">${v.no_out && !v.w ? "✓?" : hmm(v.w)}</td>`;
    });
    tds += `<td class="tot">${r.total_days}</td><td class="tot">${hmm(r.total_min)}</td><td class="tot" style="color:var(--orange)">${r.late_days || ""}</td><td class="tot">${r.excused_days || ""}</td><td class="tot" style="color:var(--red)">${r.unexcused_days || ""}</td><td class="tot">${r.absent_days || ""}</td><td class="tot">${r.rate === null ? "" : r.rate}</td>`;
    return `<tr class="row" data-key="${esc(r.key)}" data-name="${esc(r.name)}">${tds}</tr>`;
  }).join("");
  $("tableWrap").innerHTML = `<table class="tabel"><thead><tr>${head}</tr></thead><tbody>${body || `<tr class="empty"><td colspan="${d.days + 8}">${topilmadi(F)}</td></tr>`}</tbody></table>`;
  $("tableWrap").querySelectorAll("td[data-day]").forEach(td => { td.style.cursor = "pointer"; td.onclick = () => { const tr = td.parentElement; openPerson(tr.dataset.key, tr.dataset.name, td.dataset.day); }; });
}

/* ---------- davomat dinamikasi (kunma-kun foiz) */
let dgSeq = 0, dgOxirgi = "", dgVaqt = 0;
async function loadDinamika(){
  const tor = matchMedia("(max-width:760px)").matches, seq = ++dgSeq;
  let a, b;
  if (mode === "month"){ a = viewMonth + "-01"; b = addDays(addMonths(viewMonth, 1) + "-01", -1); }
  else { const n = tor ? 14 : 30; b = viewDate <= today && viewDate > addDays(today, -n) ? today : viewDate; a = addDays(b, 1 - n); }
  if (a > today){ $("dgSub").textContent = ""; $("dgPlot").innerHTML = `<p class="muted dgbosh">Bu kunlar hali kelmagan</p>`; return; }
  try{
    const d = await j(`/api/davomat/dinamika?from=${a}&to=${b}${tid ? "&terminal=" + tid : ""}`);
    if (seq === dgSeq) dinamikaChiz(d.days);
  }catch(e){ if (seq === dgSeq && e.message !== "auth"){ $("dgSub").textContent = ""; $("dgPlot").innerHTML = `<p class="muted dgbosh">Grafikni yuklab bo'lmadi. ${esc(e.message)}</p>`; } }
}
const kunQisqa = d => d.slice(8, 10) + "." + d.slice(5, 7);
function dinamikaChiz(ks){
  $("dgTip").hidden = true;
  const ish = ks.filter(k => k.rate !== null && k.total && k.tugadi), or = ish.length ? Math.round(ish.reduce((s, k) => s + k.came, 0) / ish.reduce((s, k) => s + k.total, 0) * 100) : null;
  $("dgSub").textContent = `${ddmm(ks[0].date)} – ${ddmm(ks[ks.length - 1].date)}${or === null ? "" : ` · o'rtacha ${or}%${ks.some(k => !k.tugadi) ? " (bugunsiz)" : ""}`}`;
  const qadam = Math.ceil(ks.length / (matchMedia("(max-width:760px)").matches ? 5 : 10));
  $("dgPlot").innerHTML = ks.map((k, i) => {
    const izoh = k.rate === null ? (k.dam ? k.dam : "ma'lumot yo'q") : `${k.rate}% keldi`;
    return `<button type="button" class="dgk${k.rate === null ? " dam" : ""}${k.tugadi ? "" : " bugun"}${mode === "day" && k.date === viewDate ? " on" : ""}" data-i="${i}" aria-label="${ddmm(k.date)}: ${esc(izoh)}">`
      + `<i style="height:${Math.round((k.rate || 0) * 1.2)}px"></i>${(ks.length - 1 - i) % qadam ? "" : `<small>${kunQisqa(k.date)}</small>`}</button>`;
  }).join("");
  $("dgPlot").querySelectorAll(".dgk").forEach(b => {
    const k = ks[+b.dataset.i];
    b.onmouseenter = b.onfocus = () => {
      const t = $("dgTip"), q = $("dinam").getBoundingClientRect(), r = b.getBoundingClientRect();
      t.innerHTML = `<b>${k.rate === null ? esc(k.dam || "Ma'lumot yo'q") : k.rate + "%"}</b><span>${ddmm(k.date)}${k.tugadi ? "" : " · kun tugamagan"}</span>`
        + (k.total && k.rate !== null ? `<span>Keldi: ${k.came} / ${k.total}</span><span>Kechikdi: ${k.late}</span>${k.excused ? `<span>Sababli: ${k.excused}</span>` : ""}` : k.came ? `<span>Keldi: ${k.came}</span>` : "");
      t.hidden = false;
      t.style.left = Math.max(8, Math.min(q.width - t.offsetWidth - 8, r.left - q.left + r.width / 2 - t.offsetWidth / 2)) + "px";
      t.style.top = $("dgPlot").offsetTop - 6 + "px";
    };
    b.onmouseleave = b.onblur = () => { $("dgTip").hidden = true; };
    b.onclick = () => { viewDate = k.date; $("date").value = viewDate; setMode("day"); };
  });
}

let loadSeq = 0;
function skelet(){ $("tableWrap").innerHTML = `<div class="skel" role="status" aria-label="Yuklanmoqda">${"<i></i>".repeat(6)}</div>`; }
async function load(){
  // faqat eng oxirgi so'rov javobi chiziladi: sekin kelgan eski javob (boshqa kun/oy/rejim) yangisini bosib ketmasin
  const seq = ++loadSeq, m = mode;
  if (!data) skelet();
  const dgKey = [mode, mode === "day" ? viewDate : viewMonth, tid].join("|");
  if (dgKey !== dgOxirgi || Date.now() - dgVaqt > 60000){ dgOxirgi = dgKey; dgVaqt = Date.now(); loadDinamika(); }
  try{
    const tq = tid ? `&terminal=${tid}` : "";
    const d = await j(m === "day" ? `/api/day?date=${viewDate}${tq}` : `/api/month?month=${viewMonth}${tq}`);
    if (seq !== loadSeq || m !== mode) return;
    data = d; if (m === "day") renderDay(); else renderMonth();
    const n = new Date(); $("updTxt").textContent = `Yangilandi: ${String(n.getHours()).padStart(2,"0")}:${String(n.getMinutes()).padStart(2,"0")}`;
    xatoQutisi("xatoBox", ""); $("tableWrap").classList.remove("eski");
  }catch(e){ if (seq === loadSeq && e.message !== "auth"){      // tanlangan kunning ma'lumoti kelmadi: boshqa kunniki jim qolib ketmasin
    xatoQutisi("xatoBox", `Davomatni yuklab bo'lmadi. ${e.message}`, load); $("tableWrap").classList.add("eski"); if (!data) $("tableWrap").innerHTML = "";
    $("updTxt").textContent = data ? "Ekrandagi ma'lumot eskirgan" : ""; } }
}
function setMode(m){
  mode = m;
  $("mDay").classList.toggle("on", m === "day"); $("mMonth").classList.toggle("on", m === "month");
  $("date").hidden = m !== "day"; $("month").hidden = m !== "month"; $("dayStats").hidden = m !== "day"; $("monStats").hidden = m !== "month";
  holatTanlov();
  load();
}
$("mDay").onclick = () => setMode("day");
$("mMonth").onclick = () => setMode("month");
$("prev").onclick = () => { if (mode === "day"){ viewDate = addDays(viewDate, -1); $("date").value = viewDate; } else { viewMonth = addMonths(viewMonth, -1); $("month").value = viewMonth; } load(); };
$("next").onclick = () => { if (mode === "day"){ viewDate = addDays(viewDate, 1); $("date").value = viewDate; } else { viewMonth = addMonths(viewMonth, 1); $("month").value = viewMonth; } load(); };
$("goToday").onclick = () => { viewDate = today; viewMonth = today.slice(0,7); $("date").value = viewDate; $("month").value = viewMonth; load(); };
$("date").onchange = () => { viewDate = $("date").value || today; load(); };
$("month").onchange = () => { viewMonth = $("month").value || today.slice(0,7); load(); };
$("tfilter").onchange = () => { tid = $("tfilter").value; load(); };
$("refresh").onclick = () => { dgVaqt = 0; pollState(); load(); };
$("unlLink").onclick = () => { location.href = "/sozlamalar#match"; };

/* ---------- xodim rasmlari */
const KFIX = [["", "Avtomatik (terminal)"], ["in", "Keldi"], ["out", "Ketdi"], ["repeat", "Hisobga olinmasin"]];
let personSeq = 0, P = null;
async function openPerson(key, name, date, all){
  const seq = ++personSeq;
  P = {key, name, date, all};
  const d = await j(`/api/person?key=${encodeURIComponent(key)}&date=${date}${tid && !all ? "&terminal=" + tid : ""}`);
  if (seq !== personSeq) return;   // ketma-ket ikki xodim bosilsa, birinchisining kechikkan javobi ikkinchisini almashtirmasin
  $("pAv").innerHTML = av(key, name);
  $("pName").textContent = name || "Nomsiz";
  $("pSub").textContent = `${uzDate(date)} · ${d.events.length} ta o'tish`;
  $("pGrid").innerHTML = d.events.map(e => {
    const cur = e.manual ? e.kind : "";
    const opts = KFIX.map(([v, t]) => `<option value="${v}"${v === cur ? " selected" : ""}>${t}</option>`).join("");
    const note = e.manual ? `<small>Qo'lda: ${esc(e.manual_by || "")} · ${esc(e.manual_at ? `${e.manual_at.slice(8, 10)}.${e.manual_at.slice(5, 7)} ${e.manual_at.slice(11, 16)}` : "")}</small>` : "";
    if (e.added) return `<div class="shot"><i class="ph"><b>✍️</b>Qo'lda qo'shilgan</i><div><b>${hms(e.time).slice(0, 5)}${e.time.slice(0, 10) !== date ? ` <sup class="nd">+1</sup>` : ""}</b>${kpill(e.kind)}${tpill(e.terminal)}</div>`
      + `<span class="kfix"><small>Qo'shdi: ${esc(e.manual_by || "")}</small><button type="button" class="link" data-del="${e.id}">O'chirish</button></span></div>`;
    return `<div class="shot"><img alt="" src="/photo/${e.id}" onerror="this.style.visibility='hidden'"><div><b>${hms(e.time)}${e.time.slice(0, 10) !== date ? ` <sup class="nd" title="${e.time.slice(8, 10)}.${e.time.slice(5, 7)}">+1</sup>` : ""}</b>${kpill(e.kind)}${tpill(e.terminal)}</div>`
      + `<label class="kfix"><select data-ev="${e.id}" aria-label="Holatni o'zgartirish">${opts}</select>${note}</label></div>`;
  }).join("") || `<p class="muted">Bu kunda o'tish yo'q</p>`;
  $("pGrid").querySelectorAll("select[data-ev]").forEach(sel => sel.onchange = async () => {
    sel.disabled = true;
    try{ await post("/api/events/kind", {id: +sel.dataset.ev, kind: sel.value}); }
    catch(e){ alert(e.message); }
    await openPerson(key, name, date, all);
    load();
  });
  $("pGrid").querySelectorAll("[data-del]").forEach(b => b.onclick = async () => {
    if (!confirm("Qo'lda qo'shilgan o'tish o'chirilsinmi?")) return;
    b.disabled = true;
    try{ await post("/api/events/delete", {id: +b.dataset.del}); }
    catch(e){ alert(e.message); }
    await openPerson(key, name, date, all);
    load();
  });
  // forma: oxirgi o'tish "Keldi" bo'lsa — "Ketdi" taklif qilinadi
  const real = d.events.filter(e => e.kind !== "repeat");
  $("paKind").value = real.length && real[real.length - 1].kind === "in" ? "out" : "in";
  $("paDate").value = date; $("paDate").max = today; $("paTime").value = "";
  showErr("paErr", "");
  // kelmaganlik: shu kuni o'tishi yo'q bo'lsa
  const box = $("pAbs"), dtp = d.day_type, ab = d.absence;
  box.hidden = d.events.length > 0;
  if (!box.hidden){
    const reasons = d.reasons || [];
    if (ab && ab.kind === "excused" && ab.reason && !reasons.includes(ab.reason)) reasons.push(ab.reason);
    $("paAbs").innerHTML = `<option value="">— belgilanmagan —</option><option value="unexcused">✕ Sababsiz</option>`
      + reasons.map(x => `<option value="excused|${esc(x)}">Sababli: ${esc(x)}</option>`).join("");
    $("paAbs").value = ab ? (ab.kind === "excused" ? "excused|" + ab.reason : "unexcused") : "";
    $("paFrom").value = date; $("paTo").value = date; $("paTo").min = date;
    $("pAbsNote").textContent = dtp ? `Bu kun — ${dtp.kind === "holiday" ? "bayram" : "dam olish"}${dtp.name ? " (" + dtp.name + ")" : ""}: kelmaganlik hisobga olinmaydi. Bir necha kunni belgilasangiz, dam olish kunlari o'tkazib yuboriladi.`
      : ab ? `Belgilagan: ${ab.by || ""}. Bir necha kun (masalan otpusk) uchun «gacha» sanasini o'zgartiring.` : "Bir necha kun (masalan otpusk) uchun «gacha» sanasini o'zgartiring. Dam olish kunlari o'tkazib yuboriladi.";
    showErr("paAbsErr", ""); $("paAbsOk").style.display = "none";
  }
  openModal("mPerson");
}
$("paFrom").onchange = () => { $("paTo").min = $("paFrom").value; if ($("paTo").value < $("paFrom").value) $("paTo").value = $("paFrom").value; };
$("pAbs").addEventListener("submit", async ev => {
  ev.preventDefault();
  if (!P) return;
  const v = $("paAbs").value, [kind, ...rest] = v.split("|");
  const btn = $("paAbsBtn"); btn.disabled = true; showErr("paAbsErr", "");
  try{
    const r = await post("/api/absence", {key: P.key, kind, reason: rest.join("|"), from: $("paFrom").value, to: $("paTo").value});
    showOk("paAbsOk", !kind ? "Belgi olib tashlandi" : r.days > 1 ? `${r.days} kun belgilandi` : "Saqlandi");
    load();
  }catch(e){ showErr("paAbsErr", e.message); }
  finally{ btn.disabled = false; }
});
$("pAdd").addEventListener("submit", async ev => {
  ev.preventDefault();
  if (!P) return;
  const btn = $("paBtn"); btn.disabled = true; showErr("paErr", "");
  try{
    await post("/api/events/add", {key: P.key, kind: $("paKind").value, date: $("paDate").value, time: $("paTime").value});
    await openPerson(P.key, P.name, P.date, P.all);
    load();
  }catch(e){ showErr("paErr", e.message); }
  finally{ btn.disabled = false; }
});

/* ---------- Excel hisobot */
function openExcel(){
  if (mode === "month" && viewMonth){ const [y, m] = viewMonth.split("-").map(Number); $("from").value = `${viewMonth}-01`; $("to").value = `${viewMonth}-${String(new Date(y, m, 0).getDate()).padStart(2,"0")}`; }
  else { $("from").value = viewDate; $("to").value = viewDate; }
  $("rTerm").value = tid; openModal("mReport");
}
$("btnExcel").onclick = openExcel;
$("exportBtn").onclick = async () => {
  showErr("rErr", "");
  const f = $("from").value || today, t = $("to").value || f, r = $("rTerm").value;
  if (t < f) return showErr("rErr", "Tugash sanasi boshlanishdan oldin bo'lmasin");
  if (f > today) return showErr("rErr", "Kelajakdagi kun uchun hisobot yo'q");
  if ((new Date(t) - new Date(f)) / 864e5 >= 93) return showErr("rErr", "Davr juda uzun — ko'pi bilan 93 kun (3 oy)");
  const btn = $("exportBtn"), old = btn.textContent;
  btn.disabled = true; btn.textContent = "Tayyorlanmoqda…";
  try{
    const res = await api(`/api/export.xlsx?from=${f}&to=${t}${r ? "&terminal=" + r : ""}`);
    if (!res.ok || !(res.headers.get("Content-Type") || "").includes("spreadsheet")){
      const d = await res.json().catch(() => ({})); throw new Error(d.error || ("Xato " + res.status));
    }
    const url = URL.createObjectURL(await res.blob()), a = document.createElement("a");
    a.href = url; a.download = `davomat_${f}_${t}.xlsx`;
    document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 60000);
    closeModal($("mReport")); toast("Excel fayl yuklandi");
  }catch(e){ if (e.message !== "auth") showErr("rErr", e.message); }
  finally{ btn.disabled = false; btn.textContent = old; }
};

/* ---------- ishga tushirish */
async function boshla(){
  await pollState();
  viewDate = today; viewMonth = today.slice(0, 7);
  $("date").value = viewDate; $("month").value = viewMonth;
  setMode(mode);
  const live = () => { if (pollOk("feed", 1500)) pollFeed(); }, stat = () => { if (pollOk("state", 5000)) pollState(); };
  document.onvisibilitychange = () => { if (!document.hidden && me){ live(); stat(); load(); } };
  await initFeed();
  timers.push(setInterval(live, 1500), setInterval(stat, 5000), setInterval(() => { if (!document.hidden) load(); }, 30000));
}
sahifaOch({
  nav: "davomat", sarlavha: "Davomat", boshla, holat: holatKeldi,
  qidir: chiz,
  qidiruvMatni: () => "Xodim, tabel raqami yoki bo'lim...",
  xabarBosildi: () => { location.href = "/bildirishnomalar"; },
});
