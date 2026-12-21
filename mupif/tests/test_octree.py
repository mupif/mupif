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


if __name__ == '__main__':
    unittest.main()
