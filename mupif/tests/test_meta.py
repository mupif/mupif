import unittest
import tempfile
from mupif import *
import mupif as mp
import pytest
import pydantic
import typing

class Meta_TestCase(unittest.TestCase):
    def test_iometa(self):
        # mupif.Property must have ValueType
        pOk =dict(Type='mupif.Property',Type_ID='FID_Temperature',Name='whatever',ValueType='Scalar',Units='K')
        pErr=dict(Type='mupif.Property',Type_ID='FID_Temperature',Name='whatever',ValueType='',Units='K')
        ppOk =dict(Type='mupif.DataList[mupif.Property]',Type_ID='FID_Temperature',Name='whatever',ValueType='Scalar',Units='K')
        ppErr=dict(Type='mupif.DataList[mupif.Property]',Type_ID='FID_Temperature',Name='whatever',ValueType='',Units='K')
        # no restrictions on string or others
        sOk=dict(Type='mupif.String',Type_ID='FID_Temperature',Name='whatever',ValueType='Scalar',Units='K')
        with self.assertRaises(pydantic.ValidationError):
            mp.meta.IOMeta(**pErr)
            mp.meta.IOMeta(**ppErr)
        mp.meta.IOMeta(**pOk)
        mp.meta.IOMeta(**ppOk)
        mp.meta.IOMeta(**sOk)

    def test_edm_metadata(self):
        """
        The mapping to the Digital Twin (EDMPath of inputs and outputs, EDMMapping of workflows) is
        declared metadata: validated, documented in the published schema, and visible to the
        dictionary interface (which sees declared fields only).

        It used to be declared only in a disabled (``if 0:``) JSON schema, so it was neither
        validated nor documented.
        """
        io=dict(Type='mupif.Property',Type_ID='FID_Temperature',Name='T',ValueType='Scalar',Units='K')
        self.assertIsNone(mp.meta.IOMeta(**io).EDMPath)
        m=mp.meta.IOMeta(**io,EDMPath='BS_in.bridge.segments[0].length')
        self.assertEqual((m.EDMPath,m.get('EDMPath',None)),('BS_in.bridge.segments[0].length','BS_in.bridge.segments[0].length'))
        for bad in ['BS_in','BS_in.','.bridge.length','1BS.length']:
            with self.assertRaises(pydantic.ValidationError): mp.meta.IOMeta(**io,EDMPath=bad)
        base=dict(Name='w',ID='w',Description='d')
        roots=[dict(Name='BS_in',EDMEntity='BridgeState',DBName='dms1'),
               dict(Name='BS_out',EDMEntity='BridgeState',DBName='dms1',createFrom='BS_in'),
               dict(Name='new',EDMEntity='Bridge',DBName='dms1',createNew={'name':{'value':'b'}},EDMList=True)]
        w=mp.meta.WorkflowMeta(**base,EDMMapping=roots)
        self.assertEqual([r.Name for r in w.EDMMapping],['BS_in','BS_out','new'])
        self.assertEqual((w.EDMMapping[1].createFrom,w.EDMMapping[2].createNew,w.EDMMapping[2].EDMList,w.EDMMapping[0].EDMList),('BS_in',{'name':{'value':'b'}},True,False))
        self.assertEqual(w.model_dump()['EDMMapping'][1]['createFrom'],'BS_in')
        self.assertEqual(mp.meta.WorkflowMeta(**base).EDMMapping,[])
        for bad in [[dict(Name='a',EDMEntity='T')],                                                      # no DBName
                    [dict(Name='a',EDMEntity='T',DBName='d'),dict(Name='a',EDMEntity='T',DBName='d')],    # duplicate
                    [dict(Name='a',EDMEntity='T',DBName='d',createFrom='b')],                             # unknown source
                    [dict(Name='a',EDMEntity='T',DBName='d',createFrom='a')],                             # itself
                    [dict(Name='a',EDMEntity='T',DBName='d'),dict(Name='b',EDMEntity='T',DBName='d',createFrom='a',createNew={})]]:
            with self.assertRaises(pydantic.ValidationError): mp.meta.WorkflowMeta(**base,EDMMapping=bad)
        props=mp.meta.WorkflowMeta.model_json_schema()['properties']
        self.assertIn('EDMMapping',props)

    def test_edmPath_grammar(self):
        """
        EDMPath addresses one value: attributes, each with at most one integer index. Several indices, slices, filters
        (which select lists), unbalanced brackets and empty attributes used to be accepted, and failed only when the
        execution ran.
        """
        io=dict(Type='mupif.Property',Type_ID='FID_Temperature',Name='T',ValueType='Scalar',Units='K')
        for good in ['BS_in.bridge.segments[0].crossSection.width','BS_out.segmentStates[0].midspanDeflection',
                     'BS_in.beam.length','BS.s[-1].x','BS.s[+1].x','BS.x']:
            self.assertEqual(mp.meta.IOMeta(**io,EDMPath=good).EDMPath,good)
        for bad in ['BS.segments[:]','BS.s[1,0]','BS.s[1,]','BS.s[2:-2]','BS.s[::-1]','BS.s[:|length["value"]>10]',
                    'BS.s[0','BS.s0]','BS.s[0]]','BS..x','BS.x.','BS.s[0][1]','BS.s[a]','BS[0].x','BS.s[ 0]','BS.1x']:
            with self.assertRaisesRegex(pydantic.ValidationError,'EDMPath',msg=bad): mp.meta.IOMeta(**io,EDMPath=bad)

    def test_edmMapping_unknown_keys(self):
        """
        A misspelt key of an EDMMapping root is refused. ``{"createfrom": "BS_in"}`` used to be accepted and ignored,
        which made the root an input root: the user was asked to choose an existing entity, and the outputs were
        written into it.
        """
        base=dict(Name='w',ID='w',Description='d')
        for bad in [dict(createfrom='BS_in'),dict(EDMlist=True),dict(CreateNew={})]:
            with self.assertRaisesRegex(pydantic.ValidationError,'Extra inputs are not permitted'):
                mp.meta.WorkflowMeta(**base,EDMMapping=[dict(Name='BS_in',EDMEntity='BridgeState',DBName='dms1'),dict(Name='BS_out',EDMEntity='BridgeState',DBName='dms1',**bad)])
        # other metadata keeps accepting keys it does not declare
        self.assertEqual(mp.meta.WorkflowMeta(**base,Custom=1).model_dump()['Custom'],1)

    def test_mergedDicts_is_recursive(self):
        """Updating one nested field keeps the other fields of the nested dictionary; other values are replaced."""
        a={'Name':'x','Execution':{'ID':'E1','Log_URI':'PYRO:obj_log@host:1','Status':'Instantiated'},'Tags':[1,2]}
        merged=mp.meta._mergedDicts(a,{'Execution':{'Status':'Initialized'},'Tags':[3]})
        self.assertEqual(merged,{'Name':'x','Execution':{'ID':'E1','Log_URI':'PYRO:obj_log@host:1','Status':'Initialized'},'Tags':[3]})
        self.assertEqual(a['Execution']['Status'],'Instantiated')  # arguments not modified

    def test_initialize_keeps_execution_metadata(self):
        """
        Model.initialize() keeps the Execution metadata given by the caller.

        It used to drop it: the status update it makes replaced the whole Execution dictionary, so a
        workflow lost e.g. the Log_URI of the execution script and its models logged elsewhere.
        """
        class M(mp.Model):
            def __init__(self):
                super().__init__(metadata={'Name':'m','ID':'m','Description':'d','Physics':{'Type':'Other','Entity':'Other'},
                    'Solver':{'Software':'s','Language':'Python','License':'LGPL','Creator':'c','Version_date':'1','Type':'Summator','Documentation':'d','Estim_time_step_s':1,'Estim_comp_time_s':1,'Estim_execution_cost_EUR':0,'Estim_personnel_cost_EUR':0,'Required_expertise':'None','Accuracy':'Low','Sensitivity':'Low','Complexity':'Low','Robustness':'Low'},
                    'Inputs':[],'Outputs':[]})
            def getApplicationSignature(self): return 'M'
        m=M()
        m.initialize(metadata={'Execution':{'ID':'E1','Use_case_ID':'uc','Task_ID':'t','Log_URI':'PYRO:obj_log@host:1'}},validateMetaData=False)
        self.assertEqual((m.getMetadata('Execution.ID'),m.getMetadata('Execution.Log_URI'),m.getMetadata('Execution.Status')),('E1','PYRO:obj_log@host:1','Initialized'))
