import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
import numpy as np
from app import audio

@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'ffmpeg required')
class AudioTest(unittest.TestCase):
    def test_lossless_after_normalization(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            src = p/'stereo.wav'
            subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','sine=frequency=440:sample_rate=48000:duration=2','-ac','2',str(src)],check=True)
            wav,flac=p/'normalized.wav',p/'normalized.flac'
            self.assertAlmostEqual(audio.to_wav(src,wav),audio.to_flac(src,flac),places=3)
            np.testing.assert_array_equal(audio.decode_pcm(wav),audio.decode_pcm(flac))
            self.assertLess(flac.stat().st_size,wav.stat().st_size)
    def test_video_audio_only(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d); src=p/'video.mp4'; flac=p/'audio.flac'
            subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=size=320x240:rate=25:duration=2','-f','lavfi','-i','sine=frequency=440:duration=2','-c:v','mpeg4','-c:a','aac','-shortest',str(src)],check=True)
            self.assertAlmostEqual(audio.to_flac(src,flac),2,places=1)
            self.assertLess(flac.stat().st_size,src.stat().st_size)
            streams=subprocess.check_output(['ffprobe','-v','error','-show_entries','stream=codec_type','-of','csv=p=0',str(flac)],text=True).strip()
            self.assertEqual(streams,'audio')
    def test_enhancement_preserves_duration_and_boosts_quiet_signal(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d); src=p/'quiet.flac'; enhanced=p/'enhanced.flac'
            subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','sine=frequency=440:sample_rate=16000:duration=5','-af','volume=0.1','-c:a','flac',str(src)],check=True)
            self.assertAlmostEqual(audio.enhance_speech(src,enhanced),audio.probe_duration(src),places=1)
            a,b=audio.decode_pcm(src),audio.decode_pcm(enhanced)
            self.assertLessEqual(abs(len(a)-len(b)),32)
            self.assertGreater(np.sqrt(np.mean(b**2)),np.sqrt(np.mean(a**2)))
            self.assertLess(np.max(np.abs(b)),0.99)
