from io import BytesIO
from zipfile import ZipFile

import pytest

from make3d.inspection_excel import inspection_workbook


HEADER = "图号,实体,零件名称,图版,气泡号,类型,检验特性,单位,公称值,下限,上限,实测值,状态,检具,备注,批次,检验员,记录时间,AI或规则建议,复核提示".split(",")


def sample(status="待检", code="0014"):
    return [code, "main_shaft", "主轴 & 轴颈", "01", 1, "尺寸", "外径", "mm", 50, 49.98,
            50.01, None, status, "千分尺", "=1+1", "0012", "张三", "2026-12-15T09:00:00+08:00",
            "外径千分尺", "换向复测，复核轴向位置与椭圆度。" * 4]


def test_no_formula_or_external_relationships():
    row = sample()
    row[6] = "</t></is></c><f>x</f>&\x19"
    row[13:17] = ["+1", "=1+1", "-1", "@SUM(A1)"]
    data = inspection_workbook([HEADER, row])
    with ZipFile(BytesIO(data)) as archive:
        assert archive.testzip() is None
        assert all(b'TargetMode="External"' not in archive.read(p) for p in archive.namelist())
        xml = archive.read("xl/worksheets/sheet1.xml")
        assert b"<f>" not in xml and b"&lt;f&gt;" in xml
        assert b'inlineStr' in xml and b"\x19" not in xml


def test_single_part_excel_reader():
    openpyxl = pytest.importorskip("openpyxl")
    row = sample()
    sheet = openpyxl.load_workbook(BytesIO(inspection_workbook([HEADER, row]))).active
    assert sheet.title == "气泡检验表"
    assert sheet.freeze_panes == "A2"
    assert sheet.auto_filter.ref == "A1:T2"
    assert list(sheet.values) == [tuple(HEADER), tuple(row)]
    assert sheet["O2"].data_type == "s" and sheet["O2"].value == "=1+1"
    assert sheet["I2"].data_type == "n" and sheet["L2"].value is None
    assert sheet["T2"].alignment.wrap_text and sheet.column_dimensions["T"].width >= 35
    assert sheet.row_dimensions[2].height > sheet.row_dimensions[1].height


def test_whole_machine_excel_reader():
    openpyxl = pytest.importorskip("openpyxl")
    states = ["合格", "不合格", "待复核", "待检", "待核定"]
    rows = [HEADER] + [sample(s, str(n).zfill(4)) for n, s in enumerate(states)]
    rows[1][11], rows[2][11] = 50.01, 0
    sheet = openpyxl.load_workbook(BytesIO(inspection_workbook(rows))).active
    assert sheet.auto_filter.ref == "A1:T6"
    assert [cell.value for cell in sheet["M"][1:]] == states
    assert len({cell.fill.fgColor.rgb for cell in sheet["M"][1:]}) == len(states)
    assert sheet["A2"].value == "0000" and sheet["A6"].value == "0004"
    assert sheet["L2"].value == 50.01 and sheet["L3"].value == 0


@pytest.mark.parametrize("rows", [[], [HEADER, ["x"]], [HEADER, sample()[:-1] + [float("nan")]]])
def test_invalid_rows(rows):
    with pytest.raises(ValueError):
        inspection_workbook(rows)
