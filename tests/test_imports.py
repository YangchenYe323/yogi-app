from yogi_worker.pipeline import process_job
from yogi_worker.repository import sweep_jobs


def test_worker_entrypoints_import() -> None:
    assert callable(process_job)
    assert callable(sweep_jobs)
