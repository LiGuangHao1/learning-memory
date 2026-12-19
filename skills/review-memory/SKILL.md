---
name: review-memory
description: 每轮复习结束且成绩入账后，由Codex分析该轮相关知识点的记忆曲线，提交可审计参数；本地只存储校验和简单计算，不运行训练。
---

# 轮末Codex记忆曲线分析

先读项目根目录MEMORY_POLICY.md；首次采用或方法变更再读docs/research/MEMORY_RESEARCH.md。本技能只在用户明确结束且grade成功后执行，演示练习和轮内交卷不写正式曲线。

从grade返回的memory_update_required按科目及knowledge_ids读取memory-context --subject 科目 --id 编号列表，不全量读取其他科目或Markdown。若grade中有已入账部分和待澄清部分，只分析确认部分，歧义不计成功或失败。上下文可从本地恢复，不依赖旧聊天记忆。

由当前Codex对话分析时间间隔、无提示成功/错误、提示依赖、题目范围和稳定性；复杂分析不委托给本地训练程序。输出参数、完整依据编号、reason及来源到唯一work/memory-UUID.json。先验和个性化估计必须分开；少于3次跨日复测或不足7天只能提交透明先验，不声称已获得可靠个人参数。默认目标90%，阈值是排期偏好，不是记忆保证。

运行memory-apply提交，再memory-status核对。记录有变化则重新取context，不能修改指纹强行写入；参数或证据不合法则修正方案，不绕过校验。成绩成功但建模失败时分别说明，保留JSON重试。最后才按新排期准备next-review包，不提前占用未来配额。

本地只校验、计算P(t)和日期、保存与导出图表，不运行拟合、优化、参数搜索、额外模型API或后台服务。论文和方法可以本地保存。曲线结果写SQLite和学科MemoryModel目录，不提交公共Git仓库。每轮结束最多简短说明此次是否有足够依据调整，不在每题反馈中播报预测概率。
