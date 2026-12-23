# 各市场节假日休市 / 半日市安排：写 out/holidays.json，供提示条滚动展示
# 用法：python pipeline/holidays.py out
# 海外交易所用开源 exchange_calendars（规则 + 交易所公告的临时安排）；
# A 股按国务院节假日安排（holiday-cn 整理的公开 JSON）：工作日中的放假日即休市，调休补班的周末照常休市
import json, sys, datetime as dt, urllib.request
import pandas as pd
import exchange_calendars as xcals

OUT = (sys.argv[1] if len(sys.argv) > 1 else 'out') + '/holidays.json'
TODAY = pd.Timestamp(dt.datetime.now(dt.timezone.utc).replace(tzinfo=None) + dt.timedelta(hours=8)).normalize().tz_localize(None)
START, END = TODAY - pd.Timedelta(days=3), TODAY + pd.Timedelta(days=120)

EXCH = [  # 交易所代码, 市场, 名称
    ('XHKG', 'HK', '港股'), ('XNYS', 'US', '美股'), ('XTKS', 'JP', '日股'),
    ('XLON', 'GB', '英股'), ('XETR', 'EU', '德股'), ('XKRX', 'KR', '韩股'),
    # 以下供总览地球标注休市（市场代码与 /api/world 的国家代码一致）
    ('XTAI', 'TW', '台股'), ('XSES', 'SG', '新加坡'), ('XBOM', 'IN', '印度'), ('XIDX', 'ID', '印尼'), ('XBKK', 'TH', '泰国'),
    ('XKLS', 'MY', '马来西亚'), ('XPHS', 'PH', '菲律宾'), ('XKAR', 'PK', '巴基斯坦'), ('XASX', 'AU', '澳股'), ('XNZE', 'NZ', '新西兰'),
    ('XTSE', 'CA', '加股'), ('XMEX', 'MX', '墨西哥'), ('BVMF', 'BR', '巴西'), ('XPAR', 'FR', '法国'), ('XAMS', 'NL', '荷兰'),
    ('XSWX', 'CH', '瑞士'), ('XMAD', 'ES', '西班牙'), ('XMIL', 'IT', '意大利'), ('XMOS', 'RU', '俄罗斯'), ('XIST', 'TR', '土耳其'),
    ('XTAE', 'IL', '以色列'), ('XSAU', 'SA', '沙特'), ('XJSE', 'ZA', '南非'),
]
NAME = {
    "New Year's Day": '元旦', "New Year's Eve": '跨年', "New Year's Holiday (Dec 31)": '年末休市', "New Year's Holiday (Jan 2)": '新年假期',
    "New Year's Holiday (Jan 3)": '新年假期', 'End of Year Holiday': '年末休市', 'Christmas': '圣诞节', 'Christmas Eve': '平安夜',
    'Boxing Day': '节礼日', 'Weekend Boxing Day': '节礼日（补休）', 'Good Friday': '耶稣受难日', 'Easter Monday': '复活节星期一',
    'Dr. Martin Luther King Jr. Day': '马丁·路德·金纪念日', "President's Day": '总统日', 'Memorial Day': '阵亡将士纪念日',
    'Juneteenth National Independence Day': '六月节', 'July 4th': '独立日', 'Labor Day': '劳动节', 'Labour Day': '劳动节',
    'Thanksgiving': '感恩节', 'Early May Bank Holiday': '五月银行假日', 'Spring Bank Holiday': '春季银行假日', 'Summer Bank Holiday': '夏季银行假日',
    'Coming of Age Day (2000 onwards)': '成人节', 'National Foundation Day': '建国纪念日', "Emperor Naruhito's Birthday": '天皇诞生日',
    'Showa Day': '昭和日', 'Constitution Memorial Day': '宪法纪念日', 'Greenery Day': '绿之日', "Children's Day": '儿童节',
    'Marine Day (2022 onwards)': '海之日', 'Mountain Day (2022 onwards)': '山之日', 'Respect for the Aged Day (2003 onwards)': '敬老日',
    'Health and Sports Day (2022 onwards)': '体育日', 'Culture Day': '文化日', 'Labor Thanksgiving Day': '勤劳感谢日',
    'Hong Kong Special Region Establishment Day': '香港回归纪念日', 'National Day': '国庆节',
    "Seollal (New Year's Day by the lunar)": '春节', "Seollal (New Year's Day by the lunar) (+1 day)": '春节', "Seollal (New Year's Day by the lunar) (-1 day)": '春节',
    'Chuseok (Korean Thanksgiving Day)': '中秋节', 'Chuseok (Korean Thanksgiving Day) (+1 day)': '中秋节', 'Chuseok (Korean Thanksgiving Day) (-1 day)': '中秋节',
    "Buddha's Birthday": '佛诞', 'Independence Movement Day': '三一节', 'National Liberation Day': '光复节', 'Korean National Foundation Day': '开天节',
    'Hangul Proclamation Day': '韩文日', 'Black Friday': '黑色星期五', 'Last Working Day of Year Early Close': '年末最后交易日',
    'Australia Day': '澳大利亚国庆日', 'Anzac Day': '澳新军团日', "King's Birthday": '国王生日', "Queen's Birthday": '女王生日',
    'Waitangi Day': '怀唐伊日', 'Canada Day': '加拿大国庆日', 'Family Day': '家庭日', 'Victoria Day': '维多利亚日', 'Civic Holiday': '公民日',
    'Ascension Day': '耶稣升天日', 'Whit Monday': '圣灵降临节翌日', 'Swiss National Day': '瑞士国庆日', 'Assumption Day': '圣母升天节',
    'All Saints Day': '万圣节', "All Saints' Day": '万圣节', 'Epiphany': '主显节', 'Corpus Christi': '基督圣体节', 'Republic Day': '共和国日',
    'Independence Day': '独立日', 'Carnival': '狂欢节', 'Tiradentes': '拔牙者节', 'Christmas Day': '圣诞节', 'Day of Goodwill': '亲善日',
    'Freedom Day': '自由日', 'Youth Day': '青年节', "Workers' Day": '劳动节', 'Heritage Day': '传承日', 'Day of Reconciliation': '和解日',
    'Human Rights Day': '人权日', 'Revolution Day': '革命纪念日', 'Constitution Day': '宪法日',
    'Day of the Dead': '亡灵节', 'Holy Thursday': '濯足节', 'Defender of the Fatherland Day': '祖国保卫者日',
    "International Women's Day": '国际妇女节', 'Spring and Labour Day': '劳动节', 'Victory Day': '胜利日', 'Russia Day': '俄罗斯日',
    'Unity Day': '民族团结日', 'New Year Holiday': '新年假期', 'Peace Memorial Day': '和平纪念日',
    'Tomb Sweeping Day': '清明节', 'Dragon Boat Festival': '端午节', 'Mid-Autumn Festival': '中秋节', 'Lunar New Year': '农历新年',
    'Chinese New Year': '农历新年', 'Hari Raya Puasa': '开斋节', 'Hari Raya Haji': '哈芝节', 'Deepavali': '屠妖节', 'Vesak Day': '卫塞节',
    'Songkran': '泼水节', 'Coronation Day': '加冕日', 'Chakri Memorial Day': '却克里王朝纪念日',
    'Eid al-Fitr': '开斋节', 'Eid al-Adha': '宰牲节', 'Diwali': '排灯节', 'Holi': '洒红节', 'Mahatma Gandhi Jayanti': '甘地诞辰',
    'Saudi National Day': '沙特国庆日', 'Founding Day': '沙特建国日', 'Rizal Day': '黎刹日', 'Bonifacio Day': '博尼法西奥日',
    'Last Trading Day Before Christmas': '平安夜', 'Vespera Natal': '平安夜', 'Christmas Eve Early Close': '平安夜',
    'Business Day prior to Christmas Day': '平安夜', 'Natal': '圣诞节', 'Birthday of Quaid-e-Azam & Christmas': '圣诞节',
    'Last Trading Day Of Calendar Year': '年末最后交易日', 'Ano Novo': '跨年', "Business Day prior to New Year's Day": '跨年',
    'Dia da Confraternizacao Universal': '元旦', "Day after New Year's Day": '新年假期', "New Year's Holiday": '新年假期',
    'Orthodox Christmas': '东正教圣诞节', 'Constitution Day Observed': '宪法日', 'Federal Territory Day': '联邦直辖区日',
    'Kashmir Day': '克什米尔团结日', 'Carnaval Segunda': '狂欢节', 'Carnaval Terca': '狂欢节', 'Saudi Founding Day': '沙特建国日',
    "Women's Day": '国际妇女节', "Juarez's Birthday Observed": '华雷斯诞辰', 'Purim': '普珥节', 'Maundy Thursday': '濯足节',
    "Women and Children's Day": '妇幼节', 'Araw Ng Kagitingan': '英勇日', 'Songkran Festival': '泼水节',
    'Kashmir Solidarity Day': '克什米尔团结日', 'Pakistan Day': '巴基斯坦日', 'Iqbal Day': '伊克巴尔日', 'Quaid-e-Azam Day': '真纳诞辰',
}
# 交易所公告的临时安排（农历节日等）没有名称，按月份推断
ADHOC = {
    'HK': {1: '农历新年', 2: '农历新年', 3: '清明节', 4: '清明节', 5: '佛诞', 6: '端午节', 9: '中秋节翌日', 10: '重阳节'},
    'JP': {3: '春分日', 9: '秋分日'},
    'TW': {1: '农历新年', 2: '农历新年', 4: '清明节', 6: '端午节', 9: '中秋节', 10: '国庆日'},
    'MY': {1: '大宝森节', 2: '农历新年', 3: '开斋节', 5: '卫塞节', 6: '哈芝节'}, 'SG': {2: '农历新年', 3: '开斋节', 5: '卫塞节', 6: '哈芝节'},
    'SA': {3: '开斋节', 5: '宰牲节', 6: '宰牲节'}, 'TR': {3: '开斋节', 5: '宰牲节', 6: '宰牲节'}, 'PH': {2: '农历新年', 3: '开斋节'},
    'ID': {2: '农历新年', 3: '开斋节'}, 'TH': {2: '万佛节'},
}
# 没有名称时按日期推断的通用节日
DATE_NAME = {'12-24': '平安夜', '12-25': '圣诞节', '12-26': '节礼日', '12-31': '跨年', '01-01': '元旦'}


def name_of(n):
    # 没有中文译名的英文节日名不直接展示，交给日期 / 月份推断
    return NAME.get(n) or (None if any('a' <= ch.lower() <= 'z' for ch in str(n)) else n)


def guess(cc, d):
    return DATE_NAME.get(d.strftime('%m-%d')) or ADHOC.get(cc, {}).get(d.month) or '节假日'


def overseas():
    items = []
    for code, cc, mkt in EXCH:
        try:
            c = xcals.get_calendar(code)
        except Exception as e:  # 单个交易所失败不影响其他
            print(code, 'failed', e)
            continue
        end = min(END, c.last_session)
        named = {}
        if c.regular_holidays is not None:
            hs = c.regular_holidays.holidays(START, end, return_name=True)
            for d, n in (hs.items() if isinstance(hs, pd.Series) else []):
                named[pd.Timestamp(d).normalize()] = name_of(n)
        sess = set(c.sessions_in_range(START, end))
        for d in pd.bdate_range(START, end, freq='C', weekmask=c.weekmask):  # 按交易所自己的工作日（如沙特周日至周四）
            if d in sess:
                continue
            items.append({'cc': cc, 'mkt': mkt, 'date': d.strftime('%Y-%m-%d'), 'type': 'closed',
                          'name': named.get(d) or guess(cc, d)})
        for t, cal in c.special_closes:
            hs = cal.holidays(START, end, return_name=True) if hasattr(cal, 'holidays') else pd.Series('', index=pd.DatetimeIndex(cal))
            if isinstance(hs, pd.DatetimeIndex):
                hs = pd.Series('', index=hs)
            for d, n in hs.items():
                d = pd.Timestamp(d)
                if not (START <= d <= end):
                    continue
                if d in sess:
                    items.append({'cc': cc, 'mkt': mkt, 'date': d.strftime('%Y-%m-%d'), 'type': 'early',
                                  'name': name_of(n) or guess(cc, d), 'close': t.strftime('%H:%M'), 'raw': not name_of(n)})
        # 每周固定的短交易日（如以色列周五）不是节假日安排：同一星期几出现 4 次以上的未命名提前收盘去掉
        wk = {}
        for x in items:
            if x['cc'] == cc and x.get('raw'):
                k = pd.Timestamp(x['date']).weekday(); wk[k] = wk.get(k, 0) + 1
        items[:] = [x for x in items if not (x['cc'] == cc and x.get('raw') and wk.get(pd.Timestamp(x['date']).weekday(), 0) >= 4)]
        for x in items:
            x.pop('raw', None)
        print(code, 'ok')
    return items


def china():
    items, seen = [], set()
    for y in sorted({START.year, END.year}):
        try:
            with urllib.request.urlopen(f'https://raw.githubusercontent.com/NateScarlet/holiday-cn/master/{y}.json', timeout=30) as r:
                days = json.load(r)['days']
        except Exception as e:
            print('holiday-cn', y, 'failed', e)
            continue
        for x in days:
            d = pd.Timestamp(x['date'])
            if x.get('isOffDay') and d.weekday() < 5 and START <= d <= END and x['date'] not in seen:
                seen.add(x['date'])
                items.append({'cc': 'CN', 'mkt': 'A 股', 'date': x['date'], 'type': 'closed', 'name': x['name']})
    print('CN', len(items))
    return items


old = {}
try:
    with open(OUT, encoding='utf8') as f:
        old = json.load(f)
except Exception:
    pass
items = overseas()
cn = china()
# A 股数据源失败时沿用上次的结果
if not cn:
    cn = [x for x in old.get('items', []) if x['cc'] == 'CN' and x['date'] >= START.strftime('%Y-%m-%d')]
items += cn
if not items and old.get('items'):
    sys.exit(0)
items.sort(key=lambda x: (x['date'], x['cc']))
with open(OUT, 'w', encoding='utf8') as f:
    json.dump({'generatedAt': dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'), 'items': items}, f, ensure_ascii=False)
print('holidays', len(items))
