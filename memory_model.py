"""Simple curve arithmetic and validation only. Parameter estimation belongs to Codex."""
import hashlib
import json
import math
from collections import defaultdict
from datetime import date
from mastery import VALID_RESULTS

VERSION='codex-half-life-v1'
REFERENCE_RETENTION=.9
DEFAULTS={'enabled':True,'target_retention':.9,'min_delayed_tests':3,'min_observed_span_days':7,
          'min_interval_days':1,'max_interval_days':60,'min_factor':.5,'max_factor':2.0}


def settings(config):
    cfg={**DEFAULTS,**config.get('memory_model',{})}
    if type(cfg['enabled']) is not bool:raise ValueError('memory_model.enabled必须为布尔值')
    for key in ('target_retention','min_factor','max_factor'):
        if type(cfg[key]) not in (int,float) or not math.isfinite(cfg[key]):raise ValueError('无效模型配置：'+key)
    if not .7<=cfg['target_retention']<=.97:raise ValueError('目标回忆率须在0.70至0.97之间')
    for key in ('min_delayed_tests','min_observed_span_days','min_interval_days','max_interval_days'):
        if type(cfg[key]) is not int or cfg[key]<1:raise ValueError('无效模型配置：'+key)
    if not 0<cfg['min_factor']<=1<=cfg['max_factor'] or cfg['min_interval_days']>cfg['max_interval_days']:
        raise ValueError('记忆模型范围无效')
    return cfg


def recall(days,half_life):
    if days<0 or half_life<=0:raise ValueError('无效时间或半衰期')
    return math.exp(-math.log(2)*days/half_life)


def half_life(interval):
    return max(1,interval)/(-math.log2(REFERENCE_RETENTION))


def interval_for(h,target):return -h*math.log2(target)


def summarize_history(history):
    valid=[r for r in history if r['result'] in VALID_RESULTS]
    days=sorted({r['day'] for r in valid})
    daily=defaultdict(list)
    for row in valid:daily[row['day']].append(row)
    delayed=[]
    for previous,current in zip(days,days[1:]):
        first=daily[current][0]
        delayed.append({'attempt_id':first['id'],'day':current,
                        'gap_days':(date.fromisoformat(current)-date.fromisoformat(previous)).days,
                        'independent_recall':first['result']=='independent_pass' and not first['hint']})
    return {'valid_tests':len(valid),'delayed_tests':delayed,'delayed_count':len(delayed),
            'observed_span_days':(date.fromisoformat(days[-1])-date.fromisoformat(days[0])).days if days else 0,
            'last_test_day':days[-1] if days else None,'last_result':valid[-1] if valid else None,
            'valid_attempt_ids':[r['id'] for r in valid]}


def fingerprint(facts,cfg):
    return hashlib.sha256(json.dumps({'version':VERSION,'facts':facts,'config':cfg},sort_keys=True,ensure_ascii=False).encode()).hexdigest()
