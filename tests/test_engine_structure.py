"""Evidence, topology and local-image contracts for engine recognition."""
import base64
import copy
import hashlib
import json
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image

from make3d.engine_structure import (CHECKLIST_FAMILIES, COMPACT_STRUCTURE_SCHEMA, STRUCTURE_SCHEMA, analyze_engine_structure, assess_structure,
                                     expand_structure_payload, save_structure_analysis, validate_structure_graph)


def component(identifier, family, *, status="observed", count=None, basis="unknown", unit="instances"):
    return {"id": identifier, "family": family, "status": status,
            "confidence": "medium", "bbox": [.2,.2,.6,.6] if status == "observed" else [],
            "count_range": [] if count is None else count, "count_unit": unit, "count_basis": basis,
            "axial_interval": [.1,.3], "evidence": "Visible concentric component group" if status == "observed" else "Functional interpretation only"}


def graph():
    return {"image_kind": "rendered_cutaway", "engine_kind": "turbofan", "intake_side": "right",
            "axis_xy": [.7,.6,.2,.3], "dimensions_mm": {"length":None,"diameter":None},
            "components":[component("fan","fan_rotor",count=[18,28],basis="visible_partial",unit="circumferential_blades"),
                          component("fan_case","outer_casing",count=[1,1],basis="visible_complete"),
                          component("compressor","compressor_rotor",count=[4,8],basis="visible_partial",unit="axial_rows"),
                          component("turbine","turbine_rotor",unit="axial_rows"),
                          component("shaft","shaft",status="inferred",count=[1,2],basis="assumed"),
                          component("pipes","piping")],
            "relations":[{"source":"fan_case","target":"fan","type":"encloses","status":"observed"},
                         {"source":"shaft","target":"fan","type":"drives","status":"inferred"}],
            "unknowns":["Hidden shafts, rear rows and metric dimensions are unresolved."]}


def picture(tmp_path):
    path=tmp_path/'unrelated-filename.png'
    Image.new("RGB",(96,80),(120,160,200)).save(path)
    return path


def response(value=None):
    return {"done":True,"done_reason":"stop","model":"make3d:9b-vision","eval_count":100,
            "message":{"content":json.dumps(graph() if value is None else value)}}


def compact_graph():
    value=graph()
    compact={key:copy.deepcopy(value[key]) for key in ('image_kind','engine_kind','dimensions_mm','unknowns')}
    compact['inventory']={family:{'status':'unknown','box_1000':[],'evidence':'Not identified in this view'}
                          for family in CHECKLIST_FAMILIES}
    for c in value['components']:
        compact['inventory'][c['family']]={'status':c['status'],'box_1000':[round(v*1000) for v in c['bbox']],
                                         'evidence':c['evidence']}
    compact['inventory']['fan_rotor']['box_1000']=[550,300,900,800]
    return compact


def test_compact_inventory_derives_only_protocol_fields_and_keeps_count_meanings():
    value=compact_graph();before=copy.deepcopy(value)
    expanded,provenance=expand_structure_payload(value)
    normalized=validate_structure_graph(expanded)
    assert value==before
    assert normalized['intake_side']=='right' and normalized['axis_xy']==[]
    assert all(c['axial_interval']==[] for c in normalized['components'])
    counts={c['family']:c for c in normalized['components']}
    assert counts['fan_rotor']['count_unit']=='circumferential_blades'
    assert counts['compressor_rotor']['count_unit']=='axial_rows'
    assert counts['shaft']['count_unit']=='instances'
    assert all(c['count_range']==[] and c['count_basis']=='unknown' for c in normalized['components'])
    assert all(r['status']=='inferred' for r in normalized['relations'])
    assert not provenance['axis_measured'] and not provenance['axial_intervals_measured']


def test_compact_inventory_rejects_unknown_slots_and_invalid_grounding_coordinates():
    value=compact_graph();value['inventory']['invented']=copy.deepcopy(value['inventory']['fan_rotor'])
    with pytest.raises(ValueError,match='family checklist'):
        expand_structure_payload(value)
    value=compact_graph();value['inventory']['fan_rotor']['box_1000']=[0,0,1001,1000]
    with pytest.raises(ValueError,match='integer0..1000'):
        expand_structure_payload(value)


def test_actual_compact_protocol_preserves_raw_payload_and_normalization_record(tmp_path):
    value=compact_graph()
    with patch('make3d.engine_structure._request',return_value=response(value)), \
            patch('make3d.engine_structure.vision_status',return_value={'vision':True}):
        result=analyze_engine_structure(picture(tmp_path))
    assert result['raw_graph']==value
    assert result['metrics']['protocol_normalization']['protocol']=='family-checklist-v1'
    assert result['graph']['components'][0]['id']=='fan_rotor'
    assert result['metrics']['attempts'][0]['content']==response(value)['message']['content']
    assert result['graph']['intake_side']=='right'


def test_graph_validation_preserves_uncertainty_and_derives_rotor_stator_roles():
    raw=graph()
    before=copy.deepcopy(raw)
    verified=validate_structure_graph(raw)
    assert raw == before
    assert verified['components'][0]['count_range'] == [18,28]
    assert verified['components'][0]['role'] == 'rotor'
    assert verified['components'][1]['role'] == 'casing'
    assert verified['components'][4]['role'] == 'shaft'
    assert verified['dimensions_mm'] == {'length':None,'diameter':None}
    assert validate_structure_graph(verified) == verified


@pytest.mark.parametrize("mutation",[
    lambda g:g['components'][1].update(id='fan'),
    lambda g:g['components'][0].update(count_range=[18,18]),
    lambda g:g['components'][2].update(count_unit='circumferential_blades'),
    lambda g:g['components'][4].update(count_basis='visible_partial'),
    lambda g:g['components'][0].update(bbox=[.2,.2,.2,.6]),
    lambda g:g['components'][0].update(bbox=[0,0,float('nan'),1]),
    lambda g:g['components'][0].update(axial_interval=[.5,.1]),
    lambda g:g['components'][0].update(role='stator'),
    lambda g:g['components'][0].update(status='unknown'),
    lambda g:g['components'][0].update(count_range=[True,24]),
    lambda g:g['components'][0].update(count_basis='unknown'),
    lambda g:g['relations'][0].update(target='missing'),
    lambda g:g['relations'][0].update(target='fan_case'),
    lambda g:g['relations'][1].update(status='observed'),
    lambda g:g['relations'].append(copy.deepcopy(g['relations'][0])),
    lambda g:g['dimensions_mm'].update(length=float('inf')),
    lambda g:g['axis_xy'].__setitem__(slice(None),[.2,.3,.2,.3]),
    lambda g:g['axis_xy'].__setitem__(slice(None),[.2,.3,.7,.6]),
])
def test_unfounded_counts_bad_geometry_and_inconsistent_relations_are_rejected(mutation):
    value=graph(); mutation(value)
    with pytest.raises(ValueError):validate_structure_graph(value)


def test_complete_observed_part_list_never_certifies_hidden_geometry_or_complete_replica():
    value=graph()
    value['dimensions_mm']={'length':2400,'diameter':1200}
    gate=assess_structure(value)
    assert gate['can_generate_concept']
    assert not gate['complete_reconstruction_verified']
    assert not gate['eligible_for_meridional_measurement']
    assert not gate['image_contours_measured']
    assert gate['status']=='concept_only'
    assert 'bearing' in gate['missing_expected_families']
    assert 'fan' in gate['unverified_count_components']
    assert gate['unverified_relation_count']==1
    assert gate['unresolved_dimensions']==[]
    value['image_kind']='orthographic_section'
    assert assess_structure(value)['eligible_for_meridional_measurement']
    assert not assess_structure(value)['image_contours_measured']


def test_insufficient_or_non_engine_evidence_blocks_engine_concept_generation():
    value=graph(); value['engine_kind']='not_engine'
    gate=assess_structure(value)
    assert not gate['can_generate_concept'] and gate['status']=='insufficient_evidence'
    assert gate['unresolved_dimensions']==['length','diameter']


@pytest.mark.parametrize('kind,family',[('axial_compressor','compressor_rotor'),('axial_turbine','turbine_rotor')])
def test_component_only_sections_keep_legacy_support_without_inventing_a_complete_engine(kind,family):
    value=graph();value['engine_kind']=kind;value['image_kind']='orthographic_section'
    value['components']=[component('rows',family,unit='axial_rows')]
    value['relations']=[]
    gate=assess_structure(value)
    assert gate['can_generate_concept']
    assert 'fan_rotor' not in gate['expected_component_families']
    assert 'combustor' not in gate['expected_component_families']
    value['image_kind']='rendered_cutaway'
    assert not assess_structure(value)['can_generate_concept']


def test_turbojet_family_can_be_identified_without_claiming_a_supported_geometry_backend():
    value=graph();value['engine_kind']='turbojet'
    assert not assess_structure(value)['can_generate_concept']


def test_request_sends_actual_image_same_model_and_actual_skill_context(tmp_path):
    from make3d.skillpack import load_engine_skills
    skills=load_engine_skills('unknown')
    with patch('make3d.engine_structure._request',return_value=response()) as request, \
            patch('make3d.engine_structure.vision_status',return_value={'model':'same-custom:9b','vision':True}):
        result=analyze_engine_structure(picture(tmp_path),'Identify the attached structure',model='same-custom:9b')
    payload=request.call_args.args[2]
    assert payload['model']=='same-custom:9b'
    assert payload['format']==COMPACT_STRUCTURE_SCHEMA
    assert payload['options']['num_ctx']==4096 and payload['options']['num_predict']==2200
    assert payload['keep_alive']==0 and payload['think'] is False
    assert base64.b64decode(payload['messages'][1]['images'][0]).startswith(b'\x89PNG')
    assert 'unrelated-filename.png' not in json.dumps(payload)
    assert skills['prompt'] in payload['messages'][0]['content']
    assert result['metrics']['skill_context_sha256']==skills['sha256']
    assert result['skill_ids']==skills['skill_ids']
    assert result['raw_graph']==graph()
    assert result['metrics']['attempts'][0]['content']==response()['message']['content']
    assert result['complete_reconstruction_verified'] is False
    assert result['weights_updated'] is False


def test_one_repair_retains_original_image_and_does_not_fill_context_with_bad_json(tmp_path):
    bad=graph(); bad['components'][2]['count_unit']='circumferential_blades'
    with patch('make3d.engine_structure._request',side_effect=[response(bad),response()]) as request, \
            patch('make3d.engine_structure.vision_status',return_value={'vision':True}):
        result=analyze_engine_structure(picture(tmp_path))
    assert len(result['metrics']['attempts'])==2
    retry=request.call_args.args[2]['messages']
    assert retry[1]['images']
    assert not any(item['role']=='assistant' for item in retry)
    assert len(retry[-1]['content'])<1400


def test_invalid_output_fails_without_substituting_an_authored_engine(tmp_path):
    bad=graph(); bad['relations'][0]['target']='invented_node'
    with patch('make3d.engine_structure._request',return_value=response(bad)) as request, \
            patch('make3d.engine_structure.vision_status',return_value={'vision':True}):
        with pytest.raises(RuntimeError,match='valid engine structure') as failure:
            analyze_engine_structure(picture(tmp_path))
    assert request.call_count==2
    assert len(failure.value.attempts)==2
    assert failure.value.generation_provenance['weights_updated'] is False


def test_truncated_reply_does_not_become_complete(tmp_path):
    reply=response(); reply['done_reason']='length'
    with patch('make3d.engine_structure._request',return_value=reply), \
            patch('make3d.engine_structure.vision_status',return_value={'vision':True}):
        with pytest.raises(RuntimeError,match='truncated'):
            analyze_engine_structure(picture(tmp_path),max_attempts=1)


def test_no_vision_or_remote_endpoint_cannot_silently_use_another_model(tmp_path):
    with patch('make3d.engine_structure._request') as request, \
            patch('make3d.engine_structure.vision_status',return_value={'vision':False}):
        with pytest.raises(RuntimeError,match='vision'):
            analyze_engine_structure(picture(tmp_path))
    assert not request.called
    with pytest.raises(ValueError,match='local HTTP'):
        analyze_engine_structure(picture(tmp_path),endpoint='https://example.com')


def test_standalone_artifacts_keep_inference_and_original_reference(tmp_path):
    image=picture(tmp_path)
    with patch('make3d.engine_structure._request',return_value=response()), \
            patch('make3d.engine_structure.vision_status',return_value={'vision':True}):
        receipt=analyze_engine_structure(image)
    stored=save_structure_analysis(receipt,tmp_path/'result',image_path=image)
    assert set(stored['files'])=={'structure_graph','structure_gate','structure_inference','structure_input'}
    original_hash=hashlib.sha256(image.read_bytes()).hexdigest()
    assert hashlib.sha256(Path(stored['files']['structure_input']).read_bytes()).hexdigest()==original_hash
    assert json.loads(Path(stored['files']['structure_inference']).read_text(encoding='utf-8'))['attempts'][0]['content']==response()['message']['content']
    assert json.loads(Path(stored['receipt']).read_text(encoding='utf-8'))['gate']['complete_reconstruction_verified'] is False
