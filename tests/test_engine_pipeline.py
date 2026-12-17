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
from make3d.sketch import build_sketch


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


def fake_export(spec, output, *, part_steps=False, parts_validator=None):
    assert part_steps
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
    rows = {p['name']: p for p in spec['parts'] if p['operation'] == 'profiled_blade_row'}
    assert set(rows) == {'fan_rotor', 'compressor_rotor_1', 'compressor_rotor_2', 'compressor_rotor_3',
                         'turbine_rotor_1', 'turbine_rotor_2'}
    fan = rows['fan_rotor']
    assert fan['parameters']['family'] == 'fan' and fan['parameters']['count'] == 24
    ledger = {p['parameter']: p for p in coverage['parameter_ledger']}
    assert ledger['fan_circumferential_blades']['model_claims_exact_count'] is True
    for family, stage_count, blade_count in [('compressor', 3, 36), ('turbine', 2, 24)]:
        family_rows = [row for row in rows.values() if row['parameters']['family'] == family]
        assert len(family_rows) == ledger[f'{family}_rotor_axial_rows']['used'] == stage_count
        assert len({row['position'][2] for row in family_rows}) == stage_count
        circumferential = ledger[f'{family}_rotor_circumferential_blades']
        assert circumferential['used'] == blade_count and circumferential['model_claims_exact_count'] is False
        assert all(row['parameters']['count'] == blade_count for row in family_rows)


@pytest.mark.parametrize(("extended", "expected"), [(False, .39), (True, .73)])
def test_finished_cowl_selects_an_exposed_core_or_installed_bypass_layout(extended, expected):
    value = graph()
    if extended:
        next(part for part in value["components"] if part["family"] == "outer_casing")["axial_interval"] = [.03, .71]
    spec, coverage = build_structure_concept(value)
    parts = {part["name"]: part for part in spec["parts"]}
    flow_end = parts["bypass_nozzle" if extended else "bypass_duct"]["parameters"]["profile"]
    hot = parts["exhaust_casing"]["parameters"]["profile"]
    hot_start = min(axial for _, axial in hot)
    turbine_case = parts["core_casing_turbine"]["parameters"]["profile"]
    assert max(axial for _, axial in flow_end) == pytest.approx(expected * 1000)
    assert max(axial for _, axial in hot) == 1000
    assert max(axial for _, axial in turbine_case) == pytest.approx(hot_start)
    assert sorted(r for r, z in hot if z == hot_start) == pytest.approx(
        sorted(r for r, z in turbine_case if z == max(point[1] for point in turbine_case)))
    assert len({r for r, axial in hot if axial == 1000}) == 2
    assert max(r for r, _ in hot) / 250 < .45
    layout = next(row for row in coverage["parameter_ledger"] if row["parameter"] == "turbofan_installation")
    assert layout["used"] == ("installed_separate_flow" if extended else "exposed_core")


def test_labeled_cutaway_recovers_concept_without_claiming_unseen_stage_counts(tmp_path):
    value = graph()
    for part in value["components"]:
        if part["family"] in {"fan_rotor", "compressor_rotor", "turbine_rotor"}:
            part["status"] = "inferred"
            part["count_range"] = []
            part["count_basis"] = "unknown"
    value["relations"][0]["status"] = "inferred"
    value["components"] += [component("core", "core_casing"), component("exit", "exhaust_nozzle")]
    recognition = analysis(value)
    assert recognition["gate"]["can_generate_concept"] is False
    with patch("make3d.engine_structure.analyze_engine_structure", return_value=recognition), \
            patch("make3d.cad.export_cad", side_effect=fake_export):
        with pytest.raises(ValueError, match="可见结构不足"):
            build_engine_sketch(source(tmp_path), "", tmp_path / "unlabeled")
        result = build_engine_sketch(source(tmp_path), "", tmp_path / "labeled", labeled_turbofan=True)
    assert result["geometry_coverage"]["structure_gate_labeled_turbofan_fallback"]
    assert not result["complete_reproduction_verified"]
    assert "compressor_rotor" in result["structure_gate"]["inferred_component_families"]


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
    interfaces = next(p for p in coverage['parameter_ledger'] if p['parameter'] == 'flange_interfaces')
    assert interfaces['used'] == 2
    for interface in interfaces['interfaces']:
        members = {p['name']: p for p in spec['parts'] if p['name'] in interface['members']}
        assert len(members) == 4
        assert [p['operation'] for p in members.values()] == ['revolve', 'revolve', 'bolt_row', 'nut_row']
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
    value=graph();value['components'][-1]=component('bearing','bearing',count=[3,3],basis="annotation")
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
    assert {'nut_row','bolt_row'} <= {p['operation'] for p in spec['parts']}


def test_observed_bearing_housing_uses_shaft_clearance_without_assigning_support():
    value = graph()
    value['components'][-1] = component('bearing', 'bearing', count=[1, 1], basis='annotation')
    spec, coverage = build_structure_concept(value)
    parts = {p['name']: p for p in spec['parts']}
    detail = next(row for row in coverage['parameter_ledger'] if row['parameter'] == 'bearing_housings')
    assert detail['used'] == detail['requested'] == 1
    assert detail['exactly_measured'] is False and 'boundary conditions are unresolved' in detail['limitation']
    ring, housing = (parts[name] for name in detail['details'][0]['members'])
    shaft = parts['main_shaft']
    assert ring['parameters']['inner_radius'] == shaft['parameters']['radius']
    assert ring['parameters']['outer_radius'] < housing['parameters']['inner_radius']
    assert ring['position'] == housing['position']
    bearing = next(row for row in coverage['component_coverage'] if row['family'] == 'bearing')
    assert bearing['count_range_satisfied'] is True
    pytest.importorskip('cadquery')
    from make3d.cad import build_cad
    spec['parts'] = [shaft, ring, housing]
    journal_body, ring_body, housing_body = (item.shape for item in build_cad(spec))
    assert all(body.isValid() and body.Volume() > 0 for body in (journal_body, ring_body, housing_body))
    assert journal_body.distance(ring_body) < 1e-6
    assert journal_body.intersect(ring_body).Volume() == pytest.approx(0, abs=1e-6)
    assert ring_body.distance(housing_body) > 0


def test_flange_members_and_fasteners_seat_as_distinct_breps():
    pytest.importorskip('cadquery')
    from make3d.cad import build_cad

    spec, coverage = build_structure_concept(graph())
    interface = next(row for row in coverage['parameter_ledger'] if row['parameter'] == 'flange_interfaces')['interfaces'][0]
    keep = {*interface['members'], interface['casing']}
    spec['parts'] = [p for p in spec['parts'] if p['name'] in keep]
    bodies = {part.name: part.shape for part in build_cad(spec)}
    assert len(bodies) == 51
    first, second, head_pattern, nut_pattern = interface['members']
    nut = bodies[nut_pattern + '_000']
    casing, front, rear, head = [bodies[name] for name in [interface['casing'], first, second, head_pattern + '_000']]
    assert all(shape.isValid() and shape.Volume() > 0 for shape in bodies.values())
    for one, two in ((casing, front), (casing, rear), (front, rear), (rear, head), (head, nut), (front, nut)):
        assert one.Shells()[0].intersect(two.Shells()[0]).Area() > 1e-5
        assert one.distance(two) < 1e-6
        assert one.intersect(two).Volume() == pytest.approx(0, abs=1e-5)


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


def test_inferred_frames_replace_observed_bearing_envelopes_without_double_counting():
    from make3d.engine_support import complete_engine, routes_for, update_coverage
    value=graph()
    value['components'][-1]=component('bearing','bearing',count=[1,1],basis='annotation')
    raw,coverage=build_structure_concept(value)
    spec=complete_engine(raw)
    update_coverage(spec,coverage)
    assert len(routes_for(spec))==4
    names={p['name'] for p in spec['parts']}
    assert not any(name.startswith("bearing_") for name in names)
    item=next(row for row in coverage["component_coverage"] if row["family"]=="bearing")
    assert set(item["geometry_groups"])<=names
    assert item["generated_family_instance_count"]==4 and not item["count_range_satisfied"]
    assert complete_engine(spec)==spec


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


def test_automatic_workflow_uses_axial_concept_when_orthographic_structure_gate_is_blocked(tmp_path):
    value = graph("orthographic_section")
    value["components"] = [component("case", "outer_casing")]
    value["relations"] = []
    recognition = analysis(value)
    assert recognition["gate"]["can_generate_concept"] is False
    decision = {"workflow": "axial_assembly", "observed_features": ["Axial casing"],
                "reason": "Orthographic engine section"}
    legacy_result = {"status": "complete", "workflow": "axial_assembly", "spec": {"name": "AxialConcept"},
                     "files": {}, "recipe": {"length_mm": 2400, "diameter_mm": 1200}}
    image = source(tmp_path)
    with patch("make3d.axial_sketch.classify_sketch", return_value=(decision, {})) as classify, \
            patch("make3d.engine_structure.analyze_engine_structure", return_value=recognition), \
            patch("make3d.axial_sketch.build_axial_sketch", return_value=legacy_result) as legacy:
        result = build_sketch(image, "", tmp_path / "automatic")
        with pytest.raises(ValueError):
            build_sketch(image, "", tmp_path / "explicit", workflow="engine")

    classify.assert_called_once()
    legacy.assert_called_once()
    saved = json.loads(Path(result["receipt"]).read_text(encoding="utf-8"))
    assert saved["structure_gate"] == recognition["gate"]
    assert saved["geometry_coverage"]["structure_gate_axial_fallback"] is True
    assert saved["complete_reproduction_verified"] is False
    assert saved["workflow_selection"]["decision"] == decision
    assert (tmp_path / "explicit/structure/structure-receipt.json").is_file()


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


def test_short_cowl_side_view_ratios_are_evidence_only_when_unscaled(tmp_path):
    from PIL import ImageDraw
    image = Image.new("RGB", (500, 300), "white")
    draw = ImageDraw.Draw(image)
    draw.polygon([(10, 20), (205, 20), (205, 105), (297, 107), (390, 81), (490, 81),
                  (490, 219), (390, 219), (297, 193), (205, 195), (205, 280), (10, 280)], fill="gray")
    path = tmp_path/"turbofan.png"
    image.save(path)
    value = graph()
    value["intake_side"] = "left"
    value["axis_xy"] = [.1, .5, .9, .5]
    spec, coverage = build_structure_concept(value, image_path=path)
    ratios = next(item for item in coverage["parameter_ledger"] if item["parameter"] == "projected_outline")
    assert not ratios["exactly_measured"] and ratios["hot_case_radius_fraction"] > .5
    assert coverage["preview_dimensions"]["diameter"] > 500
    parts = {p["name"]: p for p in spec["parts"]}
    assert "fan_stator" in parts and "cuts" in parts["fan_rotor"]
    assert parts["fan_rotor"]["parameters"]["count"] == 24
    assert parts["fan_rotor"]["parameters"]["tip_chord"] > parts["fan_rotor"]["parameters"]["root_chord"]
    value["dimensions_mm"] = {"length": 1600, "diameter": 700}
    spec, measured = build_structure_concept(value, image_path=path)
    assert measured["preview_dimensions"] == value["dimensions_mm"]
    assert not any(row["parameter"] == "projected_outline" for row in measured["parameter_ledger"])


def test_frame_and_external_line_attach_to_both_seats():
    from make3d.cad import build_cad
    from make3d.solid_connections import _partition
    value = graph()
    value['components'].append(component('struts','strut',count=[4,4],basis='annotation'))
    spec, _ = build_structure_concept(value)
    pairs = [('frame_strut_front_000','core_casing'), ('frame_strut_front_000','bypass_duct'),
             ('external_pipe_1','external_pipe_1_front'), ('external_pipe_1_front','core_casing'),
             ('external_pipe_1','external_pipe_1_aft'), ('external_pipe_1_aft','core_casing_turbine')]
    keep = {name for pair in pairs for name in pair} | {'frame_strut_front'}
    spec['parts'] = [p for p in spec['parts'] if p['name'] in keep]
    areas = _partition(build_cad(spec))
    for pair in pairs:
        assert areas[tuple(sorted(pair))] > .001
