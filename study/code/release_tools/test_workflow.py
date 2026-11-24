"""Test public command ordering and failure propagation without scientific data."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


@unittest.skipUnless(shutil.which('bash') and os.name=='posix','Linux reviewer shell')
class WorkflowTests(unittest.TestCase):
    def execute(self,fail=''):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);tools=root/'code/release_tools';tools.mkdir(parents=True)
            shutil.copyfile(Path(__file__).with_name('review.sh'),tools/'review.sh')
            binpath=root/'bin';binpath.mkdir()
            docker=binpath/'docker'
            docker.write_text('#!'+sys.executable+'\n'+
                'import json,os,sys\n'+
                'with open(os.environ["COMMAND_LOG"],"a") as f:f.write(json.dumps(sys.argv[1:])+"\\n")\n'+
                'raise SystemExit(17 if os.environ.get("FAIL_ON") and os.environ["FAIL_ON"] in " ".join(sys.argv[1:]) else 0)\n')
            # Docker's read-only reviewer service mounts /tmp with noexec.
            # Invoke the stub through Python rather than executing a temp file.
            shell_env=root/'bash-env'
            shell_env.write_text('docker() { "'+sys.executable+'" "'+str(docker)+'" "$@"; }\nexport -f docker\n')
            env=dict(os.environ,BASH_ENV=str(shell_env),COMMAND_LOG=str(root/'commands.jsonl'),FAIL_ON=fail)
            result=subprocess.run(['bash',str(tools/'review.sh'),'all'],env=env,capture_output=True,text=True)
            self.assertTrue((root/'commands.jsonl').exists(),result.stderr)
            calls=[json.loads(r) for r in (root/'commands.jsonl').read_text().splitlines()]
            return result,calls

    def test_all_dispatches_every_producer_before_final_verification(self):
        result,calls=self.execute();self.assertEqual(result.returncode,0,result.stderr)
        lines=[' '.join(c) for c in calls]
        def position(text):return next(i for i,s in enumerate(lines) if text in s)
        self.assertLess(position('date-evidence'),position('run --rm --no-deps prepare'))
        for system in ('exomiser','lirical','phrank','phen2disease'):
            self.assertLess(position('run --rm --no-deps '+system),position('proof_profiles.py'))
        for system in ('exomiser','lirical','phen2disease','phen2gene'):
            self.assertLess(position('reassessment-'+system),position('fresh_reassessments.py'))
        for system in ('exomiser','lirical'):
            self.assertLess(position('components-'+system),position('proof_verify.py'))
            self.assertLess(position('source-trace-'+system),position('proof_verify.py'))
        for producer in ('fresh_analysis','fresh_supplement','fresh_established','fresh_reassessments','fresh_displays'):
            entries=[s for s in lines if '/'+producer+'.py' in s]
            self.assertEqual(len(entries),2,(producer,entries))
            self.assertNotIn('--verify',entries[0]);self.assertIn('--verify',entries[1])
        self.assertTrue(lines[-1].endswith('reviewer claims'))
        self.assertTrue(any('fresh_conversions.py' in s for s in lines))

    def test_failure_stops_before_downstream_scoring_or_success_claim(self):
        result,calls=self.execute('run --rm --no-deps lirical')
        self.assertEqual(result.returncode,17)
        text='\n'.join(' '.join(c) for c in calls)
        self.assertNotIn('run --rm --no-deps phrank',text)
        self.assertNotIn('reviewer claims',text)


if __name__=='__main__':unittest.main()
