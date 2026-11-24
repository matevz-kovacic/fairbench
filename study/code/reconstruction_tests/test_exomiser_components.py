"""Native profiles and their exact provider source must agree before attribution."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,'/opt/analysis')
import exomiser_components as proof

# The two column declarations the provider has published. The first is the
# header line of the annotation releases 2022-06-11 and 2023-01-27, which are
# pinned for 2209_phenotype and 2302_phenotype; the second is the header of
# every later release. The rows below are synthetic: no provider data ships.
LEGACY_HEADER='#DatabaseID\tDiseaseName\tQualifier\tHPO_ID\tReference\tEvidence\tOnset\tFrequency\tSex\tModifier\tAspect\tBiocuration\n'
MODERN_HEADER='database_id\tdisease_name\tqualifier\thpo_id\treference\tevidence\tonset\tfrequency\tsex\tmodifier\taspect\tbiocuration\n'
LEGACY_PREAMBLE='#description: synthetic annotations\n#date: 2022-06-11\n#tracker: https://example.org\n#HPO-version: synthetic\n'
MODERN_PREAMBLE='#description: "synthetic annotations"\n#version: 2023-09-01\n#tracker: https://example.org\n#hpo-version: synthetic\n'
ROWS=('OMIM:123456\tSynthetic disease\t\tHP:1\tPMID:12\tPCS\t\t1/2\t\t\tP\tHPO:test[2022-01-01]\n'
      'OMIM:123456\tSynthetic disease\t\tHP:2\tPMID:12;OMIM:123456\tTAS\t\t\t\t\tP\tHPO:test[2022-01-01]\n'
      'OMIM:123456\tSynthetic disease\tNOT\tHP:4\tPMID:12\tPCS\t\t\t\t\tP\tHPO:test[2022-01-01]\n'
      'OMIM:123456\tSynthetic disease\t\tHP:5\tPMID:12\tPCS\t\t\t\t\tI\tHPO:test[2022-01-01]\n'
      'OMIM:999999\tOther # disease\t\tHP:3\tPMID:12\tPCS\t\t\t\t\tP\tHPO:test[2022-01-01]\n')


class ExomiserComponentsTests(unittest.TestCase):
    def test_both_published_annotation_layouts_give_the_same_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp); table=folder/'native.tsv'
            table.write_text('GENE_ID\tDISEASE_ID\tHP_ID\n1\tOMIM:123456\tHP:1,HP:2,HP:5\n',encoding='utf-8')
            legacy=folder/'legacy.hpoa'; modern=folder/'modern.hpoa'
            legacy.write_text(LEGACY_PREAMBLE+LEGACY_HEADER+ROWS,encoding='utf-8',newline='\n')
            modern.write_text(MODERN_PREAMBLE+MODERN_HEADER+ROWS,encoding='utf-8',newline='\n')
            results=[]
            for source in (legacy,modern):
                profiles,support,aspects=proof.source_profiles(table,source)
                self.assertEqual(support['OMIM:123456','HP:1'],{'PMID:12'})
                self.assertEqual(support['OMIM:123456','HP:2'],{'PMID:12','UNKNOWN'})
                # A negated row is not evidence, an inheritance row is no phenotype
                # support, and a '#' inside a disease name does not end the row.
                self.assertNotIn(('OMIM:123456','HP:4'),aspects)
                self.assertEqual(aspects['OMIM:123456','HP:5'],{'I'})
                self.assertNotIn(('OMIM:123456','HP:5'),support)
                self.assertEqual(support['OMIM:999999','HP:3'],{'PMID:12'})
                pairs=proof.pd.DataFrame([dict(patient_id='p',publication_cluster='PMID:12',top1_credit_baseline=0)])
                frame=proof.pd.DataFrame([dict(patient_id='p',dataset_id='s',top1_credit=1,
                    diagnostics=json.dumps(dict(expected_gene=dict(entrez_id='1'))))])
                cases,witnesses=proof.classify(frame,pairs,profiles,support,aspects,resolved=True)
                results.append((dict(support),dict(aspects),cases.to_dict('records'),witnesses.to_dict('records')))
            self.assertEqual(results[0],results[1])
            self.assertEqual(results[0][2][0]['support_group'],'exclusive_recorded_support_present')
            self.assertEqual((results[0][2][0]['native_profile_pairs'],results[0][2][0]['exclusive_source_pairs'],
                              results[0][2][0]['mixed_source_pairs'],results[0][2][0]['unresolved_pairs']),(3,1,1,0))

    def test_unrecognized_annotation_header_stops_with_a_named_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp); table=folder/'native.tsv'; hpo=folder/'source.hpoa'
            table.write_text('GENE_ID\tDISEASE_ID\tHP_ID\n1\tOMIM:123456\tHP:1\n',encoding='utf-8')
            for content,message in [
                    (LEGACY_PREAMBLE+'#Database\tQualifier\tHPO_ID\tReference\tAspect\n'+ROWS,'Data before a recognized HPOA header'),
                    ('#DatabaseID\tDiseaseName\tHPO_ID\tReference\tAspect\n'+ROWS,'Unsupported HPOA header'),
                    ('database_id\tqualifier\thpo_id\treference\taspect\taspect\n'+ROWS,'Unsupported HPOA header'),
                    (MODERN_PREAMBLE,'HPOA header missing'),
                    (ROWS,'Data before a recognized HPOA header')]:
                hpo.write_text(content,encoding='utf-8',newline='\n')
                with self.assertRaisesRegex(ValueError,message):proof.source_profiles(table,hpo)

    def test_annotation_row_with_another_column_count_stops(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp); table=folder/'native.tsv'; hpo=folder/'source.hpoa'
            table.write_text('GENE_ID\tDISEASE_ID\tHP_ID\n1\tOMIM:123456\tHP:1\n',encoding='utf-8')
            for header in (LEGACY_HEADER,MODERN_HEADER):
                hpo.write_text(header+ROWS+'OMIM:123456\tSynthetic disease\t\tHP:6\tPMID:12\tPCS\tP\n',encoding='utf-8',newline='\n')
                with self.assertRaisesRegex(ValueError,'HPOA column count differs from its header'):proof.source_profiles(table,hpo)

    def test_native_pair_join_does_not_assign_unmatched_or_mixed_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp); table=folder/'native.tsv'; hpo=folder/'source.hpoa'
            table.write_text('GENE_ID\tDISEASE_ID\tHP_ID\n1\tOMIM:123456\tHP:1,HP:2,HP:3\n',encoding='utf-8')
            hpo.write_text('database_id\thpo_id\tqualifier\treference\taspect\n'
                'OMIM:123456\tHP:1\t\tPMID:12\tP\nOMIM:123456\tHP:2\t\tPMID:12;OMIM:123456\tP\n'
                'OMIM:999999\tHP:3\t\tPMID:12\tP\n',encoding='utf-8')
            profiles,support,aspects=proof.source_profiles(table,hpo)
            pairs=proof.pd.DataFrame([dict(patient_id='p',publication_cluster='PMID:12',top1_credit_baseline=0)])
            frame=proof.pd.DataFrame([dict(patient_id='p',dataset_id='s',top1_credit=1,
                diagnostics=json.dumps(dict(expected_gene=dict(entrez_id='1'))))])
            cases,witnesses=proof.classify(frame,pairs,profiles,support,aspects,resolved=True)
            self.assertEqual(cases.iloc[0].exclusive_source_pairs,1)
            self.assertEqual(cases.iloc[0].mixed_source_pairs,1)
            self.assertEqual(cases.iloc[0].unresolved_pairs,1)
            self.assertEqual(len(witnesses),2)
            unknown,_=proof.classify(frame,pairs,profiles,{}, {},resolved=False)
            self.assertEqual(unknown.iloc[0].support_group,'source_version_unresolved')

    def test_provider_declaration_is_required_not_just_resource_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            pin=dict(evidence_urls='https://example.org/provider',hpo_annotation_date='2026-01-08',url='https://example.org/phenotype.hpoa',sha256='a'*64)
            def fetch(url,destination,**kwargs):
                destination.write_text('<p>HPO ontology 2026-01-08</p>',encoding='utf-8')
                return destination
            with patch.object(proof.http,'download_file',side_effect=fetch):
                with self.assertRaisesRegex(ValueError,'does not declare'):proof.declared_source(pin,Path(tmp))

    def test_resource_plan_rejects_changed_component_identity(self):
        def item(dataset,checksum):
            return dict(dataset_id=dataset,status=json.dumps(dict(acquisition=dict(archives=[dict(component='2602_phenotype',
                url='https://example.org/archive.zip',sha256=checksum,members={'x/2602_phenotype.mv.db':dict(sha256='b'*64,bytes=100)})]))))
        statuses=proof.pd.DataFrame([item('s1','a'*64),item('s2','c'*64)])
        with self.assertRaisesRegex(ValueError,'Different bytes'):
            proof.resource_plan(statuses,proof.pd.DataFrame(dict(dataset_id=['s1','s2'])))


if __name__=='__main__':unittest.main()
