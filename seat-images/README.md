# AutoScope 座椅识图与获取模块 / Seat Image Recognition & Retrieval

> 面向座椅工程师的座椅图片检索模块，作为 AutoScope 的功能子模块持续开发。
>
> A seat-image recognition and retrieval module for seat engineers, developed as a feature module of AutoScope.

## 项目背景

本模块由座椅工程师发起。日常工作中经常需要从汽车之家的海量车型图库里找出某个车型、某个座位位置、某个典型视角或部件的照片（例如第三排正面全览、五座二排中央扶手、主驾驶座椅等），手工翻图效率低且容易漏图。

因此本模块采用**低标注成本路线**：

- **配置事实**由 AutoScope 配置表/车款信息确定（座位布局、腿托、零重力等）；
- **图片事实**由本地 DINOv2-small embedding 参考图检索 + 少量人工复核确定；
- 不训练模型、不逐车型标注；新增查询意图只需要新增参考图文件夹，即可在多车型上批量复用；
- 查询阶段不消耗 LLM token，只消耗本地 CPU。

## 能力总览

- 按车系/车款抓取汽车之家 cat=3 车厢座椅图库（支持车款过滤、并发下载、断点复用）；
- 基于参考图的模板式检索（DINOv2-small ONNX，本地运行，0 LLM token）；
- 可扩展标签：文件夹即标签，新增“典型角度 + 典型内容”的参考图即可扩展查询；
- 结果校验：分数阈值三级判定（通过 / 需人工复核 / 无匹配）+ 座位数适用性过滤；
- 批量多车型处理：并行 workers、断点续跑、超时重试、失败隔离、原子汇总；
- 输出 Top-K、原图下载、`review.html` 人工复核页、CSV/JSON 汇总；
- 回归测试（eval cases）保障流程稳定。

## 与 AutoScope 的关系

- AutoScope 负责车系/车款解析、配置表、销量与官方图片；
- `seat-images/` 负责座椅图库抓取、参考图检索、结果校验与人工复核；
- 当前以独立子模块开发，后续合并到 AutoScope 主流程：通过 `series_id / specid / picid` 对接，配置先验（座位数、腿托、零重力等）由 AutoScope 配置表提供；
- 模块沿用仓库根目录的 Apache-2.0 许可。

## 当前进度（2026-12-20）

- **参考集**：8 个标签、51 张参考图（主驾 7、副驾 5、二排 8、第三排正面 3、第三排尾门 5、二排中央扶手 9、五座后排长条座椅 8、前排 console 负样本 6），来自 L9 / ES9 / ES8 / 问界 M7 等人工确认样本。
- **已验证案例**：
  - 蔚来 ES8 六座玄金揽月特别版：`third-row-front` Top-1 命中第三排正面全览 `13706667`（用户确认）；
  - 蔚来 ES8 五座：`second-row-center-armrest` Top-5 均为已人工确认的中央扶手照片；
  - 问界 M9（跨车型、未进参考集）：1,432 张图库、6 个标签全部通过；Top-3 人工抽检第三排正面 3/3、主驾 3/3、中央扶手前两张正确（Top-1 命中 M9 5 座版）。
- **批量能力**：L9（302 张）与 M9 抽样（177 张）并行批量抓取+检索测试通过，单车型失败/非法 target 不影响整批；`--resume` 可续跑。
- **校验规则**：每标签独立阈值 + `requires.seat_count_in` 座位数过滤；回归测试 7/7 通过（含五座无第三排、六座无五座扶手、低分淘汰场景）。
- **早期工作**：L9 302 张图库、ES9 1,095 张图库；VLM 预标注试点（适合粗筛，不适合最终标签）；M9 Ultimate 主驾检索验证；VLM 与自训练/embedding 成本对比。

完整记录与报告见 [docs/索引.md](docs/索引.md)。

## 技术路径

```text
车型名称 / 车系 ID / 车款（AutoScope 配置表先验：座数、座位布局等）
        ↓
1. 抓取汽车之家 cat=3 车厢座椅图库元数据 + 缩略图（可指定 spec_ids）
        ↓
2. 规范化 series_id / specid / spec_name / picid / gallery_order
        ↓
3. 模板式视觉检索（本地 DINOv2-small ONNX，参考图均值向量）
   - 每个标签 = examples/references/<label>/ 一组典型参考图
   - 查询阶段 0 LLM token，CPU 运行，支持 embedding 缓存
        ↓
4. 结果校验：
   - 座位数适用性过滤（requires.seat_count_in）
   - min_score / review_min 三级判定：accepted / needs_review / no_match
        ↓
5. 输出 Top-K + 原图 + review.html；低置信项人工或 VLM 复核
        ↓
（可选）积累确认样本 → 作为新参考图或未来轻量分类头
```

### 早期预标注字段（历史 VLM 工作流，仅作参考）

- `viewpoint`：前排全览 / 前排3/4斜侧 / 主驾局部 / 二排全景 / 三排全景 / 尾门向前 / 门板按键 / 座椅功能特写 / 其它
- `row_position`：主驾 / 副驾 / 二排 / 三排 / 多排混合 / 未知 / 待人工
- `seat_position`：主驾 / 副驾 / 后排左 / 后排右 / 多座 / 无法判断
- `legrest_state`、`zero_gravity_state`：按配置先验 + 图像证据联合判断

## 标签体系与配置

参考图位于 `examples/references/<label>/`，标签元数据登记在 `examples/references/tag_catalog.json`：

| 标签 | 含义 | 参考图数 | min_score | review_min | 适用座数 |
|---|---|---:|---:|---:|---|
| `main-driver` | 主驾驶座椅全览 / 前排 3/4 | 7 | 0.90 | 0.85 | 全部 |
| `front-passenger` | 副驾驶座椅全览 / 前排 3/4 | 5 | 0.90 | 0.85 | 全部 |
| `second-row` | 第二排座椅整体视角 | 8 | 0.88 | 0.83 | 全部 |
| `third-row-front` | 第三排正面全览（车内正面，非尾门） | 3 | 0.88 | 0.82 | 6/7 座 |
| `third-row-rear` | 第三排尾门 / 后备箱视角 | 5 | 0.87 | 0.80 | 6/7 座 |
| `second-row-center-armrest` | 五座车型第二排中央扶手（放下/杯架） | 9 | 0.90 | 0.84 | 5 座 |
| `second-row-bench` | 五座车型第二排座椅整体/后排长条坐垫全景 | 8 | 0.80 | 0.75 | 5 座 |
| `front-console` | 前排中央扶手/副仪表台（负样本，用于排除前排 console 误匹配） | 6 | 0.85 | 0.78 | 全部 |

### 判定规则（verdict）

- `accepted`：Top-1 ≥ `min_score`，通过；
- `needs_review`：`review_min` ≤ Top-1 < `min_score`，或座数未知导致无法确认适用性，需人工复核；
- `no_match`：Top-1 < `review_min`，判无匹配并淘汰（`top_k` 为空，不下载原图）；
- `not_applicable`：座位数过滤后没有适用车款（如五座车查第三排、六座车查五座扶手）。

标签中的 `requires.seat_count_in` 从车款名解析座数（如“五座”“6座”）；车款名无座数信息时，
可在 targets 中提供 `spec_seats`（如 `{"76536": 6, "77859": 6}`）或命令行 `--spec-seats 76536:6`。

### 新增查询标签（无需训练、无需改代码）

> 推荐：把“典型拍摄角度 + 典型内容”做成一个标签文件夹（3～8 张，来自 ≥2 个车型、覆盖不同颜色/状态），
> 参考图越“典型”（多车型都有），跨车型越稳定。

1. 在 `examples/references/` 下新建标签文件夹，如 `second-row-center-armrest/`，放入人工确认正确的参考图；
2. 在 `examples/references/tag_catalog.json` 中登记 `description`、`dimensions`（`row / position / view / state`）、
   `min_score`、`review_min`，必要时加 `requires.seat_count_in`；
3. 校验参考集：`python scripts/check_reference_set.py`；
4. 查询时用 `--label <标签名>`。

## 快速开始

```bash
cd seat-images
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

### 下载 DINOv2 ONNX 模型

```bash
mkdir -p models/dinov2-small
curl -L 'https://hf-mirror.com/Xenova/dinov2-small/resolve/main/onnx/model_q4.onnx' \
  -o models/dinov2-small/model_q4.onnx
```

### 抓取新车型图库

```bash
node scripts/fetch_seat_images.mjs \
  --series-id 7207 \
  --out work/m9/gallery.json \
  --download-thumbnails work/m9/images \
  --spec-ids 77958,77307 \
  --concurrency 8
```

### 单车型 Embedding 检索

```bash
.venv/bin/python scripts/seat_embedding_query.py \
  --manifest work/m9/gallery.json \
  --images work/m9/images \
  --reference-dir examples/references \
  --out work/m9/ranking.json \
  --top-k 10 --label third-row-front --label second-row-center-armrest
```

### 批量抓取多车型（推荐）

示例 `examples/batch_targets_demo.json`：

```json
[
  {"name": "理想L9", "series_id": 6576, "spec_seats": {"76536": 6, "77859": 6}},
  {"name": "问界M9", "series_id": 7207, "spec_ids": [77958, 77307]},
  {"name": "蔚来ES9", "series_id": 8509}
]
```

```bash
.venv/bin/python scripts/batch_retrieval.py \
  --targets examples/batch_targets_demo.json \
  --out-dir work/batch-run \
  --workers 2 --top-k 10 --save-topk 3 --resume
```

- 支持每 target 的 `spec_ids`（限定车款）、`spec_seats`（座数先验）、`labels`（限定标签）；
- `--workers N` 并行处理多车型（默认 2）；`--resume` 跳过已有 ranking 的车型；
- `--fetch-timeout 900 --query-timeout 600 --fetch-retries 1` 控制超时重试，失败只影响该车型；
- 每车型独立 `embedding-cache.npz` 缓存；查询阶段 0 LLM token；
- 每车型目录输出 `gallery.json / images / ranking.json / review.html / status.json / fetch.log / query.log / top/`；
- 顶层 `batch-summary.json/.csv` 每完成一个车型原子更新；有 error 时进程退出码为 1。

### 一键抓取新车型并检索（单车型）

```bash
.venv/bin/python scripts/seat_retrieval.py \
  --series-id 7207 \
  --out-dir work/seat-retrieval-7207 \
  --reference-dir examples/references \
  --top-k 10
```

### 参考集校验与回归测试

```bash
.venv/bin/python scripts/check_reference_set.py
.venv/bin/python scripts/eval_retrieval.py --cases examples/eval/cases.json
```

> 查询第三排“正面全览”请使用 `third-row-front`；尾门视角使用 `third-row-rear`。
> `examples/aito-m9-ultimate/images` 为示例缩略图目录，体积较大不纳入 Git，请先用抓取脚本下载。

## 目录结构

```text
seat-images/
  scripts/
    fetch_seat_images.mjs       汽车之家 cat=3 座椅图库抓取（spec 过滤/并发/分页并发）
    prepare_manifest.py         规范化上游 manifest
    seat_embedding_query.py     embedding 检索 + 阈值判定 + 座位数过滤 + 缓存
    seat_retrieval.py           单车型一键抓取→检索
    batch_retrieval.py          多车型并行批量抓取→检索→原图→复核页
    eval_retrieval.py           回归测试（verdict / Top-K 命中）
    check_reference_set.py      参考集与标签目录校验
    build_reference_set.py      从已有标注构建参考集
    build_contact_sheets.py / build_annotation_*.py  标注包与联系表工具
  examples/references/          参考图（6 个标签、37 张）+ tag_catalog.json
  examples/batch_targets_demo.json  批量 targets 示例
  examples/eval/cases.json      回归测试样例
  examples/aito-m9-ultimate/    M9 示例 manifest 与排序结果
  docs/                         调研、方案、验证记录（见 docs/索引.md）
  inputs/annotations/           历史标注 CSV
  outputs/                      预标注与早期验证产物（大文件不入库）
  models/dinov2-small/          模型配置（ONNX 权重需按需下载）
  requirements.txt
```

## 文档索引

- [docs/索引.md](docs/索引.md)：全部文档导航
- [docs/低标注成本落地路线_2026-12-19.md](docs/低标注成本落地路线_2026-12-19.md)：配置事实 + 图片 embedding 的低标注路线
- [docs/第三排全览问题分析_2026-12-19.md](docs/第三排全览问题分析_2026-12-19.md)：第三排正面/尾门视角拆分
- [docs/后排中央扶手检索验证_2026-12-20.md](docs/后排中央扶手检索验证_2026-12-20.md)：可扩展标签与中央扶手验证
- [docs/多车型批量检索_2026-12-20.md](docs/多车型批量检索_2026-12-20.md)：批量检索设计与 L9/M9 实测
- [docs/检索结果校验与淘汰规则_2026-12-20.md](docs/检索结果校验与淘汰规则_2026-12-20.md)：阈值、verdict、座位数适用性
- [docs/批量抓取稳健性_2026-12-20.md](docs/批量抓取稳健性_2026-12-20.md)：并行、续跑、超时重试与失败隔离
- [CHANGELOG.md](CHANGELOG.md)：模块变更记录

## 当前限制与下一步

- 参考集为 8 个标签、51 张参考图，来源集中在 L9 / ES9 / ES8 / 问界 M7 等，颜色与造型覆盖仍有限；`second-row-bench` 仅解决五座长条座椅，`front-console` 为负样本标签；六座二排/三排与零重力展开图仍需更多车型样本；
- 状态维度（直立 vs 放倒）尚未正式拆分，放倒照片仍可能混入 Top-K；建议新增 `*-folded` 状态参考做对比排除；
- 部件级查询对座位形态敏感（5 座/6 座），需要配置先验或子标签配合；
- 置信度阈值基于现有样本校准（图库连拍会使 Top-1/Top-2 分差普遍很小，margin 仅作参考）；
- 批量抓取速度受 Browserless 元数据分页限制，多车型并发时需根据机器与限流情况调整 `--workers` / `--fetch-page-concurrency`；
- 与 AutoScope 合并时复用其车型解析、配置表和图片工作流，并由配置表提供座位数与座椅配置先验。

## 许可

Apache-2.0（见仓库根目录 `LICENSE`）。

## English Summary

Seat Image Recognition & Retrieval is a seat-engineer-oriented module of AutoScope. It fetches a new model's Autohome seat gallery, runs local DINOv2 template retrieval over curated reference folders (extensible labels, zero LLM tokens at query time), gates results with per-label score thresholds and seat-count applicability, and supports parallel batch processing across many vehicle series with resume, retry, review pages and regression tests. It runs standalone and is designed to merge with AutoScope's series/spec/configuration and image workflows.
