"""Optional local WinRT OCR for sketch annotations. No network or model download."""

import io
import os
from pathlib import Path
import re
import subprocess
import time
import unicodedata

from .sketch import MAX_IMAGE_BYTES


_OCR_TIMEOUT = 5.0

# Only this constant script is parsed by Windows PowerShell. Filesystem paths,
# pixels and recognized strings never enter the command. Raw PNG arrives on stdin.
_OCR = r"""
$ErrorActionPreference='Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$async = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
  $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and
  $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation' + [char]96 + '1'
} | Select-Object -First 1
function Wait-WinRTResult ($op, [Type]$type) {
  $task=$async.MakeGenericMethod($type).Invoke($null,@($op))
  $task.GetAwaiter().GetResult()
}
$ocr=[Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$decoder=[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$bitmap=[Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$result=[Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime]
$ms=[System.IO.MemoryStream]::new()
[Console]::OpenStandardInput().CopyTo($ms)
$ms.Position=0
$stream=[System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($ms)
$d=Wait-WinRTResult ($decoder::CreateAsync($stream)) $decoder
$b=Wait-WinRTResult ($d.GetSoftwareBitmapAsync()) $bitmap
foreach($lang in $ocr::AvailableRecognizerLanguages){
  if($lang.LanguageTag -notmatch '^(zh|en)(-|$)'){continue}
  $engine=$ocr::TryCreateFromLanguage($lang)
  if(!$engine){continue}
  $data=Wait-WinRTResult ($engine.RecognizeAsync($b)) $result
  foreach($line in $data.Lines){[Console]::WriteLine($line.Text)}
}
"""


def _powershell():
    if os.name != "nt":
        return None
    system = os.environ.get("SystemRoot")
    if not system:
        return None
    exe = Path(system) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    return str(exe) if exe.is_file() else None


def _prepare(path):
    """Two luminance variants in one frame to recover faint text over colored fills."""
    from PIL import Image, ImageOps

    if Path(path).stat().st_size > MAX_IMAGE_BYTES:
        return b""
    with Image.open(path, formats=("PNG", "JPEG", "WEBP", "BMP", "TIFF", "GIF")) as src:
        if min(src.size) < 16 or src.width * src.height > 20_000_000:
            return b""
        image = ImageOps.exif_transpose(src)
        gray = image.convert("L")
        if "A" in image.getbands() or "transparency" in image.info:
            alpha = image.convert("RGBA").getchannel("A")
            gray = Image.composite(gray, Image.new("L", gray.size, 255), alpha)

    # Preserve proportions. Upscale fine labels before boosting local contrast.
    width, height = gray.size
    scale = 1280 / max(width, height)
    size = (max(1, round(width * scale)), max(1, round(height * scale)))
    gray = gray.resize(size, Image.Resampling.LANCZOS)
    edges = gray.resize((32, 32))
    rim = [edges.getpixel((x, y)) for x in range(32) for y in (0, 31)]
    rim += [edges.getpixel((x, y)) for y in range(32) for x in (0, 31)]
    bg = sorted(rim)[len(rim) // 2]
    base = ImageOps.invert(gray) if bg < 128 else gray
    normal = ImageOps.autocontrast(base, cutoff=2)
    if normal.getextrema()[0] == normal.getextrema()[1]:
        return b""
    # A second pass with stronger contrast can make compressed annotations legible.
    threshold = min(235, (255-bg if bg < 128 else bg) - 10)
    boosted = base.point(lambda v: 255 - (threshold-v) * 5)
    sheet = Image.new("L", (gray.width, 2 * gray.height), 255)
    sheet.paste(normal, (0, 0))
    sheet.paste(boosted, (0, gray.height))
    buf = io.BytesIO()
    sheet.save(buf, format="PNG", compress_level=1)
    return buf.getvalue()


def _clean(output):
    text = unicodedata.normalize("NFKC", output[:65536].decode("utf-8", errors="replace"))
    lines = {}
    for line in text.splitlines():
        line = " ".join(line.split())
        line = re.sub(r"(?<=[\u3400-\u9fff]) (?=[\u3400-\u9fff])", "", line)
        if len(line) < 2 or re.search(r"https?://|www[.\w-]*\.", line, re.I):
            continue
        lines.setdefault(line.casefold(), line[:256])
    return "\n".join(lines.values())[:4096]


def read_labels(path) -> str:
    """Return untrusted label text as a hint, or an empty string on any OCR failure."""
    deadline = time.monotonic() + _OCR_TIMEOUT
    try:
        exe = _powershell()
        if not exe:
            return ""
        png = _prepare(path)
        remaining = deadline - time.monotonic()
        if not png or remaining <= 0:
            return ""
        proc = subprocess.run(
            [exe, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", _OCR],
            input=png, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=remaining,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False,
        )
        return _clean(proc.stdout) if proc.returncode == 0 else ""
    except Exception:
        # Windows OCR and Pillow are optional. Keep the geometry route available.
        return ""
