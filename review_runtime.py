"""Cross-process CLI lock and shared question-count review sessions (standard library)."""
import argparse
import json
import os
import time
import sys
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path


@contextmanager
def project_lock(root):
    root = Path(root).resolve()
    (root / 'data').mkdir(parents=True, exist_ok=True)
    with (root / 'data' / 'command.lock').open('a+b') as handle:
        if os.fstat(handle.fileno()).st_size == 0:
            handle.write(b'0')
            handle.flush()
        deadline = time.monotonic() + 30
        while True:
            try:
                handle.seek(0)
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise ValueError('台账正忙，本次未执行；请重试同一提交文件。')
                time.sleep(.1)
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == 'nt':
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)


def resolve_slot(root, slot='auto', now=None):
    if slot in ('morning', 'evening'):
        return slot
    if slot != 'auto':
        raise ValueError('无效时段')
    config = json.loads((Path(root) / 'config.json').read_text(encoding='utf-8'))
    start, end = config.get('morning_start_hour', 0), config.get('evening_start_hour', 12)
    if not (type(start) is int and type(end) is int and 0 <= start < end <= 23):
        raise ValueError('时段边界必须是0至23的整数，早间起点须早于晚间起点')
    current = now or datetime.now(timezone(timedelta(hours=8)))
    if current.tzinfo is None:
        raise ValueError('时间必须包含时区')
    hour = current.astimezone(timezone(timedelta(hours=8))).hour
    return 'morning' if start <= hour < end else 'evening'


def count_status(db, slot, day):
    row = db.execute('SELECT extended FROM review_rounds WHERE day=? AND slot=?', (day, slot)).fetchone()
    extended = bool(row[0]) if row else False
    issued, completed = db.execute('SELECT COUNT(*),COALESCE(SUM(completed),0) FROM review_items WHERE day=? AND slot=?', (day, slot)).fetchone()
    target = 10 if slot == 'morning' else 20
    limit = 30 if extended else target
    message = ('本轮复习已达30道，请间隔复习。' if completed >= 30 else
               (f'本轮{"早间" if slot == "morning" else "晚间"}已复习{target}个知识点' if completed == target else ''))
    return {'mode': 'count', 'day': day, 'slot': slot, 'extended': extended,
            'target': target, 'limit': limit, 'issued_count': issued, 'completed_count': completed,
            'can_issue': issued < limit, 'message': message}


def session_status(root, slot):
    from learning import Ledger, today
    ledger = Ledger(root)
    try:
        return count_status(ledger.db, slot, today())
    finally:
        ledger.db.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument('action', choices=['start', 'status', 'extend', 'resolve'])
    parser.add_argument('slot', nargs='?', default='auto', choices=['auto', 'morning', 'evening'])
    args = parser.parse_args()
    args.slot = resolve_slot(args.root, args.slot)
    if args.action == 'resolve':
        print(json.dumps({'slot': args.slot, 'timezone': 'Asia/Shanghai'}, ensure_ascii=False))
        return
    from learning import Ledger, today
    with project_lock(args.root):
        ledger = Ledger(args.root)
        try:
            day = today()
            if args.action in ('start', 'extend'):
                status = count_status(ledger.db, args.slot, day)
                if args.action == 'extend' and status['issued_count'] >= 30:
                    raise ValueError('本轮复习已达30道，请间隔复习。')
                with ledger.db:
                    ledger.db.execute('INSERT OR IGNORE INTO review_rounds(day,slot) VALUES(?,?)', (day,args.slot))
                    if args.action == 'extend':
                        ledger.db.execute('UPDATE review_rounds SET extended=1 WHERE day=? AND slot=?', (day,args.slot))
            print(json.dumps(count_status(ledger.db, args.slot, day), ensure_ascii=False, indent=2))
        finally:
            ledger.db.close()


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    main()
