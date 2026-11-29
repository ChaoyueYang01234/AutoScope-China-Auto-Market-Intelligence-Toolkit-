# 懂车帝销量榜 API 详细参考

> **使用场景**：本文件是 v0.0.7 销量数据源的完整技术参考。SKILL.md 只讲"如何用 fetch_sales.mjs"，本文件讲懂车帝 API 本身的端点、参数、字段、限制、调试方法。Agent 遇到销量相关问题时，按需读本文件。

## 1. 端点

```
GET https://www.dongchedi.com/motor/pc/car/rank_data
```

无加密、无签名、无 cookie、无 token 验证。WAF/验证码均未启用。

## 2. 完整参数表

### 2.1 必需参数

| 参数 | 值 | 说明 |
|---|---|---|
| `aid` | `1839` | app id（固定） |
| `app_name` | `auto_web_pc` | 固定 |
| `rank_data_type` | `2` | 销量榜（详见第 4 节枚举） |
| `offset` | `0` | 分页起点 |
| `count` | `20` (或 `100`) | 每页条数，实测最多 100 |

### 2.2 可选筛选

| 参数 | 取值 | 含义 |
|---|---|---|
| `month` | `202607` (YYYYMM) | 不传=当前月；实测支持 202601~202607 |
| `new_energy_type` | 空=全部, `0`=燃油, `1`=纯电, `2`=插混, `3`=增程 | **注意：空=全部，0=燃油**（反常识） |
| `brand_id` | 数字 | 不传=全部 |
| `price` | 区间编码 | 不传=全部 |
| `manufacturer` | 厂商编码 | 不传=全部 |
| `outter_detail_type` | 能源类型编码 | 不传=全部 |
| `nation` | `0` | 实测被忽略（国产/合资筛选暂不可用） |

## 3. 必需请求头

```
User-Agent: Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36
Referer: https://www.dongchedi.com/sales
Accept: application/json
```

不需要 Cookie / x-sign / x-timestamp / token。

## 4. rank_data_type 枚举（2026-08-19 实测）

| rdt | 榜单类型 | 第一名（2026-07） |
|---|---|---|
| 0/8/16/32/128/256/512/1024 | 默认（关注度） | Model Y 1,440,117 日均关注度 |
| 1 | 用户关注度榜 | Model Y 1,294,987 |
| **2** | **销量榜（v0.0.7 用此）** | **Model Y 59,836** |
| 4 | 评论榜 | — |
| 64 | 本地销量/上险榜 | 按城市分 |

`type` 参数（path 里的 `?type=xxx`）被忽略；真正控制榜单类型的是 `rank_data_type` 参数。

## 5. 响应结构

```json
{
  "prompts": "",
  "status": 0,
  "message": "success",
  "data": {
    "head_info": {"title": "", "text": ""},
    "paging": {"count": 20, "has_more": true, "offset": 0, "total": 0},
    "list": [
      {
        "series_id": 4363,
        "series_name": "Model Y",
        "image": "https://...",
        "rank": 1,
        "min_price": 26.35,
        "max_price": 31.35,
        "last_rank": 1,
        "count": 59836,
        "score": 0,
        "car_review_count": 2948,
        "text": "",
        "show_trend": true,
        "descender_price": 0,
        "offline_car_ids": [...],
        "online_car_ids": [...],
        "series_pic_count": 9828,
        "brand_id": 63,
        "outter_detail_type": 12,
        "brand_name": "特斯拉",
        "sub_brand_id": 385,
        "sub_brand_name": "特斯拉中国",
        "price": "26.35-31.35万",
        "dealer_price": "26.35-31.35万",
        "has_dealer_price": true,
        "review_tag_list": null,
        "part_id": ""
      }
    ],
    "sells_rank_month": null
  }
}
```

## 6. 关键字段映射（v0.0.7 用到的）

| 字段 | 含义 | 用法 |
|---|---|---|
| `series_id` | 懂车帝内部车系 ID | **不与 autohome 互通**，建映射表用 series_name 匹配 |
| `series_name` | 车系名 | 用于与 autohome `series_name` 匹配（exact / contains / suffix_stripped） |
| `brand_name` | 品牌名 | 辅助匹配 |
| `sub_brand_name` | 子品牌名 | 辅助匹配（如"特斯拉中国"vs"特斯拉"） |
| `count` | 销量 | 直接写 xlsx |
| `rank` | 当前排名 | 显示用 |
| `price` | 价格区间字符串 | 显示用 |
| `min_price` / `max_price` | 价格区间数字 | 数值计算 |
| `outter_detail_type` | 能源/级别编码 | 数值不直观，用 `sub_brand_name` 兜底 |

## 7. 限制与坑

1. **`sells_rank_month` 恒 null** —— 历史月份字段在 rdt=2 时为空，需要自己从 `month` 参数推断
2. **`total` 恒 0** —— 用 `paging.has_more` 判断是否有下一页
3. **`nation` 被忽略** —— 国产/合资筛选暂不可用
4. **懂车帝 series_id 与 autohome series_id 不同体系** —— 需要用"车系名"做软匹配（见 SKILL.md "销量自动回填逻辑"）
5. **`new_energy_type=0` 是燃油，不是全部**（反常识） —— 拉全部榜时不传该参数
6. **历史月份窗口** —— 实测支持 202601+ 至少 7 个月，更早未测可能限制 6-12 个月
7. **字段改名风险中** —— 单元测试覆盖关键字段 + audit log

## 8. 兜底源

如果懂车帝端点失效，按以下顺序尝试：

1. **搜狐汽车月度文章** —— 每月初会有"X 月汽车销量排行榜"文章，数据来自乘联会
2. **marklines.com** —— 国际汽车数据平台，中国区有月度批发/零售数据（需注册）
3. **新浪汽车/网易汽车月度稿件** —— 转载乘联会数据，URL 稳定但需要 HTML 解析

如果以上都不可用，回到 v0.0.5 的手工回填方式（用户从易车截图复制）。

## 9. 调研溯源


## 10. fetch_sales.mjs 用法速查

```bash
# 拉当月 TOP100
node fetch_sales.mjs --list 100

# 拉指定月
node fetch_sales.mjs --month 202607 --list 100

# 强制刷新（忽略缓存）
node fetch_sales.mjs --month 202607 --refresh

# 单车型快速查
node fetch_sales.mjs --month 202607 --match "星愿"
# → { query: "星愿", month: "202607", series_id: 20154, count: 55105, rank: 2, ... }

# 写到文件
node fetch_sales.mjs --month 202607 --out ./sales_202607.json

# 能源筛选
node fetch_sales.mjs --month 202607 --energy 1  # 纯电
```

**缓存**：`应用数据目录/.cache/dongchedi_sales/<YYYYMM>.json` (TTL 7 天)
**Audit**：`应用数据目录/.audit/dongchedi_sales.log` (JSONL)
