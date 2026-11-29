#!/usr/bin/env python3
"""
resolve_series_id.py — 汽车之家 series_id 解析入口（**台账优先**，落空才回落 discovery）

为什么有这条链路
----------------
以前定位 series_id 只有两条路：读本车型已有源表的「汽车之家 series_id」行，
或重跑 discover_series.mjs 抓汽车之家品牌价格页。前者只对「已经抓过的车系」有效，
后者要起浏览器、5~6s/品牌、还依赖内置的 KNOWN_BRANDS 映射。

现在多一条**零网络、零浏览器**的路：查全车系台账（brands.csv）。
台账是上游每月重扫汽车之家车系树产出的全量目录（当前 3907 车系），
运行时从 skill 本地副本读，不下载、不起浏览器。

链路优先级（第 1 步「定位 series_id」）
--------------------------------------
  1) 用户直接给了 series_id / URL                → 直接用
  2) **台账命中**（本脚本，默认路径，零下载）    → 直接用，跳过车型发现流程
  3) 台账未命中 → 已有源表读回 series_id 行（read_series_id.py）→ 直接用
  4) 仍拿不到 / 命中不唯一 / 台账不可用          → 回落 discover_series.mjs（必须说明回落原因）

用法
----
  # 按车型名查（可多个）
  python3 scripts/resolve_series_id.py --name "猛士X700" --name "星愿"
  #   → {"status":"hit","source":"ledger","series_id":"...","trim_count":12,...}

  # 按 series_id 反查台账（核对 id 指向哪个车系）
  python3 scripts/resolve_series_id.py --sid 8579

  # 按品牌列出台账里该品牌的全部车系（替代 discover_series.mjs --search 的浏览器路径）
  python3 scripts/resolve_series_id.py --brand "比亚迪"

  # 抓取后校验车款数与台账是否吻合（不符要告警，不能静默继续）
  python3 scripts/resolve_series_id.py --verify-json /tmp/autohome_8579_完整数据.json --name "神行者8"

  # 自测
  python3 scripts/resolve_series_id.py --test

退出码
------
  0 = 命中（可直接用 series_id）
  3 = 台账未命中 → 需回落 discover_series.mjs
  4 = 命中不唯一（并列候选）→ 需人工确认 / 回落
  5 = 台账不可用（本地副本缺失或损坏）→ 需先跑 sync_series_ledger.py
  1 = 参数错误

输出 (stdout, 一行 JSON)；每个查询的来源留痕写到
  应用数据目录/.audit/series_ledger.log  (JSONL)
  event = ledger_hit / ledger_ambiguous / ledger_miss / trim_check

台账来源与署名
--------------
上游 https://github.com/swoiow/autohome 的 brands.csv。
上游 LICENSE：代码 Apache-2.0，数据 CC BY 4.0，任何使用须署名 PyLab.me。
本台账属「数据」部分 → CC BY 4.0，署名 PyLab.me；原始数据实体版权归汽车之家所有。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import series_ledger as SL  # noqa: E402

EXIT_OK, EXIT_USAGE, EXIT_MISS, EXIT_AMBIG, EXIT_NO_LEDGER = 0, 1, 3, 4, 5


# ---------------------------------------------------------------- 查询
def resolve_names(names, ledger, brand_table):
    """逐个查台账，返回 (results, overall_status)。"""
    results = []
    for name in names:
        res = SL.match(name, ledger, brand_table)
        res['source'] = 'ledger'
        if res['status'] == 'hit':
            SL.audit('ledger_hit', query=name, series_id=res['series_id'],
                     series_name=res['series_name'], matched_by=res['matched_by'],
                     trim_count=res.get('trim_count'))
        elif res['status'] == 'ambiguous':
            SL.audit('ledger_ambiguous', query=name, candidate_count=res.get('candidate_count'),
                     candidates=[c['base_name'] for c in res.get('candidates', [])][:10])
        else:
            SL.audit('ledger_miss', query=name, reason=res.get('reason'),
                     fallback='discover_series')
        results.append(res)
    statuses = {r['status'] for r in results}
    if not statuses:
        overall = 'not_found'
    elif statuses == {'hit'}:
        overall = 'hit'
    elif 'ambiguous' in statuses:
        overall = 'ambiguous'
    else:
        overall = 'not_found'
    return results, overall


def fallback_hint(query):
    """台账没给出答案时，给出下一步该跑什么（不自动执行，留给 agent 判断）。"""
    return {
        'action': 'fallback_to_discover',
        'reason': '台账未命中或命中不唯一',
        'commands': [
            f'node scripts/discover_series.mjs --model "{query}"',
            'node scripts/discover_series.mjs --brand-list   # 车系名不含品牌前缀时，先查品牌名 → brandId',
        ],
        'note': ('discover 结果拿到 series_id 后请回写台账请求：'
                 'python3 scripts/sync_series_ledger.py --report-missing'),
    }


def verify_against_ledger(json_path, ledger, name=None, brand_table=None):
    """用抓取结果核对台账：车系名是否一致 + 车款数是否吻合。

    返回 dict: {status: ok|warn|error|unknown, ...}
    """
    with open(json_path, 'r', encoding='utf-8') as fh:
        data = json.load(fh)
    sid = str(data.get('series_id') or '').strip()
    sname = (data.get('series_name') or '').strip()
    specs = data.get('specs') or []
    actual_count = len(specs)

    entry = None
    via = None
    if name:
        res = SL.match(name, ledger, brand_table)
        if res['status'] == 'hit':
            entry = SL.lookup_by_sid(res['series_id'], ledger)
            via = f"name:{name}({res['matched_by']})"
    if entry is None and sid:
        entry = SL.lookup_by_sid(sid, ledger)
        via = via or f'sid:{sid}'
    if entry is None:
        return {'status': 'unknown', 'level': 'info',
                'series_id': sid, 'actual_series_name': sname,
                'actual_trim_count': actual_count,
                'message': f'台账里没有 series_id {sid or "(空)"} 的条目，无法校验（台账可能滞后或 id 已变更）'}

    chk = SL.check_trim_count(entry, actual_count, actual_name=sname or None)
    chk['via'] = via
    chk['source'] = 'ledger'
    SL.audit('trim_check', series_id=entry['series_id'],
             ledger_series_name=entry['base_name'], actual_series_name=sname,
             expected=entry['trim_count'], actual=actual_count,
             level=chk['status'], message=chk.get('message'))
    return chk


# ---------------------------------------------------------------- 自测
def _run_tests():
    print('=' * 66)
    print('resolve_series_id.py 单元自测')
    print('=' * 66)
    ledger = SL.load_ledger()
    brands = SL.load_brands()
    print(f'  台账载入: {ledger["rows"]} 车系, 索引 {len(ledger["index"])} 条')

    # t1 台账内·精确命中
    r = SL.match('猛士X700', ledger, brands)
    assert r['status'] == 'hit' and r['matched_by'] == 'exact', f't1 fail: {r}'
    assert r['series_id'].isdigit(), f't1 sid fail: {r}'
    print(f'  ✓ t1 精确命中: 猛士X700 → sid={r["series_id"]} 车款数={r["trim_count"]}')

    # t2 台账内·带品牌前缀（台账名不带品牌 → 需剥离）
    r2 = SL.match('特斯拉ModelY', ledger, brands)
    assert r2['status'] == 'hit', f't2 fail: {r2}'
    assert r2['matched_by'] in ('brand_strip', 'exact'), f't2 matched_by fail: {r2}'
    print(f'  ✓ t2 品牌前缀: 特斯拉ModelY → {r2["series_name"]} sid={r2["series_id"]} ({r2["matched_by"]})')

    # t3 全角/空格/大小写归一化
    r3 = SL.match('猛士　X７００', ledger, brands)
    assert r3['status'] == 'hit' and r3['series_id'] == r['series_id'], f't3 fail: {r3}'
    print(f'  ✓ t3 归一化: "猛士　X７００" → sid={r3["series_id"]}')

    # t4 台账外 → not_found（触发回落）
    r4 = SL.match('猛士X9999', ledger, brands)
    assert r4['status'] == 'not_found', f't4 fail: {r4}'
    print(f'  ✓ t4 台账外: 猛士X9999 → not_found（需回落 discover）')

    # t5 歧义 → ambiguous 且并列候选，不猜
    r5 = SL.match('理想L', ledger, brands)
    assert r5['status'] == 'ambiguous' and len(r5['candidates']) >= 2, f't5 fail: {r5}'
    print(f'  ✓ t5 歧义: "理想L" → {r5["candidate_count"]} 个候选（不猜，交人工）')

    # t6 停售标记不影响命中
    r6 = SL.match('宋 (停售)', ledger, brands)
    assert r6['status'] == 'hit', f't6 fail: {r6}'
    print(f'  ✓ t6 停售标记: "宋 (停售)" → {r6["series_name"]} sid={r6["series_id"]}')

    # t7 车款数校验：一致 → ok
    e = SL.lookup_by_sid(r['series_id'], ledger)
    c1 = SL.check_trim_count(e, e['trim_count'])
    assert c1['status'] == 'ok', f't7 fail: {c1}'
    # t8 车款数校验：明显不符 → warn
    c2 = SL.check_trim_count(e, max(1, e['trim_count'] // 3))
    assert c2['status'] == 'warn', f't8 fail: {c2}'
    # t9 名称对不上 → error
    c3 = SL.check_trim_count(e, e['trim_count'], actual_name='完全不相干的车')
    assert c3['status'] == 'error', f't9 fail: {c3}'
    print(f'  ✓ t7/t8/t9 车款数校验: 一致→ok / 偏差→warn / 名称不符→error')

    # t11 连字符/下划线/空格等价（用户常写「猛士M-HUNTER」，台账存「猛士M HUNTER」）
    r11 = SL.match('猛士M-HUNTER', ledger, brands)
    assert r11['status'] == 'hit', f't11 fail: {r11}'
    assert r11['series_id'] == '7668', f't11 sid fail: {r11}'
    r11b = SL.match('猛士M_HUNTER', ledger, brands)
    assert r11b['status'] == 'hit' and r11b['series_id'] == '7668', f't11b fail: {r11b}'
    print(f'  ✓ t11 分隔符归一化: "猛士M-HUNTER"/"猛士M_HUNTER" → sid={r11["series_id"]}')

    # t12 型号代码不同 → ambiguous（不能把「捷途旅行者7」命中成旧的「捷途旅行者」）
    r12 = SL.match('捷途旅行者7', ledger, brands)
    assert r12['status'] == 'ambiguous', f't12 fail: {r12}'
    assert all(c['series_id'] != '8840' for c in r12['candidates']), f't12 cand fail: {r12}'
    # t13 查询是更长型号的前缀 → ambiguous（聚星 ≠ 聚星新能源）
    r13 = SL.match('依维柯聚星', ledger, brands)
    assert r13['status'] in ('not_found', 'ambiguous'), f't13 fail: {r13}'
    # t14 蔚来ES9 在台账里 → 精确命中，不能被 ES8 抢走
    r14 = SL.match('蔚来ES9', ledger, brands)
    assert r14['status'] == 'hit' and r14['series_id'] == '8509', f't14 fail: {r14}'
    print(f'  ✓ t12/t13/t14 型号代码区分: 捷途旅行者7→ambiguous / 蔚来ES9→sid={r14["series_id"]}')

    # t10 audit log 写入
    SL.audit('self_test', marker='resolve_series_id')
    assert os.path.isfile(SL.AUDIT_LOG), 't10: audit log 未生成'
    print(f'  ✓ t10 audit log: {SL.AUDIT_LOG}')

    print('=' * 66)
    print('全部 14 个 case 通过 ✓')
    print('=' * 66)


# ---------------------------------------------------------------- CLI
def main(argv):
    args = argv[1:]
    if not args:
        print(__doc__)
        return EXIT_USAGE
    if '--test' in args:
        _run_tests()
        return EXIT_OK

    names, sid, verify_json, json_out = [], None, None, None
    brand = None
    i = 0
    while i < len(args):
        a = args[i]
        if a == '--name':
            i += 1
            if i >= len(args):
                print('[ERROR] --name 需要一个值', file=sys.stderr)
                return EXIT_USAGE
            names.append(args[i])
        elif a == '--sid':
            i += 1
            sid = args[i] if i < len(args) else None
        elif a == '--brand':
            i += 1
            if i >= len(args):
                print('[ERROR] --brand 需要一个值', file=sys.stderr)
                return EXIT_USAGE
            brand = args[i]
        elif a == '--verify-json':
            i += 1
            verify_json = args[i] if i < len(args) else None
        elif a == '--json-out':
            i += 1
            json_out = args[i] if i < len(args) else None
        elif a in ('-h', '--help'):
            print(__doc__)
            return EXIT_OK
        else:
            print(f'[ERROR] 未知参数: {a}', file=sys.stderr)
            return EXIT_USAGE
        i += 1

    if not names and not sid and not verify_json and not brand:
        print('[ERROR] 至少要给 --name / --sid / --brand / --verify-json 之一', file=sys.stderr)
        return EXIT_USAGE

    try:
        ledger = SL.load_ledger()
    except FileNotFoundError as e:
        out = {'status': 'ledger_unavailable', 'source': 'ledger', 'error': str(e),
               'action': 'sync_ledger_then_retry',
               'command': 'python3 scripts/sync_series_ledger.py'}
        print(json.dumps(out, ensure_ascii=False))
        return EXIT_NO_LEDGER
    brands = SL.load_brands()

    out = {
        'ledger': {
            'source': SL.UPSTREAM_REPO,
            'local_path': ledger['path'],
            'rows': ledger['rows'],
            'license': SL.UPSTREAM_LICENSE,
        }
    }

    # --- 校验模式
    if verify_json:
        if not os.path.isfile(verify_json):
            print(f'[ERROR] 抓取 JSON 不存在: {verify_json}', file=sys.stderr)
            return EXIT_USAGE
        chk = verify_against_ledger(verify_json, ledger,
                                    name=names[0] if names else None,
                                    brand_table=brands)
        out['verify'] = chk
        out['status'] = chk['status']
        text = json.dumps(out, ensure_ascii=False)
        if json_out:
            with open(json_out, 'w', encoding='utf-8') as fh:
                fh.write(text)
        print(text)
        if chk['status'] == 'error':
            return EXIT_AMBIG
        return EXIT_OK

    # --- 按品牌列车系
    if brand:
        br = SL.list_by_brand(brand, ledger, brands)
        out['brand'] = br
        out['status'] = br['status']
        if br['status'] == 'hit':
            SL.audit('ledger_hit', query=f'brand:{brand}', brand=br.get('brand'),
                     series_count=br.get('series_count'), matched_by='brand_prefix')
        else:
            SL.audit('ledger_miss', query=f'brand:{brand}', reason=br.get('reason'),
                     fallback='discover_series')
            out['fallback'] = br.get('fallback') or fallback_hint(brand)
        text = json.dumps(out, ensure_ascii=False)
        if json_out:
            with open(json_out, 'w', encoding='utf-8') as fh:
                fh.write(text)
        print(text)
        return EXIT_OK if br['status'] == 'hit' else EXIT_MISS

    # --- 按 sid 反查
    if sid:
        e = SL.lookup_by_sid(sid, ledger)
        if e:
            out['by_sid'] = {'status': 'hit', 'source': 'ledger', 'series_id': e['series_id'],
                             'series_name': e['base_name'], 'trim_count': e['trim_count'],
                             'discontinued': e['discontinued'], 'url': e['url']}
            SL.audit('ledger_hit', query=f'sid:{sid}', series_id=e['series_id'],
                     series_name=e['base_name'], matched_by='by_sid')
            out['status'] = 'hit'
            text = json.dumps(out, ensure_ascii=False)
            print(text)
            return EXIT_OK
        out['by_sid'] = {'status': 'not_found', 'source': 'ledger',
                         'series_id': sid, 'reason': f'台账里没有 series_id {sid}'}
        SL.audit('ledger_miss', query=f'sid:{sid}', reason='台账无此 id',
                 fallback='discover_series')
        out['status'] = 'not_found'
        print(json.dumps(out, ensure_ascii=False))
        return EXIT_MISS

    # --- 按名字查
    results, overall = resolve_names(names, ledger, brands)
    out['results'] = results
    out['status'] = overall
    if overall != 'hit':
        out['fallback'] = fallback_hint(names[0] if names else '')
    text = json.dumps(out, ensure_ascii=False)
    if json_out:
        with open(json_out, 'w', encoding='utf-8') as fh:
            fh.write(text)
    print(text)
    if overall == 'hit':
        return EXIT_OK
    if overall == 'ambiguous':
        return EXIT_AMBIG
    return EXIT_MISS


if __name__ == '__main__':
    sys.exit(main(sys.argv))

