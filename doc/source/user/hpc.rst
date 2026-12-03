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
  On HPC, standardized job scheduling subsystem is required ​(SLURM Workload manager, 2021)​,​ (Wikipedia article on Portable Batch System, 2021)​. 

- External MuPIF node running ModelServer service for models to be executed on HPC (with MuPIF installation). 
  The node will also run individual model APIs, responsible for input collection, preparation of job scripts and their scheduling on HPCs, monitoring execution and result collection. 
  The node must have network connectivity to HPC infrastructure allowing to perform file transfer and job submission using HPC credentials.  
  
 
.. _fig-hpc-integration:
.. figure:: img/hpc-integration.png

   Schema of 3rd party HPC integration 

 

The MuPIF platform has been extended to provide dedicated HPC integration layer, that abstracts the various aspects of HPC integration: secure data transfer, 
job submission and monitoring. Both mainstream job submission systems (PBS, SLURM) are supported. 



