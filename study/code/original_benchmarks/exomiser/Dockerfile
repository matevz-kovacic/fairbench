# Separate original benchmark; shares conversion code, never main-study patient data.
FROM ubuntu:24.04@sha256:68ee22004a9109b44973313b02ff7b1de250f1de0f5ecb628d73f579aaff33ac

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONHASHSEED=0 PATH=/opt/venv/bin:$PATH
RUN apt-get update && apt-get install -y --no-install-recommends \
        python3 python3-venv curl ca-certificates openjdk-21-jdk-headless \
    && rm -rf /var/lib/apt/lists/* \
    && python3 -m venv /opt/venv
WORKDIR /app
COPY original_benchmarks/exomiser/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt
COPY common /app/common
COPY configs /app/configs
COPY container_storage /app/container_storage
COPY patients /app/patients
COPY exomiser /app/exomiser
COPY original_benchmarks/exomiser /app/original_benchmarks/exomiser
COPY original_benchmarks/reports.py original_benchmarks/metrics.py /app/original_benchmarks/
COPY original_benchmarks/compose.yaml /app/original_benchmarks/compose.yaml
ENV FAIRBENCH_STORAGE_SCOPE=original
ENTRYPOINT ["python", "-B", "-m", "container_storage", "exomiser"]
