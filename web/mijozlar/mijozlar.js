/* Mijozlar: SalesDoc, Garnier va Linko'dagi mijozlarning telefoni va manzili (faqat ko'rish) */
const MJ_BET = 300;             // birinchi ochilganda shuncha qator chiziladi, qolgani tugma bilan
let mj = null, mjSrc = "", mjKop = MJ_BET, mjRows = [];
const raqam = s => String(s || "").replace(/\D/g, "");
const saralash = new Intl.Collator("uz", {numeric: true, sensitivity: "base"}).compare;

// «90 123 45 67» deb yozilsa ham topilsin: telefon faqat raqamlari bo'yicha solishtiriladi
function mjTop(r){
  const q = $("q").value.trim(), n = /^[\d\s()+-]+$/.test(q) ? raqam(q) : "";
  return n.length > 1 && raqam(r.tel).includes(n) || qm(r.nom, r.yur, r.tel, r.manzil, r.moljal, r.hudud, r.agent);
}
// bitta katakda bir nechta raqam bo'lishi mumkin — faqat bitta to'liq raqam havola qilinadi
const mjTel = t => !t ? '<span class="muted">—</span>' : /^\+?\d[\d ()-]*$/.test(t) && raqam(t).length >= 9 && raqam(t).length <= 12
  ? `<a class="mjtel" href="tel:+${raqam(t).length === 9 ? "998" : ""}${raqam(t)}">${esc(t)}</a>` : esc(t);

function mjChiz(){
  if (!mj) return;
  const nomi = Object.fromEntries(mj.tizimlar.map(t => [t.manba, t.nom]));
  const bor = mj.tizimlar.filter(t => t.ulangan);
  if (mjSrc && !bor.some(t => t.manba === mjSrc)) mjSrc = "";
  $("mjSrc").innerHTML = [["", "Hammasi", mj.rows.length], ...bor.map(t => [t.manba, t.nom, t.soni])]
    .map(([k, n, s]) => `<button type="button" data-src="${k}" class="${k === mjSrc ? "on" : ""}" aria-pressed="${k === mjSrc}">${esc(n)} <small>${sum(s)}</small></button>`).join("");
  const src = mj.rows.filter(r => !mjSrc || r.manba === mjSrc);
  fillSel("mjHud", "Hamma hududlar", [...new Set(src.map(r => r.hudud).filter(Boolean))].sort(saralash));
  const hud = $("mjHud").value, yoq = $("mjBor").value;
  const rows = src.filter(r => (!hud || r.hudud === hud) && (!yoq || (yoq === "tel" ? !r.tel : !r.manzil && !r.moljal)) && mjTop(r));
  mjRows = rows; $("mjXl").disabled = !rows.length;
  const qator = r => `<tr>
    <td class="mjn"><b>${esc(r.nom || "Nomsiz")}</b>${r.yur && r.yur !== r.nom ? `<small>${esc(r.yur)}</small>` : ""}</td>
    <td class="num" data-l="Telefon">${mjTel(r.tel)}</td>
    <td class="mjm" data-l="Manzil">${esc(r.manzil) || (r.moljal ? "" : '<span class="muted">—</span>')}${r.moljal && r.moljal !== r.manzil ? `<small>Mo'ljal: ${esc(r.moljal)}</small>` : ""}</td>
    <td data-l="Hudud">${esc(r.hudud) || '<span class="muted">—</span>'}</td>
    <td class="mja" data-l="Agent">${esc(r.agent) || '<span class="muted">—</span>'}</td>
    <td class="mjs"><span class="pill">${esc(nomi[r.manba])}</span></td></tr>`;
  const bosh = !bor.length ? 'Hech qaysi tizim ulanmagan. <a href="/sozlamalar">Sozlamalar</a> bo\'limida SalesDoc, Garnier yoki Linko loginini kiriting.'
    : mj.rows.length ? "Bunday mijoz topilmadi" : "Mijozlar ro'yxati hali olinmadi";
  $("mjBody").innerHTML = `<table class="mjt"><thead><tr><th>Mijoz${rows.length ? ` · ${sum(rows.length)} ta` : ""}</th><th>Telefon</th><th>Manzil</th><th>Hudud</th><th>Agent</th><th>Manba</th></tr></thead><tbody>`
    + (rows.length ? rows.slice(0, mjKop).map(qator).join("") : `<tr class="empty"><td colspan="6">${bosh}</td></tr>`) + "</tbody></table>"
    + (rows.length > mjKop ? `<button type="button" class="btn ghost full" id="mjYana">Yana ${sum(rows.length - mjKop)} ta mijozni ko'rsatish</button>` : "");
  const y = $("mjYana"); if (y) y.onclick = () => { mjKop = Infinity; mjChiz(); };
  const vaqt = bor.map(t => t.olindi).filter(Boolean).sort()[0];
  $("mjUpd").textContent = vaqt ? `Yangilandi: ${vaqt.slice(0, 10) === today ? "" : ddmm(vaqt) + " "}${hm(vaqt)}` : "";
  const xato = bor.filter(t => t.xato);
  $("mjErr").hidden = !xato.length;
  $("mjErr").innerHTML = `<span>${xato.map(t => `<b>${esc(t.nom)}:</b> ${esc(t.xato)}${t.soni ? ` Ko'rinib turgani ${ddmm(t.olindi)} ${hm(t.olindi)} dagi ro'yxat.` : ""}`).join("<br>")}</span>`;
}

let mjBand = false;
async function mjYukla(yangi){
  if (mjBand) return;
  mjBand = true; $("mjRefresh").disabled = true;
  if (!mj) $("mjBody").innerHTML = '<p class="muted" style="padding:24px;text-align:center">Mijozlar yuklanmoqda…</p>';
  else if (yangi) $("mjUpd").textContent = "Yangilanmoqda…";
  try{ mj = await j("/api/mijozlar" + (yangi ? "?fresh=1" : "")); xatoQutisi("mjXato", ""); mjChiz(); }
  catch(e){ if (e.message !== "auth"){ xatoQutisi("mjXato", e.message, () => mjYukla(yangi)); if (mj) mjChiz(); else $("mjBody").innerHTML = ""; } }
  finally{ mjBand = false; $("mjRefresh").disabled = false; }
}
const mjQayta = () => { mjKop = MJ_BET; mjChiz(); };
$("mjSrc").onclick = e => { const b = e.target.closest("[data-src]"); if (b){ mjSrc = b.dataset.src; mjQayta(); } };
$("mjHud").onchange = $("mjBor").onchange = mjQayta;
$("mjRefresh").onclick = () => mjYukla(true);
// Excel — ekrandagi filtr va qidiruvdan o'tgan hamma mijozlar (faqat chizilgan 300 tasi emas), shu tartibda
$("mjXl").onclick = async () => {
  const btn = $("mjXl"); btn.disabled = true;
  try{
    const r = await api("/api/mijozlar.xlsx", {method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({mijozlar: mjRows.map(x => [x.manba, x.id])})});
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || "Xato " + r.status);
    const url = URL.createObjectURL(await r.blob()), a = document.createElement("a");
    a.href = url; a.download = `mijozlar_${ddmm(today)}.xlsx`;
    document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 5000);
  }catch(e){ if (e.message !== "auth") toast(e.message); }
  finally{ btn.disabled = !mjRows.length; }
};

async function boshla(){
  $("todayTxt").innerHTML = today ? sanaHtml(today) : "";
  mjYukla();
  bellSora(); timers.push(setInterval(() => { if (pollOk("bell", 30000)) bellSora(); }, 30000));
}
sahifaOch({nav: "mijozlar", sarlavha: "Mijozlar", boshla, qidir: mjQayta, qidiruvMatni: () => "Mijoz, telefon yoki manzil..."});
