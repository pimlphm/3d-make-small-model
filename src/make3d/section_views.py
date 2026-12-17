"""Full and half longitudinal views, looking along +X at the retained x>=X half.

The plane intersection and the features visible through its openings are
separate operations. The former is always drawn in front. A depth buffer
only classifies visibility, never supplies the drawing's vector coordinates.
"""
import math
import re
import numpy as np

from .drawing_views import (_deduplicate, _depth_test, _feature_segments, _frame,
                            _hatch, _longitudinal, _paths, _raster, _section)


def normalize_selection(section_axis,section_angle):
    """Use the same zero-based selector and positive angle as the 3D control."""
    if type(section_axis) is not int or section_axis<0:
        raise ValueError("剖切轴序号须为非负整数。")
    if type(section_angle) not in (int,float) or (type(section_angle) is float and not math.isfinite(section_angle)):
        raise ValueError("剖切角须为有限数值。")
    return section_axis,float((section_angle%360)%360)


def _axes(projector,items,bounds):
    center=bounds.mean(axis=0)[:2].tolist()
    if len(items)==1:
        recipe=projector.definition(items[0]) or {}
        if recipe.get("operation") in {"cylinder","tube","cone","revolve","aero_disk"}:
            xy=recipe.get("position",center)[:2]
            if all(bounds[0,i]<xy[i]<bounds[1,i] for i in (0,1)):
                return [tuple(xy)]
        return [tuple(center)]
    # Mirror longitudinalAxes() in axial-view.js. Deduplicate coincident
    # shaft axes in recipe order regardless of BOM order.
    selected={row[k] for row in items for k in ("name","group")}
    parts=[p for p in projector.spec.values() if p["name"] in selected
           and p.get("position") and not any(abs(math.fmod(v,180))>1.e-6
                                             for v in p.get("rotation",[])[:2])]
    axes=[tuple(p["position"][:2]) for p in parts if
          p["operation"] in ("cylinder","tube","revolve","shaft")
          and re.search(r"(^|_)(shaft|spindle)(_|$)",p["name"],re.I)]
    if axes:
        return list(dict.fromkeys(axes))
    for part in parts:
        if re.match(r"^(hub|disk|flange|wheel|gear|rotor)(_|$)",part["name"]):
            return [tuple(part["position"][:2])]
    for part in parts:
        if part["operation"] in ("revolve","tube","cylinder","spur_gear"):
            return [tuple(part["position"][:2])]
    if parts:
        return [(0.,0.)]
    return [tuple(0. if bounds[0,i]<0<bounds[1,i] else center[i] for i in (0,1))]


class SectionFrame:
    """CAD coordinates in the 3D viewer's zero-roll longitudinal camera.

    At zero degrees screen right is CAD +Z and look direction is +X.
    A right-hand inlet reverses both. The selected axis stays fixed in
    the drawing, so all three views and dimensions share one datum.
    """
    def __init__(self,projector,items,bounds,index,angle):
        axes=_axes(projector,items,bounds)
        if index>=len(axes):
            raise ValueError("选定的剖切轴不在当前模型中。")
        self.index=index
        self.angle=angle
        self.xy=list(axes[index])
        self.pivot=np.array([*self.xy,bounds[:,2].mean()])
        self.reverse=projector.inlet_right
        side=-1 if self.reverse else 1
        c,s=math.cos(math.radians(angle)),math.sin(math.radians(angle))
        if angle%90==0:
            c,s=round(c),round(s)
        self.matrix=np.array([[side*c,-s,0],[side*s,c,0],[0,0,side]],float)

    def rotate(self,pieces,bounds,projector,items):
        for i,(points,faces,normals,*rest) in enumerate(pieces):
            points=(points-self.pivot)@self.matrix.T+self.pivot
            pieces[i]=(points,faces,normals@self.matrix.T,*rest)
        if self.angle%90==0:
            return np.sort((bounds-self.pivot)@self.matrix.T+self.pivot,axis=0)
        # A rotated AABB of a cylinder overstates its diameter. Project
        # the true vertices instead and keep the exact axial CAD limits.
        lo=np.minimum.reduce([p[0].min(axis=0) for p in pieces])
        hi=np.maximum.reduce([p[0].max(axis=0) for p in pieces])
        # Tessellation samples do not in general hit the rotated tangent.
        # Recover exact bounds for Z bodies whose outer rim is uninterrupted.
        for row in items:
            item=projector.definition(row) or {}
            op=item.get("operation")
            if op not in ("tube","cylinder","cylinder_row","revolve") or any(
                    a%180 for a in item.get("rotation",[])[:2]):
                continue
            p=item["parameters"]
            if op=="revolve":
                if p.get("angle")!=360 or item.get("cuts"):
                    continue
                radius=max(abs(r) for r,z in p["profile"])
            else:
                radius=p.get("outer_radius",p.get("radius"))
                if not all(_internal_drill(tool,p.get("orbit_radius",0),radius)
                           for tool in item.get("cuts",[])):
                    continue
            box=np.asarray(row["bounds_mm"],float)
            if not np.allclose(box[1,:2]-box[0,:2],2*radius,atol=1e-6,rtol=0):
                continue
            xy=(box.mean(axis=0)-self.pivot)@self.matrix.T+self.pivot
            lo[:2]=np.minimum(lo[:2],xy[:2]-radius)
            hi[:2]=np.maximum(hi[:2],xy[:2]+radius)
        rotated=np.stack([lo,hi])
        rotated[:,2]=bounds[:,2]
        return rotated

    def turned(self,item):
        """Preserve exact meridians and bolt circles in the new frame."""
        if not (self.angle or self.reverse):
            return item
        if item.get("operation") not in ("revolve","tube","cylinder") or any(item.get("rotation",[])):
            return None
        if list(item["position"][:2])!=self.xy:
            return None
        origin_z=item["position"][2]
        p=item["parameters"]
        if self.reverse:
            if item["operation"]=="revolve":
                p=dict(p,profile=[[r,-z] for r,z in p["profile"]])
            origin_z=2*self.pivot[2]-origin_z-p.get("height",0)
        cuts=[]
        for tool in item.get("cuts",[]):
            if tool["operation"] not in ("cylinder","cylinder_row"):
                return None
            u,v,z=tool["position"]
            dx,dy=self.matrix[:2,:2]@[u,v]
            rx,ry,rz=tool.get("rotation",[0,0,0])
            if self.reverse:
                z=p.get("height",0)-z-tool["parameters"]["height"]
                rz=180-rz
            cuts.append(dict(tool,position=[float(dx),float(dy),z],rotation=[rx,ry,rz+self.angle]))
        return dict(item,position=[*self.xy,float(origin_z)],cuts=cuts,parameters=p)

    def describe(self):
        return dict(axis_mm=self.xy,section_axis=self.index,section_angle=self.angle,
                    section_normal_xyz=self.matrix[0].tolist(),section_up_xyz=self.matrix[1].tolist())


def _internal_drill(tool,offset,radius):
    if (tool["operation"] not in ("cylinder","cylinder_row") or
            any(a%180 for a in tool.get("rotation",[])[:2])):
        return False
    x,y,_=tool["position"]
    p=tool["parameters"]
    return math.hypot(x-offset,y)+p.get("orbit_radius",0)+p["radius"]<radius


def _half(paths,y0,upper):
    """Clip polylines to the centreline without adding a closing stroke."""
    output=[]
    for path in paths:
        piece=[]
        for a,b in zip(path,path[1:]):
            inside_a=(a[1]>=y0) if upper else (a[1]<=y0)
            inside_b=(b[1]>=y0) if upper else (b[1]<=y0)
            if not (inside_a or inside_b):
                continue
            if inside_a!=inside_b:
                t=(y0-a[1])/(b[1]-a[1])
                hit=[a[0]+(b[0]-a[0])*t,y0]
                if inside_a:
                    b=hit
                else:
                    a=hit
            if a==b:
                continue
            if not piece or piece[-1]!=a:
                piece=[a]
                output.append(piece)
            piece.append(b)
            if not inside_b:
                piece=[]
    return output


def _curves(view):
    paths=list(view["visible"])
    for x,y,r in view["circles"]:
        path=[[x+r*math.cos(i*math.pi/128),y+r*math.sin(i*math.pi/128)] for i in range(256)]
        paths.append(path+[path[0]])
    return paths


def apply_mode(views,mode):
    views["section_mode"]=mode
    cut=views["section"]
    if cut is not None:
        cut["section_mode"]=mode
        if mode=="half":
            axis=cut["axis_y_mm"]
            cut["visible"]=_half(_curves(views["front"]),axis,True)+_half(_curves(cut),axis,False)
            cut["circles"]=[]
            cut["hatch"]=_half(cut["hatch"],axis,False)
    return views


def _rim_edges(paths,axis,tol):
    """Project rear inner rims through clear intervals in a turned profile.

    An outer shoulder does not create a line across the bore. At each axial
    station only the next rim behind an opening can appear in that opening.
    """
    segments=[]
    stations=sorted({z for path in paths for z,_ in path})
    for z in stations:
        hits={axis}
        vertices={v for path in paths for u,v in path if u==z}
        hits.update(vertices)
        material=[]
        for path in paths:
            for (a,b),(c,d) in zip(path,path[1:]):
                if min(a,c)<z<max(a,c):
                    hits.add(b+(d-b)*(z-a)/(c-a))
            for side in (-1,1):
                sample=z+side*tol
                levels=sorted(b+(d-b)*(sample-a)/(c-a)
                              for (a,b),(c,d) in zip(path,path[1:])
                              if min(a,c)<sample<max(a,c))
                material.extend(zip(levels[::2],levels[1::2]))
        levels=sorted(hits)
        for a,b in zip(levels,levels[1:]):
            if b-a<=tol or (a if b<=axis else b) not in vertices:
                continue
            if not any(lo<(a+b)/2<hi for lo,hi in material):
                segments.append([[z,a],[z,b]])
    return _paths(segments,tol)


def _clip_depth(points,limit):
    """Clip either segments or triangles against a constant camera depth."""
    keep=points[:,:,2]<=limit
    retained=[points[keep.all(axis=1)]]
    mixed=points[keep.any(axis=1) & ~keep.all(axis=1)]
    if len(mixed):
        sorted_pts=mixed[np.arange(len(mixed))[:,None],np.argsort(mixed[:,:,2],axis=1)]
        def hit(a,b):
            return a+(b-a)*((limit-a[:,2])/(b[:,2]-a[:,2]))[:,None]
        if points.shape[1]==2:
            a,b=sorted_pts.transpose(1,0,2)
            retained.append(np.stack((a,hit(a,b)),axis=1))
        else:
            # Winding is immaterial here. Facing was tested before clipping.
            one=sorted_pts[:,1,2]>limit
            a,b,c=sorted_pts[one].transpose(1,0,2)
            retained.append(np.stack((a,hit(a,b),hit(a,c)),axis=1))
            a,b,c=sorted_pts[~one].transpose(1,0,2)
            ac,bc=hit(a,c),hit(b,c)
            retained.extend((np.stack((a,b,bc),axis=1),np.stack((a,bc,ac),axis=1)))
    return np.concatenate(retained)


def _mask(buffer,paths,origin,scale):
    """Fill each component separately, so nested solids cannot cancel out."""
    pixels=[((np.asarray(path)-origin[:2])*scale+3).tolist() for path in paths]
    for (a,y),(b,_) in _hatch(pixels,1,0):
        buffer[int(y),math.ceil(a):math.ceil(b)]=np.inf


def _rear(pieces,extents,caps,x0):
    """Depth-test front-facing features of the retained solids only."""
    lo,hi=extents[:,0].min(axis=0),extents[:,1].max(axis=0)
    origin=np.array([lo[2],lo[1],-hi[0]])
    span=max((hi-lo)[1:])
    scale=(2048 if len(pieces)>50 else 1152)/span
    w,h=np.ceil((hi-lo)[[2,1]]*scale).astype(int)+7
    buffer=np.full((h,w),-np.inf,dtype=np.float32)
    for paths in caps:
        _mask(buffer,paths,origin,scale)
    segments=[]
    triangles=[]
    count=0
    sizes=extents[:,1]-extents[:,0]
    for i in np.argsort(-sizes[:,1]*sizes[:,2],kind="stable"):
        lower,upper=extents[i]
        if upper[0]<=x0:
            continue
        if len(pieces)>50:
            a,b=(extents[i][:,[2,1]]-origin[:2])*scale+3
            left,bottom=np.floor(a).astype(int)-1
            right,top=np.ceil(b).astype(int)+2
            if buffer[bottom:top,left:right].min()>(-max(lower[0],x0)-origin[2])*scale+3.56:
                continue
        piece=pieces[i]
        lines,front,show=_feature_segments(piece,"front")
        lines=lines[show]
        points,faces=piece[:2]
        tri=(points[:,[2,1,0]]*[1,1,-1])[faces[front]]
        if lower[0]<x0:
            lines=_clip_depth(lines,-x0)
            tri=_clip_depth(tri,-x0)
        if len(lines):
            segments.append(lines)
        if len(tri):
            triangles.append(((tri-origin)*scale+3).astype(np.float32))
            count+=len(tri)
            if count>25000:
                _raster(buffer,np.vstack(triangles))
                triangles.clear()
                count=0
    if triangles:
        _raster(buffer,np.vstack(triangles))
    if not segments:
        return []
    lines=np.vstack(segments)
    visible,_=_depth_test(lines,buffer,origin,scale,np.ones(len(lines),bool),np.zeros(len(lines),bool),masked=True)
    # Rear silhouettes that coincide with a cap edge are already present.
    # Reuse the visible-over-hidden priority of the ordinary views for this
    # test only. The surviving rear edges are all solid, never dashed.
    layers=dict(visible=[path for paths in caps for path in paths],
                hidden=_paths(visible,span*1.e-6,(1.1 if len(pieces)>50 else .12)/scale))
    _deduplicate(layers,scale)
    return layers["hidden"]


def _material(paths,span,sign):
    """Keep small section islands legible without changing a part's hatch direction."""
    size=max(np.ptp(path,axis=0).max() for path in paths)
    pitch=min(span/55,max(span/200,size/7))
    lines=_hatch(paths,pitch,sign)
    if lines:
        return lines
    # A whole thin washer may lie between adjacent hatch lines. Shift the
    # pattern through a point of its contour while retaining even-odd holes.
    values=[y-sign*x for x,y in paths[0]]
    shift=(min(values)+max(values))/2
    moved=[[[x,y-shift] for x,y in path] for path in paths]
    return [[[x,y+shift] for x,y in line] for line in _hatch(moved,pitch,sign)]


def longitudinal(projector,items,bounds,views,pieces,frame):
    x0,y0=frame.xy
    views.update(frame.describe())
    span=float(np.ptp(bounds,axis=0).max())
    if pieces is None:
        cut=views["section"]
        if views["method"]=="analytic-hex-fastener":
            cut["visible"]=views["front"]["visible"]
        elif views["method"]=="analytic-keyseat":
            cut["visible"].extend(views["front"]["visible"])
        else:
            cut["visible"].extend(_rim_edges(cut["visible"],y0,span*1.e-9))
    else:
        cut=_frame(bounds,"front")
        caps=[]
        extents=np.array([[p[0].min(axis=0),p[0].max(axis=0)] for p in pieces])
        for i,(piece,row) in enumerate(zip(pieces,items)):
            lo,hi=extents[i]
            if not lo[0]<x0<hi[0]:
                continue
            paths=[p for p in _section(*piece[:2],x0,span*1.e-7) if len(p)>=4 and p[0]==p[-1]]
            if not paths:
                continue
            caps.append(paths)
            cut["visible"].extend(paths)
            recipe=projector.definition(row) or row
            center=np.mean(row["bounds_mm"],axis=0)-frame.pivot
            axial=abs(center@frame.matrix[0])<span*1.e-7
            if not (axial and _longitudinal(recipe)):
                cut["hatch"].extend(_material(paths,span,1 if i%2 else -1))
        if not caps:
            views["section"]=None
            return
        cut["visible"].extend(_rear(pieces,extents,caps,x0))
        views["section"]=cut
    cut.update(plane_x_mm=float(x0),axis_y_mm=float(y0),**frame.describe())
