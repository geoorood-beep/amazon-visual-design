# 两套流程共用的产品保真规范

UTA Style 3.72 和 UTA Video 1.36 共用产品基准。图片的画幅、光影、版式和尺寸照 UTA Style。视频的创意、分镜确认、运动、声音和跨镜审核照 UTA Video。正式成品经过各仓库对应的验收入口。

## 一款一份批准基准

新任务先查询准确 SKU 和配置。GitHub 有该型号时固定批准产品库的版本和原件。只有查询确认型号未入库时，才以经营中心设计文稿建立本轮依据。库内缺文件、状态、机位、配置冲突或权限不足时暂停受影响图位，修复或补核后先更新批准库。按批准尺寸确定实物大小，手机实拍校准比例、材质和结构细节，定型渲染校准机位和轮廓，运行实拍校准触发、水流、灯态等功能表现。把需要的参考实际传给工具，正式交付用新制作的商业画面。原件和运行清单保存在获准工作区。

本地 `lock.json` 顶层使用 `schema: "uta-product-lock/v1"`，填写 `workflow`（`style` 或 `video`）、`rules_version`、`sku`、`configuration`、`baseline_version`、`baseline_approved_by` 和 `producer`。两套流程的 `sku` 都使用同一个实际 SKU。Style 另写对应仓库卡片的 `product_key`，它须与任务单的商品键一致。生成、签收和交付用同一版本。资产或配置换版后，重审受影响的图位或镜头。

| 字段 | 内容 |
|---|---|
| `assets` | 以资产键索引，每项填 `id`、`version`、`role`、`path`、`sha256`。产品资产另填 `sku`、`configuration`、`baseline_version`。`geometry`、`product_layer`、`capture` 再填 `view`、`camera`、`state`，`state` 类型的实拍证据填 `state`。其余角色为 `detail`、`style`、`scene`。商用 `product_layer` 的 `commercial_origin` 见生成方式。 |
| `required_checks` | 从已批准基准登记检查项。每项含 `role` 和布尔值 `required_visible`。可用 `when` 限定 `view`、`camera`、`state`。例如 PW002-S 正面可辨识的水位窗按原图检查 MAX/MIN。状态核对按功能卡。 |
| `units` | 以图位或镜号索引。含 `route`、`view`、`camera`、`state`、按实际输入顺序排列的 `references`、`checks`。每项检查填 `required_visible` 和关联原件键 `assets`。合成或商用实拍用 `source` 指向同机位、同状态的素材。 |

文件引用统一写 `{"path":"相对清单所在目录的路径","sha256":"该文件的 SHA-256"}`，也可使用绝对路径。必须能打开原件。可用 `shasum -a 256 文件` 取得指纹。软件核对实际字节和记录的对应关系，独立审核员核对画面、素材来源与实际观察。

## 共用产品库接入

将 `UTA_PRODUCT_LIBRARY` 指向获准的私有产品库 Git 检出根目录。未配置时使用本机 `~/Documents/UTA-Product` 检出。新任务运行 `python3 tools/product_library.py --lookup --sku PW002-S`。需要核对准确配置或版本时加 `--configuration` 或 `--baseline-version`。输出 `github_product` 时记录包版本和指纹，按 `--asset` 读取对应原件。查询有该 SKU 的九机位或 CAD 归档会返回 `github_product_archive` 及库内路径，待批准后用于正式出图。输出 `design_manuscript` 表示当前远端主分支没有该 SKU 的正式包及归档。查询报错时先解决错误。已锁任务沿原提交与指纹检查。

Style 原始任务单用 v2。写准确 `sku:`，如已指定配置和批准版本可同时填 `configuration:` 和 `baseline_version:`。库内图位的 `refs.product` 写 `product-library:<SKU>/<资产 ID>`，例如 `product-library:PW002-S/V02`。编译与执行绑定清单指纹。正式 `lock.json` 使用查询输出的 `library`、`configuration`、`baseline_version`，登记实际原件的 ID、版本、路径和 SHA-256。新制作的商用产品层或单独批准的商用实拍沿用 `source_assets` 关联基准。

V03/V04 的任务机位写 `slight_down`。V06 写 `front`、`top_down` 并按原件读面板朝向。V08 和 V09 的产品朝向写 `side_three_quarter`，V08 的机位写 `low_angle`。侧 45° 平视的 V07 已停用，须等到同机位确认原件才可调用。外形用 `assembled` 且图位展示了另一运行状态时，在图位填写 `structure_state: "assembled"` 并在有序参考中加入对应 `state` 的实拍依据。缺资料或状态证据时退回该图位。

### 批准的试点参考

需要参考已批准的场景流程时，显式选择私有产品库发布编号和准确 SKU。读取器从已核远端提交解析发布清单，并核对 SKU 配置、批准版本、索引指纹、批准尺寸、图片尺寸和文件指纹。

```bash
python3 tools/check_set.py visual-release "$RELEASE_ID" --sku "$SKU"
python3 tools/product_library.py --visual-release "$RELEASE_ID" --sku "$SKU"
```

按镜头的 `image` 和 `projection` 使用同款商业场景参考与对应投影。引用时保留发布编号、目录提交、SKU、配置和文件指纹。试点文件仅用于场景参考。正式任务继续锁定产品原件，并校验本次构图、实际生成回执和独立成品审核。图片、投影、发布清单和审批记录随私有产品库保存。

## 逐图逐镜构图预检

每次重画带产品的图位或静帧，先填锁单中的 `units.<编号>.composition`。从锁定的同款配置复用尺寸和部件参考。每张重算空间、机位、遮挡和展示裁切。

| 字段 | 开画前登记 |
| --- | --- |
| `dimensions_mm`、`dimensions_ref` | 整机左右、前后、高的毫米数，尺寸依据用本镜已附的几何或细节资产键。库里有整机规格时与批准值逐项核对。 |
| `support`、`anchors` | 承托面或受力接触，以及人、宠物或道具的站位和体量。每个基准记录 `name`、`position_mm`、`dimensions_mm`、`source`。场景至少登记一个。普通棚拍无场景基准可填空数组。 |
| `camera`、`frame`、`crop` | 摄影机类型 `projection`（`perspective` 或 `orthographic`）、同一场景世界坐标 `world_position_mm`、单位朝向向量 `world_forward`、水平视角 `horizontal_fov_degrees` 或正交横幅毫米数 `horizontal_span_mm`，以及 `lens_shift`。`frame` 填原生宽高，`crop` 填原生像素的左上右下。 |
| `parts` | 每个关键部件登记产品轴向包络 `dimensions_mm`、实际附件 `reference_ids` 和 `visibility`。需看到或看清分别用 `visible`、`readable`，配 `min_size_px`，按实际显示和细节要求定宽、高。正常遮挡用 `occluded`，写 `reason`。确无独立关键部件时登记 `no_parts_reason`。 |

先算出图中人宠与产品所在的深度、整机占幅、零件相对大小和遮挡。参照与产品在不同深度时按各自投影计算。改变机位、构图、站位或裁切时更新本镜记录。控制渲染的 `render-evidence.json` 给出实际机位与部件包络。首张和正式画面核对原生裁切、光影、接触、相对位置及轮廓。部件要求可读时，在实际成图核对按键、丝印和状态，遮罩像素用于生成前筛机位。失败镜按当前已核对构图整镜重做。

## 新场景的尺度预检

产品与手、人物、宠物或已知尺寸参照物同框的新场景，以及俯视、低机位广角、近距离接触、关键遮挡或紧裁切的图位，在生图前核对同场构图。沿用同一 SKU、配置和批准尺寸，把主体、参照物和支撑面放进同一相机的场景，再量投影宽高、接触位置和预计遮挡。尺寸缺项沿现有图位退回流程补核。[三维同场构图验证](https://github.com/geoorood-beep/utavideo/blob/main/PRODUCT_LOCK.md#三维同场构图验证)

`reference` 路线的整场成品在有手、人物、宠物、俯视、低机位、近裁切或高风险广角时须走 `controlled_render`。用已知尺寸物体、关键遮挡或其他需要核准的尺度作为验收依据时，在图位写 `scene_geometry_required: true`。检查依据是原始任务单、图位和有序附件，版式模块的小格按图位各自处理。

1. 用 `python3 tools/scene_geometry.py plan --help` 查参数，从实际 `.blend` 场景生成计划。把返回的 `scene_geometry.plan` 写回原锁单，运行下方的正式 `check_set.py` 核对图位、产品基准和构图计划。
2. 用 `python3 tools/scene_geometry.py render --task outputs/task.md --lock lock.json --unit S1 --out outputs/controlled --verified-by 核对人` 按原任务单和同一锁单渲染。将返回的 `scene_geometry.result` 和 `submission` 写回同一图位。签收会核对 `verified_runner` 回执、候选原图、相机和遮罩，并根据实际遮罩复算尺寸与指定部件。普通 Image25 参考生图用于此类图位的创意预览。
3. 用实际商用图签收光影、接触、可读部件和产品状态。A+ 按两端模块实际尺寸分别复核裁切与成品。同场占位预画用于校准构图，正式交付仍看实际成品。

## 生成方式

- `reference` 用于整张新画面。普通生成按批准尺寸、机位图和配件原件出图。需要尺度闸门的图位按上方步骤生成受控渲染及量测证据。审核员对照同一基准检查最终图整机与部件比例、安装位置、标识、功能和场景尺度。需看清的部件用实际成品原像素举证。
- `product_composite` 用于明确约定合成的图位。使用另行制作并审核的同机位商用产品层，资产填 `commercial_origin`。`method` 为 `render` 或 `generation`，`evidence` 引用独立的实际制作记录。复用已有商用产品层时沿用同版制作记录，并审核成品光影和遮挡。图片可用下方合成流程。视频另逐段核对跟踪、反光和运行状态。
- `real_capture` 仅用于用户明确批准本次商用的独立实拍。该图位填 `commercial_capture_approval`，内含 `source_sha256`、`approved_by` 和引用实际授权的 `evidence`。触水、触发和状态切换难以自然呈现时，可先安排商用补拍再申请授权。
- 视频 `no_product` 用于产品确实没有出镜的镜头。A+ `derived` 用于组合屏，以 `sources` 按顺序列出小格图位，并把最终摆版与各小格的批准文件一起签收。

## 生成回执和成品签收

每个 `submission` 写生成或导入回执。含 `backend`、`id`、实际上传的有序 `inputs` 文件引用、`output` 文件引用。生图脚本会记录 `image25` 回执。获准的商用实拍用 `direct_asset`，输出必须是本图位单独授权的文件。即梦等手动操作用 `verified_ui`，受控执行器可用 `verified_runner`，两者要填 `verified_by` 并附 `evidence` 文件，能对上真实上传顺序、任务及下载文件。网页工具的操作经人工核对后导入本地闸门。

每份正式签收写 `artifact`、`reviewer`、`verdict: "pass"` 和 `checks`。审核员与制作者独立。每个检查项写 `result: "pass"` 和 `evidence` 文件。允许自然不可见的项可以写 `not_visible`，另填 `reason`，并附实际画面。必验细节用原像素局部核对。无证据或旧版本签收会阻塞。

候选和最终成品的文件指纹都核对已知参考原件，包括组合屏。改名后的原件仍会拦下。裁切、抠图、转码、换底和仅调色会改变指纹，独立审核员还要检查实际制作记录和成品画面，发现直接沿用参考像素的成品或产品层就退回重做。同时按批准基准核查比例、材质、刻度与丝印、零件位置和可见功能状态。

对于已编辑的实拍或产品合成，签收另附 `production`。它包含 `method`、实际 `source`、实际 `artifact` 及记录处理过程的 `evidence`。Style 合成使用工具生成的合成回执作为该证据，排版衍生图还用 `master` 关联已验证的合成母版。滤镜或排版修改后，审核最终文件。

### UTA Style 正式入口

任务头写 `product_lock: formal` 和 `rules_version: 3.72`。检查、生成和验收都用同一份原始任务和清单。已锁任务可继续按其受支持版本完成。

```bash
python3 tools/check_set.py --task outputs/task.md --product-lock lock.json --emit outputs/task_v1.md
python3 scripts/image25.py edit --task outputs/task.md --product-lock lock.json --unit S1 --prompt-file prompt.txt --image references/front.png --output-dir outputs/attempt
python3 tools/review_form.py --task outputs/task.md --product-lock lock.json --report outputs/report.md --delivery-dir outputs/delivery
```

示例只有一个图片输入。实际按清单顺序逐个传入 `--image`。用生成清单中的 `product_lock_submission` 写对应图位的 `submission`，并在 `submission_record` 登记原始 `manifest.json` 的文件引用。正式签收前逐个核对待交付图。

明确约定合成的图位在签收前运行 `python3 tools/product_lock.py compose-still lock.json S1 --output outputs/master.png --evidence outputs/composite.json`。产品层与背景同画布，产品层用有透明区的 RGBA PNG。狗嘴等遮挡可用同画布 `--foreground` 层，遮挡由独立审核确认。工具复算合成并核母版像素，各最终尺寸逐件签收。

每个图位填 `exports` 数组，列出所有最终图的签收。普通图位的签收用 `candidate` 关联调用回执的输出。组合屏签收用 `parents` 关联已签收的小格。电脑端和手机端分别签收。1K 总览用于看风格和构图，产品小细节以原尺寸局部和实际成品为准。

### UTA Video 正式入口

沿用图片分镜整组确认、样片和正式 4K 的现有顺序。把相关项目文件及同一批准基准留在本地可读的位置。

```bash
python3 tools/gate_video.py pre manifest.json --product-lock lock.json
python3 tools/gate_video.py post manifest.json --product-lock lock.json --deliver released.mp4
```

每镜的锁单提供 `submission` 和 `board` 签收。原视频清单的 `detail_lock` 写同一配置和基准版本。分镜签收填写同一审核员及 `board_sha256`。成片回执填 `video_submission`。生成视频的回执输入序列末尾必须是批准的分镜原图。使用单独授权的商用实拍时，核对实拍文件与批准分镜，回执记录实际素材。每镜填 `clip` 签收与 `trim` 的毫秒区间（`start_ms`、`end_ms`）。原清单的 `clip_version` 和 `cut_version` 使用受审剪段和交付正片的 SHA-256。每个可见受检部件按已批准状态写实见结果。动态取样附实际画面的文件引用和实际时码，并复核剪辑切口。最终 `cut` 记录正片文件引用、独立审核员、结论、证据和按序排列的 `units`，每项含 `id`、`clip_sha256` 及两个区间时间。获准的字节才复制到交付路径。

本地入口的范围以实际调用记录为准。经营中心的自动回写、各网页的强制接入和真实商品的端到端验收单独确认。

## Codex 商业分镜与图片

人宠同框等高风险静帧走 [Codex 逐图逐镜出图与几何回检](PROJECTED_CODEX.md)。布置、遮挡和产品几何从当镜锁定的三维投影取得，生成后的审核绑定最终图。

当前生成式正式产品场景按[逐图逐镜正式流程](PROJECTED_CODEX.md)执行。固定产品层回执绑定本镜的装配、相机、画幅及 CAD 可见性。每次验收重读回执并复算最终合成，原始生图回执继续校验场景底板。
