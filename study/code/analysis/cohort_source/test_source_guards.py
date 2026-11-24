import io,unittest
from hpo_source_reader import rows
from verify_lirical_components import MATCHES

class SourceGuards(unittest.TestCase):
    def test_legacy_header_is_not_a_comment(self):
        text='#date: 2020-01-01\n#DatabaseID\tQualifier\tHPO_ID\tReference\tAspect\nOMIM:1\t\tHP:0000001\tPMID:12\tP\n'
        self.assertEqual(list(rows(io.StringIO(text)))[0]['reference'],'PMID:12')
    def test_inline_hash_is_not_truncated(self):
        text='database_id\tqualifier\thpo_id\treference\taspect\nOMIM:111400\t\tHP:0000001\tOMIM:111400#ref1\tP\n'
        self.assertEqual(list(rows(io.StringIO(text)))[0]['reference'],'OMIM:111400#ref1')
    def test_unknown_layout_is_rejected(self):
        with self.assertRaises(ValueError):list(rows(io.StringIO('thing\tother\n1\t2\n')))
    def test_truncated_row_is_rejected(self):
        text='database_id\tqualifier\thpo_id\treference\taspect\nOMIM:1\t\tHP:1\n'
        with self.assertRaises(ValueError):list(rows(io.StringIO(text)))
    def test_nomatch_identifiers_are_not_source_witnesses(self):
        for status in ['NO_MATCH_BELOW_ROOT','EXCLUDED_QUERY_TERM_NOT_PRESENT_IN_DISEASE','DISEASE_NOT_LOADED','NON_ROOT_COMMON_ANCESTOR']:
            self.assertNotIn(status,MATCHES)

if __name__=='__main__':unittest.main()
