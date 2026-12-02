"""Append one account's statement, retaining separately identifiable same-day payments."""
from collections import defaultdict
import hashlib
import re

from pydantic import BaseModel, ConfigDict, Field

from bankagent.banking.travel import SavedStatement, Trip


class StatementImport(BaseModel):
    model_config = ConfigDict(extra='forbid')
    statement: Trip
    # Incoming row ID -> existing row ID, or null for a distinct transaction.
    choices: dict[str, str | None] = Field(default_factory=dict, max_length=1000)

    corrections: dict[str, str] = Field(default_factory=dict, max_length=1000)

    def digest(self):
        return hashlib.sha256(self.statement.model_dump_json().encode()).hexdigest()


def signature(row):
    return (row.date, row.label, row.signed_amount)


def prepare_import(previous, request, digest):
    prior = {row.id:row for row in previous.rows} if previous else {}
    aliases = dict(previous.aliases) if previous else {}
    matching = defaultdict(list)
    for row in prior.values():
        matching[signature(row)].append(row)
    incoming = request.statement.rows
    if len({r.id for r in incoming}) != len(incoming):
        raise ValueError('文件内流水号重复，请核对原始记录。')
    mapped = {}
    new_ids = set()
    pending = []
    for i, row in enumerate(incoming):
        key = signature(row)
        target = aliases.get(row.id, row.id)
        if not row.generated_id and target in prior:
            if signature(prior[target]) != key:
                raise ValueError(f'流水号 {row.id} 已存在，但日期、摘要或金额不同，请核对。')
        else:
            candidates = [r.id for r in matching[key] if row.generated_id or r.generated_id
                          or re.fullmatch(r'CSV-\d+',r.id)]
            if candidates and row.id not in request.choices:
                pending.append({'id':row.id, 'date':row.date.isoformat(), 'label':row.label,
                                'amount_minor':row.signed_amount, 'matches':candidates})
                continue
            target = request.choices.get(row.id)
            if target is not None and target not in candidates:
                raise ValueError('原流水匹配已变化，请重新导入并核对。')
            if target is None:
                target = f'auto-{digest[:32]}-{i}' if row.generated_id else row.id
                if target in prior or target in aliases:
                    raise ValueError('流水编号冲突，请核对原始文件。')
                new_ids.add(target)
            elif not row.generated_id:
                aliases[row.id] = target
        mapped[row.id] = target
    if pending:
        return None, {'review':pending}
    if len(set(mapped.values())) != len(mapped):
        raise ValueError('文件内两条流水对应了同一条历史记录，请分别核对。')
    merged = dict(prior)
    explicit = {row.id: mapped[row.id] for row in incoming if not row.generated_id}
    corrections = []
    corrected = 0
    for row in incoming:
        target = mapped[row.id]
        related = explicit.get(row.original_id, aliases.get(row.original_id, row.original_id))
        if related not in prior and row.original_id not in explicit:
            related = mapped.get(row.original_id, related)
        if target in new_ids:
            merged[target] = row.model_copy(update={'id':target, 'original_id':related})
            continue
        saved = prior[target]
        kind = row.kind or saved.kind
        original = related if related is not None else saved.original_id
        if (kind, original) == (saved.kind, saved.original_id):
            continue
        replacement = saved.model_copy(update={'kind':kind, 'original_id':original,
                                      'amount_minor':abs(saved.signed_amount) if kind else saved.signed_amount})
        token = hashlib.sha256((saved.model_dump_json() + replacement.model_dump_json()).encode()).hexdigest()
        if request.corrections.get(row.id) != token:
            corrections.append(dict(id=row.id, label=row.label, before=[saved.kind, saved.original_id],
                                    after=[kind, original], token=token))
        merged[target] = replacement
        corrected += 1
    ledger = SavedStatement(currency='CNY', rows=list(merged.values()), aliases=aliases)
    report = ledger.reconcile()
    if corrections:
        return None, {'corrections':corrections}
    result = {'report':report, 'added':len(new_ids), 'skipped':len(incoming)-len(new_ids)-corrected}
    if corrected:
        result['corrected'] = corrected
    return ledger, result
