"""Guard constant-section detection, Hex8 scatter and sparse eigensolve."""
import numpy as np
import pytest
from scipy import sparse
from scipy.sparse import linalg as sl

from make3d import sketch_dynamics as d


def _prism(shape):
    box = shape.BoundingBox()
    return d._z_prism(shape, np.array([box.xmin,box.ymin,box.zmin]),
                       np.array([box.xlen,box.ylen,box.zlen]))


def test_step_perforated_prism_matches_all_voxel_tests(tmp_path, monkeypatch):
    cq = pytest.importorskip("cadquery")
    solid = (cq.Workplane("XY").circle(48).circle(9).extrude(18).faces(">Z")
             .workplane().polarArray(33,0,360,8).hole(9).val())
    path = str(tmp_path/"disk.step")
    cq.exporters.export(solid,path)
    solid = cq.importers.importStep(path).solids().val()
    assert _prism(solid)
    fast = d._solid_mesh(solid,14)
    monkeypatch.setattr(d,"_z_prism",lambda *args: False)
    slow = d._solid_mesh(solid,14)
    assert slow is not None
    for a,b in zip(fast,slow):
        np.testing.assert_array_equal(a,b)


def test_no_reuse_for_blind_bore_taper_or_oblique_side():
    cq = pytest.importorskip("cadquery")
    base = cq.Workplane("XY").box(80,62,17)
    blind = base.faces(">Z").workplane().hole(23,9).val()
    assert not _prism(blind)
    assert not _prism(base.edges(">Z").chamfer(1).val())
    assert not _prism(base.val().rotate((0,0,0),(1,0,0),12))
    assert not _prism(cq.Workplane("XY").sphere(13).val())
    assert d._solid_mesh(blind,14) is not None


def _brick(shape):
    grid = np.indices(shape).reshape(3,-1).T
    connectivity = np.ravel_multi_index((grid[:,None,:]+d.HEX_CORNERS).transpose(2,0,1),
                                         np.array(shape)+1)
    n = int(np.prod(np.array(shape)+1))
    return connectivity, np.zeros((n,3))


def test_sparse_hex8_assembly_conserves_mass_and_all_entries():
    cells,nodes = _brick((3,2,3))
    cell_size = np.array([.004,.006,.009])
    me,ke = d._hex_matrices(cell_size)
    m,k = d._assemble(cells,me,ke,nodes,3)
    for actual,element in [(m,me),(k,ke)]:
        reference = np.zeros(actual.shape)
        for row in cells:
            indices = (3*row[:,None]+np.arange(3)).ravel()
            reference[np.ix_(indices,indices)] += element
        assert np.all(actual.data != 0)
        np.testing.assert_allclose(actual.toarray(),reference,atol=1.e-7)
    for i in range(3):
        assert m[i::3,i::3].sum() == pytest.approx(d.MATERIAL["density_kg_m3"]*np.prod(cell_size)*len(cells))


def test_modal_ordering_and_factor_fallback(monkeypatch):
    cells,nodes = _brick((7,5,3))
    me,ke = d._hex_matrices(np.array([.004,.006,.009]))
    m,k = d._assemble(cells,me,ke,nodes,3)
    assert m.shape[0] > 400 and sparse.isspmatrix_csr(m)
    free = np.arange(m.shape[0])
    fast, _, residual = d._modes(m,k,free,6)
    def reject(*a, **kw):
        raise RuntimeError("unsupported ordering")
    monkeypatch.setattr(sl,"splu",reject)
    fallback, _, error = d._modes(m,k,free,6)
    np.testing.assert_allclose(fast,fallback,rtol=1.e-7)
    assert max(residual,error) < 1.e-6
