FROM python:3.12.12-slim-bookworm@sha256:593bd06efe90efa80dc4eee3948be7c0fde4134606dd40d8dd8dbcade98e669c
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONHASHSEED=0 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
RUN python -m pip install --no-cache-dir numpy==2.4.4 pandas==2.3.3 python-dateutil==4.0.0 pytz==2026.6 tzdata==2026.6
COPY source_proof/source_audit /opt/audit/source_audit
COPY source_proof/tests /opt/audit/tests
COPY source_proof/capture_entry.py source_proof/capture_run.py /opt/audit/
COPY source_proof/proof_profiles.py source_proof/proof_verify.py /opt/audit/
COPY analysis/fresh_analysis.py /opt/analysis/fresh_analysis.py
COPY analysis/proof_stats.py /opt/analysis/proof_stats.py
COPY release_tools/proof-upstream.json /opt/release/proof-upstream.json
WORKDIR /opt/audit
ENTRYPOINT ["python", "-B", "-m", "source_audit"]
CMD ["--help"]
