# 正式商品图与分镜的逐镜出图流程

适用于 UTA Video 1.36、UTA Style 3.72 的生成式产品场景。产品、人、宠物和空间参照采用同一镜的坐标、相机、原生画幅和裁切。每一镜保存文字镜头计划、同机位构图底稿、固定产品层、可见遮罩和最终复核。

## 生成前

1. 用 `product_library.py --lookup` 按 SKU 查锁定配置、批准尺寸、STEP、外观、部件和功能证据。归档已存在但缺批准索引的 SKU 会报告库内路径并暂停该款正式签收。需要沿用已审核场景流程时可显式加载[同款试点参考](PRODUCT_LOCK.md#批准的试点参考)，再为本镜重新检查几何。
2. 先写本镜动作和站位，再写放样参数。用毫米填写产品整机、人物体高和宠物肩高，安排人和宠物各自的地面站位，设画幅和机位意图。调用对应入口 `design`。布局工具按各主体实际尺寸和距离求取景，保留站位，不靠放大缩小产品凑画面。Blender 从同款装配绘制同一机位的产品、人宠占位和地面初稿，输出可查看的 `draft.png`、固定相机和可量测坐标。对着初稿调整镜头叙事或站位后，生成同一个画幅的底图和产品层。
3. `design` 写入新产品锁及正式投影。底稿里的 `points`、`spans` 和 `contacts` 进入该图位的 `composition.spatial`。在简报的 `details` 中继续登记需核对的特征，连同资产批准版本一起锁定。Video 的原脚本镜头记录返回的 `scene_actors`，例如 `["human","pet"]`。Style 同时读取正式任务卡。
4. Video 用 `gate_video.py static-pre --mode projected_codex` 检查设计底稿、实际输入和画幅。Style 用 `scripts/image25.py edit` 读取原任务和新产品锁，再将相机、留位、地面与可见人宠坐标带入场景底图的提示。用 Codex 图像模型制作场景底板，保留实际生成回执。按批准外观在固定装配材质上登记需保真的标志和状态。

```bash
# UTA Video；UTA Style 使用 python3 tools/check_set.py design 加相同的参数
python3 tools/gate_video.py design --lock plan.json --unit S01 --brief S01-brief.json \
  --scene same-sku.blend --out designs/S01
```

简报 `schema` 填 `uta-shot-design/v1`，提供 `dimensions_mm`（宽、深、高，按批准配置）、`frame`、`camera`（视角、俯仰、透视及画面边距）、`subjects`（角色、相对产品的地面站位、外包尺寸）和 `product_objects`（保存场景里的装配物体名）。有部件验收时，`parts` 把产品锁的部件键映射到对应三维物体。设计产物使用输入场景的装配几何，产品原尺寸不会由生成器重新决定。
- 坐姿人物在 `subjects` 显式使用 `pose: "seated"`，按当镜坐姿填写实际占位外包尺寸。低机位刻意裁去头顶时，低于 65° 的镜头可设 `top_visible: false`，取景保留可量的脚底和膝盖或爪底和肩部地标。
- `contact_shadow: true` 将设计地面登记为 Cycles 接触阴影面。产品层回执同时绑定逐镜阴影层，合成时先加阴影再落产品。暖色左侧窗光的场景可选 `lighting: "warm_window"`，正式审核仍需看实际底板的光向、反射和影缘。



| 记录 | 字段 |
| --- | --- |
| `points` | 地标键对应 `object`（Blender 空物体名）、`kind`（`product`、`ground`、`human`、`pet`）、`visible`。产品及地面各有至少三个可辨的非共线点。 |
| `spans` | 每组 `ends` 为两个同类可见地标键，`mm` 为其已设定或已核物理长度。产品、地面和每类入镜人物或宠物各有一组。 |
| `contacts` | 成对登记主体与地面的同一接触位置。产品及每类入镜人物或宠物至少有一对。 |
| `details` | 沿同 SKU 使用稳定特征键。每项指向 `part` 遮罩、锁定参考 `asset_id`、`visible`，并登记精确 `text` 或 `appearance`。需要看清的部件和功能证据一并定位。 |

## 合成与独立复核

1. `check_set.py product-plate` 从已锁定的本镜几何、机位和材质渲染透明原生产品层，输出 `plate.json`。再执行 `scene_geometry.py compose-projection --background <底板> --plate <plate.json>`，按本镜可见 CAD 遮罩合成 `placed.png` 并保存 `placement.json`。各层使用同一原生画幅，可另交 `--foreground` 表示同镜前景遮挡。Style 3.71 锁单继续支持其原 `--layer` 入口。
2. 复核者在最终合成图独立量测。每个实际可见产品或部件以完整原生画幅勾画二值 P5 PGM 遮罩。观察记录的 `points` 填可见点的原生像素坐标；`details` 填可见特征的 `crop`（左、上、右、下）和实际读到的 `text` 或观察到的 `appearance`。自然不可见的地标或特征填 `null`。刻度、丝印和外观需要实际读图；数值程序比较独立标注与原计划。
3. `scene_geometry.py review-projection --image <placed.png> --composite <placement.json> --observations <审查观察.json> --mask 名称=路径` 输出正式几何结果。Video 另提交原 `--preflight`；正式生成回执同时写计划指纹和静态预检引用。正式闸门对同一张成图重算轮廓相交比、尺寸、位置、部件比例、空间点和接触，检查底板确是原生成回执记录的文件。轮廓相交比至少 85%，整机投影宽高误差各不超过 6%。灯色等状态变化按产品证据独立验收。
4. 逐张过关后验整组。Video 的跨镜比较绑定两张已审核的分镜及独立对照证据，并核对同一部件再次进入视野时的样式。Style 对同组图位核对稳定特征、可读文字和状态外观。跨镜计划允许有产品库证据的状态切换，物理结构、按钮、刻度和文字沿用同款。后续若使用已过检静帧做动态片段，动态有单独验收。

```bash
python3 tools/check_set.py product-plate --task outputs/task.md --lock designs/S01/designed-lock.json \
  --unit S01 --out outputs/S01-plate
python3 tools/scene_geometry.py compose-projection --lock designs/S01/designed-lock.json --unit S01 \
  --background outputs/S01-clean.png --plate outputs/S01-plate/plate.json --out outputs/S01-final
```

## 失败后的自动重试

正式任务从原任务、产品锁和已保存底稿开始。可运行 `python3 tools/repair_loop.py --task <原任务> --lock <产品锁> --out <新目录> --adapter <本地执行器> --max-attempts 3`，也可从正式入口使用 `repair` 子命令。执行器接收本次失败原因、逐镜投影、输入顺序及预检，提供真实生图回执、合成、独立复核和成图。每轮保留已过检镜头，只重试失败图位。整组验收后才登记通过，达到尝试次数仍未通过的保留失败记录。

自动重试依赖能完成实际生图和独立复核的执行器。Codex 对话内置图像模型本身未提供给这个脚本直接调用的接口；在 Codex 对话中由当前会话完成这些操作和复测。执行器接收 `REQUEST.json` 的确切字段和回传格式见脚本。
