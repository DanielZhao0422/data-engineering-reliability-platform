ARG AIRFLOW_BASE=docker.io/apache/airflow:3.4.0-python3.12
FROM ${AIRFLOW_BASE}
COPY --chown=airflow:root requirements.txt /opt/gate-requirements.txt
RUN python -m pip check && python -m venv /opt/airflow/gate-venv \
    && /opt/airflow/gate-venv/bin/python -m pip --isolated install --no-cache-dir \
       --index-url https://pypi.org/simple --only-binary=:all: \
       --report /opt/airflow/gate-resolution.json -r /opt/gate-requirements.txt \
    && /opt/airflow/gate-venv/bin/python -m pip check \
    && mkdir -p /opt/airflow/gate/raw /opt/airflow/gate/evidence
COPY --chown=airflow:root . /opt/gate
