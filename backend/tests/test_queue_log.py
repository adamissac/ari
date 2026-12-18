import json
import logging
from unittest.mock import Mock

from backend.jobs import record_event
from backend.ops_logging import RedactingJsonFormatter


def test_queue_log_excludes_customer_data(caplog):
    row = dict(id="j", project_id="p", kind="scan", attempts=2, status="running")
    with caplog.at_level(logging.INFO, logger="backend.jobs"):
        record_event(Mock(), row, "failed", reason="private", details={"data": "private"})
    event = json.loads(RedactingJsonFormatter().format(caplog.records[-1]))
    assert event["event"] == "queue.transition_pending"
    assert event["job_id"] == "j" and event["from"] == "running"
    assert "private" not in json.dumps(event)
    assert event["attempt"] == 2 and event["to"] == "failed"
    assert "private" not in caplog.text
