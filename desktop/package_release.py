"""Preserve executable permissions/symlinks and respect GitHub's 2 GiB asset cap."""
import argparse, hashlib, os, shutil, subprocess, sys, tarfile, zipfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]

def main():
 p=argparse.ArgumentParser();p.add_argument('platform');p.add_argument('tag');a=p.parse_args()
 dest=ROOT/'release';dest.mkdir(exist_ok=True)
 base=ROOT/'dist-desktop';bundle=base/('Whisper Desktop.app' if sys.platform=='darwin' else 'Whisper Desktop')
 fmt='zip' if sys.platform in ('darwin','win32') else 'tar.gz'
 out=dest/f'WhisperWeb-{a.tag}-{a.platform}.{fmt}'
 if sys.platform=='darwin':subprocess.run(['ditto','-c','-k','--keepParent',str(bundle),str(out)],check=True)
 elif sys.platform=='win32':
  with zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED,compresslevel=5,allowZip64=True) as z:
   for f in bundle.rglob('*'):
    if f.is_file():z.write(f,f.relative_to(base))
 else:
  with tarfile.open(out,'w:gz',compresslevel=5) as tf:tf.add(bundle,arcname=bundle.name)
 limit=1950*1024*1024
 files=[out]
 if out.stat().st_size>=limit:
  files=[]
  with out.open('rb') as f:
   i=0
   while True:
    chunk=f.read(1024*1024)
    if not chunk:break
    i+=1;part=out.with_suffix(out.suffix+f'.part{i:02d}')
    with part.open('wb') as o:
     o.write(chunk);remain=limit-len(chunk)
     while remain:
      b=f.read(min(remain,1024*1024))
      if not b:break
      o.write(b);remain-=len(b)
    files.append(part)
  out.unlink()
 with (dest/f'{a.platform}-SHA256SUMS.txt').open('w',encoding='utf-8') as f:
  for path in files:
   h=hashlib.sha256()
   with path.open('rb') as stream:
    for chunk in iter(lambda:stream.read(1024*1024),b''):h.update(chunk)
   print(h.hexdigest(),path.name,file=f)
 print([(x.name,x.stat().st_size) for x in files])
if __name__=='__main__':main()
