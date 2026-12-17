"""Civil reference bearing stations to casing flange interfaces.

These are internal load paths to the casing-side attachment annuli.
They make no assumption about airframe pylons or mount load sharing.
"""
from functools import lru_cache
from .load_path import audit_routes
from .cad import build_cad


def route_spec():
    lp, hp = "main_shaft", "high_pressure_shaft"
    # The two pressure spools have distinct frames and do not share a journal.
    stations = [
        ("fan_front","低压前",lp,705,["fan_bearing_hub","fan_bearing_strut","fan_rear_case","fan_case_joint_aft"]),
        ("hp_front","高压前",hp,1260,["front_frame_hub","front_strut","front_frame_seat",
                               "intermediate_case","hpc_01_case","hpc_02_joint_fore"]),
        ("hp_rear","高压后",hp,2930,["inter_turbine_hub","inter_turbine_strut","inter_turbine_shell",
                                "hpt_02_case","hpt_02_joint_aft"]),
        ("lp_rear","低压后",lp,3930,["exhaust_inner","rear_struts","exhaust_outer","exhaust_joint_aft"])]
    return [dict(shaft=shaft,label=label+"支承",station_mm=z, boundary="casing_flange",
                 groups=[shaft,key+"_bearing_inner_race",key+"_rollers",key+"_bearing_outer_race",
                         key+"_support",*web]) for key,label,shaft,z,web in stations]


@lru_cache(maxsize=1)
def verified_civil_routes():
    from .civil_turbofan import civil_layout
    spec = civil_layout()[0]
    routes = route_spec()
    names = {name for row in routes for name in row["groups"]}
    # Same validated recipe as the prebuilt archive. Rebuild just the interfaces,
    # avoiding a costly full STEP import and thousands of unrelated airfoils.
    parts = build_cad({**spec,"parts":[p for p in spec["parts"] if p["name"] in names]})
    return audit_routes(parts,routes)
