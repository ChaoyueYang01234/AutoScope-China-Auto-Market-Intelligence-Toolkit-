#!/usr/bin/env python3
import argparse, json, os, re, numpy as np, onnxruntime as ort
from pathlib import Path
from PIL import Image

BASE = Path(__file__).resolve().parents[1]
MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)
IMG_EXT = ['.jpg', '.jpeg', '.png', '.webp']
PREPROCESS_VERSION = 'v1-256-224-center'
CN_SEAT = {'四': '4', '五': '5', '六': '6', '七': '7', '八': '8', '九': '9'}

def preprocess(path):
    img = Image.open(path).convert('RGB')
    w, h = img.size
    if w < h:
        nw, nh = 256, round(h * 256 / w)
    else:
        nh, nw = 256, round(w * 256 / h)
    img = img.resize((nw, nh), Image.Resampling.BICUBIC)
    left = (nw - 224) // 2; top = (nh - 224) // 2
    img = img.crop((left, top, left + 224, top + 224))
    a = np.asarray(img, dtype=np.float32) / 255.0
    a = (a - MEAN) / STD
    return np.transpose(a, (2, 0, 1))

def embed(paths, sess, batch_size=16):
    embs = []
    for i in range(0, len(paths), batch_size):
        batch = np.stack([preprocess(p) for p in paths[i:i+batch_size]])
        out = sess.run(None, {'pixel_values': batch})[0]
        cls = out[:, 0, :]
        cls = cls / np.maximum(np.linalg.norm(cls, axis=1, keepdims=True), 1e-12)
        embs.append(cls)
    return np.vstack(embs)

def load_tag_catalog(reference_dir):
    p = reference_dir / 'tag_catalog.json'
    if not p.exists():
        return {}
    data = json.loads(p.read_text())
    return data.get('labels', data) if isinstance(data, dict) else {}

def parse_seat_count(spec_name):
    if not spec_name:
        return None
    m = re.search(r'([4-9])\s*座', spec_name)
    if m:
        return m.group(1)
    m = re.search(r'([四五六七八九])\s*座', spec_name)
    if m:
        return CN_SEAT.get(m.group(1))
    return None

def is_applicable(meta, item, spec_seats=None):
    req = (meta or {}).get('requires') or {}
    allowed = req.get('seat_count_in')
    if not allowed:
        return True, None
    sid = str(item.get('specid'))
    seats = str(spec_seats[sid]) if (spec_seats and sid in spec_seats) else parse_seat_count(item.get('spec_name') or '')
    if seats is None:
        return None, 'seat_count_unknown'
    return (seats in [str(x) for x in allowed]), f'seat_count={seats}'

def load_cache(path, model):
    if path is None or not path.exists():
        return {}
    try:
        z = np.load(path, allow_pickle=False)
        meta = json.loads(str(z['meta'].item())) if 'meta' in z else {}
        if meta.get('model') != str(model) or meta.get('preprocess') != PREPROCESS_VERSION:
            return {}
        return {str(k): v.astype(np.float32) for k, v in zip(z['picids'].tolist(), z['embs'])}
    except Exception:
        return {}

def save_cache(path, cache, model):
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    keys = sorted(cache)
    if keys:
        embs = np.stack([cache[k] for k in keys])
        picids = np.array(keys)
    else:
        embs = np.zeros((0, 384), dtype=np.float32); picids = np.array([])
    meta = json.dumps({'model': str(model), 'preprocess': PREPROCESS_VERSION})
    np.savez_compressed(path, picids=picids, embs=embs, meta=np.array(meta))

VERDICT_TEXT = {
    'accepted': '通过',
    'needs_review': '需人工复核',
    'no_match': '无匹配',
    'not_applicable': '不适用（该车款无对应配置）',
}

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--manifest', type=Path, required=True)
    ap.add_argument('--images', type=Path, required=True)
    ap.add_argument('--reference-dir', type=Path, required=True)
    ap.add_argument('--out', type=Path, required=True)
    ap.add_argument('--model', type=Path, default=BASE/'models/dinov2-small/model_q4.onnx')
    ap.add_argument('--top-k', type=int, default=20)
    ap.add_argument('--label', action='append', help='Only query this label; repeatable')
    ap.add_argument('--spec-ids', default='', help='Comma-separated specid filter')
    ap.add_argument('--pool', choices=['mean', 'max'], default='mean')
    ap.add_argument('--min-score', type=float, default=None,
                    help='Override per-label auto-accept threshold')
    ap.add_argument('--review-min', type=float, default=None,
                    help='Override per-label review floor; below it => no_match')
    ap.add_argument('--min-margin', type=float, default=0.0,
                    help='Informational: top1-top2 margin below this sets ambiguous=true')
    ap.add_argument('--no-seat-filter', action='store_true',
                    help='Disable tag_catalog requires.seat_count_in filtering')
    ap.add_argument('--spec-seats', default='',
                    help='Comma-separated specid:seat_count overrides, e.g. 76536:6,77859:6')
    ap.add_argument('--cache', type=Path, default=None)
    ap.add_argument('--threads', type=int, default=int(os.environ.get('SEAT_EMBED_THREADS', '16')))
    ap.add_argument('--inter-threads', type=int, default=2)
    args = ap.parse_args()
    spec_seats = {}
    for pair in (args.spec_seats or '').split(','):
        if ':' in pair:
            k, v = pair.split(':', 1)
            spec_seats[k.strip()] = v.strip()

    manifest = json.loads(args.manifest.read_text())
    items = manifest.get('images', [])
    spec_ids = {s.strip() for s in args.spec_ids.split(',') if s.strip()}
    if spec_ids:
        items = [it for it in items if str(it.get('specid')) in spec_ids]
    valid_items = []
    for it in items:
        p = args.images / (str(it['picid']) + '.jpg')
        if p.exists():
            valid_items.append((it, p))
    if not valid_items:
        ap.error('no images matched manifest/spec-ids in --images')
    image_paths = [p for _, p in valid_items]
    picids = [str(it['picid']) for it, _ in valid_items]

    opts = ort.SessionOptions()
    opts.intra_op_num_threads = max(1, args.threads)
    opts.inter_op_num_threads = max(1, args.inter_threads)
    sess = ort.InferenceSession(str(args.model), sess_options=opts, providers=['CPUExecutionProvider'])

    cache = load_cache(args.cache, args.model)
    missing_idx = [i for i, pid in enumerate(picids) if pid not in cache]
    if missing_idx:
        new = embed([image_paths[i] for i in missing_idx], sess)
        for j, i in enumerate(missing_idx):
            cache[picids[i]] = new[j]
        save_cache(args.cache, cache, args.model)
    q = np.stack([cache[pid] for pid in picids])

    tag_meta = load_tag_catalog(args.reference_dir)
    labels = {}
    for sub in sorted([d for d in args.reference_dir.iterdir() if d.is_dir()]):
        if args.label and sub.name not in args.label:
            continue
        refs = sorted([p for p in sub.iterdir() if p.suffix.lower() in IMG_EXT])
        if not refs: continue
        e = embed(refs, sess)
        v = e.mean(axis=0); v = v / np.linalg.norm(v)
        labels[sub.name] = {'count': len(refs), 'vector': v, 'refs': e, 'paths': [str(p) for p in refs]}

    result = {'model': str(args.model), 'manifest': str(args.manifest), 'images': len(valid_items),
              'spec_ids': sorted(spec_ids) or None, 'pool': args.pool, 'labels': {}}
    for name, info in labels.items():
        meta = tag_meta.get(name, {})
        thresholds = {
            'min_score': args.min_score if args.min_score is not None else float(meta.get('min_score', 0.90)),
            'review_min': args.review_min if args.review_min is not None else float(meta.get('review_min', 0.85)),
        }
        # Applicability filter (seat-count prior from spec_name or --spec-seats)
        scoped = []
        unknown_seat_items = 0
        excluded = 0
        for idx, (it, _) in enumerate(valid_items):
            if args.no_seat_filter or not (meta.get('requires') or {}):
                scoped.append((idx, True)); continue
            ok, _why = is_applicable(meta, it, spec_seats)
            if ok is True:
                scoped.append((idx, True))
            elif ok is None:
                scoped.append((idx, False)); unknown_seat_items += 1
            else:
                excluded += 1
        base_out = {
            'reference_count': info['count'],
            'reference_files': [Path(p).name for p in info['paths']],
            'description': meta.get('description'),
            'dimensions': meta.get('dimensions'),
            'requires': meta.get('requires'),
            'thresholds': thresholds,
            'total_images': len(valid_items),
            'applicable_images': len(scoped),
            'excluded_images': excluded,
            'unknown_seat_images': unknown_seat_items,
        }
        if not scoped:
            result['labels'][name] = {**base_out, 'verdict': 'not_applicable',
                'verdict_text': VERDICT_TEXT['not_applicable'], 'reason': 'no images matching seat_count_in',
                'top1_score': None, 'margin': None, 'matched': False, 'ambiguous': False, 'top_k': []}
            print(f'{name}: NOT_APPLICABLE (seat filter left 0 of {len(valid_items)} images)', flush=True)
            continue

        qs = q[[i for i, _ in scoped]]
        if args.pool == 'max':
            sim = (qs @ info['refs'].T).max(axis=1)
        else:
            sim = qs @ info['vector']
        k = min(args.top_k, len(scoped))
        order = np.argsort(-sim)[:k]
        top = []
        for rank, oi in enumerate(order, 1):
            it = valid_items[scoped[oi][0]][0]
            top.append({'rank': rank, 'picid': it['picid'], 'spec_name': it.get('spec_name'),
                        'specid': it.get('specid'), 'gallery_order': it.get('gallery_order'),
                        'score': float(sim[oi])})
        top1 = float(sim[order[0]])
        top2 = float(sim[order[1]]) if k > 1 else 0.0
        margin = top1 - top2
        top_known_seat = scoped[order[0]][1]
        if top1 < thresholds['review_min']:
            verdict, reason = 'no_match', 'top1 below review_min'
        elif top1 < thresholds['min_score']:
            verdict, reason = 'needs_review', 'top1 between review_min and min_score'
        elif (meta.get('requires') or {}) and not args.no_seat_filter and not top_known_seat:
            verdict, reason = 'needs_review', 'top1 >= min_score but seat_count unknown'
        else:
            verdict, reason = 'accepted', 'top1 >= min_score'
        keep = top if verdict in ('accepted', 'needs_review') else []
        result['labels'][name] = {**base_out,
            'top1_score': top1, 'margin': margin,
            'matched': verdict == 'accepted',
            'ambiguous': bool(margin < args.min_margin),
            'verdict': verdict, 'verdict_text': VERDICT_TEXT[verdict], 'reason': reason,
            'top_k': keep,
            'rejected_top': [] if keep else [{'picid': x['picid'], 'score': round(x['score'], 4)} for x in top[:3]],
        }
        flag = '' if verdict == 'accepted' else f'  [{verdict.upper()}: {reason}]'
        print(name, 'top5:', [(x['picid'], round(x['score'], 3)) for x in top[:5]],
              f"margin={margin:.3f}{flag}", flush=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2))

if __name__ == '__main__':
    main()
