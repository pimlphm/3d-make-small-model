"""Coaxial steam and exhaust-driven machines in the Studio's millimetre frame."""

import math

from .rotating_machines import (_BEARING, _BLADE, _HOT, _ROTOR, _SHELL, _STATIONARY,
                                _curved_vane, _cylinder_cut, _seated_airfoil)


def _bolt_circle(orbit, radius, count, z0, z1):
    """Bores in a part's local XY frame, aligned with its fastener array."""
    return [{"operation": "cylinder_row", "parameters": {"orbit_radius": orbit, "radius": radius,
             "count": count, "height": z1-z0}, "position": [0, 0, z0], "rotation": [0, 0, 0]}]


def _side_port(layout, name, label, wall, station, bore, reach, *, offset=0, angle=0):
    """Seat a nozzle on a cylindrical shell. Return the matching shell bore cutter.

    The tube's local +Z maps to +X before any clocking angle. In this frame
    the main axis runs along -X, at y=-offset. Trimming against the outer
    shell cylinder gives the true saddle instead of an overlapping tube.
    """
    r = layout.radius
    outer = bore + .026*r
    foot = .16*r
    phi = math.radians(angle)
    c, s = math.cos(phi), math.sin(phi)
    x, y = foot*c-offset*s, foot*s+offset*c
    rotation = (0, 90, angle)
    saddle = _cylinder_cut(wall, 4*outer, (-2*outer, -offset, -foot), (0, 90, 0))
    layout.tube(name, label, outer, bore, station, reach-foot, _STATIONARY,
                x=x, y=y, rotation=rotation, cuts=[saddle])
    layout.tube(name+"_flange", label+"法兰", outer+.055*r, bore, station, .05*r, _STATIONARY,
                x=reach*c-offset*s, y=reach*s+offset*c, rotation=rotation,
                cuts=_bolt_circle(outer+.028*r, .010*r, 8, -.01*r, .06*r))
    return _cylinder_cut(bore, reach, (x, y, station), rotation)


def _steam_stage(layout, index, start, pitch, inner, fraction):
    """One diaphragm followed by a moving row. The cylinder expands downstream."""
    r, s = layout.radius, layout.shaft
    prefix = f"steam_{index+1:02d}"
    title = f"第 {index+1} 级"
    root = (.418-.051*fraction)*r
    seat = root+.019*r
    count = 26-round(6*fraction)
    width = min(.29*pitch, .124*r)
    guide_z, runner_z = start+.24*pitch, start+.708*pitch
    # Trim *both* ends to cylinders: a planar cap touches a curved seat
    # along a line at best. The insert is registered in a circumferential land.
    mount = inner-.013*r
    guide, cuts = _seated_airfoil(seat, mount+.012*r, width, .85*width,
                                  (34, 41), 0, 0, count+3, camber=.092, thickness=.105)
    cuts.append({"operation": "tube", "parameters": {"inner_radius": mount,
                 "outer_radius": inner+.02*r, "height": 2*width},
                 "position": [0, 0, -width], "rotation": [0, 0, 0]})
    layout.add(prefix+"_nozzles", title+"喷嘴静叶", "airfoil_blade_row", guide, guide_z,
               _STATIONARY, rotation=(0, 0, 180/(count+3)), cuts=cuts)
    layout.tube(prefix+"_carrier", title+"喷嘴外环", inner, mount,
                guide_z-.5*width, width, _STATIONARY)
    layout.tube(prefix+"_diaphragm", title+"隔板内环", seat, s+.033*r,
                guide_z-.48*width, .96*width, _STATIONARY)
    # A relieved web and a thicker rim. All rotating wheels seat on the shaft.
    half = width*.64
    web = s+.38*(root-s)
    end = s+.79*(root-s)
    profile = [[s, -half], [web, -half], [web, -.53*half], [end, -.53*half],
               [end, -half], [root, -half]]
    profile += [[x, -z] for x, z in reversed(profile)]
    layout.add(prefix+"_disk", title+"隔腔轮盘", "revolve", {"profile": profile, "angle": 360},
               runner_z, _ROTOR, rotating=True)
    tip = inner-.022*r
    params, cuts = _seated_airfoil(root, tip, 1.06*width, (1.09+.16*fraction)*width,
                                    (-31, -49-12*fraction), .075*width, -.09*(tip-root),
                                    count, camber=-.106, thickness=.118)
    layout.add(prefix+"_blades", title+"扭转动叶", "airfoil_blade_row", params,
               runner_z, _BLADE, rotating=True, cuts=cuts, rotation=(0, 0, 137.5*index % 360))
    layout.clearance[prefix+"_tip_radial"] = inner-tip


def steam_turbine(layout, counts):
    """Single-flow steam train with an expanding annulus and ported end chests."""
    length, r, shaft = layout.length, layout.radius, layout.shaft
    stages = counts["turbine_stages"]
    layout.drive_shaft()
    for name, label, z, wall in (("front", "前", .036*length, .68*r),
                                 ("rear", "后", .92*length, r)):
        outer = layout.bearing(name, z, .044*length)
        layout.tube(name+"_pedestal", label+"轴承座", outer+.079*r, outer, z, .044*length, _STATIONARY)
        start = .08*length if name=="front" else .889*length
        layout.tube(name+"_mount", label+"端盖安装法兰", wall+.075*r, wall, start,
                    .031*length, _STATIONARY, cuts=_bolt_circle(wall+.037*r,.012*r,12,-.01*length,.04*length))
        layout.tube(name+"_chest_end", label+"汽封端盖", wall, shaft+.063*r,
                    start, .031*length, _STATIONARY)
    layout.clearance["gland_to_shaft_radial"] = .063*r
    # Inlet and condenser branches run through bores in the corresponding chests.
    for name, label, start, rad, stop, bore, angle in (
            ("steam_inlet", "进汽", .111, .68, .205, .066, 90),
            ("exhaust_hood", "排汽", .795, 1., .889, .112, -90)):
        z = (start+stop)*length/2
        opening = min(bore*r, .026*length)
        cut = _side_port(layout, name+"_branch", label+"接管", rad*r, z, opening, (rad+.30)*r,
                         angle=angle)
        # Port coordinates above are in the global frame. Move into the tube frame.
        cut["position"][2] -= start*length
        layout.tube(name+"_chest", label+"室", rad*r, (rad-.079)*r, start*length,
                    (stop-start)*length, _SHELL, cuts=[cut])
    pitch = .59*length/stages
    tapped = []
    for i in range(stages):
        fraction = i/max(stages-1, 1)
        start = .205*length+i*pitch
        # Bridge successive cylinder diameters with a flange on the upstream step.
        inner = (.601+.32*fraction)*r
        wall = .079*r
        outlet = (.601+.32*(i+1)/max(1, stages-1))*r if i+1<stages else .921*r
        layout.tube(f"cylinder_{i+1:02d}", f"第 {i+1} 级汽缸", inner+wall, inner, start, pitch, _SHELL,
                    cuts=tapped)
        if outlet > inner and stages == 1:
            # The sole expansion meets the exhaust chest instead of a
            # second cylinder. Keep a continuous, unbolted weld land here.
            layout.tube("joint_01", "排汽室过渡法兰", outlet+wall, inner+wall,
                        start+.92*pitch, .08*pitch, _STATIONARY)
        elif outlet > inner:
            # Use the common radial footprint of both flanges. The stud
            # passes through the clearance hole into a blind receiving seat.
            land = min(wall, outlet-inner)
            orbit = outlet+wall-.5*land
            size = .14*land
            depth = 2.2*size
            z = start+.92*pitch
            key = f"joint_{i+1:02d}"
            tapped = _bolt_circle(orbit, size, 8, -.01*pitch, depth)
            layout.tube(key, "汽缸台阶法兰", outlet+wall, inner+wall, z, .08*pitch,
                        _STATIONARY, cuts=_bolt_circle(orbit, 1.12*size, 8, -.01*pitch, .09*pitch))
            layout.add(key+"_studs", "级间法兰螺栓", "bolt_row",
                       {"radius": size, "grip": .08*pitch, "orbit_radius": orbit, "count": 8},
                       z, _BEARING, rotation=(180, 0, 0))
        _steam_stage(layout, i, start, pitch, inner, fraction)
    return ["蒸汽沿单轴逐级通过喷嘴和动叶，级数按动叶列计，排汽侧通流高度递增。",
            "进排汽接管、轴封、轮盘、级间间隙和叶片扭角为概念布置，未计算热膨胀和蒸汽状态。"]


def _scroll(layout, prefix, title, hot):
    """Opposed, eccentric annular collectors with tangential ports."""
    r, length = layout.radius, layout.length
    wall = (.94 if hot else 1.)*r
    color = [.68, .39, .24, .42] if hot else _SHELL
    start, stop = (.707, .938) if hot else (.062, .293)
    center = (.80 if hot else .20)*length
    phase = 180 if hot else 0
    hole = _side_port(layout, prefix+"_port", "废气入口" if hot else "压气出口", wall,
                      center, .118*r, 1.23*r, offset=.684*r, angle=phase)
    hole["position"][2] -= start*length
    shell_height = (stop-start)*length
    # Rounded shoulder stock on each side. The port saddle stays on the
    # cylindrical middle land, including at the shortest length/diameter.
    shoulder = min(.065*r, .018*length)
    arc = [[wall-shoulder+shoulder*math.sin(i*math.pi/12),
            shoulder*(1-math.cos(i*math.pi/12))] for i in range(7)]
    profile = [[.5*r, 0], *arc, *[[x, shell_height-z] for x,z in reversed(arc)], [.5*r, shell_height]]
    cavity = _cylinder_cut(wall-.115*r, shell_height+.02*r,
                           (0, (-1 if hot else 1)*.034*r, -.01*r))
    layout.add(prefix+"_scroll", title+"偏心蜗壳", "revolve", {"profile": profile, "angle": 360},
               start*length, color, cuts=[cavity, hole])
    # Both axial necks are annular and the shaft remains inside the open eye.
    eye = (.54 if hot else .505)*r
    layout.tube(prefix+"_neck", "排气短管" if hot else "进气短管", eye+.058*r, eye,
                (.952 if hot else 0)*length, .048*length, _STATIONARY)
    lip = wall-shoulder
    layout.tube(prefix+"_cover", title+"导流端盖", lip, eye, (.938 if hot else .048)*length,
                .014*length, color)
    # Through bores in the retaining ring register with blind sockets in
    # the thick backplate. Both wheels face away from the cartridge.
    foot = (.675 if hot else .325)*length
    face = foot if hot else foot-.032*length
    orbit, screw = .78*r, .017*r
    depth, ring = 2.2*screw, .016*length
    bottom = -.001*length if hot else .032*length-depth
    top = depth if hot else .033*length
    layout.tube(prefix+"_back", title+"隔热背板", lip, layout.shaft+.027*r, face, .032*length,
                _STATIONARY, cuts=_bolt_circle(orbit, screw, 10, bottom, top))
    layout.tube(prefix+"_clamp", title+"背板压环", .84*r, .714*r, foot-ring if hot else foot,
                ring, _STATIONARY, cuts=_bolt_circle(orbit, 1.12*screw, 10, -.1*ring, 1.1*ring))
    layout.add(prefix+"_clamp_heads", title+"背板压环螺栓", "bolt_row",
               {"orbit_radius": orbit, "radius": screw, "grip": ring, "count": 10},
               foot-ring if hot else foot+ring, _BEARING, rotation=(180 if hot else 0, 0, 0))


def _turbo_wheel(layout, prefix, title, hot, n):
    """Curved blades with a cylindrical meridional trim and a dished hub."""
    r, length, shaft = layout.radius, layout.length, layout.shaft
    tip, root = (.648*r, .371*r) if hot else (.698*r, .369*r)
    stop = .253*length
    span = min(.14*length, .345*r)
    # Orient each end's local +Z from its axial opening toward the bearing core.
    def station(z):
        return length-z if hot else z

    tilt = 180 if hot else 0
    rotation = (tilt, 0, 0)
    disk_width = .022*length
    layout.tube(prefix+"_wheel", title+"轮盘", tip+.009*r, shaft, station(stop),
                disk_width, _HOT if hot else _ROTOR, rotating=True, rotation=rotation)
    hub_start = .035*length
    profile = [[shaft, hub_start], [shaft+.025*r, hub_start], [root*.862, .081*length],
               [root*.947, stop-span], [root-.006*r, stop], [shaft, stop]]
    layout.add(prefix+"_hub", title+"曲面轮毂", "revolve", {"angle": 360, "profile": profile},
               station(0), _HOT if hot else _ROTOR, rotating=True, rotation=rotation)
    # Each vane has an independent B-rep. Cutter axis is tangent to the wheel
    # at the shroud; the inlet is taller than the radial discharge edge.
    turn = .41 if hot else .749
    # Give the curved vane excess stock inboard. Trim with the same cone
    # as the hub so the root follows the hub along its full axial length.
    hub_a, hub_b = root*.947, root-.006*r
    sweep = _curved_vane(hub_a-.009*r, tip, turn, turn, .023*r if hot else .017*r)
    margin = .01*(hub_b-hub_a)
    root_cut = {"operation": "cone", "parameters": {"radius_bottom": hub_a-margin,
                "radius_top": hub_b+margin, "height": 1.02*span},
                "position": [0, 0, -.01*span], "rotation": [0, 0, 0]}
    trim = _cylinder_cut(.363*r, 2*r, (.741*r, -r, -.151*r), (-90, 0, 0))
    for i in range(n):
        layout.add(f"{prefix}_blade_{i+1:02d}", f"{title}弯叶 {i+1}", "extrude",
                   {"polygon": sweep, "height": span}, station(stop-span), _HOT if hot else _BLADE,
                   cuts=[root_cut, trim], rotation=(tilt, 0, 360*i/n), rotating=True)
    # Axially retain the hub and connect the backplate to the bearing's
    # rotating inner race. The sleeve clears the stationary backplate.
    layout.tube(prefix+"_retainer", title+"轴端压圈", shaft+.022*r, shaft, station(.012*length),
                .023*length, _BEARING, rotating=True, rotation=rotation)
    layout.tube(prefix+"_spacer", title+"内圈定位套", shaft+.017*r, shaft, station(stop+disk_width),
                .089*length, _BEARING, rotating=True, rotation=rotation)
    layout.clearance[prefix+"_spacer_to_back"] = .010*r
    layout.clearance[prefix+"_wheel_back_axial"] = (.293-.253-.022)*length
    layout.clearance[prefix+"_tip_to_scroll_radial"] = ((.94 if hot else 1.)-.149)*r-tip-.009*r


def turbocharger(layout, counts):
    """Two overhung radial wheels sharing one central bearing cartridge."""
    length, r, s = layout.length, layout.radius, layout.shaft
    layout.drive_shaft()
    _scroll(layout, "compressor", "压气端", False)
    _scroll(layout, "exhaust", "涡轮端", True)
    _turbo_wheel(layout, "compressor", "压气端", False, counts["impeller_blades"])
    _turbo_wheel(layout, "exhaust", "涡轮端", True, 11)
    for label, z in (("front", .364*length), ("rear", .565*length)):
        outer = layout.bearing(label, z, .071*length, span_fraction=.083)
        layout.tube(label+"_bearing_seat", "轴承座", .430*r, outer, z, .071*length, _STATIONARY)
    layout.tube("bearing_cartridge", "中间支承壳体", .506*r, .430*r,
                .325*length, .35*length, _SHELL)
    for side,z in (("front",.356),("rear",.618)):
        layout.tube(side+"_mount", "中间支承安装法兰", .59*r, .506*r, z*length, .024*length,
                    _STATIONARY, cuts=_bolt_circle(.55*r,.012*r,8,-.004*length,.03*length))
    for i in range(4):
        layout.tube(f"bearing_fin_{i+1}", "支承壳散热环", .548*r, .506*r,
                    (.39+.068*i)*length, .014*length, _STATIONARY)
    layout.tube("thrust_collar", "止推轴环", s+.073*r, s, .468*length,
                .025*length, _BEARING, rotating=True)
    layout.clearance["back_to_shaft_radial"] = .027*r
    return ["压气端与废气涡轮共轴，两个轴承位于叶轮之间。叶片数标注只约束压气端，热端暂按 11 片。",
            "偏心环形流道近似蜗壳，弯叶按径向轮廓裁切。叶尖间隙、润滑及热端材料需另行确定。"]
