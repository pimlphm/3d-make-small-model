"""Low-latency Studio routing. Keep fitted outlines when inference is unavailable."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import perf_counter
import json
import io

from .sketch import DEFAULT_MODEL, MAX_IMAGE_BYTES, sketch_window


def normalize_upload(raw):
    """Validate before handing bytes to any CAD or vision worker."""
    from PIL import Image, ImageOps

    if not raw or len(raw) > MAX_IMAGE_BYTES:
        raise ValueError("草图文件不得超过 10 MB。")
    try:
        with Image.open(io.BytesIO(raw), formats=("PNG","JPEG","WEBP","BMP","TIFF","GIF")) as src:
            if min(src.size) < 16 or src.width * src.height > 20_000_000:
                raise ValueError("图像边长至少 16 像素，总像素不得超过 2000 万。")
            if src.format in {"PNG","JPEG"}:
                src.load()
                return raw
            img = ImageOps.exif_transpose(src).convert("RGBA")
            dst = Image.new("RGB",img.size,"white")
            dst.paste(img, mask=img.getchannel("A"))
            output = io.BytesIO()
            dst.save(output,format="PNG",compress_level=2)
            if output.tell() > MAX_IMAGE_BYTES:
                dst.thumbnail((3000,3000))
                output = io.BytesIO()
                dst.save(output,format="JPEG",quality=94)
            if output.tell() > MAX_IMAGE_BYTES:
                raise ValueError("转换后的草图超过 10 MB。")
            return output.getvalue()
    except (OSError, Image.DecompressionBombError, SyntaxError) as exc:
        raise ValueError("无法解码草图，请检查图像文件。") from exc


def _complexity(path):
    """Only spend the model budget on ambiguous assemblies, not simple line art."""
    from PIL import Image, ImageOps
    from scipy import ndimage
    import numpy as np
    with Image.open(path) as im:
        im.thumbnail((512,512))
        gray = ImageOps.exif_transpose(im).convert("RGBA")
        img = Image.new("L",gray.size,255)
        img.paste(gray.convert("L"),mask=gray.getchannel("A"))
        plane = np.asarray(img,dtype=np.int16)
    lo,hi = plane.min(),plane.max()
    if hi-lo < 3:
        raise ValueError("没有可辨认的线条，请导入包含轮廓的草图。")
    bg = np.median(np.r_[plane[0],plane[-1],plane[:,0],plane[:,-1]])
    mask = abs(plane-bg)>max(2,(hi-lo)*.28)
    y,x = np.nonzero(mask)
    if len(x)<8:
        return False, None
    regions,_ = ndimage.label(~mask)
    count = int((np.bincount(regions.ravel())[1:] > 10).sum())-1
    variation = np.std(plane)
    shaded = np.mean((plane>lo+(hi-lo)*.20)&(plane<lo+(hi-lo)*.82))
    return bool(count>=3 or (shaded>.20 and variation>17)), float((np.ptp(x)+1)/(np.ptp(y)+1))


def inferred_axial_recipe(path):
    """Three bilateral row groups with paired edges provide a scale-free seed."""
    from .sketch_profile import extract_axial_profile
    from .concept import validate_concept_recipe
    # The nominal diameter is an explicit calibration placeholder. Only the
    # count and axial station of each visible row can come from this projection.
    initial=dict(name="AxialSketch",model_kind="turbofan",diameter_mm=1000.,length_mm=2000.,
                 compressor_stages=1,turbine_stages=1,fan_blade_count=18,compressor_blade_count=16,
                 turbine_blade_count=16,shaft_ratio=.05,core_ratio=.5,rear_ratio=.75,
                 compressor_start_fraction=.25,compressor_end_fraction=.46,
                 turbine_start_fraction=.65,turbine_end_fraction=.84,
                 assumptions=["未标定比例，名义直径暂取 1000 mm，全长按图像比例估算。",
                              "风扇、压气机、涡轮角色按轴向布局推断。周向叶数、轴径、支承和内部配合按概念规则补全。"])
    try:
        trace=extract_axial_profile(path,initial,detect_rows=True)
    except (ValueError,ArithmeticError,IndexError):
        return None
    rows=trace["blade_bands"]
    fan,c,t=rows["fan"][0],rows["compressor"],rows["turbine"]
    ratio=trace["normalization"]["drawing_pixel_length_diameter_ratio"]
    if not (1.2<=ratio<=6 and .03<fan<.3 and len(c)>=2 and .15<c[0]<=c[-1]<.6
            and .5<t[0]<=t[-1]<.96 and c[-1]+.08<t[0]):
        return None
    initial.update(length_mm=round(1000*ratio,2),compressor_stages=len(c),turbine_stages=len(t),
                   compressor_start_fraction=c[0], compressor_end_fraction=c[-1],
                   turbine_start_fraction=t[0],turbine_end_fraction=t[-1] if len(t)>1 else min(.97,t[-1]+.07))
    recipe=validate_concept_recipe(initial)
    trace["normalization"].update(length_mm=recipe["length_mm"],annotated_length_diameter_ratio=None,
                                  dimension_basis="nominal-diameter-and-bilateral-span")
    return recipe,trace


def _axial_model(path,out,solution,notify,on_preview=None):
    from .concept import compile_concept_recipe, export_concept_recipe
    from .engine_support import read_paths
    from .sketch_profile import save_profile_overlay
    from .sketch import prepare_image
    recipe,trace=solution
    c,t=recipe["compressor_stages"],recipe["turbine_stages"]
    notify(f"从对称剖面拟合 {c} 排压气机和 {t} 排涡轮，生成装配")
    spec=compile_concept_recipe(recipe,profile=trace)
    if on_preview:
        from .assembly_preview import axial_preview
        try:
            mesh=axial_preview(spec,out)
            if mesh:
                on_preview({"files":{"glb":str(mesh)},"spec":spec,"preview_type":"assembly"})
                notify("装配预览已就绪，正在生成并校验 STEP 与单件实体")
        except (ValueError, TypeError, KeyError, IndexError, ArithmeticError, OSError, RuntimeError):
            # A display mesh must never be able to veto the actual model.
            pass
    files=export_concept_recipe(recipe,out/"model",profile=trace)
    files["profile_overlay"]=str(save_profile_overlay(path,trace,out/"measured-profile-overlay.png"))
    return dict(workflow="axial_assembly",recipe=recipe,spec=spec,measured_profile=trace,
                profile_measurement={"status":"accepted","scale":"nominal-unscaled"},
                files=files,load_paths=read_paths(files),image=prepare_image(path)[1],input=str(path),concept_only=True,weights_updated=False,
                metrics={"source":"bilateral-row-fit","estimated_dimensions":True,
                         "interpretation":"由对称轮廓和相对的叶片边缘推断轴向装配。全长与直径未标定。",
                         "observed_features":[f"前排 1 组、中间 {c} 排、后部 {t} 排"]})


def _direct(path,out,progress,bare_shaft=False):
    from .shaft_profile import trace_shaft_profile, build_shaft_sketch
    from .radial_profile import trace_radial_profile, build_radial_sketch
    from .hand_workflow import try_hand_profile
    for trace,build in ((trace_shaft_profile,build_shaft_sketch),(trace_radial_profile,build_radial_sketch)):
        try:
            profile=trace(path)
            if profile is not None:
                return build(path,out,profile=profile,progress=progress,
                             **({"bare_shaft":bare_shaft} if trace is trace_shaft_profile else {}))
        except (ArithmeticError, ValueError, RuntimeError, IndexError):
            continue
    from .universal_sketch import try_universal_sketch
    volume=try_universal_sketch(path,Path(out)/"volume",progress=progress,volume_only=True)
    return volume or try_hand_profile(path,out,progress=progress)


def _family_from_view(path, out, family, ratio, progress, features):
    """Fallback for a known family. A side-view ratio is an estimate, never a dimension."""
    from .rotating_machines import template_recipe, export_rotating_machine, _DEFAULT_SIZE
    from .sketch import prepare_image
    recipe=template_recipe(family)
    length,diameter,_=_DEFAULT_SIZE[family]
    # The drawing may be an end view. Use proportions only for elongated side views.
    inferred = ratio is not None and 1.35<ratio<7 and .60<ratio/(length/diameter)<1.65
    if inferred:
        recipe["dimensions_mm"]["length"]=round(ratio*diameter,2)
    progress("按机型、轮廓比例与装配约束补全独立实体")
    exported=export_rotating_machine(recipe,out/"model")
    machine=exported["report"]
    if inferred:
        machine["scale_status"]="nominal-unscaled"
        machine.setdefault("parameter_basis",{}).setdefault("dimensions_mm",{})["length"]="estimated-aspect-ratio"
        # Keep the source-machine report in sync with the review data.
        if "machine_report" in exported["files"]:
            record=Path(exported["files"]["machine_report"])
            record.write_text(json.dumps(machine,ensure_ascii=False,indent=2),encoding="utf8")
    note=("按图片包络比例估算全长，直径采用机型参考值。" if inferred else
          "未可靠读出尺寸，使用该机型的参考比例。")
    recipe_path=out/"machine-recipe.json"
    recipe_path.write_text(json.dumps({"recipe":recipe, "inferred_length":inferred,
                                       "image_aspect_ratio":ratio},ensure_ascii=False),encoding="utf8")
    return dict(workflow="rotating_machine",spec=exported["spec"],machine=machine,
                image=prepare_image(path)[1],input=str(path),concept_only=True,weights_updated=False,
                files={**exported["files"],"machine_recipe":str(recipe_path)},
                metrics={"source":"family-envelope","interpretation":note+"内部结构、数量为概念补全。",
                         "observed_features":features,"estimated_dimensions":True})


def interactive_sketch(image_path,prompt,out,*,progress=None,endpoint=None,model=DEFAULT_MODEL,
                       family=None,detailed=False,on_preview=None,bare_shaft=False):
    """Prefer structural evidence. Never equate a vision failure with a flat part."""
    from .axial_sketch import classify_sketch, build_auto_sketch
    from .rotating_machines import MACHINE_FAMILIES
    from .machine_sketch import build_rotating_sketch
    from .universal_sketch import try_universal_sketch
    started=perf_counter()
    notify=progress or (lambda msg:None)
    out=Path(out).resolve()
    out.mkdir(parents=True,exist_ok=True)
    from .reference_view import inspect_view, label_route, turbine_parameters, supported_axial_view
    from .sketch_labels import read_labels
    stage=[]
    view=inspect_view(image_path)
    evidence=[]
    supplied=bool(family)
    detailed=bool(detailed or prompt.strip())
    def finish(result):
        target=out/"sketch-receipt.json"
        result.update(status="complete",receipt=str(target))
        result.setdefault("metrics",{}).update(geometry_seconds=round(perf_counter()-started,4),
                                              routing=stage,view_evidence=view)
        target.write_text(json.dumps(result,ensure_ascii=False,allow_nan=False,indent=2),encoding="utf8")
        return result

    complex_view,ratio=_complexity(image_path)
    # The CPU runtime can take well over 16 seconds just to map the weights.
    # Geometry and local label recognition need no model warm-up.
    budget=210 if detailed else 135
    if not family and (view["rendered"] or view["assembly"] or (complex_view and view["body"])):
        notify("检查机型标注、叶排和主体比例")
        labels=read_labels(image_path)
        labeled=label_route(labels,view)
        if labeled:
            kind,evidence=labeled
            if kind in MACHINE_FAMILIES:
                family=kind
                stage.append("labels:"+kind)
        view["label_support"]=evidence
    if not family and not detailed and not view["rendered"]:
        notify("拟合轴肩、端面与空间棱线")
        try:
            axial=inferred_axial_recipe(image_path) if complex_view and ratio and ratio>1.25 else None
            if axial:
                stage.append("bilateral-rows")
                return finish(_axial_model(image_path,out,axial,notify,on_preview))
            direct=_direct(image_path,out,notify,bare_shaft)
        except Exception as exc:
            stage.append("profile:"+type(exc).__name__)
        else:
            if direct:
                stage.append("profile")
                return finish(direct)

    def select():
        with sketch_window(budget):
            return classify_sketch(image_path,prompt,endpoint=endpoint,model=model,compact=not detailed)
    def fallback():
        try:
            return try_universal_sketch(image_path,out/"outline",progress=notify)
        except Exception as exc:
            stage.append("outline:"+type(exc).__name__)
            return None

    draft=decision=None
    spatial=view["rendered"] or view["assembly"]
    options=dict(endpoint=endpoint,model=model,progress=notify)
    if not family and not (complex_view or spatial or detailed):
        draft=fallback()
        if draft:
            stage.append("outline")
            return finish(draft)
    if not family:
        with ThreadPoolExecutor(max_workers=1,thread_name_prefix="local-sketch-route") as pool:
            recognition=pool.submit(select)
            # A draft cut from a shaded image may be the base, text or shadow.
            # Never show it as a preview of the assembly.
            if not spatial:
                draft=draft or fallback()
                if draft and on_preview:
                    on_preview(draft)
            notify("本机视觉模型正在核对立体构型")
            try:
                decision=recognition.result()
                stage.append("vision:"+decision[0]["workflow"])
            except Exception as exc:
                stage.append("vision:"+type(exc).__name__)
                if "timed out" in str(exc).lower() or isinstance(exc,TimeoutError):
                    stage.append("vision:timeout")
    if (not family and not detailed and supported_axial_view(view)
            and decision and decision[0]["workflow"]=="axial_assembly"):
        # A provisional engine-family inference on a pedestal. Do not
        # overwrite a more specific family, an explicit choice or a plate.
        family="industrial_gas_turbine"
        evidence=["长轴、周期性叶排与下方分离的承台，机型为推测"]
        stage.append("grounded-axial-candidate")
    elif decision:
        kind=decision[0]["workflow"]
        if kind in MACHINE_FAMILIES:
            family=kind
            evidence=decision[0]["observed_features"]
    if family:
        reference=turbine_parameters(view) if family=="industrial_gas_turbine" else None
        if reference and not detailed:
            from .turbine_reference import build_turbine_reference
            if view.get("rows"):
                evidence=[*evidence,"轴向检测到重复纹理，按可见间距估算压气机级数"]
            if not evidence:
                evidence=["用户指定工业燃气轮机" if supplied else "本机视觉模型判为工业燃气轮机"]
            stage.append("industrial-assembly")
            result=build_turbine_reference(image_path,out,features=evidence,progress=notify,
                                           on_preview=on_preview,**reference)
        else:
            try:
                with sketch_window(max(.1,budget-(perf_counter()-started))):
                    result=build_rotating_sketch(image_path,prompt,out,family=family,reference=reference,
                                                 on_preview=on_preview,**options)
            except Exception as exc:
                stage.append("recipe:"+type(exc).__name__)
                if reference:
                    from .turbine_reference import build_turbine_reference
                    result=build_turbine_reference(image_path,out,features=evidence,progress=notify,
                                                   on_preview=on_preview,**reference)
                else:
                    result=_family_from_view(image_path,out,family,view.get("body_ratio",ratio),notify,evidence)
        if decision:
            result["workflow_selection"]={"decision":decision[0],"metrics":decision[1]}
        return finish(result)
    if decision and (kind!="hand_profile" or detailed):
        try:
            with sketch_window(max(.1,budget-(perf_counter()-started))):
                if not detailed and kind=="cad":
                    from .spatial_sketch import build_spatial_sketch
                    result=build_spatial_sketch(image_path,out,**options)
                    result["workflow_selection"]={"decision":decision[0],"metrics":decision[1]}
                else:
                    result=build_auto_sketch(image_path,prompt,out,selection=decision,vision_only=True,
                                             bare_shaft=bare_shaft,**options)
            return finish(result)
        except Exception as exc:
            stage.append("detail:"+type(exc).__name__)
    draft=draft or fallback()
    if not draft:
        raise ValueError("未能构建有效实体。请保留可见的主体轮廓，避免全白、遮挡或仅含文字的图。")
    planar=draft.get("metrics",{}).get("recovery",{}).get("volume_mode")=="planar"
    if planar and (spatial or detailed or not decision or kind!="hand_profile"):
        stage.append("unresolved-depth")
        draft["metrics"].update(depth_unresolved=True,
            interpretation="未能可靠判定空间结构，仅保留轮廓草模。孔和厚度待核实。")
    stage.append("outline")
    return finish(draft)
