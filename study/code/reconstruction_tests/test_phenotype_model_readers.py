"""Bind each Exomiser generation to the phenotype-model reader compiled for it.

Exomiser 14 and 15 expose the same model properties under different accessor
names. The readers must hash identical record layouts, so their sources may
differ only in that spelling. Set FAIRBENCH_TEST_CLASSPATH to a pinned engine
library directory plus /* and FAIRBENCH_TEST_ENGINE_VERSION to that engine's
version to compile the selected reader against the real consumer.
"""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from exomiser.adapters import java
from exomiser.dataset_inspection import phenotype_models


GETTERS = {
    "getId": "id", "getOrganism": "organism", "getEntrezGeneId": "entrezGeneId",
    "getHumanGeneSymbol": "humanGeneSymbol", "getDisease": "disease", "getDiseaseId": "diseaseId",
    "getDiseaseName": "diseaseName", "getDiseaseType": "diseaseType",
    "getInheritanceMode": "inheritanceMode", "getModelGeneId": "modelGeneId",
    "getModelGeneSymbol": "modelGeneSymbol", "getPhenotypeIds": "phenotypeIds",
}
MODELS = ("MODELS\tHUMAN\t2\t5\t" + "a" * 64 + "\nMODELS\tMOUSE\t1\t3\t" + "b" * 64
          + "\nMODELS\tFISH\t0\t0\t" + "c" * 64 + "\nMODELS_COMPLETE\t3\n")


def engine(version):
    return {"selection": {"version": version}}


def body(worker):
    source = (java.SOURCE / (worker + ".java")).read_text(encoding="utf-8")

    return source[source.index("*/") + 2:]


class ReaderSelectionTests(unittest.TestCase):
    def test_each_supported_generation_selects_its_own_reader(self):
        for version, worker in (("14.0.2", "PhenotypeModelsExomiser14"), ("14.1.0", "PhenotypeModelsExomiser14"),
                                ("15.0.0", "PhenotypeModels"), ("15.1.0", "PhenotypeModels")):
            with self.subTest(version=version):
                self.assertEqual(phenotype_models._worker(engine(version)), worker)

    def test_generation_without_a_reader_is_rejected(self):
        for version in ("13.3.0", "16.0.0", "1.4"):
            with self.subTest(version=version):
                with self.assertRaises(ValueError) as failure:
                    phenotype_models._worker(engine(version))

                self.assertEqual(failure.exception.args[0]["code"], "native_phenotype_reader_unavailable")
                self.assertEqual(failure.exception.args[0]["context"], {"engine_version": version})

    def test_every_selectable_reader_has_a_source(self):
        for worker in phenotype_models.READERS.values():
            with self.subTest(worker=worker):
                self.assertTrue((java.SOURCE / (worker + ".java")).is_file())

    def test_readers_differ_only_in_accessor_spelling(self):
        getters = body("PhenotypeModelsExomiser14").replace("PhenotypeModelsExomiser14", "PhenotypeModels")
        pattern = r"\.(" + "|".join(sorted(GETTERS, key=len, reverse=True)) + r")\(\)"
        accessors = re.sub(pattern, lambda found: "." + GETTERS[found.group(1)] + "()", getters)
        self.assertNotEqual(getters, accessors)
        self.assertEqual(accessors, body("PhenotypeModels"))


class ReaderDispatchTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.calls = []

    def run_worker(self, engine, reader, worker, arguments, workspace, label):
        self.calls.append((reader, worker))
        log = self.root / (label + ".log")
        log.write_text(MODELS, encoding="utf-8")

        return {"log": str(log)}

    def artifact(self, operation):
        held = {"files": [{"path": str(self.root / "1711_phenotype.mv.db")}]}

        return {"id": "phenotype", "operation": operation, **held,
                "source": {"files": [{"path": str(self.root / "1711_phenotype.h2.db")}]}}

    def test_unchanged_database_is_read_with_the_generation_reader(self):
        for version, worker in (("14.0.2", "PhenotypeModelsExomiser14"), ("15.1.0", "PhenotypeModels")):
            with self.subTest(version=version):
                self.calls.clear()

                with patch.object(java, "run", side_effect=self.run_worker):
                    report = phenotype_models.compare(self.artifact("as_shipped"), engine(version), {})

                self.assertEqual(self.calls, [("pinned", worker)])
                self.assertEqual(report["models"]["HUMAN"], {"models": 2, "phenotype_terms": 5, "sha256": "a" * 64})

    def test_upgraded_database_reads_source_and_target_with_one_reader(self):
        with patch.object(java, "run", side_effect=self.run_worker):
            phenotype_models.compare(self.artifact("h2_pagestore_upgrade"), engine("14.0.2"), {})

        self.assertEqual(self.calls, [("pinned", "PhenotypeModelsExomiser14"),
                                      ("pinned_h2_legacy", "PhenotypeModelsExomiser14")])

    def test_unsupported_generation_starts_no_native_process(self):
        with patch.object(java, "run", side_effect=self.run_worker):
            with self.assertRaises(ValueError):
                phenotype_models.compare(self.artifact("as_shipped"), engine("13.3.0"), {})

        self.assertEqual(self.calls, [])


@unittest.skipUnless(os.environ.get("FAIRBENCH_TEST_CLASSPATH") and os.environ.get("FAIRBENCH_TEST_ENGINE_VERSION"),
                     "Requires pinned native runtime libraries and their engine version")
class NativeReaderCompilationTests(unittest.TestCase):
    def compile(self, worker):
        with tempfile.TemporaryDirectory() as classes:
            return subprocess.run(["javac", "-nowarn", "-cp", os.environ["FAIRBENCH_TEST_CLASSPATH"], "-d", classes,
                                   str(java.SOURCE / (worker + ".java"))], capture_output=True, text=True)

    def test_selected_reader_compiles_against_the_pinned_consumer(self):
        selected = phenotype_models._worker(engine(os.environ["FAIRBENCH_TEST_ENGINE_VERSION"]))
        result = self.compile(selected)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_other_generation_reader_does_not_compile_against_it(self):
        selected = phenotype_models._worker(engine(os.environ["FAIRBENCH_TEST_ENGINE_VERSION"]))

        for worker in set(phenotype_models.READERS.values()) - {selected}:
            with self.subTest(worker=worker):
                self.assertNotEqual(self.compile(worker).returncode, 0)


if __name__ == "__main__":
    unittest.main()
