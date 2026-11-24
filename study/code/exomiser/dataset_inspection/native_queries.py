"""Exercise native SQL paths that a small patient fixture might never reach."""

from pathlib import Path

from ..adapters import java


def inspect(artifact, engine, workspace):
    base = Path(artifact["files"][0]["path"]).as_posix().removesuffix(".mv.db")
    url = "jdbc:h2:file:" + base + ";SCHEMA=exomiser;MODE=PostgreSQL;IFEXISTS=TRUE;ACCESS_MODE_DATA=r;TRACE_LEVEL_FILE=0"
    result = java.run(engine, "pinned", "NativeGenomeQueries", [url, artifact["component"]],
                      workspace, artifact["id"] + "-native-queries")
    if Path(result["log"]).read_text(encoding="utf-8").splitlines().count("QUERIES_COMPLETE\t2") != 1:
        raise ValueError("Native structural-variant queries did not complete")
    return {"name": "structural_variant_queries", "queries": 2,
            "coverage": "Native frequency and pathogenicity SQL execution with a synthetic deletion probe", **result}
