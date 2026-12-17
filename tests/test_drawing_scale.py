"""Large BOM indexing, array orientation and conservative visibility."""
import hashlib
import json
import math

import numpy as np
import pytest

import make3d.drawing_views as dv


def projector(tmp_path,rows,spec=()):
    bom=tmp_path/"bom.json"
    bom.write_text(json.dumps(dict(units="mm",parts=rows)),encoding="utf8")
    return dv.DrawingProjector(dict(files=dict(bom=str(bom),glb=str(tmp_path/"model.glb")),
                                    spec=dict(parts=spec)))


def test_lookup_and_drilled_washers_without_scanning_3000_rows(tmp_path):
    rows=[]
    for i in range(3000):
        a=math.tau*i/3000
        x,y=3000*math.cos(a),3000*math.sin(a)
        rows.append(dict(name=f"washer_{i:03d}",group="washer",
                         bounds_mm=[[x-2,y-2,10],[x+2,y+2,13]]))
    drill=dict(operation="cylinder",parameters=dict(radius=1,height=5),position=[3000,0,-1])
    item=dict(name="washer",operation="cylinder_row",position=[0,0,10],
              parameters=dict(orbit_radius=3000,count=3000,radius=2,height=3),cuts=[drill])
    p=projector(tmp_path,rows,[item])
    assert p.fingerprint==hashlib.sha256((tmp_path/"bom.json").read_bytes()).hexdigest()[:8].upper()
    assert list(p.parts.values())==rows
    assert p.bom_index["washer_2999"]==3000
    assert p.groups["washer"][-1] is p.parts["washer_2999"]

    class IndexedOnly(dict):
        def values(self):
            pytest.fail("Single occurrence lookup traversed the entire BOM")
    p.parts=IndexedOnly(p.parts)
    for i in (0,750,1500,2999):
        x,y,_=np.mean(rows[i]["bounds_mm"],axis=0)
        views=p.project(rows[i]["name"])
        assert views["end"]["circles"]==[[-x,y,1],[-x,y,2]]
        assert [[10,y-1],[13,y-1]] in views["front"]["hidden"]
        assert [[10,x+1],[13,x+1]] in views["top"]["hidden"]
        assert views["section"]["plane_x_mm"]==pytest.approx(x)
        assert views["section"]["hatch"]
    assert p.geometry is None
    for field,value in [("position",[2999,0,-1]),("position",[3000,0,1]),("rotation",[90,0,0])]:
        p.spec["washer"]["cuts"]=[dict(drill,**{field:value})]
        assert p._cylinders([rows[0]]) is None


def test_expanded_recipes_take_precedence_over_group(tmp_path):
    rows=[dict(name=f"collar_{i:03d}",group="collar",bounds_mm=[[x-3,-3,15],[x+3,3,21]])
          for i,x in enumerate((-9,9))]
    spec=[dict(name=name,operation="tube",position=[x,0,15],
               parameters=dict(height=6,outer_radius=3,inner_radius=r))
          for name,x,r in [("collar",0,2),("collar_000",-9,1),("collar_001",9,1.5)]]
    p=projector(tmp_path,rows,spec)
    assert p.definition(rows[1])==spec[2]
    assert p.project("collar_001")["end"]["circles"]==[[-9,0,1.5],[-9,0,3]]
    assert p.project("collar_000")["end"]["circles"]==[[9,0,1],[9,0,3]]


@pytest.mark.parametrize("op",["bolt_row","nut_row"])
@pytest.mark.parametrize("flip",[0,180])
def test_hexagon_follows_instance_azimuth_and_axis(tmp_path,op,flip):
    a=math.pi/4
    x,y=20*math.cos(a),20*math.sin(a)
    r=2
    verts=[(x+1.85*r*math.cos(a+i*math.pi/3),y+1.85*r*math.sin(a+i*math.pi/3))
           for i in range(6)]
    sign=-1 if flip else 1
    ends=[-14,2.56] if op=='bolt_row' else [-3.1,0]
    lo,hi=sorted(30+sign*v for v in ends)
    bounds=[[min(u for u,v in verts),min(v for u,v in verts),lo],
            [max(u for u,v in verts),max(v for u,v in verts),hi]]
    rows=[dict(name="fixture_001",group="fixture",bounds_mm=bounds)]
    spec=[dict(name="fixture",operation=op,rotation=[flip,0,0],position=[0,0,30],
               parameters=dict(orbit_radius=20,radius=r,count=8,grip=10))]
    v=projector(tmp_path,rows,spec).project("fixture_001")
    assert v["method"]=="analytic-hex-fastener"
    assert np.allclose(v["end"]["visible"][0][:-1],[(-u,w) for u,w in verts])
    layer="hidden_circles" if flip and op=="bolt_row" else "circles"
    assert v["end"][layer][0]==pytest.approx([-x,y,2])
    assert not v["section"]["hatch"]


def test_mesh_rows_share_connectivity_but_keep_oriented_vertices(tmp_path,monkeypatch):
    import trimesh
    scene=trimesh.Scene()
    rows=[]
    for i in range(8):
        name=f"blade_{i:03d}"
        mesh=trimesh.creation.box(extents=[.005,.016,.004])
        mesh.apply_translation([.03,0,0])
        mesh.apply_transform(trimesh.transformations.rotation_matrix(math.tau*i/8,[0,0,1]))
        rows.append(dict(name=name,group="blade",bounds_mm=(mesh.bounds*1000).tolist()))
        scene.add_geometry(mesh,node_name=name,geom_name=name)
    (tmp_path/"model.glb").write_bytes(scene.export(file_type="glb"))
    p=projector(tmp_path,rows,[dict(name="blade",operation="airfoil_blade_row")])
    calls=[]
    original=dv._load_geometry
    def load(path):
        calls.append(path)
        return original(path)
    monkeypatch.setattr(dv,"_load_geometry",load)
    first=p.project("blade_000",section=False)
    second=p.project("blade_002",section=False)
    assert first["top"]["bounds"]!=second["top"]["bounds"]
    assert first["end"]["visible"]!=second["end"]["visible"]
    for row in rows[3:]:
        p._piece(row["name"])
    assert len(p._topology)<=4
    assert first==p.project("blade_000",section=False)
    assert len(calls)==1


def test_large_assembly_preserves_exposed_boundary_and_buried_shaft():
    import trimesh
    def box(pos,size):
        mesh=trimesh.creation.box(extents=size)
        mesh.apply_translation(pos)
        p,f=np.array(mesh.vertices),np.asarray(mesh.faces,dtype=np.int32)
        return p,f,*dv._edge_arrays(p,f)
    housing=box((0,0,0),(4,40,80))
    internal=box((8,0,0),(2,3,2))
    shaft=box((5,0,0),(1,1,64))
    exposed=box((8,20,0),(2,4,6))
    pieces=[internal]*81+[exposed,shaft,housing]
    bounds=np.array([[-2,-20,-40],[9,22,40]])
    view=dv._project(pieces,bounds,"front")
    assert max(y for line in view["visible"] for _,y in line)==pytest.approx(22)
    assert min(y for line in view["visible"] for _,y in line)==pytest.approx(-20)
    assert max(x for line in view["hidden"] for x,_ in line)==pytest.approx(32)
