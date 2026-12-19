# Codex构建记忆曲线，本地保存与简单计算

用户2026-11-04要求：分析、选择模型、估计参数、评价可靠性和提出排期建议由当前Codex对话完成；本地仅组织数据、校验和保存方案、代入公式算概率/日期、导出图表。本项目不运行本地训练、优化器或参数搜索，不增加模型API或云端服务，也不后台运行。所谓云端指用户主动触发的Codex对话，不能承诺聊天结束后继续计算。

## 轮末流程

1. 按ROLLING_REVIEW_POLICY.md等待明确结束，先统一grade入账。grade只返回memory_update_required提示，不会在本地拟合曲线；演示不入账的练习不建正式模型。
2. 读取skills/review-memory/SKILL.md。对本轮相关科目、知识点执行 `python learning.py memory-context --subject 英语 --id 1 2`。不带--id可在首次初始化时查看该科全部数字记录，不读取无关科目或所有Markdown。包中只有测试日期、结果、提示、编号和必要元数据，不包含原答全文。
3. Codex分析这些记录，区分数据支持的判断与假设，生成唯一work/memory-UUID.json。模型属于暂定估计，不声称测到了真实个人遗忘曲线。不能从“我懂了”、缺交或未核实题推断记忆。
4. 执行 `python learning.py memory-apply work/memory-UUID.json`。校验上下文指纹、科目、完整证据编号及参数后，事务保存曲线与允许的排期修改，原答/成绩/熟练度不变，修改进入audit。失败保留方案，成绩已入账就明确区分两个结果，不声称模型已更新。
5. `python learning.py memory-status --subject 英语` 查看简短模型记录；加--id 1查看单点曲线。参数保存在SQLite，学科目录下EnglishMemoryModel/latest.md、latest.json、latest.svg保存说明、全部参数和最多5个示意曲线。备份包含它们，Git忽略个人参数与曲线。
6. 最后再按新到期日期准备下一轮候选包；不提前issue、不突破早10/晚20/整轮30限制。下轮开始重新核对收件、要求、模式及已有计划。

## 方法与证据口径

初版选择可解释的指数半衰期形式 `P(t)=2^(-t/h)`：t为距上次有效测试的日数，h为估计半衰期（天），不是复习时长。目标回忆率r默认0.90，可在config.json的memory_model.target_retention设置；理论间隔 `I=-h*log2(r)`。本地只代入这些公式。

首次测试没有可观察的复测间隔，不能校准遗忘速度；同日多个新题可按原规则计多次有效测试，但本项目不记录小时级时间，不能把同日测试当作跨日遗忘样本。同一知识点每日首个有效测试形成跨日观察，之后同日结果仍保留为事实，但不据此拟合新的时间常数。hinted_pass/partial/fail只说明未完整无提示提取，不等于完全忘记；correction/unverified/not_done不构成有效遗忘样本。

局部定制参数至少要求该点3次跨日复测、覆盖7天；这只是可配置的工程保护门槛，不是论文给出的通用充分条件。满足门槛也只能标为provisional。Codex需比较预测与后续实际独立测试，并在reason中解释结果、不同难度/变式/提示的影响，不把估计或相关性说成确定原因。积累更多真实数据后才能判断模型是否优于基础排期。

不足门槛时提交kind=prior、confidence=insufficient；h只能是基础间隔除以-log2(0.9)的透明先验，不能编造个性化数值，排期保持基础规则。未测试点h=null。这个先验把原间隔设为名义90%点，不证明实际回忆率就是90%。理想曲线P(0)=1也是模型假设，不是订正后已掌握的证据。

## 本地保护

- personalized只允许confidence=provisional、有限正半衰期和真实、完整的该点有效测试编号；不伪造验证分数或调用付费API。记录变化后旧指纹失效，必须重新分析。同方案重复提交幂等。
- 当前失败、部分或提示依赖仍次日复测；用户标签优先；初步掌握仍安排90天确认，已归档不再排题。统计熟练度与曲线预测是两层数据，不能用预测概率升级标签或提前归档。
- 普通点的建议间隔保持1至60天，同时约束在基础间隔的0.5至2倍，并限制长距离外推（不超过已观察最大跨日间隔的两倍，至少可探索到3天）。这些都是工程限制，可能使最终概率低于或高于目标，须如实保留。
- 同一知识点同一测试日期不会因为重复重建曲线继续延长间隔。已有逾期不通过建模推迟来掩盖积压；缺交不改成绩。只调整当前提供方案的点，科目间不混合证据。
- 不采集作答时间戳或复习分钟。关闭memory_model.enabled后停止接收曲线方案；要恢复全部基础排期可执行reclassify并核对报告，不删除历史模型审计。

## 提交格式

```json
{
  "subject": "英语",
  "context_fingerprint": "memory-context返回的指纹",
  "rationale": "Codex分析依据、局限与本轮调整理由",
  "references": ["https://aclanthology.org/P16-1174/"],
  "items": [{
    "knowledge_id": 1,
    "basis_attempt_ids": [1, 8],
    "half_life_days": 6.578813478960585,
    "kind": "prior",
    "confidence": "insufficient",
    "reason": "跨日证据不足，继承该点1天基础间隔，不改变排期"
  }]
}
```

items必须完整覆盖本次memory-context所选的点；basis_attempt_ids必须覆盖该点所有有效测试，包括错误和提示结果，不能选择性遗漏。JSON中的编号和参数仅为格式示例，正式提交必须使用本地实际记录。

论文来源、方法区别和离线资料见 [docs/research/MEMORY_RESEARCH.md](docs/research/MEMORY_RESEARCH.md)。
