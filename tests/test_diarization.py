import unittest
from app.diarization import associate
from app.formats import to_txt,to_srt,to_md,to_vtt

class SpeakerTest(unittest.TestCase):
    def test_splits_preserving_text(self):
        r={'segments':[{'id':99,'start':0,'end':2,'text':' Hello there','words':[{'word':' Hello','start':0,'end':0.8},{'word':' there','start':1.1,'end':1.9}]}]}
        r=associate(r,[{'speaker':9,'start':0,'end':1},{'speaker':4,'start':1,'end':2}])
        self.assertEqual([x['speaker'] for x in r['segments']],['SPEAKER_01','SPEAKER_02'])
        self.assertEqual(''.join(x['text'] for x in r['segments']),' Hello there')
        r['speaker_labels']['SPEAKER_01']='Alex'
        self.assertIn('Alex: Hello',to_txt(r));self.assertIn('Alex:',to_srt(r));self.assertIn('Alex:',to_md(r));self.assertIn('Alex:',to_vtt(r))
    def test_unknown_overlap(self):
        r={'segments':[{'id':1,'start':1,'end':2,'text':' test','words':None}]}
        r=associate(r,[{'speaker':1,'start':0,'end':2},{'speaker':2,'start':0,'end':2}]);self.assertEqual(r['segments'][0]['speaker'],'UNKNOWN')
    def test_unmatched_text_preserved(self):
        r={'segments':[{'id':1,'start':0,'end':1,'text':' complete text','words':[{'word':' incomplete','start':0,'end':1}]}]}
        r=associate(r,[{'speaker':5,'start':0,'end':1}]);self.assertEqual(r['segments'][0]['text'],' complete text')
    def test_no_speech_spans(self):
        r=associate({'segments':[{'id':1,'start':0,'end':1,'text':'test'}]},[]);self.assertEqual(r['segments'][0]['speaker'],'UNKNOWN');self.assertEqual(r['speaker_count'],0)

if __name__=='__main__':unittest.main()
