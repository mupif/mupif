import unittest
import sys
sys.path.append('../..')

from mupif import *
import mupif as mp
import math
import numpy as np
import meshio
import types
from numpy.testing import assert_array_equal

def mkVertex(number,label,coords): return vertex.Vertex(number=number,label=label,coords=coords)
def mkCell(mesh,number,label,vertices): return cell.Cell(mesh=mesh,number=number,label=label,vertices=vertices)

try: import vtk
except ImportError: vtk=None

class UniformRectilinearMesh(unittest.TestCase):
    def setUp(self):
        self.m1=mp.UniformRectilinearMesh(origin=(-3,-2,-1),spacing=(.3,.2,.1),dims=(5,4,3))
    def test_basic(self):
        self.assertEqual(self.m1.getNumberOfVertices(),60)
        self.assertEqual(self.m1.getNumberOfCells(),24)
        # from rich.pretty import pprint
        # pprint(dict([(i,self.m1.getVertex(i).coords) for i in range(0,self.m1.getNumberOfVertices())]))
        # self.assertTrue(False)

    def test_evaluate_boundary(self):
        # 3×3 vertices with values 0..8; points on the upper boundary are found as well
        m=mp.UniformRectilinearMesh(origin=(0,0),spacing=(1,1),dims=(3,3))
        f=mp.Field(mesh=m,fieldID=mp.DataID.FID_Displacement,valueType=mp.ValueType.Scalar,time=0*mp.Q.s,quantity=np.arange(9.)[:,None]*mp.U.m,fieldType=mp.FieldType.FT_vertexBased)
        for pos,val in [((0.,0.),0.),((1.5,1.5),6.),((2.,1.),5.),((2.,2.),8.),((0.,2.),6.),((1.,2.),7.)]:
            np.testing.assert_allclose(f.evaluate(pos).value,[val],err_msg=str(pos))
        self.assertEqual(m.getCellLocalizer().getItemsInBBox(mp.BBox((2.5,0.),(3.,1.))),[])
        with self.assertRaises(ValueError):
            f.evaluate((2.5,1.))

    def test_defaults_and_precision(self):
        m=mp.UniformRectilinearMesh(dims=(2,2,2))
        assert_array_equal(m.origin,[0,0,0])
        m=mp.UniformRectilinearMesh(origin=(.1,0,0),spacing=(.1,1e-9,1),dims=(3,3,3))
        self.assertEqual(m.origin.dtype,np.float64)
        self.assertEqual(m.getVertex(1).coords[0],.1+.1)
        self.assertEqual(m.getVertex(3).coords[1],1e-9)

class Mesh_TestCase(unittest.TestCase):
    def setUp(self):

        self.mesh1 = mesh.UnstructuredMesh()
        self.mesh1.setup([mkVertex(0,0,(0.,0.)), mkVertex(1,1,(2.,0.)), mkVertex(2,2,(0.,5.))], [])

        self.mesh2 = mesh.UnstructuredMesh()
        self.mesh2.setup([mkVertex(0,0,(0.,0.,2.)), mkVertex(1,1,(2.,0.,2.)), mkVertex(2,2,(0.,5.,2.)),mkVertex(3,3,(3.,3.,2.))], [mkCell(self.mesh2,1,1,(0,1,2)),(mkCell(self.mesh2,2,2,(1,2,3)))])

        self.mesh3 = mesh.UnstructuredMesh()
        self.mesh3.setup([mkVertex(0,4,(1.,1.)), mkVertex(1,5,(3.,1.)), mkVertex(2,6,(3.,5.)), mkVertex(3,16,(8.,7.))], [cell.Triangle_2d_lin(mesh=self.mesh3,number=5,label=22,vertices=(0,1,2)),(cell.Triangle_2d_lin(mesh=self.mesh3,number=2,label=18,vertices=(1,2,3)))])

        self.mesh4 = mesh.UnstructuredMesh()
        self.mesh4.setup([mkVertex(0,4,(0.,0.,2.)), mkVertex(1,8,(2.,0.,2.)), mkVertex(2,16,(0.,5.,2.)),mkVertex(3,23,(3.,3.,2.))], [mkCell(self.mesh4,1,16,(0,1,2)),(mkCell(self.mesh4,2,18,(1,2,3)))])

        self.mesh5 = mesh.UnstructuredMesh()
        self.mesh5.setup([mkVertex(0,16,(8.,7.,0.)), mkVertex(1,5,(3.,1.,0.)), mkVertex(2,8,(35.,42.,0.)), mkVertex(3,9,(545.,72.,0.))], [cell.Triangle_2d_lin(mesh=self.mesh5,number=5,label=1,vertices=(0,1,2)),(cell.Triangle_2d_lin(mesh=self.mesh5,number=2,label=2,vertices=(1,2,3)))])

    def test_copy(self):
        self.res=self.mesh1.copy()
        self.assertEqual(self.mesh1.getNumberOfVertices(),self.res.getNumberOfVertices())
        self.assertEqual(self.mesh1.getNumberOfCells(),self.res.getNumberOfCells())

        self.res2=self.mesh2.copy()
        self.assertEqual(self.mesh2.getNumberOfVertices(),self.res2.getNumberOfVertices())
        self.assertEqual(self.mesh2.getNumberOfCells(),self.res2.getNumberOfCells())

    def test_getNumberOfVertices(self):
        self.assertEqual(self.mesh1.getNumberOfVertices(),3)
        self.assertEqual(self.mesh2.getNumberOfVertices(),4)
        self.assertEqual(self.mesh3.getNumberOfVertices(),4)

    def test_getNumberOfCells(self):
        self.assertEqual(self.mesh1.getNumberOfCells(),0)
        self.assertEqual(self.mesh2.getNumberOfCells(),2)
        self.assertEqual(self.mesh3.getNumberOfCells(),2)

    def test_getVertex(self):
        self.res=self.mesh1.getVertex(1)
        assert_array_equal(self.res.getCoordinates(),(2.,0.))
        self.assertEqual(self.res.getNumber(),1)

        self.res2=self.mesh2.getVertex(1)
        assert_array_equal(self.res2.getCoordinates(),(2.,0.,2.))
        self.assertEqual(self.res2.getNumber(),1)       

        self.res2=self.mesh2.getVertex(0)
        assert_array_equal(self.res2.getCoordinates(),(0.,0.,2.))
        self.assertEqual(self.res2.getNumber(),0)

    def test_getCell(self):
        self.res=self.mesh2.getCell(0)
        self.assertEqual(self.res.getNumberOfVertices(),3)
        self.assertEqual(self.res.getVertices(),mkCell(self.mesh2,1,1,(0,1,2)).getVertices())

        self.res=self.mesh4.getCell(1)
        self.assertEqual(self.res.getNumberOfVertices(),3)
        self.assertEqual(self.res.getVertices(),mkCell(self.mesh4,2,2,(1,2,3)).getVertices())

        self.res=self.mesh3.getCell(0)
        self.assertEqual(self.res.getNumberOfVertices(),3)
        self.assertEqual(self.res.getVertices(),mkCell(self.mesh3,5,22,(0,1,2)).getVertices())        
    def test_getVertexLocalizer(self):
        self.res=self.mesh2.getVertexLocalizer()
        s=self.res.getItemsInBBox(bbox.BBox((0.,0.,2.),(3.,5.,2.)))
        self.assertEqual(s,{0,1,2,3})

        self.res=self.mesh5.getVertexLocalizer()
        s=self.res.getItemsInBBox(bbox.BBox((3.,1.,0.),(545.,72.,0.)))
        self.assertEqual(s,{0,1,2,3})

    def test_getCellLocalizer(self):
        self.res=self.mesh2.getCellLocalizer()
        s=self.res.getItemsInBBox(bbox.BBox((0.,0.,2.),(3.,5.,2.)))
        self.assertTrue(1 in s)
        self.assertTrue(0 in s)

        self.res=self.mesh5.getCellLocalizer()
        s=self.res.getItemsInBBox(bbox.BBox((3.,1.,0.),(545.,72.,0.)))
        self.assertTrue(1 in s)
        self.assertTrue(0 in s)

    def test_vertexLabel2Number(self):
        self.assertEqual(self.mesh4.vertexLabel2Number(4),0)
        self.assertEqual(self.mesh4.vertexLabel2Number(16),2)
        self.assertEqual(self.mesh3.vertexLabel2Number(4),0)

    def test_cellLabel2Number(self):
        self.assertEqual(self.mesh4.cellLabel2Number(16),0)
        self.assertEqual(self.mesh4.cellLabel2Number(18),1)
        self.assertEqual(self.mesh3.cellLabel2Number(22),0)

    def test_merge(self):
        self.mesh3.merge(self.mesh5)
        self.assertEqual(self.mesh3.getCell(0).getVertices()[1].label, 5)
        self.assertEqual(self.mesh3.getCell(0).getVertices()[2].label, 6)
        self.assertEqual(self.mesh3.getCell(2).getVertices()[0].label, 16)
        self.assertEqual(self.mesh3.getCell(2).getVertices()[1].label, 5)

    def test_localizers_bulk(self):
        # both localizers insert all items at once (Octree.insertArrays), not one by one, and find what brute force finds
        from unittest import mock
        mio=mp.demo.make_meshio_box_hexa(dim=(1,1,1),sz=.1)
        m=mesh.UnstructuredMesh.makeFromMeshioPointsCells(mio.points,mio.cells)
        with mock.patch.object(octree.Octree,'insert',side_effect=AssertionError('inserted one by one')):
            vloc,cloc=m.getVertexLocalizer(),m.getCellLocalizer()
            loc2=self.mesh3.getCellLocalizer()
        coords=np.array([v.coords for v in m.vertices()])
        boxes=[c.getBBox() for c in m.cells()]
        self.assertGreater(len(boxes),octree.refineLimit)
        for q in np.random.default_rng(0).random((20,3)):
            qbox=bbox.BBox(tuple(q-.15),tuple(q+.15))
            self.assertEqual(vloc.getItemsInBBox(qbox),{i for i,c in enumerate(coords) if qbox.containsPoint(c)})
            self.assertEqual(cloc.getItemsInBBox(qbox),{i for i,b in enumerate(boxes) if b.intersects(qbox)})
        self.assertEqual(loc2.getItemsInBBox(bbox.BBox((2.,4.),(2.,4.))),{0})

    def test_vertexLocalizer_debug(self):
        # the debug output of the vertex localizer used time.clock, removed in Python 3.8
        from unittest import mock
        import io, contextlib
        with mock.patch.object(mesh, 'debug', 1), contextlib.redirect_stdout(io.StringIO()) as out:
            self.mesh2.getVertexLocalizer()
        self.assertIn('done in', out.getvalue())

    def test_makeFromPyvtkUnstructuredGrid(self):
        # pyvtk.UnstructuredGrid stand-in: points and one attribute per cell type
        ugr=types.SimpleNamespace(points=[(0.,0.,0.),(1.,0.,0.),(1.,1.,0.),(0.,1.,0.),(2.,0.,0.)],quad=[[0,1,2,3]],triangle=[[1,4,2],[0,1,3]])
        m=mesh.UnstructuredMesh.makeFromPyvtkUnstructuredGrid(ugr)
        self.assertEqual(m.getNumberOfCells(),3)
        got=sorted((m.getCell(i).number,type(m.getCell(i)).__name__,tuple(m.getCell(i).vertices)) for i in range(3))
        self.assertEqual(got,[(0,'Triangle_2d_lin',(1,4,2)),(1,'Triangle_2d_lin',(0,1,3)),(2,'Quad_2d_lin',(0,1,2,3))])

    def test_merge_unlabeled(self):
        # meshes without labels (as loaded from files) are concatenated
        def tri(x0):
            m=mesh.UnstructuredMesh()
            m.setup([mkVertex(i,None,(x0+c[0],c[1],0.)) for i,c in enumerate([(0.,0.),(1.,0.),(0.,1.)])],[cell.Triangle_2d_lin(mesh=m,number=0,vertices=(0,1,2))])
            return m
        a,b=tri(0.),tri(5.)
        vmap,cmap=a.merge(b)
        self.assertEqual((vmap,cmap),([3,4,5],[1]))
        self.assertEqual(a.getNumberOfVertices(),6)
        self.assertEqual(a.getNumberOfCells(),2)
        self.assertEqual(a.getCell(1).vertices,(3,4,5))
        self.assertEqual([v.number for v in a.vertices()],list(range(6)))
        assert_array_equal(a.getVertex(4).coords,(6.,0.,0.))
        # the localizer finds the new cell
        self.assertEqual(a.getCellLocalizer().getItemsInBBox(mp.BBox((5.2,.2,0.),(5.2,.2,0.))),{1})

    def test_merge_labels_checked(self):
        unlabeled=mesh.UnstructuredMesh()
        unlabeled.setup([mkVertex(0,None,(9.,9.,2.))],[])
        with self.assertRaisesRegex(ValueError,'1 of 5 vertex labels missing'):
            self.mesh2.merge(unlabeled)
        dup=mesh.UnstructuredMesh()
        dup.setup([mkVertex(0,7,(9.,9.,2.)),mkVertex(1,7,(8.,9.,2.))],[])
        with self.assertRaisesRegex(ValueError,'duplicate vertex labels in the merged mesh: \\[7\\]'):
            self.mesh2.merge(dup)

    @unittest.skipIf(vtk is None,'vtk not importable')
    def test_asVtkUnstructuredGrid(self):
        # @todo: not working with mesh1 because points have only two coordinates
        # @todo: not working with mesh4 because cell types are not supported ?
        self.testMesh = mesh.UnstructuredMesh()
        self.testMesh.setup([mkVertex(0, 0, (0., 0., 0.)), mkVertex(1, 1, (1., 0., 0.)), mkVertex(2, 2, (1., 1., 0)),
                             mkVertex(3, 3, (0., 1., 0.)), mkVertex(4, 4, (0., 0., 1.)), mkVertex(5, 5, (1., 0., 1.)),
                             mkVertex(6, 6, (1., 1., 0)),
                             mkVertex(7, 7, (0., 1., 1.))], [cell.Brick_3d_lin(mesh=self.testMesh, number=1, label=1, vertices=(0, 1, 2, 3, 4, 5, 6, 7))])
        self.testMesh.asVtkUnstructuredGrid()

    def test_getVTKRepresentation(self):
        pp,cc=self.mesh5.toMeshioPointsCells()
        self.assertEqual(pp.shape,(4,3))
        self.assertEqual('triangle',cc[0][0])
        self.assertEqual(len(cc[0][1]),2)
        # self.assertTrue(isinstance(self.res,meshio.Mesh))
        #self.res=self.mesh5.getVTKRepresentation()
        #import pyvtk
        #self.assertTrue(isinstance(self.res,pyvtk.DataSet.DataSet),'error in getVTKRepresentation')

class MixedCells_TestCase(unittest.TestCase):
    """A mesh of cells with different numbers of vertices."""
    def setUp(self):
        import tempfile
        self.tmpdir = tempfile.TemporaryDirectory()
        self.mesh = mesh.UnstructuredMesh()
        self.mesh.setup([mkVertex(i, i, c) for i, c in enumerate([(0., 0., 0.), (1., 0., 0.), (1., 1., 0.), (0., 1., 0.), (2., 0., 0.)])], [
            cell.Quad_2d_lin(mesh=self.mesh, number=0, label=0, vertices=(0, 1, 2, 3)),
            cell.Triangle_2d_lin(mesh=self.mesh, number=1, label=1, vertices=(1, 4, 2)),
        ])

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_hdf5_roundtrip(self):
        import h5py
        # the triangle's row is padded with -1 in the file, which must not come back as the last vertex
        with h5py.File(self.tmpdir.name+'/mixed.h5', 'w') as f:
            loaded = mesh.UnstructuredMesh.makeFromHdf5group(self.mesh.asHdf5Object(f))
            self.assertEqual(loaded.getNumberOfCells(), 2)
            for i in range(2):
                orig, back = self.mesh.getCell(i), loaded.getCell(i)
                self.assertIs(type(back), type(orig))
                self.assertEqual(back.vertices, orig.vertices)

    def test_vertex_count_checked(self):
        with self.assertRaisesRegex(ValueError, 'needs 3 vertices, got 4'):
            cell.Triangle_2d_lin(mesh=self.mesh, number=1, vertices=(1, 4, 2, 3))
        with self.assertRaisesRegex(ValueError, 'needs 8 vertices'):
            cell.Brick_3d_lin(mesh=self.mesh, number=1, vertices=(0, 1, 2, 3))
        # the abstract cell takes any number
        cell.Cell(mesh=self.mesh, number=1, vertices=(0, 1))


# python test_Mesh.py for stand-alone test being run
if __name__=='__main__': unittest.main()
