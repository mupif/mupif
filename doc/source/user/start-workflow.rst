.. _sect-start-workflow:

Example: workflow with two models
----------------------------------

A simulation workflow in MuPIF is Python code built from the basic building blocks (components)
defined by MuPIF. These components represent fundamental entities in the model space: individual
models (simulation tools), instances of data types, solution steps, etc. The top-level abstract
classes defining their common interfaces are described in :numref:`Platform-APIs`.

This section presents a simple, minimal working example illustrating the basic concept, written as
a plain script and executed locally. How to write workflows as classes is shown in
:numref:`sect-workflow-dev`, how to run the models on remote computers in
:numref:`sect-distributed-model`.

The example illustrates the so-called weak coupling: in each solution step, the first model
(``app1``) produces a property (``DataID.PID_Time_step``; its value is simply the current time)
which is passed to the second model (``app2``); the second model accumulates the received values
and returns their sum (``DataID.PID_Time``). This is repeated for each solution step. The example also
shows how the time steps are generated to satisfy the time step stability requirements of the
individual models.

.. _list-simple-ex:
.. code-block:: python

    import mupif as mp
    # Application1 and Application2 are defined in examples/01-local/Example01.py

    time = 0
    timestepnumber = 0
    targetTime = 1.0

    app1 = Application1()
    app2 = Application2()

    executionMetadata = {'Execution': {'ID': '1', 'Use_case_ID': '1_1', 'Task_ID': '1'}}
    app1.initialize(metadata=executionMetadata)
    app2.initialize(metadata=executionMetadata)

    while abs(time - targetTime) > 1.e-6:
        # determine the critical time step
        dt = min(app1.getCriticalTimeStep().inUnitsOf('s').getValue(),
                 app2.getCriticalTimeStep().inUnitsOf('s').getValue())
        # update time, make sure we reach targetTime at the end
        time = min(time+dt, targetTime)
        timestepnumber = timestepnumber+1
        # create a time step
        istep = mp.TimeStep(time=time, dt=dt, targetTime=targetTime, unit=mp.U.s, number=timestepnumber)

        # solve the first model
        app1.solveStep(istep)
        # pass its output to the second model, at the time the second model needs it
        c = app1.get(mp.DataID.PID_Time_step, app2.getAssemblyTime(istep))
        app2.set(c)
        # solve the second model
        app2.solveStep(istep)
        prop = app2.get(mp.DataID.PID_Time, app2.getAssemblyTime(istep))
        print(f'Time: {istep.getTime()}, value: {c.getValue()}, accumulated: {prop.getValue()}')

    # terminate the models
    app1.terminate()
    app2.terminate()

The full listing of this example, including the two models, is in
`examples/01-local <https://github.com/mupif/mupif/tree/master/examples/01-local>`__. The
examples in the *examples* directory illustrate many other aspects (see
:numref:`sect-platform-installation`), including field mapping, VTK output, units, distributed
models, model servers and execution servers.
