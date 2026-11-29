#!/usr/bin/env python3
"""
series_ledger.py — 全车系台账（brands.csv）加载 / 归一化 / 匹配 核心模块

台账来源
--------
上游项目: https://github.com/swoiow/autohome   (文件: brands.csv)
生成方式: 上游每月用 GitHub Actions 重扫汽车之家车系树，产出「车系名 / series_id / URL」全量目录
本地副本: <skill>/references/series_ledger/brands.csv   ← 运行时零网络读取
云盘源文: 指定文件存储 用户指定存储目录/_series_ledger/brands.csv
刷新命令: python3 scripts/sync_series_ledger.py

许可与署名（上游 LICENSE 原文结论）
--------------------------------
- 代码 Apache-2.0；数据文件与数据集 CC BY 4.0；任何使用须署名 PyLab.me。
- 本台账属上游「数据」部分 → 按 CC BY 4.0 使用，署名 PyLab.me。
- 台账内数据的原始实体版权归汽车之家所有；CC BY 4.0 是上游作者的再许可声明。
- 引用建议表述：「车系目录数据来自 swoiow/autohome（CC BY 4.0，署名 PyLab.me），原始数据版权归汽车之家所有。」

台账字段（brands.csv）
----------------------
第 1 行为 pandas 无名表头 `0,1,2`，其后每行 3 列：
  col0 = 车系名，形如「问界M5 (19)」「AC Schnitzer X5 (停售) (1)」
         → 尾部括号是车款数；基础名里可能带「(停售)」标记
  col1 = series_XXXX（取数字部分即汽车之家 series_id）
  col2 = https://car.autohome.com.cn/price/series-XXXX.html

本模块提供
----------
load_ledger / normalize / match / lookup_by_sid / check_trim_count
全部无网络依赖，纯本地 CSV 读取。
"""
import csv
import io
import json
import os
import re
import unicodedata

import sys  # noqa: E402  v-portable: 引入 paths 模块
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paths  # noqa: E402  v-portable: 缓存/审计目录可移植解析

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LEDGER_DIR = os.path.join(SKILL_DIR, 'references', 'series_ledger')
LEDGER_CSV = os.path.join(LEDGER_DIR, 'brands.csv')
BRAND_PATH = os.path.join(LEDGER_DIR, 'brand_aliases.json')
CONFIG_PATH = os.path.join(LEDGER_DIR, 'ledger_config.json')

AUDIT_LOG = os.path.join(paths.audit_dir(), 'series_ledger.log')

# 上游归属信息（写进台账派生文件与交付说明）
UPSTREAM_REPO = 'https://github.com/swoiow/autohome'
UPSTREAM_LICENSE = {
    'code': 'Apache-2.0',
    'data': 'CC BY 4.0',
    'attribution': 'PyLab.me',
    'note': '台账属上游「数据」部分，按 CC BY 4.0 使用并署名 PyLab.me；原始数据实体版权归汽车之家所有。',
}

_NAME_RE = re.compile(r'^(?P<base>.*?)\s*\((?P<cnt>\d+)\)$')
_DISCONTINUED_RE = re.compile(r'[（(]\s*停售\s*[）)]')

# L4 模糊包含匹配时允许的最大长度差（超出则不算候选）
CONTAINS_MAX_DIFF = 4


# ---------------------------------------------------------------- 归一化
def normalize(text):
    """把车系名/用户输入归一化成可比较的 key。

    处理：全角→半角(NFKC)、去所有空白(含 U+3000)、去中点、去连字符/下划线/斜杠等分隔符、
    去「(停售)」标记、去尾部车款数括号、统一小写。
    """
    if text is None:
        return ''
    s = unicodedata.normalize('NFKC', str(text))
    s = _DISCONTINUED_RE.sub('', s)
    s = s.replace('·', '').replace('・', '').replace('•', '')
    s = re.sub(r'\s+', '', s)
    # 分隔符与空格等价: 「猛士M-HUNTER」≡「猛士M HUNTER」≡「猛士M_HUNTER」
    s = re.sub(r'[-_/–—]', '', s)
    s = _NAME_RE.sub(lambda m: m.group('base'), s)   # 尾部 (数字) 车款数
    return s.lower()


def base_name(raw_name):
    """从台账原始名拆出基础名与车款数。'问界M5 (19)' → ('问界M5', 19)"""
    s = unicodedata.normalize('NFKC', str(raw_name)).strip()
    m = _NAME_RE.match(s)
    if not m:
        return s, None
    base = m.group('base').strip()
    return base, int(m.group('cnt'))


# ---------------------------------------------------------------- 台账加载
def load_ledger(path=None):
    """读取本地台账 CSV。

    返回:
      {'path':..., 'rows': int, 'entries': [...], 'index': {norm_base: entry},
       'by_sid': {sid: entry}, 'meta': {...}}
    entry 结构:
      {'raw_name','base_name','norm','series_id','url','trim_count','discontinued'}
    """
    path = path or LEDGER_CSV
    if not os.path.isfile(path):
        raise FileNotFoundError(f'台账文件不存在: {path}（先跑 scripts/sync_series_ledger.py 同步）')
    with open(path, 'rb') as fh:
        raw = fh.read()
    text = raw.decode('utf-8-sig')
    rows = list(csv.reader(io.StringIO(text)))
    if rows and rows[0] and rows[0][0].strip() == '0':
        rows = rows[1:]                       # 去掉 pandas 无名表头行

    entries, index, by_sid = [], {}, {}
    for r in rows:
        if len(r) < 2 or not r[1].strip():
            continue
        raw_name = r[0].strip()
        m = re.search(r'series_(\d+)', r[1])
        sid = m.group(1) if m else r[1].strip()
        base, cnt = base_name(raw_name)
        entry = {
            'raw_name': raw_name,
            'base_name': base,
            'norm': normalize(base),
            'series_id': sid,
            'url': r[2].strip() if len(r) > 2 else '',
            'trim_count': cnt,
            'discontinued': bool(_DISCONTINUED_RE.search(unicodedata.normalize('NFKC', raw_name))),
        }
        entries.append(entry)
        index.setdefault(entry['norm'], entry)
        by_sid.setdefault(sid, entry)
    return {
        'path': path,
        'rows': len(entries),
        'entries': entries,
        'index': index,
        'by_sid': by_sid,
        'meta': _ledger_meta(path),
    }


def _ledger_meta(path):
    """从文件 mtime + 大小 + 行数读出本地台账的元信息（不联网）。"""
    st = os.stat(path)
    return {
        'path': path,
        'bytes': st.st_size,
        'mtime': st.st_mtime,
        'upstream': UPSTREAM_REPO,
        'license': UPSTREAM_LICENSE,
    }


# ---------------------------------------------------------------- 品牌前缀
def load_brands(path=None):
    """读品牌表：brands(规范品牌名列表) + aliases(别名→规范名) + model_aliases(车系别名)。"""
    path = path or BRAND_PATH
    if not os.path.isfile(path):
        return {'brands': [], 'aliases': {}, 'model_aliases': {}}
    with open(path, 'r', encoding='utf-8') as fh:
        data = json.load(fh)
    data.setdefault('brands', [])
    data.setdefault('aliases', {})
    data.setdefault('model_aliases', {})
    return data


def _brand_prefixes(brand_table):
    """品牌前缀候选（长→短），含别名原形。"""
    cands = set()
    for b in brand_table.get('brands', []):
        cands.add(b)
    for alias in brand_table.get('aliases', {}):
        cands.add(alias)
    return sorted(cands, key=lambda s: (-len(normalize(s)), s))


def strip_brand_prefix(query_norm, brand_table):
    """尝试从已归一化的查询串剥掉品牌前缀。

    返回 (剩余归一化串, 品牌词) 或 (None, None)。
    注意：只做「前缀整段剥离」，剥离后必须能在台账里精确命中才采信，
    因此不会把「长安启源」误剥成「欧尚」这类碎片。
    """
    for cand in _brand_prefixes(brand_table):
        cn = normalize(cand)
        if not cn or cn == query_norm:
            continue
        if query_norm.startswith(cn):
            rest = query_norm[len(cn):]
            if len(rest) >= 1:
                return rest, cand
    return None, None


# ---------------------------------------------------------------- 匹配
def match(query, ledger, brand_table=None):
    """按车型名在台账里定位 series_id。

    匹配层级（自上而下，命中即停）：
      L1 exact        归一化后完全相等
      L2 model_alias  显式车系别名表
      L3 brand_strip  剥掉品牌前缀后完全相等（如「比亚迪汉」→「汉」）
      L4 contains     互相包含（唯一命中才采信，多个 → ambiguous 并列交人工）

    返回 dict:
      status: hit | ambiguous | not_found
      matched_by: exact | model_alias | brand_strip | contains
      series_id / series_name / trim_count / discontinued / url
      candidates: [entry, ...]（ambiguous 时给出并列候选）
    """
    brand_table = brand_table if brand_table is not None else load_brands()
    q = normalize(query)
    index = ledger['index']

    if not q:
        return {'status': 'not_found', 'matched_by': None, 'query': query,
                'reason': '查询串归一化后为空'}

    # L1 exact
    hit = index.get(q)
    if hit:
        return _hit(hit, 'exact', query)

    # L2 model alias
    alias_map = {normalize(k): v for k, v in brand_table.get('model_aliases', {}).items()}
    alias_target = alias_map.get(q)
    if alias_target:
        hit = index.get(normalize(alias_target))
        if hit:
            return _hit(hit, 'model_alias', query, extra={'alias': alias_target})

    # L3 brand prefix strip
    rest, brand = strip_brand_prefix(q, brand_table)
    if rest:
        hit = index.get(rest)
        if hit:
            return _hit(hit, 'brand_strip', query, extra={'stripped_brand': brand,
                                                           'stripped_to': hit['base_name']})

    # L4 contains —— 必须同时满足「长度差 ≤ CONTAINS_MAX_DIFF」。
    # 不加这条约束时，"猛士X9999" 会被台账里的 "猛士"(停售) 吞掉（子串 "猛士"），
    # 属于危险的误配；台账里跨品牌同名车系极多（Model 3 / L6 / 夏 ...），模糊命中尤其要收紧。
    cands = [e for e in ledger['entries']
              if e['norm'] and (e['norm'] in q or q in e['norm'])
              and abs(len(e['norm']) - len(q)) <= CONTAINS_MAX_DIFF]
    # 去重（同一 norm 只留一条）
    seen, uniq = set(), []
    for e in cands:
        if e['norm'] in seen:
            continue
        seen.add(e['norm'])
        uniq.append(e)
    if len(uniq) == 1:
        c = uniq[0]
        # 「互相包含」不等于「同一个车」：
        #   - 查询比候选长，差额是型号代码（数字或大写字母，如 捷途旅行者7 vs 捷途旅行者 / 蔚来ES9 vs 蔚来ES8）
        #   - 候选比查询长（查询是更长型号的前缀，如 依维柯聚星 vs 依维柯聚星新能源）
        # 这两种都指向**不同的车**，必须并列候选交人工，绝不能当作命中。
        if len(c['norm']) < len(q):
            extra = q[len(c['norm']):]
            code_like = extra[:1].isdigit() or (extra[:1].isalpha() and extra[:1].isupper())
            if code_like:
                return {'status': 'ambiguous', 'matched_by': 'contains', 'query': query,
                        'series_id': None, 'candidates': uniq[:20], 'candidate_count': len(uniq),
                        'reason': (f'台账里的「{c["base_name"]}」与查询「{query}」只差型号代码「{extra}」，'
                                   f'指向不同车系，不能当作命中 —— 请确认车系全名')}
        elif len(c['norm']) > len(q):
            return {'status': 'ambiguous', 'matched_by': 'contains', 'query': query,
                    'series_id': None, 'candidates': uniq[:20], 'candidate_count': len(uniq),
                    'reason': (f'台账里的「{c["base_name"]}」比查询「{query}」更具体（多「{c["norm"][len(q):]}」），'
                               f'可能是另一款车 —— 请确认车系全名')}
        return _hit(c, 'contains', query, extra={'note': '模糊包含命中，建议核对车系名'})
    if len(uniq) > 1:
        uniq.sort(key=lambda e: (-len(e['norm']), e['norm']))
        return {'status': 'ambiguous', 'matched_by': 'contains', 'query': query,
                'series_id': None, 'candidates': uniq[:20],
                'candidate_count': len(uniq),
                'reason': f'台账中有 {len(uniq)} 个车系名与「{query}」互相包含，无法唯一确定'}

    return {'status': 'not_found', 'matched_by': None, 'query': query,
            'reason': f'台账（{ledger["rows"]} 车系）中无「{query}」的精确/别名/含品牌前缀/包含匹配'}


def list_by_brand(brand_query, ledger, brand_table=None):
    """按品牌列出台账里的全部车系（替代 discover_series.mjs --search 的浏览器路径）。

    品牌名先在 brand_aliases.json 里归一（别名 → 规范名），再按归一化前缀匹配车系名。
    返回 dict:
      status: hit | not_found
      brand: 命中的品牌前缀
      series: [{series_id, series_name, trim_count, discontinued, url}, ...]
    """
    brand_table = brand_table if brand_table is not None else load_brands()
    brands = brand_table.get('brands', [])
    aliases = brand_table.get('aliases', {})

    q = normalize(brand_query)
    canon = None
    for b in brands:
        if normalize(b) == q:
            canon = b
            break
    if canon is None:
        for alias, target in aliases.items():
            if normalize(alias) == q:
                canon = target
                break
    if canon is None:
        # 品牌表里没有精确项 → 允许前缀模糊（取最长匹配的那个品牌）
        cands = [b for b in brands if normalize(b).startswith(q)] if q else []
        canon = max(cands, key=lambda b: len(normalize(b))) if cands else None

    if not canon:
        return {'status': 'not_found', 'brand': None, 'series': [],
                'reason': f'品牌表里没有「{brand_query}」，也没找到前缀匹配的品牌'}

    cn = normalize(canon)
    series = []
    for e in ledger['entries']:
        if e['norm'].startswith(cn):
            series.append({'series_id': e['series_id'], 'series_name': e['base_name'],
                           'trim_count': e['trim_count'], 'discontinued': e['discontinued'],
                           'url': e['url']})
    series.sort(key=lambda x: (x['discontinued'], x['series_name']))
    if not series:
        # 台账的车系名列**不一定**带品牌前缀（特斯拉系叫「Model Y」、别克叫「君威」…），
        # 品牌归属信息不在 brands.csv 里。这种品牌查不到车系列举 → 如实返回，
        # 由调用方回落到 discover_series.mjs --search（浏览器路径）。
        return {'status': 'not_found', 'brand': canon, 'brand_prefix': cn,
                'series_count': 0, 'series': [],
                'reason': (f'台账里没有以「{canon}」开头命名的车系 —— brands.csv 不含品牌字段，'
                           f'该品牌车系名不带品牌前缀（如特斯拉系叫「Model Y」）'),
                'fallback': {'action': 'fallback_to_discover',
                             'commands': ['node scripts/discover_series.mjs --brand-list   # 查该品牌名对应的 brandId',
                                          f'node scripts/discover_series.mjs --brand <brandId> --search "{canon}"']}}
    return {'status': 'hit', 'brand': canon, 'brand_prefix': cn,
            'series_count': len(series), 'series': series}


def _hit(entry, matched_by, query, extra=None):
    out = {
        'status': 'hit',
        'matched_by': matched_by,
        'query': query,
        'series_id': entry['series_id'],
        'series_name': entry['base_name'],
        'raw_name': entry['raw_name'],
        'trim_count': entry['trim_count'],
        'discontinued': entry['discontinued'],
        'url': entry['url'],
    }
    if extra:
        out.update(extra)
    return out


def lookup_by_sid(series_id, ledger):
    """按 series_id 反查台账条目（用于校验抓取结果是否就是台账里那个车系）。"""
    e = ledger['by_sid'].get(str(series_id).strip())
    return e


# ---------------------------------------------------------------- 车款数校验
def check_trim_count(entry, actual_count, actual_name=None):
    """台账车款数 vs 实际抓取车款数的一致性校验。

    台账是月度快照，存在滞后（新增车款 / 停售），因此只有「明显不符」才告警：
      - 名称完全对不上 → error（series_id 可能指向了别的车系）
      - 车款数偏差 ≥3 款且相对偏差 ≥35% → warn（台账严重滞后 或 抓取异常）
      - 其余 → ok
    """
    res = {'status': 'ok', 'series_id': entry['series_id'],
           'ledger_series_name': entry['base_name'],
           'expected_trim_count': entry['trim_count'],
           'actual_trim_count': actual_count, 'level': 'info', 'message': ''}
    if entry['trim_count'] is None:
        res['status'] = 'unknown'
        res['message'] = '台账未记录车款数，无法校验'
        return res

    if actual_name:
        an, ln = normalize(actual_name), entry['norm']
        if an != ln:
            res['status'] = 'error'
            res['level'] = 'error'
            res['actual_series_name'] = actual_name
            res['message'] = (f'抓取到的车系名「{actual_name}」与台账「{entry["base_name"]}」不一致 '
                               f'(series_id {entry["series_id"]}) —— 台账 id 可能已变更，请人工确认')
            return res

    diff = actual_count - entry['trim_count']
    rel = abs(diff) / max(entry['trim_count'], 1)
    res['diff'] = diff
    res['rel_diff'] = round(rel, 3)
    expected = entry['trim_count']

    if diff < 0:
        # 抓到的车款比台账少 —— 可疑：可能 series_id 指向了别的车系，或抓取不全
        if rel >= 0.30 and abs(diff) >= 2:
            res['status'] = 'warn'
            res['level'] = 'warn'
            res['message'] = (f'抓取 {actual_count} 款 vs 台账 {expected} 款，少 {abs(diff)} 款'
                               f'（{rel:.0%}）—— 台账为月度快照本应只会滞后不该变少，'
                               f'请人工确认 series_id {entry["series_id"]} 是否仍指向「{entry["base_name"]}」')
        else:
            res['message'] = f'车款数基本吻合（台账 {expected} / 实际 {actual_count}）'
    elif diff > 0:
        # 比台账多 —— 通常是台账滞后（新车款），差太多才提示刷新台账
        if rel >= 0.50 and abs(diff) >= 5:
            res['status'] = 'warn'
            res['level'] = 'warn'
            res['message'] = (f'抓取 {actual_count} 款 vs 台账 {expected} 款，多 {diff} 款'
                               f'（{rel:.0%}）—— 台账明显滞后，建议跑 scripts/sync_series_ledger.py 刷新')
        else:
            res['message'] = f'车款数吻合（台账 {expected} / 实际 {actual_count}，台账滞后属正常）'
    else:
        res['message'] = f'车款数一致（台账 {expected} / 实际 {actual_count}）'
    return res


# ---------------------------------------------------------------- audit log
def audit(event, **fields):
    """写一行 JSONL 到 应用数据目录/.audit/series_ledger.log（留痕台账命中/回落）。"""
    import time
    rec = {'ts': time.strftime('%Y-%m-%dT%H:%M:%S%z'), 'event': event}
    rec.update(fields)
    try:
        os.makedirs(os.path.dirname(AUDIT_LOG), exist_ok=True)
        with open(AUDIT_LOG, 'a', encoding='utf-8') as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + '\n')
    except Exception:
        pass
    return rec

