"""Fetch only pinned, public model weights at build time (never at runtime)."""
from pathlib import Path
import hashlib, shutil, tempfile, tarfile, urllib.request
from huggingface_hub import hf_hub_download
ROOT=Path(__file__).resolve().parents[1]
REPO='mobiuslabsgmbh/faster-whisper-large-v3-turbo'
REV='0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf'
WEIGHTS={
 'model.bin':'e76620f83d5f5b69efd3d87e3dc180c1bd21df9fbebacfd4335e5e1efcc018da',
 'vocabulary.json':'c69260f2ab26d659b7c398f9a2b2b48ed0df16c3b47d7326782fd9cba71690c1',
 'config.json':'b0253ea6c0d3bea6b1e19e91a02acfd3b53f4467362efcb5a3e6b16c9b3a9b7e',
 'tokenizer.json':'297b13372ac43916285644fb9687add3cc62ee2a1adb60da3dc25cc94c1871fd',
 'preprocessor_config.json':'7ccc62c6f2765af1f3b46c00c9b5894426835a05021c8b9c01eecb6dfb542711',
}
BASE='https://github.com/k2-fsa/sherpa-onnx/releases/download/'
EMBED=BASE+'speaker-recongition-models/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx'
SEG=BASE+'speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2'

def check(p,digest):
 h=hashlib.sha256()
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''): h.update(b)
 if h.hexdigest()!=digest: raise RuntimeError(f'SHA256 mismatch: {p}')

def download(url,path):
 req=urllib.request.Request(url,headers={'User-Agent':'WhisperWeb-build'})
 with urllib.request.urlopen(req,timeout=120) as r,path.open('wb') as f: shutil.copyfileobj(r,f)

def main():
 w=ROOT/'models'/'whisper'; d=ROOT/'models'/'diarization'; w.mkdir(parents=True,exist_ok=True);d.mkdir(parents=True,exist_ok=True)
 for name,digest in WEIGHTS.items():
  p=Path(hf_hub_download(REPO,name,revision=REV,local_dir=w));check(p,digest)
 hf_hub_download(REPO,'README.md',revision=REV,local_dir=w)
 download('https://raw.githubusercontent.com/openai/whisper/main/LICENSE',w/'LICENSE.whisper')
 download(EMBED,d/'embedding.onnx');check(d/'embedding.onnx','f1ee61be04000b50392a63442e5dd9feaea7e81dddd494d3647cf1c3d88a1498')
 with tempfile.TemporaryDirectory() as t:
  archive=Path(t)/'seg.tar.bz2';download(SEG,archive);check(archive,'24615ee884c897d9d2ba09bb4d30da6bb1b15e685065962db5b02e76e4996488')
  with tarfile.open(archive,'r:bz2') as tf:
   for name,to in [('model.onnx','segmentation.onnx'),('LICENSE','LICENSE.pyannote')]:
    m=next(x for x in tf.getmembers() if x.isfile() and Path(x.name).name==name)
    with tf.extractfile(m) as a,(d/to).open('wb') as b:shutil.copyfileobj(a,b)
 check(d/'segmentation.onnx','220ad67ca923bef2fa91f2390c786097bf305bceb5e261d4af67b38e938e1079')
 download('https://raw.githubusercontent.com/modelscope/3D-Speaker/main/LICENSE',d/'LICENSE.3d-speaker')
 print('Verified offline model assets')
if __name__=='__main__':main()
