#!/usr/bin/env python3
"""
从已有配置表 xlsx 读回「汽车之家 series_id」 v0.0.16 新增

用途:
    刷新 / 补抓同一车型时, **默认先读该车型源表「车型概览」sheet 的「汽车之家 series_id」行**
    来定位 series_id, 不重跑 discover_series.mjs.
    只有该行缺失 / 不可用时, 才回退到 discover_series.mjs / probe_series.mjs (回退原因要说明).

来源表的取法 (agent 执行):
    storage-cli drive +download --as user --file-token <源表file_token> --output ./<车名>_配置表.xlsx
    python3 scripts/read_series_id.py ./<车名>_配置表.xlsx

用法:
    python3 read_series_id.py <xlsx路径> [--label "汽车之家 series_id"] [--sheet "车型概览"]
    python3 read_series_id.py --test

输出 (stdout, 一行 JSON):
    {"status": "ok",      "series_id": "7806", "sheet": "车型概览", "row": 9, "source": "xxx.xlsx"}
    {"status": "missing", "series_id": null,    "reason": "...", "source": "xxx.xlsx"}

退出码:
    0 = 读到 series_id
    3 = 没读到 (行缺失 / 值为空 / 文件不存在或不是 xlsx) —— 此时应回退 discover_series.mjs
    1 = 参数错误

依赖: openpyxl
"""
import json
import os
import sys

DEFAULT_LABEL = '汽车之家 series_id'
DEFAULT_SHEET = '车型概览'


def _cell_text(value):
    """把 cell 值转成干净字符串 (RichText / 数字 / None 都兼容)"""
    if value is None:
        return ''
    if isinstance(value, str):
        return value.strip()
    # openpyxl CellRichText: 取纯文本
    if hasattr(value, '__iter__') and not isinstance(value, (int, float)):
        try:
            return ''.join(str(getattr(b, 'text', b)) for b in value).strip()
        except TypeError:
            pass
    return str(value).strip()


def read_series_id(xlsx_path, label=DEFAULT_LABEL, sheet=DEFAULT_SHEET):
    """从 xlsx 里读 label 行的值.

    返回 dict:
      命中: {'status': 'ok', 'series_id': <str>, 'sheet': <sheet名>, 'row': <行号>, 'source': <path>}
      未命中: {'status': 'missing', 'series_id': None, 'reason': <原因>, 'source': <path>}

    查找顺序: 先找指定 sheet; 指定 sheet 不存在或没命中 → 扫全部 sheet.
    """
    from openpyxl import load_workbook

    if not os.path.isfile(xlsx_path):
        return {'status': 'missing', 'series_id': None, 'source': xlsx_path,
                'reason': f'文件不存在: {xlsx_path}'}
    if not xlsx_path.lower().endswith(('.xlsx', '.xlsm')):
        return {'status': 'missing', 'series_id': None, 'source': xlsx_path,
                'reason': f'不是 xlsx 文件: {xlsx_path}'}

    try:
        wb = load_workbook(xlsx_path, data_only=True)
    except Exception as e:
        return {'status': 'missing', 'series_id': None, 'source': xlsx_path,
                'reason': f'xlsx 打开失败: {type(e).__name__}: {e}'}

    def scan(ws):
        for row in ws.iter_rows(min_col=1, max_col=1):
            key = _cell_text(row[0].value)
            if key != label:
                continue
            r = row[0].row
            # 值列优先 B (概览页 value cell 合并 B:D); 依次兜底 C / D
            for col in (2, 3, 4):
                val = _cell_text(ws.cell(r, col).value)
                if val:
                    return r, val
            return r, ''
        return None, None

    candidates = []
    if sheet and sheet in wb.sheetnames:
        candidates.append(sheet)
    candidates.extend([s for s in wb.sheetnames if s not in candidates])

    saw_label_but_empty = False
    for name in candidates:
        ws = wb[name]
        r, val = scan(ws)
        if r is None:
            continue
        if not val:
            saw_label_but_empty = True
            continue
        return {'status': 'ok', 'series_id': val, 'sheet': name, 'row': r, 'source': xlsx_path}

    if saw_label_but_empty:
        reason = (f'「{label}」行存在但值为空 (旧表在 v0.0.15 回填前生成, 或曾被放行写入缺失标记) '
                  f'→ 需回退 discover_series.mjs 重新定位')
    else:
        reason = (f'xlsx 中未找到「{label}」行 (该表不是本 skill 生成的配置表, '
                  f'或为 v0.0.15 之前的老表) → 需回退 discover_series.mjs 重新定位')
    return {'status': 'missing', 'series_id': None, 'reason': reason, 'source': xlsx_path}


def _run_tests():
    """自测: 合并单元格命中 / 缺行 / 空值 / 多 sheet 兜底"""
    import tempfile
    from openpyxl import Workbook

    print('=' * 60)
    print('read_series_id.py v0.0.16 单元自测')
    print('=' * 60)

    tmpdir = tempfile.mkdtemp(prefix='read_sid_')

    # t1: 车型概览 sheet, B:D 合并, 有值
    p1 = os.path.join(tmpdir, 'ok.xlsx')
    wb = Workbook()
    ws = wb.active
    ws.title = DEFAULT_SHEET
    ws['A8'] = '车型数量'
    ws['A9'] = DEFAULT_LABEL
    ws.merge_cells('B9:D9')
    ws['B9'] = '7806'
    wb.create_sheet('基本参数')['A1'] = '别的表'
    wb.save(p1)
    r = read_series_id(p1)
    assert r['status'] == 'ok' and r['series_id'] == '7806', f"t1 fail: {r}"
    assert r['row'] == 9, f"t1 row fail: {r}"
    print(f"  ✓ t1: 合并 B9:D9 → series_id=7806 (row={r['row']})")

    # t2: 没有该行 → missing + 回退原因
    p2 = os.path.join(tmpdir, 'nolabel.xlsx')
    wb2 = Workbook()
    wb2.active['A1'] = '车型数量'
    wb2.save(p2)
    r2 = read_series_id(p2)
    assert r2['status'] == 'missing' and r2['series_id'] is None, f"t2 fail: {r2}"
    assert 'discover_series' in r2['reason'], f"t2 未给回退原因: {r2}"
    print(f"  ✓ t2: 无该行 → missing + 回退原因 (discover_series.mjs)")

    # t3: 有该行但值为空 → missing + 原因
    p3 = os.path.join(tmpdir, 'empty.xlsx')
    wb3 = Workbook()
    ws3 = wb3.active
    ws3.title = DEFAULT_SHEET
    ws3['A9'] = DEFAULT_LABEL
    wb3.save(p3)
    r3 = read_series_id(p3)
    assert r3['status'] == 'missing' and r3['series_id'] is None, f"t3 fail: {r3}"
    print(f"  ✓ t3: 该行值为空 → missing (需回退重新定位)")

    # t4: 目标 sheet 不存在, 但别的 sheet 有该行 → 全表兜底命中
    p4 = os.path.join(tmpdir, 'other.xlsx')
    wb4 = Workbook()
    wb4.active.title = '别的表'
    ws4 = wb4.active
    ws4['A3'] = DEFAULT_LABEL
    ws4['B3'] = 5769
    wb4.save(p4)
    r4 = read_series_id(p4)
    assert r4['status'] == 'ok' and r4['series_id'] == '5769', f"t4 fail: {r4}"
    assert r4['sheet'] == '别的表', f"t4 sheet fail: {r4}"
    print(f"  ✓ t4: 目标 sheet 不存在 → 扫全表命中 5769 (sheet={r4['sheet']})")

    # t5: 文件不存在 → missing
    r5 = read_series_id(os.path.join(tmpdir, 'nope.xlsx'))
    assert r5['status'] == 'missing', f"t5 fail: {r5}"
    print("  ✓ t5: 文件不存在 → missing")

    print('=' * 60)
    print('全部 5 个 case 通过 ✓')
    print('=' * 60)


if __name__ == '__main__':
    if len(sys.argv) >= 2 and sys.argv[1] == '--test':
        _run_tests()
        sys.exit(0)
    if len(sys.argv) < 2:
        print('用法: python3 read_series_id.py <xlsx路径> [--label "汽车之家 series_id"] [--sheet "车型概览"]')
        print('      python3 read_series_id.py --test    # 单元自测')
        sys.exit(1)

    xlsx = sys.argv[1]
    label = DEFAULT_LABEL
    sheet = DEFAULT_SHEET
    if '--label' in sys.argv:
        i = sys.argv.index('--label')
        if i + 1 >= len(sys.argv):
            print('[ERROR] --label 需要一个值', file=sys.stderr)
            sys.exit(1)
        label = sys.argv[i + 1]
    if '--sheet' in sys.argv:
        i = sys.argv.index('--sheet')
        if i + 1 >= len(sys.argv):
            print('[ERROR] --sheet 需要一个值', file=sys.stderr)
            sys.exit(1)
        sheet = sys.argv[i + 1]

    result = read_series_id(xlsx, label=label, sheet=sheet)
    print(json.dumps(result, ensure_ascii=False))
    sys.exit(0 if result['status'] == 'ok' else 3)

