"""Skill-guided image routing, geometry coverage and disclosed preview scale."""
import copy
import hashlib
import json
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image

from make3d.engine_detail import build_structure_concept
from make3d.engine_pipeline import build_engine_sketch
from make3d.engine_structure import assess_structure, validate_structure_graph


def component(identifier, family, *, status="observed", count=None, basis="unknown", unit="instances"):
    return {"id":identifier,"family":family,"status":status,"confidence":"medium",
            "bbox":[.2,.2,.7,.7] if status=="observed" else [],
            "count_range":count or [],"count_unit":unit,"count_basis":basis,
            "axial_interval":[.2,.4],"evidence":"Visible annular part" if status=="observed" else "Unresolved internal arrangement"}


def graph(kind="rendered_cutaway"):
    return {"image_kind":kind,"engine_kind":"turbofan","intake_side":"right",
            "axis_xy":[.8,.7,.2,.3],"dimensions_mm":{"length":None,"diameter":None},
            "components":[
                component("fan","fan_rotor",count=[24,24],basis="visible_complete",unit="circumferential_blades"),
                component("case","outer_casing",count=[1,1],basis="visible_complete"),
                component("compressor","compressor_rotor",count=[3,3],basis="annotation",unit="axial_rows"),
                component("turbine","turbine_rotor",count=[2,2],basis="annotation",unit="axial_rows"),
                component("shaft","shaft",status="inferred",count=[1,2],basis="assumed"),
                component("pipes","piping"),component("flanges","flange",count=[2,5],basis="visible_partial"),
                component("bearing","bearing",status="unknown")],
            "relations":[{"source":"case","target":"fan","type":"encloses","status":"observed"}],
            "unknowns":["Hidden supports, stage dimensions and metric scale are not determined."]}


def source(tmp_path):
    image=tmp_path/'reference.png';Image.new('RGB',(96,80),'lightblue').save(image)
    return image


def analysis(value):
    raw=copy.deepcopy(value)
    normalized=validate_structure_graph(value)
    return {"status":"complete","workflow":"engine_structure","raw_graph":raw,
            "graph":normalized,"gate":assess_structure(normalized),
            "metrics":{"model":"make3d:9b-vision","image":{"original_sha256":"source-hash"},
                       "attempts":[{"content":json.dumps(raw),"validation_passed":True}]},
            "skill_ids":["engine-evidence"],"weights_updated":False}


def fake_export(spec, output):
    output=Path(output);output.mkdir(parents=True,exist_ok=True)
    model=output/'model.json';model.write_text(json.dumps(spec),encoding='utf-8')
    glb=output/'model.glb';glb.write_bytes(b'controlled-test-export')
    return {'model_json':str(model),'glb':str(glb)}


def test_oblique_boxes_do_not_turn_into_real_dimensions_or_silhouette_measurements():
    first=graph();second=copy.deepcopy(first)
    for c in second['components']:
        if c['status']=='observed':c['bbox']=[.05,.1,.95,.9]
    spec,coverage=build_structure_concept(first)
    other_spec,other_coverage=build_structure_concept(second)
    assert spec==other_spec
    assert coverage['scale_status']=='nominal-unscaled'
    assert coverage['preview_dimensions']=={'length':1000.0,'diameter':500.0}
    assert not coverage['complete_reproduction_verified']
    assert not coverage['orthographic_profile_extraction_used']
    assert not coverage['engineering_verified']
    scale=next(p for p in coverage['parameter_ledger'] if p['parameter']=='overall_scale')
    assert scale['source']=='nominal-preview-coordinate-units' and not scale['exactly_measured']
    assert coverage==other_coverage


def test_count_units_drive_distinct_axial_rows_and_circumferential_instances():
    spec,coverage=build_structure_concept(graph())
    rows=[p for p in spec['parts'] if p['operation']=='airfoil_blade_row']
    fan=next(p for p in rows if p['name']=='fan_rotor')
    compressors=[p for p in rows if p['name'].startswith('compressor_rotor_')]
    turbines=[p for p in rows if p['name'].startswith('turbine_rotor_')]
    assert fan['parameters']['count']==24
    assert len(compressors)==3 and len(turbines)==2
    assert all(p['parameters']['count']==20 for p in compressors)
    assert all(p['parameters']['count']==24 for p in turbines)
    ledger={p['parameter']:p for p in coverage['parameter_ledger']}
    assert ledger['compressor_rotor_axial_rows']['used']==3
    assert ledger['turbine_rotor_axial_rows']['used']==2


@pytest.mark.parametrize('count',[1,2,3])
def test_exactly_annotated_shaft_count_is_retained_without_adding_a_second_spool(count):
    value=graph()
    shaft=next(c for c in value['components'] if c['family']=='shaft')
    shaft.update(status='observed',bbox=[.3,.3,.6,.6],count_range=[count,count],count_basis='annotation')
    spec,coverage=build_structure_concept(value)
    actual=[p for p in spec['parts'] if p['name'] in {'main_shaft','high_pressure_shaft','intermediate_pressure_shaft'}]
    assert len(actual)==count
    assert next(p for p in coverage['parameter_ledger'] if p['parameter']=='shaft_topology')['used']==count


def test_exact_fan_count_below_procedural_default_is_preserved():
    value=graph();value['components'][0]['count_range']=[8,8]
    spec,_=build_structure_concept(value)
    assert next(p for p in spec['parts'] if p['name']=='fan_rotor')['parameters']['count']==8


def test_exact_observed_row_count_over_detail_budget_is_rejected_instead_of_clipped():
    value=graph();value['components'][2]['count_range']=[13,13]
    with pytest.raises(ValueError,match='budget'):
        build_structure_concept(value)


def test_uncertain_complete_visible_range_remains_an_estimate():
    value=graph();value['components'][0]['count_range']=[20,30]
    spec,coverage=build_structure_concept(value)
    fan=next(p for p in spec['parts'] if p['name']=='fan_rotor')
    ledger=next(p for p in coverage['parameter_ledger'] if p['parameter']=='fan_circumferential_blades')
    assert fan['parameters']['count']==25
    assert ledger['model_claims_exact_count'] is False


def test_exact_auxiliary_instance_counts_and_coverage_are_preserved():
    value=graph()
    next(c for c in value['components'] if c['family']=='piping').update(count_range=[2,2],count_basis='annotation')
    next(c for c in value['components'] if c['family']=='flange').update(count_range=[2,2],count_basis='annotation')
    value['components'].append(component('struts','strut',count=[4,4],basis='annotation'))
    spec,coverage=build_structure_concept(value)
    assert len([p for p in spec['parts'] if p['operation']=='pipe'])==2
    assert len([p for p in spec['parts'] if p['name'].startswith('flange_') and p['operation']=='tube'])==2
    assert next(p for p in spec['parts'] if p['name']=='frame_strut_front')['parameters']['count']==4
    for row in coverage['component_coverage']:
        if row['family'] in {'piping','flange','strut'}:
            assert row['count_range_satisfied'] is True
            assert row['generated_family_instance_count']==row['requested_count_range'][0]
    counts={p['family']:p for p in coverage['parameter_ledger'] if 'family' in p}
    assert all(counts[f]['model_claims_exact_count'] and not counts[f]['exactly_measured'] for f in ('piping','flange','strut'))


@pytest.mark.parametrize('family,count',[('piping',9),('flange',7),('strut',1)])
def test_auxiliary_exact_counts_outside_supported_detail_budget_are_not_changed(family,count):
    value=graph()
    value['components']=[c for c in value['components'] if c['family']!=family]
    value['components'].append(component('limited',family,count=[count,count],basis='annotation'))
    with pytest.raises(ValueError,match='budget'):
        build_structure_concept(value)


def test_each_proposed_component_is_linked_to_existing_geometry_or_explicitly_not_generated():
    value=graph();value['components'][-1]=component('bearing','bearing')
    spec,coverage=build_structure_concept(value)
    names={p['name'] for p in spec['parts']}
    proposals={p['id']:p for p in value['components']}
    assert {c['component_id'] for c in coverage['component_coverage']}==set(proposals)
    for row in coverage['component_coverage']:
        assert row['evidence_status']==proposals[row['component_id']]['status']
        assert set(row['geometry_groups'])<=names
        assert row['representation']==('procedural-concept' if row['geometry_groups'] else 'not-generated')
        assert row['exact_reconstruction_verified'] is False
    assert 'bearing' in coverage['unrepresented_visible_components']
    assert any(p['operation']=='pipe' for p in spec['parts'])
    assert any(p['operation']=='cylinder_row' for p in spec['parts'])


def test_auxiliary_geometry_uses_real_closed_solids_for_a_bounded_subset():
    pytest.importorskip('cadquery')
    from make3d.cad import build_cad
    spec,_=build_structure_concept(graph())
    spec['parts']=[p for p in spec['parts'] if p['name'] in {'external_pipe_1','flange_1_fasteners'}]
    built=build_cad(spec)
    assert len(built)==25
    assert all(len(p.shape.Solids())==1 and p.shape.isValid() and p.shape.Volume()>0 for p in built)


def test_perspective_pipeline_never_uses_bilateral_section_extraction_and_preserves_analysis(tmp_path):
    image=source(tmp_path);recognition=analysis(graph())
    with patch('make3d.engine_structure.analyze_engine_structure',return_value=recognition), \
            patch('make3d.cad.export_cad',side_effect=fake_export), \
            patch('make3d.sketch_profile.extract_axial_profile',side_effect=AssertionError('Perspective must not use a bilateral section extractor')) as extractor, \
            patch('make3d.axial_sketch.build_axial_sketch',side_effect=AssertionError('Perspective must not use a flat section recipe')) as legacy:
        receipt=build_engine_sketch(image,'Read this cutaway',tmp_path/'result')
    assert not extractor.called and not legacy.called
    assert receipt['structure_graph']==recognition['graph']
    assert receipt['structure_gate']==recognition['gate']
    assert receipt['skill_ids']==recognition['skill_ids']
    assert receipt['geometry_coverage']['scale_status']=='nominal-unscaled'
    assert not receipt['complete_reproduction_verified']
    stored_analysis=json.loads(Path(receipt['files']['structure_receipt']).read_text(encoding='utf-8'))
    assert stored_analysis['raw_graph']==recognition['raw_graph']
    assert stored_analysis['metrics']['attempts']==recognition['metrics']['attempts']
    assert hashlib.sha256(Path(receipt['files']['structure_input']).read_bytes()).digest()==hashlib.sha256(image.read_bytes()).digest()
    assert json.loads(Path(receipt['receipt']).read_text(encoding='utf-8'))['structure_graph']==recognition['graph']


@pytest.mark.parametrize('kind',['turbofan','axial_compressor','axial_turbine'])
def test_orthographic_pipeline_preserves_legacy_measured_profile_and_adds_structure_audit(tmp_path,kind):
    value=graph('orthographic_section');value['engine_kind']=kind
    recognition=analysis(value);image=source(tmp_path)
    measured={'stations':[{'z':0,'outer_radius':1},{'z':1,'outer_radius':.3}]}
    legacy_result={'status':'complete','workflow':'axial_assembly','spec':{'name':'legacy'},
                   'files':{},'measured_profile':measured,'recipe':{'length_mm':2400,'diameter_mm':1200}}
    with patch('make3d.engine_structure.analyze_engine_structure',return_value=recognition), \
            patch('make3d.axial_sketch.build_axial_sketch',return_value=legacy_result) as legacy, \
            patch('make3d.engine_detail.build_structure_concept',side_effect=AssertionError('Dimensioned section should preserve legacy geometry')) as detailed:
        result=build_engine_sketch(image,'Retain the visible annotations',tmp_path/'result')
    assert legacy.call_count==1 and not detailed.called
    assert result['measured_profile']==measured and result['recipe']['length_mm']==2400
    assert result['geometry_coverage']['orthographic_profile_extraction_used']
    assert result['structure_metrics']['attempts']==recognition['metrics']['attempts']
    assert Path(result['files']['structure_graph']).is_file()


def test_evidence_gate_denies_a_default_engine_when_no_visible_rotor_evidence_exists(tmp_path):
    value=graph();value['components']=[component('case','outer_casing')];value['relations']=[]
    recognition=analysis(value)
    assert recognition['gate']['can_generate_concept'] is False
    with patch('make3d.engine_structure.analyze_engine_structure',return_value=recognition), \
            patch('make3d.cad.export_cad') as exporter:
        with pytest.raises(ValueError):
            build_engine_sketch(source(tmp_path),'Create an engine anyway',tmp_path/'result')
    assert not exporter.called
    assert (tmp_path/'result/structure/structure-receipt.json').is_file()


def test_rejected_recognition_attempts_are_saved_without_generating_a_default_engine(tmp_path):
    error=RuntimeError('Rejected model count-unit proposal')
    error.attempts=[{'content':'raw rejected model response','validation_error':'wrong units'}]
    error.generation_provenance={'model':'make3d:9b-vision','weights_updated':False}
    with patch('make3d.engine_structure.analyze_engine_structure',side_effect=error), \
            patch('make3d.cad.export_cad') as exporter:
        with pytest.raises(RuntimeError,match='Rejected'):
            build_engine_sketch(source(tmp_path),'Inspect',tmp_path/'failed')
    assert not exporter.called
    stored=json.loads((tmp_path/'failed/sketch-failure.json').read_text(encoding='utf-8'))
    assert stored['attempts']==error.attempts
    assert stored['generation_provenance']==error.generation_provenance
    assert stored['status']=='failed' and stored['weights_updated'] is False
