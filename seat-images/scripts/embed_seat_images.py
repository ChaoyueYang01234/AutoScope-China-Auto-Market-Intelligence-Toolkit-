#!/usr/bin/env python3
import json, os, numpy as np, onnxruntime as ort
from pathlib import Path
from PIL import Image

BASE = Path(__file__).resolve().parents[1]
MODEL = BASE/'models/dinov2-small/model_q4.onnx'
MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)

def preprocess(path):
    img = Image.open(path).convert('RGB')
    w, h = img.size
    if w < h:
        nw, nh = 256, round(h * 256 / w)
    else:
        nh, nw = 256, round(w * 256 / h)
    img = img.resize((nw, nh), Image.Resampling.BICUBIC)
    left = (nw - 224) // 2
    top = (nh - 224) // 2
    img = img.crop((left, top, left + 224, top + 224))
    a = np.asarray(img, dtype=np.float32) / 255.0
    a = (a - MEAN) / STD
    return np.transpose(a, (2, 0, 1))

def embed_images(paths, sess, batch_size=16):
    embs = []
    for i in range(0, len(paths), batch_size):
        batch = np.stack([preprocess(p) for p in paths[i:i+batch_size]])
        out = sess.run(None, {'pixel_values': batch})[0]
        cls = out[:, 0, :]
        cls = cls / np.maximum(np.linalg.norm(cls, axis=1, keepdims=True), 1e-12)
        embs.append(cls)
    return np.vstack(embs)

def main():
    refs = json.loads((BASE/'examples/aito-m9-ultimate/reference-main-driver.json').read_text())
    manifest = json.loads((BASE/'examples/aito-m9-ultimate/manifest-ultimate.json').read_text())
    ref_paths = sorted((BASE/'examples/references/main-driver').glob('*.jpg'))
    m9_items = manifest['images']
    m9_paths = [BASE/'examples/aito-m9-ultimate/images'/(str(x['picid']) + '.jpg') for x in m9_items]
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 16
    opts.inter_op_num_threads = 2
    sess = ort.InferenceSession(str(MODEL), sess_options=opts, providers=['CPUExecutionProvider'])
    ref_emb = embed_images(ref_paths, sess)
    m9_emb = embed_images(m9_paths, sess)
    ref_mean = ref_emb.mean(axis=0)
    ref_mean = ref_mean / np.linalg.norm(ref_mean)
    sim = m9_emb @ ref_mean
    sim_max = (m9_emb @ ref_emb.T).max(axis=1)
    order = np.argsort(-sim)
    order_max = np.argsort(-sim_max)
    ground_truth = set([13588323,13588322,13582589,13582588,13564617,13564616])
    ranks = {}
    for rank, idx in enumerate(order, 1):
        pid = m9_items[idx]['picid']
        if pid in ground_truth:
            ranks[pid] = rank
    ranks_max = {}
    for rank, idx in enumerate(order_max, 1):
        pid = m9_items[idx]['picid']
        if pid in ground_truth:
            ranks_max[pid] = rank
    result = {
        'model': 'Xenova/dinov2-small ONNX q4',
        'references': refs,
        'num_m9_images': len(m9_items),
        'ground_truth_ids': sorted(ground_truth),
        'ranks_mean': ranks,
        'ranks_max': ranks_max,
        'recall_at_10_mean': sum(1 for r in ranks.values() if r <= 10),
        'recall_at_20_mean': sum(1 for r in ranks.values() if r <= 20),
        'recall_at_50_mean': sum(1 for r in ranks.values() if r <= 50),
        'recall_at_10_max': sum(1 for r in ranks_max.values() if r <= 10),
        'recall_at_20_max': sum(1 for r in ranks_max.values() if r <= 20),
        'recall_at_50_max': sum(1 for r in ranks_max.values() if r <= 50),
        'top20_mean': [
            {'rank': i+1, 'picid': m9_items[idx]['picid'], 'spec_name': m9_items[idx]['spec_name'],
             'gallery_order': m9_items[idx]['gallery_order'], 'score': float(sim[idx])}
            for i, idx in enumerate(order[:20])
        ],
        'top20_max': [
            {'rank': i+1, 'picid': m9_items[idx]['picid'], 'spec_name': m9_items[idx]['spec_name'],
             'gallery_order': m9_items[idx]['gallery_order'], 'score': float(sim_max[idx])}
            for i, idx in enumerate(order_max[:20])
        ],
    }
    out = BASE/'examples/aito-m9-ultimate/embedding-ranking-dinov2-small.json'
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    print(json.dumps({k: result[k] for k in ['ranks_mean','ranks_max','recall_at_10_mean','recall_at_20_mean','recall_at_50_mean','recall_at_10_max','recall_at_20_max','recall_at_50_max']}, ensure_ascii=False, indent=2))
    print('top10 mean:', [(x['picid'], x['gallery_order'], round(x['score'],3)) for x in result['top20_mean'][:10]])

if __name__ == '__main__':
    main()
