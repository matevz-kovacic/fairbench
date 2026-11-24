FROM python:3.12.12-slim-bookworm@sha256:593bd06efe90efa80dc4eee3948be7c0fde4134606dd40d8dd8dbcade98e669c

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONHASHSEED=0 OPENBLAS_NUM_THREADS=2 OMP_NUM_THREADS=2
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY original_benchmarks/phen2disease/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt
COPY common /app/common
COPY configs /app/configs
COPY container_storage /app/container_storage
COPY patients /app/patients
COPY original_benchmarks/phen2disease /app/original_benchmarks/phen2disease
COPY original_benchmarks/reports.py original_benchmarks/metrics.py original_benchmarks/checkpoints.py original_benchmarks/temporal.py original_benchmarks/fidelity.py original_benchmarks/test_checkpoints.py /app/original_benchmarks/
COPY original_benchmarks/compose.yaml /app/original_benchmarks/compose.yaml
ENV FAIRBENCH_STORAGE_SCOPE=original
ENTRYPOINT ["python", "-B", "-m", "container_storage", "phen2disease"]
