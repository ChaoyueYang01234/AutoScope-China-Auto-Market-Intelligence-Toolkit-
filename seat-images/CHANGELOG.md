# Changelog — seat-images

## 2026-12-21

### Added
- `examples/references/second-row-bench/`：8 张五座车型后排长条坐垫参考图，避免五座车型误用六座独立座椅标签。
- `examples/references/front-console/`：6 张前排中央扶手/副仪表台负样本图，用于把后排中央扶手误匹配到的前排 console 候选过滤掉。
- `tag_catalog.json` 新增 `second-row-bench`（5 座适用，min_score 0.80 / review_min 0.75）与 `front-console`（负样本标签，min_score 0.85 / review_min 0.78）。

### Changed
- 五座后排检索改用 `second-row-bench`；中央扶手候选结合 `second-row-center-armrest` 与 `front-console` 分数差做过滤，减少前排 console 与座椅放倒照片误召回。
- `README.md` 更新标签表与参考集统计。

## 2026-12-20

### Added
- `scripts/batch_retrieval.py`：多车型批量抓取+检索（并行 workers、断点续跑 `--resume`、超时重试、失败隔离、每车型缓存、`status.json/fetch.log/query.log`、原子汇总、review.html、Top-K 原图并发下载）。
- `scripts/eval_retrieval.py` + `examples/eval/cases.json`：回归测试（7 条用例，7/7 通过）。
- `scripts/check_reference_set.py`：参考集目录 / 标签登记 / 图片可读性 / 重复校验。
- `examples/references/tag_catalog.json`：标签目录（description / dimensions / thresholds / requires）。
- `examples/references/second-row-center-armrest/`：9 张中央扶手参考图。
- 输出 verdict：`accepted / needs_review / no_match / not_applicable`；`rejected_top` 保留诊断候选。

### Changed
- `scripts/seat_embedding_query.py`
  - 每标签 `min_score / review_min` 判定；
  - 座位数适用性过滤（`requires.seat_count_in`，支持 `--spec-seats` / `--no-seat-filter`）；
  - `--cache` npz embedding 缓存、`--label`、`--spec-ids`、`--pool`、`--threads`；
  - 未知座数的高分结果降级为 `needs_review`。
- `scripts/fetch_seat_images.mjs`
  - `--spec-ids` 车款过滤；`--concurrency` 缩略图并发；`--page-concurrency` 分页并发；
  - 个别缩略图失败仍写出 manifest（记录 `download_failures`）。
- `scripts/seat_retrieval.py`：透传阈值参数并显示 verdict。
- `scripts/batch_retrieval.py`：并行/续跑/超时/重试/错误隔离增强；每车型独立缓存。
- `README.md`、`docs/` 文档补齐与索引。

### Fixed
- 第三排“全览”视角拆分：`third-row-front` 与 `third-row-rear`。
- 中央扶手误召回（座椅放倒照片）通过扩充参考图并排除误召回图改善。
- 批量任务个别车型失败时不再中断整批；共享缓存并发写冲突消除。

## 2026-12-19

- 建立多座位参考集（P0，28 张）：main-driver 7、front-passenger 5、second-row 8、third-row-front 3、third-row-rear 5。
- 第三排正面/尾门视角拆分验证（ES8 六座 `13706667`）。
- 低标注成本落地路线定稿（配置事实 + 图片事实）。

## 2026-12-18

- 项目初始：图库抓取、manifest 规范化、VLM 预标注试点与成本审计、M9 Ultimate 主驾检索验证。
