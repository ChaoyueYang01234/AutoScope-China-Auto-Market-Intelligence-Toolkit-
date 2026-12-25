#!/usr/bin/env python3
"""Batch seat retrieval across many vehicle series (robust parallel mode).

Targets file format (JSON list, or {"targets": [...]}):
[
  {"name": "蔚来ES8 五座", "series_id": 4427, "spec_ids": [78270, 80065, 78436]},
  {"name": "理想L9", "series_id": 6576, "spec_seats": {"76536": 6, "77859": 6}},
  {"name": "问界M9", "series_id": 7207, "labels": ["third-row-front"]}
]

Features:
- parallel target workers (--workers) with per-target timeout, fetch retries and isolated errors;
- per-target embedding cache (no cross-process race) + --resume for interrupted batches;
- incremental batch-summary.json / .csv after every completed target (atomic writes);
- per-target status.json, fetch.log, query.log for debugging;
- Top-K original image download + review.html per target.
"""
import argparse, csv, json, os, shutil, signal, subprocess, sys, threading, time, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
PRINT_LOCK = threading.Lock()

def log(msg):
    with PRINT_LOCK:
        print(msg, flush=True)

def slugify(s):
    s = str(s).strip()
    return ''.join(ch if (ch.isalnum() or ch in '-_') else '-' for ch in s).strip('-') or 'target'

def atomic_write_text(path, text):
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(text, encoding='utf-8')
    os.replace(tmp, path)

def atomic_write_json(path, data):
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + '\n')

def run(cmd, timeout=None, ok_codes=(0,), env=None, log_path=None):
    cmd = [str(x) for x in cmd]
    log('+ ' + ' '.join(cmd))
    full_env = os.environ.copy()
    if env:
        full_env.update({str(k): str(v) for k, v in env.items()})
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, env=full_env, start_new_session=True)
    timed_out = False
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except Exception:
            proc.kill()
        stdout, stderr = proc.communicate()
    out = (stdout or '') + (('\n--- stderr ---\n' + stderr) if stderr and stderr.strip() else '')
    if log_path:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open('a', encoding='utf-8') as f:
            f.write(f"\n$ {' '.join(cmd)}\n{out}\n")
    if timed_out:
        raise RuntimeError(f'command timed out after {timeout}s: {cmd[0]} ...')
    if proc.returncode not in ok_codes:
        raise RuntimeError(f"command failed ({proc.returncode}): {' '.join(cmd)}\n{out[-2500:]}")
    return proc.returncode, out

def download(url, dest, timeout=20):
    if dest.exists() and dest.stat().st_size > 1000:
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0', 'Referer': 'https://car.autohome.com.cn/'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read()
    if len(data) < 1000:
        raise RuntimeError(f'small image response: {url}')
    dest.write_bytes(data)
    return True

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
        margin = info.get('margin')
        margin_txt = f'{margin:.3f}' if isinstance(margin, (int, float)) else 'N/A'
        lines.append(f'<h2>{label} <span style="color:{color}">[{verdict}]</span> (refs={info.get("reference_count")}, top1={top1_txt}, margin={margin_txt})</h2>')
        if verdict in ('no_match', 'not_applicable'):
            lines.append(f'<p style="color:{color}">{info.get("verdict_text", "")}：{info.get("reason", "")}</p>')
            continue
        lines.append('<div class="grid">')
        for x in info['top_k'][:9]:
            lines.append(f'<div class="card"><img src="images/{x["picid"]}.jpg" loading="lazy">'
                         f'<div>#{x["rank"]} picid={x["picid"]} <span class="score">score={x["score"]:.3f}</span></div>'
                         f'<div>{x.get("spec_name") or ""}</div></div>')
        lines.append('</div>')
    atomic_write_text(workdir/'review.html', '\n'.join(lines))

def save_top_images(manifest_items, ranking, out_dir, topk, labels_filter):
    man = {str(it['picid']): it for it in manifest_items}
    tasks = []
    for label, info in ranking['labels'].items():
        if labels_filter and label not in labels_filter:
            continue
        if info.get('verdict') in ('no_match', 'not_applicable'):
            continue
        for x in info['top_k'][:topk]:
            it = man.get(str(x['picid'])) or {}
            url = it.get('original') or it.get('thumb')
            if url:
                tasks.append((label, x, url, out_dir / 'top' / label / f"{x['rank']:02d}_{x['picid']}.jpg"))
    saved = []
    if not tasks:
        return saved
    def worker(task):
        label, x, url, dest = task
        try:
            download(url, dest)
            return {'label': label, 'rank': x['rank'], 'picid': x['picid'], 'path': str(dest)}
        except Exception as e:
            return {'label': label, 'rank': x['rank'], 'picid': x['picid'], 'error': str(e)}
    with ThreadPoolExecutor(max_workers=min(4, len(tasks))) as ex:
        saved = list(ex.map(worker, tasks))
    return saved

def rows_from_ranking(name, series_id, spec_ids, ranking, elapsed):
    rows = []
    for label, info in ranking['labels'].items():
        top = info.get('top_k', [])
        verdict = info.get('verdict', 'accepted')
        rows.append({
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
            'elapsed_s': round(elapsed, 1),
        })
    return rows

def set_status(workdir, **kw):
    path = workdir/'status.json'
    data = {}
    if path.exists():
        try:
            data = json.loads(path.read_text())
        except Exception:
            data = {}
    data.update(kw)
    data['updated_at'] = time.strftime('%Y-%m-%d %H:%M:%S')
    atomic_write_json(path, data)

def process_target(t, args, out_dir):
    series_id = t.get('series_id')
    name = t.get('name') or f'series-{series_id}'
    spec_ids = [str(x) for x in t.get('spec_ids', [])]
    spec_seats = t.get('spec_seats') or {}
    labels = t.get('labels') or args.label or []
    workdir = out_dir / f"{series_id}-{slugify(name)}"
    workdir.mkdir(parents=True, exist_ok=True)
    manifest = workdir/'gallery.json'
    images = workdir/'images'
    ranking_out = workdir/'ranking.json'
    started = time.time()
    prefix = f'[{series_id} {name}]'
    log(f'{prefix} start')
    set_status(workdir, series_id=series_id, name=name, state='running', stage='init', started_at=time.strftime('%Y-%m-%d %H:%M:%S'), error=None)

    if args.resume and ranking_out.exists() and not args.force_fetch:
        try:
            ranking = json.loads(ranking_out.read_text())
            if ranking.get('labels'):
                rows = rows_from_ranking(name, series_id, spec_ids, ranking, 0)
                log(f'{prefix} resume: skipped (ranking exists, rows={len(rows)})')
                set_status(workdir, state='ok', stage='resumed', elapsed_s=0)
                return {'ok': True, 'rows': rows, 'error': None, 'elapsed_s': 0, 'skipped': True}
        except Exception:
            pass

    try:
        if args.force_fetch or not manifest.exists():
            set_status(workdir, stage='fetch')
            fetch_cmd = ['node', str(MODULE/'scripts/fetch_seat_images.mjs'),
                         '--series-id', str(series_id), '--out', str(manifest),
                         '--download-thumbnails', str(images),
                         '--concurrency', str(args.fetch_concurrency),
                         '--page-concurrency', str(args.fetch_page_concurrency)]
            if spec_ids:
                fetch_cmd += ['--spec-ids', ','.join(spec_ids)]
            if args.browserless:
                fetch_cmd += ['--browserless', args.browserless]
            last_err = None
            for attempt in range(1, args.fetch_retries + 2):
                try:
                    # fetch exits 1 when some thumbnails fail; still usable if manifest was written
                    rc, out = run(fetch_cmd, timeout=args.fetch_timeout, ok_codes=(0, 1), log_path=workdir/'fetch.log')
                    if not manifest.exists():
                        raise RuntimeError('gallery manifest missing after fetch')
                    if attempt > 1:
                        log(f'{prefix} fetch succeeded on attempt {attempt}')
                    break
                except Exception as e:
                    last_err = e
                    if attempt <= args.fetch_retries:
                        log(f'{prefix} fetch attempt {attempt} failed: {e}; retrying')
                        time.sleep(2)
            else:
                raise last_err or RuntimeError('fetch failed')
        elif not args.skip_fetch:
            log(f'{prefix} reusing existing manifest')
        if not manifest.exists():
            raise RuntimeError(f'gallery manifest missing: {manifest}')
        try:
            manifest_doc = json.loads(manifest.read_text())
            n_items = len(manifest_doc.get('images', []))
            if n_items == 0:
                raise RuntimeError('manifest has 0 images')
        except json.JSONDecodeError as e:
            raise RuntimeError(f'invalid manifest JSON: {e}')
        if not images.exists():
            raise RuntimeError(f'images directory missing: {images}')

        set_status(workdir, stage='embed')
        cache = workdir/'embedding-cache.npz'
        cmd = [sys.executable, str(MODULE/'scripts/seat_embedding_query.py'),
               '--manifest', str(manifest), '--images', str(images),
               '--reference-dir', str(args.reference_dir), '--model', str(args.model),
               '--out', str(ranking_out), '--top-k', str(args.top_k),
               '--cache', str(cache),
               '--min-margin', str(args.min_margin),
               '--threads', str(args.embed_threads)]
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
        run(cmd, timeout=args.query_timeout, ok_codes=(0,), log_path=workdir/'query.log')
        ranking = json.loads(ranking_out.read_text())
        write_review_html(workdir, ranking, labels)

        set_status(workdir, stage='top-images')
        saved = []
        if args.save_topk > 0:
            manifest_items = json.loads(manifest.read_text()).get('images', [])
            saved = save_top_images(manifest_items, ranking, workdir, args.save_topk, labels)
        elapsed = time.time() - started
        rows = rows_from_ranking(name, series_id, spec_ids, ranking, elapsed)
        set_status(workdir, state='ok', stage='done', images=ranking.get('images'), saved=len(saved), elapsed_s=round(elapsed, 1))
        log(f'{prefix} OK images={ranking.get("images")} labels={len(ranking["labels"])} saved={len(saved)} elapsed={elapsed:.1f}s')
        return {'ok': True, 'rows': rows, 'error': None, 'elapsed_s': elapsed, 'skipped': False}
    except Exception as e:
        elapsed = time.time() - started
        set_status(workdir, state='failed', error=str(e), elapsed_s=round(elapsed, 1))
        log(f'{prefix} FAIL after {elapsed:.1f}s: {e}')
        return {'ok': False, 'rows': [], 'error': str(e), 'elapsed_s': elapsed, 'skipped': False}

def load_targets(args):
    if args.targets:
        raw = json.loads(args.targets.read_text())
        if isinstance(raw, dict) and 'targets' in raw:
            raw = raw['targets']
        if not isinstance(raw, list):
            raise SystemExit('targets JSON must be a list or {"targets": [...]}')
        return raw
    if args.series_ids:
        return [{'series_id': s.strip(), 'name': f'series-{s.strip()}'}
                for s in args.series_ids.split(',') if s.strip()]
    raise SystemExit('provide --targets or --series-ids')

def validate_targets(raw):
    valid, errors = [], []
    seen = set()
    for i, t in enumerate(raw):
        if not isinstance(t, dict):
            errors.append({'target_index': i, 'error': 'target must be an object'})
            continue
        sid = str(t.get('series_id', '')).strip()
        if not sid.isdigit():
            errors.append({'target_index': i, 'name': t.get('name'), 'series_id': t.get('series_id'),
                           'error': 'series_id must be numeric'})
            continue
        t = dict(t); t['series_id'] = int(sid)
        key = (t['series_id'], tuple(str(x) for x in t.get('spec_ids', [])))
        if key in seen:
            log(f"[skip] duplicate target series={t['series_id']} spec_ids={key[1]}")
            continue
        seen.add(key)
        valid.append(t)
    return valid, errors

def write_summary(out_dir, targets, summary, errors, finished=False):
    payload = {'targets': targets, 'summary': summary, 'errors': errors,
               'finished': finished, 'updated_at': time.strftime('%Y-%m-%d %H:%M:%S')}
    atomic_write_json(out_dir/'batch-summary.json', payload)
    if summary:
        tmp = out_dir/'batch-summary.csv.tmp'
        with tmp.open('w', newline='', encoding='utf-8-sig') as f:
            w = csv.DictWriter(f, fieldnames=list(summary[0].keys()))
            w.writeheader(); w.writerows(summary)
        os.replace(tmp, out_dir/'batch-summary.csv')

def main():
    ap = argparse.ArgumentParser(description='Robust batch seat retrieval across many vehicle series')
    ap.add_argument('--targets', type=Path, help='JSON targets file (list or {"targets": [...]}) or CSV-like series list')
    ap.add_argument('--series-ids', help='Comma-separated series ids (alternative to --targets)')
    ap.add_argument('--out-dir', type=Path, required=True)
    ap.add_argument('--workers', type=int, default=2, help='Parallel targets (default 2)')
    ap.add_argument('--resume', action='store_true', help='Skip targets that already have ranking.json')
    ap.add_argument('--reference-dir', type=Path, default=MODULE/'examples/references')
    ap.add_argument('--model', type=Path, default=MODULE/'models/dinov2-small/model_q4.onnx')
    ap.add_argument('--top-k', type=int, default=10)
    ap.add_argument('--label', action='append', help='Restrict to these labels; repeatable')
    ap.add_argument('--min-score', type=float, default=None, help='Override per-label accept threshold')
    ap.add_argument('--review-min', type=float, default=None, help='Override per-label review floor')
    ap.add_argument('--min-margin', type=float, default=0.0)
    ap.add_argument('--skip-fetch', action='store_true', help='Reuse existing gallery.json if present')
    ap.add_argument('--force-fetch', action='store_true', help='Refetch even if gallery.json exists')
    ap.add_argument('--fetch-retries', type=int, default=1, help='Additional fetch attempts after failure')
    ap.add_argument('--fetch-timeout', type=int, default=900, help='Per-fetch timeout seconds')
    ap.add_argument('--query-timeout', type=int, default=600, help='Per-query timeout seconds')
    ap.add_argument('--fetch-concurrency', type=int, default=8)
    ap.add_argument('--fetch-page-concurrency', type=int, default=2)
    ap.add_argument('--embed-threads', type=int, default=8, help='ONNX threads per target worker')
    ap.add_argument('--save-topk', type=int, default=0, help='Download original images for top-N per label')
    ap.add_argument('--browserless', default=None)
    args = ap.parse_args()

    raw_targets = load_targets(args)
    targets, errors = validate_targets(raw_targets)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    summary = []
    write_summary(args.out_dir, raw_targets, summary, errors, finished=False)
    log(f'batch: {len(targets)} valid targets, {len(errors)} invalid, workers={args.workers} -> {args.out_dir}')

    results = []
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as ex:
        future_map = {ex.submit(process_target, t, args, args.out_dir): t for t in targets}
        for fut in as_completed(future_map):
            t = future_map[fut]
            try:
                res = fut.result()
            except Exception as e:
                res = {'ok': False, 'rows': [], 'error': str(e), 'elapsed_s': 0, 'skipped': False}
            results.append((t, res))
            if res['ok']:
                summary.extend(res['rows'])
            else:
                errors.append({'name': t.get('name'), 'series_id': t.get('series_id'), 'error': res.get('error')})
            # keep deterministic-ish order: sort summary by target order then label
            order = {t['series_id']: i for i, t in enumerate(targets)}
            summary.sort(key=lambda r: (order.get(r['series_id'], 999), r['label']))
            write_summary(args.out_dir, raw_targets, summary, errors, finished=False)

    write_summary(args.out_dir, raw_targets, summary, errors, finished=True)
    ok_targets = sum(1 for _, r in results if r['ok'])
    skipped = sum(1 for _, r in results if r.get('skipped'))
    log(f"done: targets={len(targets)} ok={ok_targets} skipped={skipped} rows={len(summary)} errors={len(errors)} -> {args.out_dir}")
    if errors:
        log('ERRORS: ' + json.dumps(errors, ensure_ascii=False))
    sys.exit(0 if not errors else 1)

if __name__ == '__main__':
    main()
