# 销量口径细则（1.0.18）

> 适用于 `scripts/fetch_sales.mjs` + `scripts/json_to_xlsx.py` 的销量链路。
> 背景与原始诊断见文件存储云文档《汽车之家配置追踪 · 销量抓取稳定性诊断（2026-11-20）》。
> 接口原始参数见 [dongchedi-api.md](dongchedi-api.md)。

## 1. 端点与抓取参数

```
GET https://www.dongchedi.com/motor/pc/car/rank_data
  aid=1839  app_name=auto_web_pc  rank_data_type=2
  Referer: https://www.dongchedi.com/sales
```

**无签名、无 cookie、无 WAF**（实测 44 次请求 0 error，单次 306~812ms）。所以销量问题**不要往网络稳定性上查**。

关键约束：**端点单页 `count` 硬上限 100**，但 `offset` 翻页有效，实测可取到 ≥600 条（`has_more=true`）。

## 2. 取榜深度（1.0.18 起默认 600）

```bash
node scripts/fetch_sales.mjs                      # 默认：最新可用月 + 深度 600
node scripts/fetch_sales.mjs --depth 100          # 只看 Top100
node scripts/fetch_sales.mjs --depth 600 --month 202603
```

| 深度 | 在售车系命中率（1939 个在售车系实测） | 备注 |
|------|--------------------------------------|------|
| Top100 | **7.1%** | 旧默认，绝大多数车型永远抓不到 |
| Top600 | **35.9%** | 现默认 |

命中率的含义：**在榜上能找到销量数据的在售车系占比**。不是匹配算法的问题，是榜本身的覆盖问题——很多车系月销量进入不了 Top100。

**猛士自家 M817 在榜上位次 #348~#406**，Top100 永远抓不到，Top600 六个月全部命中。这不是巧合，是自家车在中腰部。

`json_to_xlsx.py` 侧对应环境变量 `AUTOHOME_SALES_DEPTH`（默认 600）。

## 3. 静默回退（最隐蔽的坑）

请求的月份**不在接口可用窗口**时，接口返回 `status=0` / `success`，但**内容是最近一个可用月的榜** —— 不报错、不标记、不提示。

实测可用窗口（2026-11-20）：`202411~202610` 连续 + `202312` 孤例；`202611`（当月）/ `202612` / `202401~202410` / `202201~202311` **全部回退到 202610**。

旧代码的 `fetch_sales.mjs` 用**请求值**给 payload 打标（`payload.month`），默认 month = 当月 → 必然错标成"当月=上个月数据"。这就是 SKILL.md 里 2026-08 与 2026-07 销量同为 59,836 的成因。

**1.0.18 的防护**：

1. 探针页返回 `sells_rank_month` = **可用月份清单**（近 6 个月 + 近半年 500 + 近一年 1000 累计）。注意：**202603 这类不在近 6 月清单里但确实可用的月份也存在**，所以**不能只靠清单判定**，必须用指纹。
2. 取锚点月（清单中最新月）算 **top20 指纹**：`series_id:count` 序列拼接。
3. 请求月的 top20 指纹与锚点月**完全相同** → 判定静默回退 → **exit 3，不写缓存**，stderr 提示改用 `available_months` 里的月份。
4. 审计日志记 `silent_fallback` 事件。

## 4. 缓存键（1.0.18 起含能源类型与深度）

```
应用数据目录/.cache/dongchedi_sales/<YYYYMM>_<all|e0|e1|e2|e3>[_d<depth>].json
```

- TTL 7 天
- **能源类型隔离**：`--energy 0`=燃油 / `1`=纯电 / `2`=插混 / `3`=增程，不传=全部。旧版只按月份缓存，燃油榜与纯电榜会互相串味。
- **深度进键**：Top100 的缓存不能被当 Top600 用。
- `_meta.json` 记最近一次可用月（TTL 12h），供 `auto` 模式与 `json_to_xlsx.py` 反查最新发布月。

## 5. 匹配层级（`json_to_xlsx.py`）

| tier | 规则 | 销量行显示 |
|------|------|-----------|
| tier1 | **同族合并**：同 base 名不同后缀（如 秦PLUS / 秦PLUS DMi）→ 各自求和 | `23,932 (懂车帝 #42 +2 同族合并)` |
| tier2 | 完全相等 | `71,337 (懂车帝 #1)` |
| tier3 | 近似包含（**带变体护栏**） | `…近似匹配` |
| — | 多候选 → `ambiguous`，不猜 | `N/A` |
| — | 未命中 | `N/A` |

**变体护栏（1.0.18 修正）**：tier3 只在「剥掉品牌前缀 + 剥掉动力类型后缀后相等」时才允许命中。否则会出事：

| 车型 | 错误命中 | 错误值 | 正确 |
|------|--------|--------|------|
| AION S MAX | AION S | 1,542 | 不命中 |
| 奥迪A7 | 奥迪A7L | — | 不命中 |
| 奥迪Q3 Sportback | 奥迪Q3 | — | 不命中 |

**召回与精度是取舍**：收紧后命中率从 35.9% 降到 26.7%，但被拒的 180 条经逐条核对**全是错配**。宁可在表里写 N/A 交人工，也不要给一个看着像那么回事的错数。

## 6. 匹配审计日志

`应用数据目录/.audit/dongchedi_match.log`（JSONL），**未命中也写**：

```json
{"ts":"...","series_name":"某车型","tier":"not_found","reason":"no_candidate"}
{"ts":"...","series_name":"秦PLUS","tier":"family","candidates":["秦PLUS","秦PLUS DMi"],"count":14376,"rank":42}
```

用途：表里那行 N/A 到底是"这个车真没进榜"还是"匹配算法没认出来"，看日志就能分辨，不用重跑一遍猜。

## 7. 历史月数与基月

`json_to_xlsx.py` 拉历史销量时，**基月取"最近一个已发布月"**，不是"当前自然月"——当前月的数据通常还没出。

**窗口包含基月本身（1.0.19 修正的 off-by-one）**：基月 = 最新已发布月时，拉 6 个月得到的是 `202610 … 202605`，**首行就是最新已发布月**。

> 旧实现 `for i in range(1, months_back + 1)` 把基月自己漏掉了：基月 202610 却只出 `202609…202604`，表现就是"懂车帝明明有 10 月销量，表里却停在 9 月"。修法是 `range(0, months_back)`。自测 Case 18/19 已按新语义改写，并加 Case 21 钉住"首行 == 基月"。

兜底：拿不到"最新已发布月"时（网络失败），基月退回**上一个自然月**（`fallback_base_month()`），避免凭空多出一行未发布的当月 N/A。`--no-sales` 的占位行同样用这个基月。

```bash
AUTOHOME_SALES_HISTORY_MONTHS=12 python3 scripts/json_to_xlsx.py ...   # 默认 6
AUTOHOME_SALES_MONTH=202608 python3 scripts/json_to_xlsx.py ...         # 强制单月
python3 scripts/json_to_xlsx.py ... --no-sales                          # 跳过（保留 N/A 占位行）
```

## 8. 常用命令

```bash
# 紧凑摘要（默认输出，不灌 agent 上下文）
node scripts/fetch_sales.mjs --month 202603
# → {"month":"202603","requested_month":"202603","energy":null,"count":600,"pages":6,
#    "elapsed_ms":812,"source":"cache","available_months":[...],"top3":[...]}

# 单个车型匹配
node scripts/fetch_sales.mjs --match "猛士M817"

# 写完整 payload（供 json_to_xlsx.py 消费）
node scripts/fetch_sales.mjs --month 202603 --out /tmp/sales_202603.json

# 完整 payload 打到 stdout（调试用，慎用——输出很大）
node scripts/fetch_sales.mjs --full

# 强制刷新（忽略缓存）
node scripts/fetch_sales.mjs --refresh
```

**输出默认是紧凑摘要**（1.0.18 改动）：旧版把整个 payload 打进 stdout，agent 每跑一次就要读几万 token。现在默认只回一行摘要，需要完整数据用 `--out` 落文件。

