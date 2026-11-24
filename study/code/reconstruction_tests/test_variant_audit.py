"""Multiple alleles, exact input identity, incomplete lookups and payload integrity."""
import base64
import csv
import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from measurements import variant_audit as audit


class VariantAuditTests(unittest.TestCase):
    def test_every_normalized_allele_and_input_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);vcf=root/'patient.vcf';vcf.write_text('input')
            receipt=root/'manifest.json';sha=hashlib.sha256(vcf.read_bytes()).hexdigest()
            receipt.write_text(json.dumps(dict(vcf_sha256=sha,causal_variants=[
                dict(chrom='1',pos=11,ref='A',alt='G'),dict(chrom='X',pos=22,ref='C',alt='T')])))
            patient=SimpleNamespace(manifest=receipt,vcf=vcf,sha256=sha,assembly='hg38')
            self.assertEqual(audit.queries({'p':patient}),[('p','1','11','A','G'),('p','23','22','C','T')])
            vcf.write_text('different')
            with self.assertRaisesRegex(ValueError,'differs'):audit.queries({'p':patient})

    def test_missing_record_is_distinct_from_missing_query(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'records.tsv';key=('p','1','11','A','G')
            header=['patient_id','chr','pos','ref','alt','store','found','payload_sha256','payload_base64','text_base64']
            raw=b'protobuf';sha=hashlib.sha256(raw).hexdigest()
            values=[list(key)+['alleles','true',sha,base64.b64encode(raw).decode(),base64.b64encode(b'classification').decode()],
                    list(key)+['clinvar','false','','','']]
            def write(rows):
                with p.open('w',newline='') as f:
                    w=csv.writer(f,delimiter='\t');w.writerow(header);w.writerows(rows)
            write(values);got=audit.parse(p,{key})['p']
            self.assertTrue(got[0]['present']);self.assertFalse(got[1]['present'])
            write(values[:1])
            with self.assertRaisesRegex(ValueError,'Incomplete'):audit.parse(p,{key})
            values[0][7]='0'*64;write(values)
            with self.assertRaisesRegex(ValueError,'hash mismatch'):audit.parse(p,{key})


if __name__=='__main__':unittest.main()
