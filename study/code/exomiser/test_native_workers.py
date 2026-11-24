"""
Unit: exomiser.test_native_workers
Layer: Tests
Purpose: Exercise actual Java conversion and deep inspection on small known inputs.
Contract: Explicit opt-in after runtime preparation; no cohort execution. Real
          historical libraries create the fixtures. Include a corruption beyond
          the former 4,000-character comparison limit and exact legacy ClinVar.
"""

import os
import gzip
import struct
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from . import exomiser_engine
from .adapters import java, staging
from .dataset_processing import storage
from .dataset_normalization import relational, matrix, variants, transcripts, unchanged
from .dataset_inspection import native_queries, phenotype_models, semantic_checks


@unittest.skipUnless(os.environ.get("EXOMISER_NATIVE_TESTS") == "1", "Set EXOMISER_NATIVE_TESTS=1 after preparing the runtime")
class NativeWorkerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = exomiser_engine.initialize(date(2026, 10, 23), Path("data/exomiser").resolve())
        cls.directory = Path("data/exomiser/2026-10-23/native-worker-tests").resolve()

    def setUp(self):
        self.workspace = storage.prepare_workspace(self.directory, {"id": self._testMethodName})
        self.addCleanup(storage.cleanup, self.workspace)

    def artifact(self, path, role, family, **extra):
        return {"id": path.name, "role": role, "format": family, "component": "hg38", "release": "test",
                "files": [staging.file_record(path)], **extra}

    def database(self):
        base = self.workspace["work"] / "test_hg38_genome"
        script = self.workspace["work"] / "fixture.sql"
        long_text = "x" * 5000 + "END"
        script.write_text("CREATE SCHEMA EXOMISER; CREATE TABLE EXOMISER.TEST (ID INT, TEXT CLOB, TAG CHAR(2), SCORE DOUBLE); "
                          "INSERT INTO EXOMISER.TEST VALUES (1, '" + long_text + "', 'D', 0.125), (2,NULL,'R',-0.5), (3,'','X',NULL);", encoding="utf-8")
        relational._h2(self.engine, "h2_legacy", "RunScript", ["-url", "jdbc:h2:file:"+base.as_posix()+";MV_STORE=FALSE",
            "-user", "sa", "-password", "", "-script", script], self.workspace, "create-fixture")

        return self.artifact(Path(str(base)+".h2.db"), "relational", "h2-pagestore")

    def test_relational_upgrade_compares_complete_cells(self):
        artifact = self.database()
        converted = relational.upgrade(artifact, self.engine, self.workspace)[0]
        self.assertFalse((self.workspace["work"] / (artifact["id"] + ".sql")).exists())
        target = Path(converted["files"][0]["path"])
        self.assertFalse(list(target.parent.glob(target.name.removesuffix(".mv.db") + ".tmp.*")))
        report = semantic_checks.inspect(converted, self.engine, self.workspace)
        self.assertEqual(report["source"]["TEST"]["rows"], 3)

    def test_failed_native_relational_import_cleans_its_partial_database(self):
        artifact = self.database()
        run_h2 = relational._h2
        target_directory = self.workspace["work"] / "native/test_hg38"
        partial_files = []

        def import_invalid_sql(engine, reader, tool, arguments, workspace, label):
            try:
                result = run_h2(engine, reader, tool, arguments, workspace, label)

            except ValueError:
                partial_files.extend(target_directory.glob("*.tmp.*"))
                raise

            if tool == "Script":
                dump = Path(arguments[arguments.index("-script") + 1])

                with dump.open("a", encoding="utf-8") as stream:
                    stream.write("\nTHIS IS INVALID SQL;\n")

            return result

        with patch.object(relational, "_h2", side_effect=import_invalid_sql):
            with self.assertRaises(ValueError):
                relational.upgrade(artifact, self.engine, self.workspace)

        self.assertTrue(any(path.name.endswith(".mv.db") for path in partial_files))
        self.assertFalse((self.workspace["work"] / (artifact["id"] + ".sql")).exists())
        self.assertFalse(list(target_directory.glob("*.tmp.*")))
        self.assertTrue(Path(artifact["files"][0]["path"]).is_file())

    def test_relational_inspection_detects_difference_beyond_4000_characters(self):
        converted = relational.upgrade(self.database(), self.engine, self.workspace)[0]
        target = Path(converted["files"][0]["path"])
        script = self.workspace["work"] / "corrupt.sql"
        script.write_text("UPDATE EXOMISER.TEST SET TEXT = '" + "x" * 5000 + "CHANGED' WHERE ID=1;", encoding="utf-8")
        relational._h2(self.engine, "pinned", "RunScript", ["-url", "jdbc:h2:file:"+target.as_posix().removesuffix(".mv.db"),
            "-user", "sa", "-password", "", "-script", script], self.workspace, "alter-fixture")

        with self.assertRaises(ValueError):
            semantic_checks.inspect(converted, self.engine, self.workspace)

    def test_native_models_reject_swallowed_sql_errors(self):
        converted = relational.upgrade(self.database(), self.engine, self.workspace)[0]
        with self.assertRaises(ValueError):
            phenotype_models.compare(converted, self.engine, self.workspace)

    def test_native_structural_queries_detect_a_missing_field_even_with_empty_tables(self):
        base = self.workspace["work"] / "structural"
        script = self.workspace["work"] / "structural.sql"
        columns = 'CHROMOSOME INT, START INT, "end" INT, CHANGE_LENGTH INT, VARIANT_TYPE VARCHAR, DBVAR_ID VARCHAR, SOURCE VARCHAR'
        script.write_text('CREATE SCHEMA EXOMISER; CREATE TABLE EXOMISER.SV_FREQ (' + columns
                          + ', SOURCE_ID VARCHAR, ALLELE_COUNT INT, ALLELE_NUMBER INT); '
                          + 'CREATE TABLE EXOMISER.SV_PATH (' + columns
                          + ', RCV_ID VARCHAR, CLIN_SIG VARCHAR, CLIN_REV_STAT VARCHAR);', encoding="utf-8")
        url = "jdbc:h2:file:" + base.as_posix()
        relational._h2(self.engine, "pinned", "RunScript", ["-url", url, "-user", "sa", "-password", "", "-script", script],
                       self.workspace, "structural-fixture")
        artifact = self.artifact(Path(str(base) + ".mv.db"), "relational", "h2-mvstore-3")
        with self.assertRaises(ValueError):
            native_queries.inspect(artifact, self.engine, self.workspace)
        log = (self.workspace["reports"] / (artifact["id"] + "-native-queries.log")).read_text()
        self.assertIn('Column "VARIATION_ID" not found', log)
        script.write_text('ALTER TABLE EXOMISER.SV_PATH ADD VARIATION_ID VARCHAR;', encoding="utf-8")
        relational._h2(self.engine, "pinned", "RunScript", ["-url", url, "-user", "sa", "-password", "", "-script", script],
                       self.workspace, "structural-complete-fixture")
        self.assertEqual(native_queries.inspect(artifact, self.engine, self.workspace)["queries"], 2)

    def test_historical_identifier_stays_distinct_and_invented_identifier_is_rejected(self):
        artifact = self.database()
        source = Path(artifact["files"][0]["path"])
        script = self.workspace["work"] / "historical-structural.sql"
        script.write_text('CREATE TABLE EXOMISER.SV_PATH (CHROMOSOME INT, START INT, "end" INT, CHANGE_LENGTH INT, '
                          'VARIANT_TYPE VARCHAR, DBVAR_ID VARCHAR, SOURCE VARCHAR, RCV_ID VARCHAR, ALLELE_ID VARCHAR, '
                          'CLIN_SIG VARCHAR, CLIN_REV_STAT VARCHAR); '
                          "INSERT INTO EXOMISER.SV_PATH VALUES (1,1000000,1001000,-1000,'DEL','dbvar','CLINVAR',"
                          "'RCV123','456','PATHOGENIC','NO_ASSERTION_PROVIDED');", encoding="utf-8")
        relational._h2(self.engine, "h2_legacy", "RunScript", ["-url", "jdbc:h2:file:" + source.as_posix().removesuffix(".h2.db")
            + ";MV_STORE=FALSE", "-user", "sa", "-password", "", "-script", script], self.workspace, "historical-structural-fixture")
        artifact["files"] = [staging.file_record(source)]
        converted = relational.upgrade(artifact, self.engine, self.workspace)[0]
        report = semantic_checks.inspect(converted, self.engine, self.workspace)
        self.assertEqual(report["source"]["SV_PATH"]["rows"], 1)
        self.assertEqual(report["schema_defaults"], [
            {"kind": "empty_table", "table": "SV_FREQ"},
            {"kind": "empty_identifier", "table": "SV_PATH", "column": "VARIATION_ID"},
        ])
        self.assertEqual(native_queries.inspect(converted, self.engine, self.workspace)["queries"], 2)
        target = Path(converted["files"][0]["path"])
        script.write_text("UPDATE EXOMISER.SV_PATH SET VARIATION_ID = '456';", encoding="utf-8")
        relational._h2(self.engine, "pinned", "RunScript", ["-url", "jdbc:h2:file:" + target.as_posix().removesuffix(".mv.db"),
            "-user", "sa", "-password", "", "-script", script], self.workspace, "invent-variation-id")
        with self.assertRaises(ValueError):
            semantic_checks.inspect(converted, self.engine, self.workspace)
        log = (self.workspace["reports"] / (artifact["id"] + "-target-tables.log")).read_text()
        self.assertIn("Invented identifier in SV_PATH.VARIATION_ID", log)

    def test_rows_cannot_be_invented_in_a_historically_absent_table(self):
        converted = relational.upgrade(self.database(), self.engine, self.workspace)[0]
        semantic_checks.inspect(converted, self.engine, self.workspace)
        target = Path(converted["files"][0]["path"])
        script = self.workspace["work"] / "invent-row.sql"
        script.write_text("INSERT INTO EXOMISER.SV_FREQ (CHROMOSOME) VALUES (1);", encoding="utf-8")
        relational._h2(self.engine, "pinned", "RunScript", ["-url", "jdbc:h2:file:" + target.as_posix().removesuffix(".mv.db"),
            "-user", "sa", "-password", "", "-script", script], self.workspace, "invent-structural-row")
        with self.assertRaisesRegex(ValueError, "added table does not represent absent historical data"):
            semantic_checks.inspect(converted, self.engine, self.workspace)

    def test_matrix_preserves_every_float_bit_and_gene_index(self):
        path = self.workspace["work"] / "rw_string_test.mv"
        java.run(self.engine, "legacy", "LegacyFixture", [path, "matrix"], self.workspace, "matrix-fixture")
        artifact = self.artifact(path, "network", "h2-mvstore-1")
        converted = matrix.upgrade(artifact, self.engine, self.workspace)[0]
        self.assertFalse((self.workspace["work"] / (artifact["id"] + ".bin")).exists())
        self.assertFalse(Path(converted["files"][0]["path"] + ".tmp").exists())
        result = semantic_checks.inspect(converted, self.engine, self.workspace)
        self.assertEqual((result["columns"], result["floats"], result["index"]), (2, 4, 2))

    def test_variant_migration_and_clinvar_projection_have_independent_full_checks(self):
        path = self.workspace["work"] / "test_hg38_variants.mv.db"
        java.run(self.engine, "legacy", "LegacyFixture", [path, "variants"], self.workspace, "variant-fixture")
        artifact = self.artifact(path, "variants", "exomiser-legacy")
        converted = variants.migrate(artifact, self.engine, self.workspace)
        report = semantic_checks.inspect(converted[0], self.engine, self.workspace)
        clinvar = semantic_checks.inspect(converted[1], self.engine, self.workspace)
        self.assertEqual(report["records"], 3)
        self.assertEqual(clinvar["entries"], 1)
        self.assertIn("MCAP", report["retained_legacy_keys"])
        self.assertEqual(report["retained_properties"]["properties"]["MCAP"]["records"], 1)
        self.assert_vendor_differences(report)
        java.run(self.engine, "pinned", "AlleleCorruptionFixture", [converted[0]["files"][0]["path"]],
                 self.workspace, "corrupt-retained-property")
        with self.assertRaisesRegex(ValueError, "retained_properties_changed"):
            semantic_checks.inspect(converted[0], self.engine, self.workspace)

    def assert_vendor_differences(self, report):
        self.assertTrue(any(row["kind"] == "declared_vendor_translation" for row in report["declared_differences"]))

    def test_long_variant_keys_preserve_complete_native_semantics(self):
        for size in (65534, 65535, 65536, 131073):
            with self.subTest(key_bytes=size):
                path = self.workspace["work"] / (f"long{size}_hg38_variants.mv.db")
                java.run(self.engine, "legacy", "LegacyFixture", [path, "variants_long_keys", size],
                         self.workspace, f"long-{size}-fixture")
                artifact = self.artifact(path, "variants", "exomiser-legacy")
                converted = variants.migrate(artifact, self.engine, self.workspace)
                report = semantic_checks.inspect(converted[0], self.engine, self.workspace)
                clinvar = semantic_checks.inspect(converted[1], self.engine, self.workspace)
                self.assertEqual(report["records"], 3)
                self.assertEqual(clinvar["entries"], 1)
                self.assertEqual(report["retained_properties"]["properties"]["MCAP"]["records"], 1)
                self.assertFalse(list(Path(converted[0]["files"][0]["path"]).parent.glob("*.partial")))

    def test_invalid_variant_streams_fail_without_publishing_or_leaving_partials(self):
        header = struct.pack(">iq", 0x414C4C32, 0)
        end = struct.pack(">iq", -1, 0)
        cases = {
            "old_stream": (struct.pack(">q", 0) + struct.pack(">Hq", 0xFFFF, 0), "Unsupported allele stream version"),
            "negative_count": (struct.pack(">iq", 0x414C4C32, -1), "Negative source record count"),
            "negative_key": (header + struct.pack(">i", -2), "negative key length"),
            "truncated_key": (header + struct.pack(">i", 10) + b"short", "incomplete and is rejected"),
            "truncated_value": (header + struct.pack(">ii", 0, 10) + b"short", "incomplete and is rejected"),
            "missing_terminator": (header, "TRUNCATED"),
            "count_mismatch": (struct.pack(">iq", 0x414C4C32, 1) + end, "INCOMPLETE"),
            "trailing_data": (header + end + b"extra", "Unexpected data after"),
        }
        command = java.command

        for name, (payload, expected) in cases.items():
            with self.subTest(stream=name):
                source = self.workspace["work"] / (name + "_hg38_variants.mv.db")
                source.write_bytes(b"source remains owned by acquisition")
                artifact = self.artifact(source, "variants", "exomiser-legacy")

                def damaged_export(engine, reader, worker, arguments, workspace):
                    if worker == "RawAlleleExport":
                        return [sys.executable, "-c", "import sys; sys.stdout.buffer.write(bytes.fromhex(sys.argv[1]))", payload.hex()]

                    return command(engine, reader, worker, arguments, workspace)

                with patch.object(java, "command", side_effect=damaged_export):
                    with self.assertRaisesRegex(ValueError, expected):
                        variants.migrate(artifact, self.engine, self.workspace)

                self.assertTrue(source.is_file())
                self.assertEqual(list((self.workspace["work"] / "native").rglob("*.partial")), [])
                self.assertEqual(list((self.workspace["work"] / "native").rglob("*.mv.db")), [])

    def test_empty_clinvar_projection_is_valid_only_when_source_has_no_clinvar(self):
        projections = []
        for mode in ("variants_no_clinvar", "variants"):
            path = self.workspace["work"] / (mode + "_hg38_variants.mv.db")
            java.run(self.engine, "legacy", "LegacyFixture", [path, mode], self.workspace, mode + "-fixture")
            converted = variants.migrate(self.artifact(path, "variants", "exomiser-legacy"), self.engine, self.workspace)
            projections.append(converted[1])
        empty, populated = projections
        self.assertEqual(semantic_checks.inspect(empty, self.engine, self.workspace)["entries"], 0)
        empty["projected_from"] = populated["projected_from"]
        with self.assertRaises(ValueError):
            semantic_checks.inspect(empty, self.engine, self.workspace)

    def test_transcript_rebuilds_from_each_historical_library(self):
        for version in ("0.23", "0.24"):
            with self.subTest(version=version):
                path = self.workspace["work"] / ("test-" + version + "_transcripts_ensembl.ser")
                java.run(self.engine, "jannovar_" + version, "TranscriptFixture", [path], self.workspace, "transcript-fixture-" + version)
                artifact = self.artifact(path, "transcripts", "jannovar-legacy", writing_version=version)
                converted = transcripts.rebuild(artifact, self.engine, self.workspace)[0]
                result = semantic_checks.inspect(converted, self.engine, self.workspace)
                self.assertEqual(result["transcripts"], 1)

    def test_modern_protobuf_transcripts_use_native_loader(self):
        path = self.workspace["work"] / "old_transcripts_ensembl.ser"
        java.run(self.engine, "jannovar_0.24", "TranscriptFixture", [path], self.workspace, "transcript-fixture")
        artifact = self.artifact(path, "transcripts", "jannovar-legacy", writing_version="0.24")
        converted = transcripts.rebuild(artifact, self.engine, self.workspace)[0]
        modern = self.workspace["work"] / "modern_transcripts_ensembl.ser"
        java.run(self.engine, "pinned", "TranscriptProtoFixture", [converted["files"][0]["path"], modern], self.workspace, "protobuf-fixture")
        artifact = self.artifact(modern, "transcripts", "jannovar-compatible", container="JTPB")
        held = unchanged.preserve(artifact, self.engine, self.workspace)[0]
        self.assertEqual(semantic_checks.inspect(held, self.engine, self.workspace)["transcripts"], 1)

    def test_gzip_matrix_checks_every_row_and_index(self):
        path = self.workspace["work"] / "rw_string_test.gz"
        index = self.workspace["work"] / "rw_string_test_id2index.gz"
        index.write_bytes(gzip.compress(b"42\t0\n43\t1\n"))
        path.write_bytes(gzip.compress(b"0\t-1.5\n-1.5\t0\n"))
        artifact = self.artifact(path, "network", "gzip-pair")
        artifact["files"].append(staging.file_record(index))
        held = unchanged.preserve(artifact, self.engine, self.workspace)[0]
        self.assertEqual(semantic_checks.inspect(held, self.engine, self.workspace)["floats"], 4)
        path.write_bytes(gzip.compress(b"0\t-1.5\n"))

        with self.assertRaises(ValueError):
            semantic_checks.inspect(held, self.engine, self.workspace)
