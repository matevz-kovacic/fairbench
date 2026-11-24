FROM python:3.12.12-slim-bookworm@sha256:593bd06efe90efa80dc4eee3948be7c0fde4134606dd40d8dd8dbcade98e669c
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONHASHSEED=0 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MPLCONFIGDIR=/tmp/matplotlib PYTHONPATH=/opt/analysis
COPY analysis/paper/requirements.txt /tmp/requirements.txt
RUN python -m pip install --no-cache-dir -r /tmp/requirements.txt
COPY analysis /opt/analysis
COPY original_benchmarks /opt/native_analysis/original_benchmarks
COPY release_tools /opt/release
WORKDIR /repository
ENTRYPOINT ["python", "-B", "/opt/release/control.py"]
CMD ["preflight", "analysis"]
