"""Airflow verification DAG using the production graph and a private fixture adapter."""

from water_pipeline import make_pipeline

verification_pipeline = make_pipeline(
    "water_reliability_verification",
    entry=("/fixture/gate.py",),
)
