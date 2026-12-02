"""Full-task gaps: natural requests, stable drafts, category confirmation and reset."""
from copy import deepcopy
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from bankagent.agent.agent_security import SG_TZ
from bankagent.api.server import create_app
from test_api_http import chat, login, result
from test_personal_statements import upload, commit, query, client as statement_client
from test_query_loop import Scripted, call, answer
from test_wealth_tools import ANSWERS
from test_wealth_plans import reference, prepared
from test_wealth_request import client, message


def test_statement_summary_discloses_filters_instead_of_hiding_exclusions(tmp_path):
    from bankagent.banking.statement_analysis import summary
    with statement_client(tmp_path) as api:
        auth=login(api)
        commit(api,auth,upload(api,auth))
        data=query(api,auth,exclude_categories=['转账','收入'],merchant='酒店',amount_gt_minor=1000)
        text=summary(data)
        assert '排除类别：转账、收入' in text
        assert '商户：酒店' in text and '单笔金额大于 10.00 元' in text


@pytest.mark.parametrize('kind,category',[('TRANSFER','转账'),('INCOME','收入')])
def test_merchant_rule_does_not_reclassify_fund_movements(kind,category):
    from bankagent.banking.statements import classify
    row={'kind':kind,'merchant':'同名对象','description':'','platform_category':''}
    assert classify(row,{'同名对象':'餐饮'})['category']==category


@pytest.mark.parametrize('opening',[
    '我有5000元，12月20日交学费，费用尽量低。已有备用金，没有借款和还款压力，能提前赎回，接受小幅亏损，有购买经验，亏损不会影响生活。',
    '手头有五千元，十二月二十号交学费。费用便宜一些，日常开销另外留好了，无债务，可先赎回，也能承受一点波动，有经验，不影响生活。',
])
def test_full_natural_request_uses_typed_tool_and_confirms_existing_draft(tmp_path,opening):
    model=Scripted(call('wealth_plan',{'answers':ANSWERS}),
                   call('wealth_plan',{'plan_id':'P1'}),answer())
    with client(tmp_path,model) as api:
        auth=login(api)
        proposed=chat(api,auth,message=opening)
        assert '确认金额' in message(proposed)
        ref=reference(api,proposed)
        assert ref['tool_draft']['plan_id']=='P1' and not ref.get('plans')
        assert result(proposed)['data']['draft_plan_id']=='P1'
        accepted=chat(api,auth,thread_id=proposed[0][1]['thread_id'],message='确认金额')
        assert result(accepted)['data']['request_answers']['budget_minor']==500000
        ref=reference(api,accepted)
        assert ref['plans']['P1']['current']['spending_request']['fund_purpose']=='学费'
        assert not ref['draft_plans']
        assert api.get('/bank/wealth',headers=auth).json()['data']['orders']==[]


def test_two_unconfirmed_drafts_survive_switching_and_confirmation(tmp_path):
    travel={**ANSWERS,'budget':'3000','fund_purpose':'旅游'}
    model=Scripted(call('wealth_plan',{'answers':ANSWERS}),
                   call('wealth_plan',{'action':'new','answers':travel}),
                   call('wealth_plan',{'plan_id':'P1'}),
                   call('wealth_plan',{'plan_id':'P1'}),
                   call('wealth_plan',{}),answer(),
                   call('wealth_plan',{'plan_id':'P2'}),
                   call('wealth_plan',{}),answer())
    with client(tmp_path,model) as api:
        auth=login(api)
        first=chat(api,auth,message='请比较这笔学费安排')
        thread=first[0][1]['thread_id']
        second=chat(api,auth,thread_id=thread,message='另建一笔三千元旅游预算，其他条件相同')
        ref=reference(api,second)
        assert set(ref['draft_plans'])=={'P1','P2'}
        wrong=chat(api,auth,thread_id=thread,message='确认金额')
        assert '当前计划未改变' in message(wrong)
        assert reference(api,wrong)['active_plan']=='P2'
        switched=chat(api,auth,thread_id=thread,message='切换到P1学费草稿')
        assert '5,000' in message(switched) and '确认金额' in message(switched)
        first_confirmed=chat(api,auth,thread_id=thread,message='确认金额')
        one=reference(api,first_confirmed)
        assert one['plans']['P1']['current']['spending_request']['budget_minor']==500000
        assert one['draft_plans']['P2']['terms']['budget_minor']==300000
        switched=chat(api,auth,thread_id=thread,message='切换到P2旅游草稿')
        assert '3,000' in message(switched)
        second_confirmed=chat(api,auth,thread_id=thread,message='确认金额')
        two=reference(api,second_confirmed)
        assert two['plans']['P1']==one['plans']['P1']
        assert two['plans']['P2']['current']['spending_request']['budget_minor']==300000


def test_category_proposal_requires_confirmation_and_rejects_stale_version(tmp_path):
    model=Scripted()
    with statement_client(tmp_path,model) as api:
        auth=login(api)
        commit(api,auth,upload(api,auth))
        before=query(api,auth)
        selected=next(row for row in before['rows'] if row['merchant']=='杭州西湖酒店' and row['kind']=='EXPENSE')
        args={'record_id':selected['record_id'],'category':'餐饮','merchant_rule':True}
        model.answers=[call('statement_query',{'period':'全部','merchant':'杭州西湖酒店'}),
                       call('statement_category_proposal',args,'category'),answer('已修改（此模型措辞必须被工具回执替换）')]
        turn=chat(api,auth,message='把杭州西湖酒店这个商户以后改成餐饮')
        proposal=next(d['payload'] for e,d in turn if e=='card' and d.get('type')=='result'
                      and d['payload']['operation']=='STATEMENT_CATEGORY_PROPOSAL')
        assert '当前尚未保存' in message(turn) and '已修改' not in message(turn)
        assert query(api,auth)['dataset_version']==before['dataset_version']
        assert proposal['data']['subject']['record_id']==selected['record_id']
        payload=proposal['data']['category_proposal']
        changed=api.post('/bank/statements/category',headers=auth,json=payload)
        assert changed.status_code==200 and changed.json()['version']==before['dataset_version']+1
        after=query(api,auth)
        assert all(r['category']=='餐饮' for r in after['rows'] if r['merchant']=='杭州西湖酒店')
        assert after['net_expense_minor']==before['net_expense_minor']
        rejected=api.post('/bank/statements/category',headers=auth,json=payload)
        assert rejected.status_code==400 and '数据已变化' in rejected.json()['message']
        assert query(api,auth)['dataset_version']==after['dataset_version']


def test_viewing_confirmed_plan_preserves_other_unconfirmed_draft(tmp_path):
    travel={**ANSWERS,'budget':'3000','fund_purpose':'旅游'}
    model=Scripted(call('wealth_plan',{'answers':ANSWERS}),
                   call('wealth_plan',{}),answer(),
                   call('wealth_plan',{'action':'new','answers':travel}),
                   call('wealth_plan',{'plan_id':'P1','action':'current'}),answer())
    with client(tmp_path,model) as api:
        auth=login(api)
        opening=chat(api,auth,message='请比较这笔学费安排')
        thread=opening[0][1]['thread_id']
        chat(api,auth,thread_id=thread,message='确认金额')
        second=chat(api,auth,thread_id=thread,message='另建一笔三千元旅游预算，其他条件相同')
        draft=reference(api,second)['draft_plans']['P2']
        viewed=chat(api,auth,thread_id=thread,message='查看P1当前方案')
        assert reference(api,viewed)['draft_plans']['P2']==draft


def test_legacy_plan_actions_reserve_draft_ids_and_resume_the_right_amount(tmp_path):
    travel={**ANSWERS,'budget':'3000','fund_purpose':'旅游'}
    model=Scripted(call('wealth_plan',{'action':'new','answers':travel}),
                   call('wealth_plan',{'plan_id':'P1','action':'current'}),answer(),
                   call('wealth_plan',{'plan_id':'P2'}),
                   call('wealth_plan',{}),answer())
    with client(tmp_path,model) as api:
        auth=prepared(api)
        opening=chat(api,auth,message='预算5000元，12月20日交学费，费用尽量低')
        thread=opening[0][1]['thread_id']
        def ask(text):
            return chat(api,auth,thread_id=thread,message=text)
        first=reference(api,opening)['plans']['P1']['current']
        second=ask('另建一笔三千元旅游预算，其他条件相同')
        draft=reference(api,second)['draft_plans']['P2']
        ask('查看P1当前方案')
        for text in ('当前方案','如果改成12月15日要用呢','取消试算','切换到P1'):
            viewed=ask(text)
            assert reference(api,viewed)['draft_plans']['P2']==draft
            assert reference(api,viewed)['plans']['P1']['current']==first
        ask('如果改成12月15日要用呢')
        adopted=reference(api,ask('采用试算方案'))
        assert adopted['draft_plans']['P2']==draft
        assert adopted['plans']['P1']['previous']==first
        first=adopted['plans']['P1']['current']
        third=ask('另外一笔计划：我有8000元，12月25日交房租，费用尽量低')
        book=reference(api,third)
        assert book['active_plan']=='P3' and set(book['plans'])=={'P1','P3'}
        assert book['draft_plans']['P2']==draft
        resumed=ask('切换到P2')
        assert '3,000' in message(resumed) and '确认金额' in message(resumed)
        accepted=reference(api,ask('确认金额'))
        assert accepted['plans']['P2']['current']['spending_request']['budget_minor']==300000
        assert accepted['plans']['P1']['current']==first
        assert accepted['plans']['P3']==book['plans']['P3']


def test_reset_preserves_personal_data_and_rebinds_tools_and_analysis_clock():
    bank=lambda:datetime(2026,10,18,12,tzinfo=SG_TZ)
    actual=lambda:datetime(2026,12,2,12,tzinfo=SG_TZ)
    model=Scripted(call('statement_query',{'period':'本月'}),answer())
    with TestClient(create_app(demo=True,clock=bank,analysis_clock=actual,query_model=model),
                    base_url='http://localhost') as api:
        auth=login(api)
        commit(api,auth,upload(api,auth))
        before=query(api,auth)
        assert api.post('/demo/reset',headers=auth).status_code==200
        fresh=login(api)
        assert query(api,fresh)['count']==before['count']
        turn=chat(api,fresh,message='查看导入账单的本月支出')
        assert result(turn)['data']['start']=='2026-12-01'
        tools=[t['function']['name'] for t in api.app.state.service.runtime.query_agent.tools]
        assert len(tools)==len(set(tools))
        assert 'external_product' in tools and 'statement_category_proposal' in tools
