"""Persist Codex-authored curve proposals; no local training or parameter search."""
import json
import math
from datetime import date,timedelta
from html import escape

from mastery import STATES, VALID_RESULTS, summarize
from memory_model import settings,summarize_history,fingerprint,recall,half_life,interval_for,VERSION
from subject_paths import SUBJECT_TOKENS


def require(condition,message):
    if not condition:raise ValueError(message)


def context(ledger,subject,day,kids=None):
    cfg=settings(ledger.config)
    rows=ledger.rows('SELECT * FROM knowledge WHERE subject=? ORDER BY id',(subject,))
    require(rows,'未找到该科目')
    if kids is not None:
        require(len(kids)==len(set(kids)) and set(kids)<={k['id'] for k in rows},'知识点不存在或跨科目')
        rows=[k for k in rows if k['id'] in kids]
    facts=[];items=[]
    for k in rows:
        history=ledger.rows('SELECT id,knowledge_id,day,result,hint,transfer FROM attempts WHERE knowledge_id=? ORDER BY day,id',(k['id'],))
        labels=ledger.rows('SELECT * FROM label_changes WHERE knowledge_id=? ORDER BY day,id',(k['id'],))
        knowledge={key:k[key] for key in ('id','subject','name','chapter','created_on')}
        item_facts={'knowledge':knowledge,'attempts':history,'labels':labels}
        facts.append(item_facts)
        summary=summarize_history(history)
        baseline=summarize(history,ledger.config.get('accuracy_window',10),ledger.config['intervals_days'],k['created_on'])
        previous=ledger.one('SELECT state_json FROM memory_states WHERE knowledge_id=?',(k['id'],))
        items.append({'knowledge_id':k['id'],'name':k['name'],'status':k['status'],'label_source':k['label_source'],
                      'next_due':k['next_due'],'current_interval':k['interval_days'],
                      'baseline_interval':baseline['interval_days'],
                      'baseline_half_life':half_life(baseline['interval_days']) if summary['valid_tests'] else None,
                      'summary':summary,'history':history,'label_changes':labels,
                      'evidence_hash':fingerprint(item_facts,{**cfg,'intervals':ledger.config['intervals_days']}),
                      'previous_estimate':json.loads(previous['state_json']) if previous else None})
    return {'subject':subject,'as_of':day,'version':VERSION,'settings':cfg,
            'context_fingerprint':fingerprint(facts,{**cfg,'intervals':ledger.config['intervals_days']}),
            'knowledge':items,'instruction':'由Codex对话分析后提交memory-apply；本地没有自动训练器。'}


def apply(ledger,payload,day):
    subject=payload.get('subject')
    proposals=payload.get('items');require(isinstance(proposals,list) and proposals,'需要逐知识点曲线参数')
    require(all(isinstance(p,dict) and type(p.get('knowledge_id')) is int for p in proposals),'知识点编号必须为整数')
    ctx=context(ledger,subject,day,[p['knowledge_id'] for p in proposals]);cfg=ctx['settings']
    require(cfg['enabled'],'记忆曲线功能已停用')
    require(payload.get('context_fingerprint')==ctx['context_fingerprint'],'记录或配置已变化，重新读取memory-context再分析')
    require(isinstance(payload.get('rationale'),str) and payload['rationale'].strip(),'需要Codex的建模依据')
    require(isinstance(payload.get('references'),list) and payload['references'] and all(isinstance(r,str) and r.startswith('https://') for r in payload['references']),'需要可追溯论文或方法来源')
    proposals=payload.get('items');require(isinstance(proposals,list) and proposals,'需要逐知识点曲线参数')
    require(all(isinstance(p,dict) and type(p.get('knowledge_id')) is int for p in proposals),'知识点编号必须为整数')
    require(len({p['knowledge_id'] for p in proposals})==len(proposals),'同一知识点不得重复提交')
    digest=fingerprint(payload,{})
    old=ledger.one('SELECT * FROM memory_models WHERE subject=?',(subject,))
    if old and json.loads(old['model_json']).get('submission_hash')==digest:
        return {'status':'unchanged','subject':subject,'message':'同一曲线方案已经保存，不重复调整排期'}
    available={p['knowledge_id']:p for p in ctx['knowledge']};states=[];changes=[]
    for proposal in proposals:
        kid=proposal['knowledge_id'];require(kid in available,'知识点不存在或不属于该科目')
        item=available[kid];summary=item['summary'];h=proposal.get('half_life_days');kind=proposal.get('kind')
        require(kind in ('prior','personalized'),'kind须为prior或personalized')
        require(proposal.get('confidence')==('insufficient' if kind=='prior' else 'provisional'),'不得将先验或少量样本声明为精确个人曲线')
        require(isinstance(proposal.get('reason'),str) and proposal['reason'].strip(),'需要该知识点的估计依据')
        basis=proposal.get('basis_attempt_ids')
        require(isinstance(basis,list) and all(type(a) is int for a in basis) and len(basis)==len(set(basis)) and set(basis)==set(summary['valid_attempt_ids']),'证据须覆盖本知识点全部有效测试，不能引用他科或选择性遗漏')
        if not summary['valid_tests']:
            require(kind=='prior' and h is None,'未测试知识点的半衰期须为未知')
        else:
            require(type(h) in (int,float) and math.isfinite(h) and .25<=h<=36500,'半衰期须为有限正数，单位为天')
            if kind=='prior':require(math.isclose(h,item['baseline_half_life'],rel_tol=1e-6),'数据不足时须采用可核验基础曲线，不得伪造个人参数')
            else:
                require(summary['delayed_count']>=cfg['min_delayed_tests'] and summary['observed_span_days']>=cfg['min_observed_span_days'],'跨日复测或跨度不足，先使用prior基础曲线')
        state={'knowledge_id':kid,'name':item['name'],'status':item['status'],'as_of':day,
               'last_test_day':summary['last_test_day'],'half_life_days':h,'kind':kind,'confidence':proposal['confidence'],
               'target_retention':cfg['target_retention'],'basis_attempt_ids':basis,'reason':proposal['reason'],
               'source':'codex_conversation','evidence_hash':item['evidence_hash'],
               'scheduled_interval':item['current_interval'],'scheduled_due':item['next_due'],
               'schedule_reason':'prior_fixed_intervals','last_attempt_id':basis[-1] if basis else None,
               'curve':[{'days':t,'recall':recall(t,h)} for t in (0,1,3,7,14,30,60,90)] if h else []}
        if item['status']==STATES[4]:state['schedule_reason']='archived_no_review'
        elif item['label_source']=='user':state['schedule_reason']='manual_label_priority'
        elif item['status']==STATES[3]:state['schedule_reason']='mastery_90_day_confirmation'
        elif not summary['last_result']:state['schedule_reason']='new_diagnostic'
        elif summary['last_result']['result']!='independent_pass' or summary['last_result']['hint']:
            state['schedule_reason']='error_or_hint_next_day'
        elif kind=='personalized':
            raw=interval_for(h,cfg['target_retention']);base=max(1,item['baseline_interval'])
            lower=max(cfg['min_interval_days'],int(math.ceil(base*cfg['min_factor'])))
            upper=min(cfg['max_interval_days'],max(1,int(math.floor(base*cfg['max_factor']))))
            horizon=max(3,2*max([r['gap_days'] for r in summary['delayed_tests']]+[0]))
            upper=max(cfg['min_interval_days'],min(upper,horizon))
            lower=min(lower,upper)
            interval=max(lower,min(upper,int(math.floor(raw+1e-9))))
            previous=item['previous_estimate']
            if previous and previous['kind']=='personalized' and previous['last_test_day']==summary['last_test_day']:
                interval=min(interval,previous['scheduled_interval'])
            due=(date.fromisoformat(summary['last_test_day'])+timedelta(days=interval)).isoformat()
            state['schedule_reason']='codex_personalized_curve'
            if due>item['next_due'] and item['next_due']<=day and summary['last_test_day']!=day:
                due=item['next_due'];interval=item['current_interval'];state['schedule_reason']='overdue_preserved'
            state.update({'unconstrained_interval':raw,'scheduled_interval':interval,'scheduled_due':due,
                          'predicted_recall_at_scheduled_interval':recall(interval,h)})
            if interval!=item['current_interval'] or due!=item['next_due']:
                changes.append({'knowledge_id':kid,'before':item['next_due'],'after':due,'reason':state['schedule_reason']})
        states.append(state)
    # The caller's transaction makes a multi-item submission all-or-nothing.
    for state in states:
        ledger.db.execute('INSERT OR REPLACE INTO memory_states(knowledge_id,subject,updated_on,state_json) VALUES(?,?,?,?)',(state['knowledge_id'],subject,day,json.dumps(state,ensure_ascii=False)))
        ledger.db.execute('UPDATE knowledge SET interval_days=?,next_due=? WHERE id=?',(state['scheduled_interval'],state['scheduled_due'],state['knowledge_id']))
    model={'subject':subject,'version':VERSION,'source':'codex_conversation','updated_on':day,
           'target_retention':cfg['target_retention'],'history_hash':ctx['context_fingerprint'],'submission_hash':digest,
           'rationale':payload['rationale'],'references':payload['references'],
           'status':'provisional_personalization' if any(s['kind']=='personalized' for s in states) else 'prior_only',
           'valid_tests':sum(p['summary']['valid_tests'] for p in ctx['knowledge']),
           'samples':sum(p['summary']['delayed_count'] for p in ctx['knowledge']),
           'items':len(states),'scope_knowledge_ids':[s['knowledge_id'] for s in states]}
    ledger.db.execute('INSERT OR REPLACE INTO memory_models(subject,updated_on,history_hash,model_json) VALUES(?,?,?,?)',(subject,day,ctx['context_fingerprint'],json.dumps(model,ensure_ascii=False)))
    ledger.audit('memory_apply',{'before_model':json.loads(old['model_json']) if old else None,'model':model,'submitted':payload,'schedule_changes':changes})
    return {'status':'saved','subject':subject,'curve_count':len(states),'model_status':model['status'],'schedule_changes':changes}


def status(ledger,day,subject=None,kid=None):
    if kid is not None and not subject:raise ValueError('查看知识点曲线须同时指定科目')
    clause=' WHERE subject=?' if subject else '';args=(subject,) if subject else ()
    models=[]
    for row in ledger.rows('SELECT * FROM memory_models'+clause+' ORDER BY subject',args):
        model=json.loads(row['model_json'])
        model['needs_codex_update']=model['history_hash']!=context(ledger,row['subject'],day,model['scope_knowledge_ids'])['context_fingerprint']
        models.append(model)
    if kid is None:return {'as_of':day,'enabled':settings(ledger.config)['enabled'],'subjects':models}
    row=ledger.one('SELECT * FROM memory_states WHERE subject=? AND knowledge_id=?',(subject,kid))
    if not row:raise ValueError('知识点不存在或尚无已保存曲线')
    state=json.loads(row['state_json']);state['as_of']=day
    point=next(p for p in context(ledger,subject,day,[kid])['knowledge'] if p['knowledge_id']==kid)
    state['needs_codex_update']=state['evidence_hash']!=point['evidence_hash']
    state['current_due']=point['next_due']
    state['current_status']=point['status']
    if state['needs_codex_update']:state['note']='依据已变化，待Codex重新分析；不据此声明当前已掌握。'
    h=state['half_life_days']
    elapsed=max(0,(date.fromisoformat(day)-date.fromisoformat(state['last_test_day'])).days) if h else None
    state['recall_probability']=recall(elapsed,h) if h else None
    return state


def export(ledger,subjects):
    paths=[]
    for subject in subjects:
        row=ledger.one('SELECT model_json FROM memory_models WHERE subject=?',(subject,))
        if not row:continue
        model=json.loads(row['model_json'])
        token=SUBJECT_TOKENS.get(subject,subject)
        if not token or any(c in token for c in '<>:"/\\|?*') or token in ('.','..'):raise ValueError('无效科目目录')
        folder=(ledger.root/'subject'/token/(token+'MemoryModel')).resolve()
        if not folder.is_relative_to(ledger.root.resolve()):raise ValueError('曲线目录超出项目')
        folder.mkdir(parents=True,exist_ok=True)
        states=[json.loads(r['state_json']) for r in ledger.rows('SELECT state_json FROM memory_states WHERE subject=? ORDER BY knowledge_id',(subject,))]
        payload={'model':model,'knowledge':states}
        labels={'prior_only':'基础曲线（个人证据不足）','provisional_personalization':'个性化暂定估计'}
        reasons={'prior_fixed_intervals':'证据不足，保持基础排期','new_diagnostic':'等待初次诊断','archived_no_review':'已归档，不再排题','manual_label_priority':'遵循用户标签','mastery_90_day_confirmation':'等待90天确认','error_or_hint_next_day':'错误或提示依赖，次日复测','codex_personalized_curve':'Codex曲线建议','overdue_preserved':'保留逾期，不向后推迟'}
        lines=[f'# {subject} · 记忆曲线估计',f"\n更新日期：{model['updated_on']}；模型：{model['version']}",
               f"\n状态：{labels.get(model['status'],model['status'])}；有效测试{model['valid_tests']}次，可用于间隔建模{model['samples']}条，涉及{model['items']}个知识点。",
               f"\n目标回忆率：{model['target_retention']:.0%}。这是估计目标，不是正确率承诺。",
               '\n数据不足时保留基础间隔；熟练度与90天归档规则独立执行。',
               '\n分析依据：'+model['rationale'],
               '\n曲线是上次有效测试之后的条件估计，不代表订正完便已掌握。\n',
               '![记忆曲线估计](latest.svg)','',
               '| 编号 | 知识点 | 估计半衰期/天 | 当前排期 | 依据 |','| --- | --- | ---: | --- | --- |']
        for state in states:
            h=f"{state['half_life_days']:.2f}" if state['half_life_days'] else '未知'
            name=state['name'].replace('|','/').replace('\n',' ')
            lines.append(f"| K{state['knowledge_id']:04d} | {name} | {h} | {state['scheduled_due']} | {reasons.get(state['schedule_reason'],state['schedule_reason'])} |")
        lines+=['','## 参考来源']+[f'- [参考{i+1}]({url})' for i,url in enumerate(model['references'])]
        chart=[s for s in states if s['half_life_days'] and s['status']!=STATES[4]][:5]
        width=960;height=420;x0=65;y0=55;w=650;h=290
        svg=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
             '<rect width="100%" height="100%" fill="#F6EEDB"/>',
             '<g font-family="sans-serif" font-size="13" fill="#29382E">',
             '<text x="65" y="25">估计独立回忆概率 · 上次有效测试后天数（非实测曲线）</text>']
        for p in (0,.25,.5,.75,1):
            y=y0+h*(1-p);svg.extend([f'<line x1="{x0}" x2="{x0+w}" y1="{y}" y2="{y}" stroke="#aaa" stroke-dasharray="4 4"/>',f'<text x="15" y="{y+4}">{p:.0%}</text>'])
        target_y=y0+h*(1-model['target_retention'])
        svg.append(f'<line x1="{x0}" x2="{x0+w}" y1="{target_y}" y2="{target_y}" stroke="#B46954" stroke-dasharray="8 4"/>')
        for t in (0,7,14,21,30):svg.append(f'<text x="{x0+w*t/30}" y="{y0+h+22}">{t}</text>')
        colors=('#52755B','#4A77A8','#8B5D96','#B46954','#6F7769')
        for i,state in enumerate(chart):
            points=' '.join(f'{x0+w*t/30:.2f},{y0+h*(1-recall(t,state["half_life_days"])):.2f}' for t in range(31))
            svg.extend([f'<polyline points="{points}" fill="none" stroke="{colors[i]}" stroke-width="2"/>',
                        f'<text x="735" y="{80+i*40}" fill="{colors[i]}">K{state["knowledge_id"]:04d} · {('基础先验' if state['kind']=='prior' else '暂定估计')}</text>'])
        if not chart:svg.append('<text x="150" y="200">尚无可建模的有效测试</text>')
        svg.extend(['<text x="65" y="405">日期粒度；同日重做不拟合遗忘速度。图示最多五个点，完整估计见同名JSON。</text>','</g></svg>'])
        for filename,text in [('latest.json',json.dumps(payload,ensure_ascii=False,indent=2)),('latest.md','\n'.join(lines)),('latest.svg','\n'.join(svg))]:
            target=folder/filename;temporary=folder/(filename+'.tmp')
            temporary.write_text(text,encoding='utf-8');temporary.replace(target)
        paths.append(str(folder/'latest.md'))
    return paths
