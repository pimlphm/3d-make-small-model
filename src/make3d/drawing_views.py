"""1:1 vector first-angle projections of 3D Maker exports.

The view frames (horizontal, vertical, towards observer) are right handed.
The front, top and left end views retain the same assembly-space coordinates
for part and assembly drawings. Horizontal dimensions remain in mm. Whole
coaxial cylindrical stacks use exact analytic edges. General assemblies use
the named CAD tessellation, with a depth buffer only for visibility tests:
returned coordinates are interpolated on the projected 3D edges, not pixels.
"""
from collections import defaultdict
import json
import math
from pathlib import Path

import numpy as np


# A camera looking along +X sees Z to its right and Y up. In first-angle
# layout, plan goes below front and the left end goes to its right.
_VIEWS = {"front": ((2, 1, 0), (1, 1, -1)),
          "top": ((2, 0, 1), (1, 1, 1)),
          "end": ((0, 1, 2), (-1, 1, -1))}


def _orientation(name):
    # Positive shaft end, matching front-on radial input (X right, Y up).
    return ((0,1,2),(1,1,1)) if name=="right" else _VIEWS[name]


def _frame(bounds, name):
    axes, signs = _orientation(name)
    bx = np.sort(bounds[:, axes]*signs, axis=0)
    return {"bounds": bx[:, :2].ravel().tolist(), "visible": [], "hidden": [],
            "circles": [], "hidden_circles": [], "hatch": []}


def _load_geometry(path):
    """Read local, uncompressed and identity-transform GLB exports once."""
    raw = Path(path).read_bytes()
    if raw[:4] != b"glTF" or raw[16:20] != b"JSON":
        raise ValueError("三维网格不是有效的 GLB 文件。")
    offset = 20+int.from_bytes(raw[12:16], "little")
    doc = json.loads(raw[20:offset])
    data = memoryview(raw)[offset+8:]
    def array(i, dimension):
        acc = doc["accessors"][i]
        info = doc["bufferViews"][acc["bufferView"]]
        dtype = {5121:"u1",5123:"<u2",5125:"<u4",5126:"<f4"}[acc["componentType"]]
        if "byteStride" in info or info["buffer"] or "sparse" in acc:
            raise ValueError
        return np.frombuffer(data, dtype=dtype, count=acc["count"]*dimension,
                             offset=acc.get("byteOffset",0)+info.get("byteOffset",0))
    parts = {}
    try:
        for node in doc["nodes"]:
            if any(key in node for key in ("matrix","translation","rotation","scale")):
                raise ValueError
            if "mesh" not in node:
                continue
            prim, = doc["meshes"][node["mesh"]]["primitives"]
            if prim.get("mode",4)!=4:
                raise ValueError
            p = array(prim["attributes"]["POSITION"],3).reshape(-1,3)
            f = array(prim["indices"],1).reshape(-1,3)
            parts[node["name"]] = p.astype(float)*1000, f.astype(np.int32)
    except (KeyError,ValueError,TypeError):
        # Legacy GLBs may place a solid with an explicit node transform.
        import trimesh
        scene = trimesh.load(path,force="scene",process=False)
        parts.clear()
        for name in scene.graph.nodes_geometry:
            transform, key = scene.graph[name]
            mesh = scene.geometry[key]
            pts = trimesh.transform_points(mesh.vertices, transform)
            parts[name] = pts*1000,np.asarray(mesh.faces,dtype=np.int32)
    return parts


def _stitch(segments, tol):
    """Join unordered edges into editable, non-branching polylines."""
    if not len(segments):
        return []
    points = {}
    neighbors = defaultdict(set)
    edges = set()
    for p,q in segments:
        u = (round(float(p[0])/tol),round(float(p[1])/tol))
        v = (round(float(q[0])/tol),round(float(q[1])/tol))
        if u==v:
            continue
        points[u] = [float(p[0]),float(p[1])]
        points[v] = [float(q[0]),float(q[1])]
        neighbors[u].add(v)
        neighbors[v].add(u)
        edges.add((min(u,v),max(u,v)))
    paths = []
    for start in sorted(points,key=lambda p:(len(neighbors[p])==2,p)):
        for nxt in sorted(neighbors[start]):
            edge = (min(start,nxt),max(start,nxt))
            if edge not in edges:
                continue
            line=[points[start]]
            last=start
            while edge in edges:
                edges.remove(edge)
                line.append(points[nxt])
                if len(neighbors[nxt])!=2 or nxt==start:
                    break
                last,nxt=nxt,next(i for i in neighbors[nxt] if i!=last)
                edge=(min(last,nxt),max(last,nxt))
            paths.append(line)
    return paths


def _straighten(points,tol):
    """Merge redundant collinear vertices and leave genuinely curved edges."""
    out=[]
    for p in points:
        while len(out)>1:
            a,b=out[-2:]
            dx,dy=p[0]-a[0],p[1]-a[1]
            if ((p[0]-b[0])*(b[0]-a[0])+(p[1]-b[1])*(b[1]-a[1])<=0 or
                    abs((b[0]-a[0])*dy-(b[1]-a[1])*dx)>tol*math.hypot(dx,dy)):
                break
            out.pop()
        out.append(p)
    return out


def _hatch(paths, pitch, sign):
    """Even-odd intersections across all boundaries of the same solid."""
    hits=defaultdict(list)
    for path in paths:
        if path[0]!=path[-1]:
            continue
        for (x,y),(x2,y2) in zip(path,path[1:]):
            c,d=y-sign*x,y2-sign*x2
            if d==c:
                continue
            for k in range(math.ceil(min(c,d)/pitch),math.ceil(max(c,d)/pitch)):
                hits[k].append(x+(x2-x)*(k*pitch-c)/(d-c))
    lines=[]
    for k,xs in hits.items():
        xs.sort()
        for x,x2 in zip(xs[::2],xs[1::2]):
            if x2-x>pitch*.02:
                lines.append([[x,k*pitch+sign*x],[x2,k*pitch+sign*x2]])
    return lines


def _rect(a,b,r,s):
    return [[a,r],[b,r],[b,s],[a,s],[a,r]]


def _longitudinal(item):
    """Solid axial members conventionally shown unhatched along their axis."""
    op=item.get("operation")
    name=item.get("name","").lower().split("_")
    return (op in {"bolt_row","nut_row"} or
            (op in {"cylinder","cylinder_row","box","revolve"} and
             any(word in name for word in ("shaft","roller","rollers","bolt","pin","key"))))


def _keyseat(item,bounds,section):
    """An enclosed, flat-bottom keyseat milled from +Y across the shaft crown."""
    cut,=item["cuts"]
    if cut["operation"]!="box" or any(cut.get("rotation",[])):
        return None
    x,y,z=item["position"]
    r=item["parameters"]["radius"]
    end=z+item["parameters"]["height"]
    dx,dy,dz=cut["position"]
    width,height,length=cut["parameters"]["size"]
    w=width/2
    a,b=z+dz-length/2,z+dz+length/2
    floor=dy-height/2
    if dx or not (0<w<r and z<a<b<end and dy+height/2>=r):
        return None
    lip=math.sqrt(r*r-w*w)
    if not 0<floor<lip:
        return None
    views=_round_views([(z,end,0,r,y,x,True)],bounds,False)
    views["method"]="analytic-keyseat"
    def outline(depth):
        return [[z,y-r],[end,y-r],[end,y+r],[b,y+r],[b,y+depth],
                [a,y+depth],[a,y+r],[z,y+r],[z,y-r]]
    views["front"]["visible"]=[outline(lip)]
    views["front"]["hidden"]=[[[a,y+lip],[a,y+floor],[b,y+floor],[b,y+lip]]]
    views["top"]["visible"].append(_rect(a,b,x-w,x+w))
    views["end"]["hidden"]=[[[-x-w,y+lip],[-x-w,y+floor],[-x+w,y+floor],[-x+w,y+lip]]]
    if section:
        views["section"]=dict(_frame(bounds,"front"),plane_x_mm=x,visible=[outline(floor)])
    return views


def _crossings(edges,u):
    """Coordinates on a polygon at a station, including both ends of a step."""
    for (a,b),(c,d) in edges:
        if u==a:
            yield b
        if u==c:
            yield d
        if min(a,c)<u<max(a,c):
            yield b+(d-b)*(u-a)/(c-a)


def _axial_holes(item,profile):
    """Accept only disjoint through bores between two parallel radial faces."""
    holes=[]
    edges=list(zip(profile,profile[1:]+profile[:1]))
    for cutter in item.get("cuts",[]):
        if cutter["operation"] not in ("cylinder","cylinder_row") or any(cutter.get("rotation",[])[:2]):
            return None
        p=cutter["parameters"]
        u,v,w=cutter["position"]
        r=p["radius"]
        count=p.get("count",1)
        for i in range(count):
            angle=math.tau*i/count+math.radians(cutter.get("rotation",[0,0,0])[2])
            x=u+p.get("orbit_radius",0)*math.cos(angle)
            y=v+p.get("orbit_radius",0)*math.sin(angle)
            rho=math.hypot(x,y)
            # A bore crossing a shoulder, cone or another bore needs the B-rep mesh.
            if any(rho-r<=s<=rho+r for s,_ in profile):
                return None
            faces=sorted(_crossings(edges,rho))
            if len(faces)!=2 or w>faces[0] or w+p["height"]<faces[1]:
                return None
            if any(b!=d and min(a,c)<rho<max(a,c) for (a,b),(c,d) in edges):
                return None
            if any(math.hypot(x-i,y-j)<=r+s for i,j,s,*_ in holes):
                return None
            holes.append((x,y,r,*faces))
    return holes


def _meridian(profile,holes,x,y,z,bounds):
    """Trim planar faces at the actual chords intercepted by the cutting plane."""
    cut=_frame(bounds,"front")
    cut["plane_x_mm"]=x
    span=float(np.ptp(bounds,axis=0).max())
    edges=[]
    gaps=defaultdict(list)
    for dx,dy,r,a,b in holes:
        if abs(dx)>=r:
            continue
        chord=math.sqrt(r*r-dx*dx)
        low,high=y+dy-chord,y+dy+chord
        for level in (low,high):
            edges.append([[z+a,level],[z+b,level]])
        for station in (a,b):
            gaps[station].append((low,high))
    for (r,a),(s,b) in zip(profile,profile[1:]+profile[:1]):
        if r==s==0:
            continue
        for sign in (-1,1):
            u,v=y+sign*r,y+sign*s
            if a==b:
                u,v=sorted((u,v))
                for low,high in sorted(gaps[a]):
                    if u<low<high<v:
                        edges.append([[z+a,u],[z+a,low]])
                        u=high
            edges.append([[z+a,u],[z+b,v]])
    cut["visible"]=_stitch(edges,span*1.e-9)
    cut["hatch"]=_hatch(cut["visible"],span/55,1)
    return cut


def _turned_part(item,bounds,section):
    """Use the exact radial profile and axial bore layout of one local Z part."""
    if any(item.get("rotation",[])):
        return None
    op=item.get("operation")
    p=item.get("parameters",{})
    if op=="revolve" and p.get("angle")==360:
        profile=p["profile"]
    elif op in ("tube","cylinder"):
        ri,ro=p.get("inner_radius",0),p.get("outer_radius",p.get("radius"))
        if op=="cylinder":
            cuts=item.get("cuts",[])
            if len(cuts)==1 and cuts[0]["operation"]=="box":
                return _keyseat(item,bounds,section)
            # An axial drill can define the same bore as a tube profile.
            # Absorb it before validating any further off-axis holes.
            for drill in cuts:
                if drill["operation"]!="cylinder" or any(drill.get("rotation",[])[:2]):
                    continue
                dx,dy,dz=drill["position"]
                tool=drill["parameters"]
                if dx==dy==0 and dz<=0 and dz+tool["height"]>=p["height"] and tool["radius"]<ro:
                    ri=tool["radius"]
                    item=dict(item,cuts=[c for c in cuts if c is not drill])
                    break
        profile=[(ri,0),(ro,0),(ro,p["height"]),(ri,p["height"])]
    else:
        return None
    if any(r<0 for r,_ in profile):
        return None
    holes=_axial_holes(item,profile)
    if holes is None:
        return None
    x,y,z=item["position"]
    views={key:_frame(bounds,key) for key in _VIEWS}
    edges=list(zip(profile,profile[1:]+profile[:1]))
    reverse=[((a,r),(b,s)) for (r,a),(s,b) in edges]
    stations=sorted({a for r,a in profile})
    end=views["end"]
    for radius in sorted({r for r,_ in profile if r>0}):
        near=min(a for r,a in profile if r==radius)
        layer="circles" if near<=min(_crossings(edges,radius)) else "hidden_circles"
        end[layer].append([-x,y,radius])
    end["circles"].extend([-(x+dx),y+dy,r] for dx,dy,r,*_ in holes)
    # Each sharp circular edge projects to a diameter. Only the largest
    # coincident diameter at a station survives, even at a recessed shoulder.
    for key,offset,index in (("front",y,1),("top",x,0)):
        view=views[key]
        for a in stations:
            radius=max(r for r,b in profile if b==a)
            if radius:
                layer="visible" if radius>=max(_crossings(reverse,a)) else "hidden"
                view[layer].append([[z+a,offset-radius],[z+a,offset+radius]])
        # Split a generator only when an overhanging flange conceals part of it.
        for (a,r),(b,s) in reverse:
            if a==b or r==s==0:
                continue
            if a>b:
                a,b,r,s=b,a,s,r
            levels=[t for t in stations if a<=t<=b]
            def radius_at(t):
                return r+(s-r)*(t-a)/(b-a)
            start=a
            previous=None
            for left,right in zip(levels,levels[1:]):
                mid=(left+right)/2
                layer="visible" if radius_at(mid)>=max(_crossings(reverse,mid))-1e-9 else "hidden"
                if previous and layer!=previous:
                    for sign in (-1,1):
                        view[previous].append([[z+t,offset+sign*radius_at(t)] for t in (start,left)])
                    start=left
                previous=layer
            for sign in (-1,1):
                view[previous].append([[z+t,offset+sign*radius_at(t)] for t in (start,b)])
        seen=set()
        for hole in holes:
            _,_,r,a,b=hole
            for sign in (-1,1):
                level=offset+hole[index]+sign*r
                token=(round(level,9),a,b)
                if token not in seen:
                    view["hidden"].append([[z+a,level],[z+b,level]])
                    seen.add(token)
    cut=_meridian(profile,holes,x,y,z,bounds) if section else None
    if cut and _longitudinal(item) and min(r for r,_ in profile)==0:
        cut["hatch"]=[]
    return dict(**views,section=cut,bounds_mm=bounds.tolist(),method="analytic-revolution")


def _round_views(solids,bounds,section):
    """Analytic drawing of coaxial straight shafts, disks, collars and tubes."""
    views={key:_frame(bounds,key) for key in _VIEWS}
    cut=_frame(bounds,"front") if section else None
    pitch=float(np.ptp(bounds,axis=0).max())/55.
    stations=sorted({x for a,b,*_ in solids for x in (a,b)})
    y0=solids[0][4]
    x0=solids[0][5]
    for key,offset in (("front",y0),("top",x0)):
        v=views[key]
        for a,b in zip(stations,stations[1:]):
            rings=[(ri,ro) for z1,z2,ri,ro,*_ in solids if z1<(a+b)/2<z2]
            if not rings:
                continue
            outer=max(r[1] for r in rings)
            for radius in sorted({r for ring in rings for r in ring if r>0}):
                for side in (-1,1):
                    y=offset+side*radius
                    v["visible" if radius==outer else "hidden"].append([[a,y],[b,y]])
        for z in stations:
            faces=[(ri,ro) for a,b,ri,ro,*_ in solids if z in (a,b)]
            outer=max(r[1] for r in faces)
            cover=max([ro for a,b,ri,ro,*_ in solids if a<z<b]+[0])
            v["visible" if outer>=cover else "hidden"].append([[z,offset-outer],[z,offset+outer]])
    circles={}
    for i,(a,b,ri,ro,_,_,shaft) in enumerate(sorted(solids)):
        for r in (ri,ro):
            if not r or r in circles:
                continue
            hidden=any(lo<=r<=hi and z0<a for z0,z1,lo,hi,*_ in solids)
            circles[r]=hidden
        if cut is not None:
            rings=[_rect(a,b,y0-ro,y0+ro)] if not ri else [
                _rect(a,b,y0-ro,y0-ri), _rect(a,b,y0+ri,y0+ro)]
            cut["visible"].extend(rings)
            if not (shaft and not ri):
                cut["hatch"].extend(_hatch(rings,pitch,1 if i%2 else -1))
    for r,hidden in sorted(circles.items()):
        views["end"]["hidden_circles" if hidden else "circles"].append([-x0,y0,r])
    if cut is not None:
        cut["plane_x_mm"]=x0
    return dict(**views,section=cut,bounds_mm=bounds.tolist(),method="analytic-coaxial-solids")


def _edge_arrays(points, faces):
    """Undirected edge-face adjacency and dihedral normals for a closed mesh."""
    a,b,c=points[faces.T]
    n=np.cross(b-a,c-a)
    n/=np.maximum(1.e-25,np.sqrt(np.sum(n*n,axis=1)))[:,None]
    left=faces.ravel()
    right=faces[:,[1,2,0]].ravel()
    keys=np.minimum(left,right).astype(np.int64)*len(points)+np.maximum(left,right)
    order=np.argsort(keys,kind="stable")
    ordered=keys[order]
    if len(order)%2 or np.any(ordered[::2]!=ordered[1::2]):
        raise ValueError("零件三角面未闭合，无法进行可靠的可见性判断。")
    pairs=order.reshape(-1,2)//3
    unique=ordered[::2]
    edges=np.column_stack((unique//len(points),unique%len(points))).astype(np.int32)
    sharp=np.einsum('ij,ij->i',n[pairs[:,0]],n[pairs[:,1]]) < math.cos(math.radians(29))
    return n,edges,pairs,sharp


def _section(points,faces,x,tol):
    """Intersect triangles with X=x. Only consider edges crossing the cut."""
    side=points[:,0]-x
    side[np.abs(side)<tol]=0
    positive=side>0
    flags=positive[faces]
    rows=faces[flags.any(axis=1) & ~flags.all(axis=1)]
    if not len(rows):
        return []
    a=rows.ravel()
    b=rows[:,[1,2,0]].ravel()
    used=positive[a]!=positive[b]
    a,b=a[used],b[used]
    f=side[a]/(side[a]-side[b])
    p=(points[a,1:]+(points[b,1:]-points[a,1:])*f[:,None])[:,::-1]
    return [_straighten(line,tol) for line in _stitch(p.reshape(-1,2,2),tol)]


def _repeats(a,b):
    """Expand integer ranges [a, b) in order; return source IDs and grid index."""
    count=b-a
    ids=np.repeat(np.arange(len(a),dtype=np.int32),count)
    offsets=(np.cumsum(count,dtype=np.int32)-b)[ids]
    return ids,np.arange(len(ids),dtype=np.int32)-offsets


def _pixels(buffer,row,x0,z0,x1,z1):
    mask=x0>x1
    left,right=np.where(mask,x1,x0),np.where(mask,x0,x1)
    low,high=np.ceil(left).astype(np.int32),np.ceil(right).astype(np.int32)
    good=low<high
    if not np.any(good):
        return
    y=row[good]
    a,b=low[good],high[good]
    z=z0[good]
    dz=(z1[good]-z)/(x1[good]-x0[good])
    x=x0[good]
    for section in _batches(b-a,600000):
        i,col=_repeats(a[section],b[section])
        index=y[section][i]*buffer.shape[1]+col
        depth=z[section][i]+(col-x[section][i])*dz[section][i]
        np.maximum.at(buffer.ravel(),index,depth)


def _batches(cost,limit):
    # Bound temporary arrays even for severely foreshortened triangles.
    csum=np.cumsum(cost,dtype=np.int64)
    stops=np.searchsorted(csum,np.arange(limit,int(csum[-1]),limit))
    p=0
    for end in stops:
        if end>p:
            yield slice(p,end)
            p=end
    yield slice(p,None)


def _raster(buffer, triangles):
    if not len(triangles):
        return
    tri=triangles[np.arange(len(triangles))[:,None],np.argsort(triangles[:,:,1],axis=1)]
    y0,y1=np.ceil(tri[:,[0,2],1]).astype(np.int32).T
    for section in _batches(y1-y0,220000):
        i,row=_repeats(y0[section],y1[section])
        if not len(i):
            continue
        p=tri[section]
        a,b,c=(p[i,k] for k in (0,1,2))
        t=(row-a[:,1])/(c[:,1]-a[:,1])
        left=a+(c-a)*t[:,None]
        side=np.where((row<b[:,1])[:,None],a,c)
        u=(row-b[:,1])/(side[:,1]-b[:,1])
        right=b+(side-b)*u[:,None]
        _pixels(buffer,row,left[:,0],left[:,2],right[:,0],right[:,2])


def _feature_segments(piece,name):
    points,faces,n,edges,pairs,sharp=piece
    axes,signs=_orientation(name)
    front=n[:,axes[-1]]*signs[-1]>1.e-8
    a,b=front[pairs.T]
    idx=(a!=b)|sharp
    return points[edges[idx]][:,:,axes]*signs, front, (a|b)[idx]


def _depth_test(lines,buffer,low,scale,observable,buried):
    """Subdivide only where occlusion changes along a projected feature."""
    if not len(lines):
        return [],[]
    pix=(lines-low)*scale+3
    d=pix[:,1]-pix[:,0]
    lengths=np.max(np.abs(d[:,:2]),axis=1)
    keep=lengths>.012
    L=lines[keep]
    observable=observable[keep]
    buried=buried[keep]
    p=pix[keep,0]
    d=d[keep]
    count=np.ceil(lengths[keep]*1.1).astype(np.int32)
    if not len(count):
        return [],[]
    result=[[],[]]
    for section in _batches(count,400000):
        n=count[section]
        ids,local=_repeats(np.zeros_like(n),n)
        starts=p[section]
        steps=d[section]
        q=starts[ids]+steps[ids]*((local+.5)/n[ids])[:,None]
        x=np.floor(q[:,0]).astype(np.int32)
        y=np.floor(q[:,1]).astype(np.int32)
        z=np.minimum(np.minimum(buffer[y,x],buffer[y+1,x]),
                     np.minimum(buffer[y,x+1],buffer[y+1,x+1]))
        visible=(q[:,2]+.55>=z)&observable[section][ids]
        boundaries=np.flatnonzero((local==0)| (visible!=np.roll(visible,1)))
        ends=np.r_[boundaries[1:]-1,len(ids)-1]
        src=ids[boundaries]
        frac=np.column_stack((local[boundaries],local[ends]+1))/n[src,None]
        start=L[section][src,0,:2]
        step=L[section][src,1,:2]-start
        out=start[:,None,:]+step[:,None,:]*frac[:,:,None]
        result[1].append(out[visible[boundaries]])
        result[0].append(out[~visible[boundaries]&buried[section][src]])
    return np.vstack(result[1]),np.vstack(result[0])


def _paths(segments,tol,min_length=0):
    paths=[]
    for raw in _stitch(segments,tol):
        if min_length and sum(math.dist(a,b) for a,b in zip(raw,raw[1:])) < min_length:
            continue
        line=_straighten(raw,tol*.02)
        paths.append(line)
    return paths


def _circles(view,span):
    """Consolidate complete, coplanar tessellated rims into DXF circles."""
    threshold=span*1.e-6
    for lines,circles in (("visible","circles"),("hidden","hidden_circles")):
        retained=[]
        for path in view[lines]:
            if len(path)<15 or path[0]!=path[-1]:
                retained.append(path)
                continue
            xy=np.asarray(path[:-1])
            origin=xy.mean(axis=0)
            q=xy-origin
            m=np.column_stack((2*q,np.ones(len(q))))
            fitted=np.linalg.lstsq(m,(q*q).sum(axis=1),rcond=None)[0]
            center=origin+fitted[:2]
            radial=xy-center
            radius=np.linalg.norm(radial,axis=1)
            r=float(radius.mean())
            # A trimmed blade edge can run out and back along a small arc.
            # Its points fit a circle perfectly but the loop does not wind
            # around the centre. Include the closing edge in both checks.
            nxt=np.roll(radial,-1,axis=0)
            if (r<=threshold or np.ptp(radius)>threshold
                    or np.max(np.linalg.norm(nxt-radial,axis=1))>r*.5):
                retained.append(path)
                continue
            steps=np.arctan2(radial[:,0]*nxt[:,1]-radial[:,1]*nxt[:,0],
                             (radial*nxt).sum(axis=1))
            if (abs(abs(steps.sum())-math.tau)>1e-6
                    or np.abs(steps).sum()>math.tau+1e-6):
                retained.append(path)
                continue
            view[circles].append([float(center[0]),float(center[1]),r])
        view[lines]=retained



def _deduplicate(view,scale):
    """At coincident edges, keep visible over hidden and longest path first.

    Only discard whole overdrawn strokes. We never move a vertex to a grid.
    """
    all_paths=[]
    count=len(view["visible"])
    if count+len(view["hidden"])<2:
        return
    for layer in ("visible","hidden"):
        paths=view[layer]
        paths.sort(key=lambda path:-sum(math.dist(p,q) for p,q in zip(path,path[1:])))
        all_paths.extend(paths)
    coords=np.concatenate(all_paths)
    delta=np.diff(coords,axis=0)
    ends=np.cumsum([len(p) for p in all_paths])-1
    start=np.delete(coords,ends,axis=0)
    delta=np.delete(delta,ends[:-1],axis=0)
    path_id=np.repeat(np.arange(len(all_paths),dtype=np.int32),[len(p)-1 for p in all_paths])
    length=np.max(np.abs(delta),axis=1)
    count_samples=np.ceil(length*scale*2).astype(np.int32)
    width,height=(np.ptp(coords,axis=0)*scale).astype(int)+6
    owner=np.full((height,width),len(all_paths),dtype=np.int32)
    origin=coords.min(axis=0)
    for batch in _batches(count_samples,500000):
        size=count_samples[batch]
        i,j=_repeats(np.zeros_like(size),size)
        xy=(start[batch][i]-origin+delta[batch][i]*((j+.5)/size[i])[:,None])*scale+2.
        x,y=xy.astype(np.int32).T
        np.minimum.at(owner,(y,x),path_id[batch][i])
    occupied=np.bincount(owner.ravel(),minlength=len(all_paths)+1)[:-1]
    expected=np.bincount(path_id,weights=length*scale,minlength=len(all_paths))
    selected=occupied>np.minimum(3.,expected*.12)
    for key,ids in (("visible",selected[:count]),("hidden",selected[count:])):
        view[key]=[path for path,keep in zip(view[key],ids) if keep]


def _project(pieces,bounds,name):
    axes,signs=_orientation(name)
    # OCC parametric surface bounds can differ from tessellated blade tips.
    # Size the visibility workspace to the actual vertices, not the BOM.
    lo=np.minimum.reduce([piece[0].min(axis=0) for piece in pieces])
    hi=np.maximum.reduce([piece[0].max(axis=0) for piece in pieces])
    orth=np.sort(np.stack([lo,hi])[:,axes]*signs,axis=0)
    view=_frame(bounds,name)
    span=float((orth[1]-orth[0])[:2].max())
    # Estimate visibility in model coordinates. No vertex is snapped to
    # the test grid. Face groups too dense for a drawing omit buried blades.
    scale=(1560 if len(pieces)>80 else 910 if len(pieces)>1 else 660)/span
    low=orth[0]
    width,height=np.ceil((orth[1]-low)[:2]*scale).astype(int)+7
    buffer=np.full((height,width),-np.inf,dtype=np.float32)
    segments=[]
    buried=[]
    observable=[]
    projected=[]
    count=0
    for i,piece in enumerate(pieces):
        lines,front,show=_feature_segments(piece,name)
        segments.append(lines)
        observable.append(show)
        extent=np.ptp(piece[0],axis=0)
        shaft=name!="end" and extent[2]>3*max(extent[0],extent[1]) and extent[2]>.2*span
        buried.append(np.full(len(lines),len(pieces)<50 or shaft,dtype=bool))
        points,faces=piece[:2]
        verts=((points[:,axes]*signs-low)*scale+3).astype(np.float32)
        triangles=verts[faces[front]]
        projected.append(triangles)
        count+=len(triangles)
        if count>35000 or i+1==len(pieces):
            _raster(buffer,np.vstack(projected))
            projected.clear()
            count=0
    lines=np.vstack(segments)
    visible,hidden=_depth_test(lines,buffer,low,scale,np.concatenate(observable),np.concatenate(buried))
    tol=span*1.e-6
    threshold=1.35/scale if len(pieces)>40 else .15/scale
    view["visible"]=_paths(visible,tol,threshold)
    view["hidden"]=_paths(hidden,tol,threshold)
    _deduplicate(view,scale*(.85 if len(pieces)>40 else 1.55))
    _circles(view,span)
    return view


def _profile_views(views,item):
    """Orthogonal through-extrusions have no changes of depth along Z.

    Keep one full generator per corner or tangent, including the *exact*
    extents of bores and keyways. The two end faces occlude all coincident
    edges of the back rim. This also removes any raster fringe at a hole.
    """
    from make3d.profile_geometry import arc_parameters

    shape=item["parameters"]
    x0,y0,z0=item["position"]
    z1=z0+shape["height"]
    end=views["end"]
    end.update(visible=[],hidden=[],circles=[],hidden_circles=[])
    contours=[]
    for loop in [shape["outer"],*shape["holes"]]:
        xy=[]
        features=[[],[]]
        for curve in loop:
            kind=curve["kind"]
            if kind!="circle":
                for points in features:
                    points.append(curve["start"])
                xy.append(curve["start"])
            if kind=="line":
                continue
            if kind=="circle":
                (cx,cy),r=curve["center"],curve["radius"]
                start,sweep=0,360
                end["circles"].append([-(cx+x0),cy+y0,r])
            else:
                (cx,cy),r,start,finish=arc_parameters(curve)
                sweep=(finish-start)%360
            # Exact feature coordinates at all four extreme points. Sample
            # curved runs in the editable polyline only between these points.
            steps=max(2,math.ceil(sweep/1.0))
            angles=set(np.linspace(0,sweep,steps+1).tolist())
            for i,(dx,dy) in enumerate(((1,0),(0,1),(-1,0),(0,-1))):
                offset=(90*i-start)%360
                if offset<=sweep:
                    angles.add(offset)
                    features[i%2].append([cx+dx*r,cy+dy*r])
            points=[[cx+r*math.cos(math.radians(t+start)),cy+r*math.sin(math.radians(t+start))]
                    for t in sorted(angles)]
            if kind=="arc":
                if math.dist(points[-1],curve["start"])<math.dist(points[0],curve["start"]):
                    points.reverse()
                points=points[1:-1]
            xy.extend(points)
        if loop[0]["kind"]!="circle":
            xy.append(xy[0])
            end["visible"].append([[-(x+x0),y+y0] for x,y in xy])
        contours.append((np.array(xy),features))
    for key,index,sign,shift in (("front",1,-1,y0),("top",0,1,x0)):
        outline=contours[0][0]
        y=outline[:,index]
        depth=sign*outline[:,1-index]
        lo,hi=float(y.min()),float(y.max())
        v=views[key]
        v.update(visible=[_rect(z0,z1,lo+shift,hi+shift)],hidden=[])
        tol=max(1.e-8,(hi-lo)*1.e-8)
        walls={}
        for i,(_,features) in enumerate(contours):
            for point in features[index]:
                u=point[index]
                if not lo+tol<u<hi-tol:
                    continue
                visible=False
                if i==0:
                    # Test against the front envelope, including points at a tooth tip.
                    side=y>u
                    cross=side[:-1]!=side[1:]
                    a,b=y[:-1][cross],y[1:][cross]
                    d=depth[:-1][cross]
                    nearest=(d+(depth[1:][cross]-d)*(u-a)/(b-a)).max(initial=-np.inf)
                    visible=sign*point[1-index]+tol>=nearest
                k=round(u/tol)
                if k not in walls or visible:
                    walls[k]=(u+shift,visible)
        for level,visible in sorted(walls.values()):
            v["visible" if visible else "hidden"].append([[z0,level],[z1,level]])


class DrawingProjector:
    """Cache geometry and topology while emitting an editable drawing set."""
    def __init__(self,receipt):
        self.files=receipt["files"]
        self.radial=bool((receipt.get("machine") or {}).get("radial_profile"))
        self.spec={item["name"]:item for item in (receipt.get("spec") or {}).get("parts",[])}
        bom=json.loads(Path(self.files["bom"]).read_bytes())
        if bom.get("units")!="mm":
            raise ValueError("工程图需要毫米单位的 CAD 清单。")
        self.parts={item["name"]:item for item in bom["parts"]}
        if not self.parts or len(self.parts)!=len(bom["parts"]):
            raise ValueError("缺少唯一命名的 CAD 实体。")
        self.geometry=None
        self._topology={}

    def _piece(self,name):
        if self.geometry is None:
            self.geometry=_load_geometry(self.files["glb"])
            if set(self.geometry)!=set(self.parts):
                raise ValueError("GLB 与零件清单的实体名称不符。")
        if name not in self._topology:
            p,f=self.geometry[name]
            if not np.isfinite(p).all() or not len(f) or f.min()<0 or f.max()>=len(p):
                raise ValueError("三维网格数据无效。")
            bounds=np.asarray(self.parts[name]["bounds_mm"])
            tol=1.+.02*np.max(np.ptp(bounds,axis=0))
            if np.any(p.min(axis=0)<bounds[0]-tol) or np.any(p.max(axis=0)>bounds[1]+tol):
                raise ValueError("GLB 实体位置与物料清单不一致。")
            self._topology[name]=(p,f,*_edge_arrays(p,f))
        return self._topology[name]

    def _cylinders(self,items):
        solids=[]
        for row in items:
            item=self.spec.get(row["group"])
            if (not item or item.get("cuts") or item["operation"] not in {"cylinder","tube","cylinder_row"}
                    or any(item.get("rotation",[])[:2])):
                return None
            x,y,z=item["position"]
            p=item["parameters"]
            if item["operation"]=="cylinder_row":
                # The named occurrence may be anywhere around the orbit.
                # Its exact CAD bounds already include the array rotation.
                lo,hi=np.asarray(row["bounds_mm"],float)
                if not np.allclose(hi-lo,[2*p["radius"],2*p["radius"],p["height"]],rtol=1e-7):
                    return None
                x,y,_=((lo+hi)/2).tolist()
            if solids and (solids[0][4],solids[0][5])!=(y,x):
                return None
            inner=p.get("inner_radius",0)
            radius=p.get("outer_radius",p.get("radius"))
            solids.append((z,z+p["height"],inner,radius,y,x,_longitudinal(item)))
        return solids

    def project(self,node_name=None,*,group=None,section=True):
        if node_name is not None and group is not None:
            raise ValueError("请指定实体名或部件组名中的一项。")
        items=[p for p in self.parts.values() if
               (node_name is None or p["name"]==node_name) and (group is None or p["group"]==group)]
        if not items:
            raise ValueError("未找到所选的 CAD 零件。")
        boxes=np.asarray([r["bounds_mm"] for r in items],dtype=float)
        bounds=np.stack([boxes[:,0].min(axis=0),boxes[:,1].max(axis=0)])
        if not np.isfinite(bounds).all() or np.any(bounds[1]<=bounds[0]):
            raise ValueError("不支持退化的 CAD 包围盒。")
        solids=self._cylinders(items)
        if solids:
            return _round_views(solids,bounds,section)
        item=self.spec.get(items[0]["group"],{}) if len(items)==1 else {}
        if item and not (self.radial and node_name is None and group is None):
            turned=_turned_part(item,bounds,section)
            if turned is not None:
                return turned
        pieces=[self._piece(r["name"]) for r in items]
        method="CAD-GLB-feature-edges-depth-tested"
        if (item.get("operation")=="profile_extrude" and not item.get("cuts")
                and not any(item.get("rotation",[]))):
            views={key:_frame(bounds,key) for key in _VIEWS}
            _profile_views(views,item)
            method="CAD-profile-extrusion"
        else:
            views={name:_project(pieces,bounds,name) for name in _VIEWS}
        if self.radial and node_name is None and group is None:
            views["right"]=_project(pieces,bounds,"right")
        cut=None
        if section:
            x=0. if len(items)>1 and bounds[0,0]<0<bounds[1,0] else float(bounds[:,0].mean())
            span=float(np.ptp(bounds,axis=0).max())
            pitch=span/55
            sliced=_frame(bounds,"front")
            sliced["plane_x_mm"]=x
            for i,(piece,row) in enumerate(zip(pieces,items)):
                lo,hi=row["bounds_mm"]
                if not lo[0]<x<hi[0]:
                    continue
                paths=_section(*piece[:2],x,span*1.e-7)
                sliced["visible"].extend(paths)
                spec=self.spec.get(row["group"],row)
                axial=abs((lo[0]+hi[0])/2-x)<span*1e-7
                if not (axial and _longitudinal(spec)):
                    sliced["hatch"].extend(_hatch(paths,pitch,1 if i%2 else -1))
            if sliced["visible"]:
                cut=sliced
        return dict(**views,section=cut,bounds_mm=bounds.tolist(),method=method)


def project_views(receipt,*,node_name=None,group=None,section=True):
    return DrawingProjector(receipt).project(node_name,group=group,section=section)

