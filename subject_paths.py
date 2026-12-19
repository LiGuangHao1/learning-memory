"""Shared per-subject storage paths; folder names never diagnose subject identity."""
SUBJECT_TOKENS={'英语':'English','数学':'Math','物理':'Physics','化学':'Chemistry','语文':'Chinese','生物':'Biology','历史':'History','地理':'Geography','政治':'Politics','专题学科':'Focus','电气工程':'ElectricalEngineering'}


def subject_folder(root, subject, kind):
    token=SUBJECT_TOKENS.get(subject,subject)
    if not isinstance(token,str) or not token.strip() or any(c in token for c in '<>:"/\\|?*') or token in ('.','..'):
        raise ValueError('科目名称不能用作文件夹名称')
    if kind not in ('WeakPoints','reviewreport','AlreadyDone'):
        raise ValueError('未知学科文件类型')
    parent=(root/'subject'/token).resolve()
    if not parent.is_relative_to(root.resolve()):
        raise ValueError('学科目录必须位于项目内')
    return parent/(token+kind)


def intake_folders(root):
    folders=[root/'inbox',root/'EnglishWeakPoints']  # legacy inbox remains readable
    folders += [p for p in (root/'subject').glob('*/*WeakPoints') if p.is_dir() and p.name==p.parent.name+'WeakPoints']
    return sorted(set(p.resolve() for p in folders if p.resolve().is_relative_to(root.resolve())))
