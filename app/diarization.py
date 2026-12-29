"""Anonymous within-recording speaker turns, with no identity recognition."""
from bisect import bisect_right
from collections import defaultdict
from pathlib import Path
import logging
from .audio import decode_pcm

log = logging.getLogger(__name__)
UNKNOWN = 'UNKNOWN'


def label(result, speaker):
    if speaker is None:
        return ''
    return result.get('speaker_labels', {}).get(speaker, 'Не определён' if speaker == UNKNOWN else speaker)


def associate(result, turns):
    """Assign by measured overlap, split only when word timestamps preserve text."""
    turns = sorted([t for t in turns if t['end'] > t['start']], key=lambda t: (t['start'], t['end']))
    canonical = {}
    for t in turns:
        if t['speaker'] not in canonical:
            canonical[t['speaker']] = f'SPEAKER_{len(canonical)+1:02d}'
    spans = [(float(t['start']), float(t['end']), canonical[t['speaker']]) for t in turns]
    starts = [s for s, _, _ in spans]
    ends = []
    for _, e, _ in spans:
        ends.append(max(e, ends[-1] if ends else 0))

    def assign(start, end):
        start, end = float(start), max(float(end), float(start) + 0.02)
        scores = defaultdict(float)
        i = bisect_right(starts, end) - 1
        while i >= 0 and ends[i] > start:
            a, b, sp = spans[i]
            overlap = max(0, min(b, end) - max(a, start))
            if overlap:
                scores[sp] += overlap
            i -= 1
        ranked = sorted(scores.items(), key=lambda p: p[1], reverse=True)
        if not ranked or ranked[0][1] < min(0.03, (end-start)*0.25):
            return UNKNOWN
        if len(ranked) > 1 and ranked[1][1] >= ranked[0][1] * 0.85:
            return UNKNOWN
        return ranked[0][0]

    output = []
    for seg in result.get('segments', []):
        words = seg.get('words') or []
        norm = lambda s: ' '.join(s.split())
        if words and norm(''.join(w['word'] for w in words)) == norm(seg.get('text','')):
            groups = []
            for w in words:
                sp = assign(w['start'], w['end'])
                if not groups or groups[-1][0] != sp:
                    groups.append((sp, []))
                groups[-1][1].append(dict(w, speaker=sp))
            # Keep original content/timing if there is no split.
            if len(groups) == 1:
                output.append(dict(seg, speaker=groups[0][0], words=groups[0][1]))
            else:
                for sp, ww in groups:
                    output.append(dict(seg, speaker=sp, words=ww, start=ww[0]['start'], end=ww[-1]['end'], text=''.join(w['word'] for w in ww)))
        else:
            output.append(dict(seg, speaker=assign(seg['start'],seg['end'])))
    for i, seg in enumerate(output):
        seg['id'] = i
    result['segments'] = output
    result['speaker_labels'] = {sp:f'Спикер {i+1}' for i,sp in enumerate(canonical.values())}
    if any(s['speaker'] == UNKNOWN for s in output):
        result['speaker_labels'][UNKNOWN] = 'Не определён'
    result['speaker_count'] = len(canonical)
    result['speaker_turns'] = [{'start':a,'end':b,'speaker':s} for a,b,s in spans]
    result['diarization_status'] = 'done'
    return result


def diarize(media: Path, model_dir: Path, num_speakers: int, progress, canceled):
    import sherpa_onnx as sh
    cfg = sh.OfflineSpeakerDiarizationConfig(
        segmentation=sh.OfflineSpeakerSegmentationModelConfig(
            pyannote=sh.OfflineSpeakerSegmentationPyannoteModelConfig(model=str(model_dir/'segmentation.onnx'),window_shift_ratio=0.1),num_threads=2),
        embedding=sh.SpeakerEmbeddingExtractorConfig(model=str(model_dir/'embedding.onnx'),num_threads=2),
        clustering=sh.FastClusteringConfig(num_clusters=num_speakers or -1,threshold=0.5),
        min_duration_on=0.3,min_duration_off=0.5)
    if not cfg.validate():
        raise RuntimeError('Модели разделения спикеров отсутствуют или несовместимы')
    sd = sh.OfflineSpeakerDiarization(cfg)
    samples = decode_pcm(media)
    def cb(done,total):
        if total: progress(done/total)
        return int(canceled())
    if canceled(): return []
    res=sd.process(samples,cb)
    return [{'start':s.start,'end':s.end,'speaker':s.speaker} for s in res.sort_by_start_time()]
