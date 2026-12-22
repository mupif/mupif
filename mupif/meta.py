# 
#           MuPIF: Multi-Physics Integration Framework 
#               Copyright (C) 2010-2015 Borek Patzak
# 
#    Czech Technical University, Faculty of Civil Engineering,
#  Department of Structural Mechanics, 166 29 Prague, Czech Republic
# 
# This library is free software; you can redistribute it and/or
# modify it under the terms of the GNU Lesser General Public
# License as published by the Free Software Foundation; either
# version 2.1 of the License, or (at your option) any later version.
# 
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU
# Lesser General Public License for more details.
# 
# You should have received a copy of the GNU Lesser General Public
# License along with this library; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, 
# Boston, MA  02110-1301  USA
#


from __future__ import annotations

import re
import pydantic
from pydantic import Field, BeforeValidator
from typing import Optional, Any, Literal, Union, List, Literal, Annotated, Union
from .dataid import DataID
from . import baredata



prefix = "mupif."
type_ids = []
type_ids.extend(prefix+s for s in list(map(str, DataID)))


class BaseMeta(baredata.BareData,extra='allow',validate_assignment=True):
    '''
    Base empty class for metadata, allowing any extra fields. Assignments are validated (they used to be stored as
    given).
    '''
    # dictiontary interface is transitional for backwards compatibility, and will be removed at some point.
    # Keys not declared (extras) are keys too: they used to be invisible to "in" and get().
    def __contains__(self, x: str) -> bool: return x in self.__class__.model_fields or x in (self.model_extra or {})
    def __getitem__(self, x: str) -> Any:
        try: return getattr(self,x)
        except AttributeError as a:
            raise KeyError() from a
    def __setitem__(self, key: str, value: Any) -> None: setattr(self,key,value)
    def get(self, attr, default=None): return (self[attr] if attr in self else default)

# allows setting an optional field from dictionary
# pydantic validation creates the correct instance type as necessary

@pydantic.validate_call
def _setOptionalField(obj: Any, field: str, kw: Any):
    if getattr(obj,field) is not None: raise RuntimeError(f'{obj}.{field}: must be None (it is {getattr(obj, field)!r})')
    model_fields=type(obj).model_fields
    if field in model_fields:
        # dump to dict so that we can re-validate using the class prescribed in the model
        if isinstance(kw,BaseMeta): kw=kw.model_dump()
        setattr(obj,field,pydantic.RootModel[model_fields[field].annotation].model_validate(kw).root)
    else:
        # if field is not in the model, just set it directly (taking advantage of the extra='allow' param to BaseMeta)
        setattr(obj,field,kw)

@pydantic.validate_call
def _mergedDicts(a1: None|dict|BaseMeta, a2: None|dict|BaseMeta) -> dict:
    """
    Merge metadata *a2* into *a1* (either may be a dict, a metadata model or None), recursively.

    Values of *a2* take precedence; nested dictionaries are merged key by key, so that an update of
    one nested field (e.g. ``{'Execution':{'Status':'Initialized'}}`` in :meth:`Model.initialize`)
    keeps the other fields of that dictionary (e.g. ``Execution.ID`` or ``Execution.Log_URI`` set by
    the caller just before). Other values, lists included, are replaced.

    :return: new dictionary (the arguments are not modified)
    """
    def _b(a): return ({} if a is None else (a if isinstance(a,dict) else a.model_dump()))
    def _merge(d1: dict, d2: dict) -> dict:
        ret=dict(d1)
        for k,v in d2.items():
            ret[k]=_merge(ret[k],v) if (isinstance(v,dict) and isinstance(ret.get(k),dict)) else v
        return ret
    return _merge(_b(a1),_b(a2))


def _ValueType_str(x):
    # import locally to avoid circular import
    from .mupifquantity import ValueType
    # print(f'******* {x=}')
    return x.name if isinstance(x,ValueType) else x

ValueType_AsStr=Annotated[Literal['Scalar', 'Vector', 'Tensor', 'ScalarArray', 'VectorArray', 'TensorArray', ''],BeforeValidator(_ValueType_str)]


class PhysicsMeta(BaseMeta):
    Type: Literal['Electronic', 'Atomistic', 'Molecular', 'Mesoscopic', 'Continuum', 'Other']
    Entity: Literal['Atom', 'Electron', 'Grains', 'Finite volume', 'Other']
    Entity_description: str = ''
    Equation: List[str] = []
    Equation_quantities: List[str] = []
    Relation_description: List[str] = []


class SolverMeta(BaseMeta):
    Software: str
    Language: str
    License: str
    Creator: str
    Type: str
    Version_date: str
    Solver_additional_params: str = ''
    Documentation: str
    Estim_time_step_s: float
    Estim_comp_time_s: float
    Estim_execution_cost_EUR: float
    Estim_personnel_cost_EUR: float
    Required_expertise:  Literal["None", "User", "Expert"]
    Accuracy:  Literal["Low", "Medium", "High", "Unknown"]
    Sensitivity:  Literal["Low", "Medium", "High", "Unknown"]
    Complexity:  Literal["Low", "Medium", "High", "Unknown"]
    Robustness:  Literal["Low", "Medium", "High", "Unknown"]


# See https://docs.pydantic.dev/1.10/usage/schema/ for possible Field(...) arguments
# the first positional argument is the default value, doc translates to JSON Schema description field
class ExecutionMeta(BaseMeta):
    '''Execution metadata, for use by the MuPIF infrastructure.'''
    ID: str = ''
    Use_case_ID: Union[str, int] = ''
    Task_ID: Optional[str] = None
    Log_URI: str = Field('',description='Internal use only: Pyro URI of the remote logger object, valid only when the workflow is running.')
    Status: Literal["Instantiated", "Initialized", "Running", "Finished", "Failed"] = Field(default='Instantiated',description='Set by the workflow scheduler automatically')
    Progress: float = Field(-1,description='Floating progress in range 0…1; may be set by the workflow, but is not mandatory. Ignored if negative.')
    Date_time_start: str = Field('',description='Automatically set in Workflow')
    Date_time_end: str = Field('',description='Automatically set in Workflow')
    Timeout: int = Field(0,description='Deprecated: use Timeout at the top level of the metadata (a declaration of the model or workflow, not runtime state); read only if that is not set, see effectiveTimeout.')
    Username: str = Field('',description='Automatically set in Model and Workflow')
    Hostname: str = Field('',description='Automatically set in Model and Workflow')
    ExecutionProfileIndex: int = -1


def effectiveTimeout(md) -> int:
    '''
    The maximum run time (seconds) declared by metadata *md*: ``Timeout`` (top level) if positive, else the
    deprecated ``Execution.Timeout`` (with a :class:`DeprecationWarning`), else 0 (no limit).

    The schema used to declare only ``Execution.Timeout``, while the model server and MuPIF DB read ``Timeout``: a
    workflow following the schema got no timeout.

    :param md: metadata (a dictionary or :class:`BaseMeta`)
    :rtype: int
    '''
    if isinstance(md, pydantic.BaseModel): md = md.model_dump()
    top = md.get('Timeout') or 0
    if top > 0: return int(top)
    ex = (md.get('Execution') or {}).get('Timeout') or 0
    if ex > 0:
        import warnings
        warnings.warn('Execution.Timeout is deprecated: declare Timeout at the top level of the metadata', DeprecationWarning, stacklevel=2)
        return int(ex)
    return 0


#: grammar of ``EDMPath`` (:attr:`IOMeta.EDMPath`): ``root(.attribute([index])?)+``; group ``root`` is the root name.
#: Attributes and indices as parsed by MuPIF DB (``mupifDB.api.edm.dms3._parse_path``), without its multi-indices, slices and filters.
EDMPATH_RE = re.compile(r'(?P<root>[A-Za-z_][A-Za-z0-9_]*)(\.[A-Za-z_][A-Za-z0-9_]*(\[[+-]?[0-9]+\])?)+')


#: IO types (also as items of a DataList) with a physical value, whose ``Units`` must be a unit
UNIT_TYPES = ('mupif.Property', 'mupif.TemporalProperty', 'mupif.Field', 'mupif.TemporalField', 'mupif.Function')

#: IO types (also as items of a DataList) which are not mapped to the Digital Twin: stored with the execution
UNMAPPED_TYPES = ('mupif.Field', 'mupif.TemporalField', 'mupif.HeavyStruct')


class IOMeta(BaseMeta):
    Type: Literal[
        'mupif.Property',
        'mupif.TemporalProperty',
        'mupif.Field',
        'mupif.TemporalField',
        'mupif.HeavyStruct',
        'mupif.PyroFile',
        'mupif.String',
        'mupif.ParticleSet',
        'mupif.GrainState',
        'mupif.Function',
        'mupif.DataList[mupif.Property]',
        'mupif.DataList[mupif.TemporalProperty]',
        'mupif.DataList[mupif.Field]',
        'mupif.DataList[mupif.TemporalField]',
        'mupif.DataList[mupif.HeavyStruct]',
        'mupif.DataList[mupif.String]',
        'mupif.DataList[mupif.ParticleSet]',
        'mupif.DataList[mupif.GrainState]',
        'mupif.DataList[mupif.Function]',
        'mupif.DataList[mupif.PiecewiseLinFunction]'
    ]
    Type_ID: Optional[DataID]
    Obj_ID: Optional[Union[str, List[str]]] = None
    Name: Optional[str]=None
    ValueType: ValueType_AsStr
    Description: str = ''
    Units: Optional[str]
    Required: bool = False
    Origin: str=''
    EDMPath: Optional[str] = Field(None, description='Where the value is in the Digital Twin: the Name of a root entity of the workflow (EDMMapping), a dot and the dot-notation path from it, e.g. "BS_in.bridge.segments[0].length"; MuPIF DB reads an input from it and writes an output to it. None: not mapped to the twin.')

    @pydantic.field_validator('EDMPath')
    @classmethod
    def _edmPath_grammar(cls, v):
        '''
        ``EDMPath`` (:data:`EDMPATH_RE`) is the name of a root, a dot and the path from the root in dot notation,
        addressing one value: attributes, each with at most one integer index (``segments[0]``, ``segments[-1]``).
        Several indices, slices and filters select lists, which an input or output cannot be mapped to (use an
        ``EDMList`` root instead). Whether the root exists is checked by :class:`WorkflowMeta`.
        '''
        if v is None: return v
        if not EDMPATH_RE.fullmatch(v):
            raise ValueError(f'EDMPath "{v}" must be <root name>.<path from the root>, each attribute with at most one integer index '
                             f'(e.g. "BS_in.bridge.segments[0].length"); several indices, slices and filters are not supported.')
        return v

    @pydantic.model_validator(mode='after')
    def _units_parse(self):
        '''
        ``Units`` of physical values (:data:`UNIT_TYPES`, also in DataLists) must parse as a unit (astropy, with the
        names of :mod:`mupif.units`, e.g. ``degC``); ``''`` is dimensionless. Other types have no unit: not checked.
        '''
        if self.Units is None: return self
        item = self.Type[len('mupif.DataList['):-1] if self.Type.startswith('mupif.DataList[') else self.Type
        if item in UNIT_TYPES:
            from . import units  # the mupif unit names (degC, none, ...)
            try: units.Unit(self.Units)
            except Exception as e: raise ValueError(f'Units "{self.Units}" of {self.Name or "(unnamed)"} ({self.Type}) is not a unit: {e}') from None
        return self

    @pydantic.model_validator(mode='after')
    def _require_valueType_for_some(self):
        '''Physical values (:data:`UNIT_TYPES`, also in DataLists) need a ValueType. (This was an assert, removed by
        ``python -O``.)'''
        valueTypeRequired=['mupif.Property','mupif.TemporalProperty','mupif.Field','mupif.TemporalField','mupif.Function']
        if self.Type in valueTypeRequired+['mupif.DataList['+t+']' for t in valueTypeRequired] and self.ValueType == '':
            raise ValueError(f'{self.Name or "(unnamed)"} ({self.Type}) needs a ValueType.')
        return self

    @pydantic.model_validator(mode='before')
    @classmethod
    def _convert_type_id_to_value(cls, values):
        '''
        ``Type_ID`` (or ``TypeID``) may be given as the name of a :class:`~mupif.dataid.DataID`, with or without
        ``mupif.DataID.``/``DataID.``. An unknown name is a validation error (it was a KeyError); the caller's
        dictionary is not changed (it used to get the DataID written into it).
        '''
        if not isinstance(values, dict): return values # e.g. a model instance
        tid = values.get('Type_ID',values.get('TypeID'))
        if isinstance(tid, str) and not isinstance(tid, DataID):
            name = tid.removeprefix('mupif.DataID.').removeprefix('DataID.')
            if name not in DataID.__members__: raise ValueError(f'Type_ID "{tid}" is not a mupif.DataID.')
            values = dict(values, Type_ID=DataID[name])
        return values


class InputMeta(IOMeta):
    Set_at: Literal['initialization', 'timestep']


class OutputMeta(IOMeta):
    pass



class ModelInWorkflowMeta(BaseMeta):
    '''
    Metadata for Model as part of a workflow.

    A model is either local (``Module`` and ``Class``) or allocated on a model server. A model server
    is compatible with the model if its nameserver registration carries the ``Jobmanager`` name (the
    base name of the server: all its instances qualify) or, if ``ModelID`` is given, the tag
    ``ModelID:<ModelID>`` (servers registered under any name which serve the model with this ID).
    Execution profiles may add further requirements; see :mod:`mupif.modelplacement`.

    A model with ``ModelID`` may also run on an *execution server* (:mod:`mupif.executionserver`),
    which runs the model package of that ID published to its registry; ``ModelVersion`` pins the
    package version (default: the latest one).

    ``Instantiate`` false marks a template: the model is not allocated when the workflow is
    initialized; the workflow allocates copies of it itself (``Workflow._allocateModelByName``),
    e.g. one per loop iteration. The key used to be ignored: it was not declared here, and the
    dictionary interface of the metadata (``get``, ``in``) only sees declared fields, so every model
    was allocated at initialization, the template keeping a model-server slot for the whole run.
    '''
    Name: str
    Module: str = ''
    Class: str = ''
    Jobmanager: str = Field('', description='Base name of the model server(s) offering the model.')
    ModelID: str = Field('', description='ID of the model (its metadata ID): any model server serving a model with this ID is compatible, whatever its name; so is any execution server, which runs the model package of this ID.')
    ModelVersion: str = Field('', description='Version of the model package an execution server runs (with ModelID only); empty: the latest one.')
    # None (as stored by mupifDB for workflows registered without the key) means the default
    Instantiate: Annotated[bool, BeforeValidator(lambda v: True if v is None else v)] = Field(True, description='Allocate the model when the workflow is initialized; false: a template the workflow allocates itself later (Workflow._allocateModelByName), e.g. once per loop iteration.')

    @pydantic.model_validator(mode='after')
    def _moduleClass_or_jobmanager(self):
        if self.Jobmanager == '' and self.ModelID == '' and (self.Module == '' or self.Name == ''): raise ValueError(f'For metadata without Jobmanager or ModelID, Module and Name must not be empty ({self.Module=}, {self.Name=})')
        if self.ModelVersion != '' and self.ModelID == '': raise ValueError(f'ModelVersion ({self.ModelVersion}) needs ModelID (model {self.Name})')
        return self


class ModelWorkflowCommonMeta(BaseMeta):
    'Metadata common for both Model and Workflow'
    Name: Optional[str]=None
    ID: Union[str, int]=''
    Description: str=''
    Execution: Optional[ExecutionMeta]=None
    Inputs: List[InputMeta] = []
    Outputs: List[OutputMeta] = []

class ModelMeta(ModelWorkflowCommonMeta):
    Physics: Optional[PhysicsMeta]=None
    Solver: Optional[SolverMeta]=None

# TODO: should be *Meta
class ModelConfiguration(BaseMeta):
     '''
     Requirements of one model in an execution profile (see :mod:`mupif.modelplacement`): nameserver
     tags of model servers, e.g. ``Accuracy_High``, ``Runtime_seconds``, ``ModelID:<id>``.
     '''
     #: name of the model in the workflow (``Models[].Name``)
     Name: str
     #: tags a model server must all carry to run the model
     RequiredModelMetadata: List[str] = []
     #: tags preferring a model server (the more, the better)
     OptionalModelMetadata: List[str] = []

# TODO: should be *Meta
class WorkflowConfiguration(BaseMeta):
     Name: str
     Cost: Literal['$','$$','$$$'] # $, $$, or $$$
     Description: str
     Models: List[ModelConfiguration]


class EDMMappingMeta(BaseMeta):
    '''
    A root entity of the Digital Twin (Entity Data Model) the workflow works with; inputs and outputs
    refer to it by ``Name``, the first element of their ``EDMPath``. A root with ``createFrom`` or
    ``createNew`` is an output root, created by each execution; the others are input roots, whose
    entities the user chooses for each execution. See the chapter "Digital twins and simulations" of
    the manual.

    Unlike other metadata, unknown keys are refused: a misspelt key (``createfrom``) used to be accepted and
    ignored, which silently made an output root an input root.
    '''
    model_config = pydantic.ConfigDict(extra='forbid')

    Name: str = Field(description='Name of the root, the first element of EDMPath of inputs and outputs.')
    EDMEntity: str = Field(description='Entity type of the root (a type of the EDM schema).')
    DBName: str = Field(description='EDM database in which the root entities are stored.')
    createFrom: Optional[str] = Field(None, description='Output root, created by each execution as a clone of the root of this name (sharing what the outputs do not modify).')
    createNew: Optional[dict[str, Any]] = Field(None, description='Output root, created by each execution as a new entity with these attributes ({}: an empty entity).')
    EDMList: bool = Field(False, description='The root is a list of entities; the inputs and outputs mapped to it are mupif.DataList objects, one item for each entity.')

    @pydantic.model_validator(mode='after')
    def _one_way_to_create(self):
        if self.createFrom is not None and self.createNew is not None: raise ValueError(f'EDMMapping {self.Name}: createFrom and createNew are exclusive.')
        return self


class WorkflowMeta(ModelWorkflowCommonMeta):
    Models: List[ModelInWorkflowMeta] = []
    ExecutionProfiles: Optional[List[WorkflowConfiguration]] = None
    EDMMapping: List[EDMMappingMeta] = Field([], description='Root entities of the Digital Twin the workflow works with (see EDMPath of inputs and outputs).')

    @pydantic.model_validator(mode='after')
    def _edmMapping_rules(self):
        '''
        The rules of the mapping to the Digital Twin (chapter "Digital twins and simulations" of the manual); all
        broken rules are reported at once, each in its own line:

        * root names are unique;
        * ``createFrom`` names another root, which is an input root (outputs cannot be cloned before they exist);
        * the root of every ``EDMPath`` is in ``EDMMapping``;
        * an input or output mapped to an ``EDMList`` root is a ``mupif.DataList``, and a mapped ``mupif.DataList``
          is on an ``EDMList`` root;
        * inputs are not mapped to output roots (``createFrom``/``createNew``: created after the workflow ran);
        * fields and heavy structures (also in DataLists) are not mapped (they are stored with the execution).
        '''
        names = [m.Name for m in self.EDMMapping]
        if (dup := {n for n in names if names.count(n) > 1}): raise ValueError(f'EDMMapping: duplicate root names {", ".join(sorted(dup))}.')
        roots = {m.Name: m for m in self.EDMMapping}
        isOutputRoot = lambda m: m.createFrom is not None or m.createNew is not None
        errors = []
        for m in self.EDMMapping:
            if m.createFrom is None: continue
            if m.createFrom not in names or m.createFrom == m.Name:
                errors.append(f'EDMMapping {m.Name}: createFrom must name another root (not "{m.createFrom}").')
            elif isOutputRoot(roots[m.createFrom]):
                errors.append(f'EDMMapping {m.Name}: createFrom must name an input root; "{m.createFrom}" is an output root (created by the execution).')
        for kind, ios in (('input', self.Inputs), ('output', self.Outputs)):
            for io in ios:
                if io.EDMPath is None: continue
                what = f'{kind} {io.Name or "(unnamed)"} (EDMPath "{io.EDMPath}")'
                isList = io.Type.startswith('mupif.DataList[')
                item = io.Type[len('mupif.DataList['):-1] if isList else io.Type
                if item in UNMAPPED_TYPES:
                    errors.append(f'{what}: {io.Type} cannot be mapped to the twin (fields and heavy structures are stored with the execution).')
                rootName = EDMPATH_RE.fullmatch(io.EDMPath).group('root')
                root = roots.get(rootName)
                if root is None:
                    errors.append(f'{what}: root "{rootName}" is not in EDMMapping (roots: {", ".join(names) or "none"}).')
                    continue
                if root.EDMList and not isList:
                    errors.append(f'{what}: an {kind} on the EDMList root "{rootName}" must be a mupif.DataList (not {io.Type}).')
                if isList and not root.EDMList:
                    errors.append(f'{what}: a mupif.DataList {kind} must be on an EDMList root; root "{rootName}" is not an EDMList root.')
                if kind == 'input' and isOutputRoot(root):
                    errors.append(f'{what}: an input cannot be on the output root "{rootName}" (created by the execution, after the workflow ran).')
        if errors: raise ValueError('\n'.join(errors))
        return self



def publishedSchemas() -> dict[str, str]:
    '''
    The JSON schemas published with the documentation (``doc/source/_static/schema``; ``doc/source/conf.py`` writes
    them at every build, readthedocs serves them at a known URL): file name -> content.

    The copies tracked in git are compared with these by ``mupif/tests/test_schemas.py``; they used to be stale (no
    EDMMapping, no EDMPath), although the manual points to them.
    '''
    import json
    from . import heavystruct
    dump = lambda schema: json.dumps(schema, indent=1) + '\n'
    return {'ModelMeta.json': dump(ModelMeta.model_json_schema()),
            'WorkflowMeta.json': dump(WorkflowMeta.model_json_schema()),
            'HeavyStruct.json': dump(heavystruct.HeavyStructSchemaModel)}


#ModelMeta_JSONSchema=ModelMeta.schema_json()
#WorkflowMeta_JSONSchema=WorkflowMeta.schema_json()


##
## OLD, transfer comments and delete
##


if 0:
    import copy
    # Schema for metadata for Model and further passed to Workflow
    ModelSchema = {
        "type": "object",  # Object supplies a dictionary
        "properties": {
            # Name: e.g. Non-stationary thermal problem, obtained automatically from getApplicationSignature()
            # Name of the model (or workflow), e.g. "stationary thermal model", "steel buckling workflow"
            "Name": {"type": "string"},
            # ID: Unique ID of model (workflow), e.g. "Lammps", "CalculiX", "MFEM", "Buckling workflow 1"
            "ID": {"type": ["string", "integer"]},
            "Description": {"type": "string"},
            "Version_date": {"type": "string"},
            "Material": {"type": "string"},  # What material is simulated
            "Manuf_process": {"type": "string"},  # Manufacturing process or in-service conditions
            "Geometry": {"type": "string"},  # e.g. nanometers, 3D periodic box
            "Physics": {  # Corresponds to MODA Generic Physics
                "type": "object",
                "properties": {
                    # Type: MODA model type
                    "Type": {"type": "string", "enum": ["Electronic", "Atomistic", "Molecular", "Mesoscopic", "Continuum", "Other"]},
                    "Entity": {"type": "string", "enum": ["Atom", "Electron", "Grains", "Finite volume", "Other"]},
                    # Entity_description: E.g. Atoms are treated as spherical entities in space with the radius and mass
                    # determined by the element type
                    "Entity_description": {"type": "string"},
                    # Equation: List of equations' description such as Equation of motion, heat balance, mass conservation.
                    # MODA PHYSICS EQUATIONS
                    "Equation": {"type": "array"},
                    # Equation_quantities: e.g. Force, mass, potential, energy, stress, heat, temperature.
                    "Equation_quantities": {"type": "array"},
                    # Relation_description: Describes equilibrium of forces on an infinitesimal element, etc.
                    "Relation_description": {"type": "array"},
                    # Relation_formulation: Constitutive equation (material relation), e.g. force field, stress-strain,
                    # flow-gradient. MODA MATERIAL RELATIONS
                    "Relation_formulation": {"type": "array"}
                },
                "required": ["Type", "Entity"]
            },
            "Solver": {
                "properties": {
                    # Software: Name of the software (e.g.openFOAM). Corresponds to MODA SOFTWARE TOOL
                    "Software": {"type": "string"},
                    "Language": {"type": "string"},
                    "License": {"type": "string"},
                    "Creator": {"type": "string"},
                    "Version_date": {"type": "string"},
                    # Type: Type e.g. finite difference method for Ordinary Differential Equations (ODEs)
                    # Corresponds to MODA Solver Specification NUMERICAL SOLVER attribute.
                    "Type": {"type": "string"},
                    # Solver_additional_params: Additional parameters of numerical solver, e.g. time integration scheme
                    "Solver_additional_params": {"type": "string"},
                    "Documentation": {"type": "string"},  # Where published/documented
                    "Estim_time_step_s": {"type": "number"},  # Seconds
                    "Estim_comp_time_s": {"type": "number"},  # Seconds
                    "Estim_execution_cost_EUR": {"type": "number"},  # EUR
                    "Estim_personnel_cost_EUR": {"type": "number"},  # EUR
                    "Required_expertise": {"type": "string", "enum": ["None", "User", "Expert"]},
                    "Accuracy": {"type": "string", "enum": ["Low", "Medium", "High", "Unknown"]},
                    "Sensitivity": {"type": "string", "enum": ["Low", "Medium", "High", "Unknown"]},
                    "Complexity": {"type": "string", "enum": ["Low", "Medium", "High", "Unknown"]},
                    "Robustness": {"type": "string", "enum": ["Low", "Medium", "High", "Unknown"]}
                },
                "required": [
                    "Software", "Language", "License", "Creator", "Version_date", "Type", "Documentation",
                    "Estim_time_step_s", "Estim_comp_time_s", "Estim_execution_cost_EUR", "Estim_personnel_cost_EUR",
                    "Required_expertise", "Accuracy", "Sensitivity", "Complexity", "Robustness"
                ]
            },
            "Execution": {
                "properties": {
                    "ID": {"type": ["string", "integer"]},  # Optional application execution ID (typically set by workflow)
                    # Use_case_ID: user case ID (e.g. thermo-mechanical simulation coded as 1_1)
                    "Use_case_ID": {"type": ["string", "integer"]},
                    # Task_ID: user task ID (e.g. variant of user case ID such as model with higher accuracy)
                    "Task_ID": {"type": "string"},
                    "Log_URI": {"type": "string"},
                    "Status": {"type": "string", "enum": ["Instantiated", "Initialized", "Running", "Finished", "Failed"]},
                    "Progress": {"type": "number"},  # Progress in %
                    "Date_time_start": {"type": "string"},  # automatically set in Workflow
                    "Date_time_end": {"type": "string"},  # automatically set in Workflow
                    "Timeout": {"type": "integer"},  # maximum runtime in seconds
                    "Username": {"type": "string"},  # automatically set in Model and Workflow
                    "Hostname": {"type": "string"}  # automatically set in Model and Workflow
                },
                "required": ["ID"]
            },
            "Inputs": {
                "type": "array",  # List
                "items": {
                    "type": "object",  # Object supplies a dictionary
                    "properties": {
                        "Type": {"type": "string", "enum": [
                            "mupif.Property",
                            "mupif.TemporalProperty",
                            "mupif.Field",
                            "mupif.TemporalField",
                            "mupif.HeavyStruct",
                            "mupif.PyroFile",
                            "mupif.String",
                            "mupif.ParticleSet",
                            "mupif.GrainState",
                            "mupif.Function",
                            "mupif.DataList[mupif.Property]",
                            "mupif.DataList[mupif.TemporalProperty]",
                            "mupif.DataList[mupif.Field]",
                            "mupif.DataList[mupif.TemporalField]",
                            "mupif.DataList[mupif.HeavyStruct]",
                            "mupif.DataList[mupif.String]",
                            "mupif.DataList[mupif.ParticleSet]",
                            "mupif.DataList[mupif.GrainState]",
                            "mupif.DataList[mupif.Function]"
                        ]},
                        "Type_ID": {"type": "string", "enum": type_ids},  # e.g. PID_Concentration
                        "Obj_ID": {  # optional parameter for additional info, string or list of string
                            "anyof": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}]
                        },
                        "Name": {"type": "string"},
                        "ValueType": {"type": "string", "enum": ["Scalar", "Vector", "Tensor", "ScalarArray", "VectorArray", "TensorArray"]},
                        "Description": {"type": "string"},
                        "Units": {"type": "string"},
                        "Required": {"type": "boolean"},
                        "Set_at": {"type": "string", "enum": ["initialization", "timestep"]},
                        "EDMPath": {"type": "string"},
                        "EDMList": {"type": "boolean"}
                    },
                    "required": ["Type", "Type_ID", "Name", "Units", "Required", "Set_at"],
                    "allOf": [
                        {
                            "anyOf": [
                                {"required": ["ValueType"]},
                                {"allOf": [
                                    {"not": {
                                        "properties": {
                                            "Type": {"const": "mupif.Property"}
                                        }
                                    }},
                                    {"not": {
                                        "properties": {
                                            "Type": {"const": "mupif.TemporalProperty"}
                                        }
                                    }}
                                ]}

                            ]
                        }
                    ]
                }
            },
            "Outputs": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "Type": {"type": "string", "enum": [
                            "mupif.Property",
                            "mupif.TemporalProperty",
                            "mupif.Field",
                            "mupif.TemporalField",
                            "mupif.HeavyStruct",
                            "mupif.PyroFile",
                            "mupif.String",
                            "mupif.ParticleSet",
                            "mupif.GrainState",
                            "mupif.Function",
                            "mupif.DataList[mupif.Property]",
                            "mupif.DataList[mupif.TemporalProperty]",
                            "mupif.DataList[mupif.Field]",
                            "mupif.DataList[mupif.TemporalField]",
                            "mupif.DataList[mupif.HeavyStruct]",
                            "mupif.DataList[mupif.String]",
                            "mupif.DataList[mupif.ParticleSet]",
                            "mupif.DataList[mupif.GrainState]",
                            "mupif.DataList[mupif.Function]"
                        ]},
                        "Type_ID": {"type": "string", "enum": type_ids},  # e.g. mupif.DataID.FID_Temperature
                        "Obj_ID": {  # optional parameter for additional info, string or list of string
                            "anyof": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}]
                        },
                        "Name": {"type": "string"},
                        "ValueType": {"type": "string", "enum": ["Scalar", "Vector", "Tensor", "ScalarArray", "VectorArray", "TensorArray"]},
                        "Description": {"type": "string"},
                        "Units": {"type": "string"},
                        "EDMPath": {"type": "string"},
                        "EDMList": {"type": "boolean"}
                    },
                    "required": ["Type", "Type_ID", "Name", "Units"],
                    "allOf": [
                        {
                            "anyOf": [
                                {"required": ["ValueType"]},
                                {"allOf": [
                                    {"not": {
                                        "properties": {
                                            "Type": {"const": "mupif.Property"}
                                        }
                                    }},
                                    {"not": {
                                        "properties": {
                                            "Type": {"const": "mupif.TemporalProperty"}
                                        }
                                    }}
                                ]}

                            ]
                        }
                    ]
                }
            }
        },
        "required": [
            "Name", "ID", "Description", "Physics", "Solver", "Execution", "Inputs", "Outputs"
        ]
    }


    # reduced
    WorkflowSchema = {}
    WorkflowSchema["properties"].update({
        "Dependencies": {  # This i automatically generated according to self._models List.
            "type": "array",  # List of contained models/workflows
            "items": {
                "type": "object",  # Object supplies a dictionary
                "properties": {
                    "Label": {"type": "string"},  # Explicit label, given to the model/workflow by its parent workflow.
                    "Name": {"type": "string"},  # Obtained automatically from Model metadata.
                    "ID": {"type": ["string", "integer"]},  # Obtained automatically from Model metadata.
                    "Version_date": {"type": "string"},  # Obtained automatically from Model metadata.
                    "Type": {"type": "string", "enum": ["Model", "Workflow"]},  # Filled automatically.
                    "Dependencies": {"type": "array"}  # Object supplies a dictionary
                },
                "required": ["Name", "ID", "Version_date", "Type"]
            }
        },
        "Models": {
            "type": "array",  # List of contained models/workflows definition
            "items": {
                "type": "object",  # Object supplies a dictionary
                "properties": {
                    "Name": {"type": "string"},  # specifies access to the model using self.getModel('Name')
                    "Module": {"type": "string"},
                    "Class": {"type": "string"},
                    "Jobmanager": {"type": "string"},
                    "ModelID": {"type": "string"},
                    "Instantiate": {"type": "boolean"},
                },
                "required": ["Name"],
                "anyOf": [
                    {"required": ["Module", "Class"]},  # local module with the workflow class
                    {"required": ["Jobmanager"]},  # remote model
                    {"required": ["ModelID"]}  # remote model, on any model server serving this model ID
                ]
            }
        },
        "EDMMapping": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "Name": {"type": "string"},
                    "EDMEntity": {"type": "string"},
                    "DBName": {"type": "string"},
                    "createFrom": {"type": "string"},
                    "createNew": {"type": "object"},
                    "EDMList": {"type": "boolean"}
                },
                "required": ["Name", "EDMEntity", "DBName"]
            }
        },
    })
    WorkflowSchema["required"] = ["Name", "ID", "Description", "Execution", "Inputs", "Outputs", "Models"]

