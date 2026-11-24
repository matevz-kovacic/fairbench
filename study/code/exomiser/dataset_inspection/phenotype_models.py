"""Compare the complete phenotype models loaded by the pinned Exomiser consumer.

Use its PostgreSQL compatibility mode on both H2 versions. Do not repair
inheritance codes, replace lists with scalar joins, or accept swallowed SQL errors.
Exomiser 15 exposes model properties as record accessors and Exomiser 14 as
JavaBean getters, so each generation has its own statically compiled reader.
An engine generation without a reader is rejected, never read with another's.
"""

from pathlib import Path
import re

from ..adapters import java


READERS = {"14": "PhenotypeModelsExomiser14", "15": "PhenotypeModels"}


def compare(artifact, engine, workspace):
    target = _read(artifact["files"][0]["path"], "pinned", artifact["id"] + "-models-target", engine, workspace)
    match artifact["operation"]:
        case "as_shipped":
            return {"models": target, "coverage": "all native human, mouse and fish models"}
        case "h2_pagestore_upgrade":
            source = _read(artifact["source"]["files"][0]["path"], "pinned_h2_legacy",
                           artifact["id"] + "-models-source", engine, workspace)
            if source != target:
                raise ValueError({"code": "native_phenotype_models_changed", "context": {"source": source, "target": target}})
            return {"models": target, "coverage": "all native models agree across both H2 readers"}
        case _:
            raise ValueError("Unsupported phenotype model comparison: " + artifact["operation"])


def _worker(engine):
    version = engine["selection"]["version"]
    worker = READERS.get(version.split(".", 1)[0])

    if worker is None:
        raise ValueError({"code": "native_phenotype_reader_unavailable", "context": {"engine_version": version}})

    return worker


def _read(path, reader, label, engine, workspace):
    base = Path(path).as_posix().removesuffix(".h2.db").removesuffix(".mv.db")
    url = "jdbc:h2:file:" + base + ";SCHEMA=exomiser;MODE=PostgreSQL;IFEXISTS=TRUE;ACCESS_MODE_DATA=r;TRACE_LEVEL_FILE=0"
    if reader == "pinned_h2_legacy":
        url += ";MV_STORE=FALSE"
    execution = java.run(engine, reader, _worker(engine), [url], workspace, label)
    text = Path(execution["log"]).read_text(encoding="utf-8")
    rows = re.findall(r"^MODELS\t(HUMAN|MOUSE|FISH)\t(\d+)\t(\d+)\t([0-9a-f]{64})$", text, re.MULTILINE)
    if len(rows) != 3 or {row[0] for row in rows} != {"HUMAN", "MOUSE", "FISH"} or text.splitlines().count("MODELS_COMPLETE\t3") != 1:
        raise ValueError("Native phenotype-model inspection did not complete all three channels")
    return {channel: {"models": int(count), "phenotype_terms": int(terms), "sha256": digest}
            for channel, count, terms, digest in rows}
