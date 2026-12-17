"""Fast presentation mesh for clean axial sections, never a drawing source."""
from pathlib import Path
import numpy as np

from .cad import airfoil_section_coordinates
from .blade_geometry import _section_coordinates, attachment_metrics


def _blade(p, profiled, cuts=()):
    # Reuse the section construction of the final loft. Smaller spanwise
    # sampling and straight triangulation suffice while STEP is validating.
    profile=[]
    if profiled:
        span=p["tip_radius"]-p["root_radius"]
        t0=-attachment_metrics(p)["root_embed_effective_mm"]/span
        stations = (0.,.14,.30,.50,.70,.86,1.)
        for t in (stations if cuts else (t0,*stations)):
            r=p["root_radius"]+span*t
            up,low,edge,*_=_section_coordinates(p,t,r,samples=12)
            row=np.asarray(up+[edge]+low[:-1],float)
            # The B-rep tip is trimmed to the shroud cylinder.
            row[:,1]=np.minimum(row[:,1],np.sqrt(np.maximum(0,p["tip_radius"]**2-row[:,0]**2)))
            profile.append(row)
    else:
        for t in (0.,.25,.5,.75,1.):
            a,b=airfoil_section_coordinates(p,t)
            profile.append(a+b[:-1])
    verts=np.asarray(profile,dtype=float)
    for cut in cuts:
        # Project the contact end to the same meridian used by the OCC trim.
        if cut["operation"]=="cylinder":
            end=verts[0]
            radius=cut["parameters"]["radius"]
        else:
            rail=np.asarray(cut["parameters"]["profile"])
            end=verts[0] if rail[-1,0]==0 else verts[-1]
            radius=np.interp(end[:,2],rail[:-2,1],rail[:-2,0])
        end[:,1]=np.sqrt(np.maximum(0,radius**2-end[:,0]**2))
    rows,n=verts.shape[:2]
    i=np.arange(n*(rows-1))
    j=(i+1)%n+i//n*n
    sides=np.vstack((np.stack([i,j,j+n],1),np.stack([i,j+n,i+n],1)))
    k=np.arange(n)
    caps=np.stack([k,(k+1)%n,np.full(n,n*rows)],1)
    end=caps[:,::-1].copy()
    end[:,0]+=1
    end[:,1:]+=n*(rows-1)
    return np.vstack((verts.reshape(-1,3),verts[0].mean(0),verts[-1].mean(0))),np.vstack((sides,caps[:,::-1],end[:,::-1]))


def _solid(part):
    from trimesh.creation import revolve
    p=part["parameters"]
    op=part["operation"]
    if op in {"profiled_blade_row","airfoil_blade_row","cylinder_row"}:
        if op=="cylinder_row":
            from trimesh.creation import cylinder
            roller=cylinder(p["radius"],p["height"],sections=24)
            v,f=roller.vertices+[p["orbit_radius"],0,p["height"]/2],roller.faces
        else:
            v,f=_blade(p,op=="profiled_blade_row",part.get("cuts",()))
        angles=np.arange(p["count"])*2*np.pi/p["count"]
        c,s=np.cos(angles),np.sin(angles)
        transforms=np.zeros((len(angles),3,3))
        transforms[:,0,0]=transforms[:,1,1]=c
        transforms[:,0,1]=-s
        transforms[:,1,0]=s
        transforms[:,2,2]=1.
        return ((transforms@v.T).transpose(0,2,1).reshape(-1,3),
                (f[None]+np.arange(len(angles))[:,None,None]*len(v)).reshape(-1,3))
    if op=="aero_disk":
        r=p["root_radius"]
        inner=r-p["rim_radial_depth"]
        bore=p["bore_radius"]
        boss=min(inner*.7,max(bore*1.5,(bore+inner)*.34))
        radii=[bore,boss,boss+(inner-boss)*.32,boss+(inner-boss)*.74,inner,r]
        widths=[p[k]/2 for k in ("hub_thickness","web_thickness","rim_width")]
        edge=list(zip(radii,np.repeat(widths,2)))
        pts=edge+[(r,-z) for r,z in reversed(edge)]
    elif op=="revolve" and p["angle"]==360:
        pts=list(p["profile"])
    elif op in {"cylinder","tube"}:
        ro=p.get("outer_radius",p.get("radius"))
        ri=p.get("inner_radius",0)
        pts=[(ri,0),(ro,0),(ro,p["height"]),(ri,p["height"])]
    else:
        raise ValueError("No approximate geometry for this operation")
    body=revolve(np.asarray([*pts,pts[0]]),sections=64)
    return body.vertices,body.faces


def axial_preview(spec,out):
    import trimesh
    scene=trimesh.Scene()
    for part in spec["parts"]:
        if any(part.get("rotation",[])):
            return None
        # The preview omits drilled holes only on the new support flanges.
        allowed={"profiled_blade_row":{"cylinder"},"airfoil_blade_row":{"revolve"}}
        if part["name"].endswith("_mount"):
            allowed["revolve"]={"cylinder_row"}
        if any(c["operation"] not in allowed.get(part["operation"],()) for c in part.get("cuts",())):
            return None
        vertices,faces=_solid(part)
        mesh=trimesh.Trimesh((vertices+np.asarray(part["position"]))/1000,faces,process=False)
        if mesh.volume<0:
            mesh.invert()
        mesh.visual.face_colors=np.asarray(part["color"])*255
        scene.add_geometry(mesh,node_name=part["name"],geom_name=part["name"])
    path=Path(out)/"preview.glb"
    path.write_bytes(scene.export(file_type="glb"))
    return path
