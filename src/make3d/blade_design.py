"""Reference-guided rotor geometry presets, with explicit measured/assumed scope.

These are editable geometric studies, not copies of a manufacturer's engine.
The published Rotor 67 endpoints guide the fan twist/chord trends; the full
annulus, airfoil surfaces, attachments and material properties are not recovered.
"""
from __future__ import annotations

from copy import deepcopy
import json
import math
from pathlib import Path

from .cad import validate_cad

REFERENCE_URL = 'https://ntrs.nasa.gov/citations/19900001929'

BASE = dict(root_radius=106.90055,tip_radius=240.53045,root_chord=94.0867,mid_chord=91.9722,tip_chord=91.6922,
    thickness_root_ratio=.10,thickness_tip_ratio=.05,camber_root_ratio=.045,camber_tip_ratio=.025,
    stagger_root_deg=11.9202,stagger_mid_deg=42.4561,stagger_tip_deg=60.8923,
    sweep=13.,lean=4.,root_embed=5.,count=22,bore_radius=30.,web_thickness=14.,rim_width=125.,
    hub_thickness=62.,rim_radial_depth=17.,root_fillet=0.)

def presets():
    fan={**BASE,'family':'fan'}
    compressor={**BASE,'family':'compressor','root_radius':175.,'tip_radius':250.,
       'root_chord':67.,'mid_chord':64.,'tip_chord':61.,'stagger_root_deg':43.,'stagger_mid_deg':52.,'stagger_tip_deg':61.,
       'thickness_root_ratio':.10,'thickness_tip_ratio':.065,'camber_root_ratio':.055,'camber_tip_ratio':.035,
       'count':36,'sweep':4.,'lean':2.,'root_embed':4.,'bore_radius':58.,'web_thickness':14.,
       'rim_width':70.,'hub_thickness':46.,'rim_radial_depth':20.}
    turbine={**BASE,'family':'turbine','root_radius':175.,'tip_radius':250.,
       'root_chord':74.,'mid_chord':67.,'tip_chord':60.,'stagger_root_deg':-43.,'stagger_mid_deg':-51.,'stagger_tip_deg':-59.,
       'thickness_root_ratio':.15,'thickness_tip_ratio':.09,'camber_root_ratio':-.10,'camber_tip_ratio':-.08,
       'count':32,'sweep':3.,'lean':2.,'root_embed':5.,'bore_radius':58.,'web_thickness':16.,
       'rim_width':80.,'hub_thickness':48.,'rim_radial_depth':22.}
    return [
       {'id':'fan-reference','label':'风扇叶盘 · 公开风扇几何参照','family':'fan','construction':'assembled','parameters':fan,
        'reference':{'title':'NASA TP-2879 Rotor 67','url':REFERENCE_URL,
          'published_constraints':['22片；第1/7/13回转流面的端点弦向作为参照',
            '端点弦向角约11.92/42.46/60.89°，角度相对轴向；全弦约94.09/91.97/91.69 mm'],
          'assumptions':['第13面为近尖流面；第14面是机匣，均不直接代表实际叶尖；不是原叶轮精确重建',
            '平面截面半径用首末LE/TE平均半径；第7面近似安排为中部控制点，不声称精确50%展高',
            '弦长取端点三维距离作形态参照；非平面流面、真实型面与冷态间隙未恢复',
            '报告Table I是设计转速运行几何，不是冷态制造尺寸',
            '厚度、弯度、积叠、盘体及安装结构为可编辑假设，未恢复榫头榫槽']}},
       {'id':'compressor-reference','label':'压气机 · 整体叶盘概念','family':'compressor','construction':'integral','parameters':compressor,
        'reference':{'title':'NASA TP-1337 Rotor 37 类别参照','url':'https://ntrs.nasa.gov/citations/19780025165',
          'published_constraints':['36片及约0.7入口轮毂比用于压气机类别参照'],
          'assumptions':['本预设不是Rotor 37真实截面坐标的复制','各截面弦长、角度、叶根和盘体仍为概念参数']}},
       {'id':'turbine-study','label':'涡轮 · 叶片与盘体装配概念','family':'turbine','construction':'assembled','parameters':turbine,
        'reference':{'title':'涡轮结构概念；等待指定真实叶轮数据','url':None,'published_constraints':[],
          'assumptions':['高弯度厚型叶片仅为类别表达','未恢复冷却、气膜孔、榫齿和材料；不宣称涡轮整体叶盘实物复原']}}]

def prepare_request(payload):
    if not isinstance(payload,dict): raise ValueError('叶盘请求必须是对象。')
    items={item['id']:item for item in presets()}
    preset=deepcopy(items.get(payload.get('preset','fan-reference')))
    if preset is None: raise ValueError('请选择有效的叶盘参照。')
    overrides=payload.get('parameters',{})
    if not isinstance(overrides,dict) or set(overrides)-set(preset['parameters']):
        raise ValueError('叶盘参数包含未知字段。')
    p={**preset['parameters'],**overrides}
    if p['family'] != preset['family']: raise ValueError('叶片类别与参照不一致。')
    construction=payload.get('construction',preset['construction'])
    if construction not in {'integral','assembled'}: raise ValueError('请选择整体叶盘或装配式叶盘。')
    name=str(payload.get('name','Rotor_Design'))
    if not name or len(name)>40 or not all(ch.isascii() and (ch.isalnum() or ch=='_') for ch in name):
        raise ValueError('模型名称仅支持不超过40位的ASCII字母、数字和下划线。')
    if construction=='integral':
        parts=[dict(name='rotor_blisk',operation='aero_blisk',parameters=p,position=[0,0,0],rotation=[0,0,0],color=[.58,.64,.69,1.])]
    else:
        disk=dict(name='rotor_disk',operation='aero_disk',parameters=p,position=[0,0,0],rotation=[0,0,0],color=[.42,.47,.52,1.])
        leaf={key:value for key,value in p.items() if key not in {'bore_radius','web_thickness','rim_width','hub_thickness','rim_radial_depth','root_fillet'}}
        parts=[disk,dict(name='rotor_blades',operation='profiled_blade_row',parameters=leaf,position=[0,0,0],rotation=[0,0,0],color=[.63,.69,.73,1.])]
    spec=validate_cad({'name':name,'units':'mm','parts':parts,
      'assumptions':preset['reference']['assumptions']+[
         'Full chord differs from axial/tangential projections; apparent front-view overlap is not an interference test.',
         'Material, speed, manufacturing and aerodynamic performance are not certified.',
         'Construction is '+construction+'; an assembled concept does not resolve blade retention.']})
    note=payload.get('change_note','')
    if not isinstance(note,str) or len(note)>800: raise ValueError('修改说明最多800字。')
    parent=payload.get('parent_iteration')
    if parent is not None and (not isinstance(parent,str) or len(parent)>64): raise ValueError('无效的父版本。')
    return dict(spec=spec,parameters=p,construction=construction,reference=preset['reference'],
                preset=preset['id'],change_note=note,parent_iteration=parent)

def parameter_metrics(p):
    from .blade_geometry import section_values
    span=p['tip_radius']-p['root_radius']
    fractions=[0.,.52,1.]
    radii=[p['root_radius']+t*span for t in fractions]
    chords=[p['root_chord'],p['mid_chord'],p['tip_chord']]
    angles=[p['stagger_root_deg'],p['stagger_mid_deg'],p['stagger_tip_deg']]
    grid=[section_values(p,i/200)['chord'] for i in range(201)]
    mean=(sum(grid)-.5*(grid[0]+grid[-1]))/200
    return {'span_mm':span,'hub_tip_ratio':p['root_radius']/p['tip_radius'],
       'aspect_ratio_span_over_mean_chord':span/mean,
       'mean_chord_method':'200-interval trapezoid over exposed radial span; middle control at t=0.52',
       'twist_tip_minus_root_deg':angles[-1]-angles[0],
       'stagger_convention':'angle from axial +Z toward tangential +X; not a velocity triangle solution',
       'stations':[{'span_fraction':fractions[i],'radius_mm':r,'full_chord_mm':c,'stagger_deg':a,
         'axial_chord_projection_mm':c*abs(math.cos(math.radians(a))),
         'pitch_mm':2*math.pi*r/p['count'],'solidity_full_chord_over_pitch':c/(2*math.pi*r/p['count'])}
         for i,(r,c,a) in enumerate(zip(radii,chords,angles))],
       'scope':'parameter indicators, not aerodynamic acceptance or reference-similarity percentages'}

def refine_engine_rotors(spec, *, short_cowl=False):
    """Replace unmeasured strip-blade defaults; preserve measured layout/counts.

    Full-engine rows remain named assembly components. The separate rotor
    workbench can construct a true fused blisk; no implicit welded turbine or
    retention geometry is invented in this assembly compiler.
    """
    from .blade_geometry import attachment_metrics
    spec=deepcopy(spec);parts={p['name']:p for p in spec['parts']}
    for part in spec['parts']:
        name=part['name'];old=part['parameters']
        if part['operation']!='airfoil_blade_row' or not (name=='fan_rotor' or '_rotor_' in name):continue
        family='fan' if name=='fan_rotor' else ('compressor' if name.startswith('compressor') else 'turbine')
        root,tip=old['root_radius'],old['tip_radius'];span=tip-root
        if family=='fan':
            chords=[span*.704,span*.688,span*.686];angles=[11.92,42.46,60.89];thick=(.10,.05);camber=(.045,.025);sweep=span*.075;lean=span*.025
            if short_cowl:
                chords=[span*.603,span*.746,span*.795]
                angles=[21.,46.,62.]
                camber=(.07,.04)
                sweep=span*.115
                lean=span*.168
                pitch=math.tau*root/old['count']
                thick=(min(.10, .41*pitch/chords[0]),.046)
        elif family=='compressor':
            chords=[span*.90,span*.86,span*.82];angles=[43.,53.,63.];thick=(.10,.065);camber=(.055,.035);sweep=span*.035;lean=span*.012
        else:
            chords=[span*1.02,span*.94,span*.84];angles=[-43.,-51.,-59.];thick=(.15,.09);camber=(-.10,-.08);sweep=span*.03;lean=span*.015
        # Constrain axial envelopes between adjacent rows, not whole chord by
        # circumferential pitch. No supplied blade or stage count is changed.
        z=part['position'][2]
        nearby=[abs(p['position'][2]-z) for p in spec['parts'] if p['operation']=='airfoil_blade_row' and p is not part and abs(p['position'][2]-z)>1e-6]
        gap=min(nearby or [span])
        axial=max(chords[i]*abs(math.cos(math.radians(angles[i]))) for i in range(3))
        scale=min(1.,gap*1.35/max(axial,1e-9))
        if family!='fan':chords=[c*scale for c in chords]
        p=dict(family=family,root_radius=root,tip_radius=tip,root_chord=chords[0],mid_chord=chords[1],tip_chord=chords[2],
             thickness_root_ratio=thick[0],thickness_tip_ratio=thick[1],camber_root_ratio=camber[0],camber_tip_ratio=camber[1],
             stagger_root_deg=angles[0],stagger_mid_deg=angles[1],stagger_tip_deg=angles[2],sweep=sweep,lean=lean,
             root_embed=max(.25,span*.035),count=old['count'])
        part.update(operation='profiled_blade_row',parameters=p)
        disk_name='fan_disk' if family=='fan' else name+'_disk'
        disk=parts.get(disk_name)
        if disk:
            legacy=disk['parameters']
            bore=legacy.get('inner_radius',max(.5,root*.24))
            attach=attachment_metrics(p)
            width=2*max(abs(attach['root_cap_axial_min_mm']),abs(attach['root_cap_axial_max_mm']))+.5
            depth=max(root-attach['root_cap_radius_min_mm']+.5,span*.16)
            depth=min(depth,(root-bore)*.65)
            disk.update(operation='aero_disk',position=list(part['position']),parameters={**p,'bore_radius':bore,
                'web_thickness':max(.5,min(width*.20,span*.12)),'rim_width':width,
                'hub_thickness':max(1.,width*.65),'rim_radial_depth':depth,'root_fillet':0.})
    # An airfoil's stacking station is not the middle of its axial envelope.
    # Locate inferred compressor stators in the space between the neighboring
    # rotor root envelopes. This fixes an actual downstream-root intersection
    # found by native BRep review; supplied rotor stations stay untouched.
    omitted_guides = []
    for guide in spec['parts']:
        if not guide['name'].startswith('compressor_stator_'):continue
        index=int(guide['name'].rsplit('_',1)[1])
        if index<=1:continue
        before=parts.get('compressor_rotor_'+str(index-1));after=parts.get('compressor_rotor_'+str(index))
        if not before or not after:continue
        left=before['position'][2]+attachment_metrics(before['parameters'])['root_cap_axial_max_mm']
        right=after['position'][2]+attachment_metrics(after['parameters'])['root_cap_axial_min_mm']
        q=guide['parameters'];span_available=right-left
        axial=max(q['root_chord']*abs(math.cos(math.radians(q['stagger_root_deg']))),
                  q['tip_chord']*abs(math.cos(math.radians(q['stagger_tip_deg']))))
        scale = min(1., (span_available - 1.6) / axial)
        if min(q['root_chord'], q['tip_chord']) * scale < .01:
            omitted_guides.append(guide['name'])
            continue
        q['root_chord']*=scale;q['tip_chord']*=scale
        guide['position'][2]=(left+right)/2
    spec['assumptions']=[a for a in spec['assumptions'] if 'five spanwise' not in a]
    spec['assumptions'] += ['Reference-guided rotor family v4: full chord is not clipped by circumferential pitch; fan chord-angle trend is guided by NASA TP-2879 surfaces 1/7/13, scaled as an explicit concept assumption.',
      'Compressor/turbine hub proportions, broad chords, smooth necks and dished disks are geometric design assumptions; explicit supplied outer contours, row centers and counts remain unchanged.',
      'Inferred compressor stators are placed between estimated neighboring rotor root envelopes; their unmeasured axial chord may be reduced to leave 0.8 mm nominal margin per side. This estimate still requires actual 3D interference verification.',
      'These full-engine rows are named assembly concepts. Retention slots, root cooling and engineering qualification are unresolved; no automatic physical-model certification is implied.']
    if omitted_guides:
        spec['parts'] = [part for part in spec['parts'] if part['name'] not in omitted_guides]
        spec['assumptions'].append('Insufficient rotor spacing for inferred stator rows ' + ', '.join(omitted_guides) +
                                   '. These stators are omitted and the input rotor stations and counts are preserved.')
    return validate_cad(spec)

def build_design(request,output,progress=lambda text:None):
    from .cad import export_cad
    from .blade_geometry import attachment_metrics,inspect_attachment
    out=Path(output);out.mkdir(parents=True,exist_ok=True)
    progress('正在生成展向变弦、变厚度与扭转叶型')
    files=export_cad(request['spec'],out)
    from .blade_geometry import BLADE_FIELDS
    blade_parameters={key:request['parameters'][key] for key in BLADE_FIELDS}
    single=dict(name='single_blade',operation='profiled_blade',parameters=blade_parameters,
                position=[0,0,0],rotation=[0,0,0],color=[.63,.69,.73,1.])
    blade_files=export_cad({'name':request['spec']['name'][:28]+'_Blade','units':'mm','parts':[single],
        'assumptions':request['spec']['assumptions']},out/'single-blade')
    files['single_blade_glb']=blade_files['glb'];files['single_blade_step']=blade_files['step']
    progress('正在核查叶根与盘体的真实BRep接触')
    metrics=parameter_metrics(request['parameters'])
    metrics['attachment_geometry']=attachment_metrics(request['parameters'])
    metrics['attachment_brep']=inspect_attachment(request['parameters'])
    checks=metrics['attachment_brep']
    if not checks['positive_volume_attachment'] or checks['external_blade_passage_clear'] is False:
        raise ValueError('叶根接触或相邻叶身间隙未通过，本轮不发布为可用几何；请调整叶数、叶型或轮毂比例。')
    receipt={**request,'metrics':metrics,'files':files,'concept_only':True,'engineering_verified':False,'weights_updated':False}
    report=out/'rotor-design.json';report.write_text(json.dumps(receipt,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
    receipt['files']['design_report']=str(report)
    return receipt

if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--request',type=Path,required=True);parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args()
    result=build_design(json.loads(args.request.read_text(encoding='utf-8')),args.out,progress=lambda text:print(text,flush=True))
    (args.out/'worker-result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
