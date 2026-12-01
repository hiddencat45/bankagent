"""Compare cash kept outside the investment with the same read-only screening rules."""
from decimal import Decimal

from bankagent.banking import wealth


def yuan(minor):
    return format(Decimal(minor) / 100, ',.2f').removesuffix('.00')


def alternatives(answers, day, ceiling, timing):
    total = answers['budget_minor']
    # Eligibility can change only at an entry minimum, at the available cash cap,
    # or when nothing is left. Ranking attributes are independent of principal.
    points = {0, ceiling}
    for threshold in {p['minimum_minor'] for p in wealth.PRODUCTS} | {1, answers['free_cash_minor']}:
        for remainder in (threshold - 1, threshold, threshold + 1):
            if 0 <= total - remainder <= ceiling:
                points.add(total - remainder)
    plans = {}
    for reserve in sorted(points):
        left = total - reserve
        rows = wealth.comparison({**answers, 'budget_minor':left}, day, **timing) if left else {}
        eligible = frozenset(r['product_code'] for r in rows.get('recommendations', []) if r['eligible'])
        ranks = tuple(r['product_code'] for r in rows.get('recommendations', []) if r.get('recommendation_rank'))
        question = rows.get('preference_question') or {}
        decision = (eligible, ranks, question.get('费用优先'), question.get('流动性优先'))
        plans.setdefault(decision, reserve)
    return plans
