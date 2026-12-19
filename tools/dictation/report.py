"""Build an offline dictation report from the original TXT and a reviewed JSON plan."""
import argparse
import difflib
import json
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone
import webbrowser
from html import escape, unescape
from pathlib import Path

from enhance import enhance

TOKEN = re.compile(r"[^\W_]+(?:['‘’][^\W_]+)*|[^\s]", re.UNICODE)
APOSTROPHES = str.maketrans("‘’", "''")
ROLES = {"para", "salutation", "closing", "signature", "notice-title", "notice-date"}


CONTRACTIONS = {"I'm": 'I am', "you're": 'you are', "we're": 'we are', "they're": 'they are', "I've": 'I have', "you've": 'you have', "we've": 'we have', "they've": 'they have', "I'll": 'I will', "you'll": 'you will', "he'll": 'he will', "she'll": 'she will', "it'll": 'it will', "we'll": 'we will', "they'll": 'they will', "isn't": 'is not', "aren't": 'are not', "wasn't": 'was not', "weren't": 'were not', "haven't": 'have not', "hasn't": 'has not', "hadn't": 'had not', "don't": 'do not', "doesn't": 'does not', "didn't": 'did not', "won't": 'will not', "can't": 'cannot', "couldn't": 'could not', "shouldn't": 'should not', "wouldn't": 'would not', "mustn't": 'must not', "needn't": 'need not', "let's": 'let us'}


def expanded(text, approved=None):
    text = text.translate(APOSTROPHES)
    mapping = dict(CONTRACTIONS)
    mapping.update(approved or {})
    def replace(match):
        word = match.group()
        if word in mapping:
            return mapping[word]
        lower = word.lower()
        if lower in mapping:
            value = mapping[lower]
            return value[:1].upper() + value[1:] if word[:1].isupper() else value
        return word
    return re.sub(r"[A-Za-z]+(?:'[A-Za-z]+)+", replace, text)


def marked(original, target, differences, approved=None):
    left, right = [list(TOKEN.finditer(s)) for s in (original, target)]
    def keys(matches):
        return [m.group().translate(APOSTROPHES) for m in matches]
    def span(text, matches, start, end):
        return text[matches[start].start():matches[end - 1].end()] if start < end else ""
    parts = []
    previous = 0
    for tag, a, b, c, d in difflib.SequenceMatcher(None, keys(left), keys(right), autojunk=False).get_opcodes():
        old = span(original, left, a, b)
        new = span(target, right, c, d)
        if c < d:
            parts.append(escape(target[previous:right[c].start()]))
            previous = right[d - 1].end()
        if tag == "equal" or (old and new and expanded(old, approved) == expanded(new, approved)):
            parts.append(escape(old))
            continue
        differences.append((old, new))
        if old:
            parts.append(f"<del>{escape(old)}</del>")
        if new:
            parts.append(f'<span class="fix" data-original="{escape(old or "（漏写）")}">√[{escape(new)}]</span>')
    markup = "".join(parts)
    fix = r'<span class="fix" data-original="[^"]*">√\[([\s\S]*?)\]</span>'
    accepted = re.sub(fix, r"\1", re.sub(r"<del>[\s\S]*?</del>", "", markup))
    initial = re.sub(fix, "", markup).replace("<del>", "").replace("</del>", "")
    # Diff markup may join formerly separated tokens at a deletion boundary.
    # Check character coverage independently of line wrapping and layout spaces.
    def content(text):
        return "".join(text.translate(APOSTROPHES).split())
    if content(unescape(initial)) != content(original) or content(expanded(unescape(accepted), approved)) != content(expanded(target, approved)):
        raise ValueError("差异标记无法还原原稿或范文")
    return markup


def build(source, plan, template, inspect):
    lines = source.read_text(encoding="utf-8-sig").splitlines()
    cursor = 0
    differences = []
    paragraphs = []
    for role, end, target in plan["paragraphs"]:
        if role not in ROLES or type(end) is not int or not cursor <= end <= len(lines):
            raise ValueError(f"段落类型或结束行无效：{role}, {end}")
        original = " ".join(" ".join(lines[cursor:end]).split())
        cursor = end
        style = {"notice-title": "text-align:center;font-weight:bold", "notice-date": "text-align:right"}.get(role, "")
        paragraphs.append(f'<p class="{role}" style="{style}">{marked(original, target, differences, plan.get("contraction_equivalences"))}</p>')
    if any(line.strip() for line in lines[cursor:]):
        raise ValueError("尚有原稿行未处理")
    if inspect:
        return json.dumps(list(enumerate(differences, 1)), ensure_ascii=False, indent=2)
    notes = plan["notes"]
    if len(notes) != len(differences):
        raise ValueError(f"需要逐段解释 {len(differences)} 处差异，可用 --inspect 核对")
    def row(values, tag="td"):
        return "<tr>" + "".join(f"<{tag}>{escape(str(v))}</{tag}>" for v in values) + "</tr>"
    def explanation(s):
        if not isinstance(s, str) or not s.strip():
            raise ValueError("缺少解释")
        return re.sub(r"\*\*(.+?)\*\*", r"<strong><em>\1</em></strong>", escape(s))
    sections = [f"<h1>{escape(source.stem)}｜默写批改</h1><h2>1. 完整修改版</h2><div class=\"letter\">",
                *paragraphs, "</div><h2>2. 格式核对</h2><table>", row(("项目","结果","说明"), "th")]
    if not plan["format"]:
        raise ValueError("缺少文体格式核对")
    for item, result, reason in plan["format"]:
        if not all(str(v).strip() for v in (item, result, reason)):
            raise ValueError("格式核对不完整")
        sections.append(row((item, result, reason)))
    sections.extend(["</table><h2>3. 错误汇总表</h2><table>", row(("序号","我的错误答案","正确形式","错误原因"), "th")])
    count = 0
    for (old, new), note in zip(differences, notes):
        entries = [(old, new, note)] if isinstance(note, str) else note
        if not entries:
            raise ValueError("每个差异都需要说明")
        # One summary row per body correction, even when it has several causes.
        reasons = []
        for before, after, why in entries:
            detail = explanation(why)
            if not isinstance(note, str):
                detail = escape((before or "（漏写）") + " → " + (after or "（删去）")) + "：" + detail
            reasons.append(detail)
        if new:
            count += 1
            number = count
        else:
            # Deletion-only spans have no editable slot in chapters 1 and 2.
            number = "—"
            reasons.insert(0, "仅删除项，无填写空；按正文出现位置列出。")
        sections.append(row((number, old or "（漏写）", new or "（删去）"))[:-5]
                        + "<td>" + "<br>".join(reasons) + "</td></tr>")
    sections.append("</table><h2>4. 重点复习建议</h2><ul>")
    if len(plan["tips"]) > 5 or (differences and not plan["tips"]):
        raise ValueError("请按实际差异提供最多五条建议")
    sections.extend("<li>" + explanation(s) + "</li>" for s in plan["tips"])
    head = template.read_text(encoding="utf-8-sig").split("<body>", 1)
    if len(head) != 2 or "</style>" not in head[0]:
        raise ValueError("模板缺少预期的正文入口或样式")
    header = re.sub(r"<title>.*?</title>", lambda _: f"<title>{escape(source.stem)}｜默写批改</title>", head[0])
    sections[0] = sections[0].replace('<div class="letter">', '<div class="letter" data-contractions="' + escape(json.dumps(plan.get("contraction_equivalences", {})), quote=True) + '">')
    report = enhance(header + "<body>" + "".join(sections) + "</ul></body></html>")
    if report.count("<h2>") != 5 or report.count('id="practice-rows"') != 1:
        raise ValueError("交互报告结构验证失败")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("plan", type=Path)
    parser.add_argument("--inspect", action="store_true")
    parser.add_argument("--check", action="store_true", help="仅验证，不保存或打开")
    args = parser.parse_args()
    base = args.source.resolve().parent.parent
    template = base / "MaterialsForCorreting/经典范文070_默写批改.html"
    report = build(args.source, json.loads(args.plan.read_text(encoding="utf-8-sig")), template, args.inspect)
    if args.inspect or args.check:
        print(report if args.inspect else "验证通过")
        return
    modified_date = datetime.now(timezone(timedelta(hours=8))).strftime("%y%m%d")
    dest = base / "DictationCorrect" / f"{modified_date}_{args.source.stem}_DictationCorrect.html"
    dest.parent.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as stream:
        tmp = Path(stream.name)
    try:
        tmp.write_text(report, encoding="utf-8")
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)
    print(dest)
    if not webbrowser.open(dest.as_uri()):
        print("请使用报告链接手动打开。")


if __name__ == "__main__":
    main()
