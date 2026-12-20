#!/usr/bin/env python3
"""Batch seat retrieval across many vehicle series.

Targets file format (JSON list):
[
  {"name": "蔚来ES8 五座", "series_id": 4427, "spec_ids": [78270, 80065, 78436]},
  {"name": "问界M9", "series_id": 7207}
]

For each target: fetch gallery (unless cached/skip fetch) -> embedding with shared cache ->
ranking JSON -> optional Top-K original image download; final summary CSV/JSON.
Failures in one target are recorded and do not stop the batch.
"""
import argparse, csv, json, subprocess, sys, time, urllib.request
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]

def slugify(s):
    s = str(s).strip()
    return ''.join(ch if (ch.isalnum() or ch in '-_') else '-' for ch in s).strip('-') or 'target'

def run(cmd, ok_codes=(0,)):
    print('+', ' '.join(str(x) for x in cmd), flush=True)
    p = subprocess.run(cmd, text=True, capture_output=True)
    if p.returncode not in ok_codes:
        raise RuntimeError(f"command failed ({p.returncode}): {' '.join(str(x) for x in cmd)}\n{p.stdout[-2000:]}\n{p.stderr[-2000:]}")
    if p.stdout.strip():
        print(p.stdout.strip()[-2000:], flush=True)
    return p

def download(url, dest, timeout=20):
    if dest.exists() and dest.stat().st_size > 1000:
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0', 'Referer': 'https://car.autohome.com.cn/'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read()
    if len(data) < 1000:
        raise RuntimeError(f'small image response: {url}')
    dest.write_bytes(data)


def write_review_html(workdir, ranking, labels_filter=None):
    lines = ['<!doctype html><meta charset="utf-8"><title>Seat retrieval review</title>',
             '<style>body{font-family:sans-serif;margin:16px} h2{margin-top:24px}',
             '.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}',
             '.card{border:1px solid #ddd;padding:8px;border-radius:6px;font-size:13px}',
             '.card img{width:100%;height:auto;display:block} .score{color:#555}</style>',
             f'<h1>{workdir.name}</h1><p>images={ranking.get("images")}</p>']
    for label, info in ranking['labels'].items():
        if labels_filter and label not in labels_filter:
            continue
        verdict = info.get('verdict', 'accepted')
        top1 = info.get('top1_score')
        top1_txt = f'{top1:.3f}' if isinstance(top1, (int, float)) else 'N/A'
        color = {'accepted': '#0a7', 'needs_review': '#c80', 'no_match': '#c00', 'not_applicable': '#888'}.get(verdict, '#333')
        lines.append(f'<h2>{label} <span style="color:{color}">[{verdict}]</span> (refs={info.get("reference_count")}, top1={top1_txt}, margin={(info.get("margin") if info.get("margin") is not None else 0):.3f})</h2>')
        if verdict in ('no_match', 'not_applicable'):
            lines.append(f'<p style="color:{color}">{info.get("verdict_text", "")}：{info.get("reason", "")}</p>')
            continue
        lines.append('<div class="grid">')
        for x in info['top_k'][:9]:
            lines.append(f'<div class="card"><img src="images/{x["picid"]}.jpg" loading="lazy">'
                         f'<div>#{x["rank"]} picid={x["picid"]} <span class="score">score={x["score"]:.3f}</span></div>'
                         f'<div>{x.get("spec_name") or ""}</div></div>')
        lines.append('</div>')
    (workdir/'review.html').write_text('\n'.join(lines), encoding='utf-8')

def save_top_images(manifest_items, ranking, images_dir, out_dir, topk, labels_filter):
    man = {str(it['picid']): it for it in manifest_items}
    saved = []
    for label, info in ranking['labels'].items():
        if labels_filter and label not in labels_filter:
            continue
        if info.get('verdict') in ('no_match', 'not_applicable'):
            continue
        for x in info['top_k'][:topk]:
            it = man.get(str(x['picid'])) or {}
            url = it.get('original') or it.get('thumb')
            if not url:
                continue
            dest = out_dir / 'top' / label / f"{x['rank']:02d}_{x['picid']}.jpg"
            try:
                download(url, dest)
                saved.append({'label': label, 'rank': x['rank'], 'picid': x['picid'], 'path': str(dest)})
            except Exception as e:
                saved.append({'label': label, 'rank': x['rank'], 'picid': x['picid'], 'error': str(e)})
    return saved

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--targets', type=Path, help='JSON targets file')
    ap.add_argument('--series-ids', help='Comma-separated series ids (alternative to --targets)')
    ap.add_argument('--out-dir', type=Path, required=True)
    ap.add_argument('--reference-dir', type=Path, default=MODULE/'examples/references')
    ap.add_argument('--model', type=Path, default=MODULE/'models/dinov2-small/model_q4.onnx')
    ap.add_argument('--top-k', type=int, default=10)
    ap.add_argument('--label', action='append', help='Restrict to these labels; repeatable')
    ap.add_argument('--min-score', type=float, default=None, help='Override per-label accept threshold')
    ap.add_argument('--review-min', type=float, default=None, help='Override per-label review floor')
    ap.add_argument('--min-margin', type=float, default=0.0)
    ap.add_argument('--skip-fetch', action='store_true', help='Reuse existing gallery.json if present')
    ap.add_argument('--force-fetch', action='store_true', help='Refetch even if gallery.json exists')
    ap.add_argument('--save-topk', type=int, default=0, help='Download original images for top-N per label')
    ap.add_argument('--browserless', default=None)
    args = ap.parse_args()

    if args.targets:
        targets = json.loads(args.targets.read_text())
    elif args.series_ids:
        targets = [{'series_id': int(s), 'name': f'series-{s}'} for s in args.series_ids.split(',') if s.strip()]
    else:
        ap.error('provide --targets or --series-ids')
    args.out_dir.mkdir(parents=True, exist_ok=True)
    cache = args.out_dir / 'embedding-cache.npz'
    summary, errors = [], []

    for t in targets:
        series_id = int(t['series_id'])
        name = t.get('name') or f'series-{series_id}'
        spec_ids = [str(x) for x in t.get('spec_ids', [])]
        spec_seats = t.get('spec_seats') or {}
        labels = t.get('labels') or args.label or []
        workdir = args.out_dir / f"{series_id}-{slugify(name)}"
        workdir.mkdir(parents=True, exist_ok=True)
        manifest = workdir / 'gallery.json'
        images = workdir / 'images'
        ranking_out = workdir / 'ranking.json'
        started = time.time()
        try:
            if args.force_fetch or not manifest.exists():
                cmd = ['node', str(MODULE/'scripts/fetch_seat_images.mjs'),
                       '--series-id', str(series_id), '--out', str(manifest),
                       '--download-thumbnails', str(images)]
                if spec_ids:
                    cmd += ['--spec-ids', ','.join(spec_ids)]
                if args.browserless:
                    cmd += ['--browserless', args.browserless]
                # fetch exits 1 when some thumbnails fail; still usable if manifest was written
                run(cmd, ok_codes=(0, 1))
                if not manifest.exists():
                    raise RuntimeError(f'gallery manifest missing after fetch: {manifest}')
            elif not args.skip_fetch:
                print(f'reusing existing manifest {manifest}', flush=True)
            if not (workdir / 'images').exists():
                raise RuntimeError(f'images directory missing: {images}')
            cmd = [sys.executable, str(MODULE/'scripts/seat_embedding_query.py'),
                   '--manifest', str(manifest), '--images', str(images),
                   '--reference-dir', str(args.reference_dir), '--model', str(args.model),
                   '--out', str(ranking_out), '--top-k', str(args.top_k),
                   '--cache', str(cache),
                   '--min-margin', str(args.min_margin)]
            if args.min_score is not None:
                cmd += ['--min-score', str(args.min_score)]
            if args.review_min is not None:
                cmd += ['--review-min', str(args.review_min)]
            if spec_seats:
                cmd += ['--spec-seats', ','.join(f'{k}:{v}' for k, v in spec_seats.items())]
            if spec_ids:
                cmd += ['--spec-ids', ','.join(spec_ids)]
            for lab in labels:
                cmd += ['--label', lab]
            run(cmd)
            ranking = json.loads(ranking_out.read_text())
            write_review_html(workdir, ranking, labels)
            saved = []
            if args.save_topk > 0:
                manifest_items = json.loads(manifest.read_text()).get('images', [])
                saved = save_top_images(manifest_items, ranking, images, workdir, args.save_topk, labels)
            for label, info in ranking['labels'].items():
                top = info['top_k']
                verdict = info.get('verdict', 'accepted')
                summary.append({
                    'name': name, 'series_id': series_id,
                    'spec_ids': ';'.join(spec_ids),
                    'images': ranking.get('images'),
                    'label': label,
                    'reference_count': info.get('reference_count'),
                    'verdict': verdict,
                    'verdict_text': info.get('verdict_text', ''),
                    'reason': info.get('reason', ''),
                    'top1_picid': top[0]['picid'] if (top and verdict in ('accepted', 'needs_review')) else '',
                    'top1_score': round(info['top1_score'], 4) if info.get('top1_score') is not None else '',
                    'margin': round(info['margin'], 4) if info.get('margin') is not None else '',
                    'matched': info.get('matched'),
                    'ambiguous': info.get('ambiguous'),
                    'top5': ';'.join(str(x['picid']) for x in top[:5]) if verdict in ('accepted', 'needs_review') else '',
                    'elapsed_s': round(time.time() - started, 1),
                })
            print(f'[OK] {name} ({series_id}) images={ranking.get("images")} labels={len(ranking["labels"])} saved={len(saved)}', flush=True)
        except Exception as e:
            errors.append({'name': name, 'series_id': series_id, 'error': str(e)})
            print(f'[FAIL] {name} ({series_id}): {e}', flush=True)

    (args.out_dir/'batch-summary.json').write_text(json.dumps({'targets': targets, 'summary': summary, 'errors': errors}, ensure_ascii=False, indent=2))
    if summary:
        with (args.out_dir/'batch-summary.csv').open('w', newline='', encoding='utf-8-sig') as f:
            w = csv.DictWriter(f, fieldnames=list(summary[0].keys()))
            w.writeheader(); w.writerows(summary)
    print(f"done: targets={len(targets)} rows={len(summary)} errors={len(errors)} -> {args.out_dir}", flush=True)
    if errors:
        print('ERRORS:', json.dumps(errors, ensure_ascii=False), flush=True)

if __name__ == '__main__':
    main()
