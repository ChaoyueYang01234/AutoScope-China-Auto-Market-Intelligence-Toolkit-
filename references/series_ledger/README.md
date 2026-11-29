# 全车系台账（brands.csv）说明与署名

## 这是什么

汽车之家**全量车系目录**的离线快照。每个车系一行，含车系名、汽车之家 `series_id`、价格页 URL，
以及上游扫描到的车款数（车系名后的 `(数字)`）与「停售」标记。

用途只有一个：**把 series_id 的获取路径从「开浏览器跑车型发现」缩短成「查表」**。

## 字段

原始文件是 3 列的 CSV，表头行是 `0,1,2`（上游自己加的列名，非字段名）。

| 列 | 内容 | 示例 |
|---|---|---|
| 0 | 车系名（尾部 `(数字)` = 车款数；`(停售)` = 已停售） | `猛士X700 (3)` / `宋 (停售) (48)` |
| 1 | 汽车之家 series_id，格式 `series_<数字>` | `series_8730` |
| 2 | 价格页 URL | `https://car.autohome.com.cn/price/series-8730.html` |

当前快照：**3907 个车系**（其中 1969 个标记停售）。

## 来源与版本

- 上游项目：<https://github.com/swoiow/autohome>
- 本文件：`brands.csv`（仓库根目录）
- 上游提交：`a5eeb0dbecbb`（2026-10-16，`Update brands.csv (v202609)`）
- 本地同步时间：2026-11-18（上游每月由 GitHub Actions 重扫汽车之家车系树后提交一次）

## 许可与署名

上游 LICENSE 原文分两条许可：

- **代码部分**：Apache-2.0
- **数据文件与数据集**：CC BY 4.0，使用时须署名 **PyLab.me**

本台账属上游的「数据」部分，因此按 **CC BY 4.0** 使用并署名 **PyLab.me**。
台账内数据的**原始实体版权归汽车之家所有**；本台账仅用于内部车型配置追踪的 series_id 索引，
不作为配置数据源向第三方再分发。

署名写法（引用本台账时照抄）：

> 全车系台账数据来源：swoiow/autohome（GitHub），作者 PyLab.me，按 CC BY 4.0 许可使用；
> 原始数据实体版权归汽车之家所有。

## 两个副本

| 位置 | 用途 |
|---|---|
| 云盘 `用户指定存储目录/_series_ledger/brands.csv` | 源文件，供人看/存档；同步时**原地覆盖**，链接不变 |
| skill 本地 `references/series_ledger/brands.csv` | 运行时零下载读取的那份，查表走这里 |

## 怎么刷新

```bash
cd <skill 目录>
python3 scripts/sync_series_ledger.py            # 上游 → 本地 + 原地覆盖云盘
python3 scripts/sync_series_ledger.py --dry-run  # 只看变更单，不写任何东西
python3 scripts/sync_series_ledger.py --source drive  # 从云盘拉回本地
```

## 已知局限（重要）

1. **月度快照，会滞后**：上游每月扫一次，两个月内新上市的车系可能不在表里。
   台账未命中时**正常回落**到 `discover_series.mjs` 走原来的浏览器发现流程。
2. **series_id 可能变更**：汽车之家调整车系结构时 id 可能变。
   所以命中台账后仍会用抓取到的**实际车款数**与台账里的车款数对账，明显不符会告警，不会静默继续。
3. **别把它当配置数据源**：本表只有「有哪些车系 + id + 车款数」，没有配置项。
   配置仍按 skill 原有流程从汽车之家抓取。

