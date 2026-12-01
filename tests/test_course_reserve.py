from test_wealth_request import client, message
from test_api_http import chat, login, result
from test_bank_forms import form
from test_wealth import FIELDS, confirm


def test_reserve_only_asks_if_results_change(tmp_path):
    with client(tmp_path) as api:
        auth = login(api)
        confirm(api, auth, form(api, auth, 'SAVE_WEALTH_PROFILE', **{**FIELDS, 'early_redemption':'可以'}))
        opening = '我有两万块，12月15日要用钱，费用尽量低，'
        first = chat(api, auth, message=opening+'中间可能要用一部分')
        assert '预留多少元' in message(first)
        def follow(reply):
            return chat(api, auth, thread_id=first[0][1]['thread_id'], message=reply)
        assert '超过' in message(follow('25000元'))
        data = result(follow('3000元'))['data']
        assert data['request_answers']['budget_minor'] == 1700000
        changed = result(follow('用钱日期改为12月12日'))['data']
        assert changed['request_answers']['budget_minor'] == 1700000
        stable = result(chat(api, auth, message=opening+'中间最多用5000元'))['data']
        assert stable['request_answers']['budget_minor'] == 1500000
        assert '排序一致' in stable['reserve_note']
        third = chat(api, auth, message=opening+'我可能提前用钱')
        def answer(value):
            return chat(api, auth, thread_id=third[0][1]['thread_id'], message=value)
        assert '给一个上限' in message(answer('不确定'))
        assert result(answer('最多5000元'))['data']['request_answers']['budget_minor'] == 1500000
        all_reserved = chat(api, auth, message=opening+'中间可能用一部分')
        empty = chat(api, auth, thread_id=all_reserved[0][1]['thread_id'], message='全部预留')
        assert '金额为 0 元' in message(empty)
        assert api.get('/bank/wealth', headers=auth).json()['data']['orders'] == []
