"""
Submitting computations to batch systems (PBS/Torque, Slurm) and waiting for them, locally or on the login node
of a cluster over ``ssh`` (see the HPC chapter of the user documentation).

Commands are run without a local shell: the arguments of ``qsub``/``sbatch`` are given as a list, or as a string
split like a shell does (:func:`shlex.split`) but never interpreted (no ``;``, ``$(...)``, globs). Over ``ssh``, the
remote command is quoted argument by argument (:func:`shlex.join`). Exit statuses are checked.

The status of a job is polled. A job which the batch system no longer knows (finished jobs are forgotten after a
while) counts as done, as before; a job which ended without completing (cancelled, timed out, failed) makes the wait
end with :class:`HPCJobError`; a status which cannot be read (the login node or the batch system unreachable) is
asked again, less and less often, for at most *unknownTimeout* seconds.
"""
import logging
import re
import shlex
import subprocess
import time as timemod
from enum import Enum

import deprecated

log = logging.getLogger(__name__)


class HPCJobError(RuntimeError):
    """A batch job ended without completing, or its status could not be read for too long."""


#: seconds a command (qsub, qstat, ssh ...) may take
COMMAND_TIMEOUT = 120.
#: longest interval between two status queries when the status cannot be read (seconds)
MAX_BACKOFF = 300.

#: status of a job the batch system does not know (any more): taken as done, its outcome is not known
NOT_FOUND = 'NotFound'
#: status which could not be read (the command failed)
UNKNOWN = 'Unknown'

#: PBS/Torque state letters (column ``S`` of ``qstat``) and their names
TORQUE_STATES = {'C': 'Completed', 'F': 'Finished', 'X': 'Expired', 'E': 'Exiting', 'H': 'Held', 'Q': 'Pending',
                 'R': 'Running', 'T': 'Transfering', 'W': 'Waiting', 'S': 'Suspended', 'U': 'Suspended',
                 'B': 'Begun', 'M': 'Moved'}
#: PBS/Torque states of a job which has ended (PBS does not tell success in qstat)
TORQUE_DONE = {'Completed', 'Finished', 'Expired', NOT_FOUND}
TORQUE_FAILED = set()
#: Slurm states (``JobState`` of ``scontrol show job``) of a job which ended successfully, or not
SLURM_DONE = {'COMPLETED', NOT_FOUND}
SLURM_FAILED = {'FAILED', 'CANCELLED', 'TIMEOUT', 'NODE_FAIL', 'PREEMPTED', 'OUT_OF_MEMORY', 'BOOT_FAIL', 'DEADLINE', 'REVOKED'}

_JOBID = re.compile(r'[A-Za-z0-9][A-Za-z0-9._\[\]@-]*')


def _checkJobId(jobid):
    """Return *jobid* as a string; raise ValueError unless it looks like a job ID (it becomes an argument)."""
    jobid = str(jobid)
    if not _JOBID.fullmatch(jobid):
        raise ValueError(f'Invalid job ID {jobid!r}')
    return jobid


def _args(command):
    """Return the arguments *command* stands for: a list as it is, a string split like a shell does (not interpreted)."""
    return list(command) if isinstance(command, (list, tuple)) else shlex.split(command)


def run(argv, *, ssh_login=None, directory=None, timeout=COMMAND_TIMEOUT):
    """
    Run *argv* locally, or on *ssh_login*'s machine; no shell interprets it locally.

    :param list argv: the command and its arguments
    :param str ssh_login: ``user@host`` to run it there by ``ssh`` (key authentication), None to run it here
    :param str directory: directory to run it in
    :param float timeout: seconds it may take
    :return: the finished process (``stdout``, ``stderr`` as text, ``returncode``)
    :rtype: subprocess.CompletedProcess
    :raises ValueError: an invalid *ssh_login*
    :raises subprocess.TimeoutExpired: it took longer than *timeout*
    """
    argv = [str(a) for a in argv]
    if ssh_login is None:
        return subprocess.run(argv, cwd=directory, capture_output=True, text=True, timeout=timeout)
    if not ssh_login or ssh_login.startswith('-') or any(c.isspace() for c in ssh_login):
        raise ValueError(f'Invalid ssh login {ssh_login!r}')
    remote = shlex.join(argv) if directory is None else f'cd {shlex.quote(str(directory))} && {shlex.join(argv)}'
    return subprocess.run(['ssh', '--', ssh_login, remote], capture_output=True, text=True, timeout=timeout)


@deprecated.deprecated(reason='Use HPCTool, or hpc_tool.run with a list of arguments')
def ssh_command(ssh_login, command):
    """Run the shell command *command* on *ssh_login*'s machine (by its shell); return its standard output."""
    return subprocess.run(['ssh', '--', ssh_login, command], capture_output=True, text=True, timeout=COMMAND_TIMEOUT).stdout.strip()


@deprecated.deprecated(reason='Use HPCTool, or hpc_tool.run with a list of arguments')
def local_command(command):
    """Run the shell command *command* here; return its standard output."""
    return subprocess.run(command, shell=True, capture_output=True, text=True, timeout=COMMAND_TIMEOUT).stdout.strip()


# ==================================================


class SchedulingType(Enum):
    TORQUE = 1
    SLURM = 2


class HPCTool:
    def __init__(self, scheduling_type, ssh_login=None):
        """
        :param SchedulingType scheduling_type: TORQUE or SLURM
        :param string ssh_login: e.g. user@url.com If None, then local.
        """
        self.scheduling_type = scheduling_type
        self.ssh_login = ssh_login

    def _run(self, argv, directory=None):
        return run(argv, ssh_login=self.ssh_login, directory=directory)

    def _isSlurm(self):
        if self.scheduling_type == SchedulingType.SLURM:
            return True
        if self.scheduling_type == SchedulingType.TORQUE:
            return False
        raise ValueError(f'Unknown scheduling type {self.scheduling_type!r}')

    def submit_job(self, command, directory=None):
        """
        Submit a job.

        :param command: the arguments of ``qsub``/``sbatch``: a list, or a string split like a shell does (but not
                        interpreted: ``;``, ``$(...)`` are plain characters)
        :param str directory: directory to submit it from
        :return: the job ID
        :rtype: str
        :raises HPCJobError: the submission failed (non-zero exit status, or no job ID in the output)
        """
        slurm = self._isSlurm()
        res = self._run(['sbatch' if slurm else 'qsub', *_args(command)], directory=directory)
        out = res.stdout.strip()
        if res.returncode != 0:
            raise HPCJobError(f'Submitting the job failed (exit status {res.returncode}): {res.stderr.strip() or out}')
        if slurm:
            m = re.search(r'Submitted batch job (\S+)', out)
            jobid = m.group(1) if m else ''
        else:
            jobid = out.splitlines()[-1].strip() if out else ''
        if not jobid:
            raise HPCJobError(f'No job ID in the output of the submission: {out!r}')
        return jobid

    def get_job_status(self, jobid):
        """
        Return the status of a job: a state of the batch system (Torque: a name of :data:`TORQUE_STATES`, Slurm: its
        ``JobState``), :data:`NOT_FOUND` if the batch system does not know the job (any more), :data:`UNKNOWN` if the
        status could not be read.

        :param jobid: the job ID
        :rtype: str
        """
        jobid = _checkJobId(jobid)
        slurm = self._isSlurm()
        try:
            res = self._run(['scontrol', 'show', 'job', jobid] if slurm else ['qstat', jobid])
        except subprocess.TimeoutExpired:
            return UNKNOWN
        out = res.stdout + res.stderr
        if slurm:
            if res.returncode == 0 and (m := re.search(r'\bJobState=(\S+)', res.stdout)):
                return m.group(1)
            return NOT_FOUND if 'Invalid job id' in out else UNKNOWN
        if res.returncode == 0:
            return self._parseQstat(res.stdout, jobid)
        return NOT_FOUND if re.search(r'Unknown Job Id|Job has finished', out, re.IGNORECASE) else UNKNOWN

    @staticmethod
    def _parseQstat(out, jobid):
        """
        Return the state in the output of ``qstat <jobid>``, which has the form::

            Job id              Name             Username        Time Use S Queue
            ------------------- ---------------- --------------- -------- - ---------------
            182.server          TestTask         user            00:00:00 Q debug
        """
        lines = out.splitlines()
        for i, line in enumerate(lines):
            if line.startswith('---'):
                for row in lines[i + 1:]:
                    words = row.split()
                    if len(words) >= 2 and words[0].split('.')[0] == jobid.split('.')[0]:
                        return TORQUE_STATES.get(words[-2], words[-2])
        return UNKNOWN

    def _ended(self, status):
        """Return True if *status* is that of an ended job; raise HPCJobError if it did not complete."""
        done, failed = (SLURM_DONE, SLURM_FAILED) if self._isSlurm() else (TORQUE_DONE, TORQUE_FAILED)
        if status in failed:
            raise HPCJobError(f'The job ended with status {status}')
        if status == NOT_FOUND:
            log.warning('The job is not known to the batch system (any more): taken as done, its outcome is not known.')
        return status in done

    def check_if_job_is_done(self, jobid):
        """
        Tell whether the job has ended (see :meth:`get_job_status`).

        :return: True if it has completed (or is not known any more), False if it is still active or its status
                 could not be read
        :raises HPCJobError: it ended without completing (cancelled, timed out, failed ...)
        """
        status = self.get_job_status(jobid)
        log.info(f'Job {jobid} status is {status}')
        return self._ended(status)

    def wait_until_job_is_done(self, jobid, checking_frequency=10., timeout=None, unknownTimeout=600.):
        """
        Wait until the job ends.

        :param jobid: the job ID
        :param float checking_frequency: seconds between two status queries
        :param float timeout: seconds to wait at most (None: no limit)
        :param float unknownTimeout: seconds the status may stay unreadable; meanwhile the interval between queries
                                     doubles, up to :data:`MAX_BACKOFF`
        :return: the last status
        :rtype: str
        :raises HPCJobError: the job ended without completing, or its status could not be read for *unknownTimeout*
        :raises TimeoutError: it did not end within *timeout*
        """
        t0 = lastKnown = timemod.monotonic()
        delay = checking_frequency
        while True:
            status = self.get_job_status(jobid)
            log.info(f'Job {jobid} status is {status}')
            now = timemod.monotonic()
            if status == UNKNOWN:
                if now - lastKnown > unknownTimeout:
                    raise HPCJobError(f'The status of job {jobid} could not be read for {now - lastKnown:.0f} s')
                delay = min(max(delay, checking_frequency) * 2, MAX_BACKOFF)
            else:
                if self._ended(status):
                    return status
                lastKnown, delay = now, checking_frequency
            if timeout is not None and now - t0 > timeout:
                raise TimeoutError(f'Job {jobid} did not end within {timeout} s (status {status})')
            timemod.sleep(delay)
