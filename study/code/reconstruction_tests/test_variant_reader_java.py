"""Exercise the read-only reader on real native serializers and synthetic stores.

Set FAIRBENCH_TEST_CLASSPATH to the pinned engine's original library directory
plus /*. The test creates all data itself and checks missing/compound alleles.
"""
import csv
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from common import files
from measurements import variant_audit

FIXTURE = '''
import org.h2.mvstore.MVStore;
import org.monarchinitiative.exomiser.core.genome.dao.serialisers.MvStoreUtil;
import org.monarchinitiative.exomiser.core.proto.AlleleProto;
public class AuditFixture {
 public static void main(String[] args) throws Exception {
  var key=AlleleProto.AlleleKey.newBuilder().setChr(1).setPosition(11).setRef("A").setAlt("G").build();
  try(var a=new MVStore.Builder().fileName(args[0]).open();var c=new MVStore.Builder().fileName(args[1]).open()) {
   MvStoreUtil.openAlleleMVMap(a).put(key,AlleleProto.AlleleProperties.newBuilder().build());
   MvStoreUtil.openClinVarMVMap(c).put(key,AlleleProto.ClinVar.newBuilder().build());
   a.commit(); c.commit();
  }
 }
}
'''


@unittest.skipUnless(os.environ.get('FAIRBENCH_TEST_CLASSPATH'),'Requires pinned native runtime libraries')
class NativeVariantReaderTests(unittest.TestCase):
    def test_real_native_stores_hashes_and_absent_allele(self):
        cp=os.environ['FAIRBENCH_TEST_CLASSPATH']
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);fixture=root/'AuditFixture.java'
            lirical=os.environ.get('FAIRBENCH_TEST_READER')=='lirical'
            fixture.write_text(FIXTURE.replace('org.monarchinitiative.exomiser.core.genome.dao.serialisers.MvStoreUtil','org.monarchinitiative.lirical.exomiser_db_adapter.MvStoreUtil') if lirical else FIXTURE)
            a,c=root/'alleles.mv.db',root/'clinvar.mv.db'
            subprocess.run(['java','-cp',cp,str(fixture),str(a),str(c)],check=True,capture_output=True)
            before=[files.digest(a),files.digest(c)]
            query=root/'queries.tsv';out=root/'records.tsv'
            query.write_text('p\t1\t11\tA\tG\np\t1\t12\tC\tT\n')
            source=Path(variant_audit.__file__).with_name('LiricalVariantAudit.java' if lirical else 'VariantAudit.java')
            subprocess.run(['java','-cp',cp,str(source),str(a),str(c),str(query),str(out)],check=True,capture_output=True)
            result=variant_audit.parse(out,{('p','1','11','A','G'),('p','1','12','C','T')})
            self.assertEqual([r['present'] for r in result['p']],[True,True,False,False])
            self.assertEqual(before,[files.digest(a),files.digest(c)])


if __name__=='__main__':unittest.main()
