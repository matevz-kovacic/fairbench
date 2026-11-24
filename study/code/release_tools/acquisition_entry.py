"""Give every downloader the same unprivileged identity and lock ownership.

Native launchers already use UID 1000. The separate evidence downloaders must
do the same: a root-created 0644 registry lock otherwise blocks native downloads.
Only explicitly mounted writable trees may be repaired; source stays read-only.
"""
import argparse
import os
from pathlib import Path


def prepare(roots):
    allowed={'/proof-inputs','/date-evidence','/proof-work','/output','/download-control'}
    for value in roots:
        root=Path(value)
        if str(root) not in allowed or root.is_symlink() or root.resolve()!=root:
            raise ValueError('Unapproved acquisition output root')
        root.mkdir(parents=True,exist_ok=True)
        if os.geteuid()==0:
            for path in [root,*root.rglob('*')]:
                if path.is_symlink(): raise ValueError('Symlink in writable acquisition tree')
                if path.stat().st_uid != 1000 or path.stat().st_gid != 1000: os.chown(path,1000,1000)
    if os.geteuid()==0:
        os.setgroups([]);os.setgid(1000);os.setuid(1000)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--write-root',action='append',default=[])
    p.add_argument('command',nargs=argparse.REMAINDER);args=p.parse_args()
    command=args.command[1:] if args.command[:1]==['--'] else args.command
    if not command:raise ValueError('Missing acquisition command')
    if not any(x in ('--help','-h') for x in command):
        prepare([*args.write_root,os.environ.get('FAIRBENCH_DOWNLOAD_CONTROL','/download-control')])
    os.execvp(command[0],command)
