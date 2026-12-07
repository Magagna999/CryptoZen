import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["ALLOWED_HOSTS"] = "testserver,localhost,127.0.0.1,::1"
os.environ["DATABASE_URL"] = f"sqlite:///{tempfile.mkdtemp()}/test.db"


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def clean_state():
    """Every test starts from an empty database and an idle agent, so no test can depend on another's leftovers."""
    from sqlalchemy import text

    from app.db import SessionLocal, init_db
    from app.services import agent, wallet_check

    init_db()
    with SessionLocal() as db:
        for t in ("positions", "transactions", "decisions", "alerts", "equity_snapshots", "settings", "agent_logs", "market_snapshots", "llm_calls", "ladder_scans", "news_cache"):
            db.execute(text(f"DELETE FROM {t}"))
        db.commit()
    agent.runner.running, agent.runner.current, agent.runner.idle_reason = False, None, None
    import time

    agent._last_sweep = time.time()  # no automatic startup sweep in tests (it would record snapshots/scans and hit the network); tests that need one set it to 0
    wallet_check._nonces.clear()
    from app.services import news as news_svc

    class _Offline:  # tests must never reach Google News / GDELT: real headlines would add control runs and change the results
        async def fetch(self, *a, **k):
            return [], ["offline in tests"]

    real_client, news_svc.client = news_svc.client, _Offline()
    yield
    news_svc.client = real_client
