"""Initialize a fresh portable checkout without changing existing learning data."""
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
    for subject in ('英语','数学'):
        for kind in ('WeakPoints','reviewreport','AlreadyDone'):
            subject_folder(root,subject,kind).mkdir(parents=True,exist_ok=True)
    subprocess.run([sys.executable,str(root/'learning.py'),'init'],cwd=root,check=True)
    print('初始化完成。学习记录放入 subject/对应学科/学科WeakPoints；在此项目的 Codex 聊天开始复习。')


if __name__=='__main__':
    main()
