/* Savdo, Rasxodlar, Hodimlar oyligi, Terminal holati, Bildirishnomalar, Sozlamalar.
   Davomat (/davomat) va Qarzdorlik (/qarzdorlik) alohida sahifalarda. */
let view = "", tid = "";
const BOLIM = {sales: ["/savdo", () => showSales()], exp: ["/rasxodlar", () => showExp()], hd: ["/oylik", () => showHd()],
  term: ["/terminal", () => showTerm()], notif: ["/bildirishnomalar", () => showNotif()], settings: ["/sozlamalar", () => showSettings(location.hash.slice(1))]};
// bo'lim ochildi: menyu, manzil va sarlavha
function bolim(n){
  setNav(n); $("viewHd").hidden = n !== "hd"; document.title = $("pageTitle").textContent;
  if (location.pathname !== BOLIM[n][0]) history.pushState(null, "", BOLIM[n][0]);
}
const manzilOch = () => { const b = Object.values(BOLIM).find(x => x[0] === location.pathname); (b || BOLIM.sales)[1](); };
addEventListener("popstate", manzilOch);
$$(".side .nav[data-nav]").forEach(b => { const x = BOLIM[b.dataset.nav]; if (x) b.onclick = e => { if (e.ctrlKey || e.metaKey || e.shiftKey) return; e.preventDefault(); if (b.dataset.nav === "settings") showSettings(); else x[1](); }; });
function showSettings(tab){
  view = "settings"; $("viewSettings").hidden = false; $("viewSales").hidden = true; $("viewExp").hidden = true; $("viewTerm").hidden = true; $("viewNotif").hidden = true; $("searchChip").hidden = true;
  $("pageTitle").textContent = "Sozlamalar"; bolim("settings");
  const bor = t => { const b = document.querySelector(`[data-st="${t}"]`); return b && (isAdmin || !("adm" in b.dataset)); };
  openTab(bor(tab) ? tab : bor(curTab) ? curTab : "staff");
}

/* ================= SAVDO (BILLZ) ================= */
let sv = "sales", per = "today", SD = null;
function showSales(){
  const fresh = view !== "sales";
  view = "sales"; if (fresh) qReset(); $("viewSettings").hidden = true; $("viewSales").hidden = false; $("viewExp").hidden = true; $("viewTerm").hidden = true; $("viewNotif").hidden = true; $("searchChip").hidden = false;
  $("pageTitle").textContent = "Savdo (BILLZ)"; bolim("sales");
  if (!$("sFrom").value) setPer(per, true);
  loadSales();
}
function setPer(p, quiet){
  per = p; $$("#perSeg button").forEach(b => b.classList.toggle("on", b.dataset.per === p));
  let a = today, b = today;
  if (p === "yday") a = b = addDays(today, -1);
  if (p === "week") a = addDays(today, -6);
  if (p === "month") a = today.slice(0, 7) + "-01";
  $("sFrom").value = a; $("sTo").value = b;
  if (!quiet) loadSales();
}
$$("#perSeg button").forEach(b => b.onclick = () => setPer(b.dataset.per));
$$("#svTabs button").forEach(b => b.onclick = () => { sv = b.dataset.sv; shopSel = null; qReset(); $$("#svTabs button").forEach(x => x.classList.toggle("on", x === b)); loadSales(); });
for (const id of ["sFrom", "sTo"]) $(id).onchange = () => { per = ""; $$("#perSeg button").forEach(b => b.classList.remove("on"));
  if ($("sTo").value < $("sFrom").value) $("sTo").value = $("sFrom").value; loadSales(); };
$("sRefresh").onclick = () => loadSales(true);
$("bxFund").onchange = () => { $("bxArt").value = ""; renderSales(); };
$("bxArt").onchange = () => renderSales();
$("bzGo").onclick = () => showSettings("billz");
let salesSeq = 0;
async function loadSales(fresh){
  if (sv === "shops") return loadShops(fresh);
  $("perBox").style.display = sv === "sales" || sv === "exp" || sv === "prod" ? "contents" : "none";
  $("sXls").hidden = sv !== "sales" && sv !== "stock";
  $("dXls").hidden = sv !== "debts";
  $("dStaff").hidden = sv !== "exp";
  $("bxFilt").style.display = sv === "exp" ? "contents" : "none";
  const seq = ++salesSeq;
  $("sUpd").textContent = sv === "stock" ? "Yuklanmoqda… (ombor birinchi marta ~20 soniya)" : sv === "prod" ? "Yuklanmoqda… (birinchi marta 1–2 daqiqa)" : (sv === "sales" && $("sFrom").value !== $("sTo").value ? "Yuklanmoqda… (birinchi marta biroz vaqt oladi)" : "Yuklanmoqda…");
  const url = sv === "sales" ? `/api/sales?from=${$("sFrom").value}&to=${$("sTo").value}`
    : sv === "prod" ? `/api/sales/products?from=${$("sFrom").value}&to=${$("sTo").value}${prodShop ? "&shop=" + encodeURIComponent(prodShop) : ""}`
    : sv === "exp" ? `/api/sales/expenses?from=${$("sFrom").value}&to=${$("sTo").value}${fresh ? "&fresh=1" : ""}` : `/api/sales/${sv}`;
  try{
    const d = await j(url);
    if (seq !== salesSeq) return;
    SD = {kind: sv, ...d};
    $("bzNot").hidden = d.connected !== false;
    $("sErr").hidden = !d.error; $("sErr").textContent = d.error || "";
    $("sUpd").textContent = d.fetched ? `BILLZ: ${hm(d.fetched)}` : "";
    renderSales();
    if (sv === "sales" && d.connected !== false && !d.error)
      salesExtras(() => seq === salesSeq && SD && SD.kind === "sales", $("sFrom").value, $("sTo").value, null);
    if (sv === "stock" && d.connected !== false && !d.error) stockExtras(() => seq === salesSeq && SD && SD.kind === "stock");
  }catch(e){ if (seq === salesSeq){ $("sUpd").textContent = ""; } }
}
function renderSales(){ renderSales0(); qNote($("salesBody")); }
function renderSales0(){
  const d = SD, box = $("salesBody");
  if (!d || d.connected === false || d.error){ box.innerHTML = ""; return; }
  if (d.kind === "sales") return renderSalesMain(d, box);
  if (d.kind === "stock") return renderStock(d, box);
  if (d.kind === "prod") return renderProd(d, box);
  if (d.kind === "debts") return renderDebts(d, box);
  if (d.kind === "shops") return shopSel ? renderShop(d, box) : renderShops(d, box);
  if (d.kind === "exp"){
    if (d.need_panel){ box.innerHTML = `<div class="banner warn"><span>BILLZ rasxodlari integratsiya kaliti orqali berilmaydi. <a id="bxGo">Sozlamalar → BILLZ</a> bo'limida <b>BILLZ panel logini</b> (telefon va parol) ni kiriting.</span></div>`;
      $("bxGo").onclick = () => showSettings("billz"); return; }
    return renderExp(d, box, BXO);
  }
}
/* --- oldingi davr bilan taqqoslash va oylik reja (asosiy ma'lumotdan keyin alohida yuklanadi — sahifa kutib qolmasin) */
const pctTxt = p => (Math.abs(p) < 10 ? Math.abs(p).toFixed(1) : String(Math.round(Math.abs(p)))) + "%";
function dlt(cur, prev, lbl, inv){
  if (prev == null || cur == null || !isFinite(prev)) return `<div class="dlt"></div>`;
  if (!prev) return `<div class="dlt flat"><span>${esc(lbl)}: oldin 0</span></div>`;
  const p = (cur - prev) / Math.abs(prev) * 100, cls = Math.abs(p) < 0.5 ? "flat" : (inv ? p < 0 : p > 0) ? "up" : "down";
  return `<div class="dlt ${cls}" title="${esc(lbl)}: ${sum(prev)}">${cls === "flat" ? "≈ o'zgarmadi" : (p > 0 ? "▲ " : "▼ ") + pctTxt(p)} <span>${esc(lbl)}</span></div>`;
}
function wkLine(cur, w){
  if (!w) return "";
  const wd = DAYS[new Date(w.date + "T12:00:00").getDay()], p = w.total ? (cur - w.total) / Math.abs(w.total) * 100 : null;
  return `<div class="dlt wk" title="${ddmm(w.date)} — ${sum(w.total)} so'm">O'tgan ${wd}: ${short(w.total)}${p == null ? "" : ` (${p >= 0 ? "▲" : "▼"} ${pctTxt(p)})`}</div>`;
}
const monName = mo => { const m = MONTHS[+mo.slice(5, 7) - 1]; return m[0].toUpperCase() + m.slice(1); };
const planTarget = (P, shop) => { const pl = P.plan || {};
  return shop ? pl[shop] || 0 : pl[""] || Object.entries(pl).reduce((a, [k, v]) => a + (k ? v : 0), 0); };
const planColor = fcp => fcp == null ? "var(--teal)" : fcp >= 1 ? "var(--green)" : fcp >= .9 ? "var(--orange)" : "var(--red)";
function planCard(P, shop){
  if (!P || !P.month) return "";
  const target = planTarget(P, shop), act = P.actual || 0, fc = P.forecast, cur = P.state === "current";
  const inh = P.plan_from && P.plan_from !== P.month ? ` <small class="muted" style="font-weight:400">(${MONTHS[+P.plan_from.slice(5) - 1]} rejasi)</small>` : "";
  const head = `<div class="ph"><h3>${monName(P.month)} ${P.month.slice(0, 4)} — oylik reja${shop ? " · " + esc(shop) : ""}${target ? inh : ""}</h3><span class="sp"></span>
    <button class="link" id="plEdit" type="button">✎ ${target ? "Rejani o'zgartirish" : "Reja kiritish"}</button></div>`;
  if (P.state === "future") return `<div class="card pad plan">${head}<div class="muted" style="font-size:13px">Bu oy hali boshlanmagan.${target ? ` Reja: <b>${short(target)} so'm</b>` : ""}</div></div>`;
  if (!target) return `<div class="card pad plan">${head}<div class="muted" style="font-size:13px">Reja kiritilmagan.${cur && fc != null
    ? ` Hozirgi sur'atda oy oxirigacha taxminan <b style="color:var(--text)">${short(fc)} so'm</b> savdo bo'ladi (hozircha ${short(act)}).`
    : ` Oy savdosi: <b style="color:var(--text)">${short(act)} so'm</b>.`}</div></div>`;
  const fcp = cur && fc != null ? fc / target : null, left = Math.max(0, target - act), rem = P.days - P.elapsed;
  const need = cur && rem > 0.05 ? left / rem : null, col = planColor(cur ? fcp : act / target);
  const note = !cur ? (act >= target ? `<span class="ok">✓ Oy yakunlandi — reja bajarildi: ${Math.round(act / target * 100)}%</span>`
      : `<span style="color:var(--red)">Oy yakunlandi — rejaning ${Math.round(act / target * 100)}% i bajarildi (${short(target - act)} so'm yetmadi)</span>`)
    : act >= target ? `<span class="ok">✓ Reja bajarildi! Hozircha ${Math.round(act / target * 100)}%</span>`
    : fcp == null ? "" : fcp >= 1 ? `<span class="ok">✓ Hozirgi sur'atda reja bajariladi — prognoz: rejaning ${Math.round(fcp * 100)}%</span>`
    : `<span style="color:${col}">Hozirgi sur'atda rejaning ${Math.round(fcp * 100)}% i bajariladi. Rejaga yetish uchun qolgan kunlarda kuniga ~${short(need)} so'm sotish kerak.</span>`;
  const exp = P.elapsed / P.days;
  const bar = (a, t, c, sm) => `<div class="pbar${sm ? " sm" : ""}"><i style="width:${Math.min(100, a / t * 100)}%;background:${c}"></i>${cur ? `<u style="left:${exp * 100}%" title="Bugungacha bajarilishi kerak edi: ~${Math.round(exp * 100)}%"></u>` : ""}</div>`;
  const shopRows = shop ? [] : Object.entries(P.plan || {}).filter(([k, v]) => k && v).map(([n, t]) => {
    const a = (P.shops || {})[n] || 0, f = cur && P.shop_forecast ? P.shop_forecast[n] : null;
    return `<li><span title="${esc(n)}">${esc(n)}</span><b>${Math.round(a / t * 100)}%</b>${bar(a, t, planColor(f != null ? f / t : a / t), true)}
      <small>${short(a)} / ${short(t)} so'm${f != null ? ` · prognoz ${short(f)} (${Math.round(f / t * 100)}%)` : ""}</small></li>`; });
  return `<div class="card pad plan">${head}
    ${bar(act, target, col)}
    <div class="pnums">
      <div>Bajarildi<b>${short(act)} <small class="muted" style="font-size:12px">${Math.round(act / target * 100)}%</small></b></div>
      <div>Reja<b>${short(target)}</b></div>
      ${cur ? `<div>Prognoz (oy oxiri)<b style="color:${col}">${fc != null ? short(fc) : "—"}</b></div><div>Kuniga kerak<b>${need != null && left > 0 ? short(need) : "—"}</b></div>`
        : `<div>Farq<b style="color:${act >= target ? "var(--green)" : "var(--red)"}">${act >= target ? "+" : "−"}${short(Math.abs(act - target))}</b></div><div></div>`}
    </div>
    ${note ? `<div class="pnote">${note}</div>` : ""}
    ${shopRows.length ? `<ul class="pshops">${shopRows.join("")}</ul>` : ""}</div>`;
}
function shopPlan(P, name){   // do'kon kartochkasidagi kichik reja chizig'i
  const t = P && P.plan && P.plan[name];
  if (!t || P.state === "future") return "";
  const a = (P.shops || {})[name] || 0, f = P.state === "current" && P.shop_forecast ? P.shop_forecast[name] : null;
  return `<div class="splan">${monName(P.month)} rejasi: <b style="color:var(--text)">${Math.round(a / t * 100)}%</b> · ${short(a)} / ${short(t)}${f != null ? ` · prognoz ${Math.round(f / t * 100)}%` : ""}
    <div class="pbar sm"><i style="width:${Math.min(100, a / t * 100)}%;background:${planColor(f != null ? f / t : a / t)}"></i>${P.state === "current" ? `<u style="left:${P.elapsed / P.days * 100}%"></u>` : ""}</div></div>`;
}
function bindPlan(box, P){ const b = box.querySelector("#plEdit"); if (b) b.onclick = () => openPlan(P); }
let planMonth = null;
function openPlan(P){
  planMonth = P.month;
  const pl = P.plan || {};
  $("plTitle").textContent = `${monName(P.month)} ${P.month.slice(0, 4)} — oylik reja`;
  $("plAll").value = pl[""] ? sum(pl[""]) : "";
  $("plShops").innerHTML = (P.shop_names || []).map(n => `<label class="field"><span>${esc(n)}</span><input data-shop="${esc(n)}" inputmode="decimal" value="${pl[n] ? sum(pl[n]) : ""}" placeholder="Reja yo'q"></label>`).join("")
    || '<p class="muted" style="font-size:13px">BILLZ do\'konlari topilmadi — faqat umumiy reja kiritish mumkin.</p>';
  showErr("plErr", ""); openModal("mPlan");
}
function parseAmt(s){
  s = String(s || "").trim().toLowerCase().replace(/so['ʻ’`]?m|сум/g, "");
  if (!s) return 0;
  const mul = /mlrd|млрд/.test(s) ? 1e9 : /mln|млн|million/.test(s) ? 1e6 : /ming|тыс/.test(s) ? 1e3 : 1;
  let n = s.replace(/[^\d.,]/g, "");
  if ((n.match(/[.,]/g) || []).length > 1 || (mul === 1 && /[.,]\d{3}$/.test(n))) n = n.replace(/[.,]/g, "");   // 1.500.000 / 150,000
  else n = n.replace(",", ".");
  const v = parseFloat(n);
  return isFinite(v) && v >= 0 ? Math.round(v * mul) : NaN;
}
$("planForm").onsubmit = async ev => {
  ev.preventDefault(); showErr("plErr", "");
  const plan = {}, all = parseAmt($("plAll").value);
  if (isNaN(all)) return showErr("plErr", "Umumiy reja summasi noto'g'ri");
  if (all) plan[""] = all;
  for (const i of $("plShops").querySelectorAll("input[data-shop]")){
    const v = parseAmt(i.value);
    if (isNaN(v)) return showErr("plErr", `«${i.dataset.shop}» rejasi noto'g'ri`);
    if (v) plan[i.dataset.shop] = v;
  }
  $("plBtn").disabled = true;
  try{ await post("/api/sales/plan", {month: planMonth, plan}); closeModal($("mPlan")); sv === "shops" ? loadShops() : loadSales(); }
  catch(e){ showErr("plErr", e.message); }
  finally{ $("plBtn").disabled = false; }
};
/* ---------- savdo: Excel eksport */
function xlsPer(k){
  let a = today, b = today;
  if (k === "yday") a = b = addDays(today, -1);
  if (k === "week") a = addDays(today, -6);
  if (k === "month") a = today.slice(0, 7) + "-01";
  if (k === "pmonth"){ b = addDays(today.slice(0, 7) + "-01", -1); a = b.slice(0, 7) + "-01"; }
  return [a, b];
}
function xlsMark(){
  const f = $("xlFrom").value, t = $("xlTo").value;
  $$("#xlPer button").forEach(b => { const [a, e] = xlsPer(b.dataset.x); b.classList.toggle("on", a === f && e === t); });
}
$$("#xlPer button").forEach(b => b.onclick = () => { const [a, e] = xlsPer(b.dataset.x); $("xlFrom").value = a; $("xlTo").value = e; xlsMark(); });
for (const id of ["xlFrom", "xlTo"]) $(id).onchange = () => { if ($("xlTo").value && $("xlTo").value < $("xlFrom").value) $("xlTo").value = $("xlFrom").value; xlsMark(); };
$("sXls").onclick = async () => {
  $("xlFrom").max = $("xlTo").max = today;
  $("xlFrom").value = $("sFrom").value || today; $("xlTo").value = $("sTo").value || today; xlsMark();
  const cur = shopSel || $("xlShop").value;
  const names = new Set([...(SD && SD.shops_detail || []).map(x => x.name), ...(SD && SD.plan && SD.plan.shop_names || [])]);
  if (!names.size){ try{ const p = await j(`/api/sales/plan?month=${today.slice(0, 7)}`); (p.shop_names || []).forEach(n => names.add(n)); }catch(e){} }
  $("xlShop").innerHTML = '<option value="">Hamma do\'konlar</option>' + [...names].filter(Boolean).sort().map(n => `<option value="${esc(n)}">${esc(n)}</option>`).join("");
  $("xlShop").value = names.has(cur) ? cur : "";
  showErr("xlErr", ""); openModal("mXls");
};
$("xlsForm").onsubmit = async ev => {
  ev.preventDefault(); showErr("xlErr", "");
  const f = $("xlFrom").value, t = $("xlTo").value;
  if (!f || !t || t < f) return showErr("xlErr", "Sanalarni to'g'ri tanlang");
  if (t > today) return showErr("xlErr", "Kelajakdagi kunni tanlab bo'lmaydi");
  if ((new Date(t) - new Date(f)) / 864e5 >= 93) return showErr("xlErr", "Davr juda uzun — ko'pi bilan 93 kun (3 oy)");
  const shop = $("xlShop").value, btn = $("xlBtn"), old = btn.textContent;
  btn.disabled = true; btn.textContent = "Tayyorlanmoqda… (birinchi marta 1–2 daqiqa)";
  try{
    const r = await api(`/api/sales/export.xlsx?from=${f}&to=${t}${shop ? "&shop=" + encodeURIComponent(shop) : ""}`);
    if (!r.ok || !(r.headers.get("Content-Type") || "").includes("spreadsheet")){
      const d = await r.json().catch(() => ({})); throw new Error(d.error || ("Xato " + r.status));
    }
    const url = URL.createObjectURL(await r.blob()), a = document.createElement("a");
    a.href = url; a.download = `savdo_${f}_${t}${shop ? "_" + shop.replace(/[\\/:*?"<>|]+/g, "_") : ""}.xlsx`;
    document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 60000);
    closeModal($("mXls")); toast("Excel fayl yuklandi");
  }catch(e){ if (e.message !== "auth") showErr("xlErr", e.message === "Failed to fetch" ? "Server bilan aloqa uzildi — qayta urinib ko'ring" : e.message); }
  finally{ btn.disabled = false; btn.textContent = old; }
};
/* ---------- qarzlar: Excel eksport */
$("dXls").onclick = async () => {
  const btn = $("dXls"), old = btn.textContent;
  btn.disabled = true; btn.textContent = "Tayyorlanmoqda…";
  try{
    const r = await api("/api/sales/debts.xlsx");
    if (!r.ok || !(r.headers.get("Content-Type") || "").includes("spreadsheet")){
      const d = await r.json().catch(() => ({})); throw new Error(d.error || ("Xato " + r.status));
    }
    const url = URL.createObjectURL(await r.blob()), a = document.createElement("a");
    a.href = url; a.download = `qarzdorliklar_${today}.xlsx`;
    document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 60000);
    toast("Excel fayl yuklandi");
  }catch(e){ if (e.message !== "auth") toast(e.message === "Failed to fetch" ? "Server bilan aloqa uzildi — qayta urinib ko'ring" : e.message); }
  finally{ btn.disabled = false; btn.textContent = old; }
};
/* ---------- xodimlar olgan pul (BILLZ → Moliya → «Oylik Xodimlar»): Excel */
function stdPer(k){
  if (k === "all") return ["2020-01-01", today];
  return xlsPer(k);
}
function stMark(){
  const f = $("stFrom").value, t = $("stTo").value;
  $$("#stPer button").forEach(b => { const [a, e] = stdPer(b.dataset.x); b.classList.toggle("on", a === f && e === t); });
}
$$("#stPer button").forEach(b => b.onclick = () => { const [a, e] = stdPer(b.dataset.x); $("stFrom").value = a; $("stTo").value = e; stMark(); });
for (const id of ["stFrom", "stTo"]) $(id).onchange = () => { if ($("stTo").value && $("stTo").value < $("stFrom").value) $("stTo").value = $("stFrom").value; stMark(); };
$("dStaff").onclick = () => {
  $("stFrom").max = $("stTo").max = today;
  $("stFrom").value = $("sFrom").value || stdPer("month")[0]; $("stTo").value = $("sTo").value || today; stMark();
  showErr("stErr", ""); openModal("mStDebt");
};
$("stForm").onsubmit = async ev => {
  ev.preventDefault(); showErr("stErr", "");
  const f = $("stFrom").value, t = $("stTo").value;
  if (!f || !t || t < f) return showErr("stErr", "Sanalarni to'g'ri tanlang");
  const btn = $("stBtn"), old = btn.textContent;
  btn.disabled = true; btn.textContent = "Tayyorlanmoqda…";
  try{
    const r = await api(`/api/sales/staff-debts.xlsx?from=${f}&to=${t}`);
    if (!r.ok || !(r.headers.get("Content-Type") || "").includes("spreadsheet")){
      const d = await r.json().catch(() => ({})); throw new Error(d.error || ("Xato " + r.status));
    }
    const url = URL.createObjectURL(await r.blob()), a = document.createElement("a");
    a.href = url; a.download = `xodimlar_olgan_pul_${f}_${t}.xlsx`;
    document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 60000);
    closeModal($("mStDebt")); toast("Excel fayl yuklandi");
  }catch(e){ if (e.message !== "auth") showErr("stErr", e.message === "Failed to fetch" ? "Server bilan aloqa uzildi — qayta urinib ko'ring" : e.message); }
  finally{ btn.disabled = false; btn.textContent = old; }
};
/* ---------- Hodimlar oyligi: haqi, qarzi, oyligi, olgan puli — oy bo'yicha */
let HD = null, hdCard = "", hdCur = null;
async function showHd(){
  if (!isAdmin) return location.replace("/davomat");
  view = "hd"; qReset();
  for (const id of ["viewSettings", "viewSales", "viewExp", "viewTerm", "viewNotif"]) $(id).hidden = true;
  $("viewHd").hidden = false; $("searchChip").hidden = true;
  $("pageTitle").textContent = "Hodimlar oyligi"; bolim("hd");
  if (!$("hdMonth").value) $("hdMonth").value = (today || localToday()).slice(0, 7);
  loadHd();
}
async function loadHd(){
  $("hdInfo").textContent = "Yuklanmoqda…"; $("hdErr").hidden = true;
  try{
    HD = await j(`/api/hd?m=${encodeURIComponent($("hdMonth").value)}`);
    $("hdInfo").textContent = `Oylik ${HD.days} kunga · ishlagan kun — Face ID davomatidan · olgan pul — SalesDoc rasxodlaridan`;
    if (HD.exp_error){ $("hdErr").hidden = false; $("hdErr").textContent = "SalesDoc: " + HD.exp_error; }
    renderHd();
  }catch(e){ $("hdInfo").textContent = ""; if (e.message !== "auth"){ $("hdErr").hidden = false; $("hdErr").textContent = e.message; } }
}
const HD_CARDS = [
  ["haqi", "Hodimlar haqi", "teal", r => r.oylik, r => true, n => `${n} ta xodim · to'liq oylik`],
  ["qarz", "Hodimlar qarzi", "red", r => r.qarz, r => r.qarz > 0.005, n => `${n} ta hodim`],
  ["oylik", "Hodimlar oyligi", "green", r => r.calc, r => r.calc > 0.005, n => `${n} ta · ishlagan kunlari bo'yicha`],
  ["olgan", "Hodimlar olgan pul", "orange", r => r.avans, r => r.avans > 0.005, n => `${n} ta · shu oy`],
];
function renderHd(){
  if (!HD) return;
  const q = $("hdQ").value.trim().toLowerCase(), card = HD_CARDS.find(c => c[0] === hdCard);
  const rows = HD.rows.filter(r => (!q || r.fio.toLowerCase().includes(q) || (r.lavozim || "").toLowerCase().includes(q)) && (!card || card[4](r)));
  const per = MONTHS[+HD.month.slice(5, 7) - 1] + " " + HD.month.slice(0, 4);
  const cards = `<div class="stats dqstats">${HD_CARDS.map(([k, l, col, v, f, sub]) => { const lst = HD.rows.filter(f), s = lst.reduce((a, r) => a + v(r), 0);
    return `<div class="card stat${hdCard === k ? " cf-on" : ""}" data-hf="${k}" style="color:var(--${col});cursor:pointer" title="Bosing — jadvalni shu bo'yicha filtrlash">
      <div class="l">${l}${k === "olgan" || k === "oylik" ? ` · ${per}` : ""}</div><div class="vv"><div class="v sm${s > 0.005 ? "" : " z"}">${short(s)}<small>so'm</small></div></div>
      <div class="s2">${sub(lst.length)}${k === "oylik" ? ` · berish mumkin <b>${short(HD.total.berish)}</b>` : ""}</div></div>`; }).join("")}</div>`;
  const tr = r => `<tr data-hk="${esc(r.key)}" style="cursor:pointer" title="Bosing — tafsilot va o'zgartirish">
    <td><b>${esc(r.fio)}</b>${r.absent ? '<small class="muted">davomatda topilmadi</small>' : r.att_name && r.att_name !== r.fio ? `<small>davomatda: ${esc(r.att_name)}</small>` : ""}</td>
    <td>${esc(r.lavozim) || '<span class="muted">—</span>'}</td>
    <td class="num">${mny(r.oylik, "uzs")}</td>
    <td class="num">${r.days_worked} <span class="muted">/ ${HD.days}</span></td>
    <td class="num">${mny(r.calc, "uzs")}</td>
    <td class="num" style="color:var(--orange)">${r.avans > 0.005 ? mny(r.avans, "uzs") : '<span class="muted">—</span>'}</td>
    <td class="num" style="color:var(--red)">${r.qarz > 0.005 ? mny(r.qarz, "uzs") : '<span class="muted">—</span>'}</td>
    <td class="num strong" style="color:${r.berish > 0.005 ? "var(--green)" : "var(--muted)"}">${mny(r.berish, "uzs")}${r.qarz_qoladi > 0.005 ? `<small class="bad">qarz qoladi ${mny(r.qarz_qoladi, "uzs")}</small>` : ""}</td></tr>`;
  const um = HD.unmatched.length ? `<div class="card" style="padding:14px 18px;margin-top:14px"><div class="sec" style="margin-top:0">Xodimga bog'lanmagan ish haqi / avans xarajatlari (${HD.unmatched.length})</div>
    <div class="muted" style="font-size:12.5px;margin-bottom:8px">SalesDoc «Расходы»da xodim ismi izohda yozilmagan yoki ro'yxatdagi F.I bilan mos kelmagan.</div>
    ${HD.unmatched.slice(0, 50).map(e => `<div style="font-size:13px;padding:3px 0">${ddmm(e.date)} · <b>${mny(e.amount, "uzs")}</b> · ${esc(e.article)} ${e.comment ? "· " + esc(e.comment) : ""}</div>`).join("")}</div>` : "";
  $("hdBody").innerHTML = cards + `<div class="card tablecard"><div class="tablewrap"><table><thead><tr>
    <th>Xodim</th><th>Lavozim</th><th>Oylik (haqi)</th><th>Ishlagan kun</th><th>Hisoblangan oylik</th><th>Olgan pul</th><th>Qarz</th><th>Berish mumkin</th></tr></thead><tbody>
    ${rows.map(tr).join("") || `<tr class="empty"><td colspan="8">${HD.rows.length ? "Topilmadi" : "Hali xodim yo'q — «Excel'dan yuklash» yoki «+ Xodim» bilan qo'shing"}</td></tr>`}
    </tbody></table></div></div>` + um;
  $("hdBody").querySelectorAll("[data-hf]").forEach(el => el.onclick = () => { hdCard = hdCard === el.dataset.hf || el.dataset.hf === "haqi" ? "" : el.dataset.hf; renderHd(); });
  $("hdBody").querySelectorAll("[data-hk]").forEach(el => el.onclick = () => openHd(HD.rows.find(r => r.key === el.dataset.hk)));
}
function openHd(r){
  hdCur = r || null; showErr("hdFErr", "");
  $("hdTitle").textContent = r ? r.fio : "Yangi xodim";
  $("hdSub").textContent = r ? [r.lavozim, r.tel].filter(Boolean).join(" · ") : "";
  $("hdFioF").hidden = !!r; $("hdDel").hidden = !r;
  $("hdFio").value = ""; $("hdOylik").value = r ? r.oylik : ""; $("hdQarz").value = r ? r.qarz : ""; $("hdLav").value = r ? r.lavozim : "";
  $("hdCalc").innerHTML = r ? `<div class="banner" style="display:block;line-height:1.7">
      Oylik ${mny(r.oylik, "uzs")} ÷ ${HD.days} kun × <b>${r.days_worked}</b> ishlagan kun = <b>${mny(r.calc, "uzs")}</b><br>
      − olgan pul ${mny(r.avans, "uzs")} − qarz ${mny(r.qarz, "uzs")}<br>
      <b style="font-size:16px">Berish mumkin: ${mny(r.berish, "uzs")}</b>${r.qarz_qoladi > 0.005 ? `<br><span class="bad">Qarzdan ${mny(r.qarz_qoladi, "uzs")} keyingi oyga qoladi</span>` : ""}</div>` : "";
  $("hdAv").innerHTML = r && r.avans_list.length ? `<div class="sec">Shu oy olgan puli (SalesDoc)</div>` + r.avans_list.map(e =>
    `<div style="font-size:13px;padding:3px 0">${ddmm(e.date)} · <b>${mny(e.amount, "uzs")}</b> · ${esc(e.article)}${e.comment ? " · " + esc(e.comment) : ""}</div>`).join("") : "";
  openModal("mHd");
}
$("hdForm").onsubmit = async ev => {
  ev.preventDefault(); showErr("hdFErr", "");
  try{
    await post("/api/hd/save", {key: hdCur ? hdCur.key : "", fio: $("hdFio").value, oylik: $("hdOylik").value, qarz: $("hdQarz").value, lavozim: $("hdLav").value});
    closeModal($("mHd")); toast("Saqlandi"); loadHd();
  }catch(e){ if (e.message !== "auth") showErr("hdFErr", e.message); }
};
$("hdDel").onclick = async () => {
  if (!hdCur || !confirm(`${hdCur.fio} ro'yxatdan o'chirilsinmi?`)) return;
  try{ await post("/api/hd/save", {key: hdCur.key, delete: true}); closeModal($("mHd")); loadHd(); }catch(e){ showErr("hdFErr", e.message); }
};
$("hdAdd").onclick = () => openHd(null);
$("hdReload").onclick = loadHd;
$("hdMonth").onchange = loadHd;
$("hdQ").oninput = renderHd;
$("hdImp").onclick = () => { $("hdFile").value = ""; $("hdFile").click(); };
$("hdFile").onchange = async () => {
  const f = $("hdFile").files[0]; if (!f) return;
  try{
    const b64 = await new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(String(r.result).split(",")[1] || ""); r.onerror = () => no(new Error("Fayl o'qilmadi")); r.readAsDataURL(f); });
    const d = await post("/api/hd/import", {file: b64}), c = d.changes;
    toast(`Yuklandi: ${d.rows} xodim · yangi ${c.new}, oyligi o'zgargan ${c.oylik}, qarzi o'zgargan ${c.qarz}${c.kept ? `, qo'lda kiritilgani saqlangan ${c.kept}` : ""}`);
    loadHd();
  }catch(e){ if (e.message !== "auth"){ $("hdErr").hidden = false; $("hdErr").textContent = e.message; } }
};
async function salesExtras(ok, f, t, shop){
  const sq = shop ? "&shop=" + encodeURIComponent(shop) : "";
  const [c, p] = await Promise.all([j(`/api/sales/compare?from=${f}&to=${t}${sq}`).catch(() => null),
    j(`/api/sales/plan?month=${t.slice(0, 7)}${sq}`).catch(() => null)]);
  if (!ok()) return;
  SD.cmp = c && c.prev ? c : null; SD.plan = p && p.month ? p : null;
  renderSales();
}
function renderSalesMain(d, box){
  const avg = d.checks ? d.total / d.checks : 0;
  const C = d.cmp, pv = C && C.prev, cl = C ? C.label : "";
  const max = Math.max(1, ...d.series.map(p => p.v));
  const step = Math.ceil(d.series.length / 12);
  const bars = d.series.map((p, i) => { const lbl = d.one_day ? p.t.slice(11, 13) : p.t.slice(8, 10) + "." + p.t.slice(5, 7);
    return `<div class="b" title="${esc(d.one_day ? p.t.slice(11,16) : p.t.slice(0,10))} — ${sum(p.v)} so'm"><i style="height:${p.v / max * 100}%"></i><small>${i % step ? "" : lbl}</small></div>`; }).join("");
  const range = d.one_day ? uzDate(d.from) : `${d.from.slice(8,10)}.${d.from.slice(5,7)} — ${d.to.slice(8,10)}.${d.to.slice(5,7)}.${d.to.slice(0,4)}`;
  const att = s => {
    if (!s.staff_id) return `<td colspan="${d.one_day ? 3 : 2}" class="muted">—</td>`;
    const a = s.att;
    if (!a) return `<td colspan="${d.one_day ? 3 : 2}"><span class="pill p-abs">✕ Kelmagan</span></td>`;
    return d.one_day
      ? `<td class="num strong">${hm(a.first_in)}${a.late > 0 ? `<small style="color:var(--orange)">${lateTxt(a.late)} kech</small>` : `<small>${esc(a.first_term || "")}</small>`}</td><td class="num">${a.inside ? '<span class="pill p-in">● Ishda</span>' : (hm(a.last_out) || "—")}</td><td class="num">${hmm(a.worked)}</td>`
      : `<td class="num">${a.days} kun${a.late_days ? `<small style="color:var(--orange)">${a.late_days} kun kech</small>` : ""}</td><td class="num">${hmm(a.worked)}</td>`;
  };
  const staffOpts = s => `<option value="">— bog'lanmagan —</option>` + d.staff.map(x => `<option value="${x.id}" ${x.id === s.staff_id ? "selected" : ""}>${esc(x.name)}</option>`).join("");
  const sellers = d.sellers.filter(s => qm(s.name, s.staff_name));
  box.innerHTML = `
    <div class="stats">
      <div class="card stat" style="color:var(--teal)"><div class="l">Savdo · ${esc(range)}</div><div class="v sm">${short(d.total)}<small>so'm</small></div>${dlt(d.total, pv && pv.total, cl)}${d.one_day && C ? wkLine(d.total, C.week) : ""}<div class="bar"><b style="width:100%"></b></div></div>
      <div class="card stat" style="color:var(--green)"><div class="l">Cheklar soni</div><div class="v sm">${sum(d.checks)}</div>${dlt(d.checks, pv && pv.checks, cl)}<div class="bar"><b style="width:100%"></b></div></div>
      <div class="card stat" style="color:var(--lime)"><div class="l">O'rtacha chek</div><div class="v sm">${short(avg)}<small>so'm</small></div>${dlt(d.checks ? avg : null, pv && pv.checks ? pv.total / pv.checks : null, cl)}<div class="bar"><b style="width:100%"></b></div></div>
      <div class="card stat" style="color:var(--orange)"><div class="l">Qaytarish / almashtirish</div><div class="v sm">${sum(d.refunds)} <small>/ ${sum(d.exchanges)}</small></div>${dlt(d.refunds, pv && Math.round(pv.refunds), cl, true)}<div class="bar"><b style="width:${d.checks ? Math.min(100, d.refunds / d.checks * 100 * 10) : 0}%"></b></div></div>
    </div>
    ${planCard(d.plan, d.shop)}
    <div class="sg2">
      <div class="card pad"><div class="ct">${d.one_day ? "Soatlar bo'yicha savdo" : "Kunlar bo'yicha savdo"}<b>${sum(d.total)} so'm</b></div><div class="chart">${bars}</div></div>
      <div class="col">
        ${d.shop ? "" : `<div class="card pad"><div class="ct">Do'konlar</div>${hlist(d.shops, d.total)}</div>`}
        <div class="card pad"><div class="ct">To'lov turlari</div>${hlist(d.payments, d.total)}</div>
      </div>
    </div>
    <div class="secttl">Sotuvchilar — savdo va davomat</div>
    <div class="card tablecard"><div class="tablewrap"><table><thead><tr><th>Sotuvchi (BILLZ)</th><th>Savdo</th><th>Ulushi</th><th>Xodim (davomat)</th>
      ${d.one_day ? "<th>Keldi</th><th>Ketdi</th><th>Ishladi</th>" : "<th>Ish kunlari</th><th>Ishlagan soat</th>"}</tr></thead><tbody>
      ${sellers.map(s => `<tr><td><div class="who"><div class="av">${av("b" + s.name, s.name, "data:,")}</div><b>${esc(s.name)}</b></div></td>
        <td class="num strong">${sum(s.total)}<small>so'm</small></td>
        <td><div class="share"><div class="tr"><i style="width:${s.share * 100}%"></i></div><small class="muted">${Math.round(s.share * 100)}%</small></div></td>
        <td><select class="sel" data-seller="${esc(s.name)}" style="min-width:190px">${staffOpts(s)}</select>${s.auto ? '<small>ism bo\'yicha topildi</small>' : ""}</td>
        ${att(s)}</tr>`).join("") || `<tr class="empty"><td colspan="${d.one_day ? 7 : 6}">Bu davrda savdo yo'q</td></tr>`}
    </tbody></table></div></div>
    <div class="secttl">Eng ko'p sotilgan mahsulotlar</div>
    <div class="card tablecard"><div class="tablewrap"><table><thead><tr><th>#</th><th>Mahsulot</th><th>Soni</th><th>Sof savdo</th></tr></thead><tbody>
      ${d.products.filter(p => qm(p.name)).map((p, i) => `<tr><td class="num muted">${i + 1}</td><td>${esc(p.name)}</td><td class="num">${p.qty != null ? qty(p.qty) : "—"}</td><td class="num strong">${sum(p.total)} so'm</td></tr>`).join("") || '<tr class="empty"><td colspan="4">Ma\'lumot yo\'q</td></tr>'}
    </tbody></table></div></div>`;
  box.querySelectorAll("select[data-seller]").forEach(s => s.onchange = async () => {
    await post("/api/billz/link", {name: s.dataset.seller, staff_id: s.value || null}); loadSales();
  });
  if (d.plan) bindPlan(box, d.plan);
}
/* --- do'konlar: har birining savdosi to'lov turlari bo'yicha, ichiga kirsa — savdo va rasxod */
let shopSel = null;
const PAYS = ["Naqd", "Uzcard", "Click", "Humo", "Qarz"];
const payColor = n => { const i = PAYS.indexOf(n); return i >= 0 ? `var(--mix${i + 1})` : "var(--mix0)"; };
const payList = ps => { const m = new Map((ps || []).map(p => [p.name, p.total]));
  return PAYS.map(n => ({name: n, total: m.get(n) || 0})).concat((ps || []).filter(p => !PAYS.includes(p.name))); };
function payMix(ps, total){
  const parts = payList(ps).filter(p => p.total > 0), pct = v => total ? v / total * 100 : 0;
  return `<div class="mixbar" style="height:30px;margin:2px 0 12px">${parts.map(p => `<div class="mixseg" style="flex:${Math.max(p.total, total * .006)} 1 0;background:${payColor(p.name)};cursor:default" title="${esc(p.name)} — ${sum(p.total)} so'm (${pct(p.total).toFixed(1)}%)">${pct(p.total) >= 9 ? `<span>${Math.round(pct(p.total))}%</span>` : ""}</div>`).join("") || '<div class="mixseg" style="flex:1;background:var(--mix0)"></div>'}</div>
    <ul class="mixleg">${payList(ps).map(p => `<li><i style="background:${payColor(p.name)}"></i><span>${esc(p.name)}</span><b>${short(p.total)}</b><small>${pct(p.total).toFixed(1)}%</small></li>`).join("")}</ul>`;
}
let shopSeq = 0;
async function loadShops(fresh){
  $("perBox").style.display = "contents"; $("sXls").hidden = false; $("dXls").hidden = true;
  $("bxFilt").style.display = shopSel ? "contents" : "none";
  const seq = ++shopSeq, f = $("sFrom").value, t = $("sTo").value;
  $("sUpd").textContent = "Yuklanmoqda…";
  try{
    const [d, e] = await Promise.all([j(`/api/sales?from=${f}&to=${t}${shopSel ? "&shop=" + encodeURIComponent(shopSel) : ""}`),
      j(`/api/sales/expenses?from=${f}&to=${t}${fresh ? "&fresh=1" : ""}`).catch(() => null)]);
    if (seq !== shopSeq || sv !== "shops") return;
    SD = {kind: "shops", ...d, exp: e};
    $("bzNot").hidden = d.connected !== false;
    $("sErr").hidden = !d.error; $("sErr").textContent = d.error || "";
    $("sUpd").textContent = d.fetched ? `BILLZ: ${hm(d.fetched)}` : "";
    renderSales();
    if (d.connected !== false && !d.error)
      salesExtras(() => seq === shopSeq && sv === "shops" && SD && SD.kind === "shops", f, t, shopSel);
  }catch(err){ if (seq === shopSeq) $("sUpd").textContent = ""; }
}
const expOk = e => e && !e.need_panel && e.connected !== false && Array.isArray(e.rows);
const expOf = (e, shop) => expOk(e) ? e.rows.filter(r => r.shop === shop && curOf(r.currency).k !== "usd").reduce((a, r) => a + r.amount, 0) : null;
function renderShops(d, box){
  const list = (d.shops_detail || []).filter(x => qm(x.name));
  const range = d.one_day ? uzDate(d.from) : `${d.from.slice(8,10)}.${d.from.slice(5,7)} — ${ddmm(d.to)}`;
  const hasExp = expOk(d.exp), max = Math.max(1, ...list.map(x => x.total));
  const val = (x, n) => (payList(x.payments).find(p => p.name === n) || {}).total || 0;
  box.innerHTML = `
    ${d.exp && d.exp.need_panel ? `<div class="banner warn" style="margin-bottom:12px"><span>Do'konlar rasxodini ham ko'rish uchun <a id="shGo">Sozlamalar → BILLZ</a> da panel logini kiriting.</span></div>` : ""}
    <div class="shopgrid">${list.map(x => { const ex = expOf(d.exp, x.name);
      return `<div class="card pad shopcard" data-shop="${esc(x.name)}" tabindex="0" role="button" title="${esc(x.name)} — batafsil">
        <div class="shead"><b>${esc(x.name)}</b><span class="muted">${esc(range)}</span></div>
        <div class="sbig">${sum(x.total)}<small> so'm</small></div>
        ${d.cmp ? dlt(x.total, (d.cmp.prev.shops || {})[x.name] || 0, d.cmp.label) : ""}
        ${shopPlan(d.plan, x.name)}
        <div class="muted" style="font-size:12.5px;margin:2px 0 12px">${sum(x.checks)} chek · o'rtacha ${short(x.checks ? x.total / x.checks : 0)} so'm${x.refunds ? ` · ${x.refunds} qaytarish` : ""}</div>
        <div class="tr" style="margin-bottom:14px"><i style="width:${x.total / max * 100}%"></i></div>
        ${payMix(x.payments, x.total)}
        ${ex != null ? `<div class="snet"><span>Rasxod <b style="color:var(--orange)">${short(ex)}</b></span><span>Savdo − rasxod <b>${short(x.total - ex)}</b></span></div>` : ""}
        <div class="smore">Batafsil →</div></div>`; }).join("") || '<div class="card pad muted">Bu davrda savdo yo\'q</div>'}</div>
    ${list.length ? `<div class="secttl">Solishtirish — to'lov turlari bo'yicha</div>
    <div class="card tablecard"><div class="tablewrap"><table><thead><tr><th>Do'kon</th>${PAYS.map(n => `<th>${n}</th>`).join("")}<th>Jami savdo</th>${hasExp ? "<th>Rasxod</th><th>Savdo − rasxod</th>" : ""}</tr></thead><tbody>
      ${list.map(x => { const ex = expOf(d.exp, x.name); return `<tr data-shop="${esc(x.name)}" style="cursor:pointer"><td><b>${esc(x.name)}</b></td>${PAYS.map(n => `<td class="num">${sum(val(x, n))}</td>`).join("")}<td class="num strong">${sum(x.total)}</td>${hasExp ? `<td class="num" style="color:var(--orange)">${sum(ex)}</td><td class="num strong">${sum(x.total - ex)}</td>` : ""}</tr>`; }).join("")}
      <tr><td><b>Jami</b></td>${PAYS.map(n => `<td class="num strong">${sum(list.reduce((a, x) => a + val(x, n), 0))}</td>`).join("")}<td class="num strong">${sum(list.reduce((a, x) => a + x.total, 0))}</td>${hasExp ? `<td class="num strong" style="color:var(--orange)">${sum(list.reduce((a, x) => a + expOf(d.exp, x.name), 0))}</td><td class="num strong">${sum(list.reduce((a, x) => a + x.total - expOf(d.exp, x.name), 0))}</td>` : ""}</tr>
    </tbody></table></div></div>` : ""}`;
  box.querySelectorAll("[data-shop]").forEach(el => { const go = () => { shopSel = el.dataset.shop; qReset(); $("bxFund").value = ""; $("bxArt").value = ""; loadShops(); window.scrollTo(0, 0); };
    el.onclick = go; el.onkeydown = ev => { if (ev.key === "Enter") go(); }; });
  const g = $("shGo"); if (g) g.onclick = () => showSettings("billz");
}
const SXO = {fund: "bxFund", art: "bxArt", re: () => renderSales(), F: "Kategoriya", Fs: "Kategoriyalar", fs: "kategoriyalar", f1: "kategoriya", A: "Turi", as: "turlar"};
function renderShop(d, box){
  const x = (d.shops_detail || []).find(s => s.name === shopSel) || {name: shopSel, total: 0, checks: 0, payments: []};
  const ex = expOf(d.exp, shopSel);
  box.innerHTML = `
    <div class="shopbar"><button class="link" id="shBack">← Hamma do'konlar</button><h2>${esc(shopSel)}</h2></div>
    <div class="sg2 top">
      <div class="card pad"><div class="ct">To'lov turlari<b>${sum(x.total)} so'm</b></div>${payMix(x.payments, x.total)}</div>
      <div class="card pad"><div class="ct">Savdo va rasxod</div>
        ${ex != null ? `<ul class="hl"><li><span>Savdo</span><b>${short(x.total)}</b><div class="tr"><i style="width:100%"></i></div></li>
          <li><span>Rasxod</span><b style="color:var(--orange)">${short(ex)}</b><div class="tr"><i style="width:${x.total ? Math.min(100, ex / x.total * 100) : 0}%;background:var(--orange)"></i></div></li></ul>
          <div class="snet" style="margin-top:12px"><span>Savdo − rasxod</span><b>${sum(x.total - ex)} so'm</b></div>`
        : `<div class="muted" style="font-size:13px">${d.exp && d.exp.need_panel ? `Rasxodlarni ko'rish uchun <a class="link" id="shGo2">Sozlamalar → BILLZ</a> da panel logini kiriting.` : (d.exp && d.exp.error ? esc(d.exp.error) : "Rasxod ma'lumoti yo'q")}</div>`}</div>
    </div>
    <div id="shSales"></div>
    ${expOk(d.exp) ? `<div class="secttl" style="font-size:18px;margin-top:26px">Rasxodlar — ${esc(shopSel)}</div><div id="shExp"></div>` : ""}`;
  renderSalesMain(d, $("shSales"));
  if (expOk(d.exp)) renderExp({...d.exp, rows: d.exp.rows.filter(r => r.shop === shopSel)}, $("shExp"), SXO);
  $("shBack").onclick = () => { shopSel = null; qReset(); loadShops(); };
  const g = $("shGo2"); if (g) g.onclick = () => showSettings("billz");
}
function renderStock(d, box){
  const units = d.units.map(u => `${qty(u.measurement_value)} ${esc(u.measurement_unit)}`).join(" · ");
  const low = d.low.filter(p => qm(p.name, p.sku));
  box.innerHTML = `
    <div class="stats">
      <div class="card stat" style="color:var(--teal)"><div class="l">Mahsulot turlari</div><div class="v sm">${sum(d.products)}</div><div class="bar"><b style="width:100%"></b></div></div>
      <div class="card stat" style="color:var(--green)"><div class="l">Jami qoldiq</div><div class="v sm">${qty(d.qty)}</div><div class="sub" style="margin-top:6px">${units}</div></div>
      <div class="card stat" style="color:var(--lime)"><div class="l">Qoldiq tannarxi</div><div class="v sm">${short(d.supply)}<small>so'm</small></div><div class="bar"><b style="width:${d.retail ? d.supply / d.retail * 100 : 0}%"></b></div></div>
      <div class="card stat" style="color:var(--teal)"><div class="l">Qoldiq sotuv narxida</div><div class="v sm">${short(d.retail)}<small>so'm</small></div><div class="sub" style="margin-top:6px">ustama: ${short(d.retail - d.supply)} so'm</div></div>
    </div>
    <div class="stats" style="grid-template-columns:repeat(3,1fr)">
      <div class="card stat" style="color:var(--orange)"><div class="l">Sotilyapti, lekin kam qolgan (≤3)</div><div class="v sm">${sum(d.small_left)}</div><div class="bar"><b style="width:${d.products ? Math.max(1, d.small_left / d.products * 100) : 0}%"></b></div></div>
      <div class="card stat" style="color:var(--red)"><div class="l">Nol qoldiq (tugagan)</div><div class="v sm">${sum(d.zero_left)}</div><div class="bar"><b style="width:${d.products ? d.zero_left / d.products * 100 : 0}%"></b></div></div>
      <div class="card stat" style="color:var(--red)"><div class="l">Minus qoldiqli mahsulotlar</div><div class="v sm">${sum(d.negative)}</div><div class="bar"><b style="width:${d.products ? d.negative / d.products * 100 : 0}%"></b></div></div>
    </div>
    <div class="secttl">Oxirgi 7 kunda sotilgan, lekin kam qolgan mahsulotlar</div>
    <div class="card tablecard"><div class="tablewrap"><table><thead><tr><th>Mahsulot</th><th>Artikul</th><th>Qoldiq</th><th>7 kunda sotildi</th><th>Do'konlar bo'yicha qoldiq</th></tr></thead><tbody>
      ${low.map(p => `<tr><td>${esc(p.name)}</td><td class="num muted">${esc(p.sku)}</td><td class="num strong" style="color:${p.qty <= 0 ? "var(--red)" : "var(--orange)"}">${qty(p.qty)} ${esc(p.unit)}</td>
        <td class="num">${qty(p.sold7)} ${esc(p.unit)}</td>
        <td><div class="chips">${p.shops.filter(s => s.name).map(s => `<span class="pill p-term">${esc(s.name)}: ${qty(s.qty)}</span>`).join("") || '<span class="muted">—</span>'}</div></td></tr>`).join("")
        || `<tr class="empty"><td colspan="5">${d.small_left ? "Qidiruvga mos mahsulot yo'q" : "Kam qolgan mahsulot yo'q ✓"}</td></tr>`}
    </tbody></table></div></div>
    <div id="stPlus">${d.plus ? "" : `<div class="secttl">Sotilmay yotgan tovarlar · ko'chirish takliflari</div><div class="card pad muted" style="font-size:13px">${d.plusErr ? esc(d.plusErr) : "Oxirgi 90 kunlik savdo yuklanmoqda… (birinchi marta 1–2 daqiqa)"}</div>`}</div>`;
  if (d.plus) renderStockPlus(d.plus, $("stPlus"));
}
/* --- ombor: sotilmay yotgan tovarlar va do'konlar orasida ko'chirish */
let stBucket = "30";
async function stockExtras(ok){
  let p = null, err = "";
  try{ p = await j("/api/sales/stockplus"); if (p.error){ err = p.error; p = null; } }catch(e){ err = "Yuklab bo'lmadi"; }
  if (!ok()) return;
  SD.plus = p; SD.plusErr = err; renderSales();
}
const daysAgo = n => n >= 90 ? "90+ kun" : `${n} kun`;
function renderStockPlus(P, box){
  const B = P.buckets, lim = 200;
  const dead = P.dead.filter(r => r.idle >= +stBucket && qm(r.name, r.sku, r.shop, r.supplier));
  const card = (k, lbl, col) => `<div class="card stat pick${stBucket === k ? " on" : ""}" data-b="${k}" style="color:var(${col})" tabindex="0" role="button">
      <div class="l">${lbl}</div><div class="v sm">${short(B[k].value)}<small>so'm</small></div>
      <div class="sub" style="margin-top:6px"><b>${sum(B[k].count)}</b> ta tovar · ${qty(B[k].qty)} dona · sotuv narxida ${short(B[k].retail)}</div></div>`;
  const lastTxt = r => r.last ? `${ddmm(r.last)}<small>${daysAgo(r.idle)} oldin</small>` : `<span class="muted">sotilmagan</span><small>${r.new ? `qo'shilganiga ${r.idle} kun` : "90 kundan beri"}</small>`;
  const moves = P.moves.filter(m => qm(m.name, m.sku, m.from, m.to));
  const rate = v => v >= 1 ? `kuniga ~${qty(Math.round(v * 10) / 10)}` : `oyiga ~${qty(Math.round(v * 30))}`;
  box.innerHTML = `${skladHtml(P.sklad, lim)}
    <div class="secttl">Sotilmay yotgan tovarlar</div>
    <p class="anote">Do'konda qoldig'i bor, lekin shuncha kundan beri bitta ham sotilmagan tovarlar. Ularga qancha pul bog'lanib qolgani tannarxda ko'rsatilgan. Hisob oxirgi 90 kunlik savdo bo'yicha.</p>
    <div class="stats" style="grid-template-columns:repeat(3,1fr)">
      ${card("30", "30+ kun sotilmagan", "--orange")}${card("60", "60+ kun sotilmagan", "--red")}${card("90", "90+ kun sotilmagan", "--red")}
    </div>
    <div class="chips" style="margin:0 2px 12px">${P.shop_dead.map(s => `<span class="pill p-term">${esc(s.name)}: ${sum(s.count)} ta · ${short(s.value)}</span>`).join("")}</div>
    <div class="card tablecard"><div class="tablewrap"><table><thead><tr><th>Tovar</th><th>Do'kon</th><th>Qoldiq</th><th>Tannarxda</th><th>Oxirgi sotuv</th><th>Yetkazib beruvchi</th></tr></thead><tbody>
      ${dead.slice(0, lim).map(r => `<tr><td>${esc(r.name)}<small class="muted">${esc(r.sku)}</small></td><td>${tpill(r.shop)}</td>
        <td class="num">${qty(r.qty)} ${esc(r.unit)}</td><td class="num strong">${sum(r.value)}<small>so'm</small></td>
        <td class="num">${lastTxt(r)}</td><td class="muted">${esc(r.supplier)}</td></tr>`).join("")
        || `<tr class="empty"><td colspan="6">${P.dead.length ? "Qidiruvga mos tovar yo'q" : "Sotilmay yotgan tovar yo'q ✓"}</td></tr>`}
    </tbody></table></div>${dead.length > lim ? `<div class="moreline">Eng qimmat ${lim} tasi ko'rsatildi, jami ${sum(dead.length)} ta. Qidiruv orqali do'kon yoki yetkazib beruvchi bo'yicha toraytiring.</div>` : ""}</div>

    <div class="secttl">Do'konlar orasida ko'chirish taklifi</div>
    <p class="anote">Bir do'konda tovar 3 kunga ham yetmaydi (yoki tugagan)${P.sklad && !P.sklad.error ? ", skladda (SalesDoc) esa bor yoki" : ","} boshqa do'konda bir oylik savdosidan ortiq turibdi. Avval skladdan, keyin boshqa do'kondan olinadi. Ko'chirish soni 2 haftalik ehtiyojga qarab hisoblangan. Jami <b>${sum(P.moves_total)}</b> ta taklif.</p>
    <div class="card tablecard"><div class="tablewrap"><table><thead><tr><th>Tovar</th><th>Qayerdan</th><th>Qayerga</th><th>Ko'chirish</th><th>Tannarxda</th></tr></thead><tbody>
      ${moves.slice(0, lim).map(m => `<tr><td>${esc(m.name)}<small class="muted">${esc(m.sku)}</small></td>
        <td>${m.sklad ? `<span class="pill p-in">${esc(m.from)}</span>` : tpill(m.from)}<small>${qty(m.from_qty)} ${esc(m.unit)} ${m.sklad ? "sotishga bor" : "bor · " + rate(m.from_rate)}</small></td>
        <td>${tpill(m.to)}<small style="color:${m.to_qty <= 0 ? "var(--red)" : "var(--orange)"}">${m.to_qty <= 0 ? "tugagan" : qty(m.to_qty) + " " + esc(m.unit) + " qoldi"} · ${rate(m.to_rate)}</small></td>
        <td class="num strong">${qty(m.qty)} ${esc(m.unit)}</td><td class="num">${sum(m.value)}<small>so'm</small></td></tr>`).join("")
        || `<tr class="empty"><td colspan="5">${P.moves.length ? "Qidiruvga mos tovar yo'q" : "Hozircha ko'chirish kerak emas ✓"}</td></tr>`}
    </tbody></table></div>${moves.length > lim ? `<div class="moreline">Eng shoshilinch ${lim} tasi ko'rsatildi, jami ${sum(moves.length)} ta.</div>` : ""}</div>`;
  box.querySelectorAll("[data-b]").forEach(el => { const go = () => { stBucket = el.dataset.b; renderSales(); };
    el.onclick = go; el.onkeydown = ev => { if (ev.key === "Enter") go(); }; });
}
/* --- sklad (SalesDoc ombori) qoldig'i BILLZ tovarlari yonida */
function skladHtml(S, lim){
  if (!S) return `<div class="secttl">Sklad (SalesDoc) qoldig'i</div><p class="anote">SalesDoc ulansa, ombordagi qoldiq har bir BILLZ tovari yonida shu yerda chiqadi — <a class="link" onclick="showSettings('salesdoc')">Sozlamalar → SalesDoc</a>.</p>`;
  if (S.error) return `<div class="secttl">Sklad (SalesDoc) qoldig'i</div><div class="banner warn" style="margin-bottom:12px"><span>${esc(S.error)}</span></div>`;
  const rows = S.rows.filter(r => qm(r.name, r.sku, r.sd_name, ...r.shops.map(x => x[0])));
  const un = S.unmatched.filter(r => qm(r.name));
  const dd = v => v == null ? '<span class="muted">sotilmaydi</span>' : `<span class="${v < 3 ? "dd-r" : v < 7 ? "dd-o" : ""}">${v >= 365 ? "1 yil+" : qty(Math.round(v)) + " kun"}</span>`;
  const how = S.how || {};
  return `
    <div class="secttl">Sklad (SalesDoc) qoldig'i</div>
    <p class="anote">SalesDoc omboridagi qoldiq BILLZ tovarlariga ${S.barcodes ? "avval <b>shtrix-kod</b>, keyin <b>nomi</b>" : "<b>nomi</b>"} bo'yicha bog'langan. «Necha kunga yetadi» — do'konlarning oxirgi 30 kunlik savdosiga qarab.</p>
    <div class="stats" style="grid-template-columns:repeat(3,1fr)">
      <div class="card stat" style="color:var(--teal)"><div class="l">Skladda (bog'langan tovarlar)</div><div class="v sm">${qty(S.qty)}<small>dona</small></div><div class="sub" style="margin-top:6px">tannarxda ~${short(S.value)} so'm · ${sum(S.rows_total)} ta tovar</div></div>
      <div class="card stat" style="color:var(--green)"><div class="l">BILLZ bilan bog'landi</div><div class="v sm">${sum(S.matched)}<small>/ ${sum(S.items)}</small></div><div class="sub" style="margin-top:6px">shtrix-kod: <b>${sum(how["shtrix-kod"] || 0)}</b> · nomi: <b>${sum(how["nomi"] || 0)}</b></div></div>
      <div class="card stat" style="color:var(--orange)"><div class="l">BILLZ'da topilmadi</div><div class="v sm">${sum(S.unmatched_total)}<small>tovar</small></div><div class="sub" style="margin-top:6px">${qty(S.unmatched_qty)} dona — nomi yoki shtrix-kodi farq qiladi</div></div>
    </div>
    <div class="card tablecard"><div class="tablewrap"><table><thead><tr><th>Tovar</th><th>Skladda</th><th>Do'konlarda (BILLZ)</th><th>Kuniga sotuv</th><th>Do'konlardagi yetadi</th><th>Sklad bilan yetadi</th></tr></thead><tbody>
      ${rows.slice(0, lim).map(r => `<tr><td>${esc(r.name)}<small class="muted">${esc(r.sku)}${r.by === "nomi" && r.sd_name && r.sd_name !== r.name ? " · SalesDoc: " + esc(r.sd_name) : ""}</small></td>
        <td class="num strong">${qty(r.avail)} ${esc(r.unit)}<small>${r.reserved ? `jami ${qty(r.qty)} · ${qty(r.reserved)} band` : "sotishga bor"}</small></td>
        <td><div class="chips">${r.shops.map(([n, q]) => `<span class="pill p-term">${esc(n)}: ${qty(q)}</span>`).join("") || '<span class="dd-r" style="font-size:12.5px">hamma do\'konda tugagan</span>'}</div></td>
        <td class="num">${!r.rate ? "—" : r.rate < 0.1 ? "&lt;0,1" : qty(Math.round(r.rate * 10) / 10)}</td><td class="num">${dd(r.shop_days)}</td><td class="num">${dd(r.all_days)}</td></tr>`).join("")
        || `<tr class="empty"><td colspan="6">${S.rows.length ? "Qidiruvga mos tovar yo'q" : "Bog'langan tovar yo'q"}</td></tr>`}
    </tbody></table></div>${rows.length > lim ? `<div class="moreline">Do'konlarda eng tez tugaydigan ${lim} tasi ko'rsatildi, jami ${sum(rows.length)} ta. Qidiruv bilan toraytiring.</div>` : ""}</div>
    ${S.unmatched_total ? `<details class="unm"><summary>BILLZ'da topilmagan sklad tovarlari — ${sum(S.unmatched_total)} ta (eng ko'p qoldiqlilari)</summary>
      <div class="card tablecard"><div class="tablewrap"><table><thead><tr><th>Tovar (SalesDoc)</th><th>Shtrix-kod</th><th>Skladda</th><th>Sotishga bor</th></tr></thead><tbody>
        ${un.slice(0, lim).map(r => `<tr><td>${esc(r.name)}</td><td class="num muted">${esc(r.barcode || "—")}</td><td class="num">${qty(r.qty)}</td><td class="num">${qty(r.avail)}</td></tr>`).join("") || '<tr class="empty"><td colspan="4">Qidiruvga mos tovar yo\'q</td></tr>'}
      </tbody></table></div></div></details>` : ""}`;
}
/* --- tovarlar: ABC, qaytarishlar, yetkazib beruvchilar, birga sotiladigan tovarlar */
let prodShop = "", prodCls = "A";
const pc1 = v => v == null ? "—" : (v * 100 < 10 ? (v * 100).toFixed(1) : Math.round(v * 100)) + "%";
function renderProd(d, box){
  const A = d.abc, lim = 200, rng = `${ddmm(d.from)} — ${ddmm(d.to)}`;
  const rows = d.rows.filter(r => r.cls === prodCls && qm(r.name, r.sku, r.supplier));
  const card = (k, lbl, col) => `<div class="card stat pick${prodCls === k ? " on" : ""}" data-c="${k}" style="color:var(${col})" tabindex="0" role="button">
      <div class="l">${lbl}</div><div class="v sm">${sum(A[k].count)}<small>tovar</small></div>
      <div class="sub" style="margin-top:6px">savdoning <b>${pc1(A[k].share)}</b> · ${short(A[k].sum)} · foyda ${short(A[k].profit)}<br>qoldiq tannarxda ${short(A[k].stock)}</div></div>`;
  const aShare = d.products ? A.A.count / d.products : 0;
  const rs = d.ret_shops.filter(r => qm(r.name)), rp = d.ret_products.filter(r => qm(r.name, r.sku));
  const sups = d.suppliers.filter(r => qm(r.name)), bk = d.basket.filter(r => qm(r.a, r.b));
  const smax = Math.max(1e-9, ...d.suppliers.map(s => s.share));
  const bad = v => v != null && v > .03 ? ' style="color:var(--red)"' : "";
  box.innerHTML = `
    <div class="pshopbar"><select class="sel" id="prShop"><option value="">Hamma do'konlar</option>${d.shops.map(n => `<option value="${esc(n)}" ${n === prodShop ? "selected" : ""}>${esc(n)}</option>`).join("")}</select>
      <span class="muted" style="font-size:13px">${esc(rng)} · ${sum(d.checks)} chek</span></div>

    <div class="secttl">ABC tahlili</div>
    <p class="anote">${d.products ? `Sotilgan <b>${sum(d.products)}</b> ta tovardan <b>${sum(A.A.count)}</b> tasi (${pc1(aShare)}) savdoning 80% ini beradi — bular A. Keyingi 15% B, oxirgi 5% C. Ro'yxatni ko'rish uchun kartani bosing.` : "Bu davrda savdo yo'q."}</p>
    <div class="stats" style="grid-template-columns:repeat(3,1fr)">${card("A", "A — asosiy tovarlar", "--green")}${card("B", "B — o'rtacha", "--orange")}${card("C", "C — kam sotiladi", "--teal")}</div>
    <div class="card tablecard"><div class="tablewrap"><table><thead><tr><th>#</th><th>Tovar</th><th></th><th>Sof savdo</th><th>Ulushi</th><th>Jamg'arma</th><th>Sotildi</th><th>Foyda</th><th>Marja</th><th>Qoldiq</th></tr></thead><tbody>
      ${rows.slice(0, lim).map(r => `<tr><td class="num muted">${r.rank}</td><td>${esc(r.name)}<small class="muted">${esc(r.sku)}${r.supplier ? " · " + esc(r.supplier) : ""}</small></td>
        <td><span class="abc ${r.cls}">${r.cls}</span></td><td class="num strong">${sum(r.sum)}</td><td class="num">${pc1(r.share)}</td><td class="num muted">${pc1(r.cum)}</td>
        <td class="num">${qty(r.qty)} ${esc(r.unit)}</td><td class="num">${r.profit == null ? "—" : sum(r.profit)}</td><td class="num">${pc1(r.margin)}</td>
        <td class="num"${r.stock <= 0 && r.cls === "A" ? ' style="color:var(--red)"' : ""}>${qty(r.stock)}</td></tr>`).join("")
        || `<tr class="empty"><td colspan="10">${d.products ? "Qidiruvga mos tovar yo'q" : "Savdo yo'q"}</td></tr>`}
    </tbody></table></div>${rows.length > lim ? `<div class="moreline">Birinchi ${lim} tasi ko'rsatildi, jami ${sum(rows.length)} ta. Qidiruv bilan toraytiring.</div>` : ""}</div>

    <div class="secttl">Qaytarish ulushi</div>
    <p class="anote">Sotilgan donaga nisbatan qaytgan dona. 3% dan yuqorisi qizil.</p>
    <div class="card tablecard"><div class="tablewrap"><table><thead><tr><th>Do'kon</th><th>Sotildi</th><th>Qaytdi</th><th>Ulushi</th><th>Qaytarish summasi</th><th>Savdoga nisbatan</th></tr></thead><tbody>
      ${rs.map(r => `<tr><td>${tpill(r.name)}</td><td class="num">${qty(r.sold)}</td><td class="num">${qty(r.ret)}</td><td class="num strong"${bad(r.rate)}>${pc1(r.rate)}</td>
        <td class="num">${sum(r.ret_sum)}<small>so'm</small></td><td class="num"${bad(r.sum_rate)}>${pc1(r.sum_rate)}</td></tr>`).join("") || '<tr class="empty"><td colspan="6">—</td></tr>'}
    </tbody></table></div></div>
    <div class="card tablecard" style="margin-top:12px"><div class="tablewrap"><table><thead><tr><th>Ko'p qaytgan tovarlar</th><th>Sotildi</th><th>Qaytdi</th><th>Ulushi</th><th>Summa</th><th>Qaysi do'konda</th></tr></thead><tbody>
      ${rp.slice(0, 100).map(r => `<tr><td>${esc(r.name)}<small class="muted">${esc(r.sku)}</small></td><td class="num">${qty(r.sold)}</td><td class="num">${qty(r.ret)} ${esc(r.unit)}</td>
        <td class="num strong"${bad(r.rate)}>${pc1(r.rate)}</td><td class="num">${sum(r.ret_sum)}<small>so'm</small></td>
        <td><div class="chips">${r.shops.map(([n, q]) => `<span class="pill p-term">${esc(n)}: ${qty(q)}</span>`).join("")}</div></td></tr>`).join("")
        || `<tr class="empty"><td colspan="6">${d.ret_products.length ? "Qidiruvga mos tovar yo'q" : "Bu davrda qaytarish yo'q ✓"}</td></tr>`}
    </tbody></table></div></div>

    <div class="secttl">Yetkazib beruvchilar</div>
    <p class="anote">Tovar BILLZ'da qaysi yetkazib beruvchiga biriktirilgan bo'lsa, shunga yoziladi. Foyda va marja hozirgi tannarx bo'yicha (taxminiy).</p>
    <div class="card tablecard"><div class="tablewrap"><table><thead><tr><th>Yetkazib beruvchi</th><th>Sotilgan turlar</th><th>Sof savdo</th><th>Ulushi</th><th>Foyda</th><th>Marja</th><th>Qoldiq (tannarxda)</th></tr></thead><tbody>
      ${sups.map(r => `<tr><td><b>${esc(r.name)}</b></td><td class="num">${sum(r.products)}</td><td class="num strong">${sum(r.sum)}</td>
        <td><div class="share"><div class="tr"><i style="width:${r.share / smax * 100}%"></i></div><small class="muted">${pc1(r.share)}</small></div></td>
        <td class="num">${r.profit == null ? "—" : sum(r.profit)}</td><td class="num">${pc1(r.margin)}</td><td class="num">${sum(r.stock)}<small>${sum(r.stock_items)} ta</small></td></tr>`).join("")
        || '<tr class="empty"><td colspan="7">—</td></tr>'}
    </tbody></table></div></div>

    <div class="secttl">Birga sotiladigan tovarlar</div>
    <p class="anote">Bitta chekda tez-tez birga olinadigan juftliklar. «A → B» — A ni olganlarning necha foizi B ni ham olgan. Yonma-yon qo'yish yoki to'plam qilish uchun.</p>
    <div class="card tablecard"><div class="tablewrap"><table><thead><tr><th>Tovar A</th><th>Tovar B</th><th>Birga (chek)</th><th>A → B</th><th>B → A</th></tr></thead><tbody>
      ${bk.map(r => `<tr><td>${esc(r.a)}</td><td>${esc(r.b)}</td><td class="num strong">${sum(r.n)}</td><td class="num">${pc1(r.ab)}</td><td class="num">${pc1(r.ba)}</td></tr>`).join("")
        || `<tr class="empty"><td colspan="5">${d.basket.length ? "Qidiruvga mos juftlik yo'q" : "Hali yetarli ma'lumot yo'q — uzunroq davr tanlang"}</td></tr>`}
    </tbody></table></div></div>`;
  box.querySelectorAll("[data-c]").forEach(el => { const go = () => { prodCls = el.dataset.c; renderSales(); };
    el.onclick = go; el.onkeydown = ev => { if (ev.key === "Enter") go(); }; });
  $("prShop").onchange = () => { prodShop = $("prShop").value; loadSales(); };
}
function renderDebts(d, box){
  const rows = d.rows.filter(r => qm(r.name, r.phone, r.shop));
  const max = Math.max(1, ...d.rows.map(r => r.debt));
  box.innerHTML = `
    <div class="stats" style="grid-template-columns:repeat(3,1fr)">
      <div class="card stat" style="color:var(--red)"><div class="l">Umumiy qarz</div><div class="v sm">${short(d.total)}<small>so'm</small></div><div class="bar"><b style="width:100%"></b></div></div>
      <div class="card stat" style="color:var(--orange)"><div class="l">Qarzdor mijozlar</div><div class="v sm">${sum(d.debtors)}</div><div class="bar"><b style="width:${d.customers ? d.debtors / d.customers * 100 : 0}%"></b></div></div>
      <div class="card stat" style="color:var(--teal)"><div class="l">Jami mijozlar</div><div class="v sm">${sum(d.customers)}</div><div class="bar"><b style="width:100%"></b></div></div>
    </div>
    <div class="card tablecard"><div class="tablewrap"><table><thead><tr><th>Mijoz</th><th>Telefon</th><th>Do'kon</th><th>Qarz</th><th></th><th>Jami xarid</th><th>Oxirgi xarid</th></tr></thead><tbody>
      ${rows.map(r => `<tr><td><div class="who"><div class="av">${av("c" + r.phone, r.name, "data:,")}</div><b>${esc(r.name)}</b></div></td>
        <td class="num">${esc(r.phone)}</td><td>${r.shop ? tpill(r.shop) : "—"}</td>
        <td class="num strong" style="color:var(--red)">${sum(r.debt)} so'm</td>
        <td><div class="share"><div class="tr"><i style="width:${r.debt / max * 100}%;background:var(--red)"></i></div></div></td>
        <td class="num">${sum(r.purchases)} so'm</td><td class="num muted">${esc(r.last ? r.last.slice(8,10) + "." + r.last.slice(5,7) + "." + r.last.slice(0,4) + " " + r.last.slice(11,16) : "—")}</td></tr>`).join("")
        || `<tr class="empty"><td colspan="7">${d.debtors ? "Qidiruvga mos mijoz yo'q" : "Qarzdor mijoz yo'q ✓"}</td></tr>`}
    </tbody></table></div></div>`;
}

/* ================= RASXODLAR (SalesDoc) ================= */
let ED = null, exPer = "month";
const curOf = c => { c = c || "";
  if (/доллар|usd|\$/i.test(c)) return {k: "usd", t: "$"};
  if (/безнал/i.test(c)) return {k: "bank", t: "so'm · bank"};
  if (/налич/i.test(c)) return {k: "naqd", t: "so'm · naqd"};
  if (/cli/i.test(c)) return {k: "click", t: "so'm · Click"};
  return {k: c, t: c}; };
function showExp(){
  const fresh = view !== "exp";
  view = "exp"; if (fresh) qReset(); $("viewSettings").hidden = true; $("viewSales").hidden = true; $("viewExp").hidden = false; $("viewTerm").hidden = true; $("viewNotif").hidden = true; $("searchChip").hidden = false;
  $("pageTitle").textContent = "Rasxodlar"; bolim("exp");
  if (!$("exFrom").value) setExPer(exPer || "month", true);
  loadExp();
}
function setExPer(p, quiet){
  exPer = p; $$("#exPer button").forEach(b => b.classList.toggle("on", b.dataset.per === p));
  let a = today, b = today;
  if (p === "yday") a = b = addDays(today, -1);
  if (p === "week") a = addDays(today, -6);
  if (p === "month") a = today.slice(0, 7) + "-01";
  if (p === "pmonth"){ b = addDays(today.slice(0, 7) + "-01", -1); a = b.slice(0, 7) + "-01"; }
  $("exFrom").value = a; $("exTo").value = b;
  if (!quiet) loadExp();
}
$$("#exPer button").forEach(b => b.onclick = () => setExPer(b.dataset.per));
for (const id of ["exFrom", "exTo"]) $(id).onchange = () => { exPer = ""; $$("#exPer button").forEach(b => b.classList.remove("on"));
  if ($("exTo").value < $("exFrom").value) $("exTo").value = $("exFrom").value; loadExp(); };
$("exFund").onchange = () => { $("exArt").value = ""; renderExp(); };
$("exArt").onchange = () => renderExp();
$("exRefresh").onclick = () => loadExp(true);
$("exGo").onclick = () => showSettings("salesdoc");
let expSeq = 0;
async function loadExp(fresh){
  const seq = ++expSeq;
  $("exUpd").textContent = "Yuklanmoqda…";
  try{
    const d = await j(`/api/expenses?from=${$("exFrom").value}&to=${$("exTo").value}${fresh ? "&fresh=1" : ""}`);
    if (seq !== expSeq) return;
    ED = d;
    $("exNot").hidden = d.connected !== false;
    $("exErr").hidden = !d.error; $("exErr").textContent = d.error || "";
    $("exUpd").textContent = d.fetched ? `SalesDoc: ${hm(d.fetched)}` : "";
    renderExp();
  }catch(e){ if (seq === expSeq){ $("exUpd").textContent = ""; $("exErr").hidden = false; $("exErr").textContent = e.message; } }
}
const EXO = {fund: "exFund", art: "exArt", re: () => renderExp(), F: "Fond", Fs: "Fondlar", fs: "fondlar", f1: "fond", A: "Statya", as: "statyalar"};
const BXO = {fund: "bxFund", art: "bxArt", re: () => renderSales(), F: "Kategoriya", Fs: "Kategoriyalar", fs: "kategoriyalar", f1: "kategoriya", A: "Turi", as: "turlar"};
function renderExp(d = ED, box = $("expBody"), o = EXO){
  if (!d || d.connected === false){ box.innerHTML = ""; return; }
  const all = d.rows || [];
  const uniq = a => [...new Set(a.filter(Boolean))].sort((x, y) => x.localeCompare(y));
  fillSel(o.fund, "Hamma " + o.fs, uniq(all.map(r => r.fund)));
  const fund = $(o.fund).value;
  fillSel(o.art, "Hamma " + o.as, uniq(all.filter(r => !fund || r.fund === fund).map(r => r.article)));
  const art = $(o.art).value;
  const rows = all.filter(r => (!fund || r.fund === fund) && (!art || r.article === art) && qm(r.fund, r.article, r.comment, r.author, r.shop, r.person));
  const som = rows.filter(r => curOf(r.currency).k !== "usd"), usd = rows.filter(r => curOf(r.currency).k === "usd");
  const tot = som.reduce((a, r) => a + r.amount, 0), totUsd = usd.reduce((a, r) => a + r.amount, 0);
  const group = (list, key) => { const m = new Map(); for (const r of list){ const k = key(r); const g = m.get(k) || {name: k, total: 0, n: 0}; g.total += r.amount; g.n++; m.set(k, g); }
    return [...m.values()].sort((a, b) => b.total - a.total); };
  const SEP = "\u0001";
  const funds = group(som, r => r.fund || "—");
  const pays = group(som, r => curOf(r.currency).t);
  const shops = rows.some(r => r.shop) ? group(som, r => r.shop || "—") : [];
  const arts = group(som, r => (r.fund || "—") + SEP + (r.article || "—"));
  const days = Math.round((new Date(d.to) - new Date(d.from)) / 864e5) + 1;
  const range = d.from === d.to ? uzDate(d.from) : `${d.from.slice(8,10)}.${d.from.slice(5,7)} — ${ddmm(d.to)}`;
  const byDay = new Map(); for (const r of som) byDay.set(r.date, (byDay.get(r.date) || 0) + r.amount);
  const series = []; for (let i = 0; i < days && days > 1; i++){ const t = addDays(d.from, i); series.push({t, v: byDay.get(t) || 0}); }
  const max = Math.max(1, ...series.map(p => p.v)), step = Math.ceil(series.length / 12);
  const bars = series.map((p, i) => `<div class="b" title="${ddmm(p.t)} — ${sum(p.v)} so'm"><i style="height:${p.v / max * 100}%;background:var(--orange)"></i><small>${i % step ? "" : p.t.slice(8,10) + "." + p.t.slice(5,7)}</small></div>`).join("");
  const flist = `<ul class="hl">${funds.map(r => `<li data-fund="${esc(r.name)}" style="cursor:pointer" title="${esc(r.name)} — ${r.n} ta yozuv"><span>${esc(r.name)}</span><b>${short(r.total)}</b><div class="tr"><i style="width:${tot ? Math.max(1, r.total / tot * 100) : 0}%;background:var(--orange)"></i></div></li>`).join("") || '<li class="muted">—</li>'}</ul>`;
  const big = funds[0];
  const top5 = funds.slice(0, 5), rest = funds.slice(5).reduce((a, r) => a + r.total, 0);
  const parts = top5.map((r, i) => ({name: r.name, total: r.total, c: `var(--mix${i + 1})`, fund: r.name}))
    .concat(rest > 0 ? [{name: `Boshqalar (${funds.length - 5} ta ${o.f1})`, total: rest, c: "var(--mix0)"}] : []);
  const pct = v => tot ? v / tot * 100 : 0;
  const mix = !tot ? '<div class="muted">Bu davrda rasxod yo\'q</div>' : `
    <div class="mixbar">${parts.map(p => `<div class="mixseg" ${p.fund ? `data-fund="${esc(p.fund)}"` : ""} style="flex:${Math.max(p.total, tot * .004)} 1 0;background:${p.c}" title="${esc(p.name)} — ${sum(p.total)} so'm (${pct(p.total).toFixed(1)}%)">${pct(p.total) >= 7 ? `<span>${Math.round(pct(p.total))}%</span>` : ""}</div>`).join("")}</div>
    <ul class="mixleg">${parts.map(p => `<li ${p.fund ? `data-fund="${esc(p.fund)}"` : ""}><i style="background:${p.c}"></i><span title="${esc(p.name)}">${esc(p.name)}</span><b>${short(p.total)}</b><small>${pct(p.total).toFixed(1)}%</small></li>`).join("")}</ul>`;
  box.innerHTML = `
    <div class="stats">
      <div class="card stat" style="color:var(--orange)"><div class="l">Jami rasxod · ${esc(range)}</div><div class="v sm">${short(tot)}<small>so'm</small></div><div class="bar"><b style="width:100%"></b></div></div>
      <div class="card stat" style="color:var(--teal)"><div class="l">Yozuvlar soni</div><div class="v sm">${sum(rows.length)}</div><div class="bar"><b style="width:100%"></b></div></div>
      <div class="card stat" style="color:var(--lime)"><div class="l">${totUsd ? "Dollarda" : "Kuniga o'rtacha"}</div><div class="v sm">${totUsd ? "$" + qty(totUsd) : short(tot / days)}${totUsd ? "" : "<small>so'm</small>"}</div><div class="bar"><b style="width:100%"></b></div></div>
      <div class="card stat" style="color:var(--red)"><div class="l">Eng katta ${o.f1}</div><div class="v sm" style="font-size:17px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(big ? big.name : "")}">${big ? esc(big.name) : "—"}</div><div class="sub" style="margin-top:6px">${big ? short(big.total) + " so'm · " + Math.round(big.total / (tot || 1) * 100) + "%" : ""}</div></div>
    </div>
    <div class="sg2 top">
      <div class="col">
        ${days > 1 ? `<div class="card pad"><div class="ct">Kunlar bo'yicha rasxod<b>${sum(tot)} so'm</b></div><div class="chart">${bars}</div></div>` : ""}
        <div class="card pad dsk-only"><div class="ct">Rasxod tarkibi — ${o.fs} ulushi<b>${sum(tot)} so'm</b></div>${mix}</div>
        <div class="card pad dsk-only"><div class="ct">Eng katta ${o.as} (top 10)</div>${hlist(arts.slice(0, 10).map(a => ({name: a.name.split(SEP)[1] + " · " + a.name.split(SEP)[0], total: a.total})), arts[0] ? arts[0].total : 0)}</div>
      </div>
      <div class="col">
        <div class="card pad"><div class="ct">${o.Fs}${fund ? ` <a class="link" id="${o.fund}All" style="margin-left:6px">hammasi</a>` : ""}</div>${flist}</div>
        ${shops.length > 1 || (shops[0] && shops[0].name !== "—") ? `<div class="card pad"><div class="ct">Do'konlar</div>${hlist(shops, tot)}</div>` : ""}
        <div class="card pad"><div class="ct">To'lov turi</div>${hlist(pays, tot)}</div>
      </div>
    </div>
    <div class="secttl">${o.F} va ${o.as} bo'yicha</div>
    <div class="card tablecard"><div class="tablewrap"><table class="stk-art"><thead><tr><th>${o.F}</th><th>${o.A}</th><th>Soni</th><th>Summa</th><th>Ulushi</th></tr></thead><tbody>
      ${arts.map(a => { const [f, s2] = a.name.split(SEP); return `<tr><td>${tpill(f)}</td><td>${esc(s2)}</td><td class="num muted">${a.n}</td><td class="num strong">${sum(a.total)} so'm</td>
        <td><div class="share"><div class="tr"><i style="width:${tot ? a.total / tot * 100 : 0}%;background:var(--orange)"></i></div><small class="muted">${tot ? Math.round(a.total / tot * 100) : 0}%</small></div></td></tr>`; }).join("")
        || '<tr class="empty"><td colspan="5">Bu davrda rasxod yo\'q</td></tr>'}
    </tbody></table></div></div>
    <div class="secttl">Hamma rasxodlar <span class="muted" style="font-size:13px">(${rows.length} ta)</span></div>
    <div class="card tablecard"><div class="tablewrap"><table class="stk-exp"><thead><tr><th>Sana</th><th>${o.F}</th><th>${o.A}</th><th>Summa</th><th>Izoh</th></tr></thead><tbody>
      ${rows.map(r => { const c = curOf(r.currency); return `<tr><td class="num muted">${ddmm(r.date)}${r.time ? " " + esc(r.time) : ""}${r.shop ? `<small style="display:block">${esc(r.shop)}</small>` : ""}</td><td>${tpill(r.fund)}</td><td>${esc(r.article)}</td>
        <td class="num strong">${c.k === "usd" ? "$" + qty(r.amount) : sum(r.amount)}<small>${c.k === "usd" ? "dollar" : esc(c.t)}</small></td><td style="white-space:normal;max-width:420px">${esc(r.comment)}${r.author ? `<small class="muted" style="display:block">${esc(r.author)}${r.person && r.person !== r.author ? " · " + esc(r.person) : ""}</small>` : ""}</td></tr>`; }).join("")
        || `<tr class="empty"><td colspan="5">${all.length ? "Filtrga mos rasxod yo'q" : "Bu davrda rasxod yo'q"}</td></tr>`}
    </tbody></table></div></div>`;
  box.querySelectorAll("[data-fund]").forEach(li => li.onclick = () => { $(o.fund).value = li.dataset.fund; $(o.art).value = ""; o.re(); });
  if (o === EXO) qNote(box);
  const af = $(o.fund + "All"); if (af) af.onclick = () => { $(o.fund).value = ""; $(o.art).value = ""; o.re(); };
}

/* ================= SOZLAMALAR ================= */
let curTab = "terminals", ST = null;
$$(".snav button").forEach(b => b.onclick = () => openTab(b.dataset.st));
function openTab(t){
  curTab = t;
  $$(".snav button").forEach(b => b.classList.toggle("on", b.dataset.st === t));
  $$("[data-pane]").forEach(p => p.hidden = p.dataset.pane !== t);
  ({terminals: loadTerms, staff: loadStaff, match: loadStaff, telegram: loadTg, billz: loadBz, salesdoc: loadSd, oyliklar: loadOy, accounts: loadUsers, general: loadGeneral, calendar: loadCal, backup: () => {}})[t]?.();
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
  $("matchBody").querySelectorAll("[data-gonotif]").forEach(b => b.onclick = showNotif);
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
  if (!terms.length){ alert("Avval ishlab turgan terminal qo'shing (Sozlamalar → Terminallar)."); return; }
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
    ${d.me_admin ? `<button class="btn ghost sm" data-uadm="${esc(u.username)}" data-on="${u.admin ? 0 : 1}" title="Admin «Hodimlar oyligi» sahifasini ko'radi va adminlarni belgilaydi">${u.admin ? "Admin emas qilish" : "Admin qilish"}</button>` : ""}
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

/* ---------- bildirishnomalar: navbatdagi Face ID lar va ularning natijasi */
let NT = null;
function showNotif(){
  view = "notif"; $("viewSettings").hidden = true; $("viewSales").hidden = true; $("viewExp").hidden = true; $("viewTerm").hidden = true; $("viewNotif").hidden = false; $("searchChip").hidden = true;
  $("pageTitle").textContent = "Bildirishnomalar"; bolim("notif");
  loadNotif();
}
$("ntRefresh").onclick = () => loadNotif();
async function loadNotif(){
  try{ NT = await j("/api/notices"); $("ntErr").hidden = true; }
  catch(e){ if (e.message !== "auth"){ $("ntErr").hidden = false; $("ntErr").textContent = "Yuklab bo'lmadi: " + e.message; } return; }
  renderNotif();
  $("ntBody").dataset.sig = `${NT.pending.length}|${NT.notices.length ? NT.notices[0].id : 0}`;
  if (NT.unread){ try{ await post("/api/notices/seen"); }catch(e){} $("navNotif").textContent = "⏳"; $("navNotif").hidden = !NT.pending.length; }
}
function renderNotif(){
  const now = S ? S.now : new Date().toISOString();
  const KIND = p => p.kind === "delete" ? "Terminaldan o'chirish" : p.edit ? "Ism/yuzni yangilash" : "Face ID ro'yxatdan o'tkazish";
  const pend = NT.pending.map(p => `<li>
    <div class="av sq">${av("job" + p.id, p.name || p.emp, p.photo ? `/jobphoto/${p.id}` : "data:,")}</div>
    <div class="nb"><div class="nt">${esc(p.name || "ID " + p.emp)} <span class="muted">· ID ${esc(p.emp)}</span></div>
      <div class="ns">${KIND(p)} · ${esc(p.terminal)} terminali · navbatga qo'yildi ${fmtDTs(p.created)} (${ago(p.created, now)})${p.by ? " · " + esc(p.by) : ""}${p.attempts ? ` · ${p.attempts} marta urinildi` : ""}</div>
      <div class="nr ${p.busy ? "ok" : "warn"}">${p.busy ? "● Hozir terminalga yozilmoqda…" : "⏳ " + esc(p.reason || "Navbatda — tez orada yuboriladi")}</div></div>
    <div class="acts">${p.busy ? "" : `<button class="btn ghost sm" type="button" data-jcancel="${p.id}">Bekor qilish</button>`}</div></li>`).join("");
  const nots = NT.notices.map(n => `<li class="${n.seen ? "" : "new"}">
    <span class="ic ${n.ok ? "y" : "n"}">${n.ok ? "✓" : "✕"}</span>
    ${n.photo ? `<div class="av sq">${av("job" + n.job_id, n.title, `/jobphoto/${n.job_id}`)}</div>` : ""}
    <div class="nb"><div class="nt">${esc(n.title)}</div>
      ${n.text ? `<div class="nr ${n.ok ? "muted" : "bad"}">${n.ok ? "" : "Sababi: "}${esc(n.text)}</div>` : ""}
      <div class="ns">${fmtDTs(n.created)} · ${ago(n.created, now)}</div></div></li>`).join("");
  $("ntBody").innerHTML = `
    <div class="card pad"><div class="tmh"><h3>⏳ Navbatda</h3><span class="muted" style="font-size:12px">${NT.pending.length} ta</span></div>
      ${pend ? `<ul class="nlist">${pend}</ul><p class="tmnote">Ofis kompyuteri yoqilib, internet va terminal ulanishi bilan o'zi yuboriladi — hech narsa bosish shart emas. 14 kun ichida yetib bormasa, bekor bo'ladi va shu yerda yoziladi.</p>`
        : `<p class="muted" style="margin:0">Navbat bo'sh — hamma Face ID lar terminalga yetib borgan ✓</p>`}</div>
    <div class="card pad"><div class="tmh"><h3>🔔 Bildirishnomalar</h3><span class="muted" style="font-size:12px">${NT.unread ? NT.unread + " ta yangi" : ""}</span></div>
      ${nots ? `<ul class="nlist">${nots}</ul>` : `<p class="muted" style="margin:0">Hali bildirishnoma yo'q. Navbatdagi Face ID terminalga yozilganda yoki xato bo'lganda shu yerda chiqadi.</p>`}</div>`;
  $("ntBody").querySelectorAll("[data-jcancel]").forEach(b => b.onclick = async () => {
    const p = NT.pending.find(x => x.id === +b.dataset.jcancel);
    if (!confirm(`${p.name || "ID " + p.emp} — ${KIND(p).toLowerCase()} navbatdan olib tashlansinmi?\n\nTerminalga yuborilmaydi.`)) return;
    b.disabled = true;
    try{ await post("/api/jobs/cancel", {id: p.id}); }catch(e){ alert(e.message); }
    loadNotif(); pollState(); if (ST) loadStaff();
  });
}

/* ---------- terminal holati: tanilmagan yuzlar, nosozliklar, soat, eshik */
let TM = null, tmDays = 30, tmMore = 40, tmLog = 25, tmMsg = {};
const tmSay = (k, h) => { tmMsg[k] = {h, at: Date.now()}; const el = $(k); if (el) el.innerHTML = h; };
const fmtDTs = t => t ? `${t.slice(8,10)}.${t.slice(5,7)} ${t.slice(11,19)}` : "";
const DOOR_MODE = {1:"Uxlash rejimi", 2:"Doim ochiq", 3:"Doim yopiq", 4:"Oddiy"};
const DOOR_ASK = {open:"Eshik bir martaga ochilsin (bir necha soniyadan keyin o'zi qulflanadi)?",
  close:"Eshik yopilib, oddiy holatga qaytsinmi?",
  alwaysOpen:"Eshik DOIM OCHIQ holatga o'tsinmi? Uni qaytarmaguningizcha hamma kira oladi.",
  alwaysClose:"Eshik DOIM YOPIQ holatga o'tsinmi? Uni qaytarmaguningizcha hech kim (Face ID bilan ham) kira olmaydi."};
function showTerm(){
  view = "term"; $("viewSettings").hidden = true; $("viewSales").hidden = true; $("viewExp").hidden = true; $("viewTerm").hidden = false; $("viewNotif").hidden = true; $("searchChip").hidden = true;
  $("pageTitle").textContent = "Terminal holati"; bolim("term");
  tmMore = 40; loadTerm();
}
function tmTerms(){
  const ts = (S ? S.terminals : []).filter(t => t.active), el = $("tmSel"), v = el.value;
  const opts = ts.map(t => `<option value="${t.id}">${esc(t.name)}</option>`).join("");
  if (el.dataset.sig !== opts){ el.innerHTML = opts; el.dataset.sig = opts; if (v) el.value = v; }
  el.hidden = ts.length < 2;
  return el.value || (ts[0] && ts[0].id) || "";
}
async function loadTerm(){
  const id = tmTerms();
  if (!id){ $("tmBody").innerHTML = `<div class="card pad muted">Hali terminal qo'shilmagan — Sozlamalar → Terminallar bo'limida qo'shing.</div>`; return; }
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

/* --- billz */
function paintBz(d){
  $("bzOn").hidden = !d.connected;
  paintBzp(d.panel, d.connected);
  $("bzInfo").textContent = [d.company, d.connected_at ? "· ulangan: " + fmtDT(d.connected_at) : ""].filter(Boolean).join(" ");
  $("bzLbl").textContent = d.connected ? `BILLZ maxfiy kaliti (saqlangan: ${d.secret_hint})` : "BILLZ maxfiy kaliti";
  $("bzKey").placeholder = d.connected ? "Almashtirish uchun yangi kalitni qo'ying" : "Secret key";
}
async function loadBz(){ paintBz(await j("/api/billz")); }
function paintBzp(p, on){
  $("bzpBox").hidden = !on; p = p || {};
  $("bzpOn").hidden = !p.connected;
  $("bzpInfo").textContent = [p.phone ? p.phone + " @ " + p.host : "", p.connected_at ? "· ulangan: " + fmtDT(p.connected_at) : ""].filter(Boolean).join(" ");
  if (p.host) $("bzpHost").value = p.host;
  $("bzpPassLbl").textContent = p.connected ? "Parol (saqlangan — almashtirish uchun yangisini yozing)" : "Parol";
  $("bzpBtn").textContent = p.connected ? "Saqlash" : "Ulash";
}
$("bzpForm").onsubmit = async ev => {
  ev.preventDefault(); showErr("bzpErr", "");
  const phone = $("bzpPhone").value.trim(); if (!phone) return showErr("bzpErr", "Telefon raqamni kiriting");
  const b = $("bzpBtn"), txt = b.textContent; b.disabled = true; b.textContent = "Tekshirilmoqda…";
  try{ const d = await post("/api/billz/panel", {host: $("bzpHost").value.trim(), phone, password: $("bzpPass").value});
    $("bzpPass").value = ""; $("bzpPhone").value = ""; paintBzp(d, true); showOk("bzpOk", "✓ Ulandi — BILLZ → Rasxodlar tabini oching"); }
  catch(e){ showErr("bzpErr", e.message); b.textContent = txt; }
  finally{ b.disabled = false; }
};
$("bzpOff").onclick = async () => {
  if (!confirm("BILLZ rasxodlari ulanishini uzasizmi? (Telefon/parol dashboarddan o'chiriladi, BILLZ'dagi ma'lumotlarga hech narsa qilinmaydi.)")) return;
  paintBzp(await post("/api/billz/panel", {disconnect: true}), true);
};
$("bzForm").onsubmit = async ev => {
  ev.preventDefault(); showErr("bzErr", "");
  const secret = $("bzKey").value.trim(); if (!secret) return showErr("bzErr", "Kalitni kiriting");
  const b = $("bzBtn"); b.disabled = true; b.textContent = "Tekshirilmoqda…";
  try{ const d = await post("/api/billz/save", {secret}); $("bzKey").value = ""; paintBz(d); showOk("bzOk", "✓ BILLZ ulandi"); }
  catch(e){ showErr("bzErr", e.message); }
  finally{ b.disabled = false; b.textContent = "Ulash"; }
};
$("bzOff").onclick = async () => {
  if (!confirm("BILLZ ulanishini uzasizmi? (Kalit o'chiriladi, BILLZ'dagi ma'lumotlarga hech narsa qilinmaydi.)")) return;
  paintBz(await post("/api/billz/save", {disconnect: true}));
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
  try{ const d = await post("/api/salesdoc/save", {host, username, password}); $("sdPass").value = ""; paintSd(d); showOk("sdOk", "✓ SalesDoc ulandi — Rasxodlar bo'limini oching"); ED = null; }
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
function holatKeldi(s){
  const u = s.unlinked; $("stUnl").hidden = !u; $("stUnl").textContent = u;
  if (view === "notif" && !document.hidden && `${s.jobs_pending || 0}|${s.notice_max || 0}` !== $("ntBody").dataset.sig) loadNotif();
}
async function boshla(){
  await pollState();
  manzilOch();
  const stat = () => { if (pollOk("state", ["settings", "term"].includes(view) ? 5000 : 30000)) pollState(); };
  document.onvisibilitychange = () => { if (!document.hidden && me) stat(); };
  timers.push(setInterval(stat, 5000), setInterval(() => { if (view === "term" && !document.hidden) loadTerm(); }, 30000));
}
sahifaOch({
  nav: "", sarlavha: "Boshqaruv", boshla, holat: holatKeldi,
  qidir: () => { if (view === "sales") renderSales(); else if (view === "exp") renderExp(); },
  qidiruvMatni: () => view === "exp" ? "Fond, statya, izoh yoki muallif..."
    : shopSel ? "Sotuvchi yoki rasxod..." : ({sales: "Sotuvchi yoki mahsulot...", shops: "Do'kon...", stock: "Mahsulot yoki SKU...", debts: "Mijoz, telefon yoki do'kon...", exp: "Kategoriya, turi yoki izoh..."})[sv] || "Qidirish...",
  xabarBosildi: () => { if (view !== "notif") showNotif(); },
});
