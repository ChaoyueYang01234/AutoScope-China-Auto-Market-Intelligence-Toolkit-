#!/usr/bin/env python3
"""
汽车之家 JSON → xlsx 转换工具 v0.0.16

变更:
- v0.0.16: 「汽车之家 series_id」落表从兜底升级为**强制项** (默认行为)
  - 概览页「汽车之家 series_id」行**必须**写入真实 id; JSON 缺 id 时**不再静默写 N/A**
  - 缺 id 默认行为: stderr 打 ERROR 说明原因 + 修法, **exit 2, 不生成 xlsx**
  - 显式放行: `--allow-missing-series-id` → 该行写「⚠ 缺失」(非 N/A) + stderr WARNING, exit 0
  - 显式注入: `--series-id <id>` → JSON 缺 id 时手工补上 (与 JSON 内 id 冲突时以命令行为准 + 提示)
  - 落表成功后 stdout 打印「✓ 汽车之家 series_id 已落表: <id> (来源: json|override)」
  - 新增 `read_series_id.py`: 从已有源表 xlsx 读回 series_id, 供刷新/补抓时默认复用
- v0.0.15: 「车型概览」sheet summary 区固化汽车之家 series_id
  - 在「车型数量」之后、销量行之前插入「汽车之家 series_id」行, 值取中间 JSON 顶层 `series_id`
  - 目的: 以后刷新配置 / 补抓车型可直接读该行拿 series_id, 不必再跑 discover_series.mjs 重新发现
  - v0.0.16 起该行缺值不再写 N/A (见上)
- v0.0.3: 首版 (概览/各 section sheet)
- v0.0.3.2: 销量占位字段 (N/A)
- v0.0.5: 销量手工回填 (openpyxl 写值)
- v0.0.7: 销量自动从懂车帝 API 拉 (调 fetch_sales.mjs)
- v0.0.9: section sheet 标配/选配/- 文字颜色区分
  - 标配 = 绿色加粗 (00B050)
  - 选配 = 橙色加粗 (ED7D31)
  - - = 灰色 (808080)
  - 普通值 = 深灰 (333333, 沿用)
  - 参数名 = 加粗深灰 (label_font, 沿用)
- v0.0.11: 选装包 cell (bag.optional/default) value 形如 "舒享升级包 (10000元)" → 橙色加粗
  - 检测: 匹配 ^.+\s*\(\d+元\)$ 即视为 bag cell
  - 与 "标配"/"选配"/"-" 标点检测互不干扰
- v0.0.12: 恢复 v0.0.9 三色 (适配 v0.0.10 后的多 p 拼接 cell) + HEX 颜色渲染
  - 三色恢复: `get_cell_state` 取首行状态, `标配 前后调节\n标配 靠背调节` 形如 cell 也能命中 标配
  - HEX 颜色: 选装包 sheet 的 外观颜色/内饰颜色 cell 走 CellRichText 渲染, "(#HEX)" 段用 HEX 表示的实际颜色
    单色 "(#596A6F)" → 整段用墨绿 / 双色 "(#000000/#D16D57)" → 括号用 default 黑, #000000 黑 + / default + #D16D57 橙 + ) default
    中文名 + 多行 \n 拼接走 default 深灰 (333333)
  - 兜底: 颜色 cell 解析失败回退到 v0.0.11 既有 string 赋值, 不影响其他功能
- v0.0.14: 历史销量累积 (按月叠加, 时间倒序)
  - 概览页销量行从 1 行改为多行, 每行一个月, 按时间倒序 (最新在最上面)
  - 新增 `fetch_sales_history(series_name, months_back=6)`: 循环调 fetch_sales 拿最近 N 月销量
  - 缓存机制复用 v0.0.7 (按月 JSON 缓存 7 天), 跑 6 月只 1 次 HTTP, 后续命中本地
  - 默认 6 个月; 环境变量 `AUTOHOME_SALES_HISTORY_MONTHS=12` 可覆盖
  - 单月未命中: 显示 N/A (其他月仍正常); 单月获取失败: 显示 N/A (兜底)
  - 颜色: 沿用 v0.0.5 加粗红字 (C00000), N/A 走 default 深灰 (333333)
  - 兜底: 老 xlsx 模板不受影响; 仅扩展概览页内容

用法:
    python3 json_to_xlsx.py <input.json> <output.xlsx> [--no-sales] [--series-id <id>] [--allow-missing-series-id]
    python3 json_to_xlsx.py --test    # 单元测试 (3 色 + RichText 解析 + 月份推算 + series_id 解析)

依赖: openpyxl
"""
import json
import sys
import re
import subprocess
import os
from datetime import datetime
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
from openpyxl.utils import get_column_letter
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.cell.text import InlineFont

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
import paths  # noqa: E402  v-portable: 缓存/审计目录可移植解析
FETCH_SALES = os.path.join(SCRIPT_DIR, 'fetch_sales.mjs')
SALES_CACHE_DIR = os.path.join(paths.cache_dir(), 'dongchedi_sales')
SALES_TTL_DAYS = 7
DEFAULT_HISTORY_MONTHS = 6  # v0.0.14: 默认拉最近 6 个月销量
# v1.0.18: 榜单深度。懂车帝 count 硬顶 100, 但 offset 翻页通畅(实测 >=600 个车系)。
# TOP100 只能命中 7.2% 的在售车系, TOP600 命中 36.0% (猛士 M817 在 #433, TOP100 永远拿不到)。
SALES_DEPTH = int(os.environ.get('AUTOHOME_SALES_DEPTH', '600'))
MATCH_AUDIT_LOG = os.path.join(paths.audit_dir(), 'dongchedi_match.log')
# 懂车帝把一个车系拆成 DM / EV / 增程多条; 同族合并才能拿到"车系总量"
POWER_TOKENS = ('DM', 'EV', 'PHEV', 'HEV', 'REEV', 'EREV', 'MHEV',
                '增程', '插混', '插电混动', '混动', '双擎', '纯电', '燃油', '油电混动')
# 车型变体词(不是动力类型): 目标带变体词而候选不带 → 视为不同车系, 不做近似匹配
# 例: autohome「AION S MAX」不能去匹配懂车帝「AION S」(实测会错配 1,542 辆)
VARIANT_TOKENS = ('MAX', 'PRO', 'PLUS', 'GT', '旅行版', '四驱', '越野', '长轴',
                  '轴距', '增强版', '智行版', 'ULTRA', '豪华', '旗舰')

# v0.0.12: HEX 颜色解析正则, 匹配 "(#HEX)" 或 "(#HEX/#HEX)" 形式
COLOR_PAREN_RE = re.compile(r'\((#[0-9A-Fa-f]{6}(?:\s*/\s*#[0-9A-Fa-f]{6})*)\)')


def sanitize(name):
    """Excel sheet 名称不能含 / \\ ? * [ ] : """
    if not name:
        return 'untitled'
    s = re.sub(r'[\\/\?\*\[\]:]', '_', str(name))
    return s[:31]  # Excel limit 31 chars


def find_param(sections, section_name_keyword, param_name):
    """在某个 section 中查找指定参数；返回所有不重复的值(用 / 拼接)"""
    for sec in sections:
        if section_name_keyword in sec['name']:
            for p in sec['params']:
                if param_name in p['name']:
                    vals = [v for v in p['values'] if v and v != '-']
                    seen = set()
                    uniq = []
                    for v in vals:
                        if v not in seen:
                            seen.add(v)
                            uniq.append(v)
                    return ' / '.join(uniq) if uniq else ''
    return ''


def current_yyyymm():
    return datetime.now().strftime('%Y%m')


def shift_month(year, month, delta):
    """返回 (year, month) 减去 delta 个月后的值. delta=1 表示上个月.
    处理跨年: (2026, 1, 1) → (2025, 12)
    """
    total = year * 12 + (month - 1) - delta
    return total // 12, (total % 12) + 1


def list_history_months(months_back, base_year=None, base_month=None):
    """v0.0.14: 生成最近 N 个月的 YYYYMM 列表 (按时间倒序, 最新在前).
    v1.0.19 修正 off-by-one: **基准月本身包含在窗口内**。
      旧语义 = base-1 … base-N (把"最新已发布月"自己漏掉了, 202610 的表永远停在 202609)
      新语义 = base   … base-N+1 (base 即"最新已发布月")
    base_year/base_month 默认为当前月; tests 用 base 覆盖.
    返回: ['202609', '202608', '202607', ...]
    """
    if base_year is None or base_month is None:
        now = datetime.now()
        base_year, base_month = now.year, now.month
    months = []
    for i in range(0, months_back):
        # 从 base 减去 i 个月 (i=0 → 基准月本身, i=months_back-1 → 最早)
        y, m = shift_month(base_year, base_month, i)
        months.append(f"{y}{m:02d}")
    return months


def sales_cache_fresh(month):
    """检查本地销量缓存是否新鲜"""
    p = os.path.join(SALES_CACHE_DIR, f'{month}.json')
    try:
        st = os.stat(p)
        age = (datetime.now().timestamp() - st.st_mtime) / 86400
        return age < SALES_TTL_DAYS
    except OSError:
        return False


def fetch_sales(month, refresh=False):
    """调 fetch_sales.mjs 拉懂车帝销量榜.
    v1.0.18: 缓存 / 月份校验 / 能量隔离全部收敛到 node 端(缓存键 = 月份+能量+深度),
    Python 只负责取回结果。深度默认 600 (AUTOHOME_SALES_DEPTH 可覆盖)。
    返回: { month, count, source, list: [{series_name, brand_name, count, rank, price, ...}] }
    """
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        out = os.path.join(td, f'sales_{month}.json')
        cmd = ['node', FETCH_SALES, '--month', month, '--depth', str(SALES_DEPTH), '--out', out]
        if refresh:
            cmd.append('--refresh')
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if result.returncode != 0:
            raise RuntimeError(f'fetch_sales.mjs failed (rc={result.returncode}): {result.stderr.strip()}')
        with open(out, encoding='utf-8') as f:
            return json.load(f)


def _norm(s):
    """名字规范化: 去空格/连字符/间隔号, 大写"""
    return re.sub(r'[\s\-·・]', '', (s or '')).upper()


def _strip_power_suffix(name):
    """去掉尾部动力类型后缀(纯电/DM/增程...), 得到"同族基名"。
    注意: GT / 旅行版 / Pro / Max 不属于动力类型, 不剥离 —— 避免把不同车系并到一起"""
    n = (name or '').strip()
    for tok in POWER_TOKENS:
        if n.upper().endswith(tok.upper()) and len(n) > len(tok):
            return n[:-len(tok)].strip()
    return n


def _strip_brand(name, brand):
    """去掉品牌前缀: 「奥迪A6L」+ brand=奥迪 → 「A6L"; 品牌对不上就不动"""
    b = (brand or '').strip()
    n = (name or '').strip()
    if b and n.upper().startswith(b.upper()):
        return n[len(b):].strip()
    return n


def _has_variant(name):
    """名字里是否含车型变体词(MAX/Pro/GT/旅行版...)"""
    n = (name or '').upper()
    return any(tok in n for tok in VARIANT_TOKENS)


def _audit_match(entry):
    """匹配结果写审计日志: 排查"这个车型销量为什么不见了"不用再靠人肉复现"""
    try:
        os.makedirs(os.path.dirname(MATCH_AUDIT_LOG), exist_ok=True)
        with open(MATCH_AUDIT_LOG, 'a', encoding='utf-8') as f:
            f.write(json.dumps({'ts': datetime.now().isoformat(timespec='seconds'), **entry}, ensure_ascii=False) + '\n')
    except Exception:
        pass


def match_sales(target_name, list_):
    """确定性匹配 (v1.0.18 重写, 替代旧的"按排名取第一个"的模糊匹配).

    tier 1 exact        : 名字完全相等
    tier 2 family       : 同族合并(懂车帝把车系拆成 DM/EV/增程多条) → 销量求和 = 车系总量
    tier 3 contains     : 唯一包含关系才接受(唯一候选)
    tier ambiguous      : 多个候选 → 返回 None + 写审计(留空, 不再靠排名瞎猜)

    返回 (item, tier); item 可能是同族合并后的合成 dict。
    """
    if not target_name or not list_:
        return None, 'not_found'
    t = target_name.strip()

    # tier 1: 同族合并 (基名相同) —— 懂车帝把一个车系拆成 DM/EV/增程多条, 求和才是"车系总量"
    base = _norm(_strip_power_suffix(t))
    if base:
        fam = [s for s in list_ if _norm(_strip_power_suffix(s.get('series_name', ''))) == base]
        if fam:
            fam.sort(key=lambda x: x.get('rank', 99999))
            total = sum(int(x.get('count', 0) or 0) for x in fam)
            merged = {
                'series_name': t,
                'matched_names': [x.get('series_name') for x in fam],
                'count': total,
                'rank': fam[0].get('rank'),
                'brand_name': fam[0].get('brand_name'),
            }
            return merged, ('family' if len(fam) > 1 else 'family_single')

    # tier 2: 完全相等
    for s in list_:
        if s.get('series_name') == t:
            return s, 'exact'

    # tier 3: 包含关系 —— 必须「去掉品牌前缀后同名」才认, 否则是不同变体/不同车型
    #   「特斯拉Model Y」→ 懂车帝「Model Y」✅ (只差品牌前缀)
    #   「奥迪A6L e-tron」→ 懂车帝「奥迪A6L」❌ (差的是动力/版本后缀)
    #   「AION S MAX」→ 懂车帝「AION S」❌ (差的是车型变体)
    cands = []
    for s in list_:
        sn = s.get('series_name', '')
        if sn and (t in sn or sn in t):
            cands.append(s)
    if len(cands) == 1:
        cand = cands[0]
        brand = cand.get('brand_name', '')
        rest_t = _strip_brand(t, brand)
        rest_c = _strip_brand(cand.get('series_name', ''), brand)
        if rest_t and rest_t == rest_c:
            return cand, 'contains'
        return None, 'variant_guard'
    if len(cands) > 1:
        cands.sort(key=lambda x: x.get('rank', 99999))
        return None, 'ambiguous'

    return None, 'not_found'


def resolve_latest_month():
    """v1.0.18: 解析"最新已发布月"(不是当月)。当月数据未发布, 接口会静默回退到上月"""
    try:
        data = fetch_sales('auto')
        m = str(data.get('month') or '')
        if re.match(r'^\d{6}$', m):
            return m
    except Exception:
        pass
    return None


def fallback_base_month():
    """基准月兜底: 拿不到"最新已发布月"时, 用"上一个自然月"。
    v1.0.19: list_history_months 已改成包含基准月, 所以兜底基准不能是当月
    (当月数据未发布, 会凭空多出一行 N/A)。"""
    now = datetime.now()
    y, m = shift_month(now.year, now.month, 1)
    return y, m


def fetch_sales_history(series_name, months_back=DEFAULT_HISTORY_MONTHS):
    """拉最近 N 个月销量并按月匹配 series_name.
    v1.0.18: 基准月改为"最新已发布月"(不是当月), 避免当月无数据被标成 N/A。
    v1.0.19: 窗口包含基准月本身 (修 off-by-one), 所以最新一行就是最新已发布月。
    返回 list[dict] (时间倒序, 最新在前):
        [{'month': '202610', 'month_label': '2026-10', 'sales_value': '71,337 (懂车帝 #1)', 'meta': (tier, rank, src_month)}, ...]
    缓存命中: 跑 6 月通常 0 次 HTTP (node 端按 月份+能量+深度 缓存 7 天)。
    单月失败/未命中/歧义 → sales_value='N/A', meta=None (其他月不受影响)。
    """
    latest = resolve_latest_month()
    if latest:
        months = list_history_months(months_back, int(latest[:4]), int(latest[4:]))
    else:
        fy, fm = fallback_base_month()
        months = list_history_months(months_back, fy, fm)
    results = []
    for m in months:
        month_label = f"{m[:4]}-{m[4:]}"
        sales_value = 'N/A'
        meta = None
        try:
            sales_data = fetch_sales(m)
            matched, tier = match_sales(series_name, sales_data.get('list', []))
            if matched:
                item = matched
                count = int(item.get('count', 0) or 0)
                rank = item.get('rank')
                if tier.startswith('family') and len(item.get('matched_names') or []) > 1:
                    sales_value = f"{count:,} (懂车帝 #{rank} +{len(item['matched_names']) - 1} 同族合并)"
                elif tier == 'contains':
                    sales_value = f"{count:,} (懂车帝 #{rank} 近似匹配)"
                else:
                    sales_value = f"{count:,} (懂车帝 #{rank})"
                meta = (tier, rank, sales_data.get('month', m))
                _audit_match({
                    'month': m, 'target': series_name, 'tier': tier,
                    'matched': item.get('matched_names') or [item.get('series_name')],
                    'rank': rank, 'count': count, 'in_top': True,
                })
                print(f"  ✓ 销量({month_label}): {series_name} → {count:,} 辆 "
                      f"(懂车帝 #{rank}, {tier})")
            else:
                _audit_match({
                    'month': m, 'target': series_name, 'tier': tier or 'not_found',
                    'matched': [], 'in_top': False,
                })
                if tier == 'ambiguous':
                    print(f"  - 销量({month_label}): {series_name} 匹配到多个条目(歧义) → 留空, 详见 audit")
                else:
                    print(f"  - 销量({month_label}): {series_name} 不在榜内 → N/A")
        except Exception as e:
            _audit_match({'month': m, 'target': series_name, 'tier': 'error', 'error': str(e)[:200]})
            print(f"  ! 销量({month_label}) 获取失败: {e}")
        results.append({
            'month': m,
            'month_label': month_label,
            'sales_value': sales_value,
            'meta': meta,
        })
    return results


# ========== v0.0.12: 颜色 + 三态辅助函数 ==========

def hex_to_argb(hex_str):
    """'#596A6F' → 'FF596A6F' (openpyxl ARGB, 8 位 = FF alpha + 6 RGB)"""
    h = hex_str[1:].upper() if hex_str.startswith('#') else hex_str.upper()
    return 'FF' + h


def get_cell_state(v):
    """v0.0.12: 判定 cell 状态. v0.0.10 之后, 座椅配置等 cell 形如 '标配 前后调节\n标配 靠背调节',
    不能用 v == '标配' 精确比较, 改用 startswith('标配') 检测首行.
    返回: 'standard' | 'optional' | 'none' | 'option_pkg' | 'normal'
    """
    if not v or not isinstance(v, str):
        return 'normal'
    # v0.0.11 选装包 cell: 整 cell 是 "舒享升级包 (10000元)" 单行格式, 优先匹配
    if re.match(r'^.+\s*\(\d+元\)$', v):
        return 'option_pkg'
    # 多行 cell: 取首行判定 (openpyxl 1 cell 只能 1 font style)
    first_line = v.split('\n')[0].strip()
    if first_line.startswith('标配'):
        return 'standard'
    if first_line.startswith('选配'):
        return 'optional'
    if first_line == '-':
        return 'none'
    return 'normal'


def build_color_rich_text(v):
    """v0.0.12: 颜色 cell 字符串 → CellRichText 对象, HEX 段用对应颜色渲染.
    输入: "山水绿 (#596A6F)\n霜雾灰 (#696F7A)" / "黑色/暮云橙 (#000000/#D16D57)"
    输出: CellRichText(列表 of TextBlock), 可直接赋给 cell.value
    兜底: 无括号/无 hex → 返回 None (调用方回退到普通字体赋值)
    """
    if not v or not isinstance(v, str) or '(' not in v:
        return None

    default_font = InlineFont(color='FF333333')  # ARGB
    parts = []

    for li, line in enumerate(v.split('\n')):
        if li > 0:
            parts.append(TextBlock(default_font, '\n'))
        pos = 0
        for m in COLOR_PAREN_RE.finditer(line):
            start, end = m.span()
            if start > pos:
                parts.append(TextBlock(default_font, line[pos:start]))
            paren_content = m.group(0)  # "(#596A6F)" 或 "(#000000/#D16D57)"
            inner = m.group(1)         # "#596A6F" 或 "#000000/#D16D57"
            hex_list = [h.strip() for h in inner.split('/')]
            if len(hex_list) == 1:
                # 单色: "(#HEX)" 整段用该色 (用户诉求: (#HEX) 文本就用它表示的颜色)
                color_argb = hex_to_argb(hex_list[0])
                parts.append(TextBlock(InlineFont(color=color_argb), paren_content))
            else:
                # 多色: 括号 + 分隔符用 default, hex 用对应色
                parts.append(TextBlock(default_font, '('))
                for j, hex_str in enumerate(hex_list):
                    if j > 0:
                        parts.append(TextBlock(default_font, '/'))
                    color_argb = hex_to_argb(hex_str)
                    parts.append(TextBlock(InlineFont(color=color_argb), hex_str))
                parts.append(TextBlock(default_font, ')'))
            pos = end
        if pos < len(line):
            parts.append(TextBlock(default_font, line[pos:]))

    return CellRichText(parts)


# ========== v0.0.16: series_id 落表强制化 ==========

# v0.0.16: series_id 缺失时写入概览页的显式告警标记 (刻意**不用** 'N/A',
# 避免与「销量未命中」的 N/A 混淆, 也避免被当成"已拿到值"蒙混过关)
SERIES_ID_MISSING_MARK = '⚠ 缺失'


class SeriesIdMissingError(Exception):
    """v0.0.16: 中间 JSON 缺 series_id —— 默认中止, 不生成 xlsx"""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def _normalize_series_id(value):
    """把候选值规范成非空数字字符串; 0 / None / '' / 非数字 一律视为缺失 (返回 None)"""
    if value is None:
        return None
    s = str(value).strip()
    if not s or s.lower() in ('none', 'null', 'n/a', 'na', 'nan'):
        return None
    if not s.isdigit():
        return None
    if int(s) <= 0:
        return None
    return s


def resolve_series_id(data, override=None):
    """v0.0.16: 解析要落表的 series_id

    返回 (series_id_str or None, source or None, conflict or None)
      source:   'override' (命令行 --series-id 注入) / 'json' (中间 JSON 顶层字段) / None (都缺)
      conflict: (json_id, override_id) —— 两者都有且不一致时, 以 override 为准并回报冲突
    """
    json_id = _normalize_series_id(data.get('series_id'))
    ov_id = _normalize_series_id(override)
    if ov_id and json_id and ov_id != json_id:
        return ov_id, 'override', (json_id, ov_id)
    if ov_id:
        return ov_id, 'override', None
    if json_id:
        return json_id, 'json', None
    return None, None, None


def report_series_id_missing(json_path, reason):
    """v0.0.16: 缺 series_id 时的显式告警 (stderr) + 原因 + 修法"""
    lines = [
        '[ERROR] 汽车之家 series_id 缺失, 已中止生成 xlsx (v0.0.16 起 series_id 落表为强制项).',
        f'  输入 JSON: {json_path}',
        f'  原因: {reason}',
        '  影响: 配置表会缺「汽车之家 series_id」行, 以后刷新/补抓无法直接定位 series_id.',
        '  修法 (按优先级):',
        '    1) 重跑抓取拿带 series_id 的中间 JSON: node extract_autohome.mjs <series_id>',
        '    2) 显式注入: python3 json_to_xlsx.py <in.json> <out.xlsx> --series-id <series_id>',
        '    3) 从该车型源表读回 id: python3 read_series_id.py <源表xlsx> → 再按第 2 条注入',
        '    4) 仅在明知后果时放行: --allow-missing-series-id  (该行会写成「⚠ 缺失」, 不再是 N/A)',
    ]
    print('\n'.join(lines), file=sys.stderr)


def add_official_images_sheet(wb, manifest_path, image_dir=None, display_width=220):
    """v0.0.17: 把 fetch_official_images.mjs 产出的 manifest 里的**原图**嵌进 xlsx 新 sheet「车型证件照」

    - 每个车款一行: 序号 / 车型名称 / 官方照片(嵌图) / 图片类别 / 取图来源 / 尺寸 / 原图链接 / 详情页 / 备注
    - 嵌的是下载下来的原图文件本身 (默认 3840x2880 4K), 显示尺寸另行缩放, 不做二次压缩
    - 图片文件不在 manifest 同目录时用 image_dir 指定
    - 返回 (sheet_name, 嵌图数, 缺失数); manifest 不可用时返回 (None, 0, 0) 且不抛异常
    """
    try:
        with open(manifest_path, encoding='utf-8') as f:
            man = json.load(f)
    except Exception as e:
        print(f'[WARN] 证件照 manifest 读取失败, 跳过该 sheet: {e}', file=sys.stderr)
        return (None, 0, 0)

    if man.get('schema') != 'autohome_official_images/1':
        print(f'[WARN] 证件照 manifest schema 不认识 ({man.get("schema")}), 跳过该 sheet', file=sys.stderr)
        return (None, 0, 0)

    try:
        from openpyxl.drawing.image import Image as XLImage
        from PIL import Image as PILImage
    except Exception as e:
        print(f'[WARN] openpyxl/PIL 图片嵌入不可用, 跳过证件照 sheet: {e}', file=sys.stderr)
        return (None, 0, 0)

    base_dir = image_dir or os.path.dirname(os.path.abspath(manifest_path))
    header_fill = PatternFill('solid', fgColor='2F5597')
    header_font = Font(bold=True, color='FFFFFF')
    header_align = Alignment(horizontal='center', vertical='center')
    label_font = Font(bold=True, color='333333')
    label_fill = PatternFill('solid', fgColor='D6E4F0')
    value_font = Font(color='333333')
    warn_font = Font(bold=True, color='C00000')
    link_font = Font(color='0563C1', underline='single')
    border = Border(
        left=Side(style='thin', color='B0B0B0'),
        right=Side(style='thin', color='B0B0B0'),
        top=Side(style='thin', color='B0B0B0'),
        bottom=Side(style='thin', color='B0B0B0')
    )

    ws = wb.create_sheet(sanitize('车型证件照'))
    header = ['序号', '车型名称', '官方照片(原图)', '图片类别', '取图来源',
               '尺寸', '原图链接', '详情页', '备注']
    ws.append(header)
    for c in range(1, len(header) + 1):
        cell = ws.cell(1, c)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = header_align
        cell.border = border
    ws.row_dimensions[1].height = 24

    embedded, missing = 0, 0
    idx = 0
    for im in man.get('images', []):
        idx += 1
        row = ws.max_row + 1
        fname = im.get('file') or ''
        fpath = os.path.join(base_dir, fname) if fname else ''
        cell_vals = [
            idx,
            im.get('trim', ''),
            '',                                   # 图表格 (嵌图)
            im.get('tier_label') or im.get('tier', ''),
            im.get('tier', ''),
            f"{im.get('width')}x{im.get('height')}" if im.get('width') else 'N/A',
            im.get('orig_url', ''),
            im.get('detail_url', ''),
            im.get('note', ''),
        ]
        for c, v in enumerate(cell_vals, start=1):
            cell = ws.cell(row, c, v)
            cell.border = border
            cell.alignment = Alignment(horizontal='center' if c in (1, 4, 5, 6) else 'left',
                                       vertical='center', wrap_text=(c == 9))
            if c == 2:
                cell.font = label_font
                cell.fill = label_fill
            elif c in (7, 8):
                cell.font = link_font
            elif c == 9 and im.get('degraded'):
                cell.font = warn_font
            else:
                cell.font = value_font

        # ---- 嵌原图 ----
        ok = False
        if fpath and os.path.exists(fpath):
            try:
                with PILImage.open(fpath) as probe:
                    pw, ph = probe.size
                    fmt = probe.format
                if fmt not in ('JPEG', 'PNG'):
                    # 非 JPEG/PNG (如 webp) → 转成 JPEG 临时文件再嵌
                    tmp = os.path.join(base_dir, f'._embed_{idx}.jpg')
                    with PILImage.open(fpath) as src:
                        src.convert('RGB').save(tmp, 'JPEG', quality=92)
                    fpath = tmp
                img = XLImage(fpath)
                ratio = ph / pw if pw else 0.75
                img.width = display_width
                img.height = int(display_width * ratio)
                ws.add_image(img, f'C{row}')
                ws.row_dimensions[row].height = int(img.height * 0.75) + 8   # px → pt
                ok = True
                embedded += 1
            except Exception as e:
                print(f'[WARN] {fname} 嵌入失败: {e}', file=sys.stderr)
        if not ok:
            missing += 1
            ws.cell(row, 3, '(图片缺失)').font = warn_font
            ws.cell(row, 3).alignment = Alignment(horizontal='center', vertical='center')

    ws.column_dimensions['A'].width = 6
    ws.column_dimensions['B'].width = 34
    ws.column_dimensions['C'].width = int(display_width / 7) + 4
    ws.column_dimensions['D'].width = 26
    ws.column_dimensions['E'].width = 16
    ws.column_dimensions['F'].width = 12
    ws.column_dimensions['G'].width = 42
    ws.column_dimensions['H'].width = 42
    ws.column_dimensions['I'].width = 40
    ws.freeze_panes = 'C2'

    print(f"  ✓ 证件照 sheet: {embedded} 张原图已嵌入, {missing} 张缺失 "
          f"(manifest: {os.path.basename(manifest_path)})")
    return ('车型证件照', embedded, missing)


def attach_official_images(xlsx_path, manifest_path, image_dir=None, display_width=220, out_path=None):
    """v0.0.17: 给**已有**配置表 xlsx 追加「车型证件照」sheet (不动原有 sheet)

    - 已有同名 sheet 先删再重建 → 可重复执行
    - 默认原地写回 xlsx_path; out_path 给了就另存
    - 返回 (sheet_name, 嵌图数, 缺失数)
    """
    if not os.path.exists(xlsx_path):
        print(f'[ERROR] xlsx 不存在: {xlsx_path}', file=sys.stderr)
        return (None, 0, 0)
    wb = load_workbook(xlsx_path)
    name = sanitize('车型证件照')
    if name in wb.sheetnames:
        del wb[name]
    sheet, emb, miss = add_official_images_sheet(wb, manifest_path, image_dir=image_dir,
                                                  display_width=display_width)
    if sheet:
        wb[sheet].freeze_panes = 'C2'
    wb.save(out_path or xlsx_path)
    return (sheet, emb, miss)


def build_xlsx(json_path, out_path, skip_sales=False, series_id_override=None,
               allow_missing_series_id=False, official_images=None, image_width=220,
               image_dir=None):
    with open(json_path, encoding='utf-8') as f:
        data = json.load(f)

    wb = Workbook()
    wb.remove(wb.active)

    series_name = data['series_name']

    # ========== v0.0.16: series_id 落表强制化 (默认行为) ==========
    # 概览页「汽车之家 series_id」行是**强制项**: 必须写入真实 id.
    # JSON 缺 id 时默认中止 (exit 2), 不再静默写 N/A 蒙混;
    # 确需放行必须显式 --allow-missing-series-id, 该行写「⚠ 缺失」并告警.
    series_id, id_source, id_conflict = resolve_series_id(data, series_id_override)
    if id_conflict:
        print(f'[WARN] --series-id {id_conflict[1]} 与中间 JSON 内 series_id {id_conflict[0]} 不一致, '
              f'以命令行注入值为准.', file=sys.stderr)
    if series_id is None:
        reason = ('中间 JSON 顶层 series_id 字段缺失 / 为 0 / 为空 '
                  '(extract_autohome.mjs 从页面 URL 解析失败时会写 0)')
        if not allow_missing_series_id:
            report_series_id_missing(json_path, reason)
            raise SeriesIdMissingError(reason)
        print(f'[WARN] 汽车之家 series_id 缺失, 已按 --allow-missing-series-id 放行, '
              f'概览页该行写「{SERIES_ID_MISSING_MARK}」. 原因: {reason}', file=sys.stderr)
        series_id_cell_value = SERIES_ID_MISSING_MARK
    else:
        series_id_cell_value = series_id

    specs = data['specs']
    sections = data['sections']

    # Extract key info from 基本参数
    level = find_param(sections, '基本参数', '级别')
    energy_type = find_param(sections, '基本参数', '能源类型')
    release_date = find_param(sections, '基本参数', '上市时间')
    body_structure = find_param(sections, '基本参数', '车身结构')
    manufacturer = find_param(sections, '基本参数', '厂商')

    # Price range
    prices = [sp['price_wan'] for sp in specs if sp['price_wan']]
    price_range = f"{min(prices):.2f}-{max(prices):.2f}万" if prices else 'N/A'

    # ========== 销量历史回填 (v0.0.14) ==========
    # v0.0.7 → v0.0.13: 概览页只显示单月销量 (上个月)
    # v0.0.14 起: 改为多行历史累积, 按月叠加, 时间倒序
    # 默认拉最近 6 个月; 环境变量 AUTOHOME_SALES_HISTORY_MONTHS=N 可覆盖
    env_months = os.environ.get('AUTOHOME_SALES_HISTORY_MONTHS')
    if env_months and env_months.isdigit() and int(env_months) > 0:
        months_back = int(env_months)
    else:
        months_back = DEFAULT_HISTORY_MONTHS

    sales_history = []  # list of {'month_label', 'sales_value', 'meta'}
    if not skip_sales:
        sales_history = fetch_sales_history(series_name, months_back=months_back)
    else:
        # --no-sales: 仍输出 months_back 行 N/A 占位, 保持表结构稳定
        # v1.0.19: 基准用"上一个自然月"(与销量路径的兜底一致), 不含未发布的当月
        fy, fm = fallback_base_month()
        for m in list_history_months(months_back, fy, fm):
            sales_history.append({
                'month': m,
                'month_label': f"{m[:4]}-{m[4:]}",
                'sales_value': 'N/A',
                'meta': None,
            })

    # ========== Sheet 1: 车型概览 ==========
    ws = wb.create_sheet(sanitize('车型概览'))

    # --- Style helpers ---
    header_fill = PatternFill('solid', fgColor='2F5597')
    header_font = Font(bold=True, color='FFFFFF')
    header_align = Alignment(horizontal='center', vertical='center')
    label_font = Font(bold=True, color='333333')
    label_fill = PatternFill('solid', fgColor='D6E4F0')
    value_font = Font(color='333333')
    sales_font = Font(bold=True, color='C00000')  # v0.0.5 沿用: 加粗红字
    warn_font = Font(bold=True, color='C00000')  # v0.0.16: series_id 缺失告警 (加粗红字)
    border = Border(
        left=Side(style='thin', color='B0B0B0'),
        right=Side(style='thin', color='B0B0B0'),
        top=Side(style='thin', color='B0B0B0'),
        bottom=Side(style='thin', color='B0B0B0')
    )

    row = 1
    # Title row
    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=4)
    title_cell = ws.cell(row, 1, f'{series_name} 车型概览')
    title_cell.font = Font(bold=True, size=14, color='2F5597')
    title_cell.alignment = Alignment(horizontal='left', vertical='center')
    ws.row_dimensions[row].height = 30
    row += 1

    # Summary info section
    # v0.0.14: 销量行展开为多行, 按时间倒序 (新→旧)
    summary_items = [
        ('价格区间', price_range),
        ('级别', level or ''),
        ('能源类型', energy_type or ''),
        ('上市时间', release_date or ''),
        ('车身结构', body_structure or ''),
        ('厂商', manufacturer or ''),
        ('车型数量', f'{len(specs)} 款'),
        # v0.0.16: 固化 series_id 到概览页是**强制项** (缺值走告警路径, 不再写 N/A)
        ('汽车之家 series_id', series_id_cell_value),
    ]
    for sh in sales_history:
        summary_items.append((f'销量({sh["month_label"]})', sh['sales_value']))
    for label, value in summary_items:
        ws.cell(row, 1, label).font = label_font
        ws.cell(row, 1).fill = label_fill
        ws.cell(row, 1).border = border
        ws.cell(row, 1).alignment = Alignment(horizontal='right', vertical='center')
        ws.merge_cells(start_row=row, start_column=2, end_row=row, end_column=4)
        value_cell = ws.cell(row, 2, value)
        value_cell.border = border
        value_cell.alignment = Alignment(horizontal='left', vertical='center')
        # 销量行加粗红字 (v0.0.5 沿用风格); N/A 走 default 深灰
        if label.startswith('销量(') and value != 'N/A':
            value_cell.font = sales_font
        elif label == '汽车之家 series_id' and value == SERIES_ID_MISSING_MARK:
            value_cell.font = warn_font  # v0.0.16: 缺失告警加粗红字
        else:
            value_cell.font = value_font
        row += 1

    row += 1  # blank row

    # Spec table header
    headers = ['序号', '车型名称', '指导价(万)', '系列']
    for c, h in enumerate(headers, 1):
        cell = ws.cell(row, c, h)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = header_align
        cell.border = border
    row += 1

    # Spec rows
    for i, sp in enumerate(specs, 1):
        vals = [i, sp['name'] or 'N/A', sp['price_wan'] or 'N/A', series_name]
        for c, v in enumerate(vals, 1):
            cell = ws.cell(row, c, v)
            cell.font = value_font
            cell.border = border
            cell.alignment = Alignment(horizontal='center' if c != 2 else 'left', vertical='center')
        row += 1

    # Column widths
    ws.column_dimensions['A'].width = 14
    ws.column_dimensions['B'].width = 42
    ws.column_dimensions['C'].width = 14
    ws.column_dimensions['D'].width = 18

    # ========== Sheets 2-N: 每个 section ==========
    # v0.0.9: 标配/选配/- 文字颜色区分
    # v0.0.12: get_cell_state 用 startswith('标配'/'选配') 兼容 v0.0.10 多 p 拼接 cell
    standard_font = Font(bold=True, color='00B050')   # 标配=绿色加粗
    optional_font = Font(bold=True, color='ED7D31')   # 选配=橙色加粗 (也用于选装包 cell)
    none_font     = Font(color='808080')              # -=灰色
    for sec in sections:
        ws_sec = wb.create_sheet(sanitize(sec['name']))

        header = ['参数'] + [(s['name'] or f"spec_{i}")[:30] for i, s in enumerate(specs)]
        ws_sec.append(header)
        for c in range(1, len(header) + 1):
            cell = ws_sec.cell(1, c)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = header_align
            cell.border = border

        for param in sec['params']:
            row_data = [param['name']] + (param['values'] + [''] * len(specs))[:len(specs)]
            ws_sec.append(row_data)
            current_row = ws_sec.max_row
            # 第 1 列 (参数名) - label_font 加粗
            label_cell = ws_sec.cell(current_row, 1)
            label_cell.font = label_font
            label_cell.fill = label_fill
            label_cell.alignment = Alignment(horizontal='left', vertical='center', wrap_text=True)
            label_cell.border = border
            # 第 2 列起 (规格值) - 按值内容选择字体
            for c in range(2, len(row_data) + 1):
                cell = ws_sec.cell(current_row, c)
                v = cell.value
                cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
                cell.border = border

                # v0.0.12: 选装包 sheet + 外观颜色/内饰颜色 → RichText HEX 颜色渲染
                if sec['name'] == '选装包' and param['name'] in ('外观颜色', '内饰颜色') and v:
                    rt = build_color_rich_text(v)
                    if rt is not None:
                        cell.value = rt
                        continue  # RichText 模式下 cell.font 失效, 由 TextBlock 控制颜色

                # v0.0.12: 三色 + 选装包 cell 走 get_cell_state
                state = get_cell_state(v)
                if state == 'standard':
                    cell.font = standard_font
                elif state == 'optional':
                    cell.font = optional_font
                elif state == 'none':
                    cell.font = none_font
                elif state == 'option_pkg':
                    # v0.0.11 选装包 cell (bag.optional/default) — 橙色加粗
                    cell.font = optional_font
                else:
                    cell.font = value_font

        ws_sec.column_dimensions['A'].width = 28
        for c in range(2, len(header) + 1):
            ws_sec.column_dimensions[get_column_letter(c)].width = 18

    # Freeze first row + first column
    for ws in wb.worksheets:
        ws.freeze_panes = 'B2'

    # ========== v0.0.17: 证件照 sheet (把下载下来的原图嵌进表里) ==========
    if official_images:
        sheet_name, _emb, _miss = add_official_images_sheet(
            wb, official_images, image_dir=image_dir, display_width=image_width)
        if sheet_name:
            # 上面那轮统一冻结会把证件照页也设成 B2, 这里改回 C2 (锁住序号+车型名两列)
            wb[sheet_name].freeze_panes = 'C2'

    wb.save(out_path)
    print(f"✓ Saved: {out_path}")
    print(f"  Sheets: {len(wb.sheetnames)}")
    print(f"  Specs: {len(specs)}")
    # v0.0.16: 落表结果回执 (强制项 —— 每次生成都要看到 series_id 实际值)
    if series_id_cell_value == SERIES_ID_MISSING_MARK:
        print(f"  ⚠ 汽车之家 series_id: {SERIES_ID_MISSING_MARK} (放行写入, 非正常值)")
    else:
        print(f"  ✓ 汽车之家 series_id 已落表: {series_id_cell_value} "
              f"(来源: {id_source})")
    print(f"  Total params: {sum(len(s['params']) for s in sections)}")
    print(f"  Summary: {price_range} | {level} | {energy_type} | {release_date} | {body_structure}")
    matched = [sh for sh in sales_history if sh['meta']]
    if matched:
        print(f"  Sales (历史 {len(matched)}/{len(sales_history)} 月命中):")
        for sh in matched:
            print(f"    {sh['month_label']}: {sh['sales_value']} (tier={sh['meta'][0]})")


# ========== v0.0.12 单元自测 + v0.0.14 月份推算 ==========

def _run_unit_tests():
    """case 1-14: v0.0.9 三色 (含 v0.0.10 多 p 兼容) + v0.0.11 选装包 + v0.0.12 HEX RichText
    case 15-20: v0.0.14 月份推算 + 历史销量结构
    case 21-27: v0.0.16 series_id 解析 + 缺 id 中止 + 显式放行 + 显式注入
    """
    print("=" * 60)
    print("json_to_xlsx.py v0.0.16 单元自测")
    print("=" * 60)

    # Case 1: 纯 "标配" (v0.0.8 行为)
    s = get_cell_state('标配')
    assert s == 'standard', f"case1 fail: {s}"
    print("  ✓ case1: '标配' → standard")

    # Case 2: 纯 "选配"
    s = get_cell_state('选配')
    assert s == 'optional', f"case2 fail: {s}"
    print("  ✓ case2: '选配' → optional")

    # Case 3: 纯 "-"
    s = get_cell_state('-')
    assert s == 'none', f"case3 fail: {s}"
    print("  ✓ case3: '-' → none")

    # Case 4: 多 p 多行 (v0.0.10 座椅配置)
    s = get_cell_state('标配 前后调节\n标配 靠背调节\n标配 高低调节(2向)')
    assert s == 'standard', f"case4 fail: {s}"
    print("  ✓ case4: '标配 前后调节\\n...' → standard (v0.0.10 兼容)")

    # Case 5: 多行第一行 选配
    s = get_cell_state('选配 方向盘加热\n选配 方向盘记忆')
    assert s == 'optional', f"case5 fail: {s}"
    print("  ✓ case5: '选配 方向盘加热\\n...' → optional")

    # Case 6: 选装包 cell (v0.0.11)
    s = get_cell_state('舒享升级包 (10000元)')
    assert s == 'option_pkg', f"case6 fail: {s}"
    print("  ✓ case6: '舒享升级包 (10000元)' → option_pkg")

    # Case 7: 普通值
    s = get_cell_state('真皮')
    assert s == 'normal', f"case7 fail: {s}"
    print("  ✓ case7: '真皮' → normal")

    # Case 8: 边界 - "标配" 在中间 (罕见)
    s = get_cell_state('自动空调\n标配 后排出风口')
    assert s == 'normal', f"case8 fail: {s}"
    print("  ✓ case8: '自动空调\\n标配 后排出风口' → normal (首行非标配)")

    # Case 9: hex 转 argb
    a = hex_to_argb('#596A6F')
    assert a == 'FF596A6F', f"case9 fail: {a}"
    print("  ✓ case9: hex_to_argb('#596A6F') → FF596A6F")

    # Case 10: 颜色 RichText - 单色
    rt = build_color_rich_text('山水绿 (#596A6F)')
    assert rt is not None and len(rt) == 2, f"case10 fail: len={len(rt) if rt else 0}"
    assert rt[0].text == '山水绿 ', f"case10 t0 fail: {rt[0].text!r}"
    assert rt[1].text == '(#596A6F)', f"case10 t1 fail: {rt[1].text!r}"
    assert rt[1].font.color.value == 'FF596A6F', f"case10 color fail: {rt[1].font.color.value}"
    print(f"  ✓ case10: '山水绿 (#596A6F)' → [{rt[0].text!r}(黑) + {rt[1].text!r}(596A6F 墨绿)]")

    # Case 11: 颜色 RichText - 双色
    rt = build_color_rich_text('黑色/暮云橙 (#000000/#D16D57)')
    assert rt is not None and len(rt) == 6, f"case11 fail: len={len(rt) if rt else 0}"
    assert rt[0].text == '黑色/暮云橙 ', f"case11 t0 fail: {rt[0].text!r}"
    assert rt[1].text == '(', f"case11 t1 fail: {rt[1].text!r}"
    assert rt[2].text == '#000000', f"case11 t2 fail: {rt[2].text!r}"
    assert rt[2].font.color.value == 'FF000000', f"case11 t2 color fail"
    assert rt[3].text == '/', f"case11 t3 fail: {rt[3].text!r}"
    assert rt[4].text == '#D16D57', f"case11 t4 fail: {rt[4].text!r}"
    assert rt[4].font.color.value == 'FFD16D57', f"case11 t4 color fail"
    assert rt[5].text == ')', f"case11 t5 fail: {rt[5].text!r}"
    print(f"  ✓ case11: '黑色/暮云橙 (#000000/#D16D57)' → 6 段 (括号黑, #000000 黑, / 黑, #D16D57 橙, ) 黑)")

    # Case 12: 颜色 RichText - 多色 \n 拼接
    rt = build_color_rich_text('山水绿 (#596A6F)\n霜雾灰 (#696F7A)\n曜石黑 (#0F0F0F)')
    assert rt is not None, "case12 fail: None"
    texts = [b.text for b in rt]
    assert '\n' in texts, f"case12 newline fail: {texts}"
    print(f"  ✓ case12: 3 色 \\n 拼接 → {len(rt)} 段 (含 \\n)")

    # Case 13: 颜色 RichText - 无括号 → None 兜底
    rt = build_color_rich_text('无颜色信息')
    assert rt is None, f"case13 fail: {rt}"
    print("  ✓ case13: '无颜色信息' → None (兜底)")

    # Case 14: 颜色 RichText - 空值 → None
    assert build_color_rich_text('') is None
    assert build_color_rich_text(None) is None
    print("  ✓ case14: 空值/None → None (兜底)")

    # ========== v0.0.14: 月份推算 + 历史销量结构 ==========

    # Case 15: shift_month 跨年 (2026/1 - 1 → 2025/12)
    y, m = shift_month(2026, 1, 1)
    assert (y, m) == (2025, 12), f"case15 fail: {(y, m)}"
    print("  ✓ case15: shift_month(2026, 1, 1) → (2025, 12) (跨年)")

    # Case 16: shift_month 正常 (2026/9 - 1 → 2026/8)
    y, m = shift_month(2026, 9, 1)
    assert (y, m) == (2026, 8), f"case16 fail: {(y, m)}"
    print("  ✓ case16: shift_month(2026, 9, 1) → (2026, 8)")

    # Case 17: shift_month 跨多年 (2026/3 - 13 → 2025/2)
    y, m = shift_month(2026, 3, 13)
    assert (y, m) == (2025, 2), f"case17 fail: {(y, m)}"
    print("  ✓ case17: shift_month(2026, 3, 13) → (2025, 2) (跨年减 13 月)")

    # Case 18: list_history_months 6 月倒序 (基准 2026-09 = 最新已发布月)
    # v1.0.19: 基准月本身包含在窗口内
    months = list_history_months(6, base_year=2026, base_month=9)
    assert months == ['202609', '202608', '202607', '202606', '202605', '202604'], f"case18 fail: {months}"
    print(f"  ✓ case18: list_history_months(6, 2026/9) → {months} (倒序, 含基准月)")

    # Case 19: list_history_months 跨年 (基准 2026/2 → 202602, 202601, 202512)
    months = list_history_months(3, base_year=2026, base_month=2)
    assert months == ['202602', '202601', '202512'], f"case19 fail: {months}"
    print(f"  ✓ case19: list_history_months(3, 2026/2) → {months} (跨年)")

    # Case 20: list_history_months 0 月 (边界)
    months = list_history_months(0, base_year=2026, base_month=9)
    assert months == [], f"case20 fail: {months}"
    print("  ✓ case20: list_history_months(0) → [] (边界)")

    # Case 21 (v1.0.19): 窗口首行 == 基准月 (最新已发布月 202610 不能被漏掉)
    months = list_history_months(6, base_year=2026, base_month=10)
    assert months[0] == '202610' and months[-1] == '202605', f"case21 fail: {months}"
    print(f"  ✓ case21: list_history_months(6, 2026/10) → {months} (首行=基准月)")

    # ========== v0.0.16: series_id 落表强制化 ==========

    # Case 21: 从中间 JSON 解析 series_id
    sid, src, conflict = resolve_series_id({'series_id': 7806})
    assert (sid, src, conflict) == ('7806', 'json', None), f"case21 fail: {(sid, src, conflict)}"
    print("  ✓ case21: JSON 内 series_id=7806 → ('7806', 'json', None)")

    # Case 22: JSON 缺 id, 命令行 --series-id 注入
    sid, src, conflict = resolve_series_id({'series_name': 'x'}, override='5769')
    assert (sid, src, conflict) == ('5769', 'override', None), f"case22 fail: {(sid, src, conflict)}"
    print("  ✓ case22: JSON 缺 id + --series-id 5769 → ('5769', 'override', None)")

    # Case 23: 注入值与 JSON 内值冲突 → 以注入为准 + 回报冲突
    sid, src, conflict = resolve_series_id({'series_id': 7806}, override='5769')
    assert (sid, src) == ('5769', 'override'), f"case23 fail: {(sid, src)}"
    assert conflict == ('7806', '5769'), f"case23 conflict fail: {conflict}"
    print("  ✓ case23: JSON 7806 vs 注入 5769 → 以 5769 为准 + conflict=('7806','5769')")

    # Case 24: 0 / '' / None / 非数字 一律视为缺失
    for bad in (0, '', None, 'abc', 'N/A'):
        assert _normalize_series_id(bad) is None, f"case24 fail: {bad!r}"
    sid, src, conflict = resolve_series_id({'series_id': 0})
    assert (sid, src) == (None, None), f"case24 fail: {(sid, src)}"
    print("  ✓ case24: 0/''/None/'abc'/'N/A' → 缺失, resolve → (None, None)")

    # Case 25-27: build_xlsx 端到端 (缺 id 中止 / 显式放行 / 显式注入)
    import json as _json, tempfile, os as _os, contextlib, io as _io
    from openpyxl import load_workbook as _lw
    tmpdir = tempfile.mkdtemp(prefix='autohome_v0016_')
    tmp_json = _os.path.join(tmpdir, 'no_sid.json')
    tmp_xlsx = _os.path.join(tmpdir, 'out.xlsx')
    with open(tmp_json, 'w', encoding='utf-8') as f:
        _json.dump({'series_name': '测试车系', 'series_id': 0,
                    'specs': [{'name': '测试 2026款', 'price_wan': 10.0}],
                    'sections': []}, f, ensure_ascii=False)

    def _overview_vals(path):
        _wb = _lw(path)
        _ws = _wb['车型概览']
        _out = {}
        for _r in range(1, 25):
            _k = _ws.cell(_r, 1).value
            if _k:
                _out[str(_k).strip()] = _ws.cell(_r, 2).value
        return _out

    # Case 25: 缺 series_id → 中止 + 显式告警 (含原因) + 不生成 xlsx
    _buf = _io.StringIO()
    raised = False
    with contextlib.redirect_stderr(_buf):
        try:
            build_xlsx(tmp_json, tmp_xlsx, skip_sales=True)
        except SeriesIdMissingError:
            raised = True
    _err = _buf.getvalue()
    assert raised, "case25 fail: 缺 series_id 未中止"
    assert '[ERROR]' in _err and 'series_id' in _err, f"case25 告警缺失: {_err[:200]}"
    assert '原因' in _err, f"case25 未说明原因: {_err[:200]}"
    assert not _os.path.exists(tmp_xlsx), "case25 fail: 中止后仍生成了 xlsx"
    print("  ✓ case25: 缺 series_id → 抛错 + stderr 告警(含原因) + 不生成 xlsx")

    # Case 26: --allow-missing-series-id 放行 → 该行写「⚠ 缺失」(不是 N/A)
    tmp_xlsx2 = _os.path.join(tmpdir, 'out_allowed.xlsx')
    with contextlib.redirect_stderr(_io.StringIO()):
        build_xlsx(tmp_json, tmp_xlsx2, skip_sales=True, allow_missing_series_id=True)
    _v2 = _overview_vals(tmp_xlsx2)
    assert _v2.get('汽车之家 series_id') == SERIES_ID_MISSING_MARK, f"case26 fail: {_v2.get('汽车之家 series_id')!r}"
    assert _v2.get('汽车之家 series_id') != 'N/A', "case26 fail: 仍写成了 N/A"
    print("  ✓ case26: --allow-missing-series-id → 概览页该行写「⚠ 缺失」(非 N/A)")

    # Case 27: --series-id 注入 → 概览页该行写真实 id
    tmp_xlsx3 = _os.path.join(tmpdir, 'out_injected.xlsx')
    with contextlib.redirect_stderr(_io.StringIO()):
        build_xlsx(tmp_json, tmp_xlsx3, skip_sales=True, series_id_override='8171')
    _v3 = _overview_vals(tmp_xlsx3)
    assert _v3.get('汽车之家 series_id') == '8171', f"case27 fail: {_v3.get('汽车之家 series_id')!r}"
    print("  ✓ case27: --series-id 8171 → 概览页该行写 '8171'")

    # Case 28 (v0.0.17): --official-images → 新建「车型证件照」sheet 并把原图嵌进去
    _img_ok = True
    try:
        from PIL import Image as _PILImage
        _p = _os.path.join(tmpdir, 'case28.jpg')
        _PILImage.new('RGB', (640, 480), (120, 140, 160)).save(_p, 'JPEG')
        _man = {
            'schema': 'autohome_official_images/1',
            'series_name': '测试车系',
            'images': [
                {'trim': '2026款 测试版', 'spec_id': '1', 'tier': 'trim_main',
                 'tier_label': '车款主图·车身外观首张', 'file': 'case28.jpg',
                 'width': 640, 'height': 480, 'orig_url': 'https://x/1.jpg',
                 'detail_url': 'https://x/1.html', 'degraded': False, 'note': ''},
                {'trim': '2026款 无图版', 'spec_id': '2', 'tier': 'none',
                 'tier_label': '无可用图片', 'file': 'not_exist.jpg',
                 'width': None, 'height': None, 'orig_url': '', 'detail_url': '',
                 'degraded': True, 'note': '该车款无图'},
            ],
        }
        _mpath = _os.path.join(tmpdir, 'case28_manifest.json')
        with open(_mpath, 'w', encoding='utf-8') as _f:
            _json.dump(_man, _f, ensure_ascii=False)
        tmp_xlsx4 = _os.path.join(tmpdir, 'out_with_images.xlsx')
        with contextlib.redirect_stderr(_io.StringIO()):
            build_xlsx(tmp_json, tmp_xlsx4, skip_sales=True, series_id_override='8171',
                       official_images=_mpath, image_width=200)
        _wb4 = _lw(tmp_xlsx4)
        assert '车型证件照' in _wb4.sheetnames, f"case28 fail: 没有「车型证件照」sheet, 有 {_wb4.sheetnames}"
        _ws4 = _wb4['车型证件照']
        assert _ws4.cell(1, 1).value == '序号', "case28 fail: 表头不对"
        assert _ws4.cell(2, 2).value == '2026款 测试版', f"case28 fail: 车型名 {_ws4.cell(2, 2).value!r}"
        assert _ws4.cell(2, 4).value == '车款主图·车身外观首张', f"case28 fail: 类别 {_ws4.cell(2, 4).value!r}"
        assert _ws4.cell(2, 6).value == '640x480', f"case28 fail: 尺寸 {_ws4.cell(2, 6).value!r}"
        assert _ws4.cell(3, 3).value == '(图片缺失)', f"case28 fail: 缺图未标注 {_ws4.cell(3, 3).value!r}"
        # 嵌图数量: 读 xlsx 里的 drawing
        _n_img = len(_ws4._images) if hasattr(_ws4, '_images') else 0
        assert _n_img == 1, f"case28 fail: 嵌入图片数 {_n_img} != 1"
        print("  ✓ case28: --official-images → 新建「车型证件照」sheet + 原图嵌入 + 缺图标注")
    except ImportError:
        print("  ⚠ case28: 跳过 (环境无 PIL)")
    except AssertionError as _e:
        _img_ok = False
        raise _e

    print("=" * 60)
    print(f"全部 28 个 case 通过 ✓")
    print("=" * 60)


if __name__ == '__main__':
    if len(sys.argv) >= 2 and sys.argv[1] == '--test':
        _run_unit_tests()
        sys.exit(0)
    if len(sys.argv) < 3 and '--attach' not in sys.argv:
        print("用法: python3 json_to_xlsx.py <input.json> <output.xlsx> [--no-sales] "
              "[--series-id <id>] [--allow-missing-series-id] "
              "[--official-images <manifest.json>] [--image-width <px>] [--image-dir <dir>]")
        print("      python3 json_to_xlsx.py --attach <已有.xlsx> --official-images <manifest.json> "
              "[--image-dir <dir>] [--image-width <px>]   # 给已有配置表追加「车型证件照」sheet")
        print("      python3 json_to_xlsx.py --test    # 单元自测")
        sys.exit(1)
    # v0.0.17: --attach <已有.xlsx> 模式 → 给已有配置表追加「车型证件照」sheet (不动原有 sheet)
    if '--attach' in sys.argv:
        a_idx = sys.argv.index('--attach')
        if a_idx + 1 >= len(sys.argv):
            print('[ERROR] --attach 需要一个值 (例: --attach 车型配置表.xlsx)', file=sys.stderr)
            sys.exit(1)
        attach_xlsx = sys.argv[a_idx + 1]
        if '--official-images' not in sys.argv:
            print('[ERROR] --attach 必须配 --official-images <manifest.json>', file=sys.stderr)
            sys.exit(1)
        m_idx = sys.argv.index('--official-images')
        if m_idx + 1 >= len(sys.argv):
            print('[ERROR] --official-images 需要一个值', file=sys.stderr)
            sys.exit(1)
        a_manifest = sys.argv[m_idx + 1]
        if not os.path.exists(a_manifest):
            print(f'[ERROR] --official-images 文件不存在: {a_manifest}', file=sys.stderr)
            sys.exit(1)
        a_width = 220
        if '--image-width' in sys.argv:
            w_idx = sys.argv.index('--image-width')
            if w_idx + 1 >= len(sys.argv):
                print('[ERROR] --image-width 需要一个值', file=sys.stderr)
                sys.exit(1)
            try:
                a_width = int(sys.argv[w_idx + 1])
            except ValueError:
                print(f'[ERROR] --image-width 必须是整数, 收到 {sys.argv[w_idx + 1]}', file=sys.stderr)
                sys.exit(1)
        a_idir = None
        if '--image-dir' in sys.argv:
            d_idx = sys.argv.index('--image-dir')
            if d_idx + 1 >= len(sys.argv):
                print('[ERROR] --image-dir 需要一个值', file=sys.stderr)
                sys.exit(1)
            a_idir = sys.argv[d_idx + 1]
            if not os.path.isdir(a_idir):
                print(f'[ERROR] --image-dir 目录不存在: {a_idir}', file=sys.stderr)
                sys.exit(1)
        sheet, emb, miss = attach_official_images(attach_xlsx, a_manifest, image_dir=a_idir,
                                                  display_width=a_width)
        if not sheet:
            sys.exit(1)
        print(f'[OK] {attach_xlsx} 已追加「{sheet}」: 嵌图 {emb} 张, 缺失 {miss} 张')
        sys.exit(0)
    json_path = sys.argv[1]
    out_path = sys.argv[2]
    skip_sales = '--no-sales' in sys.argv
    allow_missing = '--allow-missing-series-id' in sys.argv
    series_id_override = None
    if '--series-id' in sys.argv:
        idx = sys.argv.index('--series-id')
        if idx + 1 >= len(sys.argv):
            print('[ERROR] --series-id 需要一个值 (例: --series-id 7806)', file=sys.stderr)
            sys.exit(1)
        series_id_override = sys.argv[idx + 1]
    official_images = None
    if '--official-images' in sys.argv:
        idx = sys.argv.index('--official-images')
        if idx + 1 >= len(sys.argv):
            print('[ERROR] --official-images 需要一个值 (例: --official-images '
                  'official_images_6962.json)', file=sys.stderr)
            sys.exit(1)
        official_images = sys.argv[idx + 1]
        if not os.path.exists(official_images):
            print(f'[ERROR] --official-images 文件不存在: {official_images}', file=sys.stderr)
            sys.exit(1)
    image_width = 220
    if '--image-width' in sys.argv:
        idx = sys.argv.index('--image-width')
        if idx + 1 >= len(sys.argv):
            print('[ERROR] --image-width 需要一个值 (例: --image-width 220)', file=sys.stderr)
            sys.exit(1)
        try:
            image_width = int(sys.argv[idx + 1])
        except ValueError:
            print(f'[ERROR] --image-width 必须是整数, 收到 {sys.argv[idx + 1]}', file=sys.stderr)
            sys.exit(1)
        if image_width < 60 or image_width > 1200:
            print(f'[ERROR] --image-width 需在 60~1200 之间, 收到 {image_width}', file=sys.stderr)
            sys.exit(1)
    image_dir = None
    if '--image-dir' in sys.argv:
        idx = sys.argv.index('--image-dir')
        if idx + 1 >= len(sys.argv):
            print('[ERROR] --image-dir 需要一个值 (例: --image-dir ./images)', file=sys.stderr)
            sys.exit(1)
        image_dir = sys.argv[idx + 1]
        if not os.path.isdir(image_dir):
            print(f'[ERROR] --image-dir 目录不存在: {image_dir}', file=sys.stderr)
            sys.exit(1)
    try:
        build_xlsx(json_path, out_path, skip_sales=skip_sales,
                   series_id_override=series_id_override,
                   allow_missing_series_id=allow_missing,
                   official_images=official_images,
                   image_width=image_width,
                   image_dir=image_dir)
    except SeriesIdMissingError:
        # v0.0.16: 缺 series_id → exit 2, 不生成 xlsx (原因/修法已在 stderr 打出)
        sys.exit(2)

