"""Publisher-generated ZIP metadata is not the pinned scientific document."""
import hashlib
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

TOOL=Path('/release/acquire_dates.py')
spec=importlib.util.spec_from_file_location('date_acquisition',TOOL)
dates=importlib.util.module_from_spec(spec);spec.loader.exec_module(dates)


class DateAcquisitionTests(unittest.TestCase):
    def test_transport_can_change_but_member_cannot(self):
        payload=b'generated software-test document, not patient data'
        item=dict(name='document.xlsx',url='https://example.invalid/original',member='published.xlsx',
                  sha256=hashlib.sha256(payload).hexdigest())
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);archive=root/'transport.zip';records=[]
            for comment in (b'first transport',b'second transport'):
                with zipfile.ZipFile(archive,'w') as z:
                    z.writestr(item['member'],payload);z.comment=comment
                with patch.object(dates.http,'download_file',return_value=archive):
                    records.append(dates.acquire(item,root))
            self.assertNotEqual(records[0]['archive_sha256'],records[1]['archive_sha256'])
            self.assertEqual(records[0]['sha256'],records[1]['sha256'])
            with zipfile.ZipFile(archive,'w') as z:z.writestr(item['member'],b'changed document')
            with patch.object(dates.http,'download_file',return_value=archive):
                with self.assertRaisesRegex(ValueError,'supplement changed'):dates.acquire(item,root)
            self.assertEqual((root/item['name']).read_bytes(),payload)


if __name__=='__main__':unittest.main()
