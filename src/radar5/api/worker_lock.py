import logging
import os
from concurrent.futures import ThreadPoolExecutor

logger = logging.getLogger(__name__)


def worker_concurrency():
    try:
        count = int(os.getenv("RADAR_WORKER_CONCURRENCY", "2"))
        if 1 <= count <= 4:
            return count
    except ValueError:
        pass
    raise ValueError("RADAR_WORKER_CONCURRENCY must be an integer from 1 to 4")


def work_queue(store, stop, process, retry_delivery, concurrency):
    # One dispatcher owns the pending set; process() retains the DB claim.
    # Join running tasks before closing the Connector or releasing ProcessLock.
    with ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix="radar-job") as pool:
        active = {}
        while not stop.is_set():
            for job_id, future in list(active.items()):
                if future.done():
                    try:
                        future.result()
                    except Exception:
                        logger.exception("Worker failed for job %s", job_id)
                    del active[job_id]
            if retry_delivery is not None:
                for job_id in store.next_jobs("delivery"):
                    if job_id not in active and not stop.is_set():
                        retry_delivery(job_id)
            if len(active) < concurrency:
                for job_id in store.next_jobs("queued"):
                    if stop.is_set() or len(active) == concurrency:
                        break
                    if job_id not in active:
                        active[job_id] = pool.submit(process, job_id)
            stop.wait(1)


class ProcessLock:
    def __init__(self, path):
        self.path, self.file = path, None

    def acquire(self):
        self.file = open(self.path, "a+b")
        self.file.seek(0)
        self.file.write(b"0")
        self.file.flush()
        self.file.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.file.close()
            self.file = None
            raise RuntimeError("Only one service process may own this data directory") from None

    def release(self):
        if self.file:
            self.file.close()
            self.file = None
