from builtins import object
import time


class Timer(object):
    """
    Context manager measuring the wall-clock time of its block (with :func:`time.perf_counter`), in seconds::

        with Timer() as t:
            work()
        print(t.interval)
    
    .. automethod:: __enter__
    .. automethod:: __exit__
    """
    def __enter__(self):
        """
        Remembers time at calling this function.
        """
        self.start = time.perf_counter()
        return self

    def __exit__(self, *args):
        """
        Remembers time at calling this function and calculates the difference to __enter__().
        """
        self.end = time.perf_counter()
        self.interval = self.end - self.start
