# 记忆曲线建模参考资料

核对日期：2026-11-04。原论文、作者维护的算法文档优先；下面的方法取舍由本项目制定，不把研究中的群体效果当成个人保证。

## 1. 半衰期回归 HLR

Burr Settles、Brendan Meeder，2016，A Trainable Spaced Repetition Model for Language Learning，ACL，1848–1858。DOI：10.18653/v1/P16-1174。

- 论文页：https://aclanthology.org/P16-1174/
- 原始PDF：https://aclanthology.org/P16-1174.pdf
- 本地离线副本（若下载成功）：P16-1174.pdf。PDF不加入Git，属于本地参考资料。

论文使用P(t)=2^(-t/h)描述提取概率，h代表半衰期，并根据学习记录估计h。其参数学习、特征、目标函数及大规模实验不等同于本项目。我们仅借用可解释的曲线形式；参数选择由Codex分析，初版并未实现或复现论文的训练算法，也不能把论文效果比例套在本用户上。

## 2. FSRS / DSR

作者维护的算法说明：https://github.com/open-spaced-repetition/awesome-fsrs/wiki/The-Algorithm 。旧入口https://github.com/open-spaced-repetition/fsrs4anki/wiki/The-Algorithm已迁移。

FSRS区分难度、记忆稳定性与随间隔变化的提取概率，可按目标保留率计算间隔，算法版本之间的公式与参数有所变化。本项目参考“状态与概率分离、用目标回忆率安排”的思路，未实现FSRS，不采用来历不明的默认参数，不称为官方FSRS。

## 3. 间隔优化研究

Behzad Tabibian等，2019，Enhancing human learning via spaced repetition optimization，PNAS。论文：https://www.pnas.org/doi/10.1073/pnas.1815156116 ，DOI：10.1073/pnas.1815156116。

该研究讨论利用回忆事件调整复习安排，也指出短时密集练习与长期记忆并非简单等价。因此本系统将订正与独立复测分开，对无小时级时间信息的同日测试不推断跨日遗忘速度。本项目没有复现其最优控制算法。

## 本项目的选择与局限

采用最简单的半衰期曲线以保持可解释性。Codex在对话中承担分析、估计和比较；本地只留原始事实、估计参数、证据与修改审计，执行校验及封闭形式的概率/日期计算。没有后台云计算任务，也不调用额外付费API。

默认目标90%、至少3条跨日观察与7天跨度、间隔1—60天、单次0.5—2倍约束均为工程选项，不是研究证明的最优个人设置。题目难度、变式、提示、睡眠和课程变化可能影响观察；少量数据不能识别真实遗忘机制。暂定曲线需要以后测试验证，不能作为“完全掌握”的依据。

完整执行口径见项目根目录MEMORY_POLICY.md。
