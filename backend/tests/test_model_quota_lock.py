"""An in-flight review can reference its project while another reserves quota."""

import pytest
import sqlalchemy as sa
from helpers import setup_project

from backend.db import projects, transaction
from backend.quota import check_project_quota
from shared.base import utcnow


def test_review_reference_can_coexist_with_quota_but_reservations_serialize(client_factory):
    ids = setup_project(client_factory("alice"), client_factory("bob"), approve=False)
    pid = ids["project"]
    with transaction() as first:
        assert check_project_quota(first, pid, utcnow()) is None
        with transaction() as writer:
            # Same lock PostgreSQL acquires when an assessment references its project.
            row = sa.select(projects.c.id).where(projects.c.id == pid)
            assert writer.scalar(row.with_for_update(read=True, key_share=True, nowait=True)) == pid
        with pytest.raises(sa.exc.OperationalError) as exc, transaction() as second:
            second.execute(sa.text("SET LOCAL lock_timeout = '300ms'"))
            check_project_quota(second, pid, utcnow())
        assert exc.value.orig.sqlstate == "55P03"
