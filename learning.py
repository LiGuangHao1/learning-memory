"""个人学习台账。仅标准库；语义判断由 Codex 提交，脚本校验并持久化。"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import math
import sqlite3
import sys
import zipfile
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
from subject_paths import SUBJECT_TOKENS, subject_folder, intake_folders
from review_runtime import independent_subject, count_status, issued_knowledge_ids, round_key
from mastery import STATES, summarize, apply_manual
RESULTS = ('independent_pass', 'hinted_pass', 'partial', 'fail', 'correction', 'unverified')


def today():
    # 中国标准时间无夏令时；不依赖 Windows 是否安装 IANA tzdata。
    return datetime.now(timezone(timedelta(hours=8))).date().isoformat()


def dumps(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def valid_date(value):
    return date.fromisoformat(value).isoformat()


def digest(content):
    return hashlib.sha256(content).hexdigest()


SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS review_rounds(day TEXT NOT NULL,slot TEXT NOT NULL,extended INTEGER NOT NULL DEFAULT 0,PRIMARY KEY(day,slot));
CREATE TABLE IF NOT EXISTS review_items(day TEXT NOT NULL,slot TEXT NOT NULL,task_id INTEGER NOT NULL,knowledge_id INTEGER NOT NULL,completed INTEGER NOT NULL DEFAULT 0,PRIMARY KEY(day,slot,task_id));
CREATE TABLE IF NOT EXISTS retired_ids(id INTEGER PRIMARY KEY, deleted_on TEXT NOT NULL);
INSERT OR IGNORE INTO meta VALUES('schema_version','1');
CREATE TABLE IF NOT EXISTS sources(
 id INTEGER PRIMARY KEY, fingerprint TEXT UNIQUE NOT NULL, path TEXT NOT NULL,
 content TEXT NOT NULL, imported_on TEXT NOT NULL, learning_date TEXT,
 subject TEXT, chapter TEXT, proposal TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS source_paths(path TEXT PRIMARY KEY, source_id INTEGER NOT NULL REFERENCES sources(id));
CREATE TABLE IF NOT EXISTS knowledge(
 id INTEGER PRIMARY KEY, subject TEXT NOT NULL, chapter TEXT NOT NULL, name TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT '待检验', hint_dependent INTEGER,
 interval_days INTEGER NOT NULL DEFAULT 0, next_due TEXT NOT NULL,
 created_on TEXT NOT NULL, last_advanced TEXT, last_served TEXT,
 UNIQUE(subject,chapter,name));
CREATE TABLE IF NOT EXISTS evidence(
 id INTEGER PRIMARY KEY, knowledge_id INTEGER NOT NULL REFERENCES knowledge(id),
 source_id INTEGER REFERENCES sources(id), kind TEXT NOT NULL, quote TEXT NOT NULL,
 interpretation TEXT NOT NULL, is_inference INTEGER NOT NULL DEFAULT 0, created_on TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS pending(
 id INTEGER PRIMARY KEY, source_id INTEGER REFERENCES sources(id), payload TEXT NOT NULL,
 reason TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open', resolution TEXT);
CREATE TABLE IF NOT EXISTS plans(
 id INTEGER PRIMARY KEY, day TEXT NOT NULL, slot TEXT NOT NULL, subject TEXT,
 budget REAL NOT NULL, backlog INTEGER NOT NULL, created_on TEXT NOT NULL,
 UNIQUE(day,slot));
CREATE TABLE IF NOT EXISTS tasks(
 id INTEGER PRIMARY KEY, plan_id INTEGER NOT NULL REFERENCES plans(id),
 knowledge_id INTEGER NOT NULL REFERENCES knowledge(id),
 answer_minutes REAL NOT NULL, feedback_minutes REAL NOT NULL,
 status TEXT NOT NULL DEFAULT 'pending', prompt TEXT, solution TEXT,
 verified INTEGER NOT NULL DEFAULT 0, verification TEXT, transfer INTEGER NOT NULL DEFAULT 0,
 revealed_on TEXT, actual_answer REAL, actual_feedback REAL);
CREATE TABLE IF NOT EXISTS attempts(
 id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL REFERENCES tasks(id),
 knowledge_id INTEGER NOT NULL REFERENCES knowledge(id), day TEXT NOT NULL,
 requested_result TEXT NOT NULL, result TEXT NOT NULL, answer TEXT NOT NULL,
 feedback TEXT NOT NULL, hint INTEGER NOT NULL, transfer INTEGER NOT NULL,
 gap_days INTEGER NOT NULL, advanced INTEGER NOT NULL, created_on TEXT NOT NULL,
 UNIQUE(task_id,day));
CREATE TABLE IF NOT EXISTS memory_models(
 subject TEXT PRIMARY KEY, updated_on TEXT NOT NULL, history_hash TEXT NOT NULL, model_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS memory_states(
 knowledge_id INTEGER PRIMARY KEY REFERENCES knowledge(id), subject TEXT NOT NULL,
 updated_on TEXT NOT NULL, state_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS label_changes(
 id INTEGER PRIMARY KEY, knowledge_id INTEGER NOT NULL REFERENCES knowledge(id),
 day TEXT NOT NULL, slot TEXT NOT NULL, label TEXT, reason TEXT NOT NULL,
 after_attempt_id INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS audit(
 id INTEGER PRIMARY KEY, day TEXT NOT NULL, action TEXT NOT NULL, details TEXT NOT NULL);
"""


class Ledger:
    def __init__(self, root=ROOT):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        for folder in ('data', 'work', 'reports', 'papers', 'backups', 'inbox'):
            (self.root / folder).mkdir(exist_ok=True)
        self.config = json.loads((self.root / 'config.json').read_text(encoding='utf-8'))
        from memory_model import settings
        settings(self.config)
        self.independent_subject = independent_subject(self.config)
        intervals = self.config['intervals_days']
        require(intervals and all(type(x) is int and x > 0 for x in intervals)
                and intervals == sorted(set(intervals)) and intervals[0] == 1,
                '间隔必须从 1 开始，为递增正整数')
        require(self.config['timezone'] == 'Asia/Shanghai', '初版仅支持 Asia/Shanghai')
        require(0 < self.config['answer_fraction'] < 1, '作答比例必须在 0 和 1 之间')
        for key in ('morning_minutes', 'evening_minutes', 'morning_task_minutes', 'evening_task_minutes', 'fairness_days'):
            require(isinstance(self.config[key], (int, float)) and math.isfinite(self.config[key]) and self.config[key] > 0, f'{key} 必须为正数')
        self.db = sqlite3.connect(self.root / 'data' / 'learning.sqlite3')
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA foreign_keys=ON')
        self.db.executescript(SCHEMA)
        for table, fields in {'review_items': {'subject': 'TEXT', 'result': 'TEXT', 'knowledge_name': 'TEXT', 'feedback': 'TEXT', 'transfer': 'INTEGER DEFAULT 0'},
                              'retired_ids': {'subject':'TEXT','name':'TEXT','created_on':'TEXT','deleted_slot':'TEXT'},
                              'knowledge': {'label_source':"TEXT DEFAULT 'automatic'",'total_test_count':'INTEGER DEFAULT 0','correct_count':'INTEGER DEFAULT 0','test_count':'INTEGER DEFAULT 0','correct_rate':'REAL',
                                            'initial_mastery_on':'TEXT','archive_ready_on':'TEXT','archived_on':'TEXT','archive_path':'TEXT'}}.items():
            existing = {r[1] for r in self.db.execute(f'PRAGMA table_info({table})')}
            for name, kind in fields.items():
                if name not in existing:
                    self.db.execute(f'ALTER TABLE {table} ADD COLUMN {name} {kind}')
        for table, column in (('review_rounds','requested_at'),('review_items','received_at')):
            if column in {r[1] for r in self.db.execute(f'PRAGMA table_info({table})')}:
                self.db.execute(f'ALTER TABLE {table} DROP COLUMN {column}')
        self.db.commit()

    @contextmanager
    def transaction(self):
        with self.db:
            yield

    def rows(self, sql, args=()):
        return [dict(r) for r in self.db.execute(sql, args)]

    def one(self, sql, args=()):
        row = self.db.execute(sql, args).fetchone()
        return dict(row) if row else None

    def audit(self, action, details):
        self.db.execute('INSERT INTO audit(day,action,details) VALUES(?,?,?)',
                        (today(), action, dumps(details)))

    def relocate_project_paths(self):
        """Add source aliases after restoring on another drive or operating system."""
        roots={'inbox','subject','EnglishWeakPoints'}
        linked=0
        with self.transaction():
            for row in self.rows('SELECT * FROM source_paths'):
                parts=row['path'].replace(chr(92),'/').split('/')
                indexes=[i for i,p in enumerate(parts) if p in roots]
                if not indexes:continue
                relative=Path(*parts[indexes[-1]:])
                if '..' in relative.parts:continue
                target=(self.root/relative).resolve()
                require(target.is_relative_to(self.root),'来源路径不在当前项目内')
                existing=self.one('SELECT source_id FROM source_paths WHERE path=?',(str(target),))
                require(not existing or existing['source_id']==row['source_id'],'恢复后的来源路径冲突，未覆盖')
                if not existing:
                    self.db.execute('INSERT INTO source_paths(path,source_id) VALUES(?,?)',(str(target),row['source_id']))
                    linked+=1
            for k in self.rows('SELECT id,archive_path FROM knowledge WHERE archive_path IS NOT NULL'):
                relative=Path(k['archive_path'].replace(chr(92),'/'))
                target=(self.root/relative).resolve()
                require(target.is_relative_to(self.root),'归档路径不在当前项目内')
                self.db.execute('UPDATE knowledge SET archive_path=? WHERE id=?',(str(relative),k['id']))
            self.audit('relocate_project_paths',{'linked':linked,'original_paths_preserved':True})
        return {'source_paths_linked':linked,'original_paths_preserved':True}

    def relocate_subject_paths(self):
        updates=[]
        with self.transaction():
            for token in SUBJECT_TOKENS.values():
                old=self.root/(token+'WeakPoints');new=self.root/'subject'/token/(token+'WeakPoints')
                for row in self.rows('SELECT * FROM source_paths'):
                    path=Path(row['path'])
                    if not path.is_relative_to(old):continue
                    target=new/path.relative_to(old)
                    existing=self.one('SELECT source_id FROM source_paths WHERE path=?',(str(target),))
                    require(not existing or existing['source_id']==row['source_id'],'新来源路径冲突，未覆盖')
                    self.db.execute('INSERT OR IGNORE INTO source_paths(path,source_id) VALUES(?,?)',(str(target),row['source_id']))
                    updates.append(str(target))
                for k in self.rows('SELECT id,archive_path FROM knowledge WHERE archive_path IS NOT NULL'):
                    path=Path(k['archive_path'])
                    if path.parts and path.parts[0]==token+'AlreadyDone':
                        target=Path('subject')/token/path
                        require((self.root/target).exists(),'归档文件在新路径缺失，未改写')
                        self.db.execute('UPDATE knowledge SET archive_path=? WHERE id=?',(str(target),k['id']))
            self.audit('relocate_subject_paths',{'new_source_aliases':updates,'original_paths_preserved':True})
        return {'source_paths_linked':len(updates),'original_paths_preserved':True}

    def source_file(self, path):
        path = (self.root / path).resolve()
        require(any(path.is_relative_to(folder) for folder in intake_folders(self.root)) and path.suffix.lower() == '.md'
                and path.name != 'README.md', '只能导入 inbox 或 subject/学科/学科WeakPoints 下的学习 Markdown')
        raw = path.read_bytes()
        return path, raw.decode('utf-8-sig'), digest(raw)

    def scan(self):
        result = []
        for path in sorted(path for folder in intake_folders(self.root) for path in folder.rglob('*.md')):
            if path.name == 'README.md' or path.name.casefold().startswith('haveread'):
                continue
            p, content, fp = self.source_file(path)
            old = self.one('SELECT s.* FROM source_paths p JOIN sources s ON s.id=p.source_id WHERE p.path=?', (str(p),))
            known = self.one('SELECT id FROM sources WHERE fingerprint=?', (fp,))
            status = 'changed' if old and old['fingerprint'] != fp else ('duplicate' if known else 'new')
            entry = {'path': str(p.relative_to(self.root)), 'fingerprint': fp, 'status': status}
            if status == 'changed':
                entry['previous_fingerprint'] = old['fingerprint']
                entry['diff'] = '\n'.join(difflib.unified_diff(old['content'].splitlines(), content.splitlines(), fromfile='已导入', tofile='当前文件', lineterm=''))
            result.append(entry)
        return result

    def _pending(self, sid, payload, reason):
        cur = self.db.execute('INSERT INTO pending(source_id,payload,reason) VALUES(?,?,?)', (sid, dumps(payload), reason))
        return cur.lastrowid

    def _item(self, sid, subject, chapter, content, item, day):
        require(isinstance(item.get('quote'), str) and item['quote'].strip() and item['quote'] in content,
                '每条证据 quote 必须是原始 Markdown 中的非空逐字引用')
        require(item.get('kind') in ('observation', 'error', 'hint', 'question', 'self_report', 'correction'), '证据 kind 无效')
        require(isinstance(item.get('interpretation'), str), '缺少 interpretation')
        require(type(item.get('is_inference')) is bool, '必须明确 is_inference')
        if not subject or item.get('uncertain'):
            return {'pending': self._pending(sid, item, '科目未知' if not subject else '知识点匹配不确定')}
        kid = item.get('knowledge_id')
        if kid is not None:
            k = self.one('SELECT * FROM knowledge WHERE id=?', (kid,))
            require(k and k['subject'] == subject, '知识点不存在或跨科目：禁止合并')
            mode = 'updated'
        else:
            name = str(item.get('name', '')).strip()
            require(name, '新知识点缺少名称')
            ch = str(item.get('chapter') or chapter or '未知').strip()
            match = self.one('SELECT id FROM knowledge WHERE subject=? AND chapter=? AND name=?', (subject, ch, name))
            if match:
                return {'pending': self._pending(sid, item, '已有同名知识点，请明确 knowledge_id 后追加证据')}
            next_id = self.one('SELECT MAX(id) n FROM (SELECT id FROM knowledge UNION ALL SELECT id FROM retired_ids)')['n'] or 0
            cur = self.db.execute('INSERT INTO knowledge(id,subject,chapter,name,status,next_due,created_on) VALUES(?,?,?,?,?,?,?)', (next_id + 1, subject, ch, name, STATES[0],day,day))
            kid, mode = cur.lastrowid, 'new'
        self.db.execute('INSERT INTO evidence(knowledge_id,source_id,kind,quote,interpretation,is_inference,created_on) VALUES(?,?,?,?,?,?,?)',
                        (kid, sid, item['kind'], item['quote'], item['interpretation'], item['is_inference'], day))
        return {mode: kid}

    def ingest(self, proposal, day=None):
        day = valid_date(day or today())
        path, content, fp = self.source_file(proposal['path'])
        require(proposal.get('fingerprint') == fp, '文件已变化，请重新 scan 和阅读')
        old = self.one('SELECT s.* FROM source_paths p JOIN sources s ON s.id=p.source_id WHERE p.path=?', (str(path),))
        if old and old['fingerprint'] != fp:
            require(proposal.get('accept_revision_of') == old['fingerprint'], '同路径内容变化：先展示 scan 差异，确认后填写 accept_revision_of；只导入新增证据')
        known = self.one('SELECT id FROM sources WHERE fingerprint=?', (fp,))
        with self.transaction():
            if known:
                self.db.execute('INSERT OR REPLACE INTO source_paths VALUES(?,?)', (str(path), known['id']))
                return {'new': [], 'updated': [], 'skipped': [str(path)], 'pending': []}
            subject = proposal.get('subject')
            subject = subject.strip() if isinstance(subject, str) and subject.strip() not in ('', '未知') else None
            learning_date = proposal.get('learning_date')
            if learning_date and learning_date != '未知':
                valid_date(learning_date)
            else:
                learning_date = None
            chapter = proposal.get('chapter') or '未知'
            cur = self.db.execute('INSERT INTO sources(fingerprint,path,content,imported_on,learning_date,subject,chapter,proposal) VALUES(?,?,?,?,?,?,?,?)',
                                  (fp, str(path), content, day, learning_date, subject, chapter, dumps(proposal)))
            sid = cur.lastrowid
            self.db.execute('INSERT OR REPLACE INTO source_paths VALUES(?,?)', (str(path), sid))
            report = {'new': [], 'updated': [], 'skipped': [], 'pending': []}
            items = proposal.get('items', [])
            if not items:
                report['pending'].append(self._pending(sid, {}, '无可确定知识点，请补充内容或科目'))
            for item in items:
                result = self._item(sid, subject, chapter, content, item, day)
                for key, value in result.items():
                    report[key].append(value)
            self.audit('import', {'source_id': sid, 'report': report})
        return report

    def resolve(self, pending_id, resolution):
        p = self.one("SELECT * FROM pending WHERE id=? AND status='open'", (pending_id,))
        require(p, '没有此待确认项目或已经处理')
        s = self.one('SELECT * FROM sources WHERE id=?', (p['source_id'],))
        with self.transaction():
            if resolution.get('dismiss_reason'):
                result = {'dismissed': pending_id}
            else:
                subject = resolution.get('subject') or s['subject']
                require(subject and subject != '未知', '请提供已确认科目')
                item = resolution.get('item') or json.loads(p['payload'])
                require(not item.get('uncertain'), '请先确认匹配')
                result = self._item(s['id'], subject, s['chapter'], s['content'], item, today())
                require('pending' not in result, '请明确已有知识点编号')
            self.db.execute("UPDATE pending SET status='resolved',resolution=? WHERE id=?", (dumps(resolution), pending_id))
            self.audit('resolve', {'pending_id': pending_id, 'result': result})
        return result

    def stats(self, day=None):
        day = valid_date(day or today())
        return self.rows('''SELECT subject,COUNT(*) total,
            SUM(status='等待初次复习') untested,SUM(status='十分生疏') weak,
            SUM(status='比较熟练') proficient,SUM(status='初步掌握未归档') mastered,
            SUM(status='完全掌握已归档') archived,SUM(archived_on IS NULL AND next_due<=?) due,
            MIN(CASE WHEN archived_on IS NULL THEN next_due END) earliest_due,MAX(last_served) last_served
            FROM knowledge GROUP BY subject ORDER BY subject''', (day,))

    def detail(self, subject, kid=None):
        points = self.rows('SELECT * FROM knowledge WHERE subject=?' + (' AND id=?' if kid else '') + ' ORDER BY next_due,id', (subject, kid) if kid else (subject,))
        for k in points:
            k['evidence'] = self.rows('SELECT e.*,s.path,s.learning_date FROM evidence e LEFT JOIN sources s ON e.source_id=s.id WHERE knowledge_id=? ORDER BY e.id', (k['id'],))
            k['label_changes']=self.rows('SELECT * FROM label_changes WHERE knowledge_id=? ORDER BY day,id',(k['id'],))
            k['attempts'] = self.rows('SELECT * FROM attempts WHERE knowledge_id=? ORDER BY day,id', (k['id'],))
        return points

    def _estimate(self, subject, slot):
        budget = self.config[f'{slot}_minutes']
        rows = self.rows('''SELECT t.actual_answer,t.actual_feedback FROM tasks t JOIN plans p ON t.plan_id=p.id
            WHERE p.subject=? AND p.slot=? AND t.actual_answer IS NOT NULL AND t.actual_feedback IS NOT NULL
            ORDER BY t.id DESC LIMIT 10''', (subject, slot))
        if len(rows) >= 3:
            answer = sum(r['actual_answer'] for r in rows) / len(rows)
            feedback = sum(r['actual_feedback'] for r in rows) / len(rows)
            # 以实际总耗时和比例调整；至少保留 20% 反馈时间。
            total = max(1, answer + feedback)
            ratio = min(.8, max(.3, answer / (answer + feedback)))
        else:
            total = self.config[f'{slot}_task_minutes']
            ratio = self.config['answer_fraction']
        answer = round(total * ratio, 2)
        return answer, round(total - answer, 2)

    def plan(self, slot, day=None, subject_filter=None, batch=0, lookahead=0):
        self.archive_due()
        day = valid_date(day or today())
        require(slot in ('morning', 'evening'), '时段须 morning 或 evening')
        require(lookahead in (0, 1, 2), '提前窗口只能为0、1或2天')
        cutoff = (date.fromisoformat(day) + timedelta(days=lookahead)).isoformat()
        base_slot = slot
        general_slot = f'{slot}:*:{batch}' if batch else slot
        slot = f'{slot}:{subject_filter}:{batch}' if subject_filter else general_slot
        existing = self.one('SELECT * FROM plans WHERE day=? AND slot=?', (day, slot))
        # A plan created by the old automatic picker may belong to independent engineering.
        # Keep its task IDs available for resumption through the independent entry point.
        if not subject_filter and existing and existing['subject'] == self.independent_subject:
            slot = general_slot + ':default'
            existing = self.one('SELECT * FROM plans WHERE day=? AND slot=?', (day, slot))
        elif subject_filter == self.independent_subject and not existing:
            existing = self.one('SELECT * FROM plans WHERE day=? AND slot=? AND subject=?',
                                (day, general_slot, self.independent_subject))
        if existing:
            return self.get_plan(existing['id'])
        scope_operator = 'IS' if subject_filter == self.independent_subject else 'IS NOT'
        # 前一天未交的任务顺延重排，旧题保留为 deferred；没有任何错误测试记录。
        with self.transaction():
            self.db.execute(f"""UPDATE tasks SET status='deferred' WHERE status='pending'
                AND plan_id IN (SELECT id FROM plans WHERE day<? AND subject {scope_operator} ?)""",
                (day, self.independent_subject))
        # 已在未完成计划中的点不会重复占用新时段；仍计入积压。
        due = self.rows(f'''SELECT k.* FROM knowledge k WHERE k.subject {scope_operator} ?
            AND archived_on IS NULL AND next_due<=? AND NOT EXISTS(
            SELECT 1 FROM tasks t JOIN plans p ON p.id=t.plan_id WHERE t.knowledge_id=k.id
            AND t.status='pending' AND p.day<=?)''', (self.independent_subject, cutoff, day))
        all_due = self.one(f'''SELECT COUNT(*) n FROM knowledge WHERE subject {scope_operator} ?
            AND archived_on IS NULL AND next_due<=?''', (self.independent_subject, day))['n']
        grouped = {}
        for k in due:
            if subject_filter and k['subject'] != subject_filter:
                continue
            grouped.setdefault(k['subject'], []).append(k)
        subject = None
        selected = []
        if grouped:
            def subject_rank(s):
                points = grouped[s]
                served = self.one('SELECT MAX(last_served) served,MIN(created_on) created FROM knowledge WHERE subject=?', (s,))
                waiting = (date.fromisoformat(day) - date.fromisoformat(served['served'] or served['created'])).days
                return (0 if waiting >= self.config['fairness_days'] else 1,
                        -waiting if waiting >= self.config['fairness_days'] else 0,
                        0 if any(k['status'] == STATES[1] for k in points) else 1,
                        min(k['next_due'] for k in points), served['served'] or '', s)
            subject = min(grouped, key=subject_rank)
            selected = sorted(grouped[subject], key=lambda k: (0 if k['next_due'] <= day else 1, 0 if k['status'] == STATES[1] else 1, k['next_due'], k['id']))
        counting = count_status(self.db, base_slot, day, subject_filter, self.independent_subject)
        reserved = self.one(f'''SELECT COUNT(*) n FROM tasks t JOIN plans p ON p.id=t.plan_id
            WHERE p.day=? AND (p.slot=? OR p.slot LIKE ?) AND p.subject {scope_operator} ? AND t.status='pending'
            AND NOT EXISTS(SELECT 1 FROM review_items r WHERE r.day=? AND r.slot=? AND r.task_id=t.id)''',
            (day, base_slot, base_slot + ':%', self.independent_subject, day, base_slot))['n']
        capacity = max(0, counting['limit'] - counting['issued_count'] - reserved)
        seen = issued_knowledge_ids(self.db, base_slot, day, subject_filter, self.independent_subject)
        selected = [k for k in selected if k['id'] not in seen]
        budget = 0  # legacy column; counting mode does not use minute budgets
        a, f = self._estimate(subject, base_slot)
        selected = selected[:capacity]
        with self.transaction():
            cur = self.db.execute('INSERT INTO plans(day,slot,subject,budget,backlog,created_on) VALUES(?,?,?,?,?,?)', (day, slot, subject, budget, max(0, all_due - sum(k['next_due'] <= day for k in selected)), today()))
            pid = cur.lastrowid
            for k in selected:
                next_tid = self.one('SELECT MAX(id) n FROM (SELECT id FROM tasks UNION ALL SELECT task_id id FROM review_items)')['n'] or 0
                self.db.execute('INSERT INTO tasks(id,plan_id,knowledge_id,answer_minutes,feedback_minutes) VALUES(?,?,?,?,?)', (next_tid + 1, pid, k['id'], a, f))
                self.db.execute('UPDATE knowledge SET last_served=? WHERE id=?', (day, k['id']))
            self.audit('plan', {'plan_id': pid})
        return self.get_plan(pid)

    def issue(self, task_id):
        return self.issue_window([task_id])[0]

    def issue_window(self, task_ids):
        require(1 <= len(task_ids) <= 10 and len(set(task_ids)) == len(task_ids), '每窗须有1至10个不同任务')
        with self.transaction():
            if len(task_ids) > 1:
                placeholders = ','.join('?' for _ in task_ids)
                scopes = self.rows(f'''SELECT DISTINCT (p.subject IS ?) AS independent
                    FROM tasks t JOIN plans p ON p.id=t.plan_id WHERE t.id IN ({placeholders})''',
                    (self.independent_subject, *task_ids))
                require(len(scopes) <= 1, '独立轮次需单独发题，请按轮次分别提交窗口')
            return [self._issue_task(task_id) for task_id in task_ids]

    def _issue_task(self, task_id):
        """Reserve a displayed question under the same CLI process lock as grading."""
        t = self.one('SELECT t.*,p.day,p.slot,p.subject FROM tasks t JOIN plans p ON p.id=t.plan_id WHERE t.id=?', (task_id,))
        require(t and t['prompt'], '题目不存在或未发布')
        require(self.one('SELECT archived_on FROM knowledge WHERE id=?',(t['knowledge_id'],))['archived_on'] is None,'该知识点已完全掌握，停止出题')
        day, slot = t['day'], t['slot'].split(':')[0]
        require(day == today(), '旧日计划须按当天重排，不能计入旧轮次')
        prior = self.one('SELECT * FROM review_items WHERE day=? AND slot=? AND task_id=?', (day, slot, task_id))
        if prior:
            require(not prior['completed'], '题目已完成，不重复展示或计数')
            return {'task_id': task_id, 'duplicate': True, 'prompt': t['prompt']}
        status = count_status(self.db, slot, day, t['subject'], self.independent_subject)
        require(status['can_issue'], status['message'] or '本轮已达到默认题量，明确继续后才可追加')
        require(t['status'] == 'pending', '题目已完成或已顺延')
        require(t['knowledge_id'] not in issued_knowledge_ids(self.db, slot, day, t['subject'], self.independent_subject),
                '同轮同知识点已出题，不重复计数')
        self.db.execute('INSERT OR IGNORE INTO review_rounds(day,slot) VALUES(?,?)', (day,round_key(slot,t['subject'],self.independent_subject)))
        self.db.execute('INSERT INTO review_items(day,slot,task_id,knowledge_id,subject) VALUES(?,?,?,?,?)', (day,slot,task_id,t['knowledge_id'],t['subject']))
        return {'task_id': task_id, 'knowledge_id': t['knowledge_id'], 'prompt': t['prompt']}

    def get_plan(self, pid):
        p = self.one('SELECT * FROM plans WHERE id=?', (pid,))
        require(p, '计划不存在')
        p['tasks'] = self.rows('''SELECT t.id,t.knowledge_id,k.name,k.chapter,k.status knowledge_status,
            t.answer_minutes,t.feedback_minutes,t.status,t.prompt,t.verified,t.verification,t.transfer
            FROM tasks t JOIN knowledge k ON k.id=t.knowledge_id WHERE plan_id=? ORDER BY t.id''', (pid,))
        p['total_minutes'] = round(sum(t['answer_minutes'] + t['feedback_minutes'] for t in p['tasks']), 2)
        return p

    def remove_review_timestamps(self):
        """Remove only known obsolete review clock files; calendar dates stay intact."""
        removed=[]
        data=(self.root/'data').resolve()
        for slot in ('morning','evening'):
            for path in data.glob(f'review-????-??-??-{slot}.json'):
                require(path.resolve().is_relative_to(data),'旧计时文件路径超出台账目录')
                content=json.loads(path.read_text(encoding='utf-8'))
                if 'started_at' in content:
                    path.unlink();removed.append(path.name)
        return {'removed_clock_files':removed,'timestamp_columns_removed':True,'automatic_slot_detection':'preserved'}

    def publish(self, pid, questions):
        p = self.get_plan(pid)
        require({q['task_id'] for q in questions} == {t['id'] for t in p['tasks']} and len(questions) == len(p['tasks']), '必须逐一提供计划中的所有题目')
        with self.transaction():
            for q in questions:
                t = self.one('SELECT * FROM tasks WHERE id=?', (q['task_id'],))
                require(not t['prompt'], '已发布题目不可覆盖，请保留原卷')
                for key in ('prompt', 'solution', 'verification'):
                    require(isinstance(q.get(key), str) and q[key].strip(), f'缺少 {key}')
                require(type(q.get('verified')) is bool and type(q.get('transfer')) is bool, 'verified/transfer 必须为布尔值')
                self.db.execute('UPDATE tasks SET prompt=?,solution=?,verified=?,verification=?,transfer=? WHERE id=?', (q['prompt'], q['solution'], q['verified'], q['verification'], q['transfer'], q['task_id']))
            self.audit('publish', {'plan_id': pid})
        self.render(pid)
        return {'questions': str(self.root / 'papers' / f'plan-{pid}-questions.md'), 'solutions': str(self.root / 'papers' / f'plan-{pid}-solutions.md')}

    def render(self, pid):
        p = self.get_plan(pid)
        lines = [f"# {p['day']} {'早上' if p['slot'].startswith('morning') else '晚上'}复习 · {p['subject'] or '暂无到期项目'}", '',
                 '每题提交原始答案和获得的提示。未做请说明未完成；不要提前阅读解析。', '']
        solutions = [f'# 计划 {pid} 解析（提交答案后读取）', '']
        for t in p['tasks']:
            lines += [f"## 题 {t['id']} · K{t['knowledge_id']:04d} · {t['chapter']} / {t['name']}", '',
                      ('已核对条件与解答。' if t['verified'] else '待核实：本题不用于更新掌握程度。'), '', t['prompt'] or '待 Codex 根据该知识点证据编题。', '']
            row = self.one('SELECT solution,verification FROM tasks WHERE id=?', (t['id'],))
            solutions += [f"## 题 {t['id']} · K{t['knowledge_id']:04d}", '', row['solution'] or '待编写', '', '核对依据：' + (row['verification'] or '未核实'), '']
        (self.root / 'papers' / f'plan-{pid}-questions.md').write_text('\n'.join(lines), encoding='utf-8')
        (self.root / 'papers' / f'plan-{pid}-solutions.md').write_text('\n'.join(solutions), encoding='utf-8')

    def grade(self, payload, day=None):
        day = valid_date(day or today())
        require(payload.get('answers'), '没有答案或结果，保持待完成；不能推测成绩')
        report = []
        memory_ids=set();memory_subjects=set()
        with self.transaction():
            for entry in payload['answers']:
                t = self.one('SELECT t.*,p.day plan_day FROM tasks t JOIN plans p ON p.id=t.plan_id WHERE t.id=?', (entry['task_id'],))
                require(t and t['prompt'], '题目不存在或尚未发布')
                require(day >= t['plan_day'], '测试日期不能早于计划日期')
                if entry.get('result') == 'not_done':
                    report.append({'task_id': t['id'], 'status': 'pending', 'message': '未完成，不计错'})
                    continue
                requested = entry['result']
                require(requested in RESULTS, '结果无效')
                require(isinstance(entry.get('answer'), str) and entry['answer'].strip(), '必须保留原始作答，不能凭“做完了”判分')
                require(isinstance(entry.get('feedback'), str) and entry['feedback'].strip(), '必须记录批改依据和订正建议')
                require(type(entry.get('hint')) is bool, '必须注明是否使用提示')
                require(requested != 'hinted_pass' or entry['hint'], 'hinted_pass 必须注明 hint=true')
                previous = self.one('SELECT * FROM attempts WHERE task_id=? AND day=?', (t['id'], day))
                if previous:
                    require(previous['answer'] == entry['answer'] and previous['requested_result'] == requested and previous['hint'] == entry['hint'] and previous['feedback'] == entry['feedback'], '同题同日已有结果；订正请用 correct，错误判分请通过 amend-attempt 更正')
                    report.append({'task_id': t['id'], 'skipped': '重复批改'})
                    continue
                k = self.one('SELECT * FROM knowledge WHERE id=?', (t['knowledge_id'],))
                latest = self.one('SELECT MAX(day) day FROM attempts WHERE knowledge_id=?', (k['id'],))['day']
                require(not latest or day >= latest, '不支持倒序补录测试；请按日期顺序提交')
                result = requested
                if not t['verified']:
                    result = 'unverified'
                elif t['revealed_on'] or t['status'] == 'completed':
                    result = 'correction'  # 同一题重做不充当新的间隔复测
                elif self.one('SELECT id FROM tasks WHERE knowledge_id=? AND revealed_on=? LIMIT 1', (t['knowledge_id'], day)):
                    result = 'correction'
                elif entry['hint'] and result == 'independent_pass':
                    result = 'hinted_pass'
                prior = self.one("SELECT day FROM attempts WHERE knowledge_id=? AND result NOT IN ('correction','unverified') ORDER BY day DESC,id DESC LIMIT 1", (k['id'],))
                gap = (date.fromisoformat(day) - date.fromisoformat(prior['day'])).days if prior else 0
                advanced = result == 'independent_pass' and k['last_advanced'] != day
                self.db.execute('INSERT INTO attempts(task_id,knowledge_id,day,requested_result,result,answer,feedback,hint,transfer,gap_days,advanced,created_on) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                                (t['id'], k['id'], day, requested, result, entry['answer'], entry['feedback'], entry['hint'], t['transfer'], gap, advanced, today()))
                self.db.execute("UPDATE tasks SET status='completed' WHERE id=?", (t['id'],))
                self.db.execute('UPDATE review_items SET completed=1,result=?,knowledge_name=?,feedback=?,transfer=? WHERE task_id=?', (result,k['name'],entry['feedback'],t['transfer'],t['id']))
                self._rebuild(k['id'])
                if result in ('independent_pass','hinted_pass','partial','fail'):
                    memory_ids.add(k['id']);memory_subjects.add(k['subject'])
                for field in ('actual_answer', 'actual_feedback'):
                    if entry.get(field) is not None:
                        require(isinstance(entry[field], (float, int)) and math.isfinite(entry[field]) and entry[field] > 0, '实际耗时必须为正数分钟')
                        self.db.execute(f'UPDATE tasks SET {field}=? WHERE id=?', (entry[field], t['id']))
                report.append({'task_id': t['id'], 'result': result, 'answer': entry['answer'],
                               'feedback': entry['feedback'], 'hint': entry['hint'],
                               'knowledge': self.one('SELECT * FROM knowledge WHERE id=?', (k['id'],))})
                updated=report[-1]['knowledge']
                if updated['archive_ready_on']:
                    report[-1]['archive_pending']=True
                    report[-1]['message']='90天复测通过，停止复习；下一轮开始时导出归档，完整历史保留。'
            if memory_ids and self.config.get('memory_model',{}).get('enabled',True):
                report[0]['memory_update_required']={'subjects':sorted(memory_subjects),'knowledge_ids':sorted(memory_ids),
                    'message':'轮末入账完成后由Codex读取memory-context分析曲线，再提交memory-apply；本地不自动拟合。'}
            self.audit('grade', report)
        path = self.root / 'reports' / f'grade-{day}-{self.db.execute("SELECT MAX(id) FROM audit").fetchone()[0]}.md'
        path.write_text('# 批改与排期报告\n\n```json\n' + dumps(report) + '\n```\n', encoding='utf-8')
        return report

    def _export_memory(self, subjects, result):
        from memory_service import export
        try:result['memory_files']=export(self,subjects)
        except OSError as exc:result['memory_export_warning']='曲线参数已保存，但摘要文件导出失败：'+str(exc)

    def memory_context(self,subject,kids=None):
        from memory_service import context
        return context(self,subject,today(),kids)

    def apply_memory(self,payload):
        from memory_service import apply
        with self.transaction():
            result=apply(self,payload,today())
        self._export_memory([payload['subject']],result)
        return result

    def memory_status(self,subject=None,kid=None,day=None):
        from memory_service import status
        return status(self,valid_date(day or today()),subject,kid)

    def _rebuild(self, kid):
        k=self.one('SELECT * FROM knowledge WHERE id=?',(kid,))
        history=self.rows('SELECT * FROM attempts WHERE knowledge_id=? ORDER BY day,id',(kid,))
        state=summarize(history,self.config.get('accuracy_window',10),self.config['intervals_days'],k['created_on'])
        state=apply_manual(state,history,self.rows('SELECT * FROM label_changes WHERE knowledge_id=? ORDER BY day,id',(kid,)))
        for a in state.pop('attempt_updates'):
            self.db.execute('UPDATE attempts SET advanced=?,gap_days=? WHERE id=?',(a['advanced'],a['gap_days'],a['id']))
        state['archived_on']=state['archive_ready_on']
        keys=list(state)
        self.db.execute('UPDATE knowledge SET '+','.join(key+'=?' for key in keys)+' WHERE id=?',tuple(state[key] for key in keys)+(kid,))
        if state['archived_on']:
            self.db.execute("UPDATE tasks SET status='archived' WHERE knowledge_id=? AND status='pending'",(kid,))

    def reclassify(self):
        with self.transaction():
            for k in self.rows('SELECT id FROM knowledge ORDER BY id'):
                self._rebuild(k['id'])
            self.db.execute("UPDATE tasks SET status='deferred' WHERE status='pending' AND knowledge_id IN (SELECT k.id FROM knowledge k JOIN plans p ON p.id=tasks.plan_id WHERE k.id=tasks.knowledge_id AND k.next_due>date(p.day,'+2 days'))")
            self.audit('reclassify',{'accuracy_window':self.config.get('accuracy_window',10),'policy':'correct_frequency_archive'})
        return {'subjects':self.stats(),'accuracy_window':self.config.get('accuracy_window',10)}

    def archive_due(self):
        exported=[]
        # A corrected grade may revoke an earlier archival decision; keep its historical export.
        for k in self.rows('SELECT * FROM knowledge WHERE archived_on IS NULL AND archive_path IS NOT NULL'):
            target=(self.root/k['archive_path']).resolve()
            require(target.is_relative_to(self.root.resolve()),'归档路径必须位于项目内')
            if target.exists():
                saved=json.loads(target.read_text(encoding='utf-8'))
                saved['archive_active']=False
                saved['archive_withdrawal']={'status':k['status'],'reason':'有效测试更正后重算，已恢复排期'}
                target.write_text(dumps(saved),encoding='utf-8')
                target.with_suffix('.md').write_text(f"# {k['name']}\n\n归档已撤回，当前状态：{k['status']}。完整历史保留在同名JSON，复习以本地台账为准。\n",encoding='utf-8')
            with self.transaction():
                self.db.execute('UPDATE knowledge SET archive_path=NULL WHERE id=?',(k['id'],))
                self.audit('withdraw_archive',{'knowledge_id':k['id'],'path':str(target)})
        for k in self.rows('SELECT * FROM knowledge WHERE archived_on IS NOT NULL AND archive_path IS NULL ORDER BY id'):
            token=SUBJECT_TOKENS.get(k['subject'],k['subject'])
            require(token and not any(c in token for c in '<>:"/\\|?*') and token not in ('.','..'),'无效归档科目目录名')
            folder=subject_folder(self.root,k['subject'],'AlreadyDone');folder.mkdir(parents=True,exist_ok=True)
            base=folder/f"K{k['id']:04d}"
            point=self.detail(k['subject'],k['id'])[0]
            point['label_changes']=self.rows('SELECT * FROM label_changes WHERE knowledge_id=? ORDER BY id',(k['id'],))
            point['archive_active']=True
            point['archive_policy']='停止复习，完整历史保留；归档不是物理删除'
            point['tasks']=self.rows('SELECT * FROM tasks WHERE knowledge_id=? ORDER BY id',(k['id'],))
            point['sources']=self.rows('SELECT DISTINCT s.* FROM sources s JOIN evidence e ON e.source_id=s.id WHERE e.knowledge_id=?',(k['id'],))
            target=base.with_suffix('.json');temporary=base.with_suffix('.json.tmp')
            temporary.write_text(dumps(point),encoding='utf-8');temporary.replace(target)
            md=base.with_suffix('.md');temp_md=base.with_suffix('.md.tmp')
            temp_md.write_text(f"# {k['subject']} · {k['name']}\n\n编号：K{k['id']:04d}\n状态：完全掌握已归档\n标签来源：{k['label_source']}\n确认日期：{k['archived_on']}\n正确率：{k['correct_rate']}%（{k['correct_count']}/{k['test_count']}）\n\n完整原答、错误证据、测试、题目解析及来源快照见 [{target.name}]({target.name})。\n",encoding='utf-8')
            temp_md.replace(md)
            with self.transaction():
                self.db.execute('UPDATE knowledge SET archive_path=? WHERE id=?',(str(target.relative_to(self.root)),k['id']))
                self.audit('archive',{'knowledge_id':k['id'],'path':str(target)})
            exported.append(str(target))
        return {'archived_files':exported}

    def set_label(self, payload):
        kid=payload['knowledge_id']
        k=self.one('SELECT * FROM knowledge WHERE id=?',(kid,))
        require(k and payload.get('subject')==k['subject'],'需提供匹配的科目和知识点编号')
        label=payload.get('label')
        require('label' in payload and (label is None or label in STATES),'标签必须为五类之一，或null恢复自动')
        require(isinstance(payload.get('reason'),str) and payload['reason'].strip(),'需保存用户修改原话或原因')
        from review_runtime import resolve_slot
        day=today();slot=resolve_slot(self.root,'auto')
        with self.transaction():
            aid=self.one('SELECT COALESCE(MAX(id),0) n FROM attempts WHERE knowledge_id=?',(kid,))['n']
            self.db.execute('INSERT INTO label_changes(knowledge_id,day,slot,label,reason,after_attempt_id) VALUES(?,?,?,?,?,?)',(kid,day,slot,label,payload['reason'],aid))
            self._rebuild(kid)
            self.audit('set_label',{'before':k,'payload':payload,'expires':'next_effective_test'})
        self.archive_due()
        return self.one('SELECT * FROM knowledge WHERE id=?',(kid,))

    def correct(self, payload):
        """追加订正/纠正记录，不伪造独立测试证据。"""
        kid = payload['knowledge_id']
        require(self.one('SELECT id FROM knowledge WHERE id=?', (kid,)), '知识点不存在')
        require(payload.get('reason') and payload.get('text'), '需要纠正内容和原因')
        with self.transaction():
            self.db.execute('INSERT INTO evidence(knowledge_id,kind,quote,interpretation,is_inference,created_on) VALUES(?,?,?,?,?,?)', (kid, 'correction', payload['text'], payload['reason'], bool(payload.get('is_inference', False)), today()))
            changes = payload.get('fields', {})
            require(set(changes) <= {'name', 'chapter', 'subject'}, '状态和排期由测试事实计算；纠正判分请用 amend-attempt')
            before = self.one('SELECT * FROM knowledge WHERE id=?', (kid,))
            for field, value in changes.items():
                require(isinstance(value, str) and value.strip(), '字段不可为空')
                self.db.execute(f'UPDATE knowledge SET {field}=? WHERE id=?', (value.strip(), kid))
            self.audit('correct', {'before': before, 'payload': payload})
        return self.one('SELECT * FROM knowledge WHERE id=?', (kid,))

    def amend_attempt(self, aid, payload):
        a = self.one('SELECT * FROM attempts WHERE id=?', (aid,))
        require(a and payload.get('reason'), '需要有效测试编号和更正原因')
        result = payload.get('result')
        require(result in RESULTS, '无效结果')
        require(type(payload.get('hint')) is bool, '必须明确 hint')
        require(result != 'hinted_pass' or payload['hint'], 'hinted_pass 必须注明 hint=true')
        t = self.one('SELECT * FROM tasks WHERE id=?', (a['task_id'],))
        require(result != 'independent_pass' or (t['verified'] and not payload['hint'] and a['result'] != 'correction'), '有提示、未核实或订正不能改为独立通过')
        require(result == 'unverified' or t['verified'], '未核实题目只能保持 unverified')
        require(a['result'] != 'correction' or result == 'correction', '订正记录不能改成独立测试；请出新题复测')
        with self.transaction():
            self.db.execute('UPDATE attempts SET result=?,hint=? WHERE id=?', (result, payload['hint'], aid))
            self.db.execute('UPDATE review_items SET result=?,feedback=NULL WHERE task_id=?', (result,a['task_id']))
            self._rebuild(a['knowledge_id'])
            self.audit('amend_attempt', {'before': a, 'payload': payload})
        self.archive_due()
        return self.one('SELECT * FROM knowledge WHERE id=?', (a['knowledge_id'],))

    def reveal(self, pid, all_tasks=False, day=None):
        plan = self.get_plan(pid)
        current_day = today()
        reveal_day = current_day
        clause = '' if all_tasks else " AND status='completed'"
        params = (pid,)
        if day is not None:
            require(not all_tasks, '补记讲评日期只适用于已批题目')
            reveal_day = valid_date(day)
            require(plan['day'] <= reveal_day <= current_day, '讲评日期须在计划日期和今天之间')
            clause += ' AND EXISTS (SELECT 1 FROM attempts a WHERE a.task_id=tasks.id AND a.day=?)'
            params = (pid, reveal_day)
        with self.transaction():
            shown = self.rows('SELECT id,knowledge_id,solution,verification FROM tasks WHERE plan_id=?' + clause, params)
            require(day is None or shown, '本计划没有该日已批的作答可补记讲评')
            self.db.execute('UPDATE tasks SET revealed_on=COALESCE(revealed_on,?) WHERE plan_id=?' + clause, (reveal_day, *params))
            self.audit('reveal', {'plan_id': pid, 'all_tasks': all_tasks, 'day': reveal_day})
        return shown

    def report(self, day=None):
        day = valid_date(day or today())
        start = (date.fromisoformat(day) - timedelta(days=date.fromisoformat(day).weekday())).isoformat()
        out = {'week_start': start, 'through': day, 'subjects': self.stats(day),
               'tests_this_week': self.rows('SELECT k.subject,a.result,COUNT(*) count FROM attempts a JOIN knowledge k ON k.id=a.knowledge_id WHERE a.day BETWEEN ? AND ? GROUP BY k.subject,a.result', (start, day)),
               'pending_tasks': self.rows("SELECT t.id,t.knowledge_id,p.day,p.slot,p.subject FROM tasks t JOIN plans p ON p.id=t.plan_id WHERE t.status='pending' AND p.day<=? ORDER BY p.day,t.id", (day,)),
               'backlog': self.one('SELECT COUNT(*) n FROM knowledge WHERE archived_on IS NULL AND next_due<=?', (day,))['n'],
               'pending_confirmation': self.rows("SELECT id,source_id,reason FROM pending WHERE status='open'"),
               'note': '未完成与逾期不计错；积压为到期知识点数（含已排但未完成）。历史计划积压是生成当时快照。'}
        path = self.root / 'reports' / f'weekly-{day}.md'
        path.write_text('# 本周进展和积压\n\n```json\n' + dumps(out) + '\n```\n', encoding='utf-8')
        return out

    def backup(self):
        stamp = datetime.now(timezone(timedelta(hours=8))).strftime('%Y%m%d-%H%M%S-%f')
        target = self.root / 'backups' / f'learning-{stamp}.zip'
        snapshot = self.root / 'backups' / f'.snapshot-{stamp}.sqlite3'
        try:
            with closing(sqlite3.connect(snapshot)) as dest:
                self.db.backup(dest)
            with zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED) as z:
                z.write(snapshot, 'data/learning.sqlite3')
                report_folders = [p.name for pattern in ('*reviewreport','*AlreadyDone') for p in self.root.glob(pattern) if p.is_dir()]
                for folder in ('inbox', 'EnglishWeakPoints', 'subject', 'papers', 'reports', 'templates', 'work', 'tests', 'skills', 'docs', *report_folders):
                    for path in sorted((self.root / folder).rglob('*')):
                        if path.is_file():
                            z.write(path, path.relative_to(self.root))
                for name in ('config.json', 'learning.py', 'review_runtime.py', 'report_pdf.py', 'mastery.py', 'subject_paths.py', 'memory_model.py', 'memory_service.py', 'MEMORY_POLICY.md', 'setup_learning.py', 'requirements-pdf.txt', 'ROLLING_REVIEW_POLICY.md', 'AGENTS.md', 'README.md', 'REVIEW_POLICY.md', 'COUNT_REVIEW_POLICY.md', 'REPORT_POLICY.md', 'ASSESSMENT_POLICY.md', 'SUBJECT_REQUIREMENTS.md', '.gitignore'):
                    if (self.root / name).exists():
                        z.write(self.root / name, name)
        finally:
            snapshot.unlink(missing_ok=True)
        return {'backup': str(target), 'sqlite_integrity': self.db.execute('PRAGMA integrity_check').fetchone()[0]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT, help='隔离演示/恢复目录；需包含 config.json')
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('init', 'scan', 'backup', 'pending', 'remove-review-timestamps', 'reclassify', 'archive-ready', 'relocate-subject-paths', 'relocate-project-paths'):
        sub.add_parser(name)
    for name in ('stats', 'report'):
        p = sub.add_parser(name)
        p.add_argument('--date')
    p = sub.add_parser('memory-context')
    p.add_argument('--subject',required=True)
    p.add_argument('--id',type=int,nargs='+',help='只读取这些知识点的建模记录')
    p = sub.add_parser('memory-apply')
    p.add_argument('json_file',type=Path)
    p = sub.add_parser('memory-status')
    p.add_argument('--subject')
    p.add_argument('--id',type=int)
    p.add_argument('--date')
    p = sub.add_parser('show')
    p.add_argument('--subject', required=True)
    p.add_argument('--id', type=int)
    p = sub.add_parser('pdf-report')
    p.add_argument('--date')
    p.add_argument('--subject')
    sub.add_parser('report-if-due')
    for name in ('import', 'grade', 'correct', 'set-label'):
        p = sub.add_parser(name)
        p.add_argument('json_file', type=Path)
        if name in ('import','grade'):
            p.add_argument('--date')
    p = sub.add_parser('plan')
    p.add_argument('slot', nargs='?', default='auto', choices=('auto', 'morning', 'evening'))
    p.add_argument('--date')
    p.add_argument('--subject')
    p.add_argument('--batch', type=int, default=0)
    p.add_argument('--lookahead', type=int, choices=(0,1,2), default=0)
    p = sub.add_parser('issue-window')
    p.add_argument('ids', type=int, nargs='+')
    for name in ('plan-show', 'reveal', 'issue'):
        p = sub.add_parser(name)
        p.add_argument('id', type=int)
        if name == 'reveal':
            p.add_argument('--all', action='store_true', help='主动提前展示全部解析，之后原题只算订正')
            p.add_argument('--date', help='补记该学习日已批且当日已讲评的题目（YYYY-MM-DD）')
    for name in ('publish', 'resolve', 'amend-attempt'):
        p = sub.add_parser(name)
        p.add_argument('id', type=int)
        p.add_argument('json_file', type=Path)
    args = parser.parse_args()
    ledger = Ledger(args.root)
    try:
        payload = json.loads(args.json_file.read_text(encoding='utf-8-sig')) if hasattr(args, 'json_file') else None
        cmd = args.command
        if cmd == 'init': result = {'database': str(ledger.root / 'data' / 'learning.sqlite3'), 'date': today(), 'timezone': 'Asia/Shanghai'}
        elif cmd == 'scan': result = ledger.scan()
        elif cmd == 'reclassify': result = ledger.reclassify()
        elif cmd == 'relocate-project-paths': result = ledger.relocate_project_paths()
        elif cmd == 'relocate-subject-paths': result = ledger.relocate_subject_paths()
        elif cmd == 'archive-ready': result = ledger.archive_due()
        elif cmd == 'import': result = ledger.ingest(payload, args.date)
        elif cmd == 'memory-context': result = ledger.memory_context(args.subject,args.id)
        elif cmd == 'memory-apply': result = ledger.apply_memory(payload)
        elif cmd == 'memory-status': result = ledger.memory_status(args.subject,args.id,args.date)
        elif cmd == 'stats': result = ledger.stats(args.date)
        elif cmd == 'show': result = ledger.detail(args.subject, args.id)
        elif cmd == 'pdf-report':
            from report_pdf import create_reports
            result = create_reports(ledger,valid_date(args.date or today()),[args.subject] if args.subject else None)
        elif cmd == 'report-if-due':
            from report_pdf import report_if_due
            result = report_if_due(ledger,today())
        elif cmd == 'plan':
            from review_runtime import resolve_slot
            args.slot = resolve_slot(ledger.root, args.slot)
            result = ledger.plan(args.slot, args.date, args.subject, args.batch, args.lookahead)
            ledger.render(result['id'])
        elif cmd == 'plan-show': result = ledger.get_plan(args.id)
        elif cmd == 'issue-window': result = ledger.issue_window(args.ids)
        elif cmd == 'issue': result = ledger.issue(args.id)
        elif cmd == 'publish': result = ledger.publish(args.id, payload['questions'])
        elif cmd == 'grade': result = ledger.grade(payload, args.date)
        elif cmd == 'set-label': result = ledger.set_label(payload)
        elif cmd == 'correct': result = ledger.correct(payload)
        elif cmd == 'resolve': result = ledger.resolve(args.id, payload)
        elif cmd == 'amend-attempt': result = ledger.amend_attempt(args.id, payload)
        elif cmd == 'reveal': result = ledger.reveal(args.id, args.all, args.date)
        elif cmd == 'pending': result = ledger.rows("SELECT * FROM pending WHERE status='open' ORDER BY id")
        elif cmd == 'report': result = ledger.report(args.date)
        elif cmd == 'backup': result = ledger.backup()
        elif cmd == 'remove-review-timestamps': result = ledger.remove_review_timestamps()
        print(dumps(result))
    finally:
        ledger.db.close()


if __name__ == '__main__':
    # 重定向到 Codex/文件时也统一 UTF-8，避免 Windows 默认代码页破坏中文 JSON。
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    try:
        from review_runtime import project_lock
        root_arg = Path(sys.argv[sys.argv.index('--root') + 1]) if '--root' in sys.argv else ROOT
        with project_lock(root_arg):
            main()
    except (ValueError, KeyError, OSError, sqlite3.Error) as exc:
        print(dumps({'error': str(exc)}), file=sys.stderr)
        sys.exit(1)
