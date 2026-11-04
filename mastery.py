"""Correct-frequency classification and reversible archival eligibility."""
from datetime import date, timedelta

STATES=('等待初次复习','十分生疏','比较熟练','初步掌握未归档','完全掌握已归档')
VALID_RESULTS={'independent_pass','hinted_pass','partial','fail'}


def summarize(history, window=10, intervals=(1,3,7,14,30,60,90), created_on=None):
    if type(window) is not int or window<0:
        raise ValueError('accuracy_window 必须为非负整数；0表示全部历史')
    valid=[];previous=None;advanced_day=None;ever_passed=False
    interval=0;due=created_on;initial=None;ready=None;hint=None;details=[]
    status=STATES[0];correct=0;n=0
    for r in history:
        if r['result'] not in VALID_RESULTS:
            details.append({'id':r.get('id'),'advanced':False,'gap_days':0});continue
        day=r['day'];old=status
        gap=(date.fromisoformat(day)-date.fromisoformat(previous)).days if previous else 0
        passed=r['result']=='independent_pass' and not r.get('hint',False)
        advance=passed and advanced_day!=day
        details.append({'id':r.get('id'),'advanced':advance,'gap_days':gap})
        valid.append(r);sample=valid[-window:] if window else valid
        n=len(sample);correct=sum(x['result']=='independent_pass' and not x.get('hint',False) for x in sample)
        status=STATES[1] if len(valid)<=10 else STATES[3] if correct==n else STATES[2] if correct*100>=70*n else STATES[1]
        hint=r.get('hint',r['result']=='hinted_pass')
        if passed:
            if advance:
                interval=next((v for v in intervals if v>interval),intervals[-1]) if ever_passed else 1
                advanced_day=day
            ever_passed=True
        elif r['result']=='fail':interval=1
        if status==STATES[3]:
            if old not in (STATES[3],STATES[4]):initial=day
            interval=90;due=(date.fromisoformat(day)+timedelta(days=90)).isoformat()
            if passed and old in (STATES[3],STATES[4]) and gap>=90:
                ready=day;status=STATES[4]
            elif old==STATES[4]:
                status=STATES[4]
        else:
            initial=None;ready=None
            due=(date.fromisoformat(day)+timedelta(days=interval if passed else 1)).isoformat()
        previous=day
    return {'label_source':'automatic','status':status,'correct_count':int(correct),'test_count':n,'total_test_count':len(valid),
            'correct_rate':round(correct/n*100,6) if n else None,
            'initial_mastery_on':initial,'archive_ready_on':ready,
            'interval_days':interval,'next_due':due,'last_advanced':advanced_day,
            'hint_dependent':hint,'attempt_updates':details}


def apply_manual(state, history, changes):
    """An explicit user label lasts until the next effective test or a reset event."""
    state=dict(state)
    if not changes:return state
    change=changes[-1]
    if change['label'] is None:return state
    valid=[r for r in history if r['result'] in VALID_RESULTS]
    if any(r['day']>change['day'] or (r['day']==change['day'] and r.get('attempt_id',r.get('id',0))>change['after_attempt_id']) for r in valid):
        return state
    label=change['label'];state['status']=label;state['label_source']='user'
    state['initial_mastery_on']=change['day'] if label==STATES[3] else None
    state['archive_ready_on']=change['day'] if label==STATES[4] else None
    if label==STATES[3]:
        state['interval_days']=90
        state['next_due']=(date.fromisoformat(change['day'])+timedelta(days=90)).isoformat()
    elif label!=STATES[4]:
        state['interval_days']=1 if label!=STATES[0] else 0
        state['next_due']=(date.fromisoformat(change['day'])+timedelta(days=1 if label!=STATES[0] else 0)).isoformat()
    return state
