#!/usr/bin/env python3
"""Create an image-embedded annotation workbook with only Python stdlib."""
import argparse
import json
import posixpath
import re
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr


NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
NS_DRAW = "http://schemas.openxmlformats.org/drawingml/2006/main"
NS_XDR = "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"


def cell_ref(col, row):
    out = ""
    while col:
        col, rem = divmod(col - 1, 26)
        out = chr(65 + rem) + out
    return f"{out}{row}"


def inline_cell(ref, value, style=None):
    if value is None:
        value = ""
    text = escape(str(value))
    s = f' s="{style}"' if style is not None else ""
    return f'<c r="{ref}" t="inlineStr"{s}><is><t xml:space="preserve">{text}</t></is></c>'


def formula_cell(ref, formula, style=None):
    s = f' s="{style}"' if style is not None else ""
    return f'<c r="{ref}"{s}><f>{escape(formula)}</f><v></v></c>'


def hyperlink(ref, rid):
    return f'<hyperlink ref="{ref}" r:id="{rid}"/>'


def rel(rid, typ, target, target_mode=None):
    mode = f' TargetMode="{target_mode}"' if target_mode else ""
    return f'<Relationship Id="{rid}" Type="{typ}" Target="{escape(target)}"{mode}/>'


def col_letter(num):
    return cell_ref(num, 1)[:-1]


def build_sheet(items, media_names, image_rel_ids, hyperlink_rel_ids):
    headers = [
        "图片", "series_id", "车系", "specid", "车款", "color_id", "pic_id",
        "图库顺序", "图库页", "缩略图URL", "原图URL", "详情页", "机位",
        "排位", "腿托状态", "零重力状态", "置信度", "标注备注",
    ]
    rows = [f'<row r="1" ht="28" customHeight="1">' + "".join(
        inline_cell(cell_ref(i + 1, 1), h, 1) for i, h in enumerate(headers)
    ) + "</row>"]
    hyperlinks = []
    for idx, item in enumerate(items, 2):
        cells = [
            inline_cell(cell_ref(1, idx), ""),
            inline_cell(cell_ref(2, idx), item.get("series_id", "")),
            inline_cell(cell_ref(3, idx), "理想L9"),
            inline_cell(cell_ref(4, idx), item.get("specid", "")),
            inline_cell(cell_ref(5, idx), item.get("spec_name", "")),
            inline_cell(cell_ref(6, idx), item.get("color_id", "")),
            inline_cell(cell_ref(7, idx), item.get("picid", "")),
            inline_cell(cell_ref(8, idx), item.get("gallery_order", "")),
            inline_cell(cell_ref(9, idx), item.get("gallery_page", "")),
            inline_cell(cell_ref(10, idx), item.get("thumb", "")),
            inline_cell(cell_ref(11, idx), item.get("original", "")),
            inline_cell(cell_ref(12, idx), item.get("detail_url", "")),
            inline_cell(cell_ref(13, idx), "待人工"),
            inline_cell(cell_ref(14, idx), "待人工"),
            inline_cell(cell_ref(15, idx), "待人工"),
            inline_cell(cell_ref(16, idx), "待人工"),
            inline_cell(cell_ref(17, idx), ""),
            inline_cell(cell_ref(18, idx), ""),
        ]
        rows.append(f'<row r="{idx}" ht="110" customHeight="1">' + "".join(cells) + "</row>")
        # External links are preserved as clickable links without displaying long URLs in the grid.
        hyperlinks.append(hyperlink(cell_ref(10, idx), hyperlink_rel_ids[(idx - 2, "thumb")]))
        hyperlinks.append(hyperlink(cell_ref(11, idx), hyperlink_rel_ids[(idx - 2, "original")]))
        hyperlinks.append(hyperlink(cell_ref(12, idx), hyperlink_rel_ids[(idx - 2, "detail")]))
    cols = [
        (1, 1, 24), (2, 2, 12), (3, 3, 12), (4, 4, 12), (5, 5, 34),
        (6, 6, 12), (7, 7, 13), (8, 9, 12), (10, 12, 18), (13, 16, 16),
        (17, 18, 24),
    ]
    col_xml = "".join(f'<col min="{a}" max="{b}" width="{w}" customWidth="1"/>' for a, b, w in cols)
    return f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<worksheet xmlns="{NS_MAIN}" xmlns:r="{NS_REL}">
<sheetPr><pageSetUpPr fitToPage="1"/></sheetPr>
<dimension ref="A1:R{len(items)+1}"/><sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/><selection pane="bottomLeft" activeCell="A2" sqref="A2"/></sheetView></sheetViews>
<sheetFormatPr defaultRowHeight="18"/><cols>{col_xml}</cols><sheetData>{''.join(rows)}</sheetData>
<hyperlinks>{''.join(hyperlinks)}</hyperlinks><autoFilter ref="A1:R{len(items)+1}"/><drawing r:id="rId1"/>
</worksheet>'''


def build_drawing(items, media_names, image_rel_ids):
    anchors = []
    for i, _ in enumerate(items):
        row = i + 1  # zero-based row; Excel row 2 is first data row
        rid = image_rel_ids[i]
        width_emu = 1524000  # 160 px at 96 dpi
        height_emu = 1143000  # 120 px at 96 dpi
        anchors.append(f'''<oneCellAnchor>
<from><col>0</col><colOff>76200</colOff><row>{row}</row><rowOff>76200</rowOff></from>
<ext cx="{width_emu}" cy="{height_emu}"/>
<pic><nvPicPr><cNvPr id="{i+1}" name="{escape(media_names[i])}"/><cNvPicPr/></nvPicPr>
<blipFill><a:blip xmlns:a="{NS_DRAW}" r:embed="{rid}"/><a:stretch xmlns:a="{NS_DRAW}"><a:fillRect/></a:stretch></blipFill>
<spPr><a:xfrm xmlns:a="{NS_DRAW}"><a:off x="0" y="0"/><a:ext cx="{width_emu}" cy="{height_emu}"/></a:xfrm><a:prstGeom xmlns:a="{NS_DRAW}" prst="rect"><a:avLst/></a:prstGeom></spPr></pic><clientData/></oneCellAnchor>''')
    return f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<xdr:wsDr xmlns:xdr="{NS_XDR}" xmlns:a="{NS_DRAW}" xmlns:r="{NS_REL}">{''.join(anchors)}</xdr:wsDr>'''


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("manifest", type=Path)
    ap.add_argument("--images", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    doc = json.loads(args.manifest.read_text(encoding="utf-8"))
    items = doc.get("images", [])
    selected = []
    for item in items:
        p = Path(item.get("local_path") or "")
        if not p.is_file():
            p = args.images / f'{item["picid"]}.jpg'
        if p.is_file():
            item = dict(item)
            item["_path"] = p
            selected.append(item)
    if not selected:
        raise SystemExit("no local images found")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    media_names = [f"image{i+1}.jpg" for i in range(len(selected))]
    img_rids = [f"rId{i+1}" for i in range(len(selected))]
    # Hyperlink ids start after the image relationships in drawing rels, but are sheet rels.
    link_ids = {(i, kind): f"rId{i*3+j+1}" for i in range(len(selected)) for j, kind in enumerate(("thumb", "original", "detail"))}
    drawing_rid = f"rId{len(selected) * 3 + 1}"
    sheet = build_sheet(selected, media_names, img_rids, link_ids)
    drawing = build_drawing(selected, media_names, img_rids)

    sheet_rels = []
    for i in range(len(selected)):
        for j, kind in enumerate(("thumb", "original", "detail")):
            url = selected[i][{"thumb": "thumb", "original": "original", "detail": "detail_url"}[kind]]
            sheet_rels.append(rel(link_ids[(i, kind)], "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink", url, "External"))
    sheet_rels.append(rel(drawing_rid, "http://schemas.openxmlformats.org/officeDocument/2006/relationships/drawing", "../drawings/drawing1.xml"))
    sheet = sheet.replace('r:id="rId1"/><autoFilter', f'r:id="{drawing_rid}"/><autoFilter')
    drawing_rels = [rel(rid, "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image", f"../media/{name}") for rid, name in zip(img_rids, media_names)]
    workbook = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?><workbook xmlns="{NS_MAIN}" xmlns:r="{NS_REL}"><sheets><sheet name="图片标注" sheetId="1" r:id="rId1"/><sheet name="填写说明" sheetId="2" r:id="rId2"/></sheets></workbook>'''
    instructions = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?><worksheet xmlns="{NS_MAIN}"><sheetData>
<row r="1"><c r="A1" t="inlineStr"><is><t>汽车之家座椅图片人工标注</t></is></c></row>
<row r="2"><c r="A2" t="inlineStr"><is><t>来源</t></is></c><c r="B2" t="inlineStr"><is><t>汽车之家图库 cat=3；本文件只包含上游提取的本地缩略图</t></is></c></row>
<row r="3"><c r="A3" t="inlineStr"><is><t>标注原则</t></is></c><c r="B3" t="inlineStr"><is><t>不确定时填写“待人工”或“未见”，不要依据配置表猜测图片状态</t></is></c></row>
<row r="4"><c r="A4" t="inlineStr"><is><t>机位</t></is></c><c r="B4" t="inlineStr"><is><t>前排全览、前排3/4斜侧、主驾局部、副驾局部、二排全景、三排全景、尾门向前、座椅功能特写、待人工</t></is></c></row>
<row r="5"><c r="A5" t="inlineStr"><is><t>排位</t></is></c><c r="B5" t="inlineStr"><is><t>主驾、副驾、二排、三排、多排混合、未知、待人工</t></is></c></row>
<row r="6"><c r="A6" t="inlineStr"><is><t>腿托状态</t></is></c><c r="B6" t="inlineStr"><is><t>展开、收起、未见、不适用、配置与图像矛盾、待人工</t></is></c></row>
<row r="7"><c r="A7" t="inlineStr"><is><t>零重力状态</t></is></c><c r="B7" t="inlineStr"><is><t>呈现、未呈现、只见功能线索、未见、不适用、配置与图像矛盾、待人工</t></is></c></row>
<row r="8"><c r="A8" t="inlineStr"><is><t>样本数量</t></is><c r="B8" t="inlineStr"><is><t>{len(selected)}</t></is></c></row>
</sheetData></worksheet>'''
    wb_rels = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="{NS_PKG}">{rel("rId1", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet", "worksheets/sheet1.xml")}{rel("rId2", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet", "worksheets/sheet2.xml")}</Relationships>'''
    root_rels = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="{NS_PKG}">{rel("rId1", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument", "xl/workbook.xml")}</Relationships>'''
    content = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Default Extension="jpg" ContentType="image/jpeg"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/><Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/><Override PartName="/xl/drawings/drawing1.xml" ContentType="application/vnd.openxmlformats-officedocument.drawing+xml"/></Types>'''
    styles = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?><styleSheet xmlns="{NS_MAIN}"><fonts count="2"><font><sz val="11"/><color rgb="000000"/><name val="Arial"/></font><font><b/><sz val="11"/><color rgb="FFFFFF"/><name val="Arial"/></font></fonts><fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="solid"><fgColor rgb="1F4E78"/><bgColor indexed="64"/></patternFill></fill></fills><borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders><cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/><xf numFmtId="0" fontId="1" fillId="1" borderId="0" applyFont="1" applyFill="1"/></cellXfs></styleSheet>'''
    # Add style relationship and the missing styles content type.
    content = content.replace('</Types>', '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>')
    wb_rels = wb_rels.replace('</Relationships>', rel("rId3", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles", "styles.xml") + '</Relationships>')
    with zipfile.ZipFile(args.out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content)
        z.writestr("_rels/.rels", root_rels)
        z.writestr("xl/workbook.xml", workbook)
        z.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        z.writestr("xl/styles.xml", styles)
        z.writestr("xl/worksheets/sheet1.xml", sheet)
        z.writestr("xl/worksheets/sheet2.xml", instructions)
        z.writestr("xl/worksheets/_rels/sheet1.xml.rels", f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="{NS_PKG}">{"".join(sheet_rels)}</Relationships>')
        z.writestr("xl/drawings/drawing1.xml", drawing)
        z.writestr("xl/drawings/_rels/drawing1.xml.rels", f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="{NS_PKG}">{"".join(drawing_rels)}</Relationships>')
        for item, name in zip(selected, media_names):
            z.write(item["_path"], f"xl/media/{name}")
    print(f"wrote={args.out} images_embedded={len(selected)}")


if __name__ == "__main__":
    main()
