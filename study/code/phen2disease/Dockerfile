# Unit: phen2disease.Dockerfile
# Purpose: Run the independent Phen2Disease coordinator on Ubuntu and Python 3.15.1.
# Contract: Build with the repository root as the context. Pin Ubuntu by digest and verify
#          the official Python source checksum. Build tools stay in the builder
#          stage. Ubuntu packages are resolved at build time; preserve the built
#          image for exact reuse. Downloaded study data stays outside the image.
FROM ubuntu:24.04@sha256:68ee22004a9109b44973313b02ff7b1de250f1de0f5ecb628d73f579aaff33ac AS python-build

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential ca-certificates curl xz-utils \
        libssl-dev zlib1g-dev libbz2-dev libreadline-dev \
        libsqlite3-dev libffi-dev liblzma-dev libzstd-dev \
    && rm -rf /var/lib/apt/lists/*

# The checksum is published on python.org/downloads/release/python-3151/.
RUN curl --fail --show-error --location --retry 4 \
        --connect-timeout 30 --max-time 600 \
        --output /tmp/python.tar.xz \
        https://www.python.org/ftp/python/3.15.1/Python-3.15.1.tar.xz \
    && echo "673ae7232d84c894729882c8257d300ef2d26523911bfd3917ec8ce7f526f99b  /tmp/python.tar.xz" | sha256sum --check \
    && mkdir /tmp/python-source \
    && tar -xJf /tmp/python.tar.xz -C /tmp/python-source --strip-components=1

WORKDIR /tmp/python-source
RUN ./configure --prefix=/opt/python --with-ensurepip=install \
    && make -j2 \
    && make install \
    && /opt/python/bin/python3 -c "import sys; assert sys.version_info[:3] == (3, 15, 1)"

COPY phen2disease/requirements.txt /tmp/requirements.txt
# Configuration parsing uses PyYAML's Python implementation. Its optional Cython
# build dependency has no compatible release for this Python version.
RUN /opt/python/bin/python3 -m pip install --no-cache-dir \
        --disable-pip-version-check setuptools==80.9.0 wheel==0.45.1 \
    && PYYAML_FORCE_LIBYAML=0 /opt/python/bin/python3 -m pip install --no-cache-dir \
        --disable-pip-version-check --no-build-isolation -r /tmp/requirements.txt \
    && /opt/python/bin/python3 -c "import yaml; assert yaml.safe_load('check: true')['check'] is True"

FROM ubuntu:24.04@sha256:68ee22004a9109b44973313b02ff7b1de250f1de0f5ecb628d73f579aaff33ac

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        curl ca-certificates bcftools libssl3t64 zlib1g libbz2-1.0 \
        libreadline8t64 libsqlite3-0 libffi8 liblzma5 libzstd1 \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONHASHSEED=0 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app \
    PATH=/opt/python/bin:${PATH}

COPY --from=python-build /opt/python /opt/python
WORKDIR /app
COPY common/ ./common/
COPY container_storage/ ./container_storage/
COPY patients/ ./patients/
COPY measurements/ ./measurements/
COPY phen2disease/ ./phen2disease/
COPY configs/manifest.yaml ./configs/manifest.yaml
COPY scripts/run_phen2disease_study.py ./scripts/run_phen2disease_study.py
COPY run_phen2disease.py ./run_phen2disease.py

# Shared patients are read-only; system data and results use Linux volumes.
RUN mkdir -p /app/data /app/results && chown 1000:1000 /app/data /app/results

# Storage setup/export runs as root; the scientific child runs as UID/GID 1000.
USER 0:0
ENTRYPOINT ["python3", "-B", "-m", "container_storage", "phen2disease"]

COPY scripts/verify_signed_phenotypes.py ./scripts/verify_signed_phenotypes.py
LABEL org.fairbench.phenotype-policy="explicit-phenotype-signs-v1"
RUN python3 -B -m unittest patients.test_phenotypes
