#!/usr/bin/env python3
"""
work-autohome-tracker 一键流水线 (v1.0.18)

目的: 把「定位 series_id → 抓配置 → 拉销量 → 生成 xlsx → 上传云盘」压成**一条命令**,
      让 agent 一次工具调用就能跑完整条链路, 而不是 6~8 次串行调用(每次调用都要重发整段上下文)。

用法:
    python3 track.py "猛士M817"                      # 抓 1 款, 出 xlsx (不传云盘)
    python3 track.py "猛士M817" "方程豹钛7"            # 批量
    python3 track.py "猛士M817" --upload             # 顺带上传指定文件存储
    python3 track.py 8091 --upload --parent-folder-token <token>
    python3 track.py "猛士M817" --months 12 --depth 600 --json

输出:
    stdout  = ≤10 行/人 的紧凑摘要(不给 agent 灌几百行日志)
    报告 JSON = <work-dir>/track_report.json
    xlsx      = <work-dir>/<车系名>_配置表.xlsx

依赖: node + puppeteer-core + chromium (见 SKILL.md 安装章节), openpyxl
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

DEFAULT_WORK_DIR = '/tmp/autohome-tracker-pipeline'


def run(cmd, timeout=300, cwd=None):
    """跑一条命令, 返回 (rc, stdout, stderr)"""
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd)
    return p.returncode, p.stdout, p.stderr


def resolve_series_id(name):
    """台账优先 → 源表复用 → 浏览器发现。返回 (series_id, 说明)"""
    rc, out, err = run([sys.executable, os.path.join(SCRIPT_DIR, 'resolve_series_id.py'), '--name', name], timeout=60)
    if rc == 0:
        try:
            data = json.loads(out.strip().splitlines()[-1])
            if data.get('status') == 'hit' and data.get('results'):
                r = data['results'][0]
                return str(r.get('series_id')), f"台账命中({r.get('matched_by')}, {r.get('trim_count')} 款)"
        except Exception:
            pass
    # 回落: 实时发现
    rc, out, err = run(['node', os.path.join(SCRIPT_DIR, 'discover_series.mjs'), '--model', name], timeout=300)
    for line in out.splitlines():
        line = line.strip()
        if line.startswith('{'):
            try:
                data = json.loads(line)
            except Exception:
                continue
            for r in (data.get('results') or []):
                if r.get('series_id'):
                    return str(r['series_id']), '浏览器发现(台账未命中)'
    return None, f'无法定位 series_id ({err.strip().splitlines()[-1] if err.strip() else "no output"})'


def extract_config(series_id, work_dir):
    """起浏览器抓配置 → 返回 json 路径"""
    rc, out, err = run(['node', os.path.join(SCRIPT_DIR, 'extract_autohome.mjs'), str(series_id)], timeout=300)
    src = f'/tmp/autohome_{series_id}_完整数据.json'
    if not os.path.exists(src):
        return None, (err.strip().splitlines()[-1] if err.strip() else 'extract 未产出 json')
    dst = os.path.join(work_dir, f'autohome_{series_id}.json')
    with open(src, encoding='utf-8') as f:
        data = f.read()
    with open(dst, 'w', encoding='utf-8') as f:
        f.write(data)
    try:
        meta = json.loads(data)
        return dst, f"{len(meta.get('specs', []))} 款 / {len(meta.get('sections', []))} 配置段"
    except Exception:
        return dst, 'json 已落盘'


def build_xlsx(json_path, out_xlsx, months, depth, no_sales):
    env = dict(os.environ)
    env['AUTOHOME_SALES_HISTORY_MONTHS'] = str(months)
    env['AUTOHOME_SALES_DEPTH'] = str(depth)
    cmd = [sys.executable, os.path.join(SCRIPT_DIR, 'json_to_xlsx.py'), json_path, out_xlsx]
    if no_sales:
        cmd.append('--no-sales')
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=900, env=env)
    return p.returncode, p.stdout, p.stderr


def upload_to_drive(xlsx_path, series_name, parent_token, name=None):
    """上传指定文件存储 (先找/建子文件夹, 同名 xlsx 就地覆盖)。返回 url 或 None"""
    if not parent_token:
        return None, '未提供 --parent-folder-token, 跳过上传'
    rc, out, err = run(['node', os.path.join(SCRIPT_DIR, 'find_or_create_folder.mjs'), parent_token, series_name], timeout=120)
    folder = out.strip()
    if rc != 0 or not folder or folder.startswith('DRY-RUN'):
        return None, f'子文件夹解析失败: {(err.strip().splitlines()[-1] if err.strip() else out.strip())[:160]}'
    fname = name or f'{series_name}_配置表.xlsx'
    # 同名文件 → 原地覆盖 (保留 file_token)
    rc, out, err = run(['storage-cli', 'drive', 'files', 'list', '--as', 'user',
                        '--folder-token', folder, '--format', 'json'], timeout=120)
    file_token = None
    if rc == 0:
        try:
            files = json.loads(out).get('data', {}).get('files', [])
            for f in files:
                if f.get('name') == fname and f.get('type') != 'folder':
                    file_token = f.get('token')
        except Exception:
            pass
    if file_token:
        # ⚠️ 原地覆盖必须带 --name: 不带的话云端文件名会变成 local basename(2026-11-20 实测踩坑)
        cmd = ['storage-cli', 'drive', '+upload', '--as', 'user', '--file', xlsx_path,
               '--file-token', file_token, '--name', fname]
    else:
        cmd = ['storage-cli', 'drive', '+upload', '--as', 'user', '--file', xlsx_path,
               '--folder-token', folder, '--name', fname]
    rc, out, err = run(cmd, timeout=300)
    if rc != 0:
        return None, f'上传失败: {(err.strip().splitlines()[-1] if err.strip() else out.strip())[:200]}'
    url = ''
    try:
        j = json.loads(out)
        url = (j.get('data') or {}).get('url') or (j.get('data') or {}).get('link') or ''
    except Exception:
        m = re.search(r'https://[^\s"\']+', out)
        url = m.group(0) if m else ''
    return url, ('覆盖' if file_token else '新建')


def main():
    ap = argparse.ArgumentParser(description='work-autohome-tracker 一键流水线')
    ap.add_argument('models', nargs='+', help='车型名 或 series_id')
    ap.add_argument('--months', type=int, default=6, help='销量历史月数(默认6)')
    ap.add_argument('--depth', type=int, default=600, help='销量榜深度(默认600)')
    ap.add_argument('--work-dir', default=DEFAULT_WORK_DIR, help='产物目录')
    ap.add_argument('--upload', action='store_true', help='上传指定文件存储')
    ap.add_argument('--parent-folder-token', default=os.environ.get('AUTOHOME_PARENT_FOLDER_TOKEN', ''),
                    help='云盘父文件夹 token')
    ap.add_argument('--no-sales', action='store_true', help='不拉销量')
    ap.add_argument('--json', action='store_true', help='stdout 只输出 JSON 报告')
    args = ap.parse_args()

    os.makedirs(args.work_dir, exist_ok=True)
    report = {'started_at': time.strftime('%Y-%m-%d %H:%M:%S'), 'work_dir': args.work_dir, 'items': []}
    lines = []

    for model in args.models:
        t0 = time.time()
        item = {'model': model}
        # 1) series_id
        if model.isdigit():
            series_id, how = model, '直接给定'
        else:
            series_id, how = resolve_series_id(model)
        item['series_id'] = series_id
        item['id_source'] = how
        if not series_id:
            item['ok'] = False
            item['error'] = how
            report['items'].append(item)
            lines.append(f'✗ {model}: 未定位到 series_id ({how})')
            continue
        # 2) 抓配置
        json_path, meta = extract_config(series_id, args.work_dir)
        item['json'] = json_path
        item['config'] = meta
        if not json_path:
            item['ok'] = False
            item['error'] = meta
            report['items'].append(item)
            lines.append(f'✗ {model}(id={series_id}): 抓配置失败 — {meta}')
            continue
        with open(json_path, encoding='utf-8') as f:
            series_name = (json.load(f) or {}).get('series_name') or model
        item['series_name'] = series_name
        # 3) 生成 xlsx
        out_xlsx = os.path.join(args.work_dir, f'{series_name}_配置表.xlsx')
        rc, out, err = build_xlsx(json_path, out_xlsx, args.months, args.depth, args.no_sales)
        item['xlsx'] = out_xlsx if os.path.exists(out_xlsx) else None
        sales_lines = [l.strip() for l in out.splitlines() if l.strip().startswith(('✓ 销量', '- 销量', '! 销量'))]
        item['sales'] = sales_lines
        if rc != 0 or not os.path.exists(out_xlsx):
            item['ok'] = False
            item['error'] = (err.strip().splitlines()[-1] if err.strip() else out.strip()[-300:])
            report['items'].append(item)
            lines.append(f'✗ {series_name}(id={series_id}): xlsx 生成失败 — {item["error"][:120]}')
            continue
        # 4) 上传
        if args.upload:
            url, note = upload_to_drive(out_xlsx, series_name, args.parent_folder_token)
            item['drive_url'] = url
            item['upload_note'] = note
        item['ok'] = True
        item['elapsed_s'] = round(time.time() - t0, 1)
        report['items'].append(item)
        line = f'✓ {series_name} (id={series_id}, {how}) · {meta} · {item["elapsed_s"]}s'
        if sales_lines:
            line += f'\n    销量: ' + ' | '.join(s.replace('  ', ' ') for s in sales_lines)
        if args.upload:
            line += f'\n    云盘: {item.get("drive_url") or "上传失败 — " + str(item.get("upload_note"))[:120]}'
        lines.append(line)

    report['finished_at'] = time.strftime('%Y-%m-%d %H:%M:%S')
    rp = os.path.join(args.work_dir, 'track_report.json')
    with open(rp, 'w', encoding='utf-8') as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    if args.json:
        print(json.dumps(report, ensure_ascii=False))
    else:
        print('\n'.join(lines))
        print(f'\n报告: {rp}')
    return 0 if all(i.get('ok') for i in report['items']) else 1


if __name__ == '__main__':
    sys.exit(main())

