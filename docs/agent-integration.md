# 外部体验预处理接口

Think Aloud 负责保存原始资料并提供回看。外部 agent 可以把资料整理成可追溯的体验事件、探索想法和可选问题；记录器不附带 agent，也不运行后台 AI 任务。

没有 agent 时，完成的场次照常显示“可回看”。领取、预处理失败、过期或损坏均不会改变录制/转写状态。只有当前素材版本的有效结果才显示“体验事件”页签；事件及证据可定位原始录像。问题无需回答即可完成预处理。

## 手动发起一次整理

默认由用户控制发起时机：结束一段录制，并等转写和文件整理完成后，把该场次文件夹路径交给外部会话。单次任务完成即结束，不需要定时检查资料库。录制中的场次或仅视频先就绪的场次不应进入预处理。

先装好单场整理 skill `think-aloud-judgments`（见下方“Skill 安装与更新”），再用下面的提示词；它就是主窗口“上一场”和场次库场次详情里「复制整理指令」复制出来的内容，其中“软件目录”一行告诉 agent 在哪里运行 `agent_cli.py`。软件更新不会同步已装的 skill 副本。回看顶部复制按钮的下拉菜单提供「复制场次文件夹路径」。这里的路径应指向包含 `session.json`、录像和逐字稿的具体场次文件夹，而不是整个资料库；接口会检查真实整理状态和当前素材版本。

```text
请用 Think Aloud 的单场整理方法（think-aloud-judgments），整理这一场记录，并按单场整理交接文件验收。
场次文件夹：【粘贴当前场次文件夹路径】
资料库：【资料库路径】
软件目录（agent_cli.py 和 runtime 在这里）：【安装目录下的 app 文件夹】
只整理这一场；不改议题表、对应表、界面目录、标签和反馈文件。完成后告诉我实例数、提议的新界面和拿不准的地方。
```

跨场次的议题归类和报告用 `skills/think-aloud-insight`，由用户确认分析简报后另行发起。旧的 `think-aloud-preprocess`（体验事件、想法和可选问题）已由这两份 skill 取代；它的场次命名接口说明仍在源码 `skills/think-aloud-preprocess/references/activity-naming.md`。下面是旧预处理提示词，只用于对照旧结果：

```text
使用 $think-aloud-preprocess，对这个 Think Aloud 场次做一次预处理：

场次文件夹：【粘贴当前场次文件夹路径】

这是手动发起的单次任务，取代此前的持续监听安排。只处理指定场次，不创建定时任务，不持续扫描或等待。

先确认录制、转写和文件整理已经完成。若尚未完成，说明情况并结束；若素材已整理完成，只缺就绪信号，可通过本地接口为这个场次补发。

按照 skill 读取原话，结合相关画面、操作和必要的原声，整理可追溯的体验事件、值得探索的想法，以及少量可选问题。区分明确表达、实际观察和推测，如实说明资料缺口与检查范围；不要只挑问题，也保留顺畅体验和反例。无需等我回答问题才完成。

通过 skill 的接口校验并提交结果，确认记录器能读取处理状态。保留原始素材和逐字稿；相同版本已有完整结果时复用，不重复处理。像给聊天会话起名一样概括本场具体做了什么，提交后通过 name-activities 为未命名场次生成简短标题（例如“清河探索与初次止戈”）；完整任务/区域、玩法专名与目标另存 activities 详情，不套固定粗分类词表。手动标题完整保留，自动整理只更新下方内容详情；无手动标题时采用简短的会话式内容标题。项目名和预处理事件数显示在副标题行，活动内容另行换行呈现。接口见 [场次命名](../skills/think-aloud-preprocess/references/activity-naming.md)。

完成后简要告诉我整理出了什么、有哪些资料限制，以及值得我补充的信息。
```

## 导出到团队表格（think-aloud-export）

按组内公共表的格式导出时，在整理好的场次的场次库详情点「复制导出指令」，粘上公共表的链接（可注明 sheet 名），发给 CodeMaker、Claude 或 Codex。agent 用 `think-aloud-export`：

- 读公共表的格式：表头、每列已用过的取值、截图列（skill 自带 `scripts\read_table.py`，只读）；
- 用 `agent_cli.py export-rows VAULT --session ID`（可重复，或 `--all`）取这场的判断，只留与表主题相关的问题和 bug，合并重复；
- 按表里已有的用词填每一列，截所指时刻的画面；拿不准的格子填推荐值，这些行排在新表最前面，原因写在「核对（不复制）」列；
- 用 `scripts\write_sheet.py` 在你自己的云空间新建一张同格式的表（截图列放不下的图追加到备注）。

公共表只读；确认没问题后，由你自己复制到公共表。反馈人第一次使用时问一次，记在 skill 目录的 `profile.json`。需要 `popo-cli`（CodeMaker 和 popo-doc skill 自带）。

**跑测直出（一条指令从整理做到导出）**：场次录完、转写完成之前就可以在主窗口“上一场”或场次库详情点「复制直出指令」，指令立即复制，不需要公共表链接：agent 按内置的固定格式新建草稿表。agent 先用只读的 `agent_cli.py transcription-status SESSION` 等转写（`recording`/`pending` 继续等，`ready` 往下做，`failed`/`not_started`/`no_narration` 不会自己完成，直接汇报），再按 `think-aloud-judgments` 整理提交、按 `think-aloud-export` 导出到草稿表，全程不问人，最后一次性汇报。上面两条单独的指令照旧可用。

**从表格的一行回到录像**：`export-rows` 每行带 `locate`，即定位码 `TA:<场次编号>@<秒>`（秒取所指时刻 `refers_start`，没有就取 `frame_at`，保留到 0.1 秒）。在场次库窗口按 Ctrl+G（只在这个窗口里有效）或点标题栏的「定位」，粘贴定位码回车就打开那一场的回看并跳到那一刻；剪贴板里正好是定位码时会预先填好。勾选「跟随剪贴板」后，软件每半秒看一次剪贴板，复制到新的定位码就直接跳过去（同一个码不重复跳），按钮显示「定位 · 跟随剪贴板」；默认关，关掉场次库窗口也随之关闭。只认这个格式：剪贴板里的其他内容不保存、不传给页面、不上传。

**版本验收场次**：在场次库详情打开「版本验收」（可填验收对象，如玩法名）。这样的场次照常单场整理和导出，但不进洞察、议题对应、标签和 Bug 汇总；`scan` 和 `evidence` 会带上 `acceptance`、`acceptance_target`。已经挂过议题的场次后来再标验收，那些对应在 `issues-list` 里记为 `links_excluded`，取消验收后恢复。

## Skill 安装与更新

**在软件里安装（0.10.0 起）**：设置 → 通用 → 记录方法（首次设置的第一步也有）→「安装分析 skill」。三份 skill（单场整理 `think-aloud-judgments`、跨场次分析 `think-aloud-insight`、导出到团队表格 `think-aloud-export`）随软件包放在 `app\docs\skills\`，点一下就复制到已经存在的 `%USERPROFILE%\.codemaker\skills`（CodeMaker）、`%USERPROFILE%\.claude\skills` 和 `%USERPROFILE%\.codex\skills`（没装的 agent 不碰）。已有同名副本且内容不同时，先整份备份到 `app\state\skill-backups\<时间>\`（技能目录之外，不会被当成第二份 skill 加载）再写入；内容相同就跳过；你自己加进 skill 文件夹的文件保留不动，并在结果里列出（导出 skill 记下的反馈人 `profile.json` 就是这样保留的）。在软件里更新后，新版第一次启动时会自动把各 agent 里已经装过的 skill 同步到新版（同样先备份），主窗口提示同步到了哪些 agent；没装过的 agent 和没装过的 skill 不会被新装。之后再启动不会重复覆盖，所以你在更新后改过的 skill 会保留到下一次软件更新。以前下载过识别组件、而新版换了组件时，也会在后台重新下载。约 3 GB 的本地转写模型不自动下载，在设置里单独提示。手动点按钮时，结果会写明是否已和当前软件版本一致。

**手动安装（源码检出或旧版软件）**：

1. 在 [Releases](https://github.com/Elkhiffa/think-aloud-recorder/releases/latest) 下载与所装应用同一版本的 **Source code (zip)**，完整解压。0.10.0 以前的应用安装包里没有 skill。
2. 把解压出的 `skills\think-aloud-judgments`、`skills\think-aloud-insight` 和 `skills\think-aloud-export` 三个文件夹整个复制到 agent 的技能目录：CodeMaker 是 `%USERPROFILE%\.codemaker\skills`，Claude Code 是 `%USERPROFILE%\.claude\skills`，Codex 是 `%USERPROFILE%\.codex\skills`。用几个就复制几处。也可以在 PowerShell 里运行（把第一行换成实际解压位置）：

   ```powershell
   $src = "D:\Downloads\think-aloud-recorder-0.10.0\skills"
   foreach ($dest in "$env:USERPROFILE\.codemaker\skills", "$env:USERPROFILE\.claude\skills", "$env:USERPROFILE\.codex\skills") {
     New-Item -ItemType Directory -Force $dest | Out-Null
     Copy-Item -Recurse "$src\think-aloud-judgments", "$src\think-aloud-insight", "$src\think-aloud-export" $dest
   }
   ```

3. 新开一个 agent 会话，skill 就可以用了。场次转写完成后，在主窗口或场次库点「复制整理指令」，粘贴给 agent。

以前装过旧版 `think-aloud-preprocess` 的，可以把它从技能目录移走；它已由单场整理和跨场次分析两份 skill 取代。**以后更新**时目录里已有同名文件夹，按下面的步骤先备份、再比较、再替换，不要直接覆盖。

应用、仓库中的方法文档和 agent 已安装的 Skill 是三个独立对象。安装包升级成功，不表示 Skill 副本已更新；仓库文档可能在应用版本不变时继续澄清方法。不要仅用相同的软件版本号判断它们是否一致。

1. 确定源码提交，取得该提交的 `skills/think-aloud-judgments` 和 `skills/think-aloud-insight` 两个完整目录；使用 Skill 安装器时指定固定的 `ref`。已安装的目录先复制备份到技能目录之外，避免把备份也作为第二份 Skill 加载。先比较原副本与来源：存在本地定制时保留并审阅，不直接覆盖。
2. 一并同步 `SKILL.md`、`references/protocol.md` 和 `agents/openai.yaml`，以及未来由该 Skill 引用的其他资源。只更新主文档可能继续引用旧协议。不要替换无关 Skill、修改 agent 配置或删除用户添加的文件。
3. 保存来源提交、旧副本备份位置和安装前后逐文件 SHA256；与实际取得的来源文件核对。用目标应用的 `app/agent_cli.py --help` 确认文档所需入口，必要时再检查子命令。比如 `quote_words` 需要应用 0.6.10，追加预算及高清请求需要 0.6.9；缺少入口时先升级应用，不修改原始素材来绕过兼容限制。
4. 新副本在后续轮次中可用；正在进行的会话若要采用新方法，应明确读取更新后的主文档及引用资源，并记下实际采用的来源提交。磁盘文件一致、会话读过文档、按规则执行和分析效果达标分别验收，不能互相替代。不因安装 Skill 而重做已有结果。

两台电脑可用不同的本地路径，但应从同一已确认来源同步。若报告与已安装副本不一致，先指出报告实际使用的提交和应用版本，再完成同步；不要把新文件的存在写成旧任务已经使用它的证据。

## 文件与状态

每个场次在录像、转写和独立回看文件完成后，最后原子发布 `agent-ready.json`。信号包含协议版本、场次 ID、素材 revision、相对源文件名及大小/修改时间、录像时长。没有安装路径、配置或密钥。

`agent_cli.py` 是外部会话的本地接口，使用自带 Python。`scan` 读取就绪场次；`publish` 为指定旧场次补发或更新信号；`claim` 领取，`reprocess` 备份后重新领取已有结果，`renew` 续期，`evidence` 读概览/区间，`frame` 提取图片，`clip` 截一段带操作记录的 MP4（可带逐帧拼图，只写工作目录），`clips-build` 按已提交结果补齐证据视频，`validate` 校验候选，`submit` 提交，`fail` 记录原因，`status` 回读状态（重整要独立判断，所以这里不带旧结果的类型、原话和活动标题，重整进行中也不带旧数量；`evidence` 的标题只给记录者手动起的名字）。完整参数见 `--help`。v2 结果提交写入后，`submit` 在锁外按每条实例第一条画面证据的时刻取帧识别，用界面目录的 `layout` 判出亮着的页签，回执附 `screen_check:{checked,warnings[],skipped?}`：编号里某一段（组名去掉括号、第一、二段页签）在画面上属于一排页签、亮着的却是另一个时，记一条 `{instance,at,screen,segment,lit,row}`；画面上看不到的段不下结论。只提醒，不拦截提交。每刻约 2 秒；结果按时刻缓存在场次目录的 `screen-check.json`（录像或 layout 变了自动作废），改正后重新提交不再重复识别。目录没有 layout、或没有画面文字识别（安装版还没下载识别组件）时只写 `skipped`。判断实例的画面证据可标 `"clip":true`（2–20 秒，每条实例最多 2 段），`submit` 写入后在锁外按时间段生成无声 MP4，存到场次的 `证据视频/`：同一段复用，不再被引用的清掉，回执附 `clips:{folder,made,reused,removed,failed[],seconds}`；生成失败不影响提交，可用 `clips-build` 补。视频不算素材，不改变 revision，打包时不带；场次库和洞察点开时读取，文件不在就现做。

0.6.10 增加 `quote-words SESSION --ref t000040 [--offset 0 --limit 80]`，按需读取一条原话的原始词时间，最多每页 200 词。当同一转写片段中的话相隔很久，可在结果中用 `{"kind":"quote_words","ref":"t000040","word_range":[3,9]}` 引用原数组索引 3–8。程序生成节选文字、时间和说话人，回看点击定位到节选起点；不修改原转写、素材 revision 或已有机械索引。没有有效词时间时明确拒绝节选，普通整段引用仍可使用。词间空档不等于已确认的静音。

含原话节选的结果需 0.6.10 及以上读取、提交和重新导出；旧版会拒绝新证据类型，不能显示该整份事件结果，但原视频／逐字稿不受影响。新版兼容旧整段引用。原话与画面默认输出不增加字词明细，只有按需查询才展开。

画面候选试验另提供 `visual-nodes`、`visual-overview`、`visual-read`、`visual-review`：先在本地逐帧压缩画面变化，先读全程紧凑概览，再按需展开带时间戳的图片与原话/操作引用。它不领取分析任务、不提交体验事件，也不自动运行，详见 [画面变化候选](visual-nodes.md)。概览不能替代实际看图或完整原话；不要将机械候选直接视为玩家目标或问题。分阶段机器统计与返回字符量可用于控制取材开销，不能换算为真实模型额度消耗。

新增 `visual-plan INDEX --output NEW_DIR`、`visual-packet PLAN --request-id ID --phase initial|inspect|review --question TEXT` 和 `visual-budget PLAN`，将首轮、定向补图与复核纳入同一个发放预算。默认总额 24、首轮最多 12、复核预留 4，属于试验配置。补图用 `--at` 指定时间，或 `--start/--end/--limit` 请求短区间。每个调用者共享同场计划，不能以新计划或直接打开原图绕过额度；完整机械索引不是必须全部读完的任务清单。预算只计算入口发放次数，不能代替实际看图记录或模型计费统计。详见上述文档的“共用预算的取材计划”。

0.6.5 增加 `visual-candidates INDEX --start SEC --end SEC [--limit 24]`：将短区间内主要及弱候选平铺成有上限的导航表，不携带整段运动树与原话。新的选图计划采用分散首轮和局部稳定程度排序，缓解近邻动画挤占名额；旧计划保留旧算法与原预算，新计划格式需 0.6.5。完整 `visual-read` 接口保持兼容。

0.6.12 增加 `visual-compare PLAN --request-id ID --question TEXT --start SEC --end SEC [--region X Y WIDTH HEIGHT] [--mode candidates|scan] [--limit 8]`。针对一个具体疑问，比较已有候选或显式短窗内的局部像素变化，保留出现顺序与 A→B→A 返回过程。它只返回原始 PTS、机械分组和覆盖限制，不发图、不理解交互语义；实际看图仍走原计划的 `visual-packet` 与同场累计账本。候选模式最多 120 秒，逐帧模式最多 30 秒；动画、关注区域不准和原始素材缺口仍可能影响结果。详见 [Skill 的局部状态比较规约](../skills/think-aloud-preprocess/references/protocol.md#局部状态比较)。旧索引、旧预算及正式结果格式不需迁移，不因升级重做已完成场次。

同版回看在操作时间轴上标出“游戏在后台”区间，并只弱化相交的输入部分。跨前后台的长按仍是一个输入事实；未知或矛盾的窗口状态单独标记，不视为后台，也不计作采集缺口。后台输入不代表游戏必然未接收；展示不改变源时间和校准。

```powershell
& 'F:\ThinkAloud\app\runtime\python.exe' 'F:\ThinkAloud\app\agent_cli.py' scan 'F:\think-aloud-database'
```

此处路径只是本机示例。公司电脑应使用实际安装位置与资料库。

完成信号不等于已整理。未领取时不显示“待处理”。外部会话领取后显示“整理中”；结果有效后显示“已整理 · N 个问题”（v1 结果为“N 个体验事件”）；领取过期/失败显示“整理未完成”。提交结果、应用活动命名或校准事件后，场次文件夹里的 `独立回看.html` 会重写，`submit` 的返回里 `standalone_page` 写明是否成功。转写、原始操作等素材文件变化会使旧结果过期。开发版中，手动同步和记录者选择不再改变 revision；已有结果按整理时快照解释，设置变化时在回看的整理结果上方提示可能的操作时间偏差。用户命名、笔记与处理状态不属于 revision，避免回写触发自身重跑。

revision 是本地源文件大小/修改时间和相关语义设置的指纹，不是内容校验签名。手工替换素材后需正常更新文件修改时间并重新发布。目录移动而保持文件属性时不会无故重新处理。

## 逐字稿优先的开发版接口

以下为当前源码中的开发版功能，不表示现有安装包已包含。就绪信号和领取协议保持 v1，结果文件允许 v1 或 v2。v1 的读取、校验、回看和导出继续可用；本轮不改独立 Skill 方法文档。

### 结果格式 v2

v2 保留 v1 的 session_id、revision、summary、coverage、events、questions、ideas，在顶层增加 `instances`（每场最多 300 条）。下面是单条实例；引用必须来自该场的实际证据与资料库目录：

```json
{
  "id": "i01", "event_id": "e02",
  "said": [{"kind":"quote","ref":"t000012"}, {"kind":"quote_words","ref":"t000016","word_range":[0,5]}],
  "refers_to": {"start":182.0,"end":247.0,"basis":"retrospective","note":"回顾刚才的界面"},
  "screen": "bag.items", "elements": ["bag.items.auto_use"],
  "design_defect": "no_feedback", "symptom": "outcome_unclear", "evidence_source": "spoken", "valence": "negative", "intensity": 1, "owner": "visual_hierarchy",
  "statement": "记录者对刚才的状态变化不确定。",
  "issue_tags": ["TA-03"],
  "evidence": [{"kind":"video","start":226.0,"end":226.0,"observation":"所指按钮仍显示原状态。"}],
  "confidence": "medium"
}
```

`said` 必须有原话引用；其文字、时间和说话人由程序从原始逐字稿展开。`refers_to` 使用录像秒数，范围不能越界；`basis` 为 `same_time|retrospective|unknown|earlier_session`，回顾实例的结束不得晚于最早 `said.start`，可选 note 最多 200 字；`earlier_session` 表示所指在本场之前的游玩，不填 start/end，note 必填。可选 `compare_to:{start,end,note?}` 记录比较判断的第二个时刻。`event_id` 必须存在；statement 最多 300 字，不添加原话未表达的判断。`design_defect` 按设计缺陷取值：`missing_info|unclear_meaning|wrong_expectation|no_feedback|visual_hierarchy|blocked|hard_to_operate|missing_feature|value|display_error|observation`（定义见 skills/think-aloud-judgments）。observation 以外须带 `evidence_source`（behavior|spoken|expert）、`valence`（positive|negative|neutral）、`intensity`（1–3）、`owner`（ui_interaction|visual_hierarchy|copy|tutorial|system|input|implementation|gameplay|art）；observation 和 display_error 以外须带 `symptom`（`goal_unclear|unnoticed|hard_to_perceive|not_found|not_understood|unsupported|cant_execute|costly|outcome_unclear|value`，玩家卡在哪一环）。可选 `secondary_defect` 记另一个同样成立的缺陷。`display_error` 必须带 bug；`value` 不接受正面评价，正面评价记 observation。按设计缺陷整理之前的结果写 `kind`，取旧分类 `confusion|obstacle|cost|positive|negative|expectation|suggestion|self_correction|observation`，照常可读，界面上以灰色显示，重新整理后换成新分类；同一条不能同时写 `kind` 和 `design_defect`。`instances-query`、`export-rows` 的 `kind` 列是统一后的类型，两代都能读。`validate` 和 `submit` 回执里的 `statement_check` 提醒原话引用过多、写了读者看不到的东西，不拦截；confidence 为 `high|medium|low`。补充 evidence 最多 12 条：画面事实（observation 最多 300 字且位于 coverage 已检查范围），或操作引用 `{kind:"input",ref}`（需 coverage.inputs 不为 none）。`inputs-summary SESSION --start S --end E` 把同一按键或摇杆的连续操作合并成区段，首尾编号可直接作为操作引用，每次最多 10 分钟。`game-windows SESSION` 列出整屏录制的场次里到过前台的窗口（`exe`、`window_class`、`title`、前台秒数 `seconds`、是否算游戏 `game`）；`--set EXE WINDOW_CLASS`（可重复，给出的就是全部）改哪些算游戏，`evidence` 的 `coverage.window_states` 随之重判，原始记录不改写；录制中的场次拒绝。

`issue_tags` 必须已登记。screen 按界面组命名：出现和上一屏不同的一级或二级页签即为新的一组，编号写 `组名/一级页签/二级页签`（组名取上一屏打开它时的入口文字；新界面有自己的标题且与入口不同时写 `入口名（标题）`，如 `活动（燕语江湖）/活动`；入口只是“前往”“查看”类动作按钮时用标题；入口与界面都没有文字、或入口文字随状态变化时，暂定组名并交用户确认），这一组里打开的侧窗、弹窗写在组下；可为 null。存在游戏目录时，非空 screen 必须在目录中，目录里还没有的新界面标 `screen_proposed: true`，由跨场次整理按同一规则收入目录，原写法记为别名；同一组界面可从多个入口进入时只保留一个编号，其他入口的写法记为别名。界面之间可以交叉跳转，跳转经过的界面组按顺序写在可选的 `route` 列表，同组内切页签、开侧窗不记；screen 只放最终所在界面。`catalog-rename VAULT GAME OLD NEW` 把目录里的界面改为新编号，旧编号保留为别名。screen 为 null 时可用 `screen_context` 说明原因：`hud`（HUD、战斗、大世界）、`multi_screen`（跨多个界面的总体评价）、`outside_game`（游戏外窗口）、`unknown`。elements 记录画面上的文字，不要求在目录中登记。`validate`、`submit`、`status` 均支持 v2，提交和状态返回实例数量。回看在所属事件下显示中文类型、陈述、标签，以及分别定位原话起点和所指起点的“说”“指”按钮；指向本场之前的只显示说明，有对照时刻的另有“对照”按钮。人工校准仍仅作用于事件。

### 批量截图

`frames SESSION --at 12.5 --at 13 --at 13.5 --output NEW_DIR` 按录像秒数取图。每个 `--at` 对应一张图，文件按请求顺序命名为 `0001.jpg`、`0002.jpg` 等，返回的 `data` 数组沿用单张 `frame` 的字段。时间点可重复或倒序，邻近时间点共用解码，距离较远时分开定位。默认宽度上限 1280，可用 `--width 1920 --format png` 查看小字。

输出目录须在场次外且尚不存在。只有全部截图成功并核对素材版本后才会生成该目录。原来的单张 `frame SESSION --at 12.5 --output FILE.jpg` 用法不变。

### 批量查询操作摘要

`inputs-summary SESSION --start 2 --end 5` 的 `data` 仍是单段摘要。多段查询有两种用法，均按请求顺序返回摘要数组，保留重复区间。每批各段时长相加最多 600 秒，任一段无效时整批失败。

- 已知时间点时，`inputs-summary SESSION --range 2 5 --range 10 12` 一次读取整场，分别汇总两段。
- 连续追问时，`inputs-summary SESSION --stream` 从标准输入逐行读取 JSON，例如第一行 `[[2,5],[10,12]]`，第二行 `[[4,6]]`。每行对应一行 JSON 回复。首批建立内存索引，同一进程内复用，输入结束即退出，不写场次文件。请求出错、素材版本或操作同步设置变化时返回 `ok=false` 并退出。

区间按录像秒数查询，包含与起点或终点相交的操作。跨段长按可在多段出现，操作引用沿用全场编号。摘要不判断操作时游戏是否在前台，前后台时间段见 `evidence` 的 `coverage.window_states`。

### 分析快照与旧结果

新提交由程序写入 `analysis_context: {alignment, recorder_speaker}`。校验与投影按该快照解释操作证据；当前设置变化只生成 notice。旧公式的 ready、result 和人工校准 source_revision 继续兼容。旧结果没有快照时，回看设置入口在修改前确认旧 revision 与当前上下文一致，然后写 `analysis-context.json: {result_sha256, alignment, recorder_speaker}`；结果原文件不改写，校准摘要绑定保持不变。读取顺序为结果内快照、SHA 匹配的旁车、当前设置。真实素材变化仍使结果过期。

旧 `visual-*` 工具保留原实现；本轮 revision 公式变化会使升级前的视觉索引与计划过期，需要时重建。重建后的索引不再因偏移或记录者变化而过期；这些工具不属于新方法主路径。

### 议题标签与跨场次查询

资料库根目录的 `issues.json` 保存 `{version:1, issues:[{id,title,description,status,parent?}]}`。用户编号以 `TA-` 开头；新提候选自动使用 `N-001` 等三位编号且只能以 candidate 创建。确认既有候选使用 `issues-update --status confirmed`。议题表最多三层：洞察（顶层）→ 议题 → 子议题，中间的议题层按需设置，行内 `parent` 指向上一级。`issues-add --parent ID` 新建下级并自动编号为上级编号加 `.n`（最多两段，如 `TA-01.11.2`），`description` 写成立的理由；`issues-move ID --parent P`（或 `--top`）把已有议题挪到新的上级，编号、对应和场次结果都不变，所以编号前缀不一定是现在的上级；超过三层、挪到自己下面、挪动 BUG 会被拒绝。按议题查询会带出它下面所有层级的证据。`BUG` 是固定议题，读取时总会出现，不能改名、改状态或合并；单场次整理只在记录者原话明说是 bug 或把问题归到程序、引擎本身时直接写 `issue_tags:["BUG"]`，其余议题标签仍只在跨场次分析时通过对应表挂。有下级的议题须先合并或移走下级才能合并。

```text
issues-list VAULT
issues-add VAULT --title TITLE [--id ID] [--status candidate|confirmed] [--parent ID]
issues-update VAULT ID [--title TITLE] [--description TEXT] [--status candidate|confirmed]
issues-update VAULT --file UPDATES.json   # [{id,title?,description?,status?}]，整批校验通过才写入
issues-merge VAULT FROM_ID INTO_ID
issues-dismiss VAULT ID
issues-link VAULT --file LINKS.json | --issue ID --session SESSION --instance INSTANCE [--reason TEXT] [--role support|counter]
issues-unlink VAULT ID --session SESSION --instance INSTANCE
issues-unlink VAULT --file UNLINKS.json   # [{issue,session_id,instance_id}]，任何一条不存在整批都不写
instances-query VAULT [--issue ID]... [--screen ID] [--element ID] [--kind KIND] [--session ID] [--bug explicit|suspected|any]
bug-hits VAULT
insight-validate VAULT REPORT
catalog-confirm VAULT GAME --proposed NAME (--new ID [--name NAME] | --into ID)
```

以上均为 `agent_cli.py` 子命令。合并前备份原结果至 `agent-history`；追加绑定新摘要的校准记录，保留原条目，并保留分析快照。完成引用替换后再移除旧标签。资料库写入复用文件锁与原子替换。资料库根目录的 `issue-links.json` 是“议题 → 实例”对应表 `{version:1, links:[{issue,session_id,instance_id,result_sha256,reason,role}]}`，`role` 为 support（支持证据，缺省值）或 counter（反例），供跨场次分析在不改写各场结果的情况下归类；`issues-link` 整批校验后才写入，议题和实例都必须存在且场次已完成整理。每条对应绑定写入时的结果摘要，该场重新整理后旧对应不再生效，`issues-list` 为每个议题给出 links_active / links_stale。合并议题时对应表里的引用一起改写；被改写结果的场次，其余对应同时换绑到新摘要。查询只读取 complete 场次，不建立查询缓存；议题条件同时匹配实例自带的标签和有效对应，查父议题时一并匹配其子议题；多个 issue 取任一匹配，其余条件叠加。`--screen` 按目录编号或别名匹配，二者等价。返回 session_id、instance_id、said_start、refers_start/refers_end、screen、catalog_screen（screen 是目录编号或别名时为正式编号，否则为 null）、frame_at（第一条画面证据的时刻，没有则为 null）、elements、kind、statement、issue_tags（两种来源合并）、issue_links（议题、理由和角色）、event_id 和 event_title，按场次时间、所指起点排序。

资料库根目录的 `tags.json` 是洞察窗口“界面库”的标签：`{version:1, groups:[{id,name}], tags:[{id,name,group,keywords:[],cover?:{session_id,at}}], activities:{"场次/活动编号":[标签]}, assignments:{"场次/实例":{add:[],remove:[]}}}`。一条证据的标签 = 所在活动的标签 ∪ 关键词命中（只看证据所在界面：目录里有的看正式编号，旧写法只用于对应；目录里没有的看原始写法；跳转路径不参与）∪ add − remove。`tags-report VAULT` 列出各标签条数、没有标签的证据和没打标签的活动，`tags-write VAULT --file F` 校验后整份写入；封面由用户在洞察窗口右键证据卡设置。`feedback-list VAULT [--open]` 读出用户在洞察窗口留下的反馈（资料库根目录 `feedback.json`，每条有 `id`、`target`（`{kind:"issue",id}`、`{kind:"instance",session_id,instance_id,issue?}` 或 `{kind:"tag",id}`）、`text`、`status` 和处理说明），`feedback-resolve VAULT ID --note TEXT` 标记已处理。`issues-dismiss` 只用于候选议题（没有下级、没有场次结果直接带这个标签）：移除该议题及其全部对应，场次结果不变。`bug-hits` 列出记录者本人原话中含 “bug”、“Cocos”、“引擎”、“报错”、“闪退”、“重叠”、“裁切”、“适配”、“歪了”、“偏了”、“偶现”、“不显示”、“没显示”、“超框”、“看不全”、“悬空”、“标错”（不分大小写；只是候选，是否算 bug 由 agent 判断）的转写段落；有说话人标注时只认记录者，没有标注时整段视为记录者。每条按原话引用对上实例，state 为 linked（实例已挂 BUG 或其子议题）、instance（成了实例但未挂）或 raw（没有成为实例）。

洞察报告由跨场次分析 agent 写入资料库根目录的 `洞察/*.md`（单个不超过 1 MB）；工具不撰写报告，只在洞察窗口展示并核对引用。实例引用写作 `[0924 i72](i:SESSION_ID/i72#TA-04.5)`，`#` 后可选写明证据所属议题；议题引用写作 `[TA-04.5](issue:TA-04.5)`。`insight-validate` 返回以下几项：
- `citations`：引用总数；
- `unresolved`：找不到的引用（实例不存在、场次未完成整理或议题不存在）；
- `quotes_checked`：核对过的原话条数；
- `quotes_unverified`：对不上的原话。
- `anchors_unlinked`：`#` 后写的议题上并没有挂这条证据，洞察窗口会落到这条证据的其他卡片上。

原话核对的范围和规则（几段连写在同一个引用前面的原话都核对）：
- 只核对紧跟在实例引用前面的“……”原话，并和该实例的转写原文比对；
- 可以用省略号节选，标点和空白不比；
- 和资料库里用户确认过的转写修正（见下文“转写修正”）一致的，算一致；
- 报告附录“转写修正”表（标题里有“转写修正”四个字；表头 `| 原文 | 改成 | 依据 | 引用 |`）里登记过的改字，套用到原文上之后算一致；
- 仍对不上的，列进 `quotes_unverified`。

`unresolved`、`quotes_unverified`、`anchors_unlinked` 都为空才算通过；命令本身照常返回 ok。洞察窗口只认这两种链接，`#锚点` 式的页内链接会显示成普通文字。报告的写法（按分析简报从上往下写、结构写回议题树）见 `skills/think-aloud-insight/`。

跨场次分析 skill `skills/think-aloud-insight` 和单场次整理 skill `skills/think-aloud-judgments` 按上文“Skill 安装与更新”安装：把整个目录复制到所用 agent 的技能目录。软件更新不会同步这些副本。

### 转写修正

agent 从上下文认出误转写（如 `左交`→`走焦`），提议修正，用户在对话里看过命中后确认。逐字稿从不改写；确认后，结果和证据里的原话在 `text`（转写原文）旁多一个 `corrected_text`（修正后的字），场次的素材版本不变，已有整理结果不会因此失效。

资料库根目录的 `transcript-corrections.json` 保存 `{version:1, corrections:[{id, from, to, basis, status, proposed_by, proposed_at, decided_at?, session_id?, ref?, exclude?}]}`：

- 带 `session_id` 和 `ref`（如 `t000123`）的是单处修正，只改这一段；不带的是全库规则，改所有场次里出现的这个词，`exclude` 列出它要跳过的段；
- 全库规则的门槛（用户 2026-10-22 定）：同一个误转写出现多处、每处都按上下文核对过，而且原文不是常用词（“限时”“上传”“人影”“连续冲刺”这类日常词不行）；规则只是候选：确认前，把 `transcript-fix-list` 列出的每一处命中都结合上下文（拿不准就截图看画面）核对，不该改的用 `transcript-fix-exclude` 排除，剩下的都对了才确认。整理新场次时，也用 `transcript-fix-list VAULT --status confirmed --session <场次 id>` 核对已确认规则在这一场的命中，不该改的同样排除。
- `status` 是 `proposed`（待确认，不生效）、`confirmed` 或 `rejected`；同一个原文不能有两条改法不同的已确认全库规则。

```text
transcript-fix-propose VAULT --file FIXES.json --worker NAME   # [{from,to,basis,session_id?,ref?}]；每条都要在逐字稿里有命中，整批校验通过才写入
transcript-fix-list VAULT [--status proposed|confirmed|rejected|all] [--session ID]   # 每条修正连同它的全部命中（场次、段号、时间、原文、改后）
transcript-fix-confirm VAULT ID [ID ...]
transcript-fix-reject VAULT ID [ID ...]
transcript-fix-exclude VAULT ID --session SESSION --ref REF   # 让全库规则跳过这一段
```

单场整理 agent 只能通过 `transcript-fix-propose` 写这个文件；确认和驳回由用户在对话里决定后执行。回看窗口里的确认入口还没做，以后读同一个文件。

### 本地情景轨道与界面目录

开发 runtime 需单独安装 `rapidocr_onnxruntime`；缺失时命令明确返回“OCR 依赖未安装”。本轮未加入安装包或自动后台队列。

```text
context-build SESSION [--interval 5] [--title-interval 2] [--full-interval 10] [--start SEC] [--end SEC] [--output DIR]
context-read SESSION [--start SEC] [--end SEC] [--compact] [--output DIR]
context-build SESSION --rematch [--output DIR]
catalog-validate VAULT GAME
catalog-suggest SESSION [--top 30]
catalog-hotwords VAULT GAME --output FILE
```

轨道保存在 `context-track.json`，含 source_video（视频大小、mtime_ns）、interval、start/end、frames 和 screens。每隔 2–10 秒取区间中点附近的真实视频帧，缩放宽 960；items 为 `[中心x,中心y,原文,角点]`，角点是字框四个角 `[[x,y]×4]`（960 宽坐标，只用于重算激活页签；旧轨道没有这一项），丢弃置信度低于 0.6 的文本。`context-read` 输出的 items 仍是前三项。UID、角色名等原文均保留。OCR 文字仅供定位，误识别仍需看原画面确认。

目录有 `layout` 时，整屏帧按它另带下列字段，轨道顶层记下所用 layout：
- `tabs:[{kind,active,row,level}]`（有 `layout.tabs`）：kind 为 `top`（顶部一级页签）、`text`（横向文本页签）、`icon`（背包这类纯图标页签，名称取自侧窗标题）或 `group`（用户确认过的页签组，纵列或横排都可）；active 是亮着的页签文字，row 是同排页签。top/text 只有同排恰好一个金色字时才报；group 依次看图标底块周围的焦点金框、唯一的金色字、对比最强的图标底块或列表底条（领先第二名 1.5 倍以上）。level 按版式排：top 与 icon 是 1，其余从左到右、从上到下依次加一；不看界面编号里第几段。
- `headings:{main?, side?[]}`（有 `layout.headings`）：main 是页面左上的标题，side 是右侧面板顶部的标题（可有多个）。亮着的金字页签、正下方紧贴一行字的名字卡、左侧紧挨 LB/Q 的字、左边没有贯穿画面高度的面板边缘的大字（浮窗里的物品名）都不算标题。
- `focus:{box,text?}`（有 `layout.focus`）：手柄操作时的金色焦点框（方、菱、圆，顶部居中有向下的小三角），box 是 960 宽画面上的 [x0,y0,x1,y1]，text 是框内的字。键鼠操作时没有焦点框，不报；没有小三角的金色边框（品质框）不算。`--compact` 不带 focus（手柄操作时它每几秒就变）。
没报（缺字段或少了某一排）表示“未定”，不表示没有。`context-read` 完整输出带这些字段；`--compact` 每段带 `tabs`（亮着的页签文字）和 `headings`（主标题在前），同一标题下亮着的页签变了就分成新的一段，没报的帧不算变化。

软件带了这款游戏的 `docs/layouts/<游戏>.json` 时，资料库还没有界面目录的场次直接使用这套规则（`game_catalog.session_catalog` 返回只含规则、没有界面的目录）；首次设置勾选“创建燕云十六声项目”时会建好目录。规则写法见 [docs/layouts/README.md](layouts/README.md)。已有界面目录的资料库在 设置 → 游戏 →「界面路径识别」→ 启用，等同 `agent_cli.py layout-apply VAULT [--game GAME] [--dry-run]`：把规则写进界面目录，旧目录以 `catalog.json.before-layout-<时间>` 留在旁边，一次替换完成；没有目录时新建一份只带规则的目录。之后用 `agent_cli.py context-rebuild VAULT [--game GAME] [--workers 2]` 重建已有场次的轨道（设置里给出可复制的命令；两场并行，可中断后重跑，已按当前 layout 建好的跳过；每场一个日志在软件目录的 `state\logs\context-rebuild\`）。源码检出里的 `scripts\apply_layout.py`、`scripts\rebuild_context_tracks.py` 只是这两条命令的包装。

文字识别：开发 runtime 自带 `rapidocr_onnxruntime`；安装版在 设置 → 通用 →「识别组件」下载（约 65 MB，固定版本的 wheel 来自 files.pythonhosted.org，逐个核对 SHA-256，解压到 `models\ocr\<编号>\site\`，更新软件时保留）。`agent_cli.py ocr-status` 报告是否可用；agent 发现缺组件时只提示用户去设置里下载，不自行安装。

目录有 `title_regions` 时改为两层模式，轨道 version 为 2：每 `--title-interval` 秒（默认 2，可选 1–10）只识别各标题区裁图，每 `--full-interval` 秒（默认 10，不小于标题间隔、不超过 60）在同一格点上做一次整屏识别。每帧带 `titles:[{region,text,x}]`（x 为裁图左边界的归一化坐标），只有整屏帧带 items；顶层另有 title_interval、full_interval 和所用 title_regions，interval 等于标题间隔。没有目录或目录没有 `title_regions` 时保持单层 version 1，只用 `--interval`；两种版本的轨道都可读取。

同视频及同采样参数复用（两层模式还要求标题区坐标相同）；转写或记录者变化不会重跑 OCR。`--compact` 按标题前 10 字合并相邻帧，两层轨道优先按标题区文字合并，只有标题区且无字的帧略过；每段文字最多 120 字。`--output` 将生成和读取定位到外置工作目录，真实素材冒烟须使用该参数。`--rematch` 只重算 screens，保留帧。目录的 layout 改了而采样参数没变时，轨道有角点就只重新解码画面重算这些字段（不重跑 OCR，返回 `recomputed:true`）；旧轨道没有角点则整段重跑。

目录位于 `game-assets/GAME/catalog.json`，结构为 `{version:1, game, screens:[{id,name,source,match,elements}]}`。match 包含 all_of、any_of、none_of 字符串数组；全部 all_of、至少一个 any_of（空数组不限）、没有 none_of 时命中。多命中按 all_of+any_of 命中词数排序，并列按目录先后。element 含 id、name、aliases、notes；screen/element 可附 `engine_id`，source 可为 manual、ocr_cluster、engine。目录顶层可选 `title_regions:[{id,rect:[x,y,w,h],detect?}]`，rect 为 0–1 归一化坐标；`detect:{type:"vertical_edge",x_range:[a,b]}` 在该横向范围内找同方向亮度跳变覆盖行数最多的一列作为面板左边界（至少覆盖 60% 的行），以该列为左边裁出 w×h，找不到时用 rect 原位置。目录顶层可选 `layout:{recognizer, tabs?, headings?, focus?}`。recognizer 必填，点名记录器自带的识别方法（目前只有 `yanyun`，即燕云十六声）；目录文件只能点名、不能带代码，写了本版本没带的方法时 catalog-validate 报错。所有游戏共用的是找成排成列的字框、按组对字（容错）和排层级（`layout_common.py`）；页签亮起是什么样、标题在哪、焦点框长什么样，由各游戏的识别方法决定（`layout_<名称>.py`），下面的键和数值都是 yanyun 方法的，燕云的完整取值在仓库 `docs/layouts/燕云十六声.json`。给新游戏加识别方法：新增 `layout_<名称>.py`（提供 `validate(layout)` 与 `derive(image, full, items, layout)`），在 `layout_common.RECOGNIZERS` 登记，并加进 `scripts/build_portable.py` 的打包白名单。tabs、headings、focus 三部分都可省略。位置一律以去掉上下黑边后的游戏画面高度为单位：高度写成占画面高度的比例，横向写成“到较近的左或右边缘的距离 ÷ 画面高度”（燕云在 PC 上高度按比例、宽度按到较近边缘的固定边距适配：同一页签“到较近边缘的距离 ÷ 画面高度”在 16:9 与 1920×804 上一致，占画面宽度的比例则不同，所以带鱼屏与 16:9 同一套数值）。`tabs:{gold:{min_b,min_s},top_max_y,text_bands:[[a,b]],groups?:[{screen,tabs}]}`：字色 Lab b ≥ min_b 且饱和度 ≥ min_s 算金色；中心高度小于 top_max_y 的一排算顶部页签，落在任一 text_bands 区间内的算横向文本页签，groups 是用户确认过的页签组（screen 只作说明）：画面上一列或一排里对上组里至少两个字（四个以上的组至少三个），且先后顺序与组里一致，才算这组页签；识别错一个字、或开头多读出一个图标字也算对上，输出用组里的写法。`headings:{main?:{margin,y,height},side?:{y,min_height},icon_tabs?:[名称]}`：main 的三个区间分别是左边距、中心高度、字高；side 是中心高度区间与最小字高；icon_tabs 是纯图标页签的名称，侧窗标题等于其中之一（允许识别在开头多读出一个字）时记为亮着的一级图标页签。`focus:{hue:[a,b],min_s,levels:[亮框,暗框]}`：焦点框颜色的色相区间（度）、最低饱和度、找框用的两档亮度（0–1）；亮框要有居中的小三角，暗框只收接近正圆、带倒三角的圆形焦点。燕云十六声用 `tabs` = `min_b 12、min_s 0.25、top_max_y 0.1、text_bands [[0.12,0.26]]`，`headings` = `main margin [0.04,0.16]、y [0.045,0.085]、height [0.033,0.055]；side y [0.055,0.085]、min_height 0.043；icon_tabs 道具/培养/任务`，`focus` = `hue [26,44]、min_s 0.31、levels [0.59,0.35]`（2026-10 在 21 场 16:9 与 5 场 1920×804 录像上实测：有编号引导时顶部页签 99.5%，随机帧上带外金色字全是按钮和角标；主标题在未参与定规则的 80 帧上 10 个找到 9 个、无误报，侧窗标题报出的几乎都对、约一半会漏；焦点在人工标注的 53 帧上 16 处全部找到、无误报；2026-10-23 在此前都没看过的 90 帧上抽查：报出的页签、标题、焦点 86 项对 81 项，30 帧战斗、对话、过场无误报；横向文本页签另在没看过的 30 帧上专项抽查对 28 帧，全部 516 帧里约 7.6% 不是页签，集中在战斗教学的按键提示行（武学技/特殊技/蓄力技）、等级加名字的行（6级/某某）、数字倒计时与角标混成的行（库存不足/01天）和活动卡片的小标签（每周/单人），这几类画面上的 text 页签要看原画面确认）。match 可选 `title_any_of`：帧有标题文字时先按标题命中词数选界面，并列按目录先后；未命中再用整屏规则。只识别了标题区的帧若标题未命中，不作判断，既不延长也不打断分段。相邻同界面观测合并为 start/end/screen，source 恒为 ocr，有对应 engine_id 时保留；区间端点是实际观测帧时间，未命中记为 null。目录由用户维护，程序不自动命名界面。用户在洞察窗口或用 `catalog-confirm` 确认 agent 提议的界面时：收为新界面写入只有名称、匹配词留空的最小条目（不会认领画面），编号与提议名不同时提议名记为别名；并入已有界面则把提议名加为该界面的别名。确认只改目录，不改写场次结果；提议名一旦成为目录编号或别名，即不再列为待确认。

`catalog-suggest` 只统计 y<70 的标题文字及出现时间，两层轨道改为统计标题区文字；`catalog-hotwords` 导出名称与别名去重 TXT，用户通过现有词库功能手动加入预设。

引擎预留文件 `engine-track.json` 的约定为 `{"version":1,"clock":"client|video","offset_seconds":0,"events":[{"t":12.3,"type":"screen_open|screen_close|widget_focus|widget_activate","engine_id":"...","payload":{}}]}`。本轮不解析此文件；判断实例继续引用目录 id，由目录映射 engine_id。

## 一致性与独立性

用户明确要求重做时，用 `reprocess SESSION --worker 会话标识 --reason 重做理由`，不用删除结果或修改素材 revision。接口先把旧结果原始字节保存到 `agent-history`，校验后才发放领取令牌；旧结果在新提交成功前继续可回看。备份失败不会建立领取，活跃任务不能抢占。重做失败或过期保留旧结果；`status.reanalysis` 提供重做状态。已有结果仍有效时顶层 `state=complete` 代表该结果可用，不代表这轮已完成。报告等非接口文件由执行会话在重做前另行备份。

事件分析应先还原整场的主要目标与过程，允许目标未明，然后从事件中推导问题。机械画面节点辅助取材，不直接生成语义事件。前后对比应记录相同场次／revision、基线与新结果，新增场次和素材变化另列。

- 领取采用短暂的跨进程场次锁和到期令牌；新领取后，旧 worker 不能提交。正在有效领取的场次不能被其他 worker 抢占。
- 原始资料在录制时就已保存。预处理结果是附加层，没有“等待 agent 后才能正式存文件”的步骤。
- `experience-events.json` 是单文件原子完成回执。结果内引用绑定素材 revision，经校验后再对外展示。之后重做保留旧结果于 `agent-history`；不移动场次目录或覆盖原话、视频、用户笔记。用户授权后可另用 `name-activities` 保存有事件依据的具体内容项并给未命名场次命名；手动标题完整保留，自动整理只更新下方内容详情；无手动标题时采用简短的会话式内容标题。项目名和预处理事件数显示在副标题行，活动内容另行换行呈现。接口见 [场次命名](../skills/think-aloud-preprocess/references/activity-naming.md)。
- 录制完成时发布接口失败不影响原功能；外部会话可用 `publish` 为指定场次补发。只有用户明确授权一批历史场次时才使用 `scan --publish`，不能因为单场次缺少标记就把整个资料库加入处理范围。若另行配置监听，监听器启动时应重扫，而非仅依赖单次文件通知。
- 操作证据通过与回看相同的撤销/缺口逻辑读取，应用同步偏移并保留原时间、后台状态。异常/缺失输入不构成“没有操作”的证据。
- UI 只读取本地校验结果，不执行生成的 HTML、脚本或链接。导出保留验证后的事件和静态回看，不携带任务领取令牌、就绪文件或本机处理历史。

整理方法在源码 `skills/think-aloud-judgments`（单场）和 `skills/think-aloud-insight`（跨场次），安装见上文“Skill 安装与更新”；软件包不携带用户技能配置。`skills/think-aloud-preprocess` 已停用，只用于读懂旧版 v1 结果。持续监控由用户明确授权的外部会话承担，本接口不会自行创建会话、定时任务或云端上传。

0.7.1 支持在回看中校准体验事件的起止时间、名称、概述、问题与感受、备注。原 agent 结果保持不变，手动修正独立保存在 `experience-event-edits.json`。下次整理读取 `evidence.manual_corrections` 的字段差异和 diff，并提交当前 `corrections_review` 采纳说明；漏读或并发新修改会阻止覆盖。事件阅读顺序为概述、具体问题、弱化备注、默认收起的证据。
## 词库衔接

0.7.5 起，已授权补词的外部 agent 可通过运行中应用的 `vocabulary-status`、`vocabulary-preview`、`vocabulary-apply` 刷新指定预设快照。源 TXT 更新不等于预设已生效；完整步骤及冲突处理见 [本机词库接口](vocabulary-agent.md)。该操作不重转写、不改历史场次，也不启动监听任务。
