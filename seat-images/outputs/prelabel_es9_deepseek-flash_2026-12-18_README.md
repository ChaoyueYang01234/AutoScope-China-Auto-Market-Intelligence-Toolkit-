# DeepSeek Flash 预标注批次说明（2026-12-18）

- 累计预标注 28 张 ES9 未标注图片：pilot1 8 张 + batch2 20 张。
- 合并文件：`outputs/prelabel_es9_deepseek-flash_2026-12-18.csv`
- 字段：batch、picid、spec_name、viewpoint、row_position、legrest_state、zero_gravity_state、confidence、note、model、status。
- 盲测校准结果见 `outputs/prelabel_pilot_deepseek-flash_2026-12-18_README.md`：viewpoint 6/10、row_position 5/10。
- 当前结果均为“预标注-待人工复核”，不能直接作为最终标注。