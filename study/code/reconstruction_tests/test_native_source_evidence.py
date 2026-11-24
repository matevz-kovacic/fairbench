"""An evidence collector observes outputs and never changes ranking inputs."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

HERE=Path(__file__).resolve().parents[1]
BASE=HERE/'overlays' if (HERE/'overlays').is_dir() else HERE
spec=importlib.util.spec_from_file_location('source_evidence',BASE/'exomiser/measurement/source_evidence.py')
evidence=importlib.util.module_from_spec(spec);spec.loader.exec_module(evidence)


class NativeSourceEvidenceTests(unittest.TestCase):
    def test_declared_source_selection_complete_record_and_unchanged_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'native.jsonl'
            gene=dict(geneSymbol='NF1',combinedScore=0.25,variantEvaluations=[dict(whiteListed=True)])
            payload=(json.dumps(dict(geneSymbol='OTHER'))+'\n'+json.dumps(gene)+'\n').encode()
            path.write_bytes(payload)
            self.assertIsNone(evidence.collect('unselected',path))
            result=evidence.collect('PMID_29290338_patient',path)
            self.assertEqual(result['native_record'],gene)
            self.assertEqual(path.read_bytes(),payload)
            path.write_text(json.dumps(dict(geneSymbol='OTHER'))+'\n')
            self.assertFalse(evidence.collect('PMID_29290338_patient',path)['returned'])
            path.write_bytes((json.dumps(gene)+'\n').encode()*2)
            with self.assertRaisesRegex(ValueError,'Ambiguous'):evidence.collect('PMID_29290338_patient',path)


if __name__=='__main__':unittest.main()
