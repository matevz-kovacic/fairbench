FROM python:3.12.12-slim-bookworm@sha256:593bd06efe90efa80dc4eee3948be7c0fde4134606dd40d8dd8dbcade98e669c
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY release_tools /opt/release
WORKDIR /repository
ENTRYPOINT ["python", "-B", "/opt/release/control.py"]
CMD ["plan"]
