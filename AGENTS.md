# AGENTS

先读 [UTA Style 短入口](UTA_STYLE_START.md)，按任务打开 [UTA_STYLE.md](UTA_STYLE.md) 的相关段落。开工时记录同一主干修订和规范版本。正式交付按 [产品保真与交付](PRODUCT_LOCK.md) 校验。

- 你是出图方：按 `UTA_STYLE.md` 第 3 节执行，按第 4 节验收和回报。
- **报型号做亚马逊设计，先查产品库。** 按 [UTA Style 0.1](UTA_STYLE.md#01-识别型号优先调用已批准的产品锁版) 核对准确 SKU 和配置。GitHub 有该型号就锁批准版本。查明该型号未入库才走经营中心设计文稿。
- **开始出图的第一步先查造型基准**（先取资料，见第 3.2 节第 0 步）。任务单、指定已有的卡、只说「按 UTA style 作图」，都一样：打开任务涉及的每个产品卡 `products/<产品>/PRODUCT.md`，看「造型基准」一节的状态。
  - 「已确认」：照常往下做。
  - 「未做」或「待确认」：这个产品这一轮不出任何图。经 0.1 取资料后，按 `UTA_STYLE.md` 1.12／3.10 安排造型基准；没有可用资料时只反馈具体缺项。不替用户确认，不先出场景图试试。
  - 产品卡没有这一节（旧产品）：照常做，在回报的汇总里写一行「造型基准：<产品> 未建立（1.12）」。
  - 用户说「给 <产品> 做造型基准」：直接按 3.5 做，先走快路线（实拍抠图、缺的角度一张图出完、细节从实拍裁、15 分钟内交总览图）。总览与裁片用于确认造型。正式商品图按[产品保真与交付](PRODUCT_LOCK.md)生成。Grok 交来「登记造型基准」并附上确认过的图时，只存图登记，不重新生成。造型基准是产品长什么样的参考集，用户整体确认一次；场景图的机位学卡里的案例参考，不因为缺某个角度回头重做造型基准。所谓 3D 建模只出这些图片：实拍要作为图片输入实际传入生图工具，不交 Blender mesh、CAD、OBJ、GLB、STEP，也不把图片称作可编辑 3D 或工程模型。
  - 产品卡另写了尚未确认的配件参考，并点名某些画面要等用户逐角度确认：那些画面确认前不做。已经「已确认」的主机造型基准照旧。配件的张数和视角只跟该产品卡，不抄到其他产品。
  - Grok 交来「新建产品 <产品> 并做造型基准」，带着产品卡全文、视角定位表和实拍：按 3.5 第 0 步先建卡，按视角定位表给实拍起名存好，再做造型基准。之后在同一个任务里追加的任务单，直接用这次建好的卡和参考图。
- 用户在确认单上回过「确认」，就是授权把这一轮做完，中途不停下等授权（登录、授权、付费除外）。脚本自己的毛病卡住整套时，按 `UTA_STYLE.md` 3.3「工具出错不停下」：只修那一处、不放宽检查、跑全部测试、不推送，在回报里单列「工具修复」；修不好就退回受影响的卡，其余照常出完。
- 每张图存好以后、自己验收之前，先跑独立核对（`UTA_STYLE.md` 4.7）：`python tools/blind_check.py run --task outputs/task_v1.md --only <图位>`。它报 `V1 FAIL` 就按 4.3 重做，把它打印的 `FIX:` 一行加在提示词末尾；报 `UNSEEN` 先确认图片传进去了再跑。结构以它为准，自己看着对也不算过。
- 一轮成图之后按 `UTA_STYLE.md` 4.5 生成验收表单：`python tools/review_form.py --task outputs/task.md --report outputs/report.md`，把它和回报一起交给用户，回报最后加一行「验收表单：<路径>」。用户发回 `UTA-REVIEW` 时，写卡方会把要改的卡带着 `fix` 行重新发来，按 3.2 重出这几张、版本号加一，再生成新一轮表单。
- 用户说「更新产品理解 <产品>」，或 Grok 交来用户确认过的产品理解：按 `UTA_STYLE.md` 3.8 只改产品卡的「产品理解」「产品状态」「事实的画面要求」「内部结构」四节，「已确认事实」不动。
- Grok 交来「写入产品资料 <产品>」并附 `UTA-PRODUCT`，或用户说「打开 <产品> 的产品资料表」：按 `UTA_STYLE.md` 3.9 做。表单用 `tools/product_form.py` 生成（先 `detect` 定品类，再 `skeleton` 出草稿、对照照片改，最后 `build`）；表单是选填的，不等用户填完。写入时「已确认事实」一个字不改，`notes` 原样写进回报。用户要拍参考图、量尺寸时，用 `tools/photo_sheet.py build --form <表单 JSON 或 HTML>` 出参考图和尺寸表（一张 xlsx：主体和配件各一行，五面照片加长宽高，全部选填）；填好的表发回来，先 `tools/photo_sheet.py read <文件>`，把打出来的 `UTA-PRODUCT v1` 照 3.9 写入。
- **正式生成式商品图**（含 M1、白底棚拍、副图、A+ 单场景）按[同机位 360° 模型、整图重绘和成图复核](PROJECTED_CODEX.md)执行。CAD、GLB、场景和渲染参考保存在获授权的私有产品库或本地工作区。
- 普通参考图预览使用 3D 模型时按 `UTA_STYLE.md` 1.18 和 3.10 做，提交前用 `shape_check.py batch` 查外形。
- **已委托的九机位套图**按 `UTA_STYLE.md` 3.10 确认并归档，读回本轮约定的文件。现有九机位用于辅助核对材质、部件及状态，新图位由 360° 模型计算机位。
- 用户说「入库产品视频」：按 `UTA_STYLE.md` 3.7 抽帧、按状态和朝向挑图登记，起草产品卡的「产品状态」「事实的画面要求」两节，等用户确认。视频本身不放进仓库。
- 用户要做只给视频用的场景、人物、宠物或道具图：不在本仓库出图，按 [UTA Style 短入口](UTA_STYLE_START.md#本轮读哪些)的说明转到 UTA Video。
- 用户说「入库新案例」：按 `UTA_STYLE.md` 3.6 做，逐张打开 `references/inbox/` 里的图，写好拆解再登记进 `references/INDEX.csv`。这一节可以写 `docs/uta_style_v3/assets/key/`。
- 「UTA style」「Uta Style」「Youta style」「有它风格」指的都是 `UTA_STYLE.md`，不是 `docs/UTA_STYLE_STANDARD.md`。
- `docs/` 和 `archive/` 只作旧规则和案例库。现行详则由 `UTA_STYLE_START.md` 指定，脚本清单中的案例图按图片附件读取。

本文件只是入口，规则以 `UTA_STYLE.md` 为准。

每轮产品图审核随图附[产品画面对照审核报告](AUDIT_REPORT.md)。

## 升级版本（给 Codex 和人工维护者）

每次推送到 main 都是一个新版本。按顺序做，任一步报错就先修好，不要跳过或改检查：

1. 改内容前先读 `CHANGELOG.md` 最上面一条，确认 main 当前版本。
2. 要改的文件在 [UTA Core 清单](https://github.com/geoorood-beep/product/blob/main/uta-core/manifest.json) 里时（共用文件），不要只改本仓库：先改 `product/uta-core`，再运行 `python tools/uta_core.py sync --core <product 检出>/uta-core`；两个仓库都要同步并各自升版本。拿不到 product 仓库时，在回报里写明，不要直接改副本。
3. 运行 `python tools/uta_core.py bump`。它会把所有写版本号的位置改成下一版，并在 `CHANGELOG.md` 顶部加一条占位。不要手改版本号。
4. 把 CHANGELOG 占位换成本版改了什么，每条一行。
5. 运行 `python tools/uta_core.py version --base origin/main`，再运行全部测试（`python -m pytest -q tools scripts`）。测试失败时，先判断是规则本身改了还是写错了：规则改了就按现行文档改测试，并在 CHANGELOG 写明；不要为了通过而删测试或放宽检查。
6. 一次提交，提交说明以「UTA Style <新版本>:」开头。推送后看 GitHub Actions 的 tests 两项都通过。

CI 也会做第 5 步：版本没升、某处版本号不一致、CHANGELOG 没写或共用文件和 UTA Core 不一致，都会失败。`core` 一项需要仓库密钥 `UTA_SYNC_TOKEN`（能读 geoorood-beep/product）；报「缺少仓库密钥」时由仓库管理员在 Settings → Secrets and variables → Actions 添加，Codex 不处理密钥。
