from airflow import DAG
from datetime import datetime
from airflow.operators.bash import BashOperator
from airflow.sensors.external_task import ExternalTaskSensor
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent

with DAG(
    dag_id='dbt_run',
    schedule='0 10 * * *',
    start_date=datetime(2026, 5, 3),
    catchup=False,
    max_active_runs=1,  # overlapping runs collide on dbt's __dbt_backup renames and drop gold views
) as dag:
    # Wait for the purge too: silver is tables, so building before it would keep private rows until tomorrow
    wait_for_ingest = ExternalTaskSensor(
        task_id='wait_for_ingest',
        external_dag_id='daily_ingest_plaid',
        external_task_id='clean_sensitive_transactions',
        timeout=3600,
    )

    dbt_run = BashOperator(
        task_id='dbt_run',
        bash_command=f'dbt --log-path /tmp/dbt_logs seed --project-dir {REPO_ROOT}/dough_flow_db --profiles-dir {REPO_ROOT}/dough_flow_db --target-path /tmp/dbt_target && '
                     f'dbt --log-path /tmp/dbt_logs run --project-dir {REPO_ROOT}/dough_flow_db --profiles-dir {REPO_ROOT}/dough_flow_db --target-path /tmp/dbt_target',
    )

    # After the build, so a failing test still leaves today's data up. A failure fails the DAG run,
    # which the home lab monitor alerts on. The tests include checks that every investment
    # transaction is classified and that investment balances reconcile with what's recorded for them.
    dbt_test = BashOperator(
        task_id='dbt_test',
        bash_command=f'dbt --log-path /tmp/dbt_logs test --project-dir {REPO_ROOT}/dough_flow_db --profiles-dir {REPO_ROOT}/dough_flow_db --target-path /tmp/dbt_target',
    )

    # Yahoo closes for the S&P 500 comparisons; beside dbt rather than before it, since the prices reach
    # the dashboard through views and a Yahoo failure shouldn't hold up the build
    load_prices = BashOperator(
        task_id='load_prices',
        bash_command=f'python3 {REPO_ROOT}/scripts/backfill_prices.py',
    )

    wait_for_ingest >> [dbt_run, load_prices]
    dbt_run >> dbt_test
