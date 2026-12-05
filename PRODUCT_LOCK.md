# 两套流程共用的产品保真规范

UTA Style 3.63 和 UTA Video 1.25 共用产品基准和文件校验。图片的画幅、光影、版式和尺寸照 UTA Style。视频的创意、分镜确认、运动、声音和跨镜审核照 UTA Video。日常预览仍可参考生成。正式成品经过本页对应入口。

## 一款一份批准基准

新任务先查询准确 SKU 和配置。GitHub 有该型号时固定批准产品库的版本和原件。只有查询确认型号未入库时，才以经营中心设计文稿建立本轮依据。库内缺文件、状态、机位、配置冲突或权限不足时暂停受影响图位，修复或补核后先更新批准库。产品层以同机位实拍或经审核的渲染制作，保留实际部件与丝印。照片用于核外观，运行实拍用于核水流、触发和灯态。原件和运行清单保存在获准工作区。

本地 `lock.json` 顶层使用 `schema: "uta-product-lock/v1"`，填写 `workflow`（`style` 或 `video`）、`rules_version`、`sku`、`configuration`、`baseline_version`、`baseline_approved_by` 和 `producer`。两套流程的 `sku` 都使用同一个实际 SKU。Style 另写对应仓库卡片的 `product_key`，它须与任务单的商品键一致。生成、签收和交付用同一版本。资产或配置换版后，重审受影响的图位或镜头。

| 字段 | 内容 |
|---|---|
| `assets` | 以资产键索引，每项填 `id`、`version`、`role`、`path`、`sha256`。产品资产另填 `sku`、`configuration`、`baseline_version`。`geometry`、`product_layer`、`capture` 再填 `view`、`camera`、`state`，`state` 类型的实拍证据填 `state`。其余角色为 `detail`、`style`、`scene`。 |
| `required_checks` | 从已批准基准登记检查项。每项含 `role` 和布尔值 `required_visible`。可用 `when` 限定 `view`、`camera`、`state`。例如 PW002-S 正面可辨识的水位窗按原图检查 MAX/MIN。状态核对按功能卡。 |
| `units` | 以图位或镜号索引。含 `route`、`view`、`camera`、`state`、按实际输入顺序排列的 `references`、`checks`。每项检查填 `required_visible` 和关联原件键 `assets`。合成或实拍用 `source` 指向同机位、同状态的产品层或实拍。 |

文件引用统一写 `{"path":"相对清单所在目录的路径","sha256":"该文件的 SHA-256"}`，也可使用绝对路径。必须能打开原件。可用 `shasum -a 256 文件` 取得指纹。软件核对实际字节和记录的对应关系，独立审核员核对画面、素材来源与实际观察。

## 共用产品库接入

将 `UTA_PRODUCT_LIBRARY` 指向获准的私有产品库 Git 检出根目录。未配置时使用本机 `~/Documents/UTA-Product` 检出。新任务运行 `python3 tools/product_library.py --lookup --sku PW002-S`。需要核对准确配置或版本时加 `--configuration` 或 `--baseline-version`。输出 `github_product` 时记录包版本和指纹，按 `--asset` 读取对应原件。输出 `design_manuscript` 表示当前远端主分支无该 SKU。查询报错时先解决错误。已锁任务沿原提交与指纹检查。

Style 原始任务单用 v2。写准确 `sku:`，如已指定配置和批准版本可同时填 `configuration:` 和 `baseline_version:`。库内图位的 `refs.product` 写 `product-library:<SKU>/<资产 ID>`，例如 `product-library:PW002-S/V02`。编译与执行绑定清单指纹。正式 `lock.json` 使用查询输出的 `library`、`configuration`、`baseline_version`，登记实际原件的 ID、版本、路径和 SHA-256。合格产品层或补拍原件沿用 `source_assets` 关联批准原件。

V03/V04 的任务机位写 `slight_down`。V06 写 `front`、`top_down` 并按原件读面板朝向。V08 和 V09 的产品朝向写 `side_three_quarter`，V08 的机位写 `low_angle`。侧 45° 平视的 V07 已停用，须等到同机位确认原件才可调用。外形用 `assembled` 且图位展示了另一运行状态时，在图位填写 `structure_state: "assembled"` 并在有序参考中加入对应 `state` 的实拍依据。缺资料或状态证据时退回该图位。

## 生成方式

- `reference` 适合有产品的氛围画面，仍核对同机位外形。要求明确看见某项关键细节的图位使用产品层或实拍。
- `product_composite` 使用批准的同机位产品层。图片可用下方无变形合成。视频的局部合成需逐段核对跟踪、遮挡、反光和状态。
- `real_capture` 使用同 SKU 实拍。触水、触发和状态切换难以自然合成时，使用实际镜头。
- 视频 `no_product` 用于产品确实没有出镜的镜头。A+ `derived` 用于组合屏，以 `sources` 按顺序列出小格图位，并把最终摆版与各小格的批准文件一起签收。

## 生成回执和成品签收

每个 `submission` 写生成或导入回执。含 `backend`、`id`、实际上传的有序 `inputs` 文件引用、`output` 文件引用。生图脚本会记录 `image25` 回执。直接实拍用 `direct_asset`，输出必须是登记的原件。即梦等手动操作用 `verified_ui`，受控执行器可用 `verified_runner`，两者要填 `verified_by` 并附 `evidence` 文件，能对上真实上传顺序、任务及下载文件。网页工具的操作经人工核对后导入本地闸门。

每份正式签收写 `artifact`、`reviewer`、`verdict: "pass"` 和 `checks`。审核员与制作者独立。每个检查项写 `result: "pass"` 和 `evidence` 文件。允许自然不可见的项可以写 `not_visible`，另填 `reason`，并附实际画面。必验细节用原像素局部核对。无证据或旧版本签收会阻塞。

对于已编辑的实拍或产品合成，签收另附 `production`。它包含 `method`、实际 `source`、实际 `artifact` 及记录处理过程的 `evidence`。Style 合成使用工具生成的合成回执作为该证据，排版衍生图还用 `master` 关联已验证的合成母版。滤镜或排版修改后，审核最终文件。

### UTA Style 正式入口

任务头写 `product_lock: formal` 和 `rules_version: 3.63`。检查和验收都用同一份原始任务和清单。

```bash
python3 tools/check_set.py --task outputs/task.md --product-lock lock.json --emit outputs/task_v1.md
python3 scripts/image25.py edit --product-lock lock.json --unit S1 --prompt-file prompt.txt --image references/front.png --output-dir outputs/attempt
python3 tools/product_lock.py compose-still lock.json S1 --output outputs/master.png --evidence outputs/composite.json
python3 tools/review_form.py --task outputs/task.md --product-lock lock.json --report outputs/report.md --delivery-dir outputs/delivery
```

示例只有一个输入时按示例传图。实际按清单顺序逐个传入 `--image`。合成前将生成清单中的 `product_lock_submission` 写入对应图位的 `submission`，并在 `submission_record` 登记原始 `manifest.json` 的文件引用。产品层与背景同画布，产品层用有透明区的 RGBA PNG。狗嘴等遮挡可用同画布 `--foreground` 层，遮挡合理性由独立审核确认。工具复算合成并核母版像素。合成过的每个最终尺寸仍逐件签收。

每个图位填 `exports` 数组，列出所有最终图的签收。普通图位的签收用 `candidate` 关联调用回执的输出。组合屏签收用 `parents` 关联已签收的小格。电脑端和手机端分别签收。1K 总览用于看风格和构图，产品小细节以原尺寸局部和实际成品为准。

### UTA Video 正式入口

沿用图片分镜整组确认、样片和正式 4K 的现有顺序。把相关项目文件及同一批准基准留在本地可读的位置。

```bash
python3 tools/gate_video.py pre manifest.json --product-lock lock.json
python3 tools/gate_video.py post manifest.json --product-lock lock.json --deliver released.mp4
```

每镜的锁单提供 `submission` 和 `board` 签收。原视频清单的 `detail_lock` 写同一配置和基准版本。分镜签收填写同一审核员及 `board_sha256`。成片回执填 `video_submission`。生成视频的回执输入序列末尾必须是批准的分镜原图。直接用登记的实拍原片时，核对实拍文件与批准分镜，回执记录实际素材。每镜填 `clip` 签收与 `trim` 的毫秒区间（`start_ms`、`end_ms`）。原清单的 `clip_version` 和 `cut_version` 使用受审剪段和交付正片的 SHA-256。每个可见受检部件按已批准状态写实见结果。动态取样附实际画面的文件引用和实际时码，并复核剪辑切口。最终 `cut` 记录正片文件引用、独立审核员、结论、证据和按序排列的 `units`，每项含 `id`、`clip_sha256` 及两个区间时间。获准的字节才复制到交付路径。

本地入口的范围以实际调用记录为准。经营中心的自动回写、各网页的强制接入和真实商品的端到端验收单独确认。
