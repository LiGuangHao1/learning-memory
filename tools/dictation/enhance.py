from pathlib import Path
import re
def enhance(source):
    if 'id="practice-rows"' in source:
        return source
    folder = Path(__file__).parent
    css = (folder / "practice.css").read_text(encoding="utf-8-sig")
    js = (folder / "practice.js").read_text(encoding="utf-8-sig")
    source = source.replace("</style>", css + "\n</style>", 1)
    source = source.replace("<h2>4.", "<h2>5.").replace("<h2>3.", "<h2>4.")
    panel = """<div class="practice-actions"><button type="button" id="collect-answers">填入订正表</button><button type="button" id="toggle-masks" aria-label="显示全部答案" title="显示全部答案">👁</button></div>
<p class="note">操作：点击✎开始订正，点击✓结束输入；回车提交当前空并编辑下一空。填写后宽度按实际文字收缩。点击遮块只显示或隐藏标准答案；点击已填写的文字可查看标准答案，再点✎可继续编辑。右下眼睛切换全部答案，填完后点击“填入订正表”。中英文标点、全角半角符号及直弯引号按等价判定；单词拼写、大小写和词间空格仍须一致。输入仅保留在当前页面，刷新会丢失。</p>
<h2>3. 自主订正对照表</h2><p id="practice-status" role="status"></p><table class="practice-table"><thead><tr><th class="correction-number-heading">序号</th><th>自主订正</th><th>首次错误</th><th>正确答案</th><th>订后对错</th></tr></thead><tbody id="practice-rows"></tbody></table>"""
    source = source.replace("<h2>4. 错误汇总表</h2>", panel + "<h2>4. 错误汇总表</h2>", 1)
    source = source.replace('<h2>4. 错误汇总表</h2><table>', '<h2>4. 错误汇总表</h2><table class="error-summary">')
    source = source.replace('<h2>5. 重点复习建议</h2><ul>', '<h2>5. 重点复习建议</h2><ul class="review-tips">')
    def decorate_result(match):
        text = match.group(1)
        if 'class="format-' in text:
            return match.group(0)
        if text.strip() == '不适用':
            return match.group(0)
        if text.strip().startswith('符合'):
            kind, icon = 'pass', '√'
        elif text.strip().startswith(('不确定', '无法确认', '待确认')):
            kind, icon = 'unknown', 'O'
        else:
            kind, icon = 'fail', '×'
        return '<td class="format-' + kind + '">' + icon + ' ' + text + '</td>'
    start = source.index('<h2>2. 格式核对</h2>')
    end = source.index('<div class="practice-actions">', start)
    section = source[start:end]
    section = re.sub(r'(<tr><td>[\s\S]*?</td>)<td>([\s\S]*?)</td>', lambda m: m.group(1) + decorate_result(re.match(r'<td>([\s\S]*)</td>', '<td>' + m.group(2) + '</td>')), section)
    source = source[:start] + section + source[end:]
    def body_frame(match):
        attrs, content = match.groups()
        blocks = re.findall(r'<p\b[^>]*>[\s\S]*?</p>', content)
        indices = [i for i, block in enumerate(blocks) if 'class="para"' in block]
        if not indices:
            return match.group(0)
        first, last = indices[0], indices[-1] + 1
        def group(items, classes):
            return '<div class="' + classes + '"' + attrs + '>' + ''.join(items) + '</div>' if items else ''
        return (group(blocks[:first], 'letter')
                + '<div class="letter-anchor" aria-hidden="true"></div>'
                + group(blocks[first:last], 'letter letter-body')
                + group(blocks[last:], 'letter'))
    source = re.sub(r'<div class="letter"([^>]*)>([\s\S]*?)</div>', body_frame, source, count=1)
    return source.replace("</body>", "<script>" + js + "</script></body>", 1)
if __name__ == "__main__":
    import sys
    p = Path(sys.argv[1])
    content = enhance(p.read_text(encoding="utf-8-sig"))
    p.write_text(content, encoding="utf-8")
    print(p)
    import webbrowser
    if not webbrowser.open(p.resolve().as_uri()):
        print("自动打开失败，请使用输出文件链接手动打开。", file=sys.stderr)
