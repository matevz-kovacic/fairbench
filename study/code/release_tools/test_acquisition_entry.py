"""A separate downloader must not create root-only global admission locks."""
import os
from pathlib import Path
import subprocess
import sys
import unittest


@unittest.skipUnless(os.name=='posix' and os.geteuid()==0,'Disposable Linux container root')
class AcquisitionOwnerTests(unittest.TestCase):
    def test_root_created_lock_is_usable_by_the_native_uid(self):
        # This test runs only in a disposable container with no data mounts.
        control=Path('/download-control');control.mkdir(exist_ok=True)
        lock=control/'registry.lock';lock.write_text('existing');lock.chmod(0o644)
        program=Path(__file__).with_name('acquisition_entry.py')
        code="import os;from pathlib import Path;assert os.getuid()==1000;assert os.getgid()==1000;Path('/download-control/registry.lock').write_text('updated');Path('/proof-work/new').write_text('owned')"
        result=subprocess.run([sys.executable,str(program),'--write-root','/proof-work','--',sys.executable,'-c',code],capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(lock.read_text(),'updated')
        self.assertEqual((Path('/proof-work')/'new').stat().st_uid,1000)


if __name__=='__main__':unittest.main()
