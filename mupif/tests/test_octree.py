import unittest
import numpy as np
import mupif as mp
from mupif import mesh, cell, vertex, octree, bbox


def triangleField(coords):
    """A field with values 0, 2 and 5 at the vertices of one linear triangle with the given vertex coordinates."""
    m = mesh.UnstructuredMesh()
    m.setup([vertex.Vertex(number=i, label=i, coords=c) for i, c in enumerate(coords)],
            [cell.Triangle_2d_lin(mesh=m, number=0, label=0, vertices=(0, 1, 2))])
    return mp.Field(mesh=m, fieldID=mp.DataID.FID_Displacement, valueType=mp.ValueType.Scalar, time=0*mp.Q.s,
                    quantity=[(0,), (2,), (5,)]*mp.U.m, fieldType=mp.FieldType.FT_vertexBased)


class Octree_TestCase(unittest.TestCase):
    def test_2d_mesh(self):
        # vertices with two coordinates: the octree is padded to 3D
        f = triangleField([(0., 0.), (2., 0.), (0., 5.)])
        for pos in [(0.5, 0.5), (0.5, 0.5, 0.)]:
            np.testing.assert_allclose(f.evaluate(pos).value, [1.])
        res = f.evaluate(np.array([(0.5, 0.5), (1., 0.), (0., 2.5)]))
        np.testing.assert_allclose(res.value[:, 0], [1., 1., 2.5])

    def test_2d_query_of_3d_mesh(self):
        f = triangleField([(0., 0., 3.), (2., 0., 3.), (0., 5., 3.)])
        np.testing.assert_allclose(f.evaluate((0.5, 0.5)).value, [1.])
        np.testing.assert_allclose(f.evaluate((0.5, 0.5, 3.)).value, [1.])

    def test_low_dimensional_octree(self):
        o = octree.Octree((0., 0.), 10., (True, True))
        for i in range(1000):
            x, y = i % 40/4, i//40/4
            o.insert(i, bbox.BBox((x, y), (x, y)))
        self.assertEqual(o.getItemsInBBox(bbox.BBox((1.9, 1.9), (2.1, 2.1))), {8*40+8})
        self.assertEqual(o.getItemsInBBox(bbox.BBox((1.9, 1.9, 5.), (2.1, 2.1, 5.))), {8*40+8})
        with self.assertRaises(ValueError):
            octree.Octree((0., 0.), 1., (True,))

    def test_coincident_items(self):
        # more items than octree.refineLimit at one point (duplicate interface nodes): the deepest octant keeps them
        n = octree.refineLimit+1
        m = mesh.UnstructuredMesh()
        m.setup([vertex.Vertex(number=i, label=i, coords=(1., 1., 1.) if i < n else (2., 2., 2.)) for i in range(n+1)], [])
        loc = m.getVertexLocalizer()
        self.assertEqual(loc.getItemsInBBox(bbox.BBox((.9,)*3, (1.1,)*3)), set(range(n)))
        self.assertEqual(loc.getItemsInBBox(bbox.BBox((1.9,)*3, (2.1,)*3)), {n})


def randomBoxes(n, seed=1):
    """*n* small boxes in the unit cube, denser near the origin (so that the octree is divided unevenly)."""
    rng = np.random.default_rng(seed)
    ll = rng.random((n, 3))**2
    return ll, ll+rng.random((n, 3))*0.02


def terminals(octant, acc):
    """Terminal octants of an octree: (level, origin, sorted items), for comparing structures."""
    if octant.isTerminal():
        acc.append((octant.level, tuple(octant.origin), sorted(it.item for it in octant.data)))
    else:
        for i, j, k in octant.childrenIJK(): terminals(octant.children[i][j][k], acc)
    return acc


class InsertArrays_TestCase(unittest.TestCase):
    def test_same_as_insert(self):
        # bulk, single and mixed insertion give the same octants, and queries give what brute force gives
        ll, ur = randomBoxes(6000)
        single, bulk, mixed = (octree.Octree((0., 0., 0.), 1.2, (True,)*3) for _ in range(3))
        for i in range(len(ll)): single.insert(i, bbox.BBox(tuple(ll[i]), tuple(ur[i])))
        bulk.insertArrays(range(len(ll)), ll, ur)
        mixed.insertArrays(np.arange(3000), ll[:3000], ur[:3000])
        for i in range(3000, len(ll)): mixed.insert(i, bbox.BBox(tuple(ll[i]), tuple(ur[i])))
        ref = terminals(single.root, [])
        self.assertGreater(len(ref), 8)
        self.assertEqual(terminals(bulk.root, []), ref)
        self.assertEqual(terminals(mixed.root, []), ref)
        for q in np.random.default_rng(2).random((50, 3)):
            qll, qur = q, q+0.05
            expect = set(np.nonzero(np.all(ll <= qur, axis=1) & np.all(qll <= ur, axis=1))[0].tolist())
            for o in single, bulk, mixed:
                self.assertEqual(o.getItemsInBBox(bbox.BBox(tuple(qll), tuple(qur))), expect)

    def test_2d(self):
        # 2D boxes in a 2D octree, queried by 2D and 3D boxes
        o = octree.Octree((0., 0.), 10., (True, True))
        xy = np.array([(i % 40/4, i//40/4) for i in range(1000)])
        o.insertArrays(np.arange(1000), xy, xy)
        self.assertEqual(o.getItemsInBBox(bbox.BBox((1.9, 1.9), (2.1, 2.1))), {8*40+8})
        self.assertEqual(o.getItemsInBBox(bbox.BBox((1.9, 1.9, 5.), (2.1, 2.1, 5.))), {8*40+8})

    def test_items(self):
        # numeric items come back as python ints; other items (tuples too) as they were given
        o = octree.Octree((0., 0., 0.), 1., (True,)*3)
        o.insertArrays(np.arange(5, 7), [(0., 0., 0.), (.5, .5, .5)], [(.1, .1, .1), (.6, .6, .6)])
        o.insertArrays([('a', 1), 'b'], [(.9, .9, .9)]*2, [(1., 1., 1.)]*2)
        o.insert(('c', 2), bbox.BBox((.9,)*3, (.9,)*3))
        found = o.getItemsInBBox(bbox.BBox((0., 0., 0.), (.55, .55, .55)))
        self.assertEqual(found, {5, 6})
        self.assertEqual({type(i) for i in found}, {int})
        self.assertEqual(o.getItemsInBBox(bbox.BBox((.95,)*3, (.95,)*3)), {('a', 1), 'b'})
        self.assertEqual(o.getItemsInBBox(bbox.BBox((.9,)*3, (.9,)*3)), {('a', 1), 'b', ('c', 2)})
        self.assertEqual(sorted(map(str, (it.item for it in o.root.data))), sorted(map(str, [5, 6, ('a', 1), 'b', ('c', 2)])))
        o.insertArrays([], np.zeros((0, 3)), np.zeros((0, 3)))  # nothing to insert

    def test_shapes_checked(self):
        o = octree.Octree((0., 0., 0.), 1., (True,)*3)
        for items, ll, ur in [(range(2), np.zeros((3, 3)), np.zeros((3, 3))), (range(3), np.zeros((3, 3)), np.zeros((3, 2))),
                              (range(3), np.zeros((3, 4)), np.zeros((3, 4)))]:
            with self.assertRaises(ValueError): o.insertArrays(items, ll, ur)

    def test_speed(self):
        # inserting 20000 boxes at once is faster than inserting 5000 one by one (about 10x faster per box)
        import time
        ll, ur = randomBoxes(20000)
        o = octree.Octree((0., 0., 0.), 1.2, (True,)*3)
        t0 = time.perf_counter()
        for i in range(5000): o.insert(i, bbox.BBox(tuple(ll[i]), tuple(ur[i])))
        single = time.perf_counter()-t0
        o = octree.Octree((0., 0., 0.), 1.2, (True,)*3)
        t0 = time.perf_counter()
        o.insertArrays(range(20000), ll, ur)
        bulk = time.perf_counter()-t0
        self.assertLess(bulk, single, f'20000 at once {bulk:.3f}s, 5000 one by one {single:.3f}s')


if __name__ == '__main__':
    unittest.main()
