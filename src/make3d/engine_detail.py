"""Evidence-linked engine concepts for oblique references, never exact single-view CAD recovery."""
from __future__ import annotations

import math
from .cad import validate_cad
from .engine_geometry import compile_engine_geometry, _curve, _at


FAMILY_PREFIXES = {
    'fan_rotor': ['fan_rotor','fan_disk'], 'spinner':['inlet_spinner'],
    'compressor_rotor':['compressor_rotor'], 'compressor_stator':['compressor_stator'],
    'turbine_rotor':['turbine_rotor'], 'turbine_stator':['turbine_stator'],
    'combustor':['combustor_'], 'shaft':['main_shaft','high_pressure_shaft','intermediate_pressure_shaft'],
    'outer_casing':['outer_casing'], 'core_casing':['core_casing'],
    'inlet_lip':['inlet_lip'], 'bypass_duct':['bypass_duct'],
    'exhaust_nozzle':['exhaust_casing','outlet_centerbody'],
    'flange':['flange_'], 'piping':['external_pipe_'], 'strut':['frame_strut_'],
}


def build_structure_concept(graph):
    """Use graph evidence for represented families/counts; disclose every geometric default.

    Image boxes are deliberately not converted to millimetres. Nominal dimensions
    establish a useful preview coordinate system when the source has no scale.
    """
    from .engine_structure import validate_structure_graph
    graph = validate_structure_graph(graph)
    if graph['engine_kind'] != 'turbofan':
        raise ValueError('Detailed structure geometry currently supports turbofan references only')
    components = graph['components']
    ledger = []
    def members(family):
        return [c for c in components if c['family'] == family and c['status'] != 'unknown']
    auxiliary_counts = {}
    def estimate_instances(family, default, maximum, minimum=1):
        groups=members(family)
        ranged=[c for c in groups if c['count_unit']=='instances' and c['count_range']]
        exact=bool(groups) and len(ranged)==len(groups) and all(
            c['status']=='observed' and c['count_basis'] in ['visible_complete','annotation']
            and c['count_range'][0]==c['count_range'][1] for c in ranged)
        lower=sum(c['count_range'][0] for c in ranged)
        upper=sum(c['count_range'][1] for c in ranged) if len(ranged)==len(groups) and groups else maximum
        low=max(minimum,lower);high=min(maximum,upper)
        if low>high:
            raise ValueError(f'The specified {family} instance count cannot fit the supported {minimum}..{maximum} detail budget; it was not changed')
        estimate=(sum(round(sum(c['count_range'])/2) for c in ranged)+len(groups)-len(ranged)) if ranged else default
        used=max(low,min(high,estimate))
        auxiliary_counts[family]=used
        ledger.append({'parameter':family+'_instances','family':family,'used':used,'count_unit':'instances',
                       'source':'model-count-range' if ranged else 'procedural-concept-default',
                       'requested_estimate':estimate,'accepted_range':[low,high],
                       'range_selection':'exact bounds preserved; otherwise bounded midpoint/default',
                       'model_claims_exact_count':exact,'exactly_measured':False})
        return used
    def estimate_rows(family, default, maximum):
        groups = members(family)
        ranges = [c['count_range'] for c in groups if c['count_unit']=='axial_rows' and c['count_range']]
        value = sum(max(1,round(sum(r)/2)) for r in ranges) if ranges else default
        exact = bool(ranges) and all(c['status']=='observed' and c['count_basis'] in ['visible_complete','annotation']
                                    and len(c['count_range'])==2 and c['count_range'][0]==c['count_range'][1] for c in groups)
        if exact and not 1 <= value <= maximum:
            raise ValueError('An exactly specified axial row count exceeds the supported detail budget; it was not changed')
        used = max(1,min(maximum,value))
        ledger.append({'parameter':family+'_axial_rows','used':used,
                       'source':'model-visible-count-range' if ranges else 'procedural-concept-default',
                       'exactly_measured':False,'model_claims_exact_count':exact,
                       'range_selection':'midpoint; bounded for concept complexity','requested_estimate':value})
        return used
    compressor = estimate_rows('compressor_rotor',8,12)
    turbine = estimate_rows('turbine_rotor',4,6)
    fans = members('fan_rotor')
    fan_range = next((c['count_range'] for c in fans if c['count_unit']=='circumferential_blades' and c['count_range']),[])
    exact_fan=bool(fan_range) and all(c['status']=='observed' and c['count_basis'] in ['visible_complete','annotation']
                                   and len(c['count_range'])==2 and c['count_range'][0]==c['count_range'][1] for c in fans)
    if exact_fan and not 4 <= fan_range[0] <= 64:
        raise ValueError('An exactly specified fan count exceeds the supported detail budget; it was not changed')
    fan_count = fan_range[0] if exact_fan else (max(16,min(48,round(sum(fan_range)/2))) if fan_range else 36)
    ledger.append({'parameter':'fan_circumferential_blades','used':fan_count,
                   'source':'model-count-range-midpoint' if fan_range else 'procedural-concept-default',
                   'exactly_measured':False,'model_claims_exact_count':exact_fan})
    dimensions=graph['dimensions_mm']
    length, diameter=dimensions['length'],dimensions['diameter']
    scale_verified=length is not None and diameter is not None
    length=float(length or 1000)
    diameter=float(diameter or length*.5)
    if not 40 <= length <= 20000 or not 20 <= diameter <= 20000:
        raise ValueError('Preview/annotated dimensions exceed supported CAD bounds')
    ledger.append({'parameter':'overall_scale','length_mm':length,'diameter_mm':diameter,
                   'source':'model-read-dimensions-unverified' if scale_verified else 'nominal-preview-coordinate-units',
                   'exactly_measured':False})
    # These contours are declared concept proportions. Perspective pixels cannot
    # establish actual depths, radii or the hidden side of this machinery.
    stations=[(0,.99,None),(.065,1,None),(.17,.98,.53),(.25,.89,.64),
              (.39,.76,.61),(.51,.67,.52),(.57,.65,.59),(.68,.61,.57),
              (.77,.55,.49),(.88,.44,.35),(.96,.31,.24),(1,.27,None)]
    profile={'stations':[dict(z=z,outer_radius=r,**({'core_radius':c} if c else {})) for z,r,c in stations],
             'blade_bands':{'fan':[.085],
                            'compressor':[.265+(.50-.265)*i/max(1,compressor-1) for i in range(compressor)],
                            'turbine':[.72+(.865-.72)*i/max(1,turbine-1) for i in range(turbine)]}}
    recipe={'name':'Engine_Structure_Concept','model_kind':'turbofan','length_mm':length,'diameter_mm':diameter,
            'compressor_stages':compressor,'turbine_stages':turbine,'fan_blade_count':fan_count,
            'compressor_blade_count':20,'turbine_blade_count':24,'core_ratio':.58,
            'shaft_ratio':.035,'rear_ratio':.27,'compressor_start_fraction':.265,
            'compressor_end_fraction':.50,'turbine_start_fraction':.72,'turbine_end_fraction':.865,
            'assumptions':['Perspective image: this assembly is a disclosed structural concept, not measured reconstruction.',
                           'Unseen stage counts, circumferential counts, profiles and dimensions remain estimates.']}
    spec=compile_engine_geometry(recipe,profile)
    radius=diameter/2
    parts=spec['parts']
    def part(name,operation,parameters,position=None,color=(.46,.51,.57,1),rotation=None):
        value={'name':name,'operation':operation,'parameters':parameters,'position':position or [0,0,0],
               'rotation':rotation or [0,0,0],'color':list(color)}
        parts.append(value)
        return value
    def casing(name,anchors,wall,color):
        curve=_curve(anchors,3)
        shape=[[r*radius,z*length] for z,r in curve]
        shape += [[r*radius-wall,z*length] for z,r in reversed(curve)]
        return part(name,'revolve',{'profile':shape,'angle':360},color=color)
    # Short fan casing and exposed core follow the cutaway *kind*, not a hidden
    # full-length nacelle invented from a transparent conical shell.
    parts[:]=[p for p in parts if p['name']!='outer_casing']
    casing('outer_casing',[(0,.99),(.065,1),(.17,.98),(.215,.94)],radius*.025,(.22,.36,.49,1))
    casing('bypass_duct',[(.215,.94),(.27,.88),(.32,.80)],radius*.016,(.29,.43,.54,1))
    casing('exhaust_casing',[(.88,.37),(.95,.30),(1,.27)],radius*.018,(.36,.39,.42,1))
    for p in parts:
        if p['name']=='fan_rotor':
            # Preserve clear inter-blade passages at higher blade counts.
            q=p['parameters']; pitch=2*math.pi/fan_count
            q.update(root_chord=min(q['root_chord'],q['root_radius']*pitch*1.05),
                     tip_chord=min(q['tip_chord'],q['tip_radius']*pitch*.95),
                     stagger_root_deg=43,stagger_tip_deg=28,sweep=length*.004,lean=radius*.018)
        if p['name'].startswith('compressor_rotor_'):
            p['color']=[.38,.49,.57,1]
    # Add only auxiliary families actually proposed/visible in the input graph.
    if members('shaft'):
        shaft_groups=members('shaft')
        known=[c['count_range'][0] for c in shaft_groups if c['count_basis'] in ['visible_complete','annotation'] and c['status']=='observed'
               and len(c['count_range'])==2 and c['count_range'][0]==c['count_range'][1]]
        shaft_count=sum(known) if len(known)==len(shaft_groups) else 2
        if not 1 <= shaft_count <= 3:
            raise ValueError('The specified shaft count exceeds the supported 1..3 concept spools')
        if shaft_count >= 2:
            part('high_pressure_shaft','tube',{'outer_radius':radius*.065,'inner_radius':radius*.045,'height':length*.48},[0,0,length*.25],(.35,.40,.45,1))
        if shaft_count == 3:
            part('intermediate_pressure_shaft','tube',{'outer_radius':radius*.09,'inner_radius':radius*.075,'height':length*.36},[0,0,length*.29],(.40,.43,.46,1))
        ledger.append({'parameter':'shaft_topology','used':shaft_count,
                       'source':'procedural-concept','exactly_measured':False,
                       'limitation':'Spool number, independent speeds and coupling are not resolved from this image.'})
    if members('strut') or members('bypass_duct'):
        strut_count=estimate_instances('strut',8,16,minimum=2)
        part('frame_strut_front','airfoil_blade_row',{'root_radius':radius*.61,'tip_radius':radius*.88,
             'root_chord':length*.035,'tip_chord':length*.025,'thickness_ratio':.16,'camber_ratio':0,
             'stagger_root_deg':0,'stagger_tip_deg':0,'sweep':0,'lean':0,'count':strut_count},[0,0,length*.255],(.24,.38,.49,1))
    if members('flange'):
        flange_count=estimate_instances('flange',5,6)
        anchors=[(.02,1.01),(.205,.96),(.37,.64),(.68,.60),(.88,.39)]
        locations=([anchors[1]] if flange_count==1 else
                   [anchors[round(i*(len(anchors)-1)/(flange_count-1))] for i in range(flange_count)] if flange_count<=len(anchors) else
                   [(z,_at(anchors,z)) for z in [.02+(.88-.02)*i/(flange_count-1) for i in range(flange_count)]])
        for i,(z,r) in enumerate(locations):
            part(f'flange_{i+1}','tube',{'outer_radius':radius*r,'inner_radius':radius*(r-.045),'height':length*.009},[0,0,length*z],(.43,.48,.52,1))
            part(f'flange_{i+1}_fasteners','cylinder_row',{'radius':radius*.009,'height':length*.014,
                 'orbit_radius':radius*(r-.02),'count':24},[0,0,length*(z-.0025)],(.56,.58,.59,1))
    if members('piping'):
        pipe_count=estimate_instances('piping',4,8)
        core=[(z,c) for z,_,c in stations if c]
        angles=[90] if pipe_count==1 else [30+125*i/(pipe_count-1) for i in range(pipe_count)]
        for i,angle in enumerate(angles):
            a=math.radians(angle)
            zs=[.31,.37,.45,.54,.62,.69,.78]
            path=[]
            for j,z in enumerate(zs):
                r=radius*(_at(core,z)+.10+.035*math.sin(j*math.pi/(len(zs)-1)))
                aa=a+.055*math.sin(j*1.2)
                path.append([r*math.cos(aa),r*math.sin(aa),length*z])
            part(f'external_pipe_{i+1}','pipe',{'path':path,'radius':radius*(.009 if i%2 else .012)},color=(.56,.59,.60,1))
    spec['assumptions']=(spec['assumptions'][:23]+[
        'Engine structure skill pipeline: image evidence groups and geometry coverage are linked separately; no matching score establishes actual hidden geometry.',
        'Fan/core profiles, stage midpoints, blade shapes, vane counts, wall thickness, fastener counts and routed pipe paths are procedural concept parameters.',
        'Image rectangles and oblique axial intervals are not measured CAD coordinates. No silhouette IoU from a previous orthographic sketch applies here.',
        'Unscaled input uses nominal interchange coordinates (L=1000); numerical millimetres are not real-world dimensions until scale is supplied.' if not scale_verified else 'Dimensions read by the model still require independent drawing verification.',
        'Illustrative coaxial shaft tubes do not certify spool connectivity, bearing support or rotor/stator clearances.',
        'No exact reproduction, assembly interference, performance, CFD, manufacturing or learned weight update is claimed.'])
    spec=validate_cad(spec)
    coverage=[]
    for component in components:
        prefixes=FAMILY_PREFIXES.get(component['family'],[])
        names=[p['name'] for p in spec['parts'] if any(p['name'].startswith(prefix) for prefix in prefixes)]
        count=auxiliary_counts.get(component['family'])
        single_group=len(members(component['family']))==1
        count_range=component['count_range']
        range_satisfied=(count_range[0]<=count<=count_range[1]
                         if count is not None and single_group and component['count_unit']=='instances' and count_range else None)
        coverage.append({'component_id':component['id'],'family':component['family'],
                         'evidence_status':component['status'],'geometry_groups':names,
                         'representation':'procedural-concept' if names else 'not-generated',
                         'requested_count_range':count_range,'count_unit':component['count_unit'],
                         'generated_family_instance_count':count,
                         'count_range_satisfied':range_satisfied,
                         'count_assignment_scope':'family total; individual subgroup ownership is unresolved' if not single_group else 'single recognized group',
                         'exact_reconstruction_verified':False})
    return spec,{'scale_status':'model-dimensions-unverified' if scale_verified else 'nominal-unscaled',
                 'preview_dimensions':{'length':length,'diameter':diameter},'parameter_ledger':ledger,
                 'component_coverage':coverage,'complete_reproduction_verified':False,
                 'unrepresented_visible_components':[c['component_id'] for c in coverage if c['evidence_status']=='observed' and not c['geometry_groups']],
                 'orthographic_profile_extraction_used':False,'engineering_verified':False}
