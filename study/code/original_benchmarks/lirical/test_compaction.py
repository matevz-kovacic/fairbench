"""Compare compact records to complete scores from the pinned native executable."""

import json
import os
import subprocess
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

from common import files
from . import configuration
from .dataset_normalization.annotations import HEADER
from .engine import native
from .measurement.ranking import rank


@unittest.skipUnless(os.environ.get("FAIRBENCH_LIRICAL_TEST_JAR"), "Requires the pinned original LIRICAL jar")
class NativeCompactionTests(unittest.TestCase):
    def test_compact_and_full_native_scores_produce_identical_rank_evidence(self):
        jar = Path(os.environ["FAIRBENCH_LIRICAL_TEST_JAR"])
        expected = files.read_json(configuration.read_settings().catalogue)["engine"]["artifact"]["sha256"]
        self.assertEqual(files.digest(jar), expected)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            classes = root / "classes"
            classes.mkdir()
            source = Path(__file__).parent / "engine" / "OriginalLirical.java"
            subprocess.run(["javac", "-proc:none", "--release", "11", "-cp", str(jar), "-d", str(classes), str(source)],
                           check=True, capture_output=True, timeout=120)
            ontology = "format-version: 1.2\nontology: hp\n\n[Term]\nid: HP:0000001\nname: All\n"

            for identifier, parent in (("0000118", "0000001"), ("0000002", "0000118"), ("0000003", "0000118")):
                ontology += "\n[Term]\nid: HP:" + identifier + "\nname: Test " + identifier + "\nis_a: HP:" + parent + "\n"

            (root / "hp.obo").write_text(ontology, encoding="utf-8")
            annotations = ["\t".join(("OMIM:" + str(100000 + i), "Disease " + str(i), "", "HP:0000002" if i < 10 else "HP:0000003",
                                      "PMID:1", "TAS", "", "1/1", "", "", "P", "HPO")) for i in range(200)]
            (root / "phenotype.hpoa").write_text(HEADER + "\n" + "\n".join(annotations) + "\n", encoding="utf-8")
            queries = [{"patient_id": name, "terms": ["HP:0000002"], "negative_terms": [], "target": target}
                       for name, target in (("tied", "OMIM:100002"), ("other", "OMIM:100020"), ("absent", "OMIM:999999"))]
            queries.append({"patient_id": "empty", "terms": [], "negative_terms": [], "target": "OMIM:100002"})
            engine = {"jar": str(jar), "classes": str(classes)}
            snapshot = SimpleNamespace(directory=root)
            reporter = SimpleNamespace(update=lambda *args, **kwargs: None)

            with closing(native.evaluate(engine, snapshot, queries, reporter, "compact")) as outcomes:
                compact = list(outcomes)

            with closing(native.evaluate(engine, snapshot, queries, reporter, "full", inspect=True)) as outcomes:
                full = list(outcomes)

            for query, (small, audit), (complete, _) in zip(queries, compact, full):
                expected = rank(complete["scores"], query["target"])
                expected["native_rank"] = complete["native_ranks"].get(query["target"])
                self.assertEqual(small["disease"], expected)
                self.assertEqual(complete["disease"], expected)
                self.assertEqual(small["disease"]["candidate_count"], audit["disease_count"])
                self.assertEqual(small["observed"], complete["observed"])
                self.assertEqual(small["excluded"], complete["excluded"])
                self.assertNotIn("scores", small)
                self.assertNotIn("native_ranks", small)

            self.assertEqual(full[0][0]["scores"], full[1][0]["scores"])  # Truth is never an algorithm input.
            sizes = {"compact_bytes": sum(len(json.dumps(row).encode()) for row, _ in compact),
                     "full_bytes": sum(len(json.dumps(row).encode()) for row, _ in full), "patients": len(queries), "candidates": 200}
            self.assertLess(sizes["compact_bytes"], sizes["full_bytes"] / 10)
            self.assertEqual(list(root.glob("native-*")), [])
            print("Compaction validation: " + json.dumps(sizes, sort_keys=True))


if __name__ == "__main__":
    unittest.main()
