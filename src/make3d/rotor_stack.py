"""Build a counted axial wheel stack and its conceptual stationary assembly."""
import base64
import json
import math
from pathlib import Path

from .cad import MAX_SOLIDS, _export_validated, export_cad, validate_cad
from .rotating_machines import _Layout, _seated_airfoil
from .sketch import prepare_image
from .stack_support import add_stack_support, check_stack_support, needs_sections


FAMILY = "gas_turbine_rotor"
LABEL = "燃气轮机转子"
DIMENSIONS = {"length": 960.0, "outer_diameter": 600.0, "shaft_diameter": 151.0, "port_diameter": None}


def _disk_profile(shaft, wheel_radius, half_width):
    def face(sign):
        return [[fraction*wheel_radius, sign*depth*half_width]
                for fraction, depth in ((.71, 1), (.75, .85), (.78, .40), (.86, .35),
                                        (.885, .42), (.91, .93), (.96, 1), (1, 1))]

    return [[shaft, -half_width], *face(-1), *reversed(face(1)), [shaft, half_width]]


def _end_fittings(layout, rows):
    shaft, length = layout.shaft, layout.length
    metal = [.50, .53, .57, 1]
    silver = [.68, .71, .74, 1]
    dark = [.30, .32, .35, 1]
    first, last_core, aft = rows[0], rows[-2], rows[-1]
    face = first["station_mm"] - first["half_width_mm"]
    root = first["root_radius_mm"]
    layout.add("front_shaft_retainer", "前轴端阶梯压环", "revolve",
               {"profile": [[shaft, .02*face], [.635*root, .02*face], [.65*root, .17*face],
                            [.65*root, .62*face], [.715*root, .68*face], [.715*root, face],
                            [shaft, face]], "angle": 360}, 0, metal, rotating=True)
    layout.tube("front_lock_ring", "前端锁紧环", .84*root, .715*root, .56*face, .39*face,
                silver, rotating=True)
    layout.add("front_lock_heads", "前端环紧固件", "cylinder_row",
               {"orbit_radius": .774*root, "radius": .042*root, "height": .25*face, "count": 24},
               .31*face, dark, rotating=True)
    root = aft["root_radius_mm"]
    start = last_core["station_mm"] + last_core["half_width_mm"]
    end = aft["station_mm"] - aft["half_width_mm"]
    width = end - start
    outside = min(.68*root, .93*last_core["root_radius_mm"])
    contour = [(1, 0), (1, .05), (.93, .065), (.93, .17), (.87, .19), (.87, .60),
               (.91, .62), (.91, .69), (.94, .69), (.94, .72), (.88, .72), (.88, .9), (1, .94), (1, 1)]
    layout.add("aft_interstage_sleeve", "后段阶梯轴套", "revolve",
               {"profile": [[shaft, 0], *[[fraction*outside, u*width] for fraction, u in contour],
                            [shaft, width]], "angle": 360}, start, dark, rotating=True)
    layout.tube("aft_lock_ring", "尾排轮盘压环", .82*root, .68*root, end-.068*width, .066*width,
                metal, rotating=True)
    layout.add("aft_lock_heads", "尾排压环紧固件", "cylinder_row",
               {"orbit_radius": .75*root, "radius": .036*root, "height": .029*width, "count": 36},
               end-.097*width, silver, rotating=True)
    journal = aft["station_mm"] + aft["half_width_mm"]
    layout.tube("rear_shaft_retainer", "后轴端环", .69*root, shaft, journal, .83*(length-journal),
                metal, rotating=True)


def compile_rotor_stack(rotor_rows, *, image_path=None):
    """Keep the annotated wheel count and optionally fit a tapered, separated stack."""
    count_annotated = rotor_rows is not None
    if not count_annotated:
        rotor_rows = 12
    if type(rotor_rows) is not int or not 2 <= rotor_rows <= 32:
        raise ValueError("裸露转子叠层需有 2 至 32 道可识别的轴向轮盘。")
    from .rotor_silhouette import stack_proportions
    trace = stack_proportions(image_path)
    dimensions = dict(DIMENSIONS)
    if trace:
        dimensions["length"] = dimensions["outer_diameter"]*trace["length_diameter_ratio"]
    layout = _Layout(dimensions)
    length, radius, shaft = layout.length, layout.radius, layout.shaft
    layout.add("main_shaft", "贯通主轴", "cylinder", {"radius": shaft, "height": length},
               0, [.33, .36, .40, 1], rotating=True)
    end = trace["compressor_end_fraction"] if trace else .689
    front = 1 if trace else .973
    neck = trace["last_compressor_radius_fraction"] if trace else .662
    rear = trace["aft_wheel_radius_fraction"] if trace else 1
    progress = [i/max(1, rotor_rows-2) for i in range(rotor_rows-1)]
    # Modestly compress the pitch as the axial compressor annulus contracts.
    positions = [(.064+(end-.064)*u*(1.13-.13*u))*length for u in progress] + [.939*length]
    aft_count = 76
    target = [36 + 2*round(6*u) for u in progress]
    budget = MAX_SOLIDS - rotor_rows - aft_count - 68
    reduction = min(1, budget/sum(target))
    counts = [int(n*reduction/2)*2 for n in target]+[aft_count]

    stations = []
    for index, (axial, blade_count) in enumerate(zip(positions, counts)):
        aft = index == rotor_rows-1
        u = 1 if aft else progress[index]
        tip = radius * (rear if aft else front-(front-neck)*u**.93)
        root = tip*.65 if aft else radius*(.52+.017*u)
        pitch = min(abs(axial-positions[n]) for n in (index-1, index+1) if 0 <= n < rotor_rows)
        angles = (-34, -57) if aft else (39+8*u, 65+3*u)
        axial_chord = min(.82*pitch, (.044 if aft else .059)*length, .145*radius)
        chord = min(axial_chord/math.cos(math.radians(angles[0])), 2.12*math.tau*root/blade_count)
        half_width = .556*chord*math.cos(math.radians(angles[0]))
        label = f"stack_rotor_{index+1:02d}"
        layout.add(label+"_disc", f"第 {index+1} 道独立轮盘", "revolve",
                   {"profile": _disk_profile(shaft, root, half_width), "angle": 360},
                   axial, [.42, .45, .49, 1], rotating=True)
        # A different circumferential phase per wheel avoids aligned through-slots.
        phase = 360/blade_count*((index*.38196601125) % 1)
        params, cuts = _seated_airfoil(
            root, tip, chord, chord*(.84 if aft else 1.29-.16*u), angles,
            chord*(.08 if aft else .09-.04*u), (tip-root)*(-.08 if aft else .20-.08*u),
            blade_count, camber=-.102 if aft else .078-.012*u, thickness=.112 if aft else .095)
        layout.add(label+"_blades", f"第 {index+1} 道动叶", "airfoil_blade_row",
                   params, axial, [.68, .70, .73, 1] if index % 2 == 0 else [.60, .63, .66, 1],
                   rotating=True, rotation=(0, 0, phase), cuts=cuts)
        stations.append({"row": index+1, "station_mm": axial, "root_radius_mm": root, "tip_radius_mm": tip,
                         "half_width_mm": half_width, "phase_deg": phase,
                         "blade_count": blade_count, "components": [label+"_disc", label+"_blades"]})
    _end_fittings(layout, stations)

    observations = ["输入按具有共轴轮盘和密集动叶的裸露转子叠层处理。"]
    if count_annotated:
        observations.insert(0, f"图中文字给出 {rotor_rows} 道转子轮排。")
    assumptions = ["长度、外径、轴径及轴向站位采用概念比例。单张透视输入缺少可核实的实际比例尺。",
                   "逐道保留独立轮盘和动叶。每道叶片数量、弦长、扭转、轮盘剖面和接合方式为几何假设。",
                   "装配范围为可见轴及轮盘叠层。实际压力级归属、轴承、转速和接合结构待工程资料确认。"]
    if not count_annotated:
        assumptions.append("草图暂无可读轮排数量，以 12 道轮排展示结构。")
    spec = validate_cad({"name": f"Gas_Turbine_Rotor_{rotor_rows}_Rows", "units": "mm",
                         "parts": layout.parts, "assumptions": assumptions})
    reports = {"schema_version": 1, "family": FAMILY, "family_label": LABEL,
               "dimensions_mm": dimensions, "counts": {"rotor_rows": rotor_rows},
               "components": layout.components, "observations": observations, "assumptions": assumptions,
               "parameter_basis": {"dimensions_mm": {key: "template" if value is not None else "not_applicable"
                                                       for key, value in DIMENSIONS.items()},
                                   "counts": {"rotor_rows": "annotation" if count_annotated else "template"}},
               "stations": stations, "engineering_design_verified": False}
    if trace:
        reports["projected_outline"] = trace
        reports["parameter_basis"]["dimensions_mm"]["length"] = "projected_ratio_with_nominal_diameter"
        observations.append("已从投影视图提取前轮、末级收缩段和分离尾轮的相对直径及位置，透视修正采用概念假设。")
    return spec, reports


def _check_stack(built, stations):
    by_group = {group: [] for station in stations for group in station["components"]}
    for part in built:
        if part.group in by_group:
            by_group[part.group].append(part)
    envelopes = []
    seated_rows = 0
    for station in stations:
        disc_name, blade_name = station["components"]
        discs, blades = by_group[disc_name], by_group[blade_name]
        if len(discs) != 1 or len(blades) != station["blade_count"]:
            raise ValueError("转子轮排的轮盘或叶片实体数量与建模记录不符。")
        disc = discs[0].shape
        blade = blades[0].shape
        if disc.distance(blade) > 1e-4 or disc.intersect(blade).Volume() > 1e-5:
            raise ValueError(f"第 {station['row']} 道的叶根与轮盘缺少装配接触。")
        if blade.distance(blades[1].shape) < 1e-4:
            raise ValueError(f"第 {station['row']} 道周向相邻动叶存在干涉。")
        seated_rows += 1
        # Rotation about Z preserves the axial bounds of all copies.
        bounds = [disc.BoundingBox(), blade.BoundingBox()]
        envelopes.append((min(box.zmin for box in bounds), max(box.zmax for box in bounds)))
    minimum = min(after[0] - before[1] for before, after in zip(envelopes, envelopes[1:]))
    if minimum <= 1e-5:
        raise ValueError("相邻转子轮排的轴向包络交叠。")
    return {"axial_wheel_rows_verified": len(envelopes), "wheel_rows_with_root_seat": seated_rows,
            "minimum_axial_row_envelope_gap_mm": minimum, "adjacent_blade_pairs_checked": seated_rows,
            "scope": "B-rep axial separation, cylindrical root contact and adjacent blade clearance"}


def _save_json(path, content):
    path.write_text(json.dumps(content, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")


def build_rotor_stack_sketch(image_path, out, *, rotor_rows, progress=None):
    """Export the rotor, casing, guide vanes and verified support routes."""
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    notify = progress or (lambda message: None)
    encoded, image = prepare_image(image_path)
    schematic = out / "machine-input.png"
    schematic.write_bytes(base64.b64decode(encoded))
    try:
        rotor, machine = compile_rotor_stack(rotor_rows, image_path=schematic)
        row_count = machine["counts"]["rotor_rows"]
        spec, sections, details = add_stack_support(rotor, machine)
        notify(f"正在构建 {row_count} 道轮盘、级间静叶、机匣和前后轴承支承")

        def validate_parts(parts):
            rotating = _check_stack(parts, machine["stations"])
            stationary = check_stack_support(parts, machine)
            machine["load_paths"] = stationary["load_paths"]
            return {**rotating, **stationary}

        if needs_sections(spec["parts"]):
            files = _export_validated(spec, out / "model", part_steps=True,
                                      parts_validator=validate_parts, sections=sections,
                                      details=details, progress=progress)
        else:
            files = export_cad(spec, out / "model", part_steps=True, parts_validator=validate_parts)
        validation = json.loads(Path(files["report"]).read_text(encoding="utf-8"))
        machine["geometry_verification"] = validation["assembly_geometry"]
        # A reused checked CAD snapshot returns its recorded evidence without
        # invoking the validator again.
        machine["load_paths"] = machine["geometry_verification"]["load_paths"]
        if len(machine["load_paths"]) != 2 or any(not route["connected"] for route in machine["load_paths"]):
            raise ValueError("导出结果缺少前后支承的真实接触证据。")
        machine["source_image_sha256"] = image["original_sha256"]
        recipe = out / "machine-recipe.json"
        report = out / "machine-report.json"
        receipt = out / "sketch-receipt.json"
        _save_json(recipe, {"family": FAMILY, "counts": {"rotor_rows": row_count},
                            "count_basis": machine["parameter_basis"]["counts"]["rotor_rows"],
                            "dimensional_annotations_mm": None, "source_image_sha256": image["original_sha256"]})
        _save_json(report, machine)
        result = {"status": "complete", "workflow": "rotating_machine", "input": str(schematic),
                  "image": image, "machine": machine, "spec": spec, "receipt": str(receipt),
                  "files": {**files, "machine_input": str(schematic), "machine_recipe": str(recipe),
                            "machine_report": str(report)}, "concept_only": True, "weights_updated": False,
                  "metrics": {"source": "local-rotor-stack-and-bounded-cad",
                              "interpretation": ("草图注记确定轴向轮数，静叶、机匣及支承按装配空间补形。" if rotor_rows is not None
                                                 else "按概念轮数构建转、静子和支承装配。"),
                              "observed_features": machine["observations"]}}
        _save_json(receipt, result)
        return result
    except Exception as error:
        _save_json(out / "sketch-failure.json", {"status": "failed", "workflow": "rotating_machine",
                                              "family": FAMILY, "error": str(error), "image": image})
        raise
