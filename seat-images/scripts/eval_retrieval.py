#!/usr/bin/env python3
"""Run regression cases against the retrieval pipeline and report verdict hit rates.

Cases JSON:
{"cases": [
  {"name": "ES8 六座 第三排正面", "manifest": "work/es8-test/manifest-es8-top.json",
   "images": "work/es8-test/images", "spec_ids": ["79793"], "label": "third-row-front",
   "expected_top1_any": [13706667], "expected_topk_any": [13706667], "top_k": 5},
  {"name": "ES8 五座 无第三排", "manifest": "work/es8-5seat-test/manifest-5seat.json",
   "images": "work/es8-5seat-test/images", "label": "third-row-front",
   "expect_verdict": "not_applicable"}
]}
Expected verdict values: accepted / needs_review / no_match / not_applicable.
Optional per-case min_score / review_min override catalog thresholds (for testing rejection).
"""
import argparse, json, subprocess, sys
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--cases', type=Path, required=True)
    ap.add_argument('--reference-dir', type=Path, default=MODULE/'examples/references')
    ap.add_argument('--model', type=Path, default=MODULE/'models/dinov2-small/model_q4.onnx')
    ap.add_argument('--out', type=Path, default=None)
    args = ap.parse_args()
    data = json.loads(args.cases.read_text())
    cases = data['cases'] if isinstance(data, dict) else data
    out_dir = MODULE/'work'/'eval'
    out_dir.mkdir(parents=True, exist_ok=True)
    cache = out_dir/'embedding-cache.npz'
    results = []
    for c in cases:
        manifest = (MODULE/c['manifest']) if not Path(c['manifest']).is_absolute() else Path(c['manifest'])
        images = (MODULE/c['images']) if not Path(c['images']).is_absolute() else Path(c['images'])
        label = c['label']
        out_json = out_dir / (c['name'].replace(' ', '_') + '.json')
        cmd = [sys.executable, str(MODULE/'scripts/seat_embedding_query.py'),
               '--manifest', str(manifest), '--images', str(images),
               '--reference-dir', str(args.reference_dir), '--model', str(args.model),
               '--out', str(out_json), '--top-k', str(c.get('top_k', 5)), '--label', label,
               '--cache', str(cache)]
        if c.get('spec_ids'):
            cmd += ['--spec-ids', ','.join(str(x) for x in c['spec_ids'])]
        if c.get('min_score') is not None:
            cmd += ['--min-score', str(c['min_score'])]
        if c.get('review_min') is not None:
            cmd += ['--review-min', str(c['review_min'])]
        p = subprocess.run(cmd, text=True, capture_output=True)
        if p.returncode != 0:
            results.append({'name': c['name'], 'label': label, 'passed': False, 'error': p.stderr[-1000:] or p.stdout[-1000:]})
            print('FAIL', c['name'], 'error', flush=True)
            continue
        r = json.loads(out_json.read_text())
        info = r['labels'][label]
        top = [int(x['picid']) for x in info['top_k']]
        exp1 = [int(x) for x in c.get('expected_top1_any', [])]
        expk = [int(x) for x in c.get('expected_topk_any', [])]
        expv = c.get('expect_verdict')
        ok = True
        if expv and info['verdict'] != expv:
            ok = False
        if exp1 and not (bool(top) and top[0] in exp1):
            ok = False
        if expk and not any(x in expk for x in top):
            ok = False
        results.append({'name': c['name'], 'label': label, 'verdict': info['verdict'],
                        'top1_picid': top[0] if top else None,
                        'top_k_picids': top, 'top1_score': info.get('top1_score'),
                        'passed': ok})
        print(('PASS' if ok else 'FAIL'), c['name'], label, info['verdict'], top, flush=True)
    passed = sum(1 for r in results if r.get('passed'))
    summary = {'total': len(results), 'passed': passed, 'results': results}
    target = args.out or (out_dir/'eval-summary.json')
    target.write_text(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"[eval] {passed}/{len(results)} passed -> {target}")
    sys.exit(0 if passed == len(results) else 1)

if __name__ == '__main__':
    main()
