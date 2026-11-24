"""Integration fixtures must be generated inputs, not bundled patient data."""
from pathlib import Path
import tempfile
import unittest

from exomiser.adapters.native_tests import _sample,_hash


class FreshIntegrationTests(unittest.TestCase):
    def test_no_saved_fixture_fallback_and_hash_binding(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);vcf=root/'fresh.vcf';vcf.write_text('software test only\n')
            with self.assertRaisesRegex(ValueError,'required'):_sample('hg38',root)
            selected=dict(sample=dict(genomeAssembly='hg38',vcf=str(vcf),proband='PATIENT',hpoIds=[]),vcf_sha256=_hash(vcf))
            self.assertEqual(_sample('hg38',root,selected),selected['sample'])
            vcf.write_text('changed\n')
            with self.assertRaisesRegex(ValueError,'required'):_sample('hg38',root,selected)


if __name__=='__main__':unittest.main()
