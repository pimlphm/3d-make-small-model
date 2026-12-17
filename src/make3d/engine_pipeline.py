"""Local skill-guided recognition, evidence graph and bounded structural CAD."""
from pathlib import Path
import json

from .sketch import DEFAULT_MODEL


def build_engine_sketch(image_path,prompt,out,*,progress=None,endpoint=None,model=DEFAULT_MODEL,seed=0,
                        allow_axial_fallback=False,labeled_turbofan=False,**kwargs):
    from .engine_structure import analyze_engine_structure,save_structure_analysis
    from .engine_detail import build_structure_concept
    from .engine_support import complete_engine, export_engine, read_paths, update_coverage

    notify=progress or (lambda message:None)
    out=Path(out).resolve();out.mkdir(parents=True,exist_ok=True)
    try:
        analysis=analyze_engine_structure(image_path,prompt,endpoint=endpoint,model=model,seed=seed,progress=notify)
    except Exception as error:
        # Preserve rejected real responses for review; never turn a failed
        # recognition request into a fabricated default-engine success.
        failure={'status':'failed','workflow':'engine_structure','error':str(error),
                 'attempts':getattr(error,'attempts',[]),
                 'generation_provenance':getattr(error,'generation_provenance',{}),
                 'complete_reproduction_verified':False,'weights_updated':False}
        (out/'sketch-failure.json').write_text(json.dumps(failure,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
        raise
    analysis=save_structure_analysis(analysis,out/'structure',image_path=image_path)
    files=dict(analysis['files']);files['structure_receipt']=analysis['receipt']
    graph=analysis['graph']
    orthographic=graph['image_kind'] == 'orthographic_section'
    blocked=not analysis['gate']['can_generate_concept']
    axial_fallback=(allow_axial_fallback and blocked and orthographic
                    and graph['engine_kind'] in {'turbofan','axial_compressor','axial_turbine'})
    visible = set(analysis['gate']['visible_component_families'])
    corroborated_turbofan = (
        blocked and labeled_turbofan and graph['engine_kind'] == 'turbofan'
        and graph['image_kind'] in {'rendered_cutaway', 'engineering_drawing'}
        and {'core_casing', 'exhaust_nozzle'} <= visible
        and bool({'outer_casing', 'spinner', 'inlet_lip'} & visible)
    )
    if blocked and not (axial_fallback or corroborated_turbofan):
        raise ValueError('可见结构不足以生成当前类别的概念装配。已保存识别记录，请尝试更清晰的剖面草图。')
    if orthographic:
        from .axial_sketch import build_axial_sketch
        if axial_fallback:
            notify('结构细节待确认，正在根据剖面草图自动生成轴向概念模型')
        result=build_axial_sketch(image_path,prompt,out,endpoint=endpoint,model=model,seed=seed,progress=notify,**kwargs)
        result['files'].update(files)
        coverage={'component_coverage':[],'complete_reproduction_verified':False,
                  'scale_status':'see-semantic-recipe-and-annotations',
                  'structure_gate_axial_fallback':axial_fallback,
                  'orthographic_profile_extraction_used':result.get('measured_profile') is not None,
                  'limitation':'The legacy axial tool represents a subset of recognized families; audit geometry against the graph.'}
    else:
        notify('正在生成风扇、核心机和排气组件')
        spec,coverage=build_structure_concept(graph, image_path=image_path)
        if corroborated_turbofan:
            coverage['structure_gate_labeled_turbofan_fallback'] = True
            coverage['structure_gate_labeled_turbofan_basis'] = 'The image label and engine-core observations agree with the recognized inlet, core casing and exhaust. Row counts remain conceptual.'
        spec=complete_engine(spec)
        update_coverage(spec,coverage)
        exported=export_engine(spec,out/'model')
        paths=read_paths(exported)
        coverage['support_frames']={'source':'inferred-from-free-shaft-stations',
                                    'routes':paths,'design_verified':False}
        files.update(exported)
        result={'status':'complete','workflow':'engine_structure','input':files.get('structure_input'),
                'image':analysis['metrics'].get('image'), 'spec':spec,'files':files,
                'metrics':{'source':'skill-guided-local-vision-and-structural-concept-CAD',
                           'model':model,'interpretation':'根据部件识别和明确的概念比例生成，隐藏结构与尺度仍待核实。',
                           'observed_features':[c['family'] for c in graph['components'] if c['status']=='observed']},
                'recipe':None,'concept_only':True,'weights_updated':False,'load_paths':paths}
    result.update(structure_graph=graph,structure_gate=analysis['gate'],skill_ids=analysis['skill_ids'],
                  geometry_coverage=coverage,complete_reproduction_verified=False,
                  structure_metrics=analysis['metrics'])
    coverage_path=out/'geometry-coverage.json'
    coverage_path.write_text(json.dumps(coverage,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
    result['files']['geometry_coverage']=str(coverage_path)
    result['receipt']=str(out/'sketch-receipt.json')
    Path(result['receipt']).write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
    notify('结构概念已生成；可查看部件证据和仍未确认的结构')
    return result
