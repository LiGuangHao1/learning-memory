"""Cloud-authored proposals; local arithmetic, validation and persistence only."""
import copy
import json
import math
import shutil
import tempfile
import unittest
from pathlib import Path

from learning import Ledger,ROOT,digest
from memory_model import settings,recall,half_life,interval_for,summarize_history


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='memory-demo-');self.root=Path(self.tmp.name)
        shutil.copy(ROOT/'config.json',self.root/'config.json');self.l=Ledger(self.root)

    def tearDown(self):
        self.l.db.close();self.tmp.cleanup()

    def add(self,subject='数学'):
        path=self.root/'inbox'/(subject+'.md');text=subject+' 概念记录';path.write_text(text,encoding='utf-8')
        return self.l.ingest({'path':str(path),'fingerprint':digest(path.read_bytes()),'subject':subject,
            'items':[{'name':'同名概念','kind':'question','quote':text,'interpretation':'待测试','is_inference':False}]},'2026-01-01')

    def grade(self,day,result='independent_pass',hint=False):
        plan=self.l.plan('morning',day,subject_filter='数学');tid=plan['tasks'][0]['id']
        self.l.publish(plan['id'],[{'task_id':tid,'prompt':'填写定义。','solution':'定义。','verified':True,'verification':'隔离演示','transfer':False}])
        return self.l.grade({'answers':[{'task_id':tid,'result':result,'answer':'用户原答','feedback':'核验完成','hint':hint}]},day)

    def proposal(self):
        ctx=self.l.memory_context('数学')
        return {'subject':'数学','context_fingerprint':ctx['context_fingerprint'],'rationale':'Codex依据隔离演示记录分析；初期使用基础曲线。',
                'references':['https://aclanthology.org/P16-1174/'],
                'items':[{'knowledge_id':p['knowledge_id'],'half_life_days':p['baseline_half_life'],
                          'basis_attempt_ids':p['summary']['valid_attempt_ids'],'kind':'prior',
                          'confidence':'insufficient','reason':'跨日证据不足，不推断个人遗忘速度。'} for p in ctx['knowledge']]}

    def test_curve_arithmetic_and_target(self):
        self.assertEqual(recall(0,8),1);self.assertAlmostEqual(recall(8,8),.5)
        self.assertGreater(recall(1,8),recall(3,8))
        self.assertAlmostEqual(interval_for(half_life(7),.9),7)
        self.assertLess(interval_for(8,.95),interval_for(8,.8))
        self.assertRaises(ValueError,settings,{'memory_model':{'target_retention':float('nan')}})

    def test_daily_independent_observation_is_not_correction(self):
        rows=[{'id':i+1,'day':day,'result':result,'hint':False} for i,(day,result) in enumerate([
            ('2026-01-01','independent_pass'),('2026-01-02','fail'),('2026-01-02','independent_pass'),
            ('2026-01-02','correction'),('2026-01-03','unverified'),('2026-01-05','partial')])]
        state=summarize_history(rows)
        self.assertEqual(state['valid_tests'],4)
        self.assertEqual([(s['gap_days'],s['independent_recall']) for s in state['delayed_tests']],[(1,False),(3,False)])

    def test_grade_only_requests_codex_analysis_never_fits_locally(self):
        self.add();report=self.grade('2026-01-01')
        self.assertIn('memory_update_required',report[0])
        self.assertEqual(self.l.rows('SELECT * FROM memory_models'),[])
        self.assertEqual(self.l.rows('SELECT * FROM memory_states'),[])

    def test_prior_is_saved_without_rescheduling_and_duplicate_is_idempotent(self):
        self.add();self.grade('2026-01-01');payload=self.proposal()
        before=self.l.one('SELECT * FROM knowledge')
        result=self.l.apply_memory(payload)
        self.assertEqual(result['model_status'],'prior_only')
        self.assertEqual(self.l.one('SELECT next_due FROM knowledge')['next_due'],before['next_due'])
        self.assertEqual(self.l.apply_memory(payload)['status'],'unchanged')
        self.assertEqual(self.l.one("SELECT COUNT(*) n FROM audit WHERE action='memory_apply'")['n'],1)
        self.assertTrue((self.root/'subject/Math/MathMemoryModel/latest.svg').exists())
        self.assertAlmostEqual(self.l.memory_status('数学',1,'2026-01-02')['recall_probability'],.9)

    def test_stale_proposal_is_rejected_after_new_grade(self):
        self.add();self.grade('2026-01-01');payload=self.proposal();self.l.apply_memory(payload)
        self.grade('2026-01-02','fail')
        self.assertTrue(self.l.memory_status('数学',1)['needs_codex_update'])
        self.assertRaises(ValueError,self.l.apply_memory,payload)

    def test_no_fake_personalization_nan_or_foreign_evidence(self):
        self.add();self.add('物理');self.grade('2026-01-01');base=self.proposal()
        for change in ({'kind':'personalized','confidence':'provisional'},
                       {'half_life_days':float('nan')},{'basis_attempt_ids':[999]},
                       {'knowledge_id':2},{'half_life_days':4}):
            payload=copy.deepcopy(base);payload['items'][0].update(change)
            self.assertRaises(ValueError,self.l.apply_memory,payload)
        self.assertEqual(self.l.rows('SELECT * FROM memory_states'),[])

    def test_personalized_interval_is_bounded_and_same_day_does_not_expand(self):
        self.add()
        for day in ('2026-01-01','2026-01-02','2026-01-05','2026-01-12'):self.grade(day)
        payload=self.proposal();item=payload['items'][0]
        item.update({'kind':'personalized','confidence':'provisional','half_life_days':half_life(7),'reason':'四个日期三次跨日复测，估计较短间隔，仍属暂定。'})
        self.l.apply_memory(payload)
        self.assertEqual(self.l.one('SELECT interval_days FROM knowledge')['interval_days'],7)
        self.assertEqual(self.l.one('SELECT total_test_count FROM knowledge')['total_test_count'],4)
        payload['items'][0]['half_life_days']=half_life(60)
        payload['items'][0]['reason']='同日更改参数不能延长已安排间隔。'
        self.l.apply_memory(payload)
        self.assertEqual(self.l.one('SELECT interval_days FROM knowledge')['interval_days'],7)

    def test_manual_and_archive_labels_override_model(self):
        self.add();self.grade('2026-01-01')
        for label,reason in [('初步掌握未归档','manual_label_priority'),('完全掌握已归档','archived_no_review')]:
            self.l.set_label({'subject':'数学','knowledge_id':1,'label':label,'reason':'用户明确指定'})
            before=self.l.one('SELECT next_due FROM knowledge')['next_due'];self.l.apply_memory(self.proposal())
            self.assertEqual(self.l.one('SELECT next_due FROM knowledge')['next_due'],before)
            self.assertEqual(self.l.memory_status('数学',1)['schedule_reason'],reason)

    def test_failure_and_hint_stay_next_day(self):
        self.add();self.grade('2026-01-01');self.grade('2026-01-02','hinted_pass',True)
        self.l.apply_memory(self.proposal())
        self.assertEqual(self.l.one('SELECT next_due FROM knowledge')['next_due'],'2026-01-03')
        self.assertEqual(self.l.memory_status('数学',1)['schedule_reason'],'error_or_hint_next_day')

    def test_scoped_context_and_disabled_model(self):
        self.add();self.grade('2026-01-01')
        scoped=self.l.memory_context('数学',[1])
        self.assertEqual(len(scoped['knowledge']),1)
        self.assertRaises(ValueError,self.l.memory_context,'数学',[999])
        self.l.apply_memory(self.proposal())
        self.assertFalse(self.l.memory_status('数学')['subjects'][0]['needs_codex_update'])
        self.l.config['memory_model']['enabled']=False
        payload=self.proposal()
        self.assertRaises(ValueError,self.l.apply_memory,payload)

    def test_context_does_not_include_raw_answers(self):
        self.add();self.grade('2026-01-01')
        encoded=json.dumps(self.l.memory_context('数学'),ensure_ascii=False)
        self.assertNotIn('用户原答',encoded)
        self.assertNotIn('feedback',encoded)


if __name__=='__main__':unittest.main()
