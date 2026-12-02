"""Connection arguments for direct Postgres versus a transaction-mode pooler (hosting runbook)."""

from app.core.db.engine import connect_args


def test_direct_connections_keep_psycopg_prepared_statements() -> None:
    args = connect_args()
    assert "prepare_threshold" not in args
    assert args["options"] == "-c timezone=UTC"


def test_transaction_pooler_disables_prepared_statements() -> None:
    args = connect_args(transaction_pooler=True)
    assert args["prepare_threshold"] is None
    assert args["application_name"] == "lamikraft-one"
