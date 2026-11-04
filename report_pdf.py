"""Optional PDF renderer. Learning ledger remains Python standard-library only."""
import json
import os
import subprocess
import sys
import re
import math
from datetime import date, timedelta
from pathlib import Path
from subject_paths import subject_folder

from mastery import STATES as REPORT_CATEGORIES, summarize, apply_manual


def round_key(day,slot):
    return day,0 if slot.split(':')[0]=='morning' else 1


def history_category(history, window=10):
    return summarize(history, window)['status']


def collect(ledger, subject, through):
    end = date.fromisoformat(through)
    start = end - timedelta(days=55)
    # Keep source snapshots and legacy tests separate from the new counted rounds.
    rows = ledger.rows('''SELECT r.day,r.slot,r.task_id,r.knowledge_id,r.completed,r.subject,r.result,r.knowledge_name,r.feedback,r.transfer FROM review_items r
        WHERE COALESCE(r.subject,(SELECT subject FROM plans p JOIN tasks t ON t.plan_id=p.id WHERE t.id=r.task_id))=?
        AND r.day BETWEEN ? AND ? ORDER BY r.day,r.slot,r.task_id''', (subject,start.isoformat(),through))
    legacy = ledger.rows('''SELECT a.day,p.slot,a.knowledge_id,a.result,a.feedback FROM attempts a
        JOIN knowledge k ON k.id=a.knowledge_id JOIN tasks t ON t.id=a.task_id JOIN plans p ON p.id=t.plan_id
        WHERE k.subject=? AND a.day BETWEEN ? AND ? AND a.result NOT IN ('correction','unverified')
        AND NOT EXISTS(SELECT 1 FROM review_items r WHERE r.task_id=a.task_id AND r.day=a.day)''', (subject,start.isoformat(),through))
    sessions = {}
    for r in rows:
        if r['completed']:
            key=(r['day'],r['slot'])
            sessions.setdefault(key,{'day':key[0],'slot':key[1],'points':set()})['points'].add(r['knowledge_id'])
    for r in legacy:
        key=(r['day'],r['slot'].split(':')[0])
        sessions.setdefault(key,{'day':key[0],'slot':key[1],'points':set()})['points'].add(r['knowledge_id'])
    items=[]
    for s in sessions.values():
        s['points']=sorted(s['points']);s['point_count']=len(s['points'])
        items.append(s)
    items.sort(key=lambda s:(s['day'],s['slot']=='evening'))
    bins=[]
    for i in range(4):
        a=start+timedelta(days=14*i);b=a+timedelta(days=13)
        selected=[s for s in items if a.isoformat()<=s['day']<=b.isoformat()]
        bins.append({'label':f'{a:%m.%d}-{b:%m.%d}','start':a.isoformat(),'end':b.isoformat(),
                     'sessions':len(selected),'points':len({k for s in selected for k in s['points']}),
                     'point_visits':sum(s['point_count'] for s in selected)})
    tests=ledger.rows('''SELECT a.day,p.slot,a.task_id,a.knowledge_id,k.name,a.result,a.feedback
        FROM attempts a JOIN knowledge k ON k.id=a.knowledge_id JOIN tasks t ON t.id=a.task_id
        JOIN plans p ON p.id=t.plan_id WHERE k.subject=? AND a.day BETWEEN ? AND ?''',(subject,start.isoformat(),through))
    seen={(r['day'],r['task_id']) for r in tests}
    for r in rows:
        if r['completed'] and r.get('result') and (r['day'],r['task_id']) not in seen:
            tests.append({'day':r['day'],'slot':r['slot'],'task_id':r['task_id'],'knowledge_id':r['knowledge_id'],
                          'name':r.get('knowledge_name') or f"K{r['knowledge_id']:04d}",'result':r['result'],'feedback':r.get('feedback') or ''})
    errors={}
    for s in items:
        for r in tests:
            if r['day']!=s['day'] or r['slot'].split(':')[0]!=s['slot'] or r['result'] in ('correction','unverified'):
                continue
            if r['result'] in ('fail','partial'):
                item=errors.setdefault(r['knowledge_id'],{'id':r['knowledge_id'],'name':r['name'],'errors':0,'dates':set()})
                item['errors']+=1;item['dates'].add(r['day'])
    top=sorted(errors.values(),key=lambda r:(-r['errors'],r['id']))[:10]
    for r in top:r['dates']=sorted(r['dates'])
    series=[]
    by_round={(s['day'],s['slot']):s for s in items}
    for offset in range(56):
        day=(start+timedelta(days=offset)).isoformat()
        for slot in ('morning','evening'):
            s=by_round.get((day,slot))
            series.append(s or {'day':day,'slot':slot,'observed':False,'point_count':0})
    points=ledger.rows('SELECT id,name,status,next_due FROM knowledge WHERE subject=? ORDER BY next_due,id',(subject,))
    active=ledger.rows('SELECT id,name,created_on FROM knowledge WHERE subject=?',(subject,))
    retired=ledger.rows('SELECT * FROM retired_ids WHERE subject=?',(subject,))
    # Older retirements can only be attributed when a retained subject snapshot exists.
    known={r['id'] for r in retired}
    for r in ledger.rows('''SELECT d.id,d.deleted_on,MIN(r.day) created_on,MAX(r.subject) subject,
        MAX(r.knowledge_name) name FROM retired_ids d JOIN review_items r ON r.knowledge_id=d.id
        WHERE d.subject IS NULL AND r.subject=? GROUP BY d.id,d.deleted_on''',(subject,)):
        if r['id'] not in known:retired.append(r)
    history=ledger.rows('''SELECT a.id attempt_id,a.day,p.slot,a.task_id,a.knowledge_id,a.result,a.feedback,a.transfer,a.hint
        FROM attempts a JOIN knowledge k ON k.id=a.knowledge_id JOIN tasks t ON t.id=a.task_id
        JOIN plans p ON p.id=t.plan_id WHERE k.subject=? AND a.day<=?''',(subject,through))
    identifiers={(r['task_id'],r['day']) for r in history}
    for r in ledger.rows('SELECT * FROM review_items WHERE subject=? AND completed=1 AND result IS NOT NULL AND day<=?',(subject,through)):
        if (r['task_id'],r['day']) not in identifiers:history.append(r)
    history.sort(key=lambda r:(round_key(r['day'],r['slot']),r['task_id']))
    changes=ledger.rows('SELECT c.* FROM label_changes c JOIN knowledge k ON k.id=c.knowledge_id WHERE k.subject=? ORDER BY c.day,c.id',(subject,))
    universe={r['id']:r for r in active}
    # Legacy deleted tombstones are not archival records.
    def distribution(day,slot):
        key=round_key(day,slot);counts=dict.fromkeys(REPORT_CATEGORIES,0)
        for kid,k in universe.items():
            if (k.get('created_on') or '9999-12-31')>day:continue
            records=[r for r in history if r['knowledge_id']==kid and round_key(r['day'],r['slot'])<=key]
            relevant=[c for c in changes if c['knowledge_id']==kid and round_key(c['day'],c['slot'])<=key]
            state=summarize(records,ledger.config.get('accuracy_window',10))
            counts[apply_manual(state,records,relevant)['status']]+=1
        return counts
    for r in series:
        r['state_counts']=distribution(r['day'],r['slot']) if r.get('observed',True) else dict.fromkeys(REPORT_CATEGORIES,0)
    return {'subject':subject,'through':through,'start':start.isoformat(),'bins':bins,'sessions':items,'round_series':series,'top_errors':top,'knowledge':points,'label_changes':changes,
            'state_counts':distribution(through,'evening'),
            'notes':['最近56天分为4个连续14天区间；不是精确两个自然月。无记录区间计零。',
                     '同一日期的早/晚时段各为一轮；实际轮次按有效学习记录统计。',
                     '每个图表数据点是一轮早/晚复习；没有记录的轮次知识点数填0，不计入真实复习次数。',
                     '状态按截至该轮最近10次有效测试的正确率回放；未测试为等待，累计1至10次有效测试统一为十分生疏，第11次起低于70%为十分生疏，70%至不足100%为比较熟练，100%为初步掌握；间隔90天复测通过后归档；用户指定标签在生效期间优先。',
                     '错误次数以有效独立测试次数计，一次测试即使多处错误也只计一次；订正、缺交不计错。']}


def report_if_due(ledger, through):
    if date.fromisoformat(through).day not in (13,26):
        return {'status':'not_due','date':through}
    marker=ledger.root/'reports'/f'pdf-report-trigger-{through}.json'
    if marker.exists():
        saved=json.loads(marker.read_text(encoding='utf-8'))
        if saved.get('schema_version')==9 and saved.get('reports') and all(Path(p).is_file() for p in saved['reports']):
            return {'status':'already_generated',**saved}
    result=create_reports(ledger,through)
    if result['reports']:
        marker.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    return {'status':'generated' if result['reports'] else 'no_subjects',**result}


def create_reports(ledger, through, subjects=None):
    from learning import today
    if date.fromisoformat(through) > date.fromisoformat(today()):
        raise ValueError('不能生成未来日期的已完成学习报告')
    mapping={'英语':'English','数学':'Math','物理':'Physics','化学':'Chemistry','语文':'Chinese','生物':'Biology','历史':'History','地理':'Geography','政治':'Politics'}
    selected=subjects or sorted({s['subject'] for s in ledger.stats(through)} | {r['subject'] for r in ledger.rows('SELECT DISTINCT subject FROM review_items WHERE subject IS NOT NULL')})
    paths=[]
    for subject in selected:
        token=mapping.get(subject,subject)
        if any(c in token for c in '<>:"/\\|?*') or token in ('.','..'):
            raise ValueError('科目名称不能用作报告路径，请先配置安全名称')
        folder=subject_folder(ledger.root,subject,'reviewreport')
        folder.mkdir(parents=True,exist_ok=True)
        stem=through.replace('-','_')+'_'+token
        data=collect(ledger,subject,through)
        source=folder/(stem+'.json')
        target=folder/(stem+'.pdf')
        source.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
        python=sys.executable
        try:
            import reportlab  # noqa
        except ImportError:
            python=str(Path.home()/'.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe')
            if not Path(python).exists():
                raise ValueError('PDF渲染依赖不可用；请配置带reportlab的Python，统计JSON已保存')
        subprocess.run([python,str(Path(__file__).resolve()),str(source),str(target)],check=True)
        paths.append(str(target))
    return {'schema_version':9,'reports':paths,'through':through}


def render(source,target):
    from reportlab.pdfgen import canvas
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.lib.colors import HexColor
    font_name='LearningCJK'
    custom=os.environ.get('LEARNING_CJK_FONT')
    candidates=[Path(custom)] if custom else [Path('C:/Windows/Fonts/simsun.ttc'),Path('/System/Library/Fonts/Supplemental/Songti.ttc')]
    font=next((p for p in candidates if p.is_file()),None)
    if custom and font is None:
        raise ValueError('LEARNING_CJK_FONT 指向的中文字体不存在')
    if font:
        pdfmetrics.registerFont(TTFont('LearningCJK',str(font),subfontIndex=0))
    else:
        from reportlab.pdfbase.cidfonts import UnicodeCIDFont
        pdfmetrics.registerFont(UnicodeCIDFont('STSong-Light'))
        font_name='STSong-Light'
    data=json.loads(Path(source).read_text(encoding='utf-8'))
    c=canvas.Canvas(str(target),pagesize=(595.28,841.89))
    c.setTitle(data['subject']+'复习报告 '+data['through'])
    ink=HexColor('#29382E'); green=HexColor('#52755B'); muted=HexColor('#766D5D')
    def text(x,y,s,size=11,color=ink):
        c.setFillColor(color);c.setFont(font_name,size);c.drawString(x,y,str(s))
    def page(n,title,subtitle):
        c.setFillColor(HexColor('#F6EEDB'));c.rect(0,0,596,843,fill=1,stroke=0)
        text(42,794,'LEARNING JOURNAL / '+data['through'],10,muted)
        text(42,754,title,26)
        text(42,726,subtitle,10,muted)
        c.setStrokeColor(HexColor('#D9CDB5'));c.line(42,710,553,710)
        text(42,30,'个人学习复习助手  /  本地台账统计',9,muted);text(520,30,f'{n} / 3',10,muted)
    def wrapped(s,y,size=10,width=505):
        line=''
        for char in s:
            if pdfmetrics.stringWidth(line+char,font_name,size)>width:
                text(42,y,line,size);y-=17;line=''
            line+=char
        if line:text(42,y,line,size);y-=17
        return y
    page(1,data['subject']+' / 逐轮复习趋势',data['start']+' 至 '+data['through']+'  ·  每个数据点代表一轮早间/晚间复习')
    sessions=data['sessions']; series=data['round_series']
    text(42,676,f"实际复习 {len(sessions)} 轮   |   知识点复习 {sum(s['point_count'] for s in sessions)} 次",16)
    text(42,649,f"覆盖知识点 {len({k for r in sessions for k in r['points']})} 个（窗口内去重）",11,muted)
    def axis(y):
        for i in range(0,112,14):
            text(48+i*4.45,y-18,series[i]['day'][5:],8,muted)
    def grid(base,height,maximum,percentage=False):
        if percentage:
            step,ceiling=25,100
        else:
            step=1 if maximum<=5 else 2 if maximum<=10 else 5 if maximum<=25 else 10 if maximum<=50 else math.ceil(maximum/50)*10
            ceiling=max(step,math.ceil(maximum/step)*step)
        c.saveState()
        c.setStrokeColor(HexColor('#BBB5AA'));c.setLineWidth(.5);c.setDash(3,3)
        for value in range(0,ceiling+1,step):
            y=base+value/ceiling*height
            c.line(48,y,548,y)
            c.setFillColor(muted);c.setFont(font_name,8)
            c.drawRightString(42,y-2.5,f'{value}%' if percentage else str(value))
        c.restoreState()
        return ceiling
    def linechart(y,key,title):
        text(42,y,title,14)
        values=[r[key] for r in series if r[key] is not None]
        maximum=max(values+[1]);base=y-130
        maximum=grid(base,94,maximum)
        axis(base)
        for i,r in enumerate(series):
            x=48+i*4.45
            if not r[key]:
                continue
            value=r[key];height=value/maximum*94
            c.setFillColor(green)
            c.rect(x,base,2.9,height,fill=1,stroke=0)
    linechart(598,'point_count','每轮复习知识点数')
    coverage=set()
    coverage_series=[]
    for r in series:
        coverage.update(r.get('points',[]))
        coverage_series.append({**r,'coverage':len(coverage) if r.get('observed',True) else 0})
    original_series=series;series=coverage_series
    linechart(370,'coverage','累计覆盖知识点 / 去重')
    series=original_series
    wrapped('横轴依日期排列，每天早间、晚间各一个位置；未检索到轮次的知识点数为0。',135,10)
    c.showPage()
    page(2,'每轮知识点状态','按各轮结束时可追溯的状态统计；已归档项不计入比例')
    palette=dict(zip(REPORT_CATEGORIES[:4],('#B4B0A4','#B46954','#C49A53','#52755B')))
    x=42
    for name,color in palette.items():
        c.setFillColor(HexColor(color));c.rect(x,675,10,10,fill=1,stroke=0);text(x+16,675,name,10);x+=124
    text(42,631,'每轮未归档知识点的状态比例 / %',14)
    base=396;grid(base,190,100,percentage=True);axis(base)
    for i,r in enumerate(series):
        total=sum(r['state_counts'][name] for name in palette);y=base
        for name,color in palette.items():
            h=(r['state_counts'][name]/total*190) if total else 0
            if h:
                c.setFillColor(HexColor(color));c.rect(48+i*4.45,y,2.9,h,fill=1,stroke=0);y+=h
    text(42,600,'前四类合计100%；已归档项不进入分母，无复习轮次不画柱。',10,muted)
    y=338
    for note in ('累计1至10次有效测试统一为十分生疏；第11次起按最近10次正确率分类。',
                 '第11次起：低于70%为十分生疏；70%至不足100%为比较熟练。',
                 '100%为初步掌握；间隔90天新题无提示通过后归档并停止复习。'):
        y=wrapped(note,y,10);y-=12
    text(42,210,'当前知识点状态 / 快照',15)
    y=177
    for state in REPORT_CATEGORIES:
        text(42,y,state+'：',12)
        c.setFillColor(ink);c.setFont(font_name,12)
        c.drawRightString(230,y,str(data['state_counts'][state]))
        y-=24
    c.showPage()
    page(3,'错误高频知识点 TOP 10','最近56天内答错的有效测试次数，按频次排序')
    errors=data['top_errors'];maximum=max([r['errors'] for r in errors]+[1])
    cursor=689
    line_height=10
    label_width=72  # eight full-width Chinese characters at 9pt
    def name_layout(name):
        tokens=re.findall(r"[A-Za-z]+(?:['’-][A-Za-z]+)*[、,，]?|\s+|.",name)
        size=9.0
        while size>=3:
            lines=[];line='';fits=True
            for token in tokens:
                if pdfmetrics.stringWidth(token.strip(),font_name,size)>label_width+1e-6:
                    fits=False;break
                if pdfmetrics.stringWidth(line+token,font_name,size)>label_width+1e-6:
                    if line.strip():lines.append(line.strip())
                    line=token.lstrip()
                else:
                    line+=token
            if line.strip():lines.append(line.strip())
            leading=min(10,size*1.12)
            if fits and len(lines)*leading<=30:
                return lines,size,leading
            size=round(size-.25,2)
        raise ValueError('知识点名称过长，无法在固定72磅宽、30磅高区域完整展示，请提供报告简称')
    def centered_baseline(center,size):
        ascent,descent=pdfmetrics.getAscentDescent(font_name,size)
        return center-(ascent+descent)/2
    for i,r in enumerate(errors):
        lines,size,leading=name_layout(r['name'])
        center=cursor-15
        first_baseline=centered_baseline(center,size)+(len(lines)-1)*leading/2
        text(42,centered_baseline(center,9),f'No.{i+1}',9)
        for j,label in enumerate(lines):
            text(78,first_baseline-j*leading,label,size)
        c.setFillColor(HexColor('#B46954'))
        c.rect(168,center-1.5*line_height,r['errors']/maximum*326,3*line_height,fill=1,stroke=0)
        text(508,centered_baseline(center,9),f"{r['errors']}次",9)
        cursor-=40  # fixed 30pt bar + 10pt inter-bar gap
    if not errors:text(42,668,'此期间没有可计入的错误测试记录。',13)
    y=238;text(42,y,'统计说明',14);y-=25
    for note in data['notes']:
        y=wrapped('· '+note,y,8.5);y-=3
    c.save()


if __name__=='__main__':
    render(sys.argv[1],sys.argv[2])
