"""Interpret a stated subscription plan as a local Beijing date and minute."""
import re
import unicodedata
from datetime import date, datetime, time, timedelta


_NUM = r'[0-9零〇一二两三四五六七八九十]+'
_PERIOD = r'凌晨|清晨|早上|上午|中午|下午|傍晚|晚上'
_WHEN = r'今天|今日|明天|明日|后天|\d{4}-\d{2}-\d{2}|(?:\d{4}年)?\d{1,2}月\d{1,2}[日号]'
_PLAN = re.compile(r'(?:如果|假如|那)?(?:我)?(?:计划|准备|只能在|能在|可以在|只能|在)?'
                   r'(?P<label>(?:把)?(?:购买|买入|申购)时间)?(?:改为|改到|改成|换成|定在|是|为|按)?'
                   rf'(?P<day>{_WHEN})?(?P<clock>[0-9:零〇一二两三四五六七八九十凌晨清晨早上中午下晚傍点时分整半刻约大概多左右到之间]+?)'
                   r'(?P<buy>(?:我)?(?:才|就)?(?:能|可以|方便|打算|准备)?(?:购买|买入|买|申购)(?:理财产品|理财)?)?(?:的话|吧)?')
_CLOCK = re.compile(rf'(?P<period>{_PERIOD})?(?P<h>{_NUM})(?::(?P<m>\d{{2}})|[点时](?P<spoken>半|一刻|三刻|整|{_NUM}分?)?)')
_QUESTION = re.compile(
    r'(?:那|请问)?(?:(?:(?:哪些|哪几款)(?:产品)?)?(?:还)?(?:赶不赶得上|能不能赶上|赶得上|能赶上|来得及)'
    r'(?:(?:当日|今天)?申购)?(?:截止(?:时间|点)?)?(?:吗)?|'
    r'(?:这笔钱)?(?:最早|最迟)(?:可以|能|可|会)?(?:在|到)?(?:几号|几日|哪天|哪一天|什么时候|何时)'
    r'(?:之?前)?(?:可以|能|可|会)?(?:到账|用上|用钱|用|取用|拿到)(?:这笔钱|钱)?)')


def stated_time(message, contextual):
    text = re.sub(r'\s+', '', unicodedata.normalize('NFKC', message)).rstrip('。?!')
    clauses = [c for c in re.split('[,。;?!]',text) if c and not _QUESTION.fullmatch(c)]
    if len(clauses)!=1:
        return None
    match = _PLAN.fullmatch(clauses[0])
    if match and (match['label'] or match['buy'] or contextual) and re.search(
            rf'[:点时]|{_PERIOD}', match['clock']):
        return match['day'], match['clock']
    return None


def mentions_clock(text):
    return re.search(rf'{_NUM}(?:[:：][0-9]|[点时])',text) is not None


_LATEST_REDEMPTION = re.compile(
    r'(?:那|请问)?(?:我|各款产品|每款产品)?(?:最晚|最迟)(?:要在|需要在|应在|在)?'
    r'(?:哪天|哪一天|什么时候|几日|几号|何时)(?:要|需要|能|可以)?(?:提交|提出|申请|办理)?'
    r'(?:普通)?赎回(?:申请)?(?:才能(?:按时|及时)到账)?')
_WEEK = r'(?:每个?|每逢|本|这|下)?(?:周|星期|礼拜)[一二三四五六日天]'
_EXACT_DAY = rf'(?:{_WHEN}|(?:本|这|下)(?:周|星期|礼拜)[一二三四五六日天])'
_EDIT_DATE = re.compile(rf'(?:但是|不过|另外|但)?(?:我)?(?:只把|把)?(?P<day>{_EXACT_DAY}|那一天|那天|当天)'
                        r'(?:那天|当天|这次)?(?:我)?(?P<edit>.+)')
_NEW_CLOCK = re.compile(rf'(?:的?赎回(?:时间|时刻))?(?:临时)?(?:要等到|要到|改到|改成|改为|只有|只能在|只能|推迟到|提前到)'
                        rf'(?P<clock>{_CLOCK.pattern})?(?:才)?(?:有空|方便|可以|能)?(?:办理)?(?:普通)?(?:赎回)?')
_ONLY_AFTER = re.compile(rf'(?P<clock>{_CLOCK.pattern})才(?:有空|方便|可以|能)(?:办理)?(?:普通)?(?:赎回)?')


def dated_edits(message):
    """Extract one-off availability edits; leave spending dates and order commands alone."""
    normalized = re.sub(r'\s+', '', unicodedata.normalize('NFKC', message))
    edits, remaining = [], []
    for clause in filter(None, re.split('[,。;!\\n]', normalized)):
        match = _EDIT_DATE.fullmatch(clause)
        if match:
            detail = match['edit']
            if re.fullmatch(r'(?:临时)?(?:全天)?(?:没空|没时间|不方便|无法|不能)(?:办理)?(?:普通)?(?:赎回)?|跳过这次赎回安排', detail):
                edits.append((match['day'], 'skip', None))
                continue
            if re.fullmatch(r'(?:还是)?(?:恢复|按|照)(?:原来|原先|原本|平时|原)(?:的)?(?:赎回)?(?:安排|时段|时间)', detail):
                edits.append((match['day'], 'restore', None))
                continue
            changed = _NEW_CLOCK.fullmatch(detail) or _ONLY_AFTER.fullmatch(detail)
            if changed:
                edits.append((match['day'], 'change', changed['clock']))
                continue
        remaining.append(clause)
    return edits, '，'.join(remaining)


def complete_dated_edit(question, message):
    """Only fill the field we asked for, without reinterpreting a spend date or purchase time."""
    value = re.sub(r'\s+', '', unicodedata.normalize('NFKC', message)).strip('。!')
    pattern = _EXACT_DAY if question['field'] == 'date' else _CLOCK.pattern
    if not re.fullmatch(pattern, value):
        return None
    label, action, clock = question['remaining'][0]
    edit = (value, action, clock) if question['field'] == 'date' else (label, action, value)
    return [edit, *question['remaining'][1:]]


_DAY_CHOICE = rf'(?:{_WEEK}|{_WHEN})'
_DAYS = rf'(?:(?:每个|每逢)?(?:工作日|交易日)|{_DAY_CHOICE}(?:[、和或及]{_DAY_CHOICE})*)'
_REDEEM_SLOT = re.compile(
    r'(?:我)?(?:改成|改为|改到)?(?:只能在|只能|只有在|只有|可以在|在)?(?:把)?(?:普通)?(?:赎回时间(?:改成|改为|改到|是|为)?)?'
    rf'(?P<days>{_DAYS})(?P<clock>.*?)'
    r'(?:我)?(?:才|就)?(?:方便|有空|能|可以|可)?(?:办理|申请|提交)?(?:普通)?赎回(?:申请)?(?:的?话)?')


def redemption_slot(message, contextual=False):
    """Extract an affirmative workday availability clause, preserving other constraints."""
    text = re.sub(r'\s+', '', unicodedata.normalize('NFKC', message)).strip('。?!')
    text = re.sub(rf'(?<=用钱)(?=我?(?:只有|只能在|只能)?{_DAYS})', ',', text)
    parts = [c for c in re.split('[,。;?!]', text) if c]
    clauses = [c for c in parts if not _LATEST_REDEMPTION.fullmatch(c)]
    for index, clause in enumerate(clauses):
        match = _REDEEM_SLOT.fullmatch(clause)
        if match:
            return match['days'], match['clock'], '，'.join(clauses[:index] + clauses[index+1:])
        match = re.fullmatch(rf'(?:把)?赎回时间(?:改成|改为|改到|是|为)?({_DAYS})(.*)', clause)
        if match:
            return match[1], match[2], '，'.join(clauses[:index] + clauses[index+1:])
    if contextual and len(clauses) == 1:
        match = re.fullmatch(rf'(?:改成|改为|改到|换成)?(?:只有|只能在)?({_DAYS})?({_CLOCK.pattern})(?:才有空|有空)?', clauses[0])
        if match:
            return match[1], match[2], ''
    if len(clauses) < len(parts):
        return None, None, '，'.join(clauses)
    return None


_SLOT_PART = re.compile(
    rf'(?:我)?(?:改为|改成|换成)?(?:只有在|只有|只能在|在)?(?P<when>{_DAYS})'
    rf'(?P<hour>{_CLOCK.pattern})?(?:我)?(?:才|就)?(?:有空|方便|可以|能)?'
    r'(?:办理|申请|提交)?(?:普通)?(?:赎回(?:申请)?)?(?=$|[、和或及])')


def redemption_plan(message, contextual=False):
    """Read paired days and clocks without separating a shared-clock day list."""
    text = re.sub(r'\s+', '', unicodedata.normalize('NFKC', message)).strip('。?!')
    if '赎回' in text or contextual:
        text = re.sub(rf'(?<=用钱)(?=我?(?:只有|只能在)?{_DAYS})', ',', text)
        pairs, remaining = [], []
        for clause in filter(None, re.split('[,。;?!]', text)):
            if _LATEST_REDEMPTION.fullmatch(clause):
                continue
            segment = []
            position = 0
            while position < len(clause):
                match = _SLOT_PART.match(clause, position)
                if not match:
                    remaining.append(clause)
                    break
                segment.append((match['when'], match['hour']))
                position = match.end() + 1
            else:
                pairs.extend(segment)
        if len(pairs) > 1:
            return pairs, '，'.join(remaining)
        if contextual:
            edit = re.fullmatch(rf'(?:把)?({_DAYS})(?:的?赎回时间)?(?:改成|改为|改到|换成)({_CLOCK.pattern})(?:赎回)?', text)
            if edit:
                return [(edit[1], edit[2])], ''
    single = redemption_slot(message, contextual)
    if single:
        days, clock, rest = single
        return [(days, clock)], rest
    return None


def redemption_days(label, today):
    if '工作日' in label or '交易日' in label:
        return []
    result = []
    for item in re.split('[、和或及]', label):
        if re.fullmatch(_WEEK, item):
            weekday = item[-1].replace('天', '日')
            if item.startswith(('本','这','下')):
                offset = '一二三四五六日'.index(weekday) - today.weekday() + (7 if item[0]=='下' else 0)
                result.append((today + timedelta(days=offset)).isoformat())
            else:
                result.append('周' + weekday)
        else:
            result.append(planned_day(item, today).isoformat())
    return list(dict.fromkeys(result))


def planned_day(label, today, previous=None):
    if not label:
        return date.fromisoformat(previous) if previous else today
    if label in ('今天','今日','明天','明日','后天'):
        return today + timedelta(days=2 if label=='后天' else int(label in ('明日','明天')))
    if '-' in label:
        return date.fromisoformat(label)
    parts = re.findall(r'\d+', label)
    return date(*map(int, parts if len(parts)==3 else [today.year,*parts]))


def planned_timestamp(day, clock, integer):
    match = _CLOCK.fullmatch(clock)
    if not match:
        raise ValueError
    h = integer(match['h'])
    spoken = (match['spoken'] or '').removesuffix('分')
    if match['m']:
        minute = int(match['m'])
    elif spoken in ('','整','半','一刻','三刻'):
        minute = {'':0,'整':0,'半':30,'一刻':15,'三刻':45}[spoken]
    else:
        minute = integer(spoken)
    period = match['period']
    if period == '中午':
        if h in (1,2):
            h += 12
        if not 11 <= h <= 14:
            raise ValueError
    elif h >= 13 and period in ('下午','傍晚','晚上'):
        if (period == '下午' and h > 18) or (period in ('傍晚','晚上') and h < 16):
            raise ValueError
    elif period and not (period == '凌晨' and h == 0):
        if not 1 <= h <= 12:
            raise ValueError
        if period in ('下午','傍晚','晚上'):
            if h==12 and period in ('傍晚','晚上'):
                raise ValueError
            h = h % 12 + 12
        elif h == 12:
            if period != '凌晨':
                raise ValueError
            h = 0
    elif 1 <= h <= 12 and not (match['m'] and len(match['h'])==2):
        raise ValueError
    return datetime.combine(day,time(h,minute)).isoformat(timespec='minutes')
