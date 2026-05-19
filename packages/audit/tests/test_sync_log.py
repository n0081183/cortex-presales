from pathlib import Path

from cortex_audit.sync_log import SyncLog
from cortex_ir.sync import SyncLogEntry, SyncRun
from cortex_ir.types import new_sync_run_id, utcnow


def test_run_lifecycle(state_db: Path, state_schema: Path):
    log = SyncLog.open(state_db, state_schema)
    run = SyncRun(
        sync_run_id=new_sync_run_id(),
        state="running", products=["xsiam"],
        started_at=utcnow(),
    )
    log.start_run(run)
    log.append_entry(SyncLogEntry(
        sync_run_id=run.sync_run_id, publication_id="pub-1",
        state="fetched", bytes=12345, duration_ms=80, logged_at=utcnow(),
    ))
    log.finish_run(run.sync_run_id, "success", fetched=1, skipped=0, failed=0)
    back = log.get_run(run.sync_run_id)
    assert back is not None
    assert back.state == "success"
    assert back.documents_fetched == 1
