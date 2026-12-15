"""Independent analytic artefacts, with no filename hints to the detector."""
import json
import math
from pathlib import Path
import tempfile
import unittest

from PIL import Image, ImageDraw, ImageOps

from make3d.radial_profile import build_radial_sketch, trace_radial_profile, compile_radial_profile


def specimen(path, count=7, *, family="impeller", wire=False, mirror=False, holes=6,
             keyed=True, sweep=28, size=640, bore=46):
    image = Image.new("RGB", (640, 640), "white")
    drawing = ImageDraw.Draw(image)
    center = (295, 316)
    tau = 2*math.pi

    def polar(r, a):
        return round(center[0]+r*math.cos(a)), round(center[1]-r*math.sin(a))

    def disk(xy, r, fill="white"):
        x, y = xy
        drawing.ellipse((x-r, y-r, x+r, y+r), fill=fill, outline="black", width=3)

    def polygon(coords):
        drawing.polygon(coords, fill="white" if wire else "black")
        if wire:
            drawing.line([*coords, coords[0]], fill="black", width=3, joint="curve")

    if family == "impeller":
        border = []
        for i in range(count):
            a = tau*i/count
            for k in range(202):
                side = -1 if k <= 100 else 1
                t = (k if k <= 100 else 201-k)/100
                theta = a + math.radians(sweep)*t**1.4 + side*math.pi/count*(.33+.30*t)
                border.append(polar(67 + 183*t, theta))
                if k == 100:
                    border += [polar(250, theta+tau/count*.63*j/25) for j in range(1, 25)]
            border += [polar(67, a+tau/count*(.165+.67*k/20)) for k in range(1, 20)]
        polygon(border)
        disk(center, 21)
    else:
        if family == "gear":
            border = [polar(radius, tau*(i+offset)/count)
                      for i in range(count) for radius, offset in
                      [(218, -.35), (250, -.2), (250, .2), (218, .35), (218, .5)]]
            polygon(border)
        else:
            disk(center, 250, fill="white" if wire else "black")
        for i in range(holes):
            disk(polar(151, tau*i/holes+.23), 16)
        if bore:
            disk(center, bore)
            if keyed:
                x, y = center
                drawing.rectangle((x-12, y-bore-14, x+12, y), fill="white", outline="black" if wire else None,
                                  width=3)
                if wire:
                    drawing.rectangle((x-9, y-bore+1, x+9, y+2), fill="white")
    if mirror:
        image = ImageOps.mirror(image)
    image.resize((size, size), Image.Resampling.LANCZOS).save(path)
    return path


class RadialProfileTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def trace(self, **kwargs):
        item = trace_radial_profile(specimen(self.root/"shape.png", **kwargs))
        self.assertIsNotNone(item)
        return item

    def test_impellers(self):
        for count, mirror, size in [(3, False, 640), (7, False, 640), (5, True, 320), (12, False, 960)]:
            with self.subTest(count=count):
                p = self.trace(count=count, mirror=mirror, size=size, wire=count==12)
                self.assertEqual(p["family"], "radial_impeller")
                self.assertEqual(p["repeat_count"], count)
                self.assertAlmostEqual(p["sweep_deg"], -28 if mirror else 28, delta=3.)
                self.assertAlmostEqual(p["root_radius_px"]/p["radius_px"], 67/250, delta=.025)
                _, machine = compile_radial_profile(p, outer_diameter_mm=500)
                self.assertEqual(machine["dimensions_mm"]["outer_diameter"], 500)

    def test_keys_and_bolts(self):
        for family, count, wire in [("gear", 16, False), ("gear", 24, True), ("flange", 0, False),
                                    ("flange", 0, True)]:
            with self.subTest(family=family, count=count, wire=wire):
                p = self.trace(family=family, count=count, wire=wire)
                self.assertEqual(p["repeat_count"], count)
                self.assertEqual(p["family"], "spur_gear" if count else "flange_disk")
                self.assertEqual(len(p["bolt_holes_px"]), 6)
                self.assertAlmostEqual(p["bore_radius_px"], 46, delta=3.)
                self.assertAlmostEqual(p["keyway"]["width_px"], 24, delta=4.)
                self.assertAlmostEqual(p["keyway"]["angle_deg"], 90, delta=2.)
                _, machine = compile_radial_profile(p)
                self.assertEqual(machine["scale_status"], "nominal-unscaled")

    def test_abstains(self):
        path = self.root/"blank.png"
        Image.new("RGB", (512, 512), "white").save(path)
        self.assertIsNone(trace_radial_profile(path))
        self.assertIsNone(trace_radial_profile(specimen(path, family="flange", holes=0, keyed=False)))
        self.assertIsNone(trace_radial_profile(specimen(path, family="flange", holes=0, bore=0)))
        self.assertIsNone(trace_radial_profile(specimen(path, count=2)))

    def test_reject_changed_source(self):
        p = self.trace()
        with self.assertRaises(ValueError):
            build_radial_sketch(specimen(self.root/"shape.png", count=9), self.root, profile=p)

    def test_exports(self):
        for family, count in [("impeller", 7), ("gear", 16), ("flange", 0)]:
            with self.subTest(family=family):
                result = build_radial_sketch(specimen(self.root/"shape.png", family=family, count=count),
                                             self.root/family)
                self.assertEqual(json.loads(Path(result["receipt"]).read_text(encoding="utf-8"))["status"],
                                 "complete")
                for key in ("step", "glb", "profile_overlay", "machine_report", "bom", "parts_zip"):
                    self.assertTrue(Path(result["files"][key]).is_file())


if __name__ == "__main__":
    unittest.main()
