"""Portable source + dereferenced model assets for native builds on other OSes."""
from pathlib import Path
import shutil, argparse
from build import ROOT,copy_asset

def main():
    p=argparse.ArgumentParser();p.add_argument('destination',type=Path);a=p.parse_args();dest=a.destination.resolve()
    if dest.exists():raise SystemExit('Choose a new directory')
    dest.mkdir(parents=True)
    for name in ('app','desktop','static','tests'):
        shutil.copytree(ROOT/name,dest/name,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    for name in ('requirements.txt','README.md'):copy_asset(ROOT/name,dest/name)
    model=next((x for x in (ROOT/'models').glob('models--*/snapshots/*') if (x/'model.bin').is_file()),ROOT/'models'/'whisper')
    for src,sub in ((model,'whisper'),(ROOT/'models'/'diarization','diarization')):
        for f in src.iterdir():
            if f.is_file():copy_asset(f,dest/'models'/sub/f.name)
    print(dest)
if __name__=='__main__':main()
