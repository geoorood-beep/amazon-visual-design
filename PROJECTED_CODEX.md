# UTA Style 正式商品图的逐图出图流程

本页只管 UTA Style；视频分镜见 [UTA Video 逐镜出图流程](https://github.com/geoorood-beep/utavideo/blob/main/PROJECTED_CODEX.md)。适用于 UTA Style 3.72 起的正式生成式商品场景。每张图保存同 SKU 的 360° 模型指纹、机位、构图底稿、可见遮罩、生成回执和成图复核。固定产品层和合成回执用于支持的旧任务。

## 生成前

从同款 360° 查看器导出相机参数后，给 `design` 加 `--orbit-camera <相机.json>` 即可复用方位角、仰角和水平视角。人物、宠物、取景距离和输出画幅由本镜三维布局确定。九机位图和设计文稿可提供材质、打光、丝印和灯态参照。

1. 用 `product_library.py --lookup` 查准确 SKU、配置、批准尺寸、部件和状态证据。`design` 读取私有产品库登记的 360° GLB，同款模型欠缺或指纹不同会退回。试点场景仍可作风格参考。
2. 先写本镜动作、站位、相机和画幅。用毫米记录整机与人物、宠物的参照尺度，安排他们的地面站位。Blender 从登记模型绘制当镜的产品、人物和宠物占位及地面，生成 `draft.png`。在底稿上检查视角、位置、遮挡和绝对尺寸。批准的产品细节、功能状态和所需可见性写入简报与产品锁。
3. 按锁定顺序把当镜底稿、同款细节和风格参考送入图像模型。Style 用 `scripts/image25.py edit` 读取原任务和新锁单，按本镜相机、画幅和地面接触生成一个包括产品、人宠和环境的完整画面。Video 的 `static-pre` 核对本镜实际输入。两边都保留真实生成回执和原尺寸 PNG。九张历史机位可以补充细节，任意角度由本镜的 360° 模型参考确定。

```bash
python3 tools/check_set.py design --lock plan.json --unit S1 --brief S1-brief.json --out designs/S1
python3 tools/check_set.py --task task.md --product-lock designs/S1/designed-lock.json --emit task_v1.md
```

简报 `schema` 填 `uta-shot-design/v1`，提供批准的整机 `dimensions_mm`（宽、深、高）、`frame`、`camera` 和 `subjects`。有部件验收时，用 `parts` 把部件键映射到登记模型里的三维物体，`details` 关联批准的配件图、刻度、丝印和功能状态。`design` 收集本镜模型和构图证据，图像模型读取同机位参考图。

Style 场景母版的 `canvas` 要与锁定画幅一致。无叠字分镜把 `headline`、`subtitle`、`hero_number` 和 `text_area` 写为 `none`，生成画面保留产品原厂字样。


| 记录 | 字段 |
| --- | --- |
| `points` | 地标键对应 `object`（Blender 空物体名）、`kind`（`product`、`ground`、`human`、`pet`）、`visible`。产品及地面各有至少三个可辨的非共线点。 |
| `spans` | 每组 `ends` 为两个同类可见地标键，`mm` 为其已设定或已核物理长度。产品、地面和每类入镜人物或宠物各有一组。 |
| `contacts` | 成对登记主体与地面的同一接触位置。产品及每类入镜人物或宠物至少有一对。 |
| `details` | 沿同 SKU 使用稳定特征键。每项指向 `part` 遮罩、锁定参考 `asset_id`、`visible`，并登记精确 `text` 或 `appearance`。需要看清的部件和功能证据一并定位。 |

## 原图签收与独立复核

1. 在原始成图上独立勾画二值 P5 PGM 遮罩。观察记录的 `points` 填实际像素坐标，`details` 填实际特征局部 `crop`（左、上、右、下）及读到的 `text` 或实见 `appearance`。自然不可见的地标或特征填 `null`。
2. 用 `scene_geometry.py review-projection --image <原图.png> --observations <审查观察.json> --mask 名称=路径` 记录正式几何结果。Video 另交原 `--preflight`。完整原图、生成回执及独立复核必须绑定同一图位、计划和文件指纹。整机投影宽高误差各不超过 6%，轮廓相交比至少 85%。同时核对产品位置、部件相对比例、人宠尺度、地面接触和批准状态。
3. Style 的 Image25 原始清单标记 `WHOLE_SCENE_REDRAW` 和 `PENDING_GEOMETRY_REVIEW`。手工生图的 `verified_ui` 回执也要记录实际有序参考和原始 PNG，附真实任务证据。两种回执的 `scene_geometry` 均填 `finish: whole_scene_redraw` 和原计划的 `plan_sha256`。交付使用通过验收的原生尺寸场景母版，签收沿用模型原始 PNG 字节。
4. 逐张过关后验整组。Video 的跨镜比较绑定两张已审核的分镜及独立对照证据，并核对同一部件再次进入视野时的样式。Style 对同组图位核对稳定特征、可读文字和状态外观。跨镜计划允许有产品库证据的状态切换，物理结构、按钮、刻度和文字沿用同款。后续若使用已过检静帧做动态片段，动态有单独验收。

## 失败后的自动重试

正式任务从原任务、产品锁和已保存底稿开始。用 `python3 tools/check_set.py repair --task <原任务> --lock <产品锁> --out <新目录> --adapter <本地执行器> --max-attempts 3`。执行器接收失败原因、逐镜投影、输入顺序和预检，返回该镜新的完整成图、实际生成回执及独立复核。每轮保留过检镜头，重绘失败图位。达到尝试次数仍未过检时，保留失败记录。

自动重试依赖能完成实际生图和独立复核的执行器。Codex 对话内置图像模型本身未提供给这个脚本直接调用的接口；在 Codex 对话中由当前会话完成这些操作和复测。执行器接收 `REQUEST.json` 的确切字段和回传格式见脚本。
