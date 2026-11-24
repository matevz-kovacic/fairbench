"""Retaining native records must leave candidate identities, scores and ranks unchanged."""
import copy
import importlib.util
import json
import tempfile
from pathlib import Path
import unittest
from measurements import ranking


@unittest.skipUnless(importlib.util.find_spec("exomiser"), "Exomiser image")
class NativeAuditTests(unittest.TestCase):
    def test_exomiser_record_is_observed_after_native_scoring(self):
        from exomiser.measurement import native
        row=dict(geneIdentifier=dict(entrezId='1'),variantEvaluations=[dict(whiteListed=True)])
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'result.jsonl';p.write_text(json.dumps(row)+'\n');before=p.read_bytes()
            candidates,_=native.read(p,'Analysed sample PATIENT with 1 genes containing 1 filtered variants\n')
            self.assertEqual(candidates[0]['audit_native_records'],[row])
            clean=[{k:v for k,v in c.items() if k!='audit_native_records'} for c in candidates]
            truth=dict(entrez_id='1')
            self.assertEqual(ranking.evaluate(candidates,truth),ranking.evaluate(clean,truth))
            self.assertEqual(before,p.read_bytes())


@unittest.skipUnless(importlib.util.find_spec("lirical"), "LIRICAL image")
class LiricalAuditTests(unittest.TestCase):
    def test_multiple_diseases_preserve_maximum_gene_score(self):
        from lirical.measurement import output
        rows=[dict(diseaseId='D'+str(i),posttestProbability=p,genotypeLR=dict(geneId=dict(id='NCBIGene:1')))
              for i,p in enumerate([0.2,0.4])]
        original=copy.deepcopy(rows);candidates=output.aggregate(rows)
        self.assertEqual(candidates[0]['score'],0.4)
        self.assertEqual(candidates[0]['audit_native_records'],rows)
        clean=[{k:v for k,v in c.items() if k!='audit_native_records'} for c in candidates]
        self.assertEqual(ranking.evaluate(candidates,dict(entrez_id='1')),ranking.evaluate(clean,dict(entrez_id='1')))
        self.assertEqual(rows,original)


if __name__=='__main__':unittest.main()
