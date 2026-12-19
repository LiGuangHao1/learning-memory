"""Initialize a fresh portable checkout without changing existing learning data."""
import json
import sqlite3
import subprocess
import sys
from pathlib import Path


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    if sys.version_info < (3, 11):
        raise SystemExit('需要 Python 3.11 或更新版本。')
    if sqlite3.sqlite_version_info < (3, 35, 0):
        raise SystemExit('需要 SQLite 3.35 或更新版本，请升级 Python 自带的 SQLite。')
    root=Path(__file__).resolve().parent
    from subject_paths import subject_folder
    from review_runtime import independent_subject
    config = json.loads((root/'config.json').read_text(encoding='utf-8'))
    focus = independent_subject(config)
    for subject in dict.fromkeys(('英语', '数学', focus)):
        for kind in ('WeakPoints','reviewreport','AlreadyDone'):
            subject_folder(root,subject,kind).mkdir(parents=True,exist_ok=True)
    logs=subject_folder(root,focus,'WeakPoints').parent/'学习日志'
    logs.mkdir(exist_ok=True)
    subprocess.run([sys.executable,str(root/'learning.py'),'init'],cwd=root,check=True)
    print(f'初始化完成。独立复习学科的原始日志和附图放入 {logs.relative_to(root)}。其他学习收件沿用对应学科的 WeakPoints 目录。')


if __name__=='__main__':
    main()
