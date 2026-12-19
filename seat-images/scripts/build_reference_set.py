#!/usr/bin/env python3
"""Build seat reference folders from existing annotations.

No new human labeling: reuses existing row_position/viewpoint labels.
Split third-row references into front-facing full view and tailgate/rear view.
"""
import argparse, csv, shutil, json
from pathlib import Path
from collections import Counter

def label_for(row, vp):
    if row == '主驾' and vp in {'前排全览', '前排3/4斜侧'}:
        return 'main-driver'
    if row == '副驾' and vp in {'前排全览', '前排3/4斜侧'}:
        return 'front-passenger'
    if row == '二排' and vp == '二排全景':
        return 'second-row'
    if row == '三排' and vp == '三排全景':
        return 'third-row-front'
    if row == '三排' and vp == '尾门向前':
        return 'third-row-rear'
    return None

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--annotations', nargs='+', required=True, type=Path)
    ap.add_argument('--images-root', required=True, type=Path)
    ap.add_argument('--out', required=True, type=Path)
    ap.add_argument('--catalog', type=Path, default=None)
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    catalog = []
    seen = set()
    for ann in args.annotations:
        with ann.open(encoding='utf-8-sig', newline='') as f:
            for r in csv.DictReader(f):
                row = (r.get('row_position') or '').strip()
                vp = (r.get('viewpoint') or '').strip()
                label = label_for(row, vp)
                if not label:
                    continue
                picid = (r.get('picid') or r.get('pic_id') or '').strip()
                if not picid or picid in seen:
                    continue
                matches = list(args.images_root.rglob(picid + '.jpg'))
                if not matches:
                    continue
                dest = args.out / label / (picid + '.jpg')
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(matches[0], dest)
                seen.add(picid)
                catalog.append({
                    'label': label, 'row_position': row, 'viewpoint': vp,
                    'picid': picid, 'spec_name': r.get('spec_name'),
                    'series_id': r.get('series_id'),
                    'file': str(dest.relative_to(args.out))
                })
    if args.catalog:
        args.catalog.write_text(json.dumps(catalog, ensure_ascii=False, indent=2))
    print('copied', len(catalog), 'references')
    print(Counter(x['label'] for x in catalog))
    print(Counter(x['viewpoint'] for x in catalog))

if __name__ == '__main__':
    main()
