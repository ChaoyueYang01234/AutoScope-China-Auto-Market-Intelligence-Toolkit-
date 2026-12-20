#!/usr/bin/env python3
"""Validate the reference set: folder-per-label layout, tag catalog entries, image readability, duplicates."""
import argparse, hashlib, json, sys
from pathlib import Path
from PIL import Image

IMG_EXT = ['.jpg', '.jpeg', '.png', '.webp']
LABEL_DIM_KEYS = {'row', 'position', 'view', 'state', 'component'}

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--reference-dir', type=Path, default=Path(__file__).resolve().parents[1]/'examples/references')
    args = ap.parse_args()
    ref_dir = args.reference_dir
    errors, warnings = [], []
    tag_path = ref_dir/'tag_catalog.json'
    tags = {}
    if tag_path.exists():
        data = json.loads(tag_path.read_text())
        tags = data.get('labels', data)
    else:
        warnings.append('tag_catalog.json not found; labels have no metadata')

    seen_hash = {}
    total = 0
    for sub in sorted([d for d in ref_dir.iterdir() if d.is_dir()]):
        refs = sorted([p for p in sub.iterdir() if p.suffix.lower() in IMG_EXT])
        if not refs:
            errors.append(f'{sub.name}: empty reference folder')
            continue
        if sub.name not in tags:
            warnings.append(f'{sub.name}: no entry in tag_catalog.json')
        else:
            dims = tags[sub.name].get('dimensions') or {}
            if not dims:
                warnings.append(f'{sub.name}: dimensions missing')
            unknown = set(dims) - LABEL_DIM_KEYS
            if unknown:
                warnings.append(f'{sub.name}: unknown dimension keys {sorted(unknown)}')
        for p in refs:
            total += 1
            try:
                with Image.open(p) as im:
                    im.verify()
            except Exception as e:
                errors.append(f'{p}: unreadable image ({e})')
                continue
            h = hashlib.sha256(p.read_bytes()).hexdigest()
            if h in seen_hash:
                warnings.append(f'{p.name} duplicates {seen_hash[h]}')
            else:
                seen_hash[h] = str(p.relative_to(ref_dir))
        print(f'{sub.name}: {len(refs)} refs')
    print(f'total references: {total}')
    for w in warnings:
        print(f'WARN: {w}')
    for e in errors:
        print(f'ERROR: {e}')
    sys.exit(1 if errors else 0)

if __name__ == '__main__':
    main()
