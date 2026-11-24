"""Distinguish redundant self aliases from conflicting dated HPO identities."""

import tempfile
import unittest
from pathlib import Path

from common.hpo import ontology


OBO = """format-version: 1.2
data-version: hp/releases/2023-06-17

[Term]
id: HP:0000001
name: root

[Term]
id: HP:5200026
name: Abnormal social imitation
alt_id: HP:5200026
alt_id: HP:5200032
is_a: HP:0000001

[Term]
id: HP:5200031
name: obsolete Deferred imitation of others
is_obsolete: true
replaced_by: HP:5200026

[Term]
id: HP:5200032
name: obsolete Reduced immediate imitation of others
is_obsolete: true
replaced_by: HP:5200026
"""


class OntologyTest(unittest.TestCase):
    def read(self, text):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "hp.obo"
            path.write_text(text, encoding="utf-8")

            return ontology.read(path)

    def test_active_self_alias_keeps_primary_identity_and_replacements(self):
        graph = self.read(OBO)
        self.assertEqual(graph.resolve("HP:5200026"), "HP:5200026")
        self.assertEqual(graph.resolve("HP:5200031"), "HP:5200026")
        self.assertEqual(graph.resolve("HP:5200032"), "HP:5200026")
        self.assertNotIn("HP:5200026", graph.aliases)
        self.assertEqual(graph.ambiguous, {})
        self.assertEqual(graph.self_aliases, ("HP:5200026",))

    def test_obsolete_self_alias_does_not_compete_with_replacement(self):
        graph = self.read(OBO.replace("name: obsolete Deferred imitation of others",
                                      "name: obsolete Deferred imitation of others\nalt_id: HP:5200031"))
        self.assertEqual(graph.resolve("HP:5200031"), "HP:5200026")

    def test_self_alias_does_not_hide_a_different_active_term_collision(self):
        conflicting = OBO + "\n[Term]\nid: HP:0000002\nalt_id: HP:5200026\nis_a: HP:0000001\n"

        with self.assertRaisesRegex(ValueError, "Ambiguous HPO alternate identifier"):
            self.read(conflicting)

    def test_replacement_cycle_is_still_rejected(self):
        cyclic = OBO.replace("replaced_by: HP:5200026", "replaced_by: HP:5200031")

        with self.assertRaisesRegex(ValueError, "Cyclic HPO alias"):
            self.read(cyclic)

    def test_parentless_term_retains_only_the_released_edges(self):
        graph = self.read(OBO + "\n[Term]\nid: HP:0009094\nname: Cleft lower alveolar ridge\n"
                               "\n[Term]\nid: HP:0000002\nis_a: HP:0009094\n")
        self.assertEqual(graph.resolve("HP:0009094"), "HP:0009094")
        self.assertEqual(graph.parents["HP:0009094"], ())
        self.assertEqual(graph.parents["HP:0000002"], ("HP:0009094",))

    def test_nonexistent_parent_is_still_rejected(self):
        with self.assertRaisesRegex(ValueError, "missing or inactive parent"):
            self.read(OBO.replace("is_a: HP:0000001", "is_a: HP:9999999"))

    def test_self_parent_is_removed_and_other_edges_are_preserved(self):
        graph = self.read(OBO.replace("is_a: HP:0000001", "is_a: HP:0000001\nis_a: HP:5200026"))
        self.assertEqual(graph.parents["HP:5200026"], ("HP:0000001",))
        self.assertEqual(graph.self_edges, ("HP:5200026",))

    def test_cycle_between_different_terms_is_still_rejected(self):
        cyclic = OBO.replace("is_a: HP:0000001", "is_a: HP:0000002")
        cyclic += "\n[Term]\nid: HP:0000002\nis_a: HP:5200026\n"

        with self.assertRaisesRegex(ValueError, "nodes are in a cycle"):
            self.read(cyclic)


if __name__ == "__main__":
    unittest.main()
