"""Regenerate classifications from new metadata, not archived subgroup labels."""
import importlib.util
import json
from pathlib import Path
import sqlite3
from contextlib import closing
import sys
import tempfile
import unittest

from test_fresh_analysis import fixture, fresh
sys.modules['fresh_analysis']=fresh
HERE=Path(__file__).resolve().parents[1]
MODULE=HERE/'fresh_established.py' if (HERE/'fresh_established.py').is_file() else HERE/'analysis/fresh_established.py'
spec=importlib.util.spec_from_file_location('fresh_established',MODULE)
established=importlib.util.module_from_spec(spec);spec.loader.exec_module(established)


def classified_fixture(folder,system):
    fixture(folder,system)
    with closing(sqlite3.connect(folder/'results.sqlite')) as db, db:
        # Six curated patients in three publications: excluding the largest
        # still leaves two independent publication clusters for the interval.
        for i in range(4,10):
            for table in ('schedule','results'):
                # Copy both states independently, preserving their saved outcomes.
                for original in db.execute('SELECT * FROM '+table+' WHERE patient_id=?',(f'p{i%4}',)).fetchall():
                    row=list(original);row[0]=f'p{i}'
                    db.execute('INSERT INTO '+table+' VALUES ('+','.join('?'*len(row))+')',row)
        for table in ('schedule','results'):
            db.execute("UPDATE "+table+" SET novelty_stratum='known_association', novelty_basis='cohort_first_observed'")
            db.execute("UPDATE "+table+" SET novelty_basis='curated_evidence' WHERE CAST(SUBSTR(patient_id,2) AS INT)>=4")
    metadata=fresh.read_json(folder/'patient_metadata.json')
    metadata += [dict(patient_id=f'p{i}',publication=dict(pmid=str(i//2+1),date='2011-01-01',lower='2011-01-01',upper='2011-01-01'),
                      novelty=dict(basis='curated_evidence')) for i in range(4,10)]
    fresh.save_json(folder/'patient_metadata.json',metadata)
    manifest=fresh.read_json(folder/'manifest.json');manifest['recorded_cells']=20;manifest['freeze']['planned_cells']=20
    fresh.save_json(folder/'manifest.json',manifest)


class EstablishedTests(unittest.TestCase):
    def test_recompute_new_groups_and_detect_changed_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for system in fresh.SYSTEMS:classified_fixture(root/'native'/system/'run',system)
            report=established.run(root/'native',root/'out')
            self.assertEqual(report['status'],'passed')
            rows=fresh.pd.read_csv(root/'out/established-evidence.csv')
            self.assertEqual(set(rows[rows.subset.eq('known_curated')].cases),{6})
            self.assertEqual(established.verify(root/'native',root/'out')['status'],'passed')
            with (root/'out/established-evidence.csv').open('a') as stream:stream.write('changed\n')
            with self.assertRaisesRegex(ValueError,'coverage or hashes'):
                established.verify(root/'native',root/'out')


if __name__=='__main__':unittest.main()
