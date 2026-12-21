import unittest
import os
import tempfile
import mupif as mp

try: import vtk
except ImportError: vtk=None

thisDir=os.path.dirname(os.path.abspath(__file__))

if 0:
    # this is how data/test_field.structured_points.vtk was produced
    import pyvista as pv
    import numpy as np
    pv.set_jupyter_backend('trame')
    gr=pv.UniformGrid(dimensions=(5,7,11),spacing=(.5,.7,1.1),origin=(5,7,11))
    dSca=np.zeros(gr.dimensions,order='F')
    dVec=np.zeros(list(gr.dimensions)+[3],order='F')
    dSca[:,:,::3]=1
    dSca[:,::2,:]=2
    dSca[0,:,:]=0
    dVec[:,:,:]=(5,7,11)
    gr.point_data['dScalar']=dSca.T.ravel()
    gr.point_data['dVector']=dVec.reshape(dVec.shape[-1],-1).T
    gr.save('data/test_field.structured_points.vtk')

if 0:
    import pyvista as pv
    import numpy as np
    pv.set_jupyter_backend('trame')
    gr=pv.UniformGrid(dimensions=(5,7,1),spacing=(.5,.7,1.),origin=(5,7,0))
    dSca=np.zeros(gr.dimensions,order='F')
    dSca[:,:,::3]=1
    dSca[:,::2,:]=2
    dSca[0,:,:]=0
    gr.point_data['dScalar']=dSca.T.ravel()
    gr.save('data/test_field.structured_points.2d.vtk')


class TestFieldHdf5(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir=tempfile.TemporaryDirectory()
        cls.tmp=cls.tmpdir.name
    @classmethod
    def tearDownClass(cls):
        try: cls.tmpdir.cleanup()
        except Exception: pass

    @unittest.skipIf(vtk is None,'vtk not importable')
    def test_load_save_load(self):
        C=self.__class__
        def test_values_f0(f):
            def aae(xyz,exp): self.assertAlmostEqual(f.evaluate(xyz,eps=1e-4).value[0],exp,places=5)
            aae((7.0,7.7,12.1),0)
            aae((5.0,7.7,13.2),0)
            aae((6.0,8.4,22.0),2)
            aae((7.0,7.7,14.3),1)
        ff=mp.Field.makeFromVtkFile(
            thisDir+'/data/test_field_hdf5.structured_points.vtk',
            fieldIDs={'dScalar':mp.DataID.FID_Pressure,'dVector':mp.DataID.FID_Displacement}
        )
        test_values_f0(ff[0])
        for f in ff: f.toHdf5(fileName=C.tmp+'/bb.h5',groupName='/')
        ff2=mp.Field.makeFromHdf5(fileName=C.tmp+'/bb.h5',group='/',indices=None,heavy=True,h5own=True)
        test_values_f0(ff2[0])
        ff2[0].mesh.writeXDMF(fields=ff2)

    @unittest.skipIf(vtk is None,'vtk not importable')
    def test_load_save_load_2d(self):
        C=self.__class__
        def test_values_f0(f):
            def aae(xyz,exp): self.assertAlmostEqual(f.evaluate(xyz,eps=1e-4).value[0],exp,places=5)
            aae((5.,7.),0)
            aae((5.5,7.7),1)
            aae((6,8.4),2)
            aae((6.5,10.5),1)
        ff=mp.Field.makeFromVtkFile(
            thisDir+'/data/test_field_hdf5.structured_points_2d.vtk',
            fieldIDs={'dScalar':mp.DataID.FID_Pressure}
        )
        test_values_f0(ff[0])
        for f in ff: f.toHdf5(fileName=C.tmp+'/cc.h5',groupName='/')
        ff2=mp.Field.makeFromHdf5(fileName=C.tmp+'/cc.h5',group='/',indices=None,heavy=True,h5own=True)
        test_values_f0(ff2[0])
        ff2[0].mesh.writeXDMF(fields=ff2)


    def test_heavy_owns_file(self):
        # a heavy field read by file name opens the file itself: the file opened by makeFromHdf5 is closed
        import numpy as np
        from mupif import mesh, cell, vertex
        C=self.__class__
        m=mesh.UnstructuredMesh()
        m.setup([vertex.Vertex(number=i,label=i,coords=c) for i,c in enumerate([(0.,0.,0.),(1.,0.,0.),(0.,1.,0.)])],[cell.Triangle_2d_lin(mesh=m,number=0,vertices=(0,1,2))])
        f=mp.Field(mesh=m,fieldID=mp.DataID.FID_Displacement,valueType=mp.ValueType.Scalar,time=0*mp.Q.s,quantity=[(1.,),(2.,),(3.,)]*mp.U.m,fieldType=mp.FieldType.FT_vertexBased)
        f.toHdf5(fileName=C.tmp+'/heavy.h5')
        g=mp.Field.makeFromHdf5(fileName=C.tmp+'/heavy.h5',heavy=True)[0]
        self.assertIsInstance(g.quantity,mp.Hdf5OwningRefQuantity)
        self.assertEqual([float(v) for v in g.value[:,0]],[1.,2.,3.])
        self.assertAlmostEqual(g.evaluate((.25,.25,0.)).value[0],1.75)
        g.quantity.closeData()

    @unittest.skipIf(vtk is None,'vtk not importable')
    def test_vtk_xml(self):
        # the same data as XML image data (.vti); the XML extensions used the legacy readers, and .vtr a misspelt one
        C=self.__class__
        r=vtk.vtkStructuredPointsReader()
        r.SetFileName(thisDir+'/data/test_field_hdf5.structured_points.vtk')
        r.ReadAllScalarsOn(); r.ReadAllVectorsOn(); r.Update()
        w=vtk.vtkXMLImageDataWriter()
        w.SetFileName(C.tmp+'/xml.vti'); w.SetInputData(r.GetOutput()); w.Write()
        ids={'dScalar':mp.DataID.FID_Pressure,'dVector':mp.DataID.FID_Displacement}
        legacy=mp.Field.makeFromVtkFile(thisDir+'/data/test_field_hdf5.structured_points.vtk',fieldIDs=ids)
        xml=mp.Field.makeFromVtkFile(C.tmp+'/xml.vti',fieldIDs=ids)
        self.assertEqual(len(xml),len(legacy))
        for a,b in zip(legacy,xml):
            self.assertEqual(a.fieldID,b.fieldID)
            for xyz in [(7.0,7.7,12.1),(6.0,8.4,22.0),(7.0,7.7,14.3)]:
                self.assertEqual(list(a.evaluate(xyz,eps=1e-4).value),list(b.evaluate(xyz,eps=1e-4).value))
        # other data are refused with a clear message
        w=vtk.vtkXMLRectilinearGridWriter()
        g=vtk.vtkRectilinearGrid(); g.SetDimensions(2,1,1)
        coords=vtk.vtkDoubleArray(); coords.InsertNextValue(0.); coords.InsertNextValue(1.)
        one=vtk.vtkDoubleArray(); one.InsertNextValue(0.)
        g.SetXCoordinates(coords); g.SetYCoordinates(one); g.SetZCoordinates(one)
        w.SetFileName(C.tmp+'/grid.vtr'); w.SetInputData(g); w.Write()
        with self.assertRaisesRegex(ValueError,'Unhandled VTK type'):
            mp.Field.makeFromVtkFile(C.tmp+'/grid.vtr')
