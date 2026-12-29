"""Build an offline onedir distribution on the TARGET operating system/CPU.
Run from any directory with the project's Python environment.
"""
from __future__ import annotations
import argparse, hashlib, json, os, platform, shutil, subprocess, sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
NAME='Whisper Desktop'


def run(*args):
    subprocess.run([str(x) for x in args],cwd=ROOT,check=True)


def copy_asset(src: Path, dest: Path):
    dest.parent.mkdir(parents=True,exist_ok=True)
    if sys.platform=='darwin':
        # APFS clone avoids another physical 1.5 GB copy on the build Mac.
        try:
            subprocess.run(['cp','-c',str(src.resolve()),str(dest)],check=True,capture_output=True)
            return
        except subprocess.CalledProcessError: pass
    shutil.copy2(src,dest,follow_symlinks=True)


def sha256(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''): h.update(chunk)
    return h.hexdigest()


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--models',type=Path,default=ROOT/'models');parser.add_argument('--dist',type=Path,default=ROOT/'dist-desktop');parser.add_argument('--ffmpeg',type=Path);args=parser.parse_args()
    models=args.models.resolve();dest=args.dist.resolve();dest.mkdir(parents=True,exist_ok=True)
    whisper=models/'whisper'
    if not whisper.exists():
        whisper=next((x for x in sorted(models.glob('models--*/snapshots/*')) if (x/'model.bin').is_file()),whisper)
    diar=models/'diarization'
    for p in (whisper/'model.bin',whisper/'config.json',whisper/'tokenizer.json',whisper/'vocabulary.json',diar/'embedding.onnx',diar/'segmentation.onnx'):
        if not p.is_file(): raise SystemExit(f'Missing offline model asset: {p}')
    import imageio_ffmpeg
    ffmpeg=args.ffmpeg.resolve() if args.ffmpeg else Path(imageio_ffmpeg.get_ffmpeg_exe())
    filters=subprocess.check_output([str(ffmpeg),'-hide_banner','-filters'],text=True,stderr=subprocess.STDOUT)
    for required in ('afftdn','dynaudnorm','highpass'):
        if required not in filters: raise SystemExit(f'Bundled FFmpeg lacks {required}')
    opts=[sys.executable,'-m','PyInstaller','--noconfirm','--clean','--noupx','--onedir','--name',NAME,'--paths',ROOT,
          '--distpath',dest,'--workpath',ROOT/'build-desktop','--specpath',ROOT/'build-desktop',
          '--add-data',f'{ROOT / "static"}{os.pathsep}static',
          '--collect-all','faster_whisper','--collect-all','ctranslate2','--collect-all','sherpa_onnx',
          '--collect-all','onnxruntime','--collect-all','uvicorn','--collect-submodules','mcp.server','--collect-data','mcp','--copy-metadata','mcp','--copy-metadata','faster-whisper',
          '--exclude-module','imageio_ffmpeg','--exclude-module','torch','--exclude-module','tensorflow','--exclude-module','matplotlib']
    icon=ROOT/'desktop'/'icon'/('whisper.icns' if sys.platform=='darwin' else 'whisper.ico' if sys.platform=='win32' else 'whisper.png')
    if icon.is_file(): opts+=['--icon',icon]
    if sys.platform=='darwin': opts+=['--windowed','--osx-bundle-identifier','local.whisper.desktop']
    if sys.platform=='win32': opts+=['--windowed']
    run(*opts,ROOT/'desktop'/'launcher.py')
    bundle=dest/(NAME+'.app') if sys.platform=='darwin' else dest/NAME
    resources=bundle/'Contents'/'Resources' if sys.platform=='darwin' else bundle
    manifest={}
    for source,subdir in ((whisper,'whisper'),(diar,'diarization')):
        for p in sorted(source.iterdir()):
            if p.is_file():
                target=resources/'models'/subdir/p.name;copy_asset(p,target)
                manifest[str(target.relative_to(resources))]=sha256(target)
    ff_dest=resources/'tools'/('ffmpeg.exe' if sys.platform=='win32' else 'ffmpeg');copy_asset(ffmpeg,ff_dest);ff_dest.chmod(0o755)
    if sys.platform=='darwin':run('codesign','--force','--sign','-',ff_dest)
    manifest[str(ff_dest.relative_to(resources))]=sha256(ff_dest)
    (resources/'offline-assets.json').write_text(json.dumps({'platform':sys.platform,'arch':platform.machine(),'sha256':manifest},indent=2),encoding='utf-8')
    copy_asset(ROOT/'README.md',resources/'README.md')
    if (ROOT/'THIRD_PARTY_NOTICES.md').is_file(): copy_asset(ROOT/'THIRD_PARTY_NOTICES.md',resources/'THIRD_PARTY_NOTICES.md')
    if args.ffmpeg:
        source=ROOT/'ffmpeg-build'/'ffmpeg-7.1.1.tar.gz'
        if source.is_file(): copy_asset(source,resources/'licenses'/'ffmpeg-7.1.1.tar.gz')
        notice=ROOT/'desktop'/'build_ffmpeg.sh'
        copy_asset(notice,resources/'licenses'/'build_ffmpeg.sh')
        for f in (ROOT/'ffmpeg-build'/'FFmpeg-n7.1.1').glob('COPYING*'):
            copy_asset(f,resources/'licenses'/f.name)
    if icon.is_file() and sys.platform!='darwin': copy_asset(icon,resources/('whisper-icon'+icon.suffix))
    if sys.platform=='darwin':
        run('codesign','--force','--deep','--sign','-',bundle)
        run('codesign','--verify','--deep','--strict',bundle)
    print(f'COMPLETE: {bundle}',flush=True)

if __name__=='__main__':main()
