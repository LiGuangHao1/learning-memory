# 在其他设备恢复学习记录

## 只安装程序

下载或克隆仓库后，在项目目录执行 `python setup_learning.py`。这会创建空台账和学科目录，不会带入原设备的学习历史。macOS/Linux按实际环境使用python3。核心无需额外Python包；PDF另装requirements-pdf.txt。

## 连同学习历史一起迁移

1. 在旧设备完成或妥善暂存当前轮次后，执行 `python learning.py backup`。ZIP包含一致的数据库快照、学习原文、题卷、报告、work暂存、学科文件和操作规则。
2. 通过个人安全渠道复制ZIP。它含原答和私人学习记录，不要作为GitHub代码提交。
3. 在新设备新建空目录，解压备份；不要覆盖唯一的现有台账。安装Python3.11+，在该目录运行：

```sh
python learning.py relocate-project-paths
python learning.py relocate-subject-paths
python setup_learning.py
python learning.py stats
python learning.py scan
```

`relocate-project-paths`为新的磁盘路径建立来源别名并转换归档路径分隔符，保留旧来源历史；`relocate-subject-paths`处理旧版本的根目录学科布局。新路径仍能检测同文件内容变更，相同指纹不会重复累计。

4. 对照旧设备的科目和知识点数量确认恢复结果，再在Codex中打开新项目。新聊天先读AGENTS.md，恢复对应日期、时段的会话；work中的旧绝对路径以当前项目内相对位置为准，不照抄旧机器路径。跨自然日继续时按实际学习日期处理，不能伪造旧日期。
5. 原设备备份保留，确认恢复完成前不删除。日后代码更新只更新受Git管理的程序与规则，本地数据不进入Git。

## 设备与依赖

- 核心要求Python3.11+，其SQLite版本至少3.35；初始化脚本会检查。
- PDF可选：`python -m pip install -r requirements-pdf.txt`。Windows宋体或本机中文字体优先，无对应系统字体时使用内置中文PDF字体。
- `LEARNING_CJK_FONT`可指定本机中文TTF/TTC字体。不复制无授权的商业字体。
- 所有学习日期和早晚判断固定Asia/Shanghai，不依赖设备当前时区。
- 本地锁只协调同一目录内的命令，不解决跨设备同步。请按备份交接使用，不合并两个独立修改的数据库。

## 更新代码

若使用Git克隆，先备份学习数据，再执行 `git pull --ff-only`，然后 `python setup_learning.py` 与 `python learning.py stats`。本地规则若自行修改，先提交或保留副本，不强制覆盖。备份不会自动包含Git凭据或`.git`目录。

## 记忆曲线与参考资料

记忆参数存于SQLite及subject/对应学科/学科MemoryModel，方法与来源存于MEMORY_POLICY.md和docs/research。它们随私密备份迁移；恢复后由Codex读取规则继续分析，不需要本地训练器。原论文PDF仅本地参考，不提交公共Git仓库。
