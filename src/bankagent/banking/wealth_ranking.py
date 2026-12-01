"""Explainable shortlist from product attributes, never a list of favored codes."""
from copy import deepcopy
from bankagent.banking.wealth_contracts import contract_for

RANKING_VERSION='wealth-shortlist-v2'


def fee_text(product):
    value=product.get('regular_fee_bps')
    return '待核实' if value is None else f'{value//100}.{value%100:02d}%/年'


def dimensions(product, priority):
    fee = product.get('regular_fee_bps')
    cost = (fee is None, fee or 0)
    risk, hold = product['issuer_risk'], product['hold_days']
    if priority not in ('费用优先', '流动性优先', '排序一致'):
        return (risk, hold, *cost)
    contract = contract_for(product)
    cash = contract and contract['cash_days_after_confirmation']
    window = contract['confirmation_days'] + cash if cash is not None else 0
    liquid = (hold, cash is None, window)
    return (*cost, *liquid, risk) if priority == '费用优先' else (*liquid, *cost, risk)


def term_summary(product, *, show_cash=False):
    hold = product['hold_days']
    holding = f'最低持有{hold}天' if hold else '无最低持有期'
    details = [f'三项常规费率{fee_text(product)}', holding]
    if show_cash:
        doc = contract_for(product)
        cash_days = doc and doc['cash_days_after_confirmation']
        details.append('个人到账上限待渠道核实' if cash_days is None else
                       f"普通赎回T+{doc['confirmation_days']}确认，确认后{cash_days}个工作日内到账")
    return product['short_name'] + '（' + '，'.join(details) + '）'


def preference_difference(products, rows):
    eligible = {r['product_code'] for r in rows if r['eligible']}
    pool = [p for p in products if p['code'] in eligible]
    def ordered(priority):
        return sorted(pool, key=lambda p: (*dimensions(p, priority), p['short_name'], p['code']))[:2]
    for position, (fee, liquid) in enumerate(zip(ordered('费用优先'), ordered('流动性优先')), 1):
        if fee['code'] != liquid['code']:
            show_cash = fee['hold_days'] == liquid['hold_days']
            return {'position': position, '费用优先': fee['code'], '流动性优先': liquid['code'],
                    'text': f"{len(pool)} 款产品通过初筛。\n费用优先时，第{position}款是{term_summary(fee, show_cash=show_cash)}。\n"
                            f"流动性优先时，第{position}款是{term_summary(liquid, show_cash=show_cash)}。\n这次更看重哪一点？"}
    return None


def shortlist(products,results,priority, *, difference=None):
    """Keep eligibility unchanged. Rank by preference; balanced means two explicit tradeoffs."""
    rows=deepcopy(results);catalog={p['code']:p for p in products}
    eligible=[r for r in rows if r['eligible']]
    def attributes(r):
        return dimensions(catalog[r['product_code']], priority)
    def stable(r):
        p=catalog[r['product_code']]
        return (*attributes(r),p['short_name'],p['code'])
    eligible.sort(key=stable)
    chosen=eligible[:2]
    if priority == '综合比较' and difference:
        if difference['position'] == 1:
            by_code = {r['product_code']: r for r in eligible}
            chosen = [by_code[difference[key]] for key in ('流动性优先','费用优先')]
        else:
            chosen = [min(eligible, key=lambda r: (*dimensions(catalog[r['product_code']], '流动性优先'),
                                                   catalog[r['product_code']]['short_name'], r['product_code']))]
    elif priority=='综合比较' and eligible:
        # Two endpoints of the known risk/lock-up/cost tradeoff, not fabricated utility scores.
        known=[r for r in eligible if catalog[r['product_code']].get('regular_fee_bps') is not None]
        cheap=min(known,key=lambda r:(catalog[r['product_code']]['regular_fee_bps'],*stable(r))) if known else eligible[0]
        chosen=[eligible[0]]
        if cheap!=eligible[0]:chosen.append(cheap)
        elif len(eligible)>1 and attributes(eligible[1])==attributes(eligible[0]):chosen.append(eligible[1])
    selected={r['product_code']:i+1 for i,r in enumerate(chosen)}
    leader=catalog[chosen[0]['product_code']] if chosen else None
    for r in rows:
        p=catalog[r['product_code']];rank=selected.get(p['code'])
        r.update(recommendation_rank=rank,ranking_version=RANKING_VERSION,recommendation_reasons=[],tradeoffs=[])
        if not r['eligible']:
            r['comparison_group']='待补充或核实' if r['match_status']=='review' else '不匹配'
            r['preference_reason']='尚未通过初筛，不进入推荐排序'
            continue
        r['comparison_group']='优先推荐' if rank else '其他备选'
        r['preference_reason']=({'风险优先':'先比较风险，再比较持有要求和常规费率',
            '流动性优先':'先比较持有要求，同期限优先选择普通赎回到账上限已核实且较短的产品，再比较常规费率和风险',
            '费用优先':'先比较已核实常规年费率，费率相同时比较最低持有期、普通赎回到账规则和风险',
            '排序一致':'费用优先和流动性优先对应相同的推荐顺序',
            '综合比较':'分别选择风险与灵活性、常规费用有优势的安排；两种取舍不表示收益高低'}[priority])
        hold='不设最低持有期' if p['hold_days']==0 else f"最低持有{p['hold_days']}天"
        r['tradeoffs']=[f"{hold}，不等于即时到账；常规费率{fee_text(p)}，不代表全部成本或当前优惠。"]
        if priority == '综合比较' and difference and rank:
            if difference['position'] == 1:
                axis = '流动性优先' if rank == 1 else '费用优先'
                r['recommendation_label'] = axis+'时的首选'
                r['recommendation_reasons'] = ['两种取舍并列展示。'+axis+'时，这款排在合格候选的第一位。', term_summary(p)+'。']
            else:
                r['recommendation_label'] = '两种排序共同的首选'
                r['recommendation_reasons'] = ['两种偏好下这款都排第一。第二款取决于取舍：费用优先时是'+
                    term_summary(catalog[difference['费用优先']])+'；流动性优先时是'+term_summary(catalog[difference['流动性优先']])+'。']
        elif priority=='综合比较' and rank==2 and attributes(r)!=attributes(chosen[0]):
            r['recommendation_label']='较低常规费用的选择'
            r['recommendation_reasons']=[f"在已有可核实费率的合格候选中，三项常规年费率最低，为{fee_text(p)}。",
                f"你的剩余用钱期限为{r['remaining_days']}天，{hold}，已通过本次用钱期限检查。"]
            r['tradeoffs'].insert(0,f"相比{leader['short_name']}（R{leader['issuer_risk']}、最低持有{leader['hold_days']}天），这款为R{p['issuer_risk']}、最低持有{p['hold_days']}天；低常规费率不代表净收益更高。")
        elif rank and priority in ('费用优先', '流动性优先', '排序一致'):
            r['recommendation_label']='首选推荐' if rank == 1 else '第二个选择'
            r['recommendation_reasons']=[r['preference_reason']+'。', term_summary(p)+'。']
        elif rank:
            r['recommendation_label']=('风险与灵活性优先的选择' if priority=='综合比较' else '首选推荐' if rank==1 else '第二个选择')
            axis='最低持有要求' if priority=='流动性优先' else '风险等级'
            r['recommendation_reasons']=[f"你选择{priority}；按{axis}优先比较后，这款位于合格候选的前列：管理人R{p['issuer_risk']}、{hold}。",
                f"常规费率{fee_text(p)}；相同风险和持有要求时，优先选择已核实常规费率较低的产品。"]
            if rank==1:
                worse=sum(catalog[x['product_code']]['issuer_risk']>p['issuer_risk'] for x in eligible)
                longer=sum(catalog[x['product_code']]['hold_days']>p['hold_days'] for x in eligible)
                r['recommendation_reasons'].append(f'相比其余合格候选：{worse}款风险等级更高，{longer}款最低持有期更长。')
            else:
                r['tradeoffs'].insert(0,f"首选{leader['short_name']}的常规费率为{fee_text(leader)}；本款为{fee_text(p)}。收益口径不同，不据此判断收益优劣。")
        else:
            r['recommendation_label']='备选'
            r['recommendation_reasons']=[r['preference_reason']+'；这款通过初筛，但未进入本次推荐的1～2款。']
        if rank and sum(attributes(x)==attributes(r) for x in eligible)>1:
            r['tradeoffs'].append('有产品在本次比较指标上相同；名称排序仅用于稳定展示，不代表实质优势。')
    return sorted(rows,key=lambda r:(0 if r['recommendation_rank'] else 1 if r['eligible'] else 2 if r['match_status']=='review' else 3,
                                    r['recommendation_rank'] or 0,stable(r)))
