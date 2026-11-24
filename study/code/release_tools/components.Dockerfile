# The Compose named build context resolves to the freshly built native image.
# No prebuilt author image or scientific data layer is required.
# Native Java and its pinned JARs stay in the original runtime. The tabular
# proof layer uses Python 3.12: the primary launcher's Python 3.15 has no wheels
# for these pinned analysis packages. Do not rebuild or replace native code.
FROM python:3.12.12-slim-bookworm@sha256:593bd06efe90efa80dc4eee3948be7c0fde4134606dd40d8dd8dbcade98e669c AS proof_python
RUN python -m pip install --no-cache-dir numpy==2.4.4 pandas==2.3.3 pyyaml==6.0.3 rich==14.1.0
FROM native_base
ARG SYSTEM
COPY --from=proof_python /usr/local /usr/local
ENV PATH=/usr/local/bin:${PATH} OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
COPY source_proof/source_audit /opt/audit/source_audit
COPY analysis/fresh_analysis.py /opt/analysis/fresh_analysis.py
COPY analysis/proof_stats.py /opt/analysis/proof_stats.py
COPY analysis/lirical_components.py analysis/exomiser_components.py analysis/exomiser-source-pins.json analysis/cohort_source/hpo_source_reader.py /opt/analysis/
COPY analysis/cohort_source/LiricalPhenotypeComponents.java analysis/cohort_source/NativeHumanProfiles.java analysis/cohort_source/ExomiserPhenotypeComponents.java /opt/analysis/
WORKDIR /app
ENTRYPOINT ["python3", "-B", "/opt/analysis/lirical_components.py"]
