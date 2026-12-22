.. _HPC:

HPC integration
--------------------------------------
The massively parallel simulations on HPC are typically run in scheduled execution mode, which ensures optimal allocation and use of resources. 
In this model, the user creates a job description file, describing what are the inputs, outputs, what to execute and specify resource allocation requirements (number of nodes, memory, required runtime).
The job is subsequently submitted and later executed by the HPC scheduling system when resources are available. 
In addition, there is typically no possibility of running permanent services on HPC side. 
This mode of operation has certain implications on how the HPC model interface is to be implemented.  

The efficient use of HPC resources requires that all needed pre and post processing should be done outside HPC, and only actual model execution be performed using HPC. 
Individual ModelServers responsible for interacting with simulation workflows must ensure, that resource allocation, preprocessing inputs and postprocessing outputs for 
or from actual model execution is done without using HPC resources, i.e., must be done before or after submitting the job and only the model execution phase should utilize HPC. 
This implies the need for running the model APIs on dedicated server (external resource to HPC), which interacts with HPC batch system to schedule the actual model execution.  

Additional considerations should be taken when the model is executed from workflow within time loop involving the data exchange with other models. 
The efficient utilization of HPC resources generally implies that in such a case, the model API should schedule the execution for individual time step 
updates of the model, and this may require the model API to support restart capability from saved state, to prevent model utilizing costly HPC resources when 
waiting for potentially other models involved in the time loop.  

There are different HPC integration levels possible with different requirements. 
Here we follow the less intrusive (from the HPC perspective) integration, illustrated on :numref:`fig-hpc-integration`. The requirements are following: 

- A dedicated platform user account needs to be set up on HPC side, allowing to perform file transfer and job submission. 
  On HPC, a standard job scheduling system is required (`Slurm <https://slurm.schedmd.com>`__, PBS / Torque).

- An external MuPIF node running a model server for models to be executed on HPC (with MuPIF installation). 
  The node will also run individual model APIs, responsible for input collection, preparation of job scripts and their scheduling on HPCs, monitoring execution and result collection. 
  The node must have network connectivity to HPC infrastructure allowing to perform file transfer and job submission using HPC credentials.  
  
 
.. _fig-hpc-integration:
.. figure:: img/hpc-integration.png

   Schema of 3rd party HPC integration 

 

MuPIF provides helpers for this pattern in :mod:`mupif.hpc_tool`: the class ``HPCTool`` submits a
job script to a PBS/Torque or Slurm batch system (``SchedulingType.TORQUE`` / ``SLURM``), locally or
on the login node of the cluster over ``ssh`` (``ssh_login='user@cluster'``, with key
authentication), polls its status and waits until it is done (``submit_job``,
``get_job_status``, ``wait_until_job_is_done``). The older module :mod:`mupif.pbs_tool` provides the
same functions for PBS only.

The arguments of ``qsub``/``sbatch`` are best given as a list. A string is split as a shell would split it, but no
shell interprets it: ``;``, ``$(...)`` or backquotes in a file name are plain characters, here and on the login
node. A failed submission raises :class:`mupif.hpc_tool.HPCJobError`, and so does a job which ends without
completing (Slurm ``CANCELLED``, ``TIMEOUT``, ``FAILED`` ...) while it is waited for. A job which the batch system
no longer knows counts as done. When the status cannot be read (the login node or the batch system does not
answer), it is asked again, less and less often, up to ``unknownTimeout`` seconds (default 600).

A model using it typically

#. writes the input files of the solver in ``solveStep`` (from the data set by ``set``),
#. transfers them to the cluster and submits the job script,
#. waits until the job is done (``wait_until_job_is_done``), or returns at once when
   ``solveStep`` runs in the background and reports completion by ``isSolved``,
#. transfers the results back and parses them when the outputs are requested by ``get``.

*examples/10-jobMan-distrib-PBS* shows a model server whose model submits its computation as a
PBS job (it needs a batch system and is not run by ``runex.py``).

Solvers on the cluster can be provided as Apptainer images (:numref:`sect-execution-servers`),
which most HPC systems support without root privileges; the same image can then be used by
execution servers and in batch jobs.
