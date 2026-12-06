#!/usr/bin/env python3
"""drive_deliver.py — zip the Adaption package, upload to the prepared
Drive folder, verify by size + MD5 read-back. Folder created earlier:
"Training Data — Adaption SFT+DPO, Dec 5" (id below)."""
import hashlib, json, subprocess, sys, zipfile
from pathlib import Path

TD = Path('/home/hatch/workspace/training-data')
FOLDER_ID = '1DoTZsZKf1sfZoSUaVtis0vRDPRkzQVk6'
CLI = '/opt/hatch/bin/hatch_gws_cli'
MEMBERS = [TD / 'adaption' / 'sft.jsonl', TD / 'adaption' / 'dpo.jsonl',
           TD / 'adaption' / 'RUN-SHEETS.md', TD / 'adaption' / 'MANIFEST.json',
           TD / 'MANIFEST.md', TD / 'gate-report.txt']

def md5(p):
    h = hashlib.md5()
    with open(p, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 22), b''):
            h.update(chunk)
    return h.hexdigest()

def main():
    for m in MEMBERS:
        assert m.exists(), f'missing {m}'
    zip_path = TD / 'adaption-sft-dpo-dec5.zip'
    with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for m in MEMBERS:
            z.write(m, arcname=('adaption/' + m.name) if m.parent.name == 'adaption' else m.name)
    local_md5, local_size = md5(zip_path), zip_path.stat().st_size
    print(f'zip: {zip_path.name} {local_size} bytes md5 {local_md5}', flush=True)
    out = subprocess.run([CLI, 'drive', 'files', 'create', '--upload', str(zip_path),
                          '--params', '{"ignoreDefaultVisibility":true}'],
                         capture_output=True, text=True)
    meta = json.loads(out.stdout[out.stdout.index('{'):])
    fid = meta['id']
    print(f'uploaded: id {fid}', flush=True)
    out = subprocess.run([CLI, 'drive', 'files', 'get', '--params',
                          json.dumps({'fileId': fid, 'fields': 'id,name,size,md5Checksum,parents,webViewLink'})],
                         capture_output=True, text=True)
    back = json.loads(out.stdout[out.stdout.index('{'):])
    print(json.dumps(back, indent=1), flush=True)
    ok = (back.get('md5Checksum') == local_md5 and int(back.get('size', -1)) == local_size
          and FOLDER_ID in (back.get('parents') or []))
    print('VERIFY:', 'PASS' if ok else 'FAIL', flush=True)
    # move into the folder if the upload landed at root
    if FOLDER_ID not in (back.get('parents') or []):
        out = subprocess.run([CLI, 'drive', 'files', 'update', '--params',
                              json.dumps({'fileId': fid, 'addParents': FOLDER_ID,
                                          'removeParents': ','.join(back.get('parents') or ['root']),
                                          'fields': 'id,parents'})],
                             capture_output=True, text=True)
        print('move:', out.stdout.strip()[:200], flush=True)
        out = subprocess.run([CLI, 'drive', 'files', 'get', '--params',
                              json.dumps({'fileId': fid, 'fields': 'id,parents,webViewLink'})],
                             capture_output=True, text=True)
        back = json.loads(out.stdout[out.stdout.index('{'):])
        ok = FOLDER_ID in (back.get('parents') or [])
        print('IN-FOLDER VERIFY:', 'PASS' if ok else 'FAIL', back.get('webViewLink'), flush=True)
    print('LINK:', back.get('webViewLink'))
    sys.exit(0 if ok else 1)

if __name__ == '__main__':
    main()
