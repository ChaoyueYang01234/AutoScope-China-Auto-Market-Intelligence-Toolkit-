#!/usr/bin/env python3
"""
autohome-tracker 全库配置表刷新器 (in-place, 可定时运行)

对指定文件存储「用户指定存储目录/」下每个车系文件夹做一次数据刷新:
  定位 series_id → 抓配置 → 抓证件照 → 生成 xlsx → 校验 → **原地覆盖**云盘配置表
  (保留 file_token 与文件名, 链接不变) → 同步证件照清单与新增证件照

关键约束(2026-11-20 实测踩坑):
  * `drive +upload --file-token` **必须同时带 --name**, 否则云端文件名会变成
    local basename(配置表会被改名成 <folder_token>.xlsx)。
  * 改名接口有频率限制 → 串行 + 退避重试。
  * 证件照必须显式传 --image-dir, 否则「车型证件照」sheet 整片空白但仍 exit 0。

用法:
    python3 refresh_library.py                          # 按预算刷新一轮
    python3 refresh_library.py --limit 10               # 只刷 10 个
    python3 refresh_library.py --budget-minutes 30      # 单轮时间预算(默认 35)
    python3 refresh_library.py --dry-run                # 只出计划, 不动云盘
    python3 refresh_library.py --refresh-inventory       # 强制重建云盘清单

状态文件默认 应用数据目录/.cache/autohome_refresh/state.json
(记录每个车系上次成功刷新时间, 供定时任务按「最旧优先」滚动刷新)
"""
import argparse
import concurrent.futures
import json
import os
import re
import subprocess
import sys
import time

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
import paths  # noqa: E402  v-portable: 缓存/审计目录可移植解析
SKILL_DIR = os.path.dirname(SCRIPT_DIR)
WORK = '/tmp/autohome-refresh/work'   # storage-cli --file 只允许 cwd / /tmp / ~/files
IMGDIR = '/tmp/autohome-refresh/img'
STATE = os.path.join(paths.cache_dir(), 'autohome_refresh', 'state.json')
DEFAULT_PARENT = os.environ.get('AUTOHOME_PARENT_FOLDER_TOKEN', '')
SKIP_FOLDERS = {'_series_ledger', '未来开发', 'reports'}

for d in (WORK, IMGDIR, os.path.dirname(STATE)):
    os.makedirs(d, exist_ok=True)


def log(m):
    print(m, flush=True)


def sh(cmd, timeout=900):
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout, p.stderr


def sh_retry(cmd, tries=3, base=3, timeout=300):
    last = ''
    for t in range(tries):
        rc, so, se = sh(cmd, timeout=timeout)
        if rc == 0:
            return 0, so, se
        last = (se or so).strip()
        try:
            j = json.loads(last)
            last = f"{j.get('error', {}).get('code', '')} {j.get('error', {}).get('message', '')}".strip()
        except Exception:
            pass
        time.sleep(base * (t + 1))
    return 1, '', last


def load_state():
    if os.path.exists(STATE):
        try:
            return json.load(open(STATE, encoding='utf-8'))
        except Exception:
            pass
    return {'inventory': {}, 'series': {}, 'runs': []}


def save_state(st):
    tmp = STATE + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(st, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE)


def build_inventory(parent):
    """列出父目录下每个子文件夹及其中的配置表/证件照/清单"""
    rc, so, se = sh(['storage-cli', 'drive', 'files', 'list', '--as', 'user',
                     '--folder-token', parent, '--page-all', '--page-size', '200',
                     '--format', 'json'], timeout=300)
    if rc != 0:
        log(f'[清单] 列父目录失败: {se.strip()[:160]}')
        return {}
    folders = [f for f in (json.loads(so).get('data', {}).get('files') or [])
               if f.get('type') == 'folder']
    inv = {}
    for i, f in enumerate(folders, 1):
        if f.get('name') in SKIP_FOLDERS:
            continue
        rc2, so2, se2 = sh(['storage-cli', 'drive', 'files', 'list', '--as', 'user',
                            '--folder-token', f['token'], '--page-all', '--page-size', '200',
                            '--format', 'json'], timeout=180)
        files = []
        if rc2 == 0:
            files = json.loads(so2).get('data', {}).get('files') or []
        xlsx = next((x for x in files if x.get('name', '').endswith('.xlsx')), None)
        if not xlsx:
            continue
        man = next((x for x in files if x.get('name', '').endswith('.json')), None)
        inv[f['token']] = {
            'token': f['token'],
            'name': f.get('name'),
            'xlsx_name': xlsx['name'], 'xlsx_token': xlsx['token'],
            'manifest_name': man['name'] if man else None,
            'manifest_token': man['token'] if man else None,
            'jpgs': {x['name'] for x in files if x.get('name', '').lower().endswith(('.jpg', '.jpeg', '.png'))},
        }
        if i % 40 == 0:
            log(f'  [清单] {i}/{len(folders)}')
    return inv


def resolve_id(name, inv_item):
    rc, so, se = sh([sys.executable, os.path.join(SCRIPT_DIR, 'resolve_series_id.py'),
                     '--name', name], timeout=90)
    try:
        d = json.loads(so.strip().splitlines()[-1])
        if d.get('status') == 'hit' and d.get('results'):
            return str(d['results'][0]['series_id']), '台账'
    except Exception:
        pass
    if inv_item.get('manifest_token'):
        p = os.path.join(IMGDIR, '_mf.json')
        rc2, _, _ = sh(['storage-cli', 'drive', '+download', '--as', 'user',
                        '--file-token', inv_item['manifest_token'], '--output', p], timeout=180)
        if rc2 == 0 and os.path.exists(p):
            try:
                m = json.load(open(p, encoding='utf-8'))
                if m.get('series_id'):
                    return str(m['series_id']), '清单回读'
            except Exception:
                pass
    return None, '未定位'


def refresh_one(tok, item, sid, deadline):
    """刷新单个车系: 抓配置 → 抓证件照 → 生成 → 校验 → 原地覆盖上传"""
    name = item['name']
    tag = item['xlsx_name']
    d = os.path.join(IMGDIR, tok)
    os.makedirs(d, exist_ok=True)
    man_path = os.path.join(d, f'{name}_证件照清单.json')

    # 1) 抓配置
    json_path = f'/tmp/autohome_{sid}_完整数据.json'
    if not os.path.exists(json_path):
        rc, so, se = sh(['node', os.path.join(SCRIPT_DIR, 'extract_autohome.mjs'), str(sid)], timeout=600)
        if not os.path.exists(json_path):
            return {'ok': False, 'error': f'抓配置失败: {(se or so).strip()[-140:]}'}
    try:
        series_name = json.load(open(json_path, encoding='utf-8')).get('series_name') or name
    except Exception:
        series_name = name

    # 2) 抓证件照(失败不阻断, 但若原本有图则不覆盖, 避免丢图)
    rc, so, se = sh(['node', os.path.join(SCRIPT_DIR, 'fetch_official_images.mjs'), str(sid),
                     '--out', d, '--json-out', man_path, '--name', series_name], timeout=600)
    img = None
    if rc == 0 and os.path.exists(man_path):
        try:
            m = json.load(open(man_path, encoding='utf-8'))
            if m.get('image_total'):
                img = (man_path, d, m)
        except Exception:
            img = None
    if img is None and item.get('jpgs'):
        return {'ok': False, 'error': '证件照抓取失败(原表有证件照, 不覆盖以免丢图)'}

    # 3) 生成 xlsx
    out_xlsx = os.path.join(WORK, f"{item['token']}.xlsx")
    if os.path.exists(out_xlsx):
        os.remove(out_xlsx)
    cmd = [sys.executable, os.path.join(SCRIPT_DIR, 'json_to_xlsx.py'), json_path, out_xlsx]
    if img:
        cmd += ['--official-images', img[0], '--image-dir', img[1]]
    rc, so, se = sh(cmd, timeout=1200)
    if rc != 0 or not os.path.exists(out_xlsx):
        return {'ok': False, 'error': f'生成失败: {(se or so).strip()[-160:]}'}

    # 4) 校验
    try:
        import openpyxl
        import zipfile
        wb = openpyxl.load_workbook(out_xlsx, read_only=True)
        sheets = wb.sheetnames
        sid_ok = False
        for row in wb[sheets[0]].iter_rows(values_only=True):
            vals = [str(v) for v in row if v is not None]
            if len(vals) >= 2 and 'series_id' in vals[0]:
                sid_ok = vals[1] == str(sid)
                break
        wb.close()
        media = [n for n in zipfile.ZipFile(out_xlsx).namelist() if n.startswith('xl/media/')]
        if not sid_ok:
            return {'ok': False, 'error': 'series_id 校验不通过'}
        if img and len(media) != img[2].get('image_total', len(media)):
            return {'ok': False, 'error': f"证件照数量不符 {len(media)}/{img[2].get('image_total')}"}
    except Exception as e:
        return {'ok': False, 'error': f'校验异常 {e}'}

    if time.time() > deadline:
        return {'ok': False, 'error': '超出时间预算', 'skipped': True}

    # 5) 原地覆盖上传(必须带 --name, 否则云端文件名会变)
    rc, so, se = sh_retry(['storage-cli', 'drive', '+upload', '--as', 'user',
                           '--file', out_xlsx, '--file-token', item['xlsx_token'],
                           '--name', item['xlsx_name']], timeout=900)
    if rc != 0:
        return {'ok': False, 'error': f'上传失败: {se[:160]}'}

    # 6) 证件照清单同步(原地覆盖, 沿用原名)
    if img:
        if item.get('manifest_token'):
            sh_retry(['storage-cli', 'drive', '+upload', '--as', 'user', '--file', img[0],
                      '--file-token', item['manifest_token'], '--name', item['manifest_name']],
                     timeout=300)
        else:
            sh_retry(['storage-cli', 'drive', '+upload', '--as', 'user', '--file', img[0],
                      '--folder-token', tok,
                      '--name', f'{series_name}_证件照清单.json'], timeout=300)
        # 新增证件照(云端没有的)
        for e in img[2].get('images', []):
            fn = e.get('file')
            if fn and fn not in item.get('jpgs', set()):
                fp = os.path.join(img[1], fn)
                if os.path.exists(fp):
                    sh_retry(['storage-cli', 'drive', '+upload', '--as', 'user', '--file', fp,
                              '--folder-token', tok, '--name', fn], timeout=300)
    return {'ok': True, 'series_name': series_name, 'sheets': len(sheets), 'media': len(media)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--parent-folder-token', default=DEFAULT_PARENT)
    ap.add_argument('--budget-minutes', type=int, default=35)
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--refresh-inventory', action='store_true')
    ap.add_argument('--no-images', action='store_true')
    args = ap.parse_args()

    st = load_state()
    t0 = time.time()
    deadline = t0 + args.budget_minutes * 60

    inv = st.get('inventory') or {}
    if args.refresh_inventory or not inv:
        log('[1/4] 重建云盘清单(206 个文件夹, 约 4~5 分钟)')
        inv = build_inventory(args.parent_folder_token)
        st['inventory'] = inv
        save_state(st)
    log(f'[1/4] 云盘清单: {len(inv)} 个车系')

    # 最旧优先
    def sort_key(tok):
        return st['series'].get(tok, {}).get('last_ok', 0)
    order = sorted(inv.keys(), key=sort_key)

    ids = {}
    idcache = os.path.join(os.path.dirname(STATE), 'ids.json')
    if os.path.exists(idcache):
        try:
            ids = json.load(open(idcache, encoding='utf-8'))
        except Exception:
            ids = {}
    for tok in order:
        name = inv[tok]['name']
        if name not in ids:
            sid, src = resolve_id(name, inv[tok])
            ids[name] = {'series_id': sid, 'source': src}
    json.dump(ids, open(idcache, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    log(f'[2/4] series_id 解析完成: '
        f"{sum(1 for v in ids.values() if v.get('series_id'))}/{len(ids)}")

    todo = [t for t in order if ids.get(inv[t]['name'], {}).get('series_id')]
    if args.limit:
        todo = todo[:args.limit]
    log(f'[3/4] 本轮待刷新: {len(todo)} 个(按上次刷新时间排序)')

    ok = 0
    fails = []
    for i, tok in enumerate(todo, 1):
        item = inv[tok]
        sid = ids[item['name']]['series_id']
        if args.dry_run:
            log(f'  [计划] {item["name"]} (id={sid}) → 原地覆盖 {item["xlsx_name"]}')
            continue
        try:
            res = refresh_one(tok, item, sid, deadline)
        except Exception as e:
            res = {'ok': False, 'error': str(e)[:160]}
        if res.get('ok'):
            ok += 1
            st['series'][tok] = {'name': item['name'], 'last_ok': int(time.time()),
                                 'series_id': sid, 'media': res.get('media')}
        else:
            fails.append((item['name'], res.get('error')))
            log(f'  ✗ {item["name"]}: {res.get("error")}')
        if i % 10 == 0:
            log(f'  [{i}/{len(todo)}] 成功 {ok} 失败 {len(fails)} '
                f'用时 {(time.time()-t0)/60:.1f} 分钟')
        if time.time() > deadline:
            log(f'  ! 超出时间预算, 本轮提前收尾')
            break
    save_state(st)

    report = {'started_at': time.strftime('%F %T'), 'ok': ok, 'failed': fails,
              'planned': len(todo), 'minutes': round((time.time() - t0) / 60, 1)}
    st['runs'] = (st.get('runs') or [])[-19:] + [report]
    save_state(st)
    rp = os.path.join(paths.cache_dir(), 'autohome_refresh', 'last_run.json')
    json.dump(report, open(rp, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    log(f'[4/4] 完成: 成功 {ok}, 失败 {len(fails)}, 用时 {report["minutes"]} 分钟')
    for n, e in fails:
        log(f'  ✗ {n}: {e}')
    return 0


if __name__ == '__main__':
    sys.exit(main())



