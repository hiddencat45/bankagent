"""Short, cited product answers using the existing WEALTH_TERMS receipt."""
import re

from bankagent.banking.wealth import PRODUCT_BY_CODE
from bankagent.banking.wealth_contracts import contract_for, lookup_terms
from bankagent.banking.wealth_retrieval import retrieve_for_question
from bankagent.agent.wealth_qa import _model_points


LABELS = {'risk': '风险', 'fees': '费用', 'holding': '持有期', 'minimum': '起购门槛',
          'application': '申赎申请', 'cash': '到账规则'}
OVERVIEW = re.compile(r'介绍|了解|概况|概览|详情|讲讲|说说|看看这|怎么样')


def question_for(product, question):
    # Product names can themselves contain “稳健”“持有”; these are not the user's topic.
    for name in (product['name'], product['short_name'], product['code']):
        question = question.replace(name, '')
    return question.replace('星期五', '周五').replace('礼拜五', '周五').replace('星期六', '周末').replace('周六', '周末')


def terms_outcome(product, question, reference):
    from bankagent.agent.wealth_tools import reply
    doc = contract_for(product)
    query = question_for(product, question)
    defaults = ('risk', 'fees', 'holding', 'application', 'cash') if OVERVIEW.search(query) else ('application', 'cash')
    passages, retrieval_note = retrieve_for_question(product, query, defaults)
    text = lookup_terms(product, query)
    if retrieval_note:
        text += '\n' + retrieval_note
    return reply(reference, text, status='COMPLETED', operation='WEALTH_TERMS', data={
        'product_code': product['code'], 'channel': doc['channel'], 'version': doc['version'],
        'source': doc['source'], 'passages': passages})


def finish(outcome, question, model):
    """Both direct questions and model-selected tools finish through this presentation step."""
    if outcome.get('operation') != 'WEALTH_TERMS' or outcome.get('status') != 'COMPLETED':
        return outcome
    data = outcome['result']['data']
    product = PRODUCT_BY_CODE[data['product_code']]
    doc = contract_for(product)
    passages = data['passages']
    facts = {f'C{i}': product['short_name'] + '：' + LABELS.get(topic, '同版本原文补充') + '：' + p['text']
             for i, (topic, p) in enumerate(passages.items(), 1)}
    # Retain Python's timing conclusion and missing-evidence notice outside the model summary.
    notes = [line for line in data['explanation'].splitlines()[1:]
             if not any(line.startswith(p['locator']) for p in passages.values())
             and not line.startswith('https://')]
    if 'cash' in passages and doc.get('cash_days_after_confirmation') is None and not notes:
        notes.append('缺少该渠道到个人账户的到账时限，个人实际到账时间待核实；管理人划款不等于个人实际到账。')
    notes = ['申请、确认、管理人划款与个人实际到账是不同阶段。' if line.startswith('申请提交、') else line
             for line in notes]
    overview = bool(OVERVIEW.search(question_for(product, question))) and len(set(passages) & LABELS.keys()) >= 4
    summary_question = ('解释这些申赎条款的处理顺序和条件，不再复述已给出的可用时间结论。'
                        if any('申请、确认' in note for note in notes) and not overview else question_for(product, question))
    points = _model_points(model, summary_question, product['short_name'], facts,
                           overview=overview, lead='\n'.join(notes))
    if points:
        body = '\n\n'.join(points[:1]) + ('\n\n' + '\n'.join('- ' + p for p in points[1:]) if len(points) > 1 else '')
    else:
        # Whole clauses are retained: never truncate away an exception or an arrival qualification.
        details = []
        for i, (topic, passage) in enumerate(passages.items(), 1):
            value = product['fee'] if topic == 'fees' else passage['text']
            details.append(f'- **{LABELS.get(topic, "原文补充")}**：{value} [C{i}]')
        body = product['short_name'] + '，可核对以下条件。\n\n' + '\n'.join(details)
        body += '\n\n资料摘要 · 根据已核验条款整理。'
    text = '\n\n'.join([*notes, body])
    result = {**outcome['result'], 'data': {**data, 'explanation': text}}
    # query_results and the final receipt must agree, including after history restoration.
    receipts = [result if r is outcome['result'] else r for r in outcome.get('query_results', [])]
    return {**outcome, 'response': text, 'result': result,
            **({'query_results': receipts} if 'query_results' in outcome else {})}
