.. _sect-api-dev:


Developing a model (Model API)
=================================

To connect a simulation tool to the platform, a new class derived from :obj:`~mupif.Model` is
created, implementing the MuPIF *Model* interface. The *Model* class defines a generic interface
in terms of general purpose, problem independent methods, designed to steer the model and to
exchange data with it. The table gives an overview; the complete specification is in
:obj:`mupif.Model`.

.. list-table:: The Model interface
   :header-rows: 1
   :widths: 45 55

   * - Method
     - Description
   * - ``__init__(self, metadata=None, **kw)``
     - Constructor: defines the metadata of the model (see below).
   * - ``initialize(self, workdir='', metadata=None, validateMetaData=True, **kw)``
     - Initializes the model: sets the work directory, merges the metadata given by the caller
       (e.g. execution metadata from the workflow) and validates them.
   * - ``set(self, obj, objectID='')``
     - Sets an input: ``obj`` is a data component (property, field, file, ...); its type and
       ``DataID`` say what it is, ``objectID`` where it applies (e.g. a boundary or a
       subdomain).
   * - ``get(self, objectTypeID, time=None, objectID='')``
     - Returns an output identified by its ``DataID``, at the given time, for the given
       ``objectID``.
   * - ``solveStep(self, tstep, stageID=0, runInBackground=False)``
     - Solves the problem for the given :obj:`~mupif.TimeStep`.
   * - ``isSolved(self)``, ``wait(self)``
     - When ``solveStep`` runs in the background: has it finished; wait until it has.
   * - ``finishStep(self, tstep)``
     - Called after the global convergence within a time step (in loosely coupled workflows).
   * - ``getCriticalTimeStep(self)``
     - Returns the critical (largest stable) time step increment of the model.
   * - ``getAssemblyTime(self, tstep)``
     - Returns the time at which the model assembles its governing equations within a time
       step (inputs should be evaluated at this time).
   * - ``storeState(self, tstep)``, ``restoreState(self, tstep)``
     - Store and restore the state of the model (e.g. for restarts).
   * - ``getApplicationSignature(self)``, ``getAPIVersion(self)``
     - Identification of the model and of its API version.
   * - ``terminate(self)``
     - Terminates the model and releases its resources.

The older type-specific methods (``getField``, ``setProperty``, ...) were replaced by the generic
``get`` and ``set`` with :obj:`~mupif.DataID`.


Model metadata
---------------

Every model describes itself by metadata (:obj:`~mupif.meta.ModelMeta`, see
:numref:`sect-schemas-doc`), validated by ``initialize``. They are used by workflows and MuPIF DB
to check and connect inputs and outputs, by the scheduler and the model registries, and they
document the model:

``Name``, ``ID``, ``Description``
   Identification. ``ID`` is the model ID which workflows can ask for (``ModelID``, see
   :numref:`sect-workflow-dev`).
``Physics``
   ``Type`` (``Electronic``, ``Atomistic``, ``Molecular``, ``Mesoscopic``, ``Continuum``,
   ``Other``), ``Entity`` (``Atom``, ``Electron``, ``Grains``, ``Finite volume``, ``Other``), the
   equations and relations solved.
``Solver``
   The software behind the model: name, language, license, creator, version, documentation,
   estimated time step, computational time and costs, required expertise, and the accuracy,
   sensitivity, complexity and robustness (``Low`` / ``Medium`` / ``High`` / ``Unknown``). These
   may also be used to select a model server in execution profiles.
``Inputs``, ``Outputs``
   The list of inputs and outputs, each with ``Type`` (``mupif.Property``, ``mupif.Field``,
   ``mupif.PyroFile``, ``mupif.HeavyStruct``, ``mupif.String``, ...), ``Type_ID`` (the
   ``DataID``), ``Obj_ID``, ``Name``, ``Description``, ``Units``, ``ValueType`` (``Scalar``,
   ``Vector``, ``Tensor``; required for properties and fields), ``Required``; inputs also
   ``Set_at`` (``initialization`` or ``timestep``).
``Execution``
   Filled in by the platform when the model runs (execution ID, status, user, host, ...).


Example
--------

A complete model, from *examples/13/application13.py* (shortened): it multiplies two inputs.

.. code-block:: python

   import Pyro5.api
   import mupif as mp

   @Pyro5.api.expose
   class Application13(mp.Model):
       def __init__(self, metadata=None, **kwargs):
           MD = {
               'Name': 'Demo multiplicator',
               'ID': 'demo_multiplicator',
               'Description': 'Computes multiplication of two given values',
               'Physics': {'Type': 'Other', 'Entity': 'Other'},
               'Solver': {
                   'Software': 'Python script', 'Language': 'Python3', 'License': 'LGPL',
                   'Creator': 'Stanislav', 'Version_date': '12/2021', 'Type': 'Multiplicator',
                   'Documentation': 'Nowhere', 'Estim_time_step_s': 1, 'Estim_comp_time_s': 0.01,
                   'Estim_execution_cost_EUR': 0.01, 'Estim_personnel_cost_EUR': 0.01,
                   'Required_expertise': 'None', 'Accuracy': 'High', 'Sensitivity': 'Low',
                   'Complexity': 'Low', 'Robustness': 'High'
               },
               'Inputs': [
                   {'Type': 'mupif.Property', 'Type_ID': 'mupif.DataID.PID_Time', 'Name': 'Value_1',
                    'Obj_ID': '1', 'Description': 'Input value 1', 'Units': 's', 'Required': True,
                    'Set_at': 'timestep', 'ValueType': 'Scalar'},
                   {'Type': 'mupif.Property', 'Type_ID': 'mupif.DataID.PID_Time', 'Name': 'Value_2',
                    'Obj_ID': '2', 'Description': 'Input value 2', 'Units': 's', 'Required': True,
                    'Set_at': 'timestep', 'ValueType': 'Scalar'},
               ],
               'Outputs': [
                   {'Type': 'mupif.Property', 'Type_ID': 'mupif.DataID.PID_Time',
                    'Name': 'Multiplication_result', 'Description': 'Result of multiplication',
                    'Units': 's^2', 'ValueType': 'Scalar'}
               ],
           }
           super().__init__(metadata=MD, **kwargs)
           self.updateMetadata(metadata)
           self.value_1 = self.value_2 = self.result = 0.

       def set(self, obj, objectID=""):
           if obj.isInstance(mp.Property) and obj.getPropertyID() == mp.DataID.PID_Time:
               if objectID == '1':
                   self.value_1 = obj.inUnitsOf(mp.U.s).getValue()
               elif objectID == '2':
                   self.value_2 = obj.inUnitsOf(mp.U.s).getValue()

       def get(self, objectTypeID, time=None, objectID=""):
           if objectTypeID == mp.DataID.PID_Time:
               return mp.ConstantProperty(value=self.result, propID=mp.DataID.PID_Time,
                                          valueType=mp.ValueType.Scalar, unit=mp.U.s*mp.U.s,
                                          time=time)
           raise mp.APIError(f'Unknown output {objectTypeID}')

       def solveStep(self, tstep, stageID=0, runInBackground=False):
           self.result = self.value_1*self.value_2

       def getCriticalTimeStep(self):
           return 1000.*mp.U.s

       def getApplicationSignature(self):
           return "Application13"

The ``@Pyro5.api.expose`` decorator makes the methods of the class callable remotely, so that the
model can run on a model server (:numref:`sect-distributed-model`). The same class can be run
locally, on a model server, or packaged as a model package for execution servers
(:numref:`sect-execution-servers`).

The `Model API generator <https://github.com/mupif/webWE>`__ (part of the workflow editor
project) generates the skeleton of a model class, including its metadata, from a form in the
browser. The `API development tutorial
<https://github.com/mupif/jupyter-demos/blob/main/API-development/index.ipynb>`__ walks through
writing a model step by step.


Native and indirect implementation
-----------------------------------

From the perspective of an individual simulation tool, the interface can be implemented directly
(natively) or indirectly.

-  **Native implementation** of a *Model* interface requires model written in
   Python, or a model with Python interface. In this case the *Model*
   methods will be implemented directly using direct calls to suitable
   application’s functions and procedures, including necessary internal
   data conversions. In general, each application (in the form of a
   dynamically linked library) can be loaded and called, but care must
   be taken to convert Python data types into target application data
   types. More convenient is to use a wrapping tool (such as Swig [11],
   Boost [12] or PyBind11 [13]) that can generate a Python interface to the application,
   generally taking care of data conversions for the basic types. The
   result of wrapping is a set of Python functions or classes,
   representing their application counterparts. The user calls an
   automatically generated Python function which performs data
   conversion and calls the corresponding native equivalent.

-  **Indirect implementation** of a *Model* interface is based on wrapper class implementing
   Model interface that implements the interface indirectly, using, for
   example, simulation tool scripting or I/O capabilities. In this case
   the application is typically standalone application, executed by the
   wrapper in each solution step. For the typical solution step, the
   wrapper class has to cache all input data internally (by overloading
   corresponding set methods), execute the application from previously
   stored state, passing input data, and parsing its output(s) to
   collect return data (requested using get methods).

The indirect implementation is common for commercial tools (Abaqus, COMSOL, ...), which are run
as external programs. The basics are the same: a new class derived from *Model* represents the
interface to the external model, and the communication with the external program (typically
through files) is hidden behind the generic *Model* interface. Typical procedure consists of
three steps. In the first step, when input parameters of the model are being set (using the
*set* method), the class has to remember all input parameters. In the second step, when the
application is to be executed (using the *solveStep* method), a template input file is used to
produce the actual input file with substituted values of input parameters. After the input
file(s) are generated, the application itself is executed, typically producing output file(s)
with results. In the last step, when the model outputs are requested (using the *get* method),
the corresponding values are obtained by parsing the output files.

To illustrate this concept, consider a model computing the average value from a property
(concentration) time history by an existing external application, which reads the input values
from a file. The model accumulates the input values of concentrations in a list in its *set*
method. During the solution (*solveStep* method), the accumulated values are written into a file,
the external application is executed, reading the created file as input and producing an output
file containing the computed average. The output file is parsed when the average value is
requested (*get* method).

.. _fig-indirect-api:
.. figure:: img/MuPIF-Indirect-api.*

   Typical workflow in indirect approach for API implementation

Simulation codes which need licenses or installations that cannot be redistributed are run on
the computers where they are installed, either by a model server of their own or by an execution
server declaring them as a *host capability* (:numref:`sect-execution-servers`).
