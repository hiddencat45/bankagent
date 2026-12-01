"""Explain an empty shortlist using the same decisions that screened the products."""

GROUPS = {'late': '确定来不及到账', 'unverified': '仅到账时间待核实', 'other': '其他条件未满足或待确认'}


def no_match_report(rows, products, answers):
    groups = {key: [] for key in GROUPS}
    for row in rows:
        product = products[row['product_code']]
        deadline = row['deadline_assessment']
        conditions = row['other_conditions']
        group = 'other'
        if deadline and deadline[0] == 'excluded':
            group = 'late'
        elif deadline and deadline[0] == 'review' and not conditions:
            group = 'unverified'
        reasons = [*row['reasons'], *row['pending_reasons']]
        if deadline and deadline[0] != 'matched':
            reasons = [deadline[1], *conditions]
        groups[group].append(dict(code=product['code'], name=product['short_name'],
                                  reasons=list(dict.fromkeys(reasons))))
    choices = []
    if (groups['late'] or groups['unverified'] or
            (answers['liquidity'] == '可等待' and any(not r['other_conditions'] for r in rows)) or
            (answers['liquidity'] == '固定日期' and not answers.get('need_on'))):
        choices.append('调整用钱日期')
    if (answers['budget_minor'] > answers['free_cash_minor'] or
            any(answers['budget_minor'] < p['minimum_minor'] for p in products.values())):
        choices.append('调整预算')
    return dict(groups=groups, choices=[*choices, '保持现有条件'])


def group_lines(report, key):
    members = report['groups'][key]
    return [f'{GROUPS[key]}（{len(members)}款）',
            *(item['name'] + '：' + '；'.join(item['reasons']) for item in members)]


def report_text(report):
    lines = []
    for key, members in report['groups'].items():
        if members:
            lines.extend(group_lines(report, key))
    lines.append('你可以选择「' + '」或「'.join(report['choices']) + '」。')
    return '\n'.join(lines)
