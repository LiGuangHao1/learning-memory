import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from review_runtime import project_lock, session_status, resolve_slot
from datetime import datetime, timezone
from learning import ROOT


class RuntimeTests(unittest.TestCase):
    def test_auto_slot_shanghai_noon_and_explicit_override(self):
        with tempfile.TemporaryDirectory() as root:
            (Path(root) / 'config.json').write_text('{}')
            before = datetime(2026, 11, 1, 3, 59, tzinfo=timezone.utc)
            after = datetime(2026, 11, 1, 4, 0, tzinfo=timezone.utc)
            self.assertEqual(resolve_slot(root, now=before), 'morning')
            self.assertEqual(resolve_slot(root, now=after), 'evening')
            self.assertEqual(resolve_slot(root, 'morning', after), 'morning')

    def test_count_round_shared_limits_and_quiet_output(self):
        from learning import Ledger
        from review_runtime import count_status
        import shutil
        with tempfile.TemporaryDirectory() as root:
            shutil.copy(ROOT / 'config.json', Path(root) / 'config.json')
            l = Ledger(root)
            try:
                for slot,target in [('morning',10),('evening',20)]:
                    self.assertEqual(count_status(l.db,slot,'2026-11-02')['message'],'')
                    for i in range(target):
                        l.db.execute('INSERT INTO review_items(day,slot,task_id,knowledge_id,completed) VALUES(?,?,?,?,1)',('2026-11-02',slot,i,i))
                    l.db.commit()
                    status=count_status(l.db,slot,'2026-11-02')
                    self.assertFalse(status['can_issue'])
                    self.assertIn(str(target)+'个知识点',status['message'])
                    with l.db:
                        l.db.execute('INSERT INTO review_rounds(day,slot,extended) VALUES(?,?,1)',('2026-11-02',slot))
                    self.assertTrue(count_status(l.db,slot,'2026-11-02')['can_issue'])
                    for i in range(target,30):
                        l.db.execute('INSERT INTO review_items(day,slot,task_id,knowledge_id,completed) VALUES(?,?,?,?,1)',('2026-11-02',slot,i,i))
                    l.db.commit()
                    status=count_status(l.db,slot,'2026-11-02')
                    self.assertFalse(status['can_issue'])
                    self.assertEqual(status['message'],'本轮复习已达30道，请间隔复习。')
                    self.assertEqual(count_status(l.db,slot,'2026-11-03')['issued_count'],0)
            finally:
                l.db.close()

    def test_process_waits_for_lock(self):
        with tempfile.TemporaryDirectory() as root:
            marker = Path(root) / 'entered'
            code = ('import sys; from pathlib import Path; from review_runtime import project_lock; '
                    'lock=project_lock(sys.argv[1]); lock.__enter__(); '
                    'Path(sys.argv[2]).write_text("entered"); lock.__exit__(None,None,None)')
            with project_lock(root):
                proc = subprocess.Popen([sys.executable, '-c', code, root, str(marker)], cwd=ROOT)
                try:
                    with self.assertRaises(subprocess.TimeoutExpired):
                        proc.wait(timeout=.5)
                    self.assertFalse(marker.exists())
                except BaseException:
                    proc.kill()
                    proc.wait()
                    raise
            self.assertEqual(proc.wait(timeout=10), 0)
            self.assertTrue(marker.exists())
