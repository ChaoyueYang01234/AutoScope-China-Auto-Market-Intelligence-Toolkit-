# DINOv3 + Intel XPU 技术路线与资源估算

- 项目：汽车之家座椅图片检索与识别
- 状态：技术预研 / 等待宿主机硬件核验
- 目标任务：第一阶段验证汽车之家同源图片中“主驾 3/4 视角 vs 副驾 3/4 视角”的检索与识别可行性
- 图片来源：汽车之家图库；其它人工图片仅在单独标记来源后作为参考集
- 结论摘要：Intel GPU + 容器化 PyTorch XPU 可作为首选实验路线；当前 OpenClaw agent 容器看不到 `/dev/dri`，不能据此判断宿主机 GPU 不可用。先在具备设备映射的独立训练容器中做 XPU 冒烟测试，再决定是否使用 NVIDIA。

---

## 1. 项目任务边界

第一阶段只验证：

> 在汽车之家座椅图库图片中，能否检索/区分主驾侧 3/4 视角和副驾侧 3/4 视角。

当前先不纳入：

- 零重力姿态识别；
- 腿托展开/收起识别；
- 座椅功能状态的自动判定；
- 从零训练视觉 backbone。

目标是建立预训练视觉特征基线，而不是在小样本上直接训练大模型。

---

## 2. 已有项目数据

### 2.1 理想 L9

- 汽车之家 `series_id=6576`
- 已解析座椅图片总数：302 张，2 个有图车款
- 已下载标注样本：120 张，Livis / Ultra 各 60 张
- 已有人工标注 CSV；完整标注为 120 行，其中后续提交版本已补齐原先未标注的 36 行
- 此批数据主要覆盖座椅、门板、控制按键和排位，不含零重力呈现/腿托展开正例

### 2.2 蔚来 ES9

- 汽车之家 `series_id=8509`
- 座椅图片总数：1,095 张，19 页，解析到 5 个有图车款
- 配置表有 6 个车款；另 1 款未出现在本次可解析图库清单中，不能人为补造
- 按固定随机种子 8509 对每个有图车款分层抽样 30 张，共 150 张
- 150/150 缩略图下载成功
- 当前收到一份典型样本标注：共 150 行，37 行有标注，113 行仍为空
- 已发现 1 张“腿托展开 + 零重力呈现”正例，`pic_id=12869489`，位于 ES9 行政中岛签名版、二排全景；原图已人工视觉核对
- 另有零重力按键/控制线索样本，以及腿托收起和未见样本

### 2.3 当前 agent 容器能力

当前 agent 容器检查结果：

- Debian 13 容器
- 没有 `/dev/dri`
- 没有 PyTorch、torchvision、Transformers、NumPy、Pillow、OpenCV 或 FAISS
- 没有可见 NVIDIA GPU 工具（`nvidia-smi` 不存在）

这表示**当前 agent 容器不适合直接运行模型**，但不能推断宿主机没有 Intel GPU。模型实验应通过独立训练容器访问宿主机设备。

---

## 3. Intel GPU + PyTorch XPU 可行性

PyTorch 提供 Intel GPU 的 `torch.xpu` 后端，支持推理与训练；模型可通过 `.to("xpu")` 运行。GPU 容器需要宿主机安装并加载兼容的 Intel GPU 驱动/runtime，再将设备节点映射进容器。

典型 Linux 容器设备映射形态：

```bash
DEVICE=/dev/dri/renderD128
DEVICE_GRP=$(stat --format %g "$DEVICE")

docker run --rm -it \
  --device "$DEVICE" \
  --group-add "$DEVICE_GRP" \
  -v /dev/dri/by-path:/dev/dri/by-path \
  --ipc=host \
  -v /path/to/workspace:/workspace \
  intel/pytorch:<匹配硬件与系统的tag>
```

实际镜像 tag、Ubuntu 基础版本、Intel 驱动和 GPU 型号必须配套确认，不应直接假设 `latest` 一定适合宿主机。

容器内的最低验证：

```bash
ls -l /dev/dri
python - <<'PY'
import torch
print("torch", torch.__version__)
print("xpu available", torch.xpu.is_available())
print("xpu count", torch.xpu.device_count())
if torch.xpu.is_available():
    print(torch.xpu.get_device_name(0))
PY
```

通过条件：

1. 容器内能看到 render 节点；
2. `torch.xpu.is_available()` 为 `True`；
3. XPU device count 大于 0，能读取 GPU 名称；
4. 小型矩阵运算和一张图片的 DINOv3 推理成功；
5. 无算子错误，输出与 CPU 基线的数值差异合理。

### 适用性判断

Intel XPU 适合当前阶段：

- 预训练模型推理；
- 150–500 张小样本的 embedding 提取；
- 全库缩略图特征提取的初步验证；
- 不涉及 CUDA 专用库的轻量分类器实验。

风险/限制：

- 个别 PyTorch 算子可能有兼容性或性能差异；
- 首次运行可能有编译/缓存开销；
- 不同 Intel GPU 型号和驱动版本的支持程度不同；
- 集成 GPU 的显存可能与系统内存共享；
- CUDA 专用 FlashAttention、bitsandbytes 或自定义 CUDA kernel 不应作为本项目第一版依赖。

---

## 4. DINOv3 模型选择

第一阶段建议按小到大比较，不直接使用最大模型：

| 模型 | 参数量约 | FP32 权重估算 | FP16/BF16 权重估算 | 用途 |
|---|---:|---:|---:|---|
| ViT-S/16 | 21M | 80–100 MB | 40–60 MB | 第一轮验证 |
| ConvNeXt-Tiny | 29M | 110–130 MB | 55–70 MB | 资源受限推理备选 |
| ViT-B/16 | 86M | 330–380 MB | 170–200 MB | 效果对比 |
| ViT-L/16 | 300M | 1.1–1.3 GB | 550–700 MB | 暂不建议首轮 |

建议顺序：

1. DINOv3 ViT-S/16 冻结 backbone，抽取全图 embedding；
2. 与 ConvNeXt-Tiny 或 ViT-B/16 对比；
3. 如果左右视角混淆，再尝试座椅区域裁剪/多视角特征；
4. 有足够标注后，再训练 Logistic Regression、Linear SVM 或小型 MLP；
5. 暂不微调整个 backbone。

官方参考实现可通过 PyTorch、Hugging Face Transformers（版本需支持 DINOv3）或 `timm` 使用。权重获取可能需要在 Meta 页面接受相应条款并获得下载链接，模型权重许可并非简单的 Apache-2.0；内部测试前应保存对应许可版本，若将来再分发权重/模型或服务，需重新审查具体许可义务。

---

## 5. 第一阶段实验设计：主驾/副驾 3/4 视角

### 5.1 不先训练，先做检索基线

1. 从已标注的 L9/ES9 图片中筛出主驾 3/4、副驾 3/4 的可靠样本。
2. 逐类检查数量和跨车款覆盖；每一侧最好至少有 10–20 张，并覆盖多个车款。
3. 冻结 DINOv3，统一预处理后提取 embedding。
4. 对每张参考图执行余弦相似度检索，返回 Top-10/Top-20。
5. 人工核对 Top-K 中是否同侧且同机位。

指标：

- Recall@10 / Recall@20；
- Top-K 同侧同机位比例；
- 主驾/副驾混淆率；
- 按车款隔离的跨车型测试结果；
- “待人工”/拒识比例。

数据划分必须按车款或拍摄段隔离，不能把同一连拍组随机分到训练和测试集。

### 5.2 裁剪策略

第一轮用全图 embedding。如果受车型、内饰颜色或背景影响明显，再增加：

- 主驾/副驾座椅区域裁剪；
- 方向盘/中控区域裁剪；
- 座椅侧面/控制按钮区域裁剪。

之后可拼接全图与裁剪 embedding，并用人工 Top-K 评估判断是否有提升。

### 5.3 轻量分类器

有足够跨车型标签后，冻结 DINOv3 embedding，使用 CPU 训练：

```text
embedding → L2 normalize → Logistic Regression / Linear SVM
类别：主驾3/4 / 副驾3/4 / 其它 / 待人工
```

将概率/相似度阈值作为候选置信分，不把分数解释成未经校准的真实概率。低置信度样本必须进入人工复核。

---

## 6. 资源估算

### 6.1 当前小样本验证（150–500 张）

| 资源 | 估算 |
|---|---:|
| 本地图片存储 | 约 20–150 MB |
| ViT-S 权重 | 约 50–100 MB |
| embedding 文件 | 约 1–3 MB（500 张、768维 FP16/FP32 量级） |
| Intel GPU 可用显存/共享显存 | 建议 2–4 GB |
| 系统内存 | 8–16 GB |
| 特征提取时间 | 数十秒到数分钟，依硬件/批大小而异 |
| 检索时间 | 数百张可直接精确检索，通常低于秒级 |

这部分不值得为训练调度麻烦的 NVIDIA GPU；Intel XPU 或 CPU 都可用于首轮。

### 6.2 全库特征索引（约 42,000 张）

| 项目 | 估算 |
|---|---:|
| 480×360 缩略图 | 约 1.3–4.2 GB，受 JPEG 压缩率影响 |
| 1024 档图像 | 约 4.2–10.5 GB |
| 全库 4K 原图 | 约 21–34 GB，不建议预先下载 |
| 42,000×768 FP16 embedding | 约 65 MB 原始向量 |
| embedding + 元数据 + 索引 | 约 0.1–0.5 GB |
| ViT-S/B 推理所需可用内存 | 建议至少 4–8 GB GPU/共享显存，主机内存 16–32 GB |
| 批量提取墙钟 | 几分钟到一小时以上，需具体硬件实测 |

所有全库时间均为估算，不是当前 Intel GPU 的实测结果。先用 500 张基准集测吞吐，再外推全库耗时。

### 6.3 容器与磁盘

- Intel GPU PyTorch 容器压缩镜像：约 2.5–3.5 GB 量级；解压后建议预留 5–10 GB。
- 模型权重：ViT-S/B 小于约 0.5 GB；建议缓存目录与镜像层分开挂载。
- 首轮整体预留：至少 20–30 GB 磁盘；完整图片库与缓存分开规划。
- 宿主机驱动和 `/dev/dri` 属于硬件运行前提，单靠容器内 pip 安装无法补齐宿主机驱动。

以上是预算估算；准确镜像体积取决于具体 tag，机器吞吐取决于 GPU 型号、驱动、功耗和 batch size。

---

## 7. Intel XPU 与 NVIDIA 取舍

### 推荐策略

- **开发/初期实验：Intel XPU 优先**。适合 embedding、Top-K 检索和小型分类器验证。
- **CPU 回退：保留**。设备不可用时可处理极小样本，但全库会较慢。
- **NVIDIA：作为后备**。只有 Intel XPU 的算子兼容、吞吐、显存或微调性能不能满足要求时，再迁移到 NVIDIA。

代码采用设备自动选择或命令行显式设置：

```python
if torch.xpu.is_available():
    device = "xpu"
elif torch.cuda.is_available():
    device = "cuda"
else:
    device = "cpu"
```

记录每次实验的设备、驱动、Torch 版本、模型 ID、精度、batch size、图像预处理和随机种子，避免不同硬件结果不可比较。

OpenVINO 可作为后期 Intel 推理部署优化方案，但不建议在第一阶段替代 PyTorch 训练/实验框架。

---

## 8. 容器分工

```text
OpenClaw agent 容器
  - Browserless 图片目录/元数据提取
  - 标注 HTML 与 CSV/JSON 管理
  - 训练任务编排、报告生成

独立 Intel XPU PyTorch 容器
  - 映射 /dev/dri/renderD128 和 render 组
  - DINOv3 embedding
  - CPU 线性分类器或 XPU 推理
  - 持久化模型缓存、向量索引和实验日志
```

当前 agent 容器看不到 `/dev/dri`，也没有 PyTorch，这只说明当前容器不能直接算 GPU；训练容器要由宿主机提供 GPU 设备映射。建议不要把 GPU runtime、PyTorch 大包和模型权重塞进当前 agent 镜像。

---

## 9. 执行步骤与停止门槛

### 第 0 步：宿主机核验

在计划启动 Intel GPU 训练容器的宿主机上核验：

```bash
lspci -nn | grep -Ei 'vga|display|3d'
ls -l /dev/dri
stat -c '%g' /dev/dri/renderD128
uname -r
```

如果宿主机没有 `/dev/dri/renderD128`，先处理 BIOS/驱动/内核，不启动模型容器。

### 第 1 步：XPU 容器冒烟

在匹配的 Intel PyTorch GPU 镜像中执行：

1. 检查 `torch.xpu.is_available()` 和 device name；
2. 做小 tensor 运算；
3. 跑 DINOv3 单图 FP32 推理；
4. 再分别测 FP16/BF16；
5. 记录峰值内存、延迟和错误。

如果 XPU 单图推理未通过，先停在这里，不安装整套训练依赖。

### 第 2 步：小样本基准

- 先用 150–500 张图片；
- 固定模型 ViT-S/16；
- 批量提取 embedding；
- 比较 CPU 与 XPU 输出相似度；
- 用手工标签计算主驾/副驾 3/4 的 Recall@10。

### 第 3 步：扩规模

只有小样本结果稳定，且 XPU 吞吐达标后，才扩展到 3,000–10,000 张或全库 42,000 张。

### 第 4 步：分类器

达到每类 30–50 张以上、覆盖多个车款并按车款隔离测试后，训练冻结特征上的 Logistic Regression/Linear SVM。要微调 backbone，需重新核算显存和训练时间。

---

## 10. 需要补充确认的信息

在选择精确镜像 tag 和估算真实墙钟前，需要宿主机提供：

- Intel GPU 完整型号（例如 Arc A770、Arc B580、Core Ultra 集显等）；
- 宿主机 Linux 发行版与版本；
- 内核版本、Intel GPU 驱动和 Compute Runtime 版本；
- 是否存在 `/dev/dri/renderD128`；
- 显存或可用共享内存；
- Docker/Podman 版本和设备映射能力；
- 计划首轮使用 ViT-S/16 还是 ConvNeXt-Tiny（默认 ViT-S/16）。

NVIDIA GPU 可以暂时不接入。若日后启用，应通过另一个同接口训练镜像运行同一实验脚本和固定数据集，以便比较。

---

## 11. 许可与模型来源

DINOv3 官方实现和权重使用 Meta DINO License，不等同于 Apache-2.0。官方仓库包含 ViT/ConvNeXt 多尺寸模型，模型权重下载可能需要接受相应条款。内部研究使用前保存许可版本和来源；若未来再分发权重、衍生权重或对外提供模型服务，应重新审查许可义务。

---

## 12. 参考资料

- PyTorch Intel GPU/XPU 入门：<https://docs.pytorch.org/docs/stable/notes/get_start_xpu.html>
- Intel PyTorch GPU Docker 镜像：<https://hub.docker.com/r/intel/pytorch>
- Intel Extension for PyTorch：<https://intel.github.io/intel-extension-for-pytorch/xpu/latest>（官方说明已将大部分优化上游化，后续重点以原生 PyTorch XPU 为先）
- DINOv3 官方实现：<https://github.com/facebookresearch/dinov3>
- DINOv3 Hugging Face Transformers 文档：<https://huggingface.co/docs/transformers/en/model_doc/dinov3>
- DINOv3 官方许可：<https://ai.meta.com/resources/models-and-libraries/dinov3-license>
- Intel PyTorch 优化概述：<https://www.intel.com/content/www/us/en/developer/tools/oneapi/optimization-for-pytorch.html>

---

## 修订说明

- 首版：汇总 DINOv3 + Intel XPU/NVIDIA 的容器化实验路线和资源预算。
- 所有时长、磁盘和内存容量标为估算；硬件性能需在目标宿主机小样本实测后更新。
