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
        for path in ("axial-view.js", "vendor/three.module.js", "vendor/three.core.js"):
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
