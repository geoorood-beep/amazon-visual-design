# 开工与交付两道硬关

按[用户选择题](CHOICE_UI.md)发「按 UTA（GitHub 主线规则）」和「自由做」，末尾保留自定义输入。明确选择可沿用，自由做不调用正式放行。新 UTA 任务取当前主线及准确 SKU、配置、批准基准；历史继续使用原锁定提交，不能给新任务冒用旧版本。

## 关口一：实际用户确认

按 `tools/workflow_gate.py` 的结构生成 `workflow_intake`。记录 `mode: uta`、`task_id`、实际 `rules_commit`、`owner_id` 和 `choices`。每个确认包括 `author_id`、`room_id`、实际发出的 `proposal_id`、用户的 `reply_id`、`reply_to_id`、时区明确的 ISO `at`、`decision: confirmed`、`subject_sha256`。调用方必须从对话真实回读用户、选中项和所确认版本；这不是平台签名接口，不得自造回执或把无指向的「继续」记为同意。已明确确认而非回复卡时，编排层仍核对它确切对应的提案后才写入关联。一条笼统回复不得复制为多阶段回执。唯一无需先发提案的是用户当轮主动明确选「按 UTA」：mode_confirmation 写 source: explicit_instruction，reply_id 指向实际原话，不填 proposal_id / reply_to_id。

按 `digest_payload` 对实际对象做规范 JSON SHA-256。先 `mode_confirmation`（task_id、mode、workflow），再 `choices_confirmation`（mode 对象及 choices），再 `content_confirmation`（同前加 approved_content）。确认对象改变就重新取得对应确认；未改项目不重复问。卖点为空必须明确选只展示外观（`appearance_only: true`）。

## 关口二：实际文件验收

独立审核人先看实际导出的文件和实际展示区，再写 `actual_review`：`reviewer`、`artifact_sha256`、各 `checks` 的 `result: pass`、`location`（图位／版位或时码）、`observation`（实见）、`evidence: {path, sha256}`（真实可解码截图/对照图，不是文字占位）。失败或无法验证不得放行。机器验证记录、解码、版本、尺寸和可量化证据；独立人审光影质感、空间立体感、比例、遮挡接触、真实动作及美观。不得用「通过」替代观察，不得把可解码等同于好看。

### 图片（3.75 起）

在产品锁保存 workflow_intake 和 workflow_task（实际批准的完整 UTA-TASK v2 文本的 {path, sha256}）。任务头写 product_lock: formal 和 rules_version: 3.79，每张卡显式写同一 SKU；用经核验的 v2 任务发卡，不用旧 v1 编译预览替代。choices 含 style、selling_points、scope、story、mood、per_image、hero_shots。确认单要让用户看见所选范围、卖点、逐图和主推镜头；确认对象采用任务头及按顺序的 card path/fields/references（style_subject）。卡片改了就重新确认，不能拿旧回执。
正式逐图检查用 check_set.py 和 check_card.py，成图继续走产品锁、构图数值、独立核对。review_form.py --delivery-dir 在复制成品前逐一解码，且要求 export.actual_review 对应同一成品、同一独立签收人，记录 product_geometry、scale_contact、style_light_depth、detail、placement_crop 五项。双端分别对各自真实成品记录。预览不是正式交付。

图片验收和正式打包同时核对[产品画面对照审核报告](AUDIT_REPORT.md)与实际导出版本。
