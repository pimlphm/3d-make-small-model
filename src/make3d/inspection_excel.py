"""Small in-memory OOXML writer for one sheet or an entire inspection run."""
import io
import math
import re
import unicodedata
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile


_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PACKAGE = "http://schemas.openxmlformats.org/package/2006/relationships"
_TYPES = "application/vnd.openxmlformats-officedocument.spreadsheetml"
_WIDTHS = (21, 24, 24, 18, 11, 13, 38, 9, 14, 14, 14, 14, 13, 25, 32, 18, 16, 29, 28, 46)
_COLORS = {"合格": "D8F3E4", "不合格": "FFD8D7", "待检": "DDEBFF", "待核定": "FFF0C2", "待复核": "EAE1FF"}
_STATUS_STYLE = {name: index for index, name in enumerate(_COLORS, 4)}
_INVALID_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def _styles():
    fills = ['<fill><patternFill patternType="none"/></fill>',
             '<fill><patternFill patternType="gray125"/></fill>']
    for color in ("183A57", "F0F6FA", *_COLORS.values()):
        fills.append('<fill><patternFill patternType="solid">'
                     f'<fgColor rgb="FF{color}"/><bgColor indexed="64"/></patternFill></fill>')

    def style(fill, font=0, align="general"):
        return (f'<xf numFmtId="0" fontId="{font}" fillId="{fill}" borderId="0" xfId="0" '
                'applyFont="1" applyFill="1" applyAlignment="1">'
                f'<alignment horizontal="{align}" vertical="center" wrapText="1"/></xf>')

    formats = ['<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>',
               style(2, 1, "center"), style(0), style(3)]
    formats.extend(style(i, 2, "center") for i in range(4, len(fills)))
    return (f'<styleSheet xmlns="{_MAIN}"><fonts count="3">'
            '<font><name val="Microsoft YaHei"/><sz val="10"/><color rgb="FF20394F"/></font>'
            '<font><b/><name val="Microsoft YaHei"/><sz val="10"/><color rgb="FFFFFFFF"/></font>'
            '<font><b/><name val="Microsoft YaHei"/><sz val="10"/><color rgb="FF172B42"/></font>'
            f'</fonts><fills count="{len(fills)}">{"".join(fills)}</fills>'
            '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            f'<cellXfs count="{len(formats)}">{"".join(formats)}</cellXfs>'
            '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')


def _row(index, values):
    if len(values) != len(_WIDTHS):
        raise ValueError("检验报表行须包含 20 列。")
    cells, lines = [], 1
    for column, (value, width) in enumerate(zip(values, _WIDTHS)):
        style = 1 if index == 1 else 2 + index % 2
        if column == 12 and index > 1:
            style = _STATUS_STYLE.get(value, style)
        ref = f'{chr(65+column)}{index}'
        cell = f'<c r="{ref}" s="{style}"'
        if value is None or value == "":
            cells.append(cell + '/>')
        elif type(value) in (int, float):
            if not math.isfinite(value):
                raise ValueError("检验数值必须为有限数。")
            cells.append(cell + f' t="n"><v>{value}</v></c>')
        else:
            # Text stays text, including leading =, +, -, @ and leading zeros.
            text = _INVALID_XML.sub("\ufffd", str(value))
            if len(text) > 32767:
                raise ValueError("检验文本超过 Excel 单元格长度限制。")
            cells.append(cell + ' t="inlineStr"><is><t xml:space="preserve">'
                         + escape(text) + '</t></is></c>')
            wrapped = 0
            for line in text.split("\n"):
                units = sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in line)
                wrapped += max(1, math.ceil(units / (width - 2)))
            lines = max(lines, wrapped)
    height = 28 if index == 1 else min(405, 9 + 17 * lines)
    return f'<row r="{index}" ht="{height}" customHeight="1">{"".join(cells)}</row>'


def inspection_workbook(rows):
    """Serialize the 20 inspection columns, including the supplied header."""
    if not rows or len(rows) > 1048576:
        raise ValueError("检验报表需包含表头且不超过 Excel 行数限制。")
    output = io.BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as book:
        book.writestr("[Content_Types].xml",
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            f'<Override PartName="/xl/workbook.xml" ContentType="{_TYPES}.sheet.main+xml"/>'
            f'<Override PartName="/xl/styles.xml" ContentType="{_TYPES}.styles+xml"/>'
            f'<Override PartName="/xl/worksheets/sheet1.xml" ContentType="{_TYPES}.worksheet+xml"/></Types>')
        book.writestr("_rels/.rels", f'<Relationships xmlns="{_PACKAGE}">'
            f'<Relationship Id="rId1" Type="{_REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        book.writestr("xl/workbook.xml", f'<workbook xmlns="{_MAIN}" xmlns:r="{_REL}">'
            '<sheets><sheet name="气泡检验表" sheetId="1" r:id="rId1"/></sheets></workbook>')
        book.writestr("xl/_rels/workbook.xml.rels", f'<Relationships xmlns="{_PACKAGE}">'
            f'<Relationship Id="rId1" Type="{_REL}/worksheet" Target="worksheets/sheet1.xml"/>'
            f'<Relationship Id="rId2" Type="{_REL}/styles" Target="styles.xml"/></Relationships>')
        book.writestr("xl/styles.xml", _styles())
        data_range = f"A1:T{len(rows)}"
        cols = "".join(f'<col min="{n}" max="{n}" width="{w}" customWidth="1"/>'
                       for n, w in enumerate(_WIDTHS, 1))
        with book.open("xl/worksheets/sheet1.xml", "w") as stream:
            stream.write((f'<worksheet xmlns="{_MAIN}"><dimension ref="{data_range}"/>'
                '<sheetViews><sheetView showGridLines="0" workbookViewId="0">'
                '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
                '<selection pane="bottomLeft" activeCell="A2" sqref="A2"/></sheetView></sheetViews>'
                f'<cols>{cols}</cols><sheetData>').encode())
            for index, values in enumerate(rows, 1):
                stream.write(_row(index, values).encode())
            stream.write((f'</sheetData><autoFilter ref="{data_range}"/>'
                          '<pageSetup paperSize="8" orientation="landscape"/></worksheet>').encode())
    return output.getvalue()
