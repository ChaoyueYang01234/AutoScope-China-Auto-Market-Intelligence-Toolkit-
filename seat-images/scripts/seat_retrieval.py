#!/usr/bin/env python3
"""One-command seat retrieval: fetch gallery (optional) -> embedding -> top-K."""
import argparse, json, subprocess, sys
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]

def run(cmd):
    print('+', ' '.join(str(x) for x in cmd))
    subprocess.run(cmd, check=True)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--series-id', help='AutoHome series_id (required unless --manifest/--images provided)')
    ap.add_argument('--manifest', type=Path, help='Existing gallery manifest JSON')
    ap.add_argument('--images', type=Path, help='Existing images directory')
    ap.add_argument('--out-dir', type=Path, default=None)
    ap.add_argument('--reference-dir', type=Path, default=MODULE/'examples/references')
    ap.add_argument('--model', type=Path, default=MODULE/'models/dinov2-small/model_q4.onnx')
    ap.add_argument('--top-k', type=int, default=10)
    ap.add_argument('--label', action='append', help='Only output this reference label; repeatable')
    ap.add_argument('--skip-fetch', action='store_true', help='Do not run fetch_seat_images.mjs')
    args = ap.parse_args()

    if args.manifest and args.images:
        manifest = args.manifest
        images = args.images
        out_dir = args.out_dir or manifest.parent
    else:
        if not args.series_id:
            ap.error('--series-id is required when --manifest/--images are not both provided')
        out_dir = args.out_dir or (MODULE/'work'/f"seat-retrieval-{args.series_id}")
        out_dir.mkdir(parents=True, exist_ok=True)
        manifest = out_dir/'gallery.json'
        images = out_dir/'images'
        if not args.skip_fetch or not manifest.exists():
            run(['node', str(MODULE/'scripts/fetch_seat_images.mjs'),
                 '--series-id', str(args.series_id),
                 '--out', str(manifest),
                 '--download-thumbnails', str(images)])
    out = out_dir/'embedding-ranking.json'
    cmd = [sys.executable, str(MODULE/'scripts/seat_embedding_query.py'),
           '--manifest', str(manifest), '--images', str(images),
           '--reference-dir', str(args.reference_dir),
           '--model', str(args.model), '--out', str(out), '--top-k', str(args.top_k)]
    run(cmd)
    result = json.loads(out.read_text())
    for label, info in result['labels'].items():
        if args.label and label not in args.label:
            continue
        print(f"\n[{label}] top{args.top_k}:")
        for x in info['top_k']:
            print(f"  {x['rank']:>2}  picid={x['picid']}  order={x.get('gallery_order')}  score={x['score']:.3f}  {x.get('spec_name') or ''}")

if __name__ == '__main__':
    main()
