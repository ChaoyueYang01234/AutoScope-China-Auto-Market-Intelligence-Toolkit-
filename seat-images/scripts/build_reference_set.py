#!/usr/bin/env python3
"""Build seat reference folders from existing annotations.

No new human labeling: reuses existing row_position/viewpoint labels.
"""
import argparse, csv, shutil
from pathlib import Path

ROW_TO_LABEL = {
    '主驾': 'main-driver',
    '副驾': 'front-passenger',
    '二排': 'second-row',
    '三排': 'third-row',
}
SEAT_VIEWPOINTS = {'前排全览','前排3/4斜侧','主驾局部','副驾局部','二排全景','三排全景','尾门向前'}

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
                if row not in ROW_TO_LABEL or vp not in SEAT_VIEWPOINTS:
                    continue
                picid = (r.get('picid') or r.get('pic_id') or '').strip()
                if not picid or picid in seen:
                    continue
                matches = list(args.images_root.rglob(picid + '.jpg'))
                if not matches:
                    continue
                label = ROW_TO_LABEL[row]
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
        import json
        args.catalog.write_text(json.dumps(catalog, ensure_ascii=False, indent=2))
    from collections import Counter
    print('copied', len(catalog), 'references')
    print(Counter(x['label'] for x in catalog))
    print(Counter(x['viewpoint'] for x in catalog))

if __name__ == '__main__':
    main()
