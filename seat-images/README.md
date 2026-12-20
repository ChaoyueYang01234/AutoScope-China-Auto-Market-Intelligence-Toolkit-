# AutoScope 座椅识图与获取模块 / Seat Image Recognition & Retrieval

> 面向座椅工程师的座椅图片检索模块，后期作为 AutoScope 的一个功能模块持续开发。
>
> A seat-image recognition and retrieval module for seat engineers, developed as a feature module of AutoScope.

## 定位

给定车型（车系/车款）和座位位置，从汽车之家座椅图库获取对应座椅图片，并支持：

- 新车型图库按需抓取（无需预先存在车型标注数据库）；
- 主驾驶、副驾驶、后排左/右等座位图片检索；
- VLM 离线预标注与人工复核；
- DINOv2/CLIP embedding 粗筛；
- 后续扩展腿托、零重力等座椅功能状态。

本模块初期由座椅工程师发起，目标是把“看座椅图片”从人工翻图变成可复用的检索流程，并接入 AutoScope 的车型解析、配置数据和图片工作流。

## 与 AutoScope 的关系

- AutoScope 负责车系/车款解析、配置表、销量与官方图片；
- `seat-images/` 负责座椅图库的语义索引、座位检索和图片复核；
- 当前按独立模块开发，后续合并到 AutoScope 主流程中，通过车系 ID、车款 ID 和图片 URL 对接。

## 当前进度（2026-12-19）

- **L9 / ES9 数据**：L9 302 张图库、120 张标注；ES9 1,095 张图库、150 张随机样本、37 张标注。
- **VLM 试点**：使用 `deepseek/deepseek-flash` 对 ES9 未标注图片做 28 张预标注；盲测 viewpoint 6/10、row_position 5/10，适合粗筛，不适合最终标签。
- **M9 Ultimate 测试**：抓取车系 7207 座椅图库 1,434 张，筛选 Ultimate 547 张，定位到 3 个 Ultimate 车款的主驾驶座椅照片。
- **Embedding 检索**：DINOv2-small ONNX q4 + L9/ES9 多座位参考图；M9 Ultimate 547 张排序耗时约 15 秒 CPU、API token 0；主驾 Top-10 人工抽检 10/10，四类座位 Top-3 人工抽检 9/9 合理。
- **P0 多座位检索**：复用现有标注建立 28 张参考图（主驾 7、副驾 5、二排 8、三排正面 3、三排尾门 5），不新增人工标注。
- **成本审计**：VLM 直用与自训练/embedding 对比、旧报告 token 口径复核。

详细记录见 `docs/`。

## 技术路径

```text
新车型名称 / 车系 ID / 车款
        ↓
1. 抓取汽车之家 cat=3 车厢座椅图库元数据 + 缩略图
        ↓
2. 规范化 series_id / specid / spec_name / picid / gallery_order
        ↓
3. 视觉检索：
   - Embedding 粗筛：DINOv2 / CLIP / SigLIP（本地，0 API token）
   - VLM 离线预标注：结构化字段 + 置信度
        ↓
4. 按座位排序 Top-K
        ↓
5. 人工/VLM 复核低置信、后排左/右、腿托/零重力细节
        ↓
6. 积累样本 → 冻结 backbone 训练轻量分类头
```

### 标签字段

- `viewpoint`：前排全览 / 前排3/4斜侧 / 主驾局部 / 二排全景 / 三排全景 / 尾门向前 / 门板按键 / 座椅功能特写 / 其它
- `row_position`：主驾 / 副驾 / 二排 / 三排 / 多排混合 / 未知 / 待人工
- `seat_position`：主驾 / 副驾 / 后排左 / 后排右 / 多座 / 无法判断（逐步补充）
- `legrest_state`、`zero_gravity_state`：按配置先验 + 图像证据联合判断

## 目录结构

```text
seat-images/
  scripts/                     抓取、清单、标注包、embedding 查询
  scripts/fetch_seat_images.mjs       汽车之家座椅图库抓取
  scripts/seat_embedding_query.py     通用 embedding 检索
  scripts/embed_seat_images.py        M9 专项验证脚本
  scripts/build_reference_set.py      从已有标注构建多座位参考集
  scripts/seat_retrieval.py           一键抓取→embedding→Top-K
  docs/                        调研、成本审计、方案与试点报告
  inputs/annotations/          已有标注 CSV
  outputs/                     预标注、M9 结果、小型索引
  examples/aito-m9-ultimate/   M9 测试 manifest 与排序结果
  examples/references/         通用参考图 + tag_catalog.json（6 个标签）
  models/dinov2-small/         模型配置（ONNX 权重需按需下载）
  requirements.txt
```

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
  --out outputs/m9-gallery.json \
  --download-thumbnails examples/aito-m9-ultimate/images
```

### Embedding 检索示例

```bash
.venv/bin/python scripts/seat_embedding_query.py \
  --manifest examples/aito-m9-ultimate/manifest-ultimate.json \
  --images examples/aito-m9-ultimate/images \
  --reference-dir examples/references \
  --out examples/aito-m9-ultimate/embedding-ranking-multilabel.json \
  --top-k 20
```

### 新增查询标签（无需训练/改代码）

> 推荐用法：把“典型拍摄角度 + 典型内容”做成一个标签文件夹（3～8 张，来自 ≥2 个车型、尽量覆盖不同颜色/状态），
> 批量检索会对每个车型返回相似图 Top-K。参考图越“典型”（多车型都有），跨车型越稳定。

1. 在 `examples/references/` 下新建标签文件夹，如 `second-row-center-armrest/`，放入 3～5 张以上人工确认正确的参考图（尽量覆盖不同颜色、角度、状态）；
2. 在 `examples/references/tag_catalog.json` 中登记该标签的 `description` 与维度（`row / position / view / state`）；
3. 校验参考集：`python scripts/check_reference_set.py`；
4. 用 `--label second-row-center-armrest` 只查询该标签。

### 置信度与无匹配

```bash
.venv/bin/python scripts/seat_embedding_query.py \
  --manifest work/es8-5seat-test/manifest-5seat.json \
  --images work/es8-5seat-test/images \
  --reference-dir examples/references \
  --out work/es8-5seat-test/rank.json \
  --top-k 20 --label second-row-center-armrest
```

每个标签在 `tag_catalog.json` 配置 `min_score` 与 `review_min`，输出三级判定：

- `accepted`：top1 ≥ min_score，通过；
- `needs_review`：review_min ≤ top1 < min_score，需人工复核；
- `no_match`：top1 < review_min，无匹配（淘汰，top_k 为空，不下载原图）；
- `not_applicable`：按标签的 `requires.seat_count_in` 过滤后无适用车款（如五座车查第三排、六座车查五座中央扶手）。

车款名无座数信息时，可在 targets 中配置 `spec_seats`（如 `{"76536":6,"77859":6}`）或传 `--spec-seats`；
未知座数时高分结果会降级为 needs_review。详见 `docs/检索结果校验与淘汰规则_2026-12-20.md`。

### 批量获取多车型图片（模板式检索）

```bash
# targets 示例见 examples/batch_targets_demo.json
.venv/bin/python scripts/batch_retrieval.py \
  --targets examples/batch_targets_demo.json \
  --out-dir work/batch-demo \
  --top-k 10 --save-topk 3
```

- 每个车型自动抓取图库（支持 `spec_ids` 过滤到具体车款）、下载缩略图、计算 embedding（每车型独立缓存，重跑只算新增图片）、按所有参考标签排序；
- **多车型并行**：`--workers N`（默认 2）；**断点续跑**：`--resume` 跳过已有 ranking 的车型；
- **超时重试**：`--fetch-timeout 900 --query-timeout 600 --fetch-retries 1`，失败只影响该车型；
- `--save-topk N` 并发下载每个标签 Top-N 原图到 `<target>/top/<label>/`；
- 每个车型目录含 `ranking.json`、`review.html`、`status.json`、`fetch.log`、`query.log`、`gallery.json`、`images/`；
- 顶层 `batch-summary.csv/json` 在每个车型完成后原子更新；targets 可带 `spec_ids / spec_seats / labels`；
- 非法 target（如 non-numeric series_id）启动校验时拦截；有 error 时进程退出码为 1；
- 查询阶段 0 LLM token，只消耗 CPU。

### 回归测试

```bash
.venv/bin/python scripts/eval_retrieval.py --cases examples/eval/cases.json
```

### 一键抓取新车型并检索

```bash
.venv/bin/python scripts/seat_retrieval.py \
  --series-id 7207 \
  --out-dir work/seat-retrieval-7207 \
  --reference-dir examples/references \
  --top-k 10
```

> 查询第三排“正面全揽”请使用 `third-row-front`；尾门视角使用 `third-row-rear`。

> `examples/aito-m9-ultimate/images` 为图库缩略图，体积较大，不纳入 Git；请先通过抓取脚本下载。
> 参考图位于 `examples/references/main-driver/`，来自 L9/ES9 主驾全览样本。

## 当前限制与下一步

- 参考集覆盖主驾/副驾/二排/三排正面/三排尾门/二排中央扶手共 6 个标签、37 张参考图；
- 状态维度（直立 vs 放倒）尚未正式拆出，放倒照片仍可能混入 Top-K；
- 置信度阈值需按标签校准（图库连拍会导致 Top-1/Top-2 分差很小）；
- 现有有效标注仍偏少，暂不训练大模型；先做 embedding 检索 + VLM 复核；
- 需要按车系隔离的测试集和 Top-K 指标；
- 与 AutoScope 合并时复用其车型解析、配置表和图片工作流。

## English Summary

Seat Image Recognition & Retrieval is a seat-engineer-oriented module of AutoScope. It fetches a new model's Autohome seat gallery, builds a lightweight index, and retrieves seat photos by vehicle and seat position using VLM pre-labeling and local DINOv2/CLIP embedding retrieval. The module can run standalone and is designed to merge with AutoScope's series/spec/configuration and image workflows.
