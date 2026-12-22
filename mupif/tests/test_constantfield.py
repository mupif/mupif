import unittest
import numpy as np
import mupif as mp
from mupif import mesh, cell, vertex


class ConstantField_TestCase(unittest.TestCase):
    def test_evaluate(self):
        m = mesh.UnstructuredMesh()
        m.setup([vertex.Vertex(number=i, label=i, coords=c) for i, c in enumerate([(0., 0., 0.), (1., 0., 0.), (0., 1., 0.)])],
                [cell.Triangle_2d_lin(mesh=m, number=0, vertices=(0, 1, 2))])
        f = mp.ConstantField(mesh=m, fieldID=mp.DataID.FID_Temperature, valueType=mp.ValueType.Scalar, quantity=[(5.,)]*mp.U.K,
                             fieldType=mp.FieldType.FT_cellBased)
        # the mesh's localizer was called by its former name (giveCellLocalizer)
        res = f.evaluate((.2, .2, 0.))
        self.assertEqual(res.unit, mp.U.K)
        self.assertEqual(float(np.ravel(res.value)[0]), 5.)
        with self.assertRaisesRegex(ValueError, 'no source cell'):
            f.evaluate((5., 5., 0.))


if __name__ == '__main__':
    unittest.main()
