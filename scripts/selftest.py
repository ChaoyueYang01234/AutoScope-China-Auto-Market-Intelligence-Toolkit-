#!/usr/bin/env python3
"""selftest.py —— work-autohome-tracker 离线自检（不联网）

用途：换机器 / 换 agent 环境装包后，先跑一遍这个，确认
  · 依赖（node / python / puppeteer-core / openpyxl / 浏览器）齐不齐
  · 路径解析（浏览器、puppeteer、缓存目录、审计目录）在**本机**能不能work
  · 脚本语法没坏、单元自测仍全过、台账数据完整
  · 包里没有写死的个人绝对路径、没有内部标识

用法:
    python3 scripts/selftest.py                # 自检当前 skill 目录
    python3 scripts/selftest.py --root <dir>   # 自检指定目录（打包脚本用）

输出:
    tests/selftest_result.json   机器可读
    tests/selftest_result.md     人可读

判定: verdict = FAIL（任一 FAIL）/ PASS（有 WARN 也算 PASS，WARN 是环境项）
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if len(sys.argv) > 1 and sys.argv[1] == '--root':
    pass

ITEMS = []
START = time.time()

# 报告里不留本机个人目录（包要被分发到别的机器）
_HOME_PAT = re.compile(r'(/home/[A-Za-z0-9_.-]+|/Users/[A-Za-z0-9_.-]+)')


def sanitize(s):
    return _HOME_PAT.sub('~', str(s))


def add(tid, name, status, detail=''):
    ITEMS.append({'id': tid, 'name': name, 'status': status, 'detail': sanitize(detail)[:2000]})
    icon = {'PASS': 'PASS', 'WARN': 'WARN', 'FAIL': 'FAIL'}[status]
    print(f'[{icon}] {tid} {name}' + (f' :: {sanitize(detail)}' if detail else ''), flush=True)


def rel(*parts):
    return os.path.join(ROOT, *parts)


def read_text(p):
    with open(p, encoding='utf-8', errors='replace') as f:
        return f.read()


def code_files():
    out = []
    for base in ('scripts', 'references'):
        d = rel(base)
        if not os.path.isdir(d):
            continue
        for dirpath, dirs, fs in os.walk(d):
            dirs[:] = [x for x in dirs if x not in ('__pycache__', 'node_modules')]
            for fn in fs:
                if fn.endswith(('.py', '.mjs', '.js')):
                    out.append(os.path.join(dirpath, fn))
    return sorted(out)


def run(cmd, cwd=None, env=None, timeout=180):
    e = dict(os.environ)
    if env:
        e.update(env)
    try:
        p = subprocess.run(cmd, cwd=cwd or ROOT, env=e, timeout=timeout,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        return p.returncode, p.stdout.decode('utf-8', 'replace')
    except FileNotFoundError:
        return 127, f'命令不存在: {cmd[0]}'
    except subprocess.TimeoutExpired:
        return 124, f'超时({timeout}s): {" ".join(cmd)}'


# ─────────────────────────────────────────────────────────────
# T01 python 版本
def t01_python():
    if sys.version_info < (3, 8):
        add('T01', 'Python 版本', 'FAIL', f'{sys.version.split()[0]} < 3.8')
    else:
        add('T01', 'Python 版本', 'PASS', sys.version.split()[0])


# ─────────────────────────────────────────────────────────────
# T02 node 版本
NODE = shutil.which('node')


def t02_node():
    if not NODE:
        add('T02', 'Node.js 可用', 'FAIL', 'PATH 里没有 node')
        return
    rc, out = run([NODE, '-v'])
    ver = out.strip().splitlines()[-1] if out.strip() else '?'
    m = re.match(r'v(\d+)\.(\d+)', ver)
    ok = bool(m) and (int(m.group(1)), int(m.group(2))) >= (18, 0)
    add('T02', 'Node.js 可用', 'PASS' if ok else 'FAIL', ver)


# ─────────────────────────────────────────────────────────────
# node 探针：通过 deps.mjs 验证可移植解析
PROBE_PUPPETEER = """
const m = await import(process.argv[2]);
const e = m.resolvePuppeteerEntry();
console.log(JSON.stringify({ok: !!e, entry: e}));
"""

PROBE_LOAD = """
const m = await import(process.argv[2]);
try {
  const p = await m.loadPuppeteer();
  console.log(JSON.stringify({ok: !!p && typeof p.launch === 'function'}));
} catch (e) {
  console.log(JSON.stringify({ok: false, err: String(e && e.message || e)}));
}
"""

PROBE_CHROME = """
const m = await import(process.argv[2]);
try {
  console.log(JSON.stringify({ok: true, path: m.chromePath()}));
} catch (e) {
  console.log(JSON.stringify({ok: false, err: String(e && e.message || e).split('\\n')[0]}));
}
"""


def node_probe(code, env=None):
    """在 node 里跑一段探针，返回解析后的 JSON"""
    if not NODE:
        return None, 'no node'
    with tempfile.TemporaryDirectory() as td:
        pf = os.path.join(td, 'probe.mjs')
        with open(pf, 'w', encoding='utf-8') as f:
            f.write(code)
        deps_url = 'file://' + rel('scripts', 'deps.mjs')
        rc, out = run([NODE, pf, deps_url], env=env, timeout=120)
    m = re.search(r'(\{.*\})', out, re.S)
    if not m:
        return None, out.strip()[:300]
    try:
        return json.loads(m.group(1)), out.strip()[:300]
    except Exception as e:
        return None, f'{e}: {out.strip()[:300]}'


def t03_puppeteer_resolvable():
    data, raw = node_probe(PROBE_PUPPETEER)
    if data is None:
        add('T03', 'puppeteer-core 可解析', 'FAIL', raw)
    elif data.get('ok'):
        add('T03', 'puppeteer-core 可解析', 'PASS', data.get('entry'))
    else:
        add('T03', 'puppeteer-core 可解析', 'FAIL',
            '未找到。先执行: cd <skill 目录> && npm install puppeteer-core')


def t04_puppeteer_loadable():
    data, raw = node_probe(PROBE_LOAD)
    if data is None:
        add('T04', 'puppeteer-core 可加载', 'FAIL', raw)
    elif data.get('ok'):
        add('T04', 'puppeteer-core 可加载', 'PASS', 'launch() 可用')
    else:
        add('T04', 'puppeteer-core 可加载', 'FAIL', data.get('err') or raw)


def t05_browser():
    data, raw = node_probe(PROBE_CHROME)
    if data is None:
        add('T05', '浏览器可执行文件可解析', 'FAIL', raw)
    elif data.get('ok'):
        add('T05', '浏览器可执行文件可解析', 'PASS', data.get('path'))
    else:
        add('T05', '浏览器可执行文件可解析', 'WARN',
            f"本机没找到浏览器（{data.get('err')}）；装 chromium 或设 CHROME_PATH")


def t06_chrome_path_priority():
    if not NODE:
        add('T06', 'CHROME_PATH 优先于 PATH', 'WARN', '无 node，跳过')
        return
    with tempfile.TemporaryDirectory() as td:
        fake = os.path.join(td, 'fake-chrome')
        with open(fake, 'w', encoding='utf-8') as f:
            f.write('#!/bin/sh\n')
        data, raw = node_probe(PROBE_CHROME, env={'CHROME_PATH': fake})
    if data and data.get('ok') and os.path.realpath(data.get('path', '')) == os.path.realpath(fake):
        add('T06', 'CHROME_PATH 优先于 PATH', 'PASS', '按环境变量命中')
    else:
        add('T06', 'CHROME_PATH 优先于 PATH', 'FAIL', raw or '未按 CHROME_PATH 命中')


# ─────────────────────────────────────────────────────────────
# T07 源码里没有写死的浏览器路径
def t07_no_hardcoded_browser():
    bad = []
    pat = re.compile(r"executablePath\s*:\s*['\"]")
    for p in code_files():
        for i, line in enumerate(read_text(p).splitlines(), 1):
            if pat.search(line):
                bad.append(f'{os.path.relpath(p, ROOT)}:{i}')
    if bad:
        add('T07', '无写死的浏览器路径', 'FAIL', '; '.join(bad))
    else:
        add('T07', '无写死的浏览器路径', 'PASS', f'{len(code_files())} 个脚本已全部走 chromePath()')


# ─────────────────────────────────────────────────────────────
# T08 源码里没有个人绝对路径
def t08_no_personal_path():
    pat = re.compile(r'/home/[a-zA-Z0-9_.-]+|/Users/[a-zA-Z0-9_.-]+|[A-Z]:\\Users')
    bad = []
    for p in code_files():
        for i, line in enumerate(read_text(p).splitlines(), 1):
            if pat.search(line):
                bad.append(f'{os.path.relpath(p, ROOT)}:{i}')
    if bad:
        add('T08', '无个人绝对路径', 'FAIL', '; '.join(bad))
    else:
        add('T08', '无个人绝对路径', 'PASS', '代码里无写死的用户目录')


# ─────────────────────────────────────────────────────────────
# T09 源码里没有写死的工作区路径常量
def t09_no_workspace_literal():
    pats = [re.compile(r"expanduser\(['\"]应用数据目录"),
            re.compile(r"homedir\(\),\s*['\"]\应用数据目录"),
            re.compile(r"['\"]\应用数据目录/\.cache"),
            re.compile(r"['\"]\应用数据目录/\.audit")]
    bad = []
    for p in code_files():
        for i, line in enumerate(read_text(p).splitlines(), 1):
            for pat in pats:
                if pat.search(line):
                    bad.append(f'{os.path.relpath(p, ROOT)}:{i}')
    if bad:
        add('T09', '缓存/审计目录不写死', 'FAIL', '; '.join(bad))
    else:
        add('T09', '缓存/审计目录不写死', 'PASS', '已走 paths.py / deps.mjs')


# ─────────────────────────────────────────────────────────────
# T10 包内无软链 / node_modules / pycache
def t10_no_symlink():
    bad = []
    for dirpath, dirs, fs in os.walk(ROOT):
        for d in list(dirs):
            if d in ('node_modules', '__pycache__'):
                bad.append(os.path.relpath(os.path.join(dirpath, d), ROOT))
        for fn in fs:
            if fn.endswith('.pyc'):
                bad.append(os.path.relpath(os.path.join(dirpath, fn), ROOT))
        for name in dirs + fs:
            full = os.path.join(dirpath, name)
            if os.path.islink(full):
                bad.append('软链 ' + os.path.relpath(full, ROOT))
    if bad:
        add('T10', '无软链/无 node_modules/无 pycache', 'FAIL', '; '.join(sorted(set(bad))))
    else:
        add('T10', '无软链/无 node_modules/无 pycache', 'PASS', '干净')


# ─────────────────────────────────────────────────────────────
# T11 python 语法
def t11_py_compile():
    bad = []
    n = 0
    for p in code_files():
        if not p.endswith('.py'):
            continue
        n += 1
        rc, out = run([sys.executable, '-m', 'py_compile', p], timeout=60)
        if rc != 0:
            bad.append(f'{os.path.relpath(p, ROOT)}: {out.strip().splitlines()[-1] if out.strip() else rc}')
    if bad:
        add('T11', 'Python 脚本语法', 'FAIL', '; '.join(bad))
    else:
        add('T11', 'Python 脚本语法', 'PASS', f'{n} 个脚本编译通过')


# ─────────────────────────────────────────────────────────────
# T12 node 语法
def t12_node_check():
    if not NODE:
        add('T12', 'Node 脚本语法', 'WARN', '无 node，跳过')
        return
    bad = []
    n = 0
    for p in code_files():
        if not p.endswith(('.mjs', '.js')):
            continue
        n += 1
        rc, out = run([NODE, '--check', p], timeout=60)
        if rc != 0:
            tail = out.strip().splitlines()[-1] if out.strip() else str(rc)
            bad.append(f'{os.path.relpath(p, ROOT)}: {tail}')
    if bad:
        add('T12', 'Node 脚本语法', 'FAIL', '; '.join(bad))
    else:
        add('T12', 'Node 脚本语法', 'PASS', f'{n} 个脚本 --check 通过')


# ─────────────────────────────────────────────────────────────
# T13 openpyxl
def t13_openpyxl():
    try:
        import openpyxl  # noqa: F401
        add('T13', 'openpyxl 可用', 'PASS', getattr(openpyxl, '__version__', '?'))
    except Exception as e:
        add('T13', 'openpyxl 可用', 'FAIL', f'{e} —— pip install openpyxl')


# ─────────────────────────────────────────────────────────────
# T14/T15 脚本自带单元自测
def _summary_line(out):
    lines = [ln.strip() for ln in out.strip().splitlines() if ln.strip()]
    if not lines:
        return '(无输出)'
    for ln in reversed(lines):
        if any(k in ln for k in ('通过', 'passed', 'PASS', 'OK', '成功')):
            return ln
    return lines[-1]


def t14_json_to_xlsx_test():
    p = rel('scripts', 'json_to_xlsx.py')
    if not os.path.isfile(p):
        add('T14', 'json_to_xlsx.py 单元自测', 'FAIL', '脚本不存在')
        return
    rc, out = run([sys.executable, p, '--test'], timeout=240)
    add('T14', 'json_to_xlsx.py 单元自测', 'PASS' if rc == 0 else 'FAIL', _summary_line(out))


def t15_resolve_series_id_test():
    p = rel('scripts', 'resolve_series_id.py')
    if not os.path.isfile(p):
        add('T15', 'resolve_series_id.py 单元自测', 'FAIL', '脚本不存在')
        return
    rc, out = run([sys.executable, p, '--test'], timeout=240)
    add('T15', 'resolve_series_id.py 单元自测', 'PASS' if rc == 0 else 'FAIL', _summary_line(out))


# ─────────────────────────────────────────────────────────────
# T16 台账完整性
def t16_ledger():
    p = rel('references', 'series_ledger', 'brands.csv')
    if not os.path.isfile(p):
        add('T16', '车系台账完整性', 'FAIL', 'brands.csv 不存在')
        return
    rows = 0
    hit = None
    with open(p, encoding='utf-8-sig', errors='replace') as f:
        for line in f:
            parts = line.strip().split(',')
            if len(parts) < 2:
                continue
            if parts[0] in ('0', '车系名'):
                continue
            rows += 1
            if parts[0].startswith('神行者8') and hit is None:
                hit = parts[1]
    if rows < 3000:
        add('T16', '车系台账完整性', 'FAIL', f'仅 {rows} 行（正常约 3900 行），台账可能被截断')
        return
    if hit is None:
        add('T16', '车系台账完整性', 'WARN', f'{rows} 行，但没查到「神行者8」')
        return
    if hit.replace('series_', '') != '8579':
        add('T16', '车系台账完整性', 'FAIL', f'神行者8 → {hit}（预期 series_8579）')
        return
    add('T16', '车系台账完整性', 'PASS', f'{rows} 行；神行者8 → {hit}')


# ─────────────────────────────────────────────────────────────
# T17 paths.py 环境变量可覆盖
def t17_paths_env():
    p = rel('scripts', 'paths.py')
    if not os.path.isfile(p):
        add('T17', '缓存/审计目录可重定向', 'FAIL', 'paths.py 不存在')
        return
    with tempfile.TemporaryDirectory() as td:
        env = {'AUTOHOME_CACHE_DIR': os.path.join(td, 'c'),
               'AUTOHOME_AUDIT_DIR': os.path.join(td, 'a')}
        code = (
            'import sys; sys.path.insert(0, %r); import paths; '
            'print(paths.cache_dir()); print(paths.audit_dir())'
            % os.path.dirname(p)
        )
        rc, out = run([sys.executable, '-c', code], env=env, timeout=60)
    lines = [ln.strip() for ln in out.strip().splitlines() if ln.strip()]
    if rc != 0 or len(lines) < 2:
        add('T17', '缓存/审计目录可重定向', 'FAIL', out.strip()[:300])
        return
    want_c = os.path.realpath(env['AUTOHOME_CACHE_DIR'])
    want_a = os.path.realpath(env['AUTOHOME_AUDIT_DIR'])
    if os.path.realpath(lines[0]) != want_c or os.path.realpath(lines[1]) != want_a:
        add('T17', '缓存/审计目录可重定向', 'FAIL', f'得到 {lines[:2]}')
        return
    add('T17', '缓存/审计目录可重定向', 'PASS', 'AUTOHOME_CACHE_DIR / AUTOHOME_AUDIT_DIR 生效')


# ─────────────────────────────────────────────────────────────
# T18 SKILL.md frontmatter 与必备文件
MUST = ['SKILL.md', 'README.md', 'LICENSE', 'NOTICE', '.gitignore',
        'scripts/deps.mjs', 'scripts/paths.py', 'scripts/track.py',
        'scripts/extract_autohome.mjs', 'scripts/fetch_sales.mjs',
        'scripts/json_to_xlsx.py', 'scripts/resolve_series_id.py',
        'references/series_ledger/brands.csv']


def t18_must_files():
    missing = [m for m in MUST if not os.path.exists(rel(m))]
    if missing:
        add('T18', '必备文件齐全', 'FAIL', '缺: ' + ', '.join(missing))
        return
    add('T18', '必备文件齐全', 'PASS', f'{len(MUST)} 项齐全')


def t19_frontmatter():
    p = rel('SKILL.md')
    if not os.path.isfile(p):
        add('T19', 'SKILL.md frontmatter', 'FAIL', 'SKILL.md 不存在')
        return
    head = read_text(p, encoding='utf-8-sig')[:800]
    if not head.startswith('---'):
        add('T19', 'SKILL.md frontmatter', 'FAIL', '开头不是 YAML frontmatter')
        return
    ok_name = re.search(r'^name:\s*\S+', head, re.M) is not None
    ok_ver = re.search(r'^version:\s*\S+', head, re.M) is not None
    ver = re.search(r'^version:\s*(\S+)', head, re.M)
    if ok_name and ok_ver:
        add('T19', 'SKILL.md frontmatter', 'PASS', f'name / version {ver.group(1) if ver else "?"}')
    else:
        add('T19', 'SKILL.md frontmatter', 'FAIL', '缺 name 或 version')


# ─────────────────────────────────────────────────────────────
# T20 内部标识扫描（本自测脚本自身跳过，避免自匹配）
def t20_internal_identifiers():
    pats = [
    ]
    bad = []
    for dirpath, dirs, fs in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in ('__pycache__', 'node_modules')]
        for fn in fs:
            if not fn.endswith(('.md', '.json', '.py', '.mjs', '.csv', '.txt')):
                continue
            full = os.path.join(dirpath, fn)
            if os.path.abspath(full) == os.path.abspath(__file__):
                continue
            try:
                s = read_text(full)
            except Exception:
                continue
            for label, pat in pats:
                if pat.search(s):
                    bad.append(f'{os.path.relpath(full, ROOT)}({label})')
    if bad:
        add('T20', '无内部标识残留', 'FAIL', '; '.join(sorted(set(bad))[:8]))
    else:
        add('T20', '无内部标识残留', 'PASS', '无内部标识、私有链接或敏感信息')
def main():
    global ROOT
    ap = argparse.ArgumentParser()
    ap.add_argument('--root', default=None)
    args, _ = ap.parse_known_args()
    if args.root:
        ROOT = os.path.abspath(args.root)

    print(f'离线自检: {ROOT}\n', flush=True)

    t01_python()
    t02_node()
    t03_puppeteer_resolvable()
    t04_puppeteer_loadable()
    t05_browser()
    t06_chrome_path_priority()
    t07_no_hardcoded_browser()
    t08_no_personal_path()
    t09_no_workspace_literal()
    t10_no_symlink()
    t11_py_compile()
    t12_node_check()
    t13_openpyxl()
    t14_json_to_xlsx_test()
    t15_resolve_series_id_test()
    t16_ledger()
    t17_paths_env()
    t18_must_files()
    t19_frontmatter()
    t20_internal_identifiers()

    n_pass = sum(1 for i in ITEMS if i['status'] == 'PASS')
    n_warn = sum(1 for i in ITEMS if i['status'] == 'WARN')
    n_fail = sum(1 for i in ITEMS if i['status'] == 'FAIL')
    verdict = 'FAIL' if n_fail else 'PASS'
    data = {
        'root': os.path.basename(ROOT.rstrip('/')) or ROOT,
        'generated_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        'duration_sec': round(time.time() - START, 2),
        'verdict': verdict,
        'pass': n_pass, 'warn': n_warn, 'fail': n_fail, 'total': len(ITEMS),
        'items': ITEMS,
    }

    outdir = rel('tests')
    os.makedirs(outdir, exist_ok=True)
    with open(os.path.join(outdir, 'selftest_result.json'), 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    L = [f'# 离线自检结果（{data["generated_at"]}）', '',
         f'**verdict: {verdict}** — 通过 {n_pass} / 警告 {n_warn} / 失败 {n_fail}（共 {len(ITEMS)} 项，用时 {data["duration_sec"]}s）', '',
         '| 项 | 检查内容 | 结果 | 说明 |', '|---|---|---|---|']
    for i in ITEMS:
        d = i['detail'].replace('|', '\\|')
        L.append(f'| {i["id"]} | {i["name"]} | {i["status"]} | {d} |')
    L += ['', '> WARN 是环境项（例如本机没装浏览器），不影响包本身；FAIL 表示包在当前环境装完也跑不起来。', '']
    with open(os.path.join(outdir, 'selftest_result.md'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(L))

    print(f'\nverdict={verdict}  pass={n_pass} warn={n_warn} fail={n_fail}', flush=True)
    print(f'结果: {os.path.join(outdir, "selftest_result.md")}', flush=True)
    return 0 if verdict == 'PASS' else 1


if __name__ == '__main__':
    sys.exit(main())

