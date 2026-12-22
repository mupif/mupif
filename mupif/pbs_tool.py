"""
PBS/Torque jobs submitted from this machine: the functions of :class:`mupif.hpc_tool.HPCTool` for
``SchedulingType.TORQUE`` (see there, also for how commands are run and statuses are told).
"""
from .hpc_tool import HPCTool, HPCJobError, SchedulingType

_tool = HPCTool(SchedulingType.TORQUE)


def check_if_job_is_done(jobid):
    """See :meth:`mupif.hpc_tool.HPCTool.check_if_job_is_done`."""
    return _tool.check_if_job_is_done(jobid)


def wait_until_job_is_done(jobid, checking_frequency=10., timeout=None, unknownTimeout=600.):
    """See :meth:`mupif.hpc_tool.HPCTool.wait_until_job_is_done`."""
    return _tool.wait_until_job_is_done(jobid, checking_frequency=checking_frequency, timeout=timeout, unknownTimeout=unknownTimeout)


def submit_job(command, directory=None):
    """
    Submit a job: ``qsub`` with the arguments *command* (a list, or a string split like a shell does, not interpreted).

    See :meth:`mupif.hpc_tool.HPCTool.submit_job`. (It used to run ``qsub <command>`` by a shell, and to return
    ``'Unknown'`` when it failed; it raises :class:`~mupif.hpc_tool.HPCJobError` now.)

    :return: the job ID
    """
    return _tool.submit_job(command, directory=directory)


def get_job_status(jobid):
    """See :meth:`mupif.hpc_tool.HPCTool.get_job_status`."""
    return _tool.get_job_status(jobid)
