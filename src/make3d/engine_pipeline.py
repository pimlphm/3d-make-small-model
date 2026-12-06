"""Local skill-guided recognition, evidence graph and bounded structural CAD."""
from pathlib import Path
import json

from .sketch import DEFAULT_MODEL


def build_engine_sketch(image_path,prompt,out,*,progress=None,endpoint=None,model=DEFAULT_MODEL,seed=0,**kwargs):
    from .engine_structure import analyze_engine_structure,save_structure_analysis
    from .engine_detail import build_structure_concept
    from .cad import export_cad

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
    if not analysis['gate']['can_generate_concept']:
        raise ValueError('结构证据不足或类别暂不支持生成，结构识别记录已保存；请选择其他流程或补充结构信息。')
    if graph['image_kind'] == 'orthographic_section':
        from .axial_sketch import build_axial_sketch
        result=build_axial_sketch(image_path,prompt,out,endpoint=endpoint,model=model,seed=seed,progress=notify,**kwargs)
        result['files'].update(files)
        coverage={'component_coverage':[],'complete_reproduction_verified':False,
                  'scale_status':'see-semantic-recipe-and-annotations',
                  'orthographic_profile_extraction_used':result.get('measured_profile') is not None,
                  'limitation':'The legacy axial tool represents a subset of recognized families; audit geometry against the graph.'}
    else:
        notify('正在按部件结构生成分段机匣、叶栅、法兰与外部管路')
        spec,coverage=build_structure_concept(graph)
        exported=export_cad(spec,out/'model')
        files.update(exported)
        result={'status':'complete','workflow':'engine_structure','input':files.get('structure_input'),
                'image':analysis['metrics'].get('image'), 'spec':spec,'files':files,
                'metrics':{'source':'skill-guided-local-vision-and-structural-concept-CAD',
                           'model':model,'interpretation':'根据部件识别和明确的概念比例生成，隐藏结构与尺度仍待核实。',
                           'observed_features':[c['family'] for c in graph['components'] if c['status']=='observed']},
                'recipe':None,'concept_only':True,'weights_updated':False}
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
