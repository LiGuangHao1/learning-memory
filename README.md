# LearningMemory · 个人学习复习助手

用 Markdown 留下学习原文，用 SQLite 保存知识点、测试历史和复习安排，通过 Codex 对话完成「导入 → 诊断 → 练习 → 批改 → 间隔复测」。多科共用本地台账，知识点按科目区分。

核心仅需 Python 标准库，无数据库服务器、模型 API、网页或后台定时任务。PDF 报告为可选功能。

## 在新设备开始

安装 Python 3.11+（自带 SQLite 需为3.35+），下载或克隆本仓库，在项目目录执行：

```sh
python setup_learning.py
python learning.py stats
```

macOS/Linux 如果没有 `python` 命令，请使用 `python3`。初始化会创建英语、数学和已配置独立额度的学科目录，保留已有记录。然后在 Codex 中打开该项目，先读 `AGENTS.md`，说「开始早间复习」或「开始晚间复习」。实际排期日期与时段按 Asia/Shanghai。

## 日常使用

专题学科的原始 Markdown 和附图放在本地创建的 subject/Focus/学习日志/ 中。说「提取专题学科学习日志里的记忆点」，查看编号候选后选择入库条目。[日志提取与入库规则](SUBJECT_REQUIREMENTS.md#专题学科日志的提取与入库)

在使用者为科目绑定的聊天项目中说「开始复习」，或直接指定科目。常规轮次早间默认 15 题、晚间 20 题。配置项 `independent_subject` 指定单独计数的科目，示例是「专题学科」，早晚各默认 5 题。使用前可按需要改成对应科目，已有台账迁移时应沿用原科目名。各配额明确继续后上限 30 题。[查看专题学科示例](subject/Focus/专题学科复习计划.md)

1. 将学习 Markdown 放进对应科目的 `WeakPoints` 文件夹，可参考 [学习记录模板](templates/学习记录.md)。
2. 对 Codex 说「导入学习收件箱，更新台账」，或直接开始复习，触发收件检查。
3. 常规轮次用最多10题的滑动窗口，早间默认15题、晚间20题。专题学科早晚首窗各最多5题，做完5题后暂停，明确要求继续才从第6题追加。按题号作答即可。
4. 说「结束复习」或在继续询问时回复 `0`，将本轮已确认的作答统一入账。复习中已暂存在 `work`，不应删除；新聊天可恢复。
5. 说「查看本周进展和积压情况」「把英语K0001改为比较熟练」或「备份记录」。

操作完整规则见 [AGENTS.md](AGENTS.md)、[十题轮换规则](ROLLING_REVIEW_POLICY.md) 和 [科目要求索引](SUBJECT_REQUIREMENTS.md)。更早的计时制及逐题立即入账规则已停用。

## 文件放在哪里

```text
LearningMemory/
├── learning.py                 本地台账命令
├── setup_learning.py           新设备初始化
├── config.json                 间隔、时区和排期配置
├── AGENTS.md                   新聊天入口
├── skills/                     全科共用操作技能
├── subject/
│   ├── English/
│   │   ├── ENGLISH_QUESTION_POLICY.md
│   │   ├── EnglishWeakPoints/   英语学习原文（本地）
│   │   ├── Englishreviewreport/ 英语PDF/JSON报告（本地）
│   │   └── EnglishAlreadyDone/  英语归档记录（本地）
│   └── Math/                   数学采用相同命名方式
├── inbox/                      通用学习收件箱（本地）
├── data/learning.sqlite3        正式台账（本地）
├── papers/                     题目及分离的答案（本地）
├── work/                       当前轮次暂存与提交JSON（本地）
└── backups/                    私密迁移备份（本地）
```

其他学科使用 `subject/学科英文名/学科英文名WeakPoints` 等目录。文件夹名称不能代替内容科目核对；归属不清的记录先待确认。

## 复习和掌握规则

- 间隔为1、3、7、14、30、60、90天，是透明初始规则，不是个人遗忘曲线。
- 累计0次有效测试为等待；1—10次统一为十分生疏；第11次起按最近10次正确率分为十分生疏（<70%）、比较熟练（70%至不足100%）和初步掌握（100%）。
- 无提示独立通过计正确；提示通过、部分掌握、失败进入正确率分母；订正、缺交和未核实不进入分母。漏掉复习不算答错，下次按到期与积压重排。
- 初步掌握后实际间隔至少90天的新题独立通过，归档并停止排期，保留全部历史。用户可手动改标签，保留来源和审计。
- 每次出题读取该点历史错误，只对实际错答建立详细错误记录。歧义必须先询问，不猜测原意。

## 可选PDF报告

```sh
python -m pip install -r requirements-pdf.txt
python learning.py pdf-report
```

每月13日和26日开始复习时检查生成，其他日期不后台运行。报告为三页淡黄纸色，展示最近56天逐轮知识点数、状态比例和错误TOP10，保存在对应学科目录。不统计复习时长。

Windows优先使用系统宋体；其他环境可使用内置中文PDF字体。需要嵌入字体时设置环境变量 `LEARNING_CJK_FONT` 为本机中文 `.ttf`/`.ttc` 文件的完整路径，字体本身不随仓库分发。不同字体的排版可能略有差异。

## 换设备与备份

**GitHub保存程序、规则和模板；学习记录通过私密备份迁移。** `.gitignore` 已排除数据库、原始学习记录、答案、报告、轮次暂存和备份。单独克隆仓库不会带来已有学习历史。

旧设备执行 `python learning.py backup`，将生成的ZIP通过个人安全渠道复制到新设备，按 [迁移说明](docs/MIGRATION.md) 恢复。不要在两个设备上同时修改同一份SQLite再覆盖合并；本版本不提供云同步或数据库自动合并。

## 验证

```sh
python -m unittest discover -s tests -v
```

测试使用独立临时目录，不写正式学习库。核心支持Windows及具有Python环境的其他桌面系统；PDF依赖和字体需单独配置。Codex负责语义理解、出题与批改，本地脚本负责结构校验、可追溯保存和排期，不能替代题目内容核验。

## 记忆曲线：Codex分析，本地保存

每轮正式结束并统一入账后，Codex按该轮相关知识点分析间隔与测试结果，提交记忆曲线参数及排期建议。本地只组织记录、校验参数、计算曲线概率和日期；不训练模型、不增加云服务或额外模型API。默认目标回忆率90%，数据不足保留基础曲线，不把预测当作掌握证明。

[方法与操作](MEMORY_POLICY.md) · [论文参考](docs/research/MEMORY_RESEARCH.md)。本地查看：`python learning.py memory-status --subject 英语`。曲线说明与图在subject/English/EnglishMemoryModel，个人参数和图表不会提交Git，备份包含它们。
