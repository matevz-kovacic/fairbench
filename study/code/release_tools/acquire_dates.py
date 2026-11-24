"""Retrieve the original publisher documents supporting date adjudications."""
import hashlib
import json
from pathlib import Path
import sys
import zipfile

sys.path.insert(0,'/app')
from common import files,http,parallel_acquisition


def acquire(item,folder):
    destination=folder/item['name']
    transport={}
    if 'member' in item:
        # Europe PMC generates this ZIP on request. ZIP timestamps may differ
        # while the scientific document is identical. Pin the exact member
        # bytes and record the retrieved transport hash; never repin content.
        archive=http.download_file(item['url'],folder/(item['name']+'.zip'),expected_sha256=item.get('archive_sha256'))
        with zipfile.ZipFile(archive) as source:
            members=[m for m in source.infolist() if m.filename==item['member']]
            if len(members)!=1 or members[0].file_size>32*1024*1024:raise ValueError('Unexpected publisher supplement member')
            payload=source.read(members[0])
            if hashlib.sha256(payload).hexdigest()!=item['sha256']:raise ValueError('Publisher supplement changed')
            with files.atomic_file(destination) as path:path.write_bytes(payload)
        transport=dict(archive_sha256=files.digest(archive),member=item['member'])
    else:http.download_file(item['url'],destination,expected_sha256=item['sha256'])
    if files.digest(destination)!=item['sha256']:raise ValueError('Adjudication source changed')
    return dict(name=item['name'],url=item['url'],sha256=item['sha256'],bytes=destination.stat().st_size,**transport)


def main():
    folder=Path('/date-evidence');folder.mkdir(parents=True,exist_ok=True)
    spec=json.loads(Path(__file__).with_name('date-evidence-upstream.json').read_text())
    records=parallel_acquisition.ordered(lambda item:acquire(item,folder),spec['sources'])
    files.write_json(folder/'verification.json',dict(status='passed',sources=records,
        interpretation='Document acquisition verifies identities; authored patient-date decisions remain explicit methods decisions'))
    print(json.dumps(dict(status='passed',publisher_documents=len(records))))


if __name__=='__main__':main()
