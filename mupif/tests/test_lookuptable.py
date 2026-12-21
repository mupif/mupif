import unittest
import mupif as mp
from mupif import U


class MemoryLookupTable_TestCase(unittest.TestCase):
    def setUp(self):
        self.lut = mp.MemoryLookupTable(data=[[0., 1., 2., 3.], [1., 2., 3., 4.], [2., 3., 4., 5.]], units=[U.s, U.m, U.mm, U.kg])

    def test_evaluate(self):
        self.assertEqual((self.lut.n_records, self.lut.n_params), (3, 3))
        self.assertEqual(self.lut.evaluate([3.*U.m, 4.*U.mm, 5.*U.kg]), 2.*U.s)
        self.assertEqual(self.lut.evaluate([200.*U.cm, 3.*U.mm, 4.*U.kg]), 1.*U.s)
        self.assertIsNone(self.lut.evaluate([0.*U.m, 1.*U.mm, 2.*U.kg]))
        with self.assertRaises(ValueError):
            self.lut.evaluate([3.*U.m])

    def test_metadata_type(self):
        # the default Type was stored under the key 'k'
        self.assertEqual(self.lut.getMetadata('Type'), 'mupif.LookUpTable')

    def test_ragged_data(self):
        with self.assertRaisesRegex(ValueError, 'same length'):
            mp.MemoryLookupTable(data=[[0., 1.], [1., 2., 3.]], units=[U.s, U.m])


if __name__ == '__main__':
    unittest.main()
