#!/usr/bin/env python3
"""
sync_series_ledger.py — 全车系台账同步命令（一把梭）

台账是什么
----------
上游项目 https://github.com/swoiow/autohome 的 `brands.csv`：每月由 GitHub Actions 重扫
汽车之家车系树产出的**全量车系目录**（车系名 / series_id / 价格页 URL，车系名带「(停售)」
标记与车款数）。当前本地副本 3907 车系。

台账落在两处
------------
  运行时零下载读取: <skill>/references/series_ledger/brands.csv
  云盘源文件:       指定文件存储 用户指定存储目录/_series_ledger/brands.csv

本脚本做什么
------------
  1. 取新版本（上游 raw 或 云盘已有文件）
  2. 与本地副本比对，给出变更单（新增 / 消失 / 车款数变化）
  3. 写回本地副本（运行时零下载读取的那份）
  4. 原地覆盖云盘源文件（file_token 不变，链接稳定）

用法
----
  # 从上游拉最新版 → 更新本地 + 覆盖云盘（默认动作）
  python3 scripts/sync_series_ledger.py

  # 只看差异，不写任何东西
  python3 scripts/sync_series_ledger.py --dry-run

  # 只更新本地，不动云盘
  python3 scripts/sync_series_ledger.py --no-drive

  # 从云盘拉回本地（云盘是唯一副本时用）
  python3 scripts/sync_series_ledger.py --source drive

  # 体检：品牌前缀表里哪些品牌在台账中已失效
  python3 scripts/sync_series_ledger.py --check-brands

  # 体检：台账里有哪些车系是「停售」但我们还没抓过（缺口雷达用）
  python3 scripts/sync_series_ledger.py --report-missing

输出: 一行 JSON（变更单 / 体检结果）；详细日志走 stderr。

许可与署名
----------
上游 LICENSE 原文：代码 Apache-2.0，数据文件与数据集 CC BY 4.0，任何使用须署名 PyLab.me。
本台账属「数据」部分 → 按 CC BY 4.0 使用并署名 PyLab.me；
台账内数据的原始实体版权归汽车之家所有。
"""
import argparse
import csv
import io
import json
import os
import subprocess
import sys
import tempfile
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import series_ledger as SL  # noqa: E402

DEFAULT_CONFIG = {
    'upstream_repo': 'https://github.com/swoiow/autohome',
    'upstream_url': 'https://raw.githubusercontent.com/swoiow/autohome/main/brands.csv',
    'local_csv': 'references/series_ledger/brands.csv',
    'drive': {
        'parent_folder_token': os.environ.get('AUTOHOME_PARENT_FOLDER_TOKEN', ''),
        'folder_name': '_series_ledger',
        'folder_token': '<YOUR_LEDGER_FOLDER_TOKEN>',
        'file_name': 'brands.csv',
        'file_token': '',
    },
    'license': SL.UPSTREAM_LICENSE,
    'snapshot': {'rows': 0, 'fetched_at': '', 'upstream_commit': ''},
}


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    if os.path.isfile(SL.CONFIG_PATH):
        with open(SL.CONFIG_PATH, 'r', encoding='utf-8') as fh:
            user_cfg = json.load(fh)
        drive = dict(cfg['drive'])
        drive.update(user_cfg.get('drive', {}))
        cfg.update(user_cfg)
        cfg['drive'] = drive
    return cfg


def save_config(cfg):
    with open(SL.CONFIG_PATH, 'w', encoding='utf-8') as fh:
        json.dump(cfg, fh, ensure_ascii=False, indent=2)


def parse_csv(text):
    """把 brands.csv 文本解析成 {norm_base: entry} 与 order 列表。"""
    rows = list(csv.reader(io.StringIO(text.lstrip('﻿'))))
    if rows and rows[0] and rows[0][0].strip() == '0':
        rows = rows[1:]
    out = {}
    for r in rows:
        if len(r) < 2 or not r[1].strip():
            continue
        base, cnt = SL.base_name(r[0].strip())
        import re
        m = re.search(r'series_(\d+)', r[1])
        out[base] = {'series_id': m.group(1) if m else r[1].strip(), 'trim_count': cnt,
                     'raw_name': r[0].strip(), 'norm': SL.normalize(base)}
    return out


def fetch_upstream(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'work-autohome-tracker/series-ledger'})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read().decode('utf-8-sig')


def fetch_from_drive(cfg):
    token = cfg['drive'].get('file_token')
    if not token:
        raise RuntimeError('config 里没有 drive.file_token，无法从云盘拉取')
    out = tempfile.mkdtemp(prefix='ledger_drive_')
    path = os.path.join(out, cfg['drive'].get('file_name') or 'brands.csv')
    cmd = ['storage-cli', 'drive', '+download', '--as', 'user', '--file-token', token, '--output', path]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0 or not os.path.isfile(path):
        raise RuntimeError(f'云盘下载失败: rc={r.returncode} {r.stderr[:300]}')
    with open(path, 'rb') as fh:
        return fh.read().decode('utf-8-sig')


def upload_to_drive(cfg, local_path):
    """原地覆盖云盘源文件（file_token 不变 → 链接稳定）。"""
    d = cfg['drive']
    cmd = ['storage-cli', 'drive', '+upload', '--as', 'user', '--file', local_path]
    if d.get('file_token'):
        cmd += ['--file-token', d['file_token']]
    else:
        cmd += ['--folder-token', d['folder_token']]
    cmd += ['--name', d.get('file_name') or 'brands.csv']
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f'云盘上传失败: rc={r.returncode} {r.stderr[:300]}')
    try:
        data = json.loads(r.stdout)
    except Exception:
        return {'ok': True, 'raw': r.stdout[-300:]}
    token = (data.get('data') or {}).get('file_token') or (data.get('data') or {}).get('token')
    return {'ok': bool(data.get('ok', True)), 'file_token': token, 'raw': data}


def diff_ledger(old, new):
    """变更单：新增车系 / 消失车系 / 车款数变化 / series_id 变更。"""
    added = sorted(set(new) - set(old))
    removed = sorted(set(old) - set(new))
    trim_changed = []
    sid_changed = []
    for k in sorted(set(old) & set(new)):
        if old[k]['trim_count'] != new[k]['trim_count']:
            trim_changed.append({'name': k, 'old': old[k]['trim_count'], 'new': new[k]['trim_count']})
        if old[k]['series_id'] != new[k]['series_id']:
            sid_changed.append({'name': k, 'old': old[k]['series_id'], 'new': new[k]['series_id']})
    return {
        'added': added,
        'removed': removed,
        'trim_count_changed': trim_changed,
        'series_id_changed': sid_changed,
        'added_count': len(added), 'removed_count': len(removed),
        'trim_count_changed_count': len(trim_changed),
        'series_id_changed_count': len(sid_changed),
    }


def check_brands(ledger, brand_table):
    """体检：品牌表里的品牌/别名，在台账中是否还能作为前缀命中任何车系。"""
    prefix_hits = {}
    for cand in SL._brand_prefixes(brand_table):
        cn = SL.normalize(cand)
        n = sum(1 for e in ledger['entries'] if e['norm'].startswith(cn))
        prefix_hits[cand] = n
    dead = sorted([k for k, v in prefix_hits.items() if v == 0])
    alive = sorted([k for k, v in prefix_hits.items() if v > 0], key=lambda k: -prefix_hits[k])
    return {'total_brands': len(prefix_hits), 'alive_count': len(alive),
            'dead_brands': dead, 'top_alive': [{'brand': k, 'series': prefix_hits[k]} for k in alive[:30]]}


def report_missing(ledger, ledger_dir=None):
    """缺口雷达：台账里在售车系（未停售）但本地 skill references/known-models.md 未收录的车系。"""
    km = os.path.join(SL.SKILL_DIR, 'references', 'known-models.md')
    known_text = ''
    if os.path.isfile(km):
        with open(km, 'r', encoding='utf-8') as fh:
            known_text = fh.read()
    in_stock = [e for e in ledger['entries'] if not e['discontinued']]
    missing = []
    for e in in_stock:
        if e['base_name'] not in known_text:
            missing.append({'name': e['base_name'], 'series_id': e['series_id'],
                            'trim_count': e['trim_count']})
    return {'in_stock_total': len(in_stock), 'not_in_known_models': len(missing),
            'sample': missing[:60]}


def main():
    ap = argparse.ArgumentParser(description='同步全车系台账（上游 → 本地 + 云盘）')
    ap.add_argument('--source', choices=['upstream', 'drive'], default='upstream',
                    help='新版本来源：upstream=GitHub raw（默认） / drive=云盘已有文件')
    ap.add_argument('--url', default=None, help='覆盖上游 URL')
    ap.add_argument('--dry-run', action='store_true', help='只比对差异，不写本地也不动云盘')
    ap.add_argument('--no-drive', action='store_true', help='只更新本地，不动云盘')
    ap.add_argument('--check-brands', action='store_true', help='体检：品牌前缀失效情况')
    ap.add_argument('--report-missing', action='store_true', help='体检：在售车系缺口')
    args = ap.parse_args()

    cfg = load_config()
    local_csv = os.path.join(SL.SKILL_DIR, cfg.get('local_csv', 'references/series_ledger/brands.csv'))

    # ---- 体检模式
    if args.check_brands or args.report_missing:
        ledger = SL.load_ledger(local_csv)
        out = {'status': 'ok', 'local_csv': local_csv, 'rows': ledger['rows']}
        if args.check_brands:
            out['brand_check'] = check_brands(ledger, SL.load_brands())
        if args.report_missing:
            out['missing_report'] = report_missing(ledger)
        print(json.dumps(out, ensure_ascii=False))
        return 0

    # ---- 取新版本
    try:
        text = fetch_upstream(args.url or cfg.get('upstream_url')) if args.source == 'upstream' \
            else fetch_from_drive(cfg)
    except Exception as e:
        print(json.dumps({'status': 'error', 'stage': 'fetch', 'source': args.source,
                          'error': str(e)}, ensure_ascii=False))
        return 2
    new = parse_csv(text)
    if len(new) < 100:
        print(json.dumps({'status': 'error', 'stage': 'parse',
                          'error': f'新台账只解析出 {len(new)} 行，疑似下载失败/格式变化', 'source': args.source},
                         ensure_ascii=False))
        return 2

    # ---- 比对
    old = {}
    if os.path.isfile(local_csv):
        with open(local_csv, 'rb') as fh:
            old = parse_csv(fh.read().decode('utf-8-sig'))
    d = diff_ledger(old, new)

    out = {
        'status': 'ok',
        'source': args.source,
        'old_rows': len(old),
        'new_rows': len(new),
        'diff': d,
        'local_csv': local_csv,
        'dry_run': args.dry_run,
        'upstream': cfg.get('upstream_repo'),
        'license': SL.UPSTREAM_LICENSE,
    }

    if args.dry_run:
        out['written'] = False
        print(json.dumps(out, ensure_ascii=False))
        return 0

    # ---- 写本地
    os.makedirs(os.path.dirname(local_csv), exist_ok=True)
    with open(local_csv, 'w', encoding='utf-8-sig', newline='') as fh:
        fh.write(text)
    out['written'] = True

    # ---- 覆盖云盘
    if not args.no_drive:
        try:
            up = upload_to_drive(cfg, local_csv)
            out['drive'] = up
            if up.get('file_token') and up['file_token'] != cfg['drive'].get('file_token'):
                cfg['drive']['file_token'] = up['file_token']
                save_config(cfg)
        except Exception as e:
            out['drive'] = {'ok': False, 'error': str(e)}
            out['status'] = 'partial'
    else:
        out['drive'] = {'skipped': True}

    # ---- 回写快照元信息
    import time
    cfg['snapshot'] = {'rows': len(new), 'fetched_at': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
                       'source': args.source}
    save_config(cfg)

    # ---- 回读校验
    try:
        reread = SL.load_ledger(local_csv)
        out['verify'] = {'rows': reread['rows'], 'bytes': os.path.getsize(local_csv),
                         'sample': reread['entries'][0]['base_name'] if reread['entries'] else None}
    except Exception as e:
        out['verify'] = {'error': str(e)}
        out['status'] = 'partial'

    print(json.dumps(out, ensure_ascii=False))
    return 0 if out['status'] == 'ok' else 1


if __name__ == '__main__':
    sys.exit(main())



