#!/usr/bin/env python3
import argparse, json, numpy as np, onnxruntime as ort
from pathlib import Path
from PIL import Image

BASE = Path(__file__).resolve().parents[1]
MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)
IMG_EXT = ['.jpg', '.jpeg', '.png', '.webp']
PREPROCESS_VERSION = 'v1-256-224-center'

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
    ap.add_argument('--pool', choices=['mean', 'max'], default='mean',
                    help='Reference pooling: mean centroid or max similarity over references')
    ap.add_argument('--min-score', type=float, default=0.0,
                    help='Top-1 score threshold; below it the label is marked matched=false')
    ap.add_argument('--min-margin', type=float, default=0.0,
                    help='Minimum top1-top2 score gap; below it the label is marked ambiguous')
    ap.add_argument('--cache', type=Path, default=None,
                    help='Optional npz embedding cache keyed by picid (reused across labels/runs)')
    args = ap.parse_args()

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
    opts.intra_op_num_threads = 16
    opts.inter_op_num_threads = 2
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
              'spec_ids': sorted(spec_ids) or None,
              'pool': args.pool, 'min_score': args.min_score, 'min_margin': args.min_margin, 'labels': {}}
    for name, info in labels.items():
        if args.pool == 'max':
            sim = (q @ info['refs'].T).max(axis=1)
        else:
            sim = q @ info['vector']
        k = min(args.top_k, len(valid_items))
        order = np.argsort(-sim)[:k]
        top = []
        for rank, idx in enumerate(order, 1):
            it = valid_items[idx][0]
            top.append({'rank': rank, 'picid': it['picid'], 'spec_name': it.get('spec_name'),
                        'specid': it.get('specid'),
                        'gallery_order': it.get('gallery_order'), 'score': float(sim[idx])})
        top1 = float(sim[order[0]])
        top2 = float(sim[order[1]]) if k > 1 else 0.0
        margin = top1 - top2
        meta = tag_meta.get(name, {})
        result['labels'][name] = {
            'reference_count': info['count'],
            'reference_files': [Path(p).name for p in info['paths']],
            'description': meta.get('description'),
            'dimensions': meta.get('dimensions'),
            'top1_score': top1,
            'margin': margin,
            'matched': bool(top1 >= args.min_score),
            'ambiguous': bool(margin < args.min_margin),
            'top_k': top,
        }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    for name, info in result['labels'].items():
        flag = '' if info['matched'] and not info['ambiguous'] else '  [NO_MATCH/AMBIGUOUS]'
        print(name, 'top5:', [(x['picid'], round(x['score'], 3)) for x in info['top_k'][:5]],
              f"margin={info['margin']:.3f}{flag}")

if __name__ == '__main__':
    main()
