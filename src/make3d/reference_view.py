"""Image evidence for routing perspective views and annotated machine diagrams."""
import re

import numpy as np
from scipy import ndimage as nd
from PIL import Image, ImageOps


def _row_pitch(a, mask):
    """Estimate the pitch of repeated blade edges across a bank of scan lines.

    Values are fractions of the image envelope. A peak by itself does not
    identify an engine or determine an exact stage count.
    """
    h, w = a.shape
    if w < 125 or h < 30:
        return None
    # Look for repeated structures in either direction, without assuming
    # which side of the sketch has the compressor.
    width = int(w * .36)
    lo, hi = max(4, int(w*.022)), int(w*.068)
    if hi-lo < 3:
        return None
    strip = (a - nd.gaussian_filter1d(a, w*.014, axis=1)) * mask
    best = None
    for start in np.linspace(.10, .54, 8):
        segment=strip[:, int(start*w):int(start*w)+width]
        power = nd.uniform_filter1d((segment*segment).mean(axis=1), max(3,h//16))
        lines = np.nonzero(power > max(48, np.percentile(power, 76)))[0]
        if len(lines)<4:
            continue
        signal=segment[lines]
        corr=np.fft.irfft(abs(np.fft.rfft(signal, n=width*2))**2,n=width*2)
        corr=corr[:, :hi+1].sum(axis=0)/max(1,corr[:,0].sum())
        for lag in range(lo,hi):
            if corr[lag]>.16 and corr[lag-1]<corr[lag]>=corr[lag+1]:
                # Edges must repeat on more than one scanline, not just a
                # single high-contrast leader, dimension or text baseline.
                votes=(signal[:,:-lag]*signal[:,lag:]).sum(axis=1)
                if np.mean(votes>.12*(signal**2).sum(axis=1))<.35:
                    continue
                if best is None or corr[lag]>best[0]:
                    best=(corr[lag],lag)
    if best is not None:
        return {"pitch_fraction":round(float(best[1]/w),4),
                "correlation":round(float(best[0]),3)}


def inspect_view(path):
    with Image.open(path) as src:
        im=ImageOps.exif_transpose(src)
        im.thumbnail((640,640))
        rgba=im.convert("RGBA")
        image=Image.new("RGB",rgba.size,"white")
        image.paste(rgba,mask=rgba.getchannel("A"))
    a=np.asarray(image.convert("L"),dtype=np.float32)
    h,w=a.shape
    if h>w*1.18:
        a=a.T
        h,w=a.shape
    # Interpolate the background at each row, including two-tone/gradient
    # backgrounds. Remove fine leaders before measuring the body envelope.
    border=max(1,w//100)
    left=np.median(a[:,:border],axis=1)
    right=np.median(a[:,-border:],axis=1)
    bg=left[:,None]+(right-left)[:,None]*np.linspace(0,1,w)
    contrast=float(np.ptp(a))
    delta=abs(a-bg)
    mask=delta>max(5,contrast*.17)
    filled=nd.binary_opening(mask,iterations=max(1,w//210))
    ids,n=nd.label(filled)
    boxes=nd.find_objects(ids)
    parts=np.bincount(ids.ravel())[1:]
    result={"size_px":list(image.size),"rendered":False,"body":False,"assembly":False}
    if not n:
        return result
    largest=int(parts.argmax())
    row,col=boxes[largest]
    x=col.stop-col.start
    y=row.stop-row.start
    if x<.18*w or y<.09*h:
        return result
    colors=np.histogram(a[filled],bins=32,range=(0,256))[0]
    diversity=int(np.count_nonzero(colors>max(4,.004*colors.sum())))
    foreground=ids[row,col]==largest+1
    area=float(foreground.mean())
    # Preserve ordinary dimensioned line drawings. Do not let anti-aliased
    # line pixels turn a sparse diagram into a shaded object.
    interior=nd.binary_erosion(foreground,iterations=max(2,x//145))
    richness=np.histogram(a[row,col][interior],bins=24,range=(0,256))[0]
    rendered=bool(area>.17 and diversity>=9 and np.count_nonzero(
        richness>max(6,.007*richness.sum()))>=7 and interior.sum()>.022*a.size)
    body=bool(x>.45*w and y>.13*h and area>.14)
    result.update(rendered=rendered, body=body, envelope_px=[col.start,row.start,x,y],
                  orientation="vertical" if im.height>im.width*1.18 else "horizontal")
    if body:
        # Median occupied height reduces bias from leader lines, feet and
        # baseplates. A side-view estimate is not a dimensional observation.
        heights=foreground[:,x//6:x-x//6].sum(axis=0)
        diameter=float(np.median(heights))
        ratio=x/max(1,diameter)
        if rendered and 1.4<ratio<6:
            result["body_ratio"]=round(ratio,3)
        edges=np.abs(np.diff(a[row,col],axis=1))>max(12,contrast*.095)
        detailed=int((edges.sum(axis=1)>=max(10,x*.04)).sum())
        result["assembly"]=bool(x>y*1.19 and detailed>=max(3,y*.05))
        # A separate bed extends beneath the machine with substantial open
        # space above it across many columns. Exclude small holes and lettering.
        bed=foreground[-max(1,y//4):]
        spans=nd.binary_closing(foreground,structure=np.ones((max(3,int(.045*y)),1)))
        intervals=(np.diff(np.pad(spans.astype(int),((1,1),(0,0))),axis=0)==1).sum(axis=0)
        result["raised_bed"]=bool(rendered and (intervals>=2).mean()>.48
                                  and bed.any(axis=0).mean()>.60 and .15<bed.mean()<.71)
        if result["assembly"]:
            pitch=_row_pitch(a[row,col],nd.binary_erosion(foreground,iterations=max(1,w//190)))
            if pitch:
                result["rows"]=pitch
    return result


_TERMS = {
    "压气机":r"压气机|压缩机|\bcompressor\b",
    "燃烧器":r"燃烧[器室]|火焰筒|燃烧筒|\b(?:combust(?:ion chamber|or)|burner|flame tube)\b",
    "涡轮":r"涡轮|透平|\b(?:power )?turbine\b",
    "主轴":r"主轴|转轴|\bshaft\b",
    "燃料管":r"燃[料油气](?:管|喷嘴)|\bfuel (?:line|pipe|nozzle)\b",
    "燃气轮机":r"燃气轮机|\bgas turbine\b",
}


def label_route(text,view):
    """Corroborate *clusters* of labels with actual object/assembly evidence."""
    from .axial_sketch import _labeled_machine_family
    text=text[:4096]
    if not text.strip() or not (view["body"] or view["assembly"]):
        return None
    family=_labeled_machine_family(text.splitlines())
    matches=[k for k,v in _TERMS.items() if re.search(v,text,re.I)]
    if family and family!="industrial_gas_turbine":
        return family,["图中机型名称与部件标注相符"]
    if re.search(r"涡扇|涡喷|航空发动机|加力|外涵道|涡轮增压器|turbofan|turbojet|afterburner|turbocharger",text,re.I):
        return None
    # On downsampled annotations, only combine partial words when there is
    # an elongated shaded body with a measured repeating band, never on text alone.
    if (view.get("rows") and view["assembly"] and view["rendered"] and
            "压气" in text and re.search(r"燃烧|环形火|火焰",text)):
        return "industrial_gas_turbine",["压气与燃烧相关标注，长轴方向存在周期性叶排纹理"]
    if ("燃烧器" in matches and ("压气机" in matches or "涡轮" in matches)
            and (len(matches)>=3 or view["assembly"])) or (
            "燃气轮机" in matches and len(matches)>=2 and any(k in matches for k in ("压气机","燃烧器","涡轮"))):
        if view["assembly"] or view["rendered"]:
            return "industrial_gas_turbine",["图中标注含"+"、".join(matches)]
    return None


def supported_axial_view(view):
    return bool(view.get("raised_bed") and view.get("assembly") and view.get("rows")
                and 1.85 < view.get("body_ratio",0) < 5.5)


def turbine_parameters(view):
    result={"ratio":view.get("body_ratio")}
    pitch=view.get("rows",{}).get("pitch_fraction")
    if pitch:
        # A nominal compressor occupies ~36% of the axial envelope. Only a
        # rough repeat count is possible for a perspective cutaway.
        result["compressor_stages"]=min(12,max(3,round(.36/pitch)))
    return result
