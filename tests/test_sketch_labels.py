"""The OCR bridge is optional. Exercise its boundary without depending on local languages."""

import io
import subprocess

import pytest
from PIL import Image, ImageDraw

from make3d import sketch_labels as labels


def _sample(tmp_path):
    image = Image.new("RGB", (320, 240), "#204060")
    draw = ImageDraw.Draw(image)
    draw.text((30, 20), "COMPRESSOR TURBINE", fill="#ff8822")
    path = tmp_path / "name $(not_code) & quote'.png"
    image.save(path)
    return path


def test_ocr_uses_only_static_command_and_stdin(tmp_path, monkeypatch):
    path = _sample(tmp_path)
    monkeypatch.setattr(labels, "_powershell", lambda: "powershell.exe")

    def run(args, **opts):
        assert args[-1] == labels._OCR
        assert str(path) not in " ".join(args)
        assert not opts.get("shell")
        assert 0 < opts["timeout"] <= labels._OCR_TIMEOUT
        with Image.open(io.BytesIO(opts["input"])) as frame:
            assert frame.format == "PNG"
            assert frame.size == (1280, 1920)
        output = "压 气 机\r\n主 轴\n主轴\nGas Turbine\nGAS TURBINE\nwww.example.com\n"
        return subprocess.CompletedProcess(args, 0, stdout=output.encode("utf-8"))

    monkeypatch.setattr(labels.subprocess, "run", run)
    assert labels.read_labels(path) == "压气机\n主轴\nGas Turbine"


@pytest.mark.parametrize("error", ["timeout", "missing", "disabled"])
def test_ocr_errors_are_nonfatal(tmp_path, monkeypatch, error):
    monkeypatch.setattr(labels, "_powershell", lambda: "powershell.exe")

    def run(args, **opts):
        if error == "timeout":
            raise subprocess.TimeoutExpired(args, opts["timeout"])
        if error == "missing":
            raise FileNotFoundError("unavailable")
        return subprocess.CompletedProcess(args, 1, stdout=b"unexpected output")

    monkeypatch.setattr(labels.subprocess, "run", run)
    assert labels.read_labels(_sample(tmp_path)) == ""


def test_ocr_skips_unsupported_platform_blank_or_broken(tmp_path, monkeypatch):
    monkeypatch.setattr(labels.subprocess, "run", lambda *a, **kw: pytest.fail("unexpected OCR"))
    monkeypatch.setattr(labels, "_powershell", lambda: None)
    assert labels.read_labels(_sample(tmp_path)) == ""
    monkeypatch.setattr(labels, "_powershell", lambda: "powershell.exe")
    path = tmp_path / "blank.png"
    Image.new("L", (640, 480), 255).save(path)
    assert labels.read_labels(path) == ""
    path.write_bytes(b"truncated")
    assert labels.read_labels(path) == ""


def test_ocr_bounds_plain_text():
    text = labels._clean(("\n".join(str(i) + "x" * 300 for i in range(500))).encode())
    assert len(text) <= 4096 and all(len(line) <= 256 for line in text.splitlines())
