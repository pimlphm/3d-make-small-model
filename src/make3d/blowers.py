"""Sheet-metal scroll blower and two-bay cross-flow rotor, dimensions in mm.

The nominal diameter describes the scroll/guide envelope. The tangential
outlet and flanges project beyond it. +Z is the shaft axis. Positive wheel
rotation carries air towards +X at the bottom of the scroll.
"""
import math

from .rotating_machines import (
    _BLADE, _ROTOR, _SHELL, _STATIONARY, _curved_vane, _cylinder_cut,
)


def _scaled(radius, points):
    return [[radius*x, radius*y] for x, y in points]


def _arc(start, end, r0, r1, segments):
    return [[(r0+(r1-r0)*i/segments)*f(start+(end-start)*i/segments)
             for f in (math.cos, math.sin)] for i in range(segments+1)]


def _plate(layout, name, label, path, z, height, color, bore=None):
    cuts = None
    if bore:
        cuts = [_cylinder_cut(bore, 3*height, (0, 0, -height))]
    layout.add(name, label, "extrude", {"polygon": path, "height": height}, z, color, cuts=cuts)


def _scroll(layout, eye):
    """Form a growing scroll and an open rectangular discharge, including cutwater."""
    r, length = layout.radius, layout.length
    start, stop = -5*math.pi/12, 3*math.pi/2
    outer = _arc(start, stop, .770, 1., 56)
    inner = _arc(start, stop, .745, .975, 56)
    exit_x, top = 1.34, outer[0][1]
    outline = outer + [[exit_x, -1.], [exit_x, top]]
    # Fold the sheet around the tongue. Both the inlet and the discharge
    # remain open, with no dummy end cap across the air passage.
    wall = ([[exit_x, top]] + outer + [[exit_x, -1.], [exit_x, -.975]]
            + list(reversed(inner)) + [[.170, top], [.180, top-.025], [exit_x, top-.025]])
    cover = _scaled(r, outline)
    _plate(layout, "inlet_cover", "进风侧板", cover, .160*length, .022*length, _SHELL, eye)
    _plate(layout, "spiral_scroll", "渐扩蜗壳与蜗舌", _scaled(r, wall), .182*length, .334*length, _SHELL)
    _plate(layout, "drive_cover", "传动侧板", cover, .516*length, .022*length, _SHELL,
           layout.shaft + .022*r)
    layout.add("outlet_flange", "矩形出风法兰", "box",
               {"size": [.040*r, (1+top+.080)*r, .422*length]}, .349*length, _STATIONARY,
               x=(exit_x+.020)*r, y=(top-1)*r/2, cuts=[{
                   "operation": "box", "parameters": {"size": [.080*r, (.950+top)*r, .334*length]},
                   "position": [0, 0, 0], "rotation": [0, 0, 0]}])
    # The observed port is the circular intake throat, not the rectangular exit.
    p = layout.port
    nozzle = [[p+.090*r, 0], [p+.035*r, .030*length], [p, .080*length],
              [p, .110*length], [eye, .160*length], [eye+.026*r, .160*length],
              [p+.025*r, .110*length], [p+.025*r, .080*length],
              [p+.060*r, .030*length], [p+.115*r, 0]]
    layout.add("bellmouth_inlet", "弧形集流进风口", "revolve", {"profile": nozzle, "angle": 360},
               0, _STATIONARY)


def _pedestal(layout):
    """Overhung blower wheel with two supported bearings on the drive side."""
    length, r = layout.length, layout.radius
    od = layout.shaft+.190*r
    layout.add("bearing_base", "轴承座底板", "box",
               {"size": [1.18*r, .055*r, .390*length]}, .751*length, _STATIONARY, y=-.8875*r)
    for side, ratio in (("front", .602), ("rear", .828)):
        height = .071*length
        z = ratio*length
        race = layout.bearing(side, z, height)
        layout.tube(side+"_bearing_housing", "轴承套座", od, race, z, height, _STATIONARY)
        stand = _scaled(r, [[-.82*od/r, -.86], [.82*od/r, -.86], [.82*od/r, 0], [-.82*od/r, 0]])
        _plate(layout, side+"_bearing_stand", "轴承座支脚", stand, z, height, _STATIONARY, od)


def centrifugal_blower(layout, counts):
    """Build the backward-curved single-inlet wheel and its tangential scroll."""
    length, r, shaft = layout.length, layout.radius, layout.shaft
    count = counts["impeller_blades"]
    eye = max(.380*r, layout.port+.025*r, shaft+.100*r)
    _scroll(layout, eye)
    layout.drive_shaft(.384*length)
    layout.tube("impeller_backplate", "叶轮后盘", .694*r, shaft, .456*length,
                .030*length, _ROTOR, rotating=True)
    nose = [[shaft, 0], [shaft+.022*r, 0], [shaft+.046*r, .010*length],
            [shaft+.049*r, .055*length], [shaft+.075*r, .072*length], [shaft, .072*length]]
    layout.add("impeller_hub", "锥形轮毂", "revolve", {"profile": nose, "angle": 360},
               .384*length, _ROTOR, rotating=True)
    layout.tube("impeller_shroud", "叶轮前圈", .694*r, eye-.008*r, .211*length,
                .015*length, _ROTOR, rotating=True)
    for i in range(count):
        section = _curved_vane(eye, .681*r, math.tau*i/count, .765, .014*r)
        layout.add(f"impeller_blade_{i+1:02d}", f"后弯叶片 {i+1}", "extrude",
                   {"polygon": section, "height": .230*length}, .226*length,
                   _BLADE, rotating=True)
    _pedestal(layout)
    # Conservative radial lower bound, allowing for chords of the faceted scroll.
    layout.clearance.update(wheel_to_tongue_radial_lower_bound=.045*r,
                            wheel_to_front_plate_axial=.029*length,
                            wheel_to_rear_plate_axial=.030*length,
                            shaft_to_drive_cover_radial=.022*r)
    return ["按单吸、后弯、悬臂式离心鼓风机布置。蜗壳截面渐扩，出口为切向矩形风道。",
            "接管口径对应圆形集流口喉径，叶片曲率、蜗舌间隙及出口面积采用概念比例。"]


def _crossflow_guide(layout, start, height):
    """Partial rear guide and a separate stabilizer leave two radial openings."""
    r = layout.radius
    a, b = math.radians(109), math.radians(270)
    outside = _arc(a, b, .848, 1., 36)
    inside = _arc(a, b, .820, .972, 36)
    guide = outside+[[1.30, -1.08], [1.30, -1.052]]+list(reversed(inside))
    _plate(layout, "crossflow_guide", "贯流弧形后导板", _scaled(r, guide), start, height, _SHELL)
    tongue = [[.897, .215], [.847, -.060], [.795, -.176], [.778, -.220],
              [.789, -.250], [.843, -.276], [1.30, -.330], [1.30, -.296],
              [.865, -.243], [.827, -.216], [.831, -.166], [.879, -.068], [.930, .210]]
    _plate(layout, "vortex_stabilizer", "稳涡舌与出风导板", _scaled(r, tongue),
           start, height, _STATIONARY)
    return _scaled(r, outside+[[1.30, -1.08], [1.30, -.296], [.930, .210], [.70, .715], [0, .860]])


def crossflow_fan(layout, counts):
    """Build an open radial-flow cage with two separate blade spans per pitch."""
    length, r, shaft = layout.length, layout.radius, layout.shaft
    count = counts["impeller_blades"]
    layout.drive_shaft()
    cheek = _crossflow_guide(layout, .103*length, .794*length)
    for side, ratio, cover in (("front", .045, .075), ("rear", .925, .897)):
        z = ratio*length
        race = layout.bearing(side, z, .030*length, span_fraction=.105)
        layout.tube(side+"_bearing_housing", "端部轴承座", race+.045*r, race,
                    z, .030*length, _STATIONARY)
        _plate(layout, side+"_end_cover", "机壳端板", cheek, cover*length,
               .028*length, _STATIONARY, shaft+.049*r)
    rim = .758*r
    web = min(.014*length, .078*r)
    ring = min(.012*length, .062*r)
    for side, z in (("front", .122*length), ("rear", .878*length-web)):
        layout.tube(side+"_cage_disk", "贯流轮端盘", rim, shaft, z, web,
                    _ROTOR, rotating=True)
    layout.tube("cage_center_ring", "中间加强环", rim, .518*r, .5*(length-ring),
                ring, _ROTOR, rotating=True)
    for bank, start, stop in (("a", .122*length+web, .5*(length-ring)),
                              ("b", .5*(length+ring), .878*length-web)):
        for i in range(count):
            section = _curved_vane(.545*r, .740*r, math.tau*i/count, -.175, .012*r)
            layout.add(f"cage_{bank}_blade_{i+1:02d}", f"贯流轮 {bank.upper()} 段叶片 {i+1}",
                       "extrude", {"polygon": section, "height": stop-start}, start,
                       _BLADE, rotating=True)
    layout.clearance.update(cage_to_stabilizer_radial_lower_bound=.032*r,
                            cage_to_rear_guide_radial_lower_bound=.060*r,
                            cage_to_end_cover_axial=.019*length,
                            shaft_to_end_cover_radial=.049*r,
                            inner_race_to_end_cover_radial=(.049-.105*.36)*r)
    return ["双段笼式贯流轮，两段叶片沿轴向排列并由中间加强环连接。叶片数按单个截面的周向节距计。",
            "中部流道敞开，忽略驱动端联接件。动力学采用贯通等效轴，长叶片的局部弯曲模态尚需独立计算。"]
