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

    def test_edmMapping_rules(self):
        """
        The rules of the mapping to the twin (chapter "Digital twins and simulations" of the manual) are enforced when
        the workflow metadata are validated; each broken rule is named. They used to be checked by nothing: a typo
        in a root name failed in MuPIF DB, for an output only after the workflow had run (its results were lost).
        """
        base=dict(Name='w',ID='w',Description='d')
        roots=[dict(Name='BS_in',EDMEntity='BridgeState',DBName='d'),dict(Name='BS_out',EDMEntity='BridgeState',DBName='d',createFrom='BS_in'),
               dict(Name='lst_in',EDMEntity='Beam',DBName='d',EDMList=True),dict(Name='lst_out',EDMEntity='Beam',DBName='d',createNew={},EDMList=True)]
        prop=dict(Type='mupif.Property',Type_ID='PID_Length',ValueType='Scalar',Units='m')
        plist=prop|dict(Type='mupif.DataList[mupif.Property]')
        inp=lambda **kw: dict(Name='i',Set_at='initialization',Required=True)|kw
        out=lambda **kw: dict(Name='o')|kw
        def wm(inputs=[],outputs=[],mapping=roots): return mp.meta.WorkflowMeta(**base,Inputs=inputs,Outputs=outputs,EDMMapping=mapping)
        # valid: the rules hold
        wm([inp(**prop,EDMPath='BS_in.bridge.length'),inp(**plist,EDMPath='lst_in.length'),inp(**plist)],
           [out(**prop,EDMPath='BS_out.bridge.length'),out(**prop,EDMPath='BS_in.x'),out(**plist,EDMPath='lst_out.length'),
            out(Type='mupif.Field',Type_ID='FID_Temperature',ValueType='Scalar',Units='K')])
        field=dict(Type_ID='FID_Temperature',ValueType='Scalar',Units='K')
        for inputs,outputs,mapping,msg in [
            ([],[out(**prop,EDMPath='BS_ot.x')],roots,'root "BS_ot".*not in EDMMapping'),
            ([inp(**prop,EDMPath='BS_ot.x')],[],roots,'root "BS_ot".*not in EDMMapping'),
            ([],[out(**prop,EDMPath='lst_out.length')],roots,'EDMList root "lst_out" must be a mupif.DataList'),
            ([inp(**prop,EDMPath='lst_in.length')],[],roots,'EDMList root "lst_in" must be a mupif.DataList'),
            ([],[out(**plist,EDMPath='BS_out.length')],roots,'DataList.*root "BS_out" is not an EDMList root'),
            ([inp(**prop,EDMPath='BS_out.x')],[],roots,'input.*output root "BS_out"'),
            ([],[out(Type='mupif.Field',**field,EDMPath='BS_out.x')],roots,'mupif.Field.*cannot be mapped'),
            ([],[out(Type='mupif.TemporalField',**field,EDMPath='BS_out.x')],roots,'mupif.TemporalField.*cannot be mapped'),
            ([],[out(Type='mupif.HeavyStruct',Type_ID='FID_Temperature',ValueType='',Units='',EDMPath='BS_out.x')],roots,'mupif.HeavyStruct.*cannot be mapped'),
            ([],[out(Type='mupif.DataList[mupif.Field]',**field,EDMPath='lst_out.x')],roots,'cannot be mapped'),
            ([],[],roots+[dict(Name='chain',EDMEntity='BridgeState',DBName='d',createFrom='BS_out')],'createFrom must name an input root.*"BS_out" is an output root'),
            ]:
            with self.assertRaisesRegex(pydantic.ValidationError,msg,msg=msg): wm(inputs,outputs,mapping)
        # all broken rules are reported at once
        with self.assertRaisesRegex(pydantic.ValidationError,'(?s)BS_ot.*lst_out'):
            wm([inp(**prop,EDMPath='BS_ot.x')],[out(**prop,EDMPath='lst_out.length')])

    def test_edmMapping_manual_example(self):
        'The example of the manual (digital-twin.rst) validates.'
        import pathlib, json, re
        rst=pathlib.Path(mp.__file__).parent.parent/'doc/source/user/digital-twin.rst'
        if not rst.exists(): self.skipTest(f'{rst} not found (mupif not run from its repository)')
        blocks=re.findall(r'\.\. code-block:: json\n\n((?:   .*\n|\n)+)',rst.read_text(encoding='utf-8'))
        examples=[json.loads(b) for b in blocks if '"EDMMapping"' in b]
        self.assertEqual(len(examples),1)
        w=mp.meta.WorkflowMeta(**examples[0])
        self.assertEqual([r.Name for r in w.EDMMapping],['BS_in','BS_out'])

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


def test_iometa_small_items():
    '''
    IOMeta: DataList[mupif.Function] is a type (Function is); a missing ValueType is a ValidationError also under
    "python -O" (an assert was used); an unknown Type_ID is a ValidationError (it was a raw KeyError) and the caller's
    dictionary is not changed (Type_ID used to be replaced by the DataID in it).
    '''
    io=dict(Type_ID='PID_Length',Name='f',ValueType='Scalar',Units='m')
    mp.meta.IOMeta(Type='mupif.DataList[mupif.Function]',**io)
    with pytest.raises(pydantic.ValidationError,match='ValueType'):
        mp.meta.IOMeta(Type='mupif.Property',**(io|dict(ValueType='')))
    with pytest.raises(pydantic.ValidationError,match='PID_Nope'):
        mp.meta.IOMeta(Type='mupif.Property',**(io|dict(Type_ID='mupif.DataID.PID_Nope')))
    d=dict(Type='mupif.Property',**(io|dict(Type_ID='mupif.DataID.PID_Length')))
    m=mp.meta.IOMeta.model_validate(d)
    assert m.Type_ID==mp.DataID.PID_Length and d['Type_ID']=='mupif.DataID.PID_Length'
    d=dict(Type='mupif.Property',TypeID='DataID.PID_Length',**{k:v for k,v in io.items() if k!='Type_ID'})
    assert mp.meta.IOMeta.model_validate(d).Type_ID==mp.DataID.PID_Length and 'Type_ID' not in d


def test_ioValueTypeRuleWithoutAsserts():
    'The ValueType rule holds under "python -O" (which removes asserts).'
    import subprocess, sys
    code=("import mupif as mp, pydantic\n"
          "try:\n mp.meta.IOMeta(Type='mupif.Property',Type_ID='PID_Length',Name='x',ValueType='',Units='m')\nexcept pydantic.ValidationError: print('refused')\n"
          "else: print('accepted')\n")
    assert subprocess.run([sys.executable,'-O','-c',code],capture_output=True,text=True,check=True).stdout.strip()=='refused'
