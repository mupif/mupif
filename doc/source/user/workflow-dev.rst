.. _sect-workflow-dev:

Developing workflows
=====================

Multiscale and multiphysics simulations are natively supported in MuPIF, allowing easy data
passing from one model to another, synchronizing and steering all models. A simulation workflow
(also called a simulation scenario) defines (1) the execution model (steering of the models) and
(2) the data model (how data are passed and exchanged). In MuPIF, a workflow is Python code
combining MuPIF components: a plain script (:numref:`sect-start-workflow`), or, preferably, a
class derived from :obj:`~mupif.Workflow`.

A workflow can also be composed graphically in the `workflow editor
<https://www.mupif.org/platform/workflow-editor/>`__, which generates the Python class (see
below).


Workflow templates
--------------------

Two basic patterns of coupling models in a time loop are the sequential and the loosely coupled
workflow. In each time step, the workflow chooses the time step increment (the smallest critical
time step of the models), solves the models and passes data between them. Inputs are evaluated at
the assembly time of the receiving model.

Sequential
~~~~~~~~~~~~~

.. figure:: img/workflow-sequential.png

   Sequential workflow template


.. code-block:: python

    import mupif as mp

    time = 0.*mp.U.s
    targetTime = 10.*mp.U.s
    timeStepNumber = 0

    while time < targetTime:
        dt = min(m1.getCriticalTimeStep(), m2.getCriticalTimeStep(), m3.getCriticalTimeStep(),
                 targetTime-time)  # the last step ends at targetTime
        time = time+dt
        timeStepNumber += 1
        istep = mp.TimeStep(time=time, dt=dt, targetTime=targetTime, number=timeStepNumber)

        m1.solveStep(istep)
        m2.set(m1.get(mp.DataID.PID_Concentration, m2.getAssemblyTime(istep)))
        m2.solveStep(istep)
        # ...
        m3.solveStep(istep)

    for m in (m1, m2, m3):
        m.terminate()


Loosely coupled
~~~~~~~~~~~~~~~~

.. figure:: img/workflow-loosely-coupled.png

   Loosely coupled workflow template

Models 1 and 2 are iterated within each time step until convergence; ``finishStep`` tells them
that the step has converged.

.. code-block:: python

    while time < targetTime:
        dt = min(m1.getCriticalTimeStep(), m2.getCriticalTimeStep(), m3.getCriticalTimeStep(),
                 targetTime-time)  # the last step ends at targetTime
        time = time+dt
        timeStepNumber += 1
        istep = mp.TimeStep(time=time, dt=dt, targetTime=targetTime, number=timeStepNumber)

        converged = False
        while not converged:
            m1.solveStep(istep)
            m2.set(m1.get(dataID1, m2.getAssemblyTime(istep)))
            m2.solveStep(istep)
            m1.set(m2.get(dataID2, m1.getAssemblyTime(istep)))
            converged = checkConvergence()
        m1.finishStep(istep)
        m2.finishStep(istep)

        m3.solveStep(istep)

Errors of the models are raised as exceptions (:obj:`~mupif.APIError` and derived classes) and
end the workflow unless caught.


Workflow as a class
---------------------

A workflow can be regarded as a computational recipe and written as a plain Python script, but
representing it as a class has many advantages. Any workflow can be considered as a (more complex)
model with specific inputs and outputs. The :obj:`~mupif.Workflow` class, derived from
:obj:`~mupif.Model`, is the base class of all workflow implementations. This allows to build a
hierarchy of workflows, where a top-level workflow uses existing models and workflows. Moreover, a
workflow class can be registered in MuPIF DB and executed by its scheduler, with its inputs taken
from and outputs stored to the Digital Twin (:numref:`sect-digital-twin`), and its models are
allocated on remote resources automatically.

A workflow class defines its metadata and implements the same methods as a model: ``set`` and
``get`` to map its inputs and outputs, ``solveStep`` to solve one time step, and possibly
``initialize``. :obj:`~mupif.Workflow` adds ``solve``, which runs the time loop over time steps up
to the target time (set as the input ``PID_Time`` with object ID ``targetTime``), calling
``solveStep``.

Workflow metadata
~~~~~~~~~~~~~~~~~~

The metadata of a workflow (:obj:`~mupif.meta.WorkflowMeta`) have the same identification and
``Inputs`` / ``Outputs`` as those of a model (:numref:`sect-api-dev`), and in addition:

``Models``
   The models the workflow uses. Each has a ``Name`` (used in the workflow code:
   ``self.getModel(name)``) and says where the model comes from:

   * ``Module`` and ``Class``: a local model, instantiated in the workflow's process;
   * ``Jobmanager``: the name of a model server running the model (any of its instances);
   * ``ModelID``: the ID of the model (``ID`` in its metadata): any model server of that model,
     or any execution server running the published model package of that ID; ``ModelVersion``
     pins the package version (default: the latest one).

   ``Jobmanager`` and ``ModelID`` may be combined. ``Instantiate: False`` marks a template which
   is not allocated by ``initialize``; the workflow allocates copies itself when it needs them
   (e.g. one per loop iteration).

``ExecutionProfiles``
   Optional list of execution profiles, alternative requirements on the servers the models run
   on (see below).

``Workflow.initialize`` allocates all models (locally, or remotely through the nameserver, see
:numref:`sect-model-placement`) and initializes them. ``getModelServers()`` returns the model
server each model was allocated on, ``getModelPackages()`` the model package (ID, version, digest)
of models run by execution servers; MuPIF DB stores both with the execution.

Execution profiles
~~~~~~~~~~~~~~~~~~~

When a model can run on several servers (several instances, or several servers of the same
``ModelID``), execution profiles let the user choose among them, e.g. a cheaper or a more
accurate variant. Each profile has a ``Name``, a ``Cost`` (``$``, ``$$`` or ``$$$``), a
``Description``, and for each model the nameserver tags which its server must carry
(``RequiredModelMetadata``) or which are preferred (``OptionalModelMetadata``). Model servers are
tagged with their name, ``ModelID:<ID>``, and the ``Accuracy_<x>``, ``Robustness_<x>`` and
``Runtime_<seconds|minutes|hours|days>`` of their model's ``Solver`` metadata. From
*examples/14-multipleModelServers*:

.. code-block:: python

   'Models': [
       {'Name': 'model', 'Jobmanager': 'example14.mechanical', 'ModelID': 'Mechanical-1'}
   ],
   'ExecutionProfiles': [
       {'Name': 'Prefer the alternative server', 'Cost': '$$',
        'Description': 'Any compatible server, the alternative one if it is free',
        'Models': [{'Name': 'model', 'RequiredModelMetadata': [],
                    'OptionalModelMetadata': ['example14.mechanical-alt']}]},
       {'Name': 'Main servers only', 'Cost': '$',
        'Description': 'Only the instances of example14.mechanical',
        'Models': [{'Name': 'model', 'RequiredModelMetadata': ['example14.mechanical'],
                    'OptionalModelMetadata': []}]},
   ]

The profile is selected by its index in the execution metadata
(``{'Execution': {'ExecutionProfileIndex': 1}}``, passed to ``initialize``); ``-1`` (the
default) means no profile: any compatible server. In MuPIF DB, the user chooses the profile when
creating an execution.


Workflow example
---------------------

To illustrate the concept, a simple example of a steady state, sequential, thermo-mechanical
workflow on a two-dimensional domain is presented. The full implementation is in
*examples/06-stacTM-local*.

The workflow combines a thermal model, solving the energy balance and yielding the temperature
field, and a mechanical model, solving the momentum balance and yielding the displacement field
(and strain and stress fields, obtained by postprocessing the displacement field).

In the presented example, we consider a domain representing a simple cantilever, clamped on the
left hand side and subjected to thermal loading, see :numref:`fig-cantilever-thermal`. Heat
convection is prescribed on the top edge with ambient temperature 10°C. Left and bottom edges
have prescribed temperature 0°C, the right edge has no boundary condition. Initial temperature is
set to 0°C, heat conductivity is 1 W/m/K, heat capacity 1.0 J/kg/K, material density 1.0 kg/m³.
The material has Young's modulus 30 GPa, Poisson's ratio 0.25 and coefficient of linear thermal
expansion 12e-6°C⁻¹.

.. _fig-cantilever-thermal:
.. figure:: img/cantilever-thermal.png

   Elastic cantilever subjected to thermal boundary conditions.

The schema of the workflow is depicted in :numref:`fig-thermo-mech-flow`. First, the temperature
distribution is solved in the whole domain from the given initial and boundary conditions. Here we
assume for simplicity that the thermal problem is defined in a model specific input file, which is
passed to the thermal model (using the *set* method). Next, the thermal model is solved
(*solveStep*), the resulting steady state temperature field is requested (*get*) and passed to the
mechanical model (*set*), which is solved as well (*solveStep*); finally, the displacement field is
available.

.. _fig-thermo-mech-flow:
.. figure:: img/thermo-mech-flow.png

   Thermo-mechanical simulation flow

One of the advantages of representing spatial fields as data components is that the
discretizations of the thermal and mechanical problems can be different, as the temperature field
takes care of the interpolation. The mesh of the thermal problem consists of 50 linear elements
and 55 nodes, the mesh of the mechanical problem of 160 linear elements and 168 nodes. Results of
the final step are shown in :numref:`fig-thermo-mech-results`.

.. _fig-thermo-mech-results:
.. figure:: img/thermo-mech-results.png

   Results of thermo-mechanical simulation

The workflow class of *examples/06-stacTM-local* (the thermal and mechanical models are the demo
models in :mod:`mupif.demo`):

.. code-block:: python

    import mupif as mp

    class Example06(mp.Workflow):

        def __init__(self, metadata=None):
            MD = {
                'Name': 'Thermo-mechanical stationary problem',
                'ID': 'Thermo-mechanical-1',
                'Description': 'stationary thermo-mechanical problem using finite elements on rectangular domain',
                'Inputs': [],
                'Outputs': [
                    {'Type': 'mupif.Field', 'Type_ID': 'mupif.DataID.FID_Temperature', 'Name': 'Temperature field',
                     'Description': 'Temperature field on 2D domain', 'Units': 'degC', 'ValueType': 'Scalar'},
                    {'Type': 'mupif.Field', 'Type_ID': 'mupif.DataID.FID_Displacement', 'Name': 'Displacement field',
                     'Description': 'Displacement field on 2D domain', 'Units': 'm', 'ValueType': 'Vector'}
                ],
                'Models': [
                    {'Name': 'thermal', 'Module': 'mupif.demo', 'Class': 'ThermalModel'},
                    {'Name': 'mechanical', 'Module': 'mupif.demo', 'Class': 'MechanicalModel'}
                ]
            }
            super().__init__(metadata=MD)
            self.updateMetadata(metadata)

        def initialize(self, workdir='', metadata=None, validateMetaData=True, **kwargs):
            # allocates and initializes the models
            super().initialize(workdir=workdir, metadata=metadata, validateMetaData=validateMetaData, **kwargs)
            self.getModel('thermal').set(mp.PyroFile(filename='inputT.in', mode='rb', dataID=mp.DataID.ID_InputFile))
            self.getModel('mechanical').set(mp.PyroFile(filename='inputM.in', mode='rb', dataID=mp.DataID.ID_InputFile))

        def solveStep(self, istep, stageID=0, runInBackground=False):
            self.getModel('thermal').solveStep(istep, stageID, runInBackground)
            self.getModel('mechanical').set(self.getModel('thermal').get(mp.DataID.FID_Temperature, istep.getTime()))
            self.getModel('mechanical').solveStep(istep, stageID, runInBackground)

        def get(self, objectTypeID, time=None, objectID=""):
            if objectTypeID == mp.DataID.FID_Temperature:
                return self.getModel('thermal').get(objectTypeID, time, objectID)
            elif objectTypeID == mp.DataID.FID_Displacement:
                return self.getModel('mechanical').get(objectTypeID, time, objectID)
            raise mp.APIError('Unknown field ID')

        def getCriticalTimeStep(self):
            return 1*mp.U.s

        def getApplicationSignature(self):
            return "Example06 workflow 1.0"

        def getAPIVersion(self):
            return "1.0"


    demo = Example06()
    demo.initialize(metadata={'Execution': {'ID': '1', 'Use_case_ID': '1_1', 'Task_ID': '1'}})
    tstep = mp.TimeStep(time=1*mp.U.s, dt=1*mp.U.s, targetTime=10*mp.U.s)
    demo.solveStep(tstep)
    tf = demo.get(mp.DataID.FID_Temperature, tstep.getTime())
    mf = demo.get(mp.DataID.FID_Displacement, tstep.getTime())
    print(tf.evaluate((4.1, 0.9, 0.0)).getValue()[0], mf.evaluate((4.1, 0.9, 0.0)).getValue()[1])
    demo.terminate()

The same workflow runs locally or distributed: only the ``Models`` metadata change. In
*examples/07-stacTM-JobMan-distrib* both models run on model servers
(``'Jobmanager': ...`` instead of ``Module`` and ``Class``), and
*examples/08-transiTM-JobMan-distrib* is a transient variant with both models on model servers.

.. |image-therm| image:: img/app-therm.png
.. |image-mech| image:: img/app-mech.png

.. csv-table:: Thermo-mechanical examples in local and distributed configurations.
   :header-rows: 1

   Example,Problem,Thermal model |image-therm|,Mechanical model |image-mech|
   06-stacTM-local,stationary,local,local
   07-stacTM-JobMan-distrib,stationary,model server,model server
   08-transiTM-JobMan-distrib,transient,model server,model server


Workflow editor
--------------------

The structure of a workflow can be defined graphically in the low-code `workflow editor
<https://www.mupif.org/platform/workflow-editor/>`__ (source code:
`github.com/mupif/webWE <https://github.com/mupif/webWE>`__), which translates it into a Python
implementation of a :obj:`~mupif.Workflow` class. The workflow is composed of blocks (the workflow,
models, variables, loops, conditions, ...) with input and output data slots; the data flow is
defined by links connecting the data slots. The editor stores the workflow structure in a JSON
format following the schema
`project_schema.json <https://json-schema-viewer.vercel.app/view?url=https://raw.githubusercontent.com/mupif/webWE/master/project_schema.json&expand_buttons=on&show_breadcrumbs=on>`__.

The JSON representation can also be transformed into Python code from the command line with
Node.js:

.. code-block:: console

    node webWE/examples/app_json_to_python.js workflow.json workflow.py class

For example, the workflow
`example01.json <https://github.com/mupif/webWE/blob/master/examples/example01.json>`__ is
transformed into `example01_ref.py <https://github.com/mupif/webWE/blob/master/examples/example01_ref.py>`__.
The editor was developed in the Musicode project; see the paper by Campagna et al. (2025) in
:numref:`sect-references`.
