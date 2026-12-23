"""Excel (.xlsx) yozish va o'qish — kutubxonasiz."""
import html
import io
import re
from datetime import date


# ---------------------------------------------------------- savdo: Excel eksport (kunlik tovarlar, qoldiq, qaytarish)
def xlsx_bytes(sheets):
    """Kutubxonasiz .xlsx. sheets = [(nom, [(sarlavha, tur, kenglik)], qatorlar)].
    tur: s — matn, n — son, m — pul (#,##0), u — pul kasr bilan (#,##0.00), d — sana ("YYYY-MM-DD"). Qiymat (qiymat, "red") bo'lsa — qizil fon.
    Varaqqa 4-element berilsa (nom, ustunlar, qatorlar, jami_qatorlar) — jadval ostida bitta bo'sh qatordan keyin
    qalin "Jami" qatorlari yoziladi (filtr va saralashga kirmaydi)."""
    import zipfile
    bad = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
    esc = lambda v: bad.sub("", str(v)).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    def col(i):
        s = ""
        i += 1
        while i:
            i, r = divmod(i - 1, 26)
            s = chr(65 + r) + s
        return s
    style = {"s": 0, "n": 0, "m": 2, "d": 3, "u": 12}
    red = {"s": 4, "n": 5, "m": 6, "d": 7, "u": 13}
    names, used = [], set()
    for nm, *_ in sheets:
        nm = re.sub(r"[\[\]:*?/\\]", " ", nm)[:31] or "Varaq"
        while nm in used:
            nm = nm[:28] + f"_{len(used)}"
        used.add(nm)
        names.append(nm)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                   '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
                   + "".join(f'<Override PartName="/xl/worksheets/sheet{i + 1}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                             for i in range(len(sheets))) + '</Types>')
        z.writestr("_rels/.rels",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
                   '</Relationships>')
        z.writestr("xl/workbook.xml",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                   'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
                   + "".join(f'<sheet name="{esc(n)}" sheetId="{i + 1}" r:id="rId{i + 1}"/>' for i, n in enumerate(names))
                   + '</sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   + "".join(f'<Relationship Id="rId{i + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i + 1}.xml"/>'
                             for i in range(len(sheets)))
                   + f'<Relationship Id="rId{len(sheets) + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
                   '</Relationships>')
        def xf(fmt, fill=0, font=0, wrap=False):
            a = f'<xf numFmtId="{fmt}" fontId="{font}" fillId="{fill}" borderId="0" xfId="0"'
            a += ' applyNumberFormat="1"' if fmt else ""
            a += ' applyFill="1"' if fill else ""
            a += ' applyFont="1"' if font else ""
            return a + (' applyAlignment="1"><alignment wrapText="1" vertical="center"/></xf>' if wrap else "/>")
        z.writestr("xl/styles.xml",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                   '<numFmts count="1"><numFmt numFmtId="164" formatCode="dd.mm.yyyy"/></numFmts>'
                   '<fonts count="3"><font><sz val="11"/><name val="Calibri"/></font>'
                   '<font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Calibri"/></font>'
                   '<font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
                   '<fills count="4"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>'
                   '<fill><patternFill patternType="solid"><fgColor rgb="FF2F5597"/><bgColor indexed="64"/></patternFill></fill>'
                   '<fill><patternFill patternType="solid"><fgColor rgb="FFFFD7D7"/><bgColor indexed="64"/></patternFill></fill></fills>'
                   '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
                   '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
                   '<cellXfs count="15">' + xf(0) + xf(0, 2, 1, True) + xf(3) + xf(164)
                   + xf(0, 3) + xf(0, 3) + xf(3, 3) + xf(164, 3) + xf(0, 0, 0, True)
                   + xf(0, 0, 2) + xf(3, 0, 2) + xf(164, 0, 2) + xf(4) + xf(4, 3) + xf(4, 0, 2) + '</cellXfs>'
                   '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
                   '</styleSheet>')
        base = date(1899, 12, 30)
        bold = {"s": 9, "n": 9, "m": 10, "d": 11, "u": 14}
        for i, (nm, cols, rows, *foot) in enumerate(sheets):
            foot = foot[0] if foot else []
            out = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                   '<sheetViews><sheetView workbookViewId="0">'
                   + ('<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>' if rows else "")
                   + '</sheetView></sheetViews><cols>'
                   + "".join(f'<col min="{k + 1}" max="{k + 1}" width="{w}" customWidth="1"/>' for k, (_, _, w) in enumerate(cols))
                   + '</cols><sheetData>']
            if cols and cols[0][0] is not None:
                out.append('<row r="1">' + "".join(f'<c r="{col(k)}1" t="inlineStr" s="1"><is><t>{esc(h)}</t></is></c>'
                                                   for k, (h, _, _) in enumerate(cols)) + '</row>')
            for r, row in [*enumerate(rows, start=2), *enumerate(foot, start=len(rows) + 3)]:
                is_foot = r > len(rows) + 1
                cells = []
                for k, v in enumerate(row):
                    kind = cols[k][1] if k < len(cols) else "s"
                    st = bold[kind] if is_foot else style[kind]
                    if isinstance(v, tuple):
                        v, st = v[0], red[kind]
                    if v is None or v == "":
                        if st:
                            cells.append(f'<c r="{col(k)}{r}" s="{st}"/>')
                        continue
                    ref = f"{col(k)}{r}"
                    if kind == "d" and isinstance(v, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
                        cells.append(f'<c r="{ref}" s="{st}"><v>{(date.fromisoformat(v) - base).days}</v></c>')
                    elif isinstance(v, (int, float)) and not isinstance(v, bool) and kind != "s":
                        cells.append(f'<c r="{ref}" s="{st}"><v>{round(v, 2 if kind in ("m", "u") else 3) if isinstance(v, float) else v}</v></c>')
                    else:
                        if kind == "s" and cols[k][2] >= 60:
                            st = 8 if not st else st
                        cells.append(f'<c r="{ref}" t="inlineStr" s="{st}"><is><t xml:space="preserve">{esc(v)}</t></is></c>')
                out.append(f'<row r="{r}">' + "".join(cells) + '</row>')
            out.append('</sheetData>')
            if rows and cols[0][0] is not None:
                out.append(f'<autoFilter ref="A1:{col(len(cols) - 1)}{len(rows) + 1}"/>')
            out.append('</worksheet>')
            z.writestr(f"xl/worksheets/sheet{i + 1}.xml", "".join(out))
    return buf.getvalue()


# --- Excel'dan boshlang'ich holat
def xlsx_read(raw):
    """Kutubxonasiz .xlsx o'qish: {varaq_nomi: [{ustun_harfi: qiymat}, ...]}"""
    import zipfile
    try:
        z = zipfile.ZipFile(io.BytesIO(raw))
        names = z.namelist()
        ss = []
        if "xl/sharedStrings.xml" in names:
            x = z.read("xl/sharedStrings.xml").decode("utf-8")
            for si in re.findall(r"<si>(.*?)</si>", x, re.S):
                ss.append(html.unescape("".join(re.findall(r"<t[^>]*>(.*?)</t>", si, re.S))))
        wb = z.read("xl/workbook.xml").decode("utf-8")
        rels = z.read("xl/_rels/workbook.xml.rels").decode("utf-8")
    except Exception:
        raise ValueError("Fayl .xlsx emas yoki buzilgan")
    target = {i: t for i, t in re.findall(r'<Relationship [^>]*Id="([^"]+)"[^>]*Target="([^"]+)"', rels)}
    target.update({i: t for t, i in re.findall(r'<Relationship [^>]*Target="([^"]+)"[^>]*Id="([^"]+)"', rels)})
    out = {}
    for tag in re.findall(r"<sheet [^>]*/>", wb):
        nm = html.unescape((re.search(r'name="([^"]*)"', tag) or [None, ""])[1])
        rid = (re.search(r'r:id="([^"]*)"', tag) or [None, ""])[1]
        path = target.get(rid, "")
        path = path.lstrip("/") if path.startswith("/") else "xl/" + path
        if path not in names:
            continue
        x = z.read(path).decode("utf-8")
        rows = []
        for body in re.findall(r"<row[^>]*>(.*?)</row>", x, re.S):
            d = {}
            for col, attrs, inner in re.findall(r'<c r="([A-Z]+)\d+"([^>]*?)(?:/>|>(.*?)</c>)', body, re.S):
                v = re.search(r"<v>(.*?)</v>", inner or "")
                t = re.search(r't="(\w+)"', attrs)
                val = html.unescape(v.group(1)) if v else html.unescape("".join(re.findall(r"<t[^>]*>(.*?)</t>", inner or "")))
                if t and t.group(1) == "s" and v:
                    val = ss[int(val)] if int(val) < len(ss) else ""
                d[col] = val.strip()
            rows.append(d)
        out[nm] = rows
    return out
