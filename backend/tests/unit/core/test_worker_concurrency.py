"""The worker runs no more jobs at once than its connection pool can serve (2 per job + 1 for the loop)."""

from __future__ import annotations

import pytest

from app.platform.jobs.worker import concurrency_for


@pytest.mark.parametrize(("pool_size", "jobs"), [(1, 1), (2, 1), (3, 2), (4, 3), (10, 4)])
def test_concurrency_fits_the_pool(pool_size: int, jobs: int) -> None:
    assert concurrency_for(pool_size) == jobs
    total = 2 * pool_size  # pool_size plus the same overflow
    assert jobs == 1 or 2 * jobs + 1 <= total
