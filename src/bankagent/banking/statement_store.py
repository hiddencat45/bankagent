"""Canonical records in the existing account-scoped external SQLite database."""
import json
from collections import defaultdict
from uuid import uuid4

from bankagent.banking.statements import CATEGORIES, classify, public_row


class StatementLedger:
    def __init__(self, store):
        self.store = store

    def _connection(self):
        conn = self.store._connection()
        conn.execute('CREATE TABLE IF NOT EXISTS statement_records '
                     '(owner TEXT, account TEXT, id TEXT, content TEXT, PRIMARY KEY(owner,account,id))')
        conn.execute('CREATE TABLE IF NOT EXISTS statement_datasets '
                     '(owner TEXT, account TEXT, version INTEGER, PRIMARY KEY(owner,account))')
        conn.execute('CREATE TABLE IF NOT EXISTS statement_batches '
                     '(owner TEXT, account TEXT, id TEXT, digest TEXT, source TEXT, PRIMARY KEY(owner,account,id))')
        conn.execute('CREATE TABLE IF NOT EXISTS statement_merchant_rules '
                     '(owner TEXT, account TEXT, merchant TEXT, category TEXT, PRIMARY KEY(owner,account,merchant))')
        return conn

    def _close(self, conn):
        if self.store.memory is None:
            conn.close()

    @staticmethod
    def _read(conn, scope):
        row = conn.execute('SELECT version FROM statement_datasets WHERE owner=? AND account=?', scope).fetchone()
        rows = [json.loads(r[0]) for r in conn.execute(
            'SELECT content FROM statement_records WHERE owner=? AND account=? ORDER BY id', scope)]
        rules = dict(conn.execute('SELECT merchant,category FROM statement_merchant_rules WHERE owner=? AND account=?', scope))
        return (row[0] if row else 0), [classify(r, rules) for r in rows]

    def read(self, owner, account):
        with self.store.lock:
            conn = self._connection()
            try:
                conn.execute('BEGIN')
                return self._read(conn, (owner, account))
            finally:
                conn.rollback()
                self._close(conn)

    @staticmethod
    def _bump(conn, scope, version):
        conn.execute('INSERT OR REPLACE INTO statement_datasets VALUES (?,?,?)', (*scope, version+1))
        return version+1

    @staticmethod
    def _save(conn, scope, row):
        conn.execute('INSERT OR REPLACE INTO statement_records VALUES (?,?,?,?)',
                     (*scope, row['record_id'], json.dumps(row, ensure_ascii=False)))

    def import_batch(self, owner, account, parsed, decisions=None, *, confirm=False):
        scope, decisions = (owner, account), decisions or {}
        with self.store.lock:
            conn = self._connection()
            try:
                with conn:
                    conn.execute('BEGIN IMMEDIATE')
                    version, saved = self._read(conn, scope)
                    existing = conn.execute('SELECT id FROM statement_batches WHERE owner=? AND account=? AND digest=?',
                                            (*scope, parsed['digest'])).fetchone()
                    if existing:
                        return {'version': version, 'added': 0, 'skipped': len(parsed['rows']), 'review': [], 'batch_id': existing[0]}
                    batch_id = 'b-'+uuid4().hex
                    pending, additions, skipped = [], [], 0
                    by_source_id = {(r['source'], r['source_record_id']):r for r in saved if r['source_record_id']}
                    by_link = {r['link_id']:r for r in saved if r.get('link_id')}
                    fingerprints = defaultdict(list)
                    fingerprint_fields = ('occurred_at', 'amount_minor', 'direction', 'merchant')
                    for row in saved:
                        fingerprints[tuple(row[k] for k in fingerprint_fields)].append(row)
                    for incoming in parsed['rows']:
                        item = {**incoming, 'batch_id': batch_id}
                        target = by_source_id.get((item['source'], item['source_record_id']))
                        if target is None and item.get('link_id'):
                            target = by_link.get(item['link_id'])
                        if target is not None:
                            if any(target[k] != item[k] for k in ('amount_minor', 'direction', 'kind', 'occurred_at')):
                                raise ValueError('相同流水编号的日期、金额或状态发生变化，请核对源文件')
                            skipped += 1
                            continue
                        candidates = fingerprints.get(tuple(item[k] for k in fingerprint_fields), [])
                        selected = decisions.get(item['record_id'])
                        if candidates and item['record_id'] not in decisions:
                            pending.append({'record': public_row(item), 'matches': [public_row(r) for r in candidates]})
                            continue
                        if selected:
                            target = next((r for r in candidates if r['record_id'] == selected), None)
                            if target is None:
                                raise ValueError('重复候选已变化，请重新核对')
                            skipped += 1
                            continue
                        additions.append(item)
                        if item['source_record_id']:
                            by_source_id[(item['source'], item['source_record_id'])] = item
                    if set(decisions) - {r['record_id'] for r in parsed['rows']}:
                        raise ValueError('导入选择包含未知记录')
                    result = {'version': version, 'added': len(additions), 'skipped': skipped, 'review': pending,
                              'ignored': parsed['ignored'], 'source': parsed['source']}
                    if pending or not confirm:
                        return result
                    for row in additions:
                        self._save(conn, scope, row)
                    conn.execute('INSERT INTO statement_batches VALUES (?,?,?,?,?)',
                                 (*scope, batch_id, parsed['digest'], parsed['source']))
                    if additions:
                        version = self._bump(conn, scope, version)
                    return {**result, 'version': version, 'batch_id': batch_id}
            finally:
                self._close(conn)

    def correct(self, owner, account, record_id, category, merchant_rule=False, as_expense=None, expected_version=None):
        if category not in CATEGORIES:
            raise ValueError('请选择支持的标准分类')
        scope = owner, account
        with self.store.lock:
            conn = self._connection()
            try:
                with conn:
                    conn.execute('BEGIN IMMEDIATE')
                    version, rows = self._read(conn, scope)
                    if expected_version is not None and version != expected_version:
                        raise ValueError('账单数据已变化，请重新查询并核对分类；本次未修改。')
                    row = next((r for r in rows if r['record_id'] == record_id), None)
                    if row is None:
                        raise ValueError('该记录不存在或不属于当前账户')
                    if as_expense is not None:
                        if row['kind'] != 'TRANSFER' or row['direction'] != 'OUT':
                            raise ValueError('只有支出转账可以确认消费用途')
                        if as_expense and category in ('转账','收入','待确认'):
                            raise ValueError('请先明确这笔转账的消费分类')
                        row['expense_confirmed'] = as_expense
                    row.update(category=category, category_basis='单笔人工纠正', category_confidence='high')
                    self._save(conn, scope, row)
                    if merchant_rule:
                        if row['kind'] not in ('EXPENSE', 'REFUND'):
                            raise ValueError('商户规则只用于消费及退款，转账用途请单独核对。')
                        if not row['merchant'].strip():
                            raise ValueError('缺少商户名称，不能建立商户规则')
                        conn.execute('INSERT OR REPLACE INTO statement_merchant_rules VALUES (?,?,?,?)',
                                     (*scope, row['merchant'], category))
                    return {'version': self._bump(conn, scope, version), 'row': public_row(row)}
            finally:
                self._close(conn)

    def delete_batch(self, owner, account, batch_id):
        scope = owner, account
        with self.store.lock:
            conn = self._connection()
            try:
                with conn:
                    conn.execute('BEGIN IMMEDIATE')
                    version, rows = self._read(conn, scope)
                    ids = [r['record_id'] for r in rows if r['batch_id'] == batch_id]
                    conn.executemany('DELETE FROM statement_records WHERE owner=? AND account=? AND id=?',
                                     [(*scope, record_id) for record_id in ids])
                    conn.execute('DELETE FROM statement_batches WHERE owner=? AND account=? AND id=?', (*scope, batch_id))
                    return {'deleted': len(ids), 'version': self._bump(conn, scope, version) if ids else version}
            finally:
                self._close(conn)

    def clear(self, owner, account):
        """Clear this account's personal statements and classification rules atomically."""
        scope = owner, account
        with self.store.lock:
            conn = self._connection()
            try:
                with conn:
                    conn.execute('BEGIN IMMEDIATE')
                    version, rows = self._read(conn, scope)
                    rules = conn.execute('SELECT count(*) FROM statement_merchant_rules WHERE owner=? AND account=?', scope).fetchone()[0]
                    for table in ('statement_records', 'statement_batches', 'statement_merchant_rules'):
                        conn.execute('DELETE FROM '+table+' WHERE owner=? AND account=?', scope)
                    return {'deleted':len(rows), 'version':self._bump(conn, scope, version) if rows or rules else version}
            finally:
                self._close(conn)
