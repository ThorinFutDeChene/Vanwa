"""Stable dispatch from the original Manager; a staged version never overwrites it."""
import os
from pathlib import Path
import subprocess
import sys
from portable_update import active_payload
from update_service import MARKER, _regular

def main(args):
    root=Path(__file__).resolve().parent.parent
    active=active_payload(root) if _regular(root/MARKER) else None
    env=os.environ.copy()
    env['VANWA_DATA_ROOT']=str(root)
    env['VANWA_LAUNCH_DISPATCHED']='1'
    def launch(payload):
        if os.name=='nt':
            command=[str(payload/'Runtime/Windows/python.exe'),'-B',str(payload/'Manager/manager.py'),*args]
        else:
            command=['sh',str(payload/'Vanwa-Manager-Linux.sh'),*args]
        return subprocess.run(command,env=env,check=False).returncode
    if active:
        # Nonzero exit means the new program failed; original manager remains available.
        try:
            rc=launch(active)
            if rc==0:
                return 0
            print('Vanwa : version mise a jour en echec, retour au Manager de base.',file=sys.stderr)
        except OSError:
            print('Vanwa : version mise a jour indisponible, retour au Manager de base.',file=sys.stderr)
    return launch(root)
if __name__=='__main__':
    sys.exit(main(sys.argv[1:]))
