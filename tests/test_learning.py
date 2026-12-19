import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import zipfile
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from learning import Ledger, ROOT, digest


class LearningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='learning-demo-')
        self.root = Path(self.tmp.name)
        shutil.copy(ROOT / 'config.json', self.root / 'config.json')
        self.l = Ledger(self.root)

    def tearDown(self):
        self.l.db.close()
        self.tmp.cleanup()

    def source(self, subject='数学', name='比例', text=None, filename=None, day='2026-01-01'):
        text = text or f'{subject} {name}：我问过这个问题。{filename or ""}'
        filename = filename or f'{subject}-{name}.md'
        path = self.root / 'inbox' / filename
        path.write_text(text, encoding='utf-8')
        p = {'path': str(path), 'fingerprint': digest(path.read_bytes()),
             'subject': subject, 'chapter': '第一章', 'learning_date': None,
             'items': [{'name': name, 'kind': 'question', 'quote': text,
                        'interpretation': '仅记录提问，未测试', 'is_inference': False}]}
        return self.l.ingest(p, day), p

    def task(self, day, slot='morning', transfer=False, verified=True, subject=None):
        p = self.l.plan(slot, day, subject)
        if p['tasks'] and not p['tasks'][0]['prompt']:
            self.l.publish(p['id'], [{'task_id': t['id'], 'prompt': '解释比例及适用条件，并举例。',
                                     'solution': '按定义判断并检查分母非零。', 'verified': verified,
                                     'verification': '演示题，检查题意及定义', 'transfer': transfer}
                                    for t in p['tasks']])
        return p, p['tasks'][0]['id'] if p['tasks'] else None

    def answer(self, tid, day, result='independent_pass', hint=False):
        return self.l.grade({'answers': [{'task_id': tid, 'result': result,
                             'answer': '这是独立测试的原始步骤。', 'feedback': '已核对定义和适用条件。',
                             'hint': hint}]}, day)

    def point(self, kid=1):
        return self.l.one('SELECT * FROM knowledge WHERE id=?', (kid,))

    def test_independent_reservations_grades_and_extensions_are_independent(self):
        from learning import today
        from review_runtime import count_status

        day = today()
        independent = '专题学科'
        for subject, size in [(independent, 31), ('英语', 14), ('数学', 3)]:
            for i in range(size):
                self.source(subject, name=f'练习{i}', day=day)

        def runtime(action, subject=None):
            cmd = [sys.executable, str(ROOT / 'review_runtime.py'), '--root', str(self.root),
                   action, 'morning']
            if subject:
                cmd.extend(['--subject', subject])
            return json.loads(subprocess.check_output(cmd, encoding='utf-8'))

        def counts(subject=None):
            status = count_status(self.l.db, 'morning', day, subject)
            return status['issued_count'], status['completed_count']

        # 两个已排未出的计划各占自己的名额，数学仍与英语共用普通名额。
        self.assertEqual(runtime('start', independent)['issued_count'], 0)
        ep, first_e = self.task(day, subject=independent)
        en, first_en = self.task(day, subject='英语')
        math, first_math = self.task(day, subject='数学')
        self.assertEqual([len(p['tasks']) for p in (ep, en, math)], [5, 14, 1])

        with self.assertRaises(ValueError):
            self.l.issue_window([first_e, first_en])
        self.assertEqual((counts(independent), counts()), ((0, 0), (0, 0)))
        for plan in (en, math):
            for task in plan['tasks']:
                self.l.issue(task['id'])
        self.assertEqual(counts(), (15, 0))
        self.assertEqual(counts(independent), (0, 0))
        for task in ep['tasks']:
            self.l.issue(task['id'])
        self.assertTrue(self.l.issue(first_e)['duplicate'])
        self.answer(first_e, day)
        self.answer(first_e, day)
        self.answer(first_en, day)
        self.answer(first_math, day)
        self.assertEqual(counts(independent), (5, 1))
        self.assertEqual(counts('英语'), (15, 2))
        self.assertEqual(counts('数学'), (15, 2))

        self.assertEqual(runtime('extend', independent)['limit'], 30)
        self.assertEqual(runtime('status')['limit'], 15)
        self.assertEqual(self.l.plan('morning', day, '数学', batch=1)['tasks'], [])
        extra = self.l.plan('morning', day, independent, batch=1)
        self.assertEqual(len(extra['tasks']), 25)
        self.l.publish(extra['id'], [
            {'task_id': t['id'], 'prompt': '额外练习', 'solution': '测试答案',
             'verified': True, 'verification': '隔离测试', 'transfer': False}
            for t in extra['tasks']
        ])
        for t in extra['tasks']:
            self.l.issue(t['id'])
        self.assertEqual(counts(independent), (30, 1))
        self.assertEqual(runtime('extend')['limit'], 30)
        self.assertEqual(len(self.l.plan('morning', day, '数学', batch=2)['tasks']), 2)
        self.assertEqual(self.l.plan('morning', day, independent, batch=2)['tasks'], [])

        # 旧行可能缺 subject；已有计划可用来恢复归属，重启后已出题仍按科计数。
        with self.l.db:
            self.l.db.execute('UPDATE review_items SET subject=NULL WHERE task_id=?', (first_e,))
        self.l.db.close()
        self.l = Ledger(self.root)
        self.assertEqual(self.l.plan('morning', day, independent)['id'], ep['id'])
        self.assertEqual(self.l.plan('morning', day, '英语')['id'], en['id'])
        self.assertEqual(counts(independent), (30, 1))
        self.assertEqual(counts(), (15, 2))
        self.assertEqual(runtime('status', independent)['issued_count'], 30)
        self.assertEqual(runtime('status')['issued_count'], 15)
        self.assertEqual(count_status(self.l.db, 'evening', day, independent)['issued_count'], 0)

    def test_independent_evening_milestone_is_five(self):
        from learning import today
        from review_runtime import count_status

        day = today()
        for i in range(6):
            self.source('专题学科', name=f'晚间练习{i}', day=day)
        plan, _ = self.task(day, slot='evening', subject='专题学科')
        self.assertEqual(len(plan['tasks']), 5)
        for task in plan['tasks']:
            self.l.issue(task['id'])
        for task in plan['tasks'][:-1]:
            self.answer(task['id'], day)
        before = count_status(self.l.db, 'evening', day, '专题学科')
        self.assertFalse(before['can_issue'])
        self.assertEqual((before['completed_count'], before['message']), (4, ''))
        self.answer(plan['tasks'][-1]['id'], day)
        milestone = count_status(self.l.db, 'evening', day, '专题学科')
        self.assertEqual((milestone['target'], milestone['completed_count']), (5, 5))
        self.assertIn('5个知识点', milestone['message'])
        self.assertEqual(self.l.plan('evening', day, '专题学科', batch=1)['tasks'], [])
        for slot, target in [('morning', 15), ('evening', 20)]:
            english = count_status(self.l.db, slot, day, '英语')
            self.assertEqual((english['target'], english['issued_count']), (target, 0))

    def test_lower_independent_quota_preserves_issued_tasks_and_defers_unanswered(self):
        from learning import today
        from review_runtime import DEFAULT_TARGETS, DEFAULT_INDEPENDENT_SUBJECT, count_status

        day = today()
        for i in range(11):
            self.source(DEFAULT_INDEPENDENT_SUBJECT, name=f'旧计划知识点{i}', day=day)
        with patch.dict(DEFAULT_TARGETS[DEFAULT_INDEPENDENT_SUBJECT], evening=15):
            old, _ = self.task(day, 'evening', subject=DEFAULT_INDEPENDENT_SUBJECT)
            ids = [t['id'] for t in old['tasks']]
            self.l.issue_window(ids[:10])

        self.assertEqual(self.l.plan('evening', day, DEFAULT_INDEPENDENT_SUBJECT)['id'], old['id'])
        self.assertTrue(all(q['duplicate'] for q in self.l.issue_window(ids[:10])))
        with self.assertRaises(ValueError):
            self.l.issue_window(ids[9:])
        self.answer(ids[0], day)
        status = count_status(self.l.db, 'evening', day, DEFAULT_INDEPENDENT_SUBJECT)
        self.assertEqual((status['target'], status['issued_count'], status['completed_count']), (5, 10, 1))
        self.assertFalse(status['can_issue'])
        self.assertEqual(self.l.plan('evening', day, DEFAULT_INDEPENDENT_SUBJECT, batch=1)['tasks'], [])

        tomorrow = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
        new = self.l.plan('morning', tomorrow, DEFAULT_INDEPENDENT_SUBJECT)
        pending = old['tasks'][1:]
        self.assertTrue(all(t['status'] == 'deferred' for t in self.l.get_plan(old['id'])['tasks'][1:]))
        self.assertTrue(all(self.point(t['knowledge_id'])['next_due'] == day for t in pending))
        self.assertEqual(len(self.l.rows('SELECT id FROM attempts')), 1)
        new_points = {t['knowledge_id'] for t in new['tasks']}
        self.assertEqual(len(new_points), 5)
        self.assertTrue(new_points.intersection(t['knowledge_id'] for t in pending))

    def test_default_plan_leaves_independent_candidates_for_explicit_start(self):
        from learning import today

        day = today()
        self.source('专题学科', day=day)
        self.assertEqual(self.l.plan('evening', day)['tasks'], [])
        self.assertEqual(len(self.l.plan('evening', day, '专题学科')['tasks']), 1)

    def test_old_automatic_independent_plan_resumes_under_its_own_subject(self):
        from learning import today

        day = today()
        self.source('专题学科', day=day)
        self.source('英语', day=day)
        independent, question = self.task(day, slot='evening', subject='专题学科')
        with self.l.db:
            self.l.db.execute("UPDATE plans SET slot='evening' WHERE id=?", (independent['id'],))
        ordinary = self.l.plan('evening', day)
        self.assertEqual(ordinary['subject'], '英语')
        self.assertEqual(self.l.plan('evening', day)['id'], ordinary['id'])
        resumed = self.l.plan('evening', day, '专题学科')
        self.assertEqual(resumed['id'], independent['id'])
        self.assertEqual(resumed['tasks'][0]['id'], question)

    def test_count_issue_grade_idempotency_and_hard_cap(self):
        from learning import today
        from review_runtime import count_status
        day=today()
        for i in range(35):
            self.source(name=f'计数点{i}',day=day)
        def publish(p):
            self.l.publish(p['id'],[{'task_id':t['id'],'prompt':'独立解释定义。','solution':'定义正确。','verified':True,'verification':'隔离演示','transfer':False} for t in p['tasks']])
        p=self.l.plan('morning',day)
        self.assertEqual(len(p['tasks']),15)
        publish(p)
        for t in p['tasks']:
            self.l.issue(t['id']); self.l.issue(t['id'])
            self.answer(t['id'],day,'fail'); self.answer(t['id'],day,'fail')
        status=count_status(self.l.db,'morning',day)
        self.assertEqual((status['issued_count'],status['completed_count']),(15,15))
        self.assertFalse(status['can_issue'])
        with self.l.db:
            self.l.db.execute("UPDATE review_rounds SET extended=1 WHERE day=? AND slot='morning'",(day,))
        extra=self.l.plan('morning',day,batch=1)
        self.assertEqual(len(extra['tasks']),15)
        publish(extra)
        for t in extra['tasks']:
            self.l.issue(t['id']);self.answer(t['id'],day)
        self.assertEqual(count_status(self.l.db,'morning',day)['completed_count'],30)
        self.assertEqual(len(self.l.plan('morning',day,batch=2)['tasks']),0)
        with self.l.db:
            pid=p['id']
            extra_id=self.l.db.execute("INSERT INTO tasks(plan_id,knowledge_id,answer_minutes,feedback_minutes,prompt,solution,verified,verification) VALUES(?,35,1,1,'遗留题','答案',1,'检查')",(pid,)).lastrowid
        self.assertRaises(ValueError,self.l.issue,extra_id)
        self.l.db.close()
        self.l=Ledger(self.root)
        self.assertFalse(count_status(self.l.db,'morning',day)['can_issue'])

    def test_report_keeps_learning_counts_without_duration_or_timestamps(self):
        from report_pdf import collect
        self.source('英语')
        with self.l.db:
            self.l.db.execute('INSERT INTO review_rounds(day,slot) VALUES(?,?)',('2026-11-02','morning'))
            self.l.db.execute('INSERT INTO review_items(day,slot,task_id,knowledge_id,completed,subject) VALUES(?,?,?,?,?,?)',('2026-11-02','morning',10,1,1,'英语'))
        report=collect(self.l,'英语','2026-11-02')
        self.assertEqual([b['sessions'] for b in report['bins']],[0,0,0,1])
        self.assertEqual(report['sessions'][0]['point_count'],1)
        for field in ('duration','requested_at','received_at','last_reply_at','total_minutes'):
            self.assertNotIn(field,json.dumps(report))

    def test_remove_old_timestamps_preserves_round_counts_and_dates(self):
        with self.l.db:
            self.l.db.execute('ALTER TABLE review_rounds ADD COLUMN requested_at TEXT')
            self.l.db.execute('ALTER TABLE review_items ADD COLUMN received_at TEXT')
            self.l.db.execute("INSERT INTO review_rounds(day,slot,requested_at) VALUES('2026-11-02','morning','old stamp')")
            self.l.db.execute("INSERT INTO review_items(day,slot,task_id,knowledge_id,completed) VALUES('2026-11-02','morning',1,1,1)")
        clock=self.root/'data/review-2026-11-02-morning.json'
        clock.write_text('{"started_at":123,"extended":false}')
        self.l.db.close();self.l=Ledger(self.root)
        self.l.remove_review_timestamps()
        self.assertFalse(clock.exists())
        self.assertNotIn('requested_at',[r[1] for r in self.l.db.execute('PRAGMA table_info(review_rounds)')])
        self.assertNotIn('received_at',[r[1] for r in self.l.db.execute('PRAGMA table_info(review_items)')])
        self.assertEqual(self.l.one('SELECT day,completed FROM review_items'),{'day':'2026-11-02','completed':1})

    def test_report_round_series_and_error_ranking_survive_retirement(self):
        from report_pdf import collect
        for tid,day,kid,result in [(1,'2026-11-01',1,'fail'),(2,'2026-11-02',1,'partial'),(3,'2026-11-02',2,'correction')]:
            with self.l.db:
                self.l.db.execute('INSERT INTO review_items(day,slot,task_id,knowledge_id,completed,subject,result,knowledge_name,feedback) VALUES(?,?,?,?,1,?,?,?,?)',
                    (day,'morning',tid,kid,'英语',result,'测试知识点','本次表现：部分掌握'))
        data=collect(self.l,'英语','2026-11-02')
        self.assertEqual(len(data['round_series']),112)
        self.assertEqual(data['round_series'][0]['point_count'],0)
        self.assertEqual(data['top_errors'][0]['errors'],2)
        self.assertEqual(len(data['top_errors']),1)
        self.assertIn('state_counts',data['round_series'][-2])

    def test_report_date_trigger_idempotency_and_retry(self):
        from unittest.mock import patch
        from report_pdf import report_if_due
        pdf=self.root/'test.pdf';pdf.write_bytes(b'isolated test placeholder')
        with patch('report_pdf.create_reports') as create:
            self.assertEqual(report_if_due(self.l,'2026-11-02')['status'],'not_due')
            create.assert_not_called()
            create.return_value={'schema_version':9,'reports':[str(pdf)],'through':'2026-11-13'}
            self.assertEqual(report_if_due(self.l,'2026-11-13')['status'],'generated')
            self.assertEqual(report_if_due(self.l,'2026-11-13')['status'],'already_generated')
            self.assertEqual(create.call_count,1)
            create.side_effect=RuntimeError('isolated rendering failure')
            self.assertRaises(RuntimeError,report_if_due,self.l,'2026-11-26')
            self.assertFalse((self.root/'reports/pdf-report-trigger-2026-11-26.json').exists())

    def test_report_five_categories_and_round_denominator(self):
        from report_pdf import collect,REPORT_CATEGORIES
        for i in range(5):self.source('英语',name=f'分类{i}')
        fixtures=[('2026-11-01',2,'fail'),('2026-01-01',4,'independent_pass'),('2026-01-01',5,'independent_pass'),('2026-04-11',5,'independent_pass')]
        fixtures += [(f'2026-10-{i+1:02d}',3,'fail' if i<3 else 'independent_pass') for i in range(10)]
        fixtures += [('2026-09-01',3,'fail')]
        fixtures += [(f'2026-01-{i+2:02d}',4,'independent_pass') for i in range(10)]
        fixtures += [(f'2026-01-{i+2:02d}',5,'independent_pass') for i in range(10)]
        fixtures += [('2026-11-02',2,'partial')]
        with self.l.db:
            for i,(day,kid,result) in enumerate(fixtures,1):
                self.l.db.execute('INSERT INTO review_items(day,slot,task_id,knowledge_id,completed,subject,result) VALUES(?,?,?,?,1,?,?)',(day,'morning',i,kid,'英语',result))
        data=collect(self.l,'英语','2026-11-02')
        self.assertEqual(list(data['state_counts'].values()),[1,1,1,1,1])
        r=next(r for r in data['round_series'] if r['day']=='2026-11-02' and r['slot']=='morning')
        self.assertEqual(sum(r['state_counts'][name] for name in REPORT_CATEGORIES[:4]),4)
        empty=next(r for r in data['round_series'] if r['day']=='2026-11-02' and r['slot']=='evening')
        self.assertEqual(sum(empty['state_counts'].values()),0)

    def test_subject_boundary_and_no_summary_mastery(self):
        self.source('数学')
        self.source('物理')
        self.assertEqual(len(self.l.stats('2026-01-01')), 2)
        self.assertEqual([self.point(i)['status'] for i in (1, 2)], ['等待初次复习', '等待初次复习'])
        report, p = self.source('数学', text='数学新证据', filename='新.md')
        self.assertEqual(len(report['pending']), 1)
        p['items'][0]['knowledge_id'] = 2
        p['items'][0].pop('name')
        # 跨科目追加被拒绝且事务没有留下第三个源。
        self.assertRaises(ValueError, self.l.resolve, report['pending'][0], {'subject': '数学', 'item': p['items'][0]})
        self.assertEqual(self.l.one('SELECT COUNT(*) n FROM knowledge')['n'], 2)

    def test_subject_storage_scan_revision_and_backup(self):
        from subject_paths import subject_folder
        _,proposal=self.source()
        old=self.root/'EnglishWeakPoints';old.mkdir()
        oldfile=old/'note.md';oldfile.write_text('英语 原始记录',encoding='utf-8')
        payload={'path':str(oldfile),'fingerprint':digest(oldfile.read_bytes()),'subject':'英语','items':[{'name':'冠词','kind':'question','quote':'英语 原始记录','interpretation':'未测试','is_inference':False}]}
        self.l.ingest(payload)
        folder=subject_folder(self.root,'英语','WeakPoints');folder.mkdir(parents=True)
        moved=folder/'note.md';oldfile.rename(moved)
        self.l.relocate_subject_paths()
        moved.write_text('英语 原始记录，新增问题',encoding='utf-8')
        self.assertEqual(next(r for r in self.l.scan() if r['path'].endswith('note.md'))['status'],'changed')
        math=subject_folder(self.root,'数学','WeakPoints');math.mkdir(parents=True)
        (math/'math.md').write_text('数学记录',encoding='utf-8')
        self.assertTrue(any('MathWeakPoints' in r['path'] for r in self.l.scan()))
        report=subject_folder(self.root,'英语','reviewreport');report.mkdir(parents=True);(report/'sample.pdf').write_bytes(b'demo')
        with zipfile.ZipFile(self.l.backup()['backup']) as z:
            self.assertIn('subject/English/Englishreviewreport/sample.pdf',z.namelist())
            self.assertIn('subject/Math/MathWeakPoints/math.md',z.namelist())

    def test_relocate_from_another_device_preserves_revision_detection(self):
        _,payload=self.source()
        current=Path(payload['path'])
        original='Z:/OldDevice/LearningMemory/inbox/'+current.name
        with self.l.db:
            self.l.db.execute('UPDATE source_paths SET path=?',(original,))
        linked=self.l.relocate_project_paths()
        self.assertEqual(linked['source_paths_linked'],1)
        self.assertEqual(self.l.relocate_project_paths()['source_paths_linked'],0)
        self.assertEqual(self.l.one('SELECT COUNT(*) n FROM source_paths')['n'],2)
        current.write_text(current.read_text(encoding='utf-8')+'新增观察。',encoding='utf-8')
        self.assertEqual(self.l.scan()[0]['status'],'changed')

    def test_fingerprint_dedup_and_revision(self):
        _, p = self.source()
        self.assertEqual(len(self.l.ingest(p)['skipped']), 1)
        other = self.root / 'inbox' / '副本.md'
        other.write_bytes(Path(p['path']).read_bytes())
        self.assertEqual(len(self.l.ingest(dict(p, path=str(other)))['skipped']), 1)
        self.assertEqual(self.l.one('SELECT COUNT(*) n FROM evidence')['n'], 1)
        Path(p['path']).write_text('数学：新学习表现。', encoding='utf-8')
        change = next(x for x in self.l.scan() if x['status'] == 'changed')
        self.assertIn('+数学：新学习表现。', change['diff'])
        revised = dict(p, fingerprint=change['fingerprint'], items=[dict(p['items'][0], knowledge_id=1, quote='新学习表现。')])
        self.assertRaises(ValueError, self.l.ingest, revised)
        revised['accept_revision_of'] = p['fingerprint']
        self.assertEqual(self.l.ingest(revised)['updated'], [1])
        self.assertEqual(self.l.one('SELECT COUNT(*) n FROM evidence')['n'], 2)
        self.assertTrue(Path(p['path']).exists())

    def test_unknown_and_ambiguous_resolve(self):
        result, proposal = self.source(None, text='我学习了比例，但没写科目。')
        self.assertIsNone(self.point())
        item = proposal['items'][0]
        self.l.resolve(result['pending'][0], {'subject': '数学', 'item': item})
        self.assertEqual(self.point()['subject'], '数学')
        report, _ = self.source('数学', text='新的比例问题。', filename='另一次.md')
        self.assertEqual(len(report['pending']), 1)
        self.assertEqual(self.l.one('SELECT COUNT(*) n FROM knowledge')['n'], 1)

    def test_pass_hint_partial_fail_schedule(self):
        self.source()
        for day,result,hint in [('2026-01-01','fail',False),('2026-01-02','independent_pass',False),('2026-01-03','independent_pass',False)]:
            _,tid=self.task(day);self.answer(tid,day,result,hint)
        self.assertEqual((self.point()['interval_days'],self.point()['next_due']),(3,'2026-01-06'))
        _,tid=self.task('2026-01-06');self.answer(tid,'2026-01-06','hinted_pass',True)
        self.assertEqual((self.point()['interval_days'],self.point()['next_due']),(3,'2026-01-07'))
        _,tid=self.task('2026-01-07');self.answer(tid,'2026-01-07','partial')
        self.assertEqual((self.point()['interval_days'],self.point()['next_due']),(3,'2026-01-08'))
        _,tid=self.task('2026-01-08');self.answer(tid,'2026-01-08','fail')
        self.assertEqual((self.point()['interval_days'],self.point()['next_due']),(1,'2026-01-09'))

    def test_archive_preserves_history_and_amend_reopens(self):
        from datetime import date,timedelta
        self.source()
        # Isolated fixtures: eleven independent tests on different dates.
        for i in range(11):
            day=(date(2026,1,1)+timedelta(days=i)).isoformat()
            with self.l.db:
                pid=self.l.db.execute("INSERT INTO plans(day,slot,subject,budget,backlog,created_on) VALUES(?,'morning','数学',0,0,?)",(day,day)).lastrowid
                tid=self.l.db.execute("INSERT INTO tasks(plan_id,knowledge_id,answer_minutes,feedback_minutes,prompt,solution,verified,verification) VALUES(?,1,1,1,'独立题','答案',1,'核验通过')",(pid,)).lastrowid
            self.answer(tid,day)
        self.assertEqual(self.point()['status'],'初步掌握未归档')
        self.assertEqual(self.point()['next_due'],'2026-04-11')
        _,tid=self.task('2026-04-11');result=self.answer(tid,'2026-04-11')
        self.assertTrue(result[0]['archive_pending'])
        self.assertEqual(self.point()['status'],'完全掌握已归档')
        self.assertEqual(self.l.one('SELECT COUNT(*) n FROM attempts')['n'],12)
        self.assertEqual(self.l.one('SELECT COUNT(*) n FROM evidence')['n'],1)
        self.l.plan('morning','2026-04-12')
        target=self.root/'subject/Math/MathAlreadyDone/K0001.json'
        self.assertEqual(len(json.loads(target.read_text(encoding='utf-8'))['attempts']),12)
        self.assertEqual(self.l.archive_due()['archived_files'],[])
        self.assertFalse(self.l.plan('evening','2026-04-13')['tasks'])
        self.l.amend_attempt(12,{'result':'fail','hint':False,'reason':'原判分错误'})
        self.assertIsNone(self.point()['archived_on'])
        self.assertEqual(self.point()['status'],'比较熟练')
        self.assertTrue(self.l.plan('morning','2026-04-14')['tasks'])
        self.assertFalse(json.loads(target.read_text(encoding='utf-8'))['archive_active'])

    def test_manual_label_audit_reset_expiration_and_subject_boundary(self):
        from learning import today
        self.source();self.source('物理')
        payload={'knowledge_id':1,'subject':'数学','label':'比较熟练','reason':'用户明确要求改为比较熟练'}
        self.assertRaises(ValueError,self.l.set_label,dict(payload,subject='物理'))
        self.l.set_label(payload)
        self.assertEqual(self.point()['status'],'比较熟练')
        self.assertEqual(self.point()['total_test_count'],0)
        self.assertEqual(self.point(2)['status'],'等待初次复习')
        self.l.set_label(dict(payload,label=None,reason='恢复自动'))
        self.assertEqual(self.point()['status'],'等待初次复习')
        self.l.set_label(payload)
        from datetime import date,timedelta
        day=(date.fromisoformat(today())+timedelta(days=1)).isoformat()
        _,tid=self.task(day,subject='数学');self.answer(tid,day)
        self.assertEqual(self.point()['status'],'十分生疏')
        self.assertEqual(self.point()['total_test_count'],1)
        self.assertEqual(self.l.one("SELECT COUNT(*) n FROM audit WHERE action='set_label'")['n'],3)

    def test_first_ever_pass_is_one_day_after_initial_failure(self):
        self.source()
        _, tid = self.task('2026-01-01')
        self.answer(tid, '2026-01-01', 'fail')
        _, tid = self.task('2026-01-02')
        self.answer(tid, '2026-01-02')
        self.assertEqual(self.point()['interval_days'], 1)
        self.assertEqual(self.point()['next_due'], '2026-01-03')

    def test_accuracy_window_thresholds_and_exclusions(self):
        from mastery import summarize
        from datetime import date,timedelta
        def history(results):
            return [{'day':(date(2026,1,1)+timedelta(days=i)).isoformat(),'result':r} for i,r in enumerate(results)]
        state=summarize(history(['fail']*4+['independent_pass']*7))
        self.assertEqual((state['status'],state['correct_rate']),('比较熟练',70))
        self.assertEqual(summarize(history(['fail']*4+['independent_pass']*6))['status'],'十分生疏')
        self.assertEqual(summarize(history(['fail']+['independent_pass']*10))['status'],'初步掌握未归档')
        state=summarize(history(['independent_pass','correction','unverified']))
        self.assertEqual((state['test_count'],state['correct_rate']),(1,100))
        self.assertEqual(summarize(history(['hinted_pass']))['correct_rate'],0)

    def test_archive_requires_full_ninety_day_independent_pass(self):
        from mastery import summarize
        from datetime import date,timedelta
        base=[{'day':(date(2026,1,1)+timedelta(days=i)).isoformat(),'result':'independent_pass'} for i in range(11)]
        for end,result,hint in [('2026-04-10','independent_pass',False),('2026-04-11','hinted_pass',True),('2026-04-11','partial',False),('2026-04-11','correction',False)]:
            self.assertIsNone(summarize(base+[{'day':end,'result':result,'hint':hint}])['archive_ready_on'])
        self.assertEqual(summarize(base+[{'day':'2026-04-11','result':'independent_pass'}])['archive_ready_on'],'2026-04-11')
        for n in (1,9,10):
            self.assertEqual(summarize(base[:n])['status'],'十分生疏')
        self.assertEqual(summarize(base)['status'],'初步掌握未归档')

    def test_correction_reveal_and_idempotent_grade(self):
        self.source()
        p, tid = self.task('2026-01-01')
        self.answer(tid, '2026-01-01')
        self.answer(tid, '2026-01-01')
        self.assertEqual(self.l.one('SELECT COUNT(*) n FROM attempts')['n'], 1)
        self.l.correct({'knowledge_id': 1, 'text': '看解析后重做正确', 'reason': '当天订正'})
        self.l.reveal(p['id'])
        self.answer(tid, '2026-01-02')
        self.assertEqual(self.point()['interval_days'], 1)
        self.assertEqual(self.l.one('SELECT SUM(advanced) n FROM attempts')['n'], 1)
        self.assertEqual(self.l.one('SELECT result FROM attempts ORDER BY id DESC LIMIT 1')['result'], 'correction')

    def test_early_reveal_and_unverified_never_advance(self):
        self.source()
        p, tid = self.task('2026-01-01')
        self.l.reveal(p['id'], all_tasks=True)
        self.answer(tid, '2026-01-01')
        self.assertEqual(self.point()['status'], '等待初次复习')
        _, tid = self.task('2026-01-02', verified=False)
        self.answer(tid, '2026-01-02')
        self.assertEqual(self.point()['interval_days'], 0)

    def test_partial_submission_does_not_reveal_unanswered_questions(self):
        self.source(name='点一')
        self.source(name='点二')
        p, tid = self.task('2026-01-01')
        self.answer(tid, '2026-01-01')
        shown = self.l.reveal(p['id'])
        self.assertEqual([t['id'] for t in shown], [tid])
        other = p['tasks'][1]['id']
        self.assertIsNone(self.l.one('SELECT revealed_on FROM tasks WHERE id=?', (other,))['revealed_on'])
        self.answer(other, '2026-01-01')
        self.assertEqual(self.point(2)['interval_days'], 1)

    def test_backdated_feedback_keeps_new_next_day_test_independent(self):
        self.source(name='点一')
        self.source(name='点二')
        self.source(name='点三')
        p, tid = self.task('2026-01-01')
        other = p['tasks'][1]['id']
        self.answer(tid, '2026-01-01')
        self.answer(other, '2026-01-02')
        args = [sys.executable, str(ROOT/'learning.py'), '--root', str(self.root),
                'reveal', str(p['id']), '--date', '2026-01-01']
        shown = json.loads(subprocess.check_output(args))
        self.assertEqual([row['id'] for row in shown], [tid])
        rows = self.l.rows('SELECT revealed_on FROM tasks WHERE plan_id=? ORDER BY id', (p['id'],))
        self.assertEqual([row['revealed_on'] for row in rows], ['2026-01-01', None, None])
        self.l.reveal(p['id'])
        self.assertEqual(self.l.one('SELECT revealed_on FROM tasks WHERE id=?', (tid,))['revealed_on'], '2026-01-01')
        next_plan, _ = self.task('2026-01-02')
        retest = next(t['id'] for t in next_plan['tasks'] if t['knowledge_id'] == 1)
        self.assertEqual(self.answer(retest, '2026-01-02')[0]['result'], 'independent_pass')

    def test_backdated_feedback_requires_matching_graded_work(self):
        self.source()
        p, tid = self.task('2026-01-01')
        self.answer(tid, '2026-01-01')
        for day, all_tasks in [('2025-12-31',False), ('2026-01-02',False),
                               ('9999-12-31',False), ('2026-01-01',True)]:
            with self.subTest(day=day, all_tasks=all_tasks), self.assertRaises(ValueError):
                self.l.reveal(p['id'], all_tasks=all_tasks, day=day)
        self.assertIsNone(self.l.one('SELECT revealed_on FROM tasks WHERE id=?', (tid,))['revealed_on'])

    def test_daily_advance_limit_even_with_duplicate_tasks(self):
        self.source()
        p, tid = self.task('2026-01-01')
        # 防御重复分配或迁移遗留的同日同点两道题。
        with self.l.transaction():
            cur = self.l.db.execute('''INSERT INTO tasks(plan_id,knowledge_id,answer_minutes,feedback_minutes,
                prompt,solution,verified,verification) VALUES(?,1,2,1,'另一道诊断题','解答',1,'已核实')''', (p['id'],))
        self.answer(tid, '2026-01-01')
        self.answer(cur.lastrowid, '2026-01-01')
        self.assertEqual(self.point()['interval_days'], 1)
        self.assertEqual(self.l.one('SELECT SUM(advanced) n FROM attempts')['n'], 1)

    def test_weak_points_before_older_nonweak_then_oldest_weak(self):
        for i in range(7):
            self.source(name=f'点{i}')
        with self.l.transaction():
            self.l.db.execute("UPDATE knowledge SET status='十分生疏',next_due='2026-01-02' WHERE id=7")
            self.l.db.execute("UPDATE knowledge SET status='十分生疏',next_due='2026-01-01' WHERE id=6")
        p = self.l.plan('morning', '2026-01-03')
        self.assertEqual([t['knowledge_id'] for t in p['tasks'][:2]], [6, 7])

    def test_unfinished_budget_and_rollover(self):
        for i in range(17):
            self.source(name=f'点{i}')
        morning = self.l.plan('morning', '2026-01-01')
        evening = self.l.plan('evening', '2026-01-01')
        self.assertEqual(len(morning['tasks']), 15)
        self.assertEqual(len(evening['tasks']), 2)
        self.assertTrue(all(t['feedback_minutes'] > 0 for t in morning['tasks'] + evening['tasks']))
        self.assertEqual(len({t['knowledge_id'] for t in morning['tasks'] + evening['tasks']}), 17)
        self.assertEqual(evening['backlog'], 15)
        p, tid = self.task('2026-01-01')
        self.l.grade({'answers': [{'task_id': tid, 'result': 'not_done'}]}, '2026-01-01')
        self.assertRaises(ValueError, self.l.grade, {}, '2026-01-01')
        tomorrow = self.l.plan('morning', '2026-01-02')
        self.assertEqual(tomorrow['tasks'][0]['knowledge_id'], morning['tasks'][0]['knowledge_id'])
        self.assertEqual(self.l.one('SELECT COUNT(*) n FROM attempts')['n'], 0)
        self.assertTrue(all(k['status'] == '等待初次复习' for k in self.l.rows('SELECT * FROM knowledge')))

    def test_priority_fairness_and_single_subject(self):
        self.source('数学')
        self.source('物理')
        with self.l.transaction():
            self.l.db.execute("UPDATE knowledge SET status='十分生疏',last_served='2026-01-08' WHERE subject='数学'")
        p = self.l.plan('morning', '2026-01-09')
        self.assertEqual(p['subject'], '物理')  # 等待超过 7 天避免被薄弱科目永久挤占
        self.assertEqual(len({self.point(t['knowledge_id'])['subject'] for t in p['tasks']}), 1)

    def test_atomic_import_and_invalid_quote(self):
        report, p = self.source()
        other = self.root / 'inbox' / '坏证据.md'
        other.write_text('没有该引用', encoding='utf-8')
        p.update(path=str(other), fingerprint=digest(other.read_bytes()))
        self.assertRaises(ValueError, self.l.ingest, p)
        self.assertEqual(self.l.one('SELECT COUNT(*) n FROM sources')['n'], 1)

    def test_amend_rebuild_and_audit(self):
        self.source()
        _, tid = self.task('2026-01-01')
        self.answer(tid, '2026-01-01')
        self.l.amend_attempt(1, {'result': 'fail', 'hint': False, 'reason': '发现独立作答缺少条件'})
        self.assertEqual(self.point()['status'], '十分生疏')
        self.assertIsNone(self.point()['last_advanced'])
        self.assertEqual(self.l.one("SELECT COUNT(*) n FROM audit WHERE action='amend_attempt'")['n'], 1)

    def test_restart_cli_and_backup_restore(self):
        self.source()
        self.l.correct({'knowledge_id': 1, 'text': '章节应为第二章', 'reason': '用户纠正', 'fields': {'chapter': '第二章'}})
        # 独立进程模拟全新聊天，只凭本地持久数据恢复。
        proc = subprocess.run([sys.executable, str(ROOT / 'learning.py'), '--root', str(self.root), 'show', '--subject', '数学'], capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)[0]['chapter'], '第二章')
        result = self.l.backup()
        self.assertEqual(result['sqlite_integrity'], 'ok')
        with zipfile.ZipFile(result['backup']) as z:
            self.assertIn('data/learning.sqlite3', z.namelist())
            self.assertTrue(any(name.startswith('inbox/') for name in z.namelist()))
            restore = self.root / 'restored'
            z.extractall(restore)
        restored = Ledger(restore)
        try:
            self.assertEqual(restored.detail('数学')[0]['chapter'], '第二章')
        finally:
            restored.db.close()

    def test_complete_cli_import_diagnose_grade_review_loop(self):
        def cli(*args):
            proc = subprocess.run([sys.executable, str(ROOT / 'learning.py'), '--root', str(self.root), *args],
                                  capture_output=True, text=True, encoding='utf-8')
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return json.loads(proc.stdout)

        def put(name, value):
            path = self.root / 'work' / name
            path.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
            return str(path)

        original = '数学；一元一次方程。原题 2x+3=11，我写成 x=7；老师提示先两边减去3，再除以2，订正后 x=4。'
        path = self.root / 'inbox' / '真实格式演示.md'
        path.write_text(original, encoding='utf-8')
        scan = cli('scan')[0]
        proposal = {'path': scan['path'], 'fingerprint': scan['fingerprint'], 'subject': '数学', 'chapter': '一元一次方程',
                    'items': [{'name': '等式变形', 'kind': 'error', 'quote': original,
                               'interpretation': '观察到原答 x=7；推测对逆运算顺序不稳，尚需独立诊断。', 'is_inference': True}]}
        imported = cli('import', put('import.json', proposal), '--date', '2026-01-01')
        self.assertEqual(imported['new'], [1])
        p = cli('plan', 'morning', '--date', '2026-01-01')
        tid = p['tasks'][0]['id']
        cli('publish', str(p['id']), put('questions.json', {'questions': [{'task_id': tid,
            'prompt': '解方程 3x-5=10。写出每一步两边所做的相同运算，并将结果代入检验。',
            'solution': '两边加5，3x=15；两边除以非零常数3，x=5。代入 3×5-5=10。',
            'verified': True, 'verification': '线性方程系数3非零，解唯一；代入核对等式成立。', 'transfer': False}]}))
        question_text = (self.root / 'papers' / f"plan-{p['id']}-questions.md").read_text(encoding='utf-8')
        self.assertNotIn('x=5', question_text)
        self.assertNotIn('分钟', question_text)
        self.assertGreater(p['tasks'][0]['answer_minutes'], 0)
        self.assertGreater(p['tasks'][0]['feedback_minutes'], 0)
        result = cli('grade', put('grade.json', {'answers': [{'task_id': tid, 'result': 'independent_pass',
            'answer': '两边加5得3x=15，两边除以3得x=5；代入左边等于10。',
            'feedback': '独立列出同解变形并代入检验，诊断通过。', 'hint': False}]}), '--date', '2026-01-01')
        self.assertEqual(result[0]['knowledge']['next_due'], '2026-01-02')
        self.assertIn('x=5', cli('reveal', str(p['id']))[0]['solution'])
        evening = cli('plan', 'evening', '--date', '2026-04-01')
        self.assertEqual(evening['tasks'][0]['knowledge_id'], 1)
        self.assertEqual(cli('report', '--date', '2026-04-01')['backlog'], 1)


if __name__ == '__main__':
    unittest.main()
