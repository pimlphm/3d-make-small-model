"""Exercise the shipped mesh cutter without a GPU or an npm installation."""
from pathlib import Path
import shutil
import subprocess
import tempfile

import pytest

STATIC = Path(__file__).resolve().parents[1] / "src" / "make3d" / "static"


def run_module(source):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js required for the browser geometry tests")
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        (root / "vendor").mkdir()
        (root / "package.json").write_text('{"type":"module"}', encoding="utf-8")
        for path in ("axial-view.js", "section-labels.js", "section-palette.js", "machine-inspector.js",
                     "vendor/three.module.js", "vendor/three.core.js"):
            shutil.copyfile(STATIC / path, root / path)
        subprocess.run([node, "--input-type=module"], input=source, cwd=root, text=True,
                       encoding="utf-8", check=True, timeout=30)


def test_viewer_planes_and_seams():
    run_module("""
import assert from 'node:assert/strict';
import {sectionLoops} from './axial-view.js';
import * as T from './vendor/three.module.js';
const area=loop=>Math.abs(loop.reduce((s,[x,y],i)=>{
    const [a,b]=loop[(i+1)%loop.length];
    return s+x*b-y*a;
},0)/2);
const box=new T.BoxGeometry(.6,.2,.1,3,2,2);
for (const geom of [box,box.toNonIndexed()]) {
    for (const angle of [0,Math.PI/4,Math.PI/2]) {
        const matrix=new T.Matrix4().makeRotationX(angle);
        const loops=sectionLoops(geom,matrix,1);
        assert.equal(loops.length,1);
        const width=Math.min(.2/Math.abs(Math.cos(angle)),.1/Math.abs(Math.sin(angle)));
        assert.ok(Math.abs(area(loops[0])-.6*width)<1e-6);
    }
    assert.equal(sectionLoops(geom,new T.Matrix4().makeTranslation(0,0,3),1).length,0);
}
const ring=new T.RingGeometry(.02,.03,48);
assert.equal(sectionLoops(ring,new T.Matrix4().makeRotationX(Math.PI/2),1).length,0);
const torus = new T.TorusGeometry(.08,.01,32,64);
const annulus=sectionLoops(torus,new T.Matrix4(),1);
assert.equal(annulus.length,2);
const hole=annulus.map(area).sort((a,b)=>a-b);
assert.ok(Math.abs(hole[1]-hole[0]-Math.PI*(.09**2-.07**2))<2e-5);
const walls=sectionLoops(torus,new T.Matrix4().makeRotationX(Math.PI/2),1);
assert.equal(walls.length,2);
for(const wall of walls) assert.ok(Math.abs(area(wall)-Math.PI*.01**2)<3e-6);
""")


def test_coaxial_and_parallel_axes():
    run_module("""
import assert from 'node:assert/strict';
import {longitudinalAxes} from './axial-view.js';
const part=(name,x,y,rotation=[0,0,0])=>({name,position:[x,y,100],operation:'tube',rotation});
const parts=[part('drive_shaft',12,8),part('shaft_2',12,8),part('spindle',-60,5),
    part('shaft_skew',20,30,[0,27,0]),part('shaft_cover',2,6,[90,0,0])];
assert.deepEqual(longitudinalAxes({parts}),[
    {x:12,y:8,name:'drive_shaft'},{x:-60,y:5,name:'spindle'}]);
assert.deepEqual(longitudinalAxes({parts:[part('hub',22,47)]}),[{x:22,y:47,name:'hub'}]);
assert.equal(longitudinalAxes({parts:[]})[0].x,0);
""")


def test_section_members_and_array_instances():
    run_module("""
import assert from 'node:assert/strict';
import {sectionCatalog,bindSections,sectionKey} from './section-palette.js';
const names=['shaft','bearing_inner_race','bearing_outer_race','front_rollers','pin_01','pin_02','pin_02_123','fan_stator'];
const spec={parts:names.map(name=>({name}))};
const dynamics={motion_groups:{shaft:{beam:true},bearing_inner_race:{shaft:0}},
    rotor_parts:{unresolved_count:0}};
const machine={components:[{id:'pin_01',label:'支板'},{id:'pin_02',label:'支板'}]};
const {resolve}=sectionCatalog(spec,dynamics,machine);
const entries=['shaft','bearing_inner_race','bearing_outer_race','front_rollers_000','front_rollers_001',
   'pin_01','pin_02','pin_02_123','fan_stator_012'].map(name=>({names:[name]}));
bindSections(entries,spec,dynamics,machine);
const [shaft,inner,outer,ball,ball2,pin,pin2,exact,vane]=entries;
assert.equal(inner.section.role,'rotating');
assert.equal(outer.section.role,'stationary');
assert.equal(ball.section.role,'rolling');
assert.equal(shaft.section.family.slope,-outer.section.family.slope);
assert.equal(new Set([inner,outer,ball].map(e=>e.section.fill)).size,3);
assert.equal(ball.section,ball2.section);
assert.match(ball.sectionTitle,/第 1 件/);
assert.match(ball2.sectionTitle,/第 2 件/);
assert.equal(pin.section.name,pin2.section.name);
assert.notEqual(pin.section.code,pin2.section.code);
assert.equal(exact.section.key,'pin_02_123');
assert.equal(vane.section.name,'风扇导叶');
assert.equal(sectionKey(entries).length,3);
for (const e of entries)assert.deepEqual(e.section,resolve(e.names));
assert.equal(resolve(['foreign']).role,'unknown');
const preview=sectionCatalog(spec,null,{components:[{id:'shaft',role:'rotating'}]});
assert.equal(preview.resolve(['shaft']).role,'rotating');
assert.equal(preview.resolve(['pin_01']).role,'unknown');
assert.equal(preview.resolve(['shaft']).code,shaft.section.code);
""")


def test_leader_anchor_is_on_visible_material_not_in_bore():
    run_module("""
import assert from 'node:assert/strict';
import {faceAnchor} from './section-labels.js';
const ring={box:{min:{x:0,y:-10},max:{x:10,y:10}},
    loops:[[[0,-10],[10,-10],[10,10],[0,10]],[[1,-9],[9,-9],[9,9],[1,9]]],
    ranges:[[-10,10],[-9,9]]};
const view={left:-10,right:20,top:10,bottom:-10};
for(const side of [1,-1]) {
    const tip=faceAnchor(ring,side,view);
    assert.ok(tip.y*side>0);
    assert.ok(tip.x>0 && tip.x<1 || tip.x>9 && tip.x<10);
}
assert.equal(faceAnchor(ring,-1,{...view,bottom:0}),undefined);
assert.equal(faceAnchor(ring,-1,{left:3,right:7,bottom:-6,top:-2}),undefined);
const tip=faceAnchor(ring,-1,{...view,left:8,right:9.5},true);
assert.ok(tip.x>9 && tip.x<9.5);
""")
