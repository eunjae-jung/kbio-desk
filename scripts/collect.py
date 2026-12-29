"""데이터 수집. 사용법: python scripts/collect.py [prices|disclosures|news|fin|ipo|all] [--full]

- prices      : 326개사 + 지수 5년 주가 (매일)
- disclosures : DART 공시. --full 이면 종목별 3년 백필, 아니면 최근 10일 증분 (매일)
- news        : 관심 종목(universe.json 의 watch) Google 뉴스 30일 (매일)
- fin         : 최근 분기 재무, CB·BW·유증 결정, 최대주주, 전환가 조정 공시 (주 1회 + 분기보고서 시즌)
- ipo         : 최근 3년 상장사 공모가·주관사 (주 1회)
"""
import re
import sys
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from common import (CFG, KST, RAW, api, dart_list, doctext, load, log, num, p, save,
                    save_doc_cache, today, universe, ymd)

U = universe()


def tick(u):
    return u['code'] + ('.KS' if u['mkt'] == '코스피' else '.KQ')


# ------------------------------------------------------------------ prices
def prices():
    import yfinance as yf
    tickers = [tick(u) for u in U] + ['^KQ11', '^KS11']
    log('prices', len(tickers))
    df = yf.download(tickers, period='5y', auto_adjust=True, progress=False, threads=True, group_by='column')['Close']
    out = {}
    for t in tickers:
        if t not in df:
            continue
        s = df[t].dropna()
        if len(s):
            out[t] = {'d': [x.strftime('%Y-%m-%d') for x in s.index], 'c': [round(float(v), 2) for v in s.values]}
    _drop_intraday(out)
    _refresh_index(yf, out)
    _naver_fill(out)
    save(p(RAW, 'prices.json'), out)
    # 발행주식수: 주 1회 (월요일) 또는 없을 때
    sh = load(p(RAW, 'shares.json'), {})
    if today().weekday() == 0 or len(sh) < len(U) * 0.9:
        def f(u):
            try:
                return u['code'], float(yf.Ticker(tick(u)).fast_info['shares'])
            except Exception:
                return u['code'], sh.get(u['code'])
        with ThreadPoolExecutor(8) as ex:
            sh = {k: v for k, v in ex.map(f, U) if v}
        save(p(RAW, 'shares.json'), sh)
    log('prices done', len(out), 'shares', len(sh))


def _drop_intraday(out):
    """장중(평일 16시 전)에 수동 실행하면 오늘 값은 종가가 아니므로 버린다."""
    now = datetime.now(KST)
    if now.weekday() < 5 and now.hour < 16:
        t0 = now.strftime('%Y-%m-%d')
        for v in out.values():
            while v['d'] and v['d'][-1] == t0:
                v['d'].pop(); v['c'].pop()


def _stock_asof(out):
    """종목 다수의 마지막 거래일 (지수와 무관한 기준일)"""
    from collections import Counter
    lasts = [v['d'][-1] for k, v in out.items() if not k.startswith('^') and v['d']]
    return Counter(lasts).most_common(1)[0][0] if lasts else None


def _refresh_index(yf, out):
    """지수가 종목보다 늦게 올라오는 경우(야후 지연)가 있어, 늦으면 지수만 다시 받아 붙인다."""
    asof = _stock_asof(out)
    if not asof:
        return
    for t in ('^KQ11', '^KS11'):
        cur = out.get(t)
        if cur and cur['d'] and cur['d'][-1] >= asof:
            continue
        try:
            h = yf.Ticker(t).history(period='1mo', auto_adjust=True)['Close'].dropna()
        except Exception as e:
            log('index refetch fail', t, e); continue
        add = [(x.strftime('%Y-%m-%d'), round(float(v), 2)) for x, v in zip(h.index, h.values)]
        add = [(d, c) for d, c in add if d <= asof and (not cur or not cur['d'] or d > cur['d'][-1])]
        if cur is None:
            cur = out[t] = {'d': [], 'c': []}
        for d, c in add:
            cur['d'].append(d); cur['c'].append(c)
        log('index refetch', t, 'last', cur['d'][-1] if cur['d'] else None, 'stocks', asof)


NAVER_IDX = {'^KQ11': 'KOSDAQ', '^KS11': 'KOSPI'}


def _naver_daily(sym, count=60):
    """네이버 일봉(종가) — 야후에 빠진 날짜를 메우는 용도"""
    import re
    import urllib.request
    url = f'https://fchart.stock.naver.com/sise.nhn?symbol={sym}&timeframe=day&count={count}&requestType=0'
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    txt = urllib.request.urlopen(req, timeout=15).read().decode('euc-kr', 'ignore')
    rows = re.findall(r'data="(\d{8})\|[^|]*\|[^|]*\|[^|]*\|([\d.]+)\|', txt)
    return [(f'{d[:4]}-{d[4:6]}-{d[6:]}', float(c)) for d, c in rows]


def _naver_fill(out, window=40):
    """야후 일봉이 빠지거나 늦은 종목·지수(신규상장주, 지수 지연)를 네이버 일봉으로 메운다.
    기준: 종목 다수의 최근 window개 거래일 중 하나라도 없으면 보충. 기준일(asof) 이후 값은 넣지 않음."""
    from collections import Counter
    asof = _stock_asof(out)
    if not asof:
        return
    days = Counter(d for k, v in out.items() if not k.startswith('^') for d in v['d'][-window:])
    n = sum(1 for k in out if not k.startswith('^'))
    ref = sorted(d for d, c in days.items() if c >= n * 0.5 and d <= asof)[-window:]
    if not ref:
        return
    targets = [t for t in [tick(u) for u in U] + list(NAVER_IDX) if not out.get(t) or not set(ref) <= set(out[t]['d'])]
    filled = []
    for t in targets:
        sym = NAVER_IDX.get(t) or t.split('.')[0]
        try:
            rows = _naver_daily(sym)
        except Exception as e:
            log('naver fail', t, e); continue
        cur = out.setdefault(t, {'d': [], 'c': []})
        m = dict(zip(cur['d'], cur['c']))
        new = {d: c for d, c in rows if d <= asof and d not in m}
        if not new:
            continue
        m.update(new)
        ds = sorted(m)
        cur['d'], cur['c'] = ds, [m[d] for d in ds]
        filled.append((t, len(new)))
    if targets:
        log('naver fill', len(targets), 'targets', filled[:10])


# ------------------------------------------------------------------ disclosures
def _slim(x):
    return {'t': x['report_nm'].strip(), 'd': ymd(x['rcept_dt']), 'r': x['rcept_no'], 'f': x.get('flr_nm', '')}


def backfill_missing(store, t):
    """유니버스에 새로 들어온 회사는 3년치 공시를 한 번 백필"""
    bgn3 = (t - timedelta(days=365 * 3 + 7)).strftime('%Y%m%d')
    for u in universe():
        if u['corp'] not in store:
            store[u['corp']] = [_slim(x) for x in dart_list(u['corp'], bgn3, t.strftime('%Y%m%d'))]
            log('disclosures backfill new company', u['name'], len(store[u['corp']]))


def disclosures(full=False):
    store = load(p(RAW, 'disc.json'), {})
    t = today()
    if full or not store:
        bgn = (t - timedelta(days=365 * 3 + 7)).strftime('%Y%m%d')
        log('disclosures full backfill from', bgn)

        def f(u):
            return u['corp'], [_slim(x) for x in dart_list(u['corp'], bgn, t.strftime('%Y%m%d'))]
        with ThreadPoolExecutor(4) as ex:
            for corp, xs in ex.map(f, U):
                store[corp] = xs
    else:
        backfill_missing(store, t)
        bgn = (t - timedelta(days=10)).strftime('%Y%m%d')
        corps = {u['corp'] for u in U}
        cand = {}
        new = 0
        for cls in ('Y', 'K'):
            for x in dart_list(None, bgn, t.strftime('%Y%m%d'), corp_cls=cls):
                if x['corp_code'] not in corps and re.match(r'(\[.*?\])?(증권신고서\(지분증권\)|투자설명서|증권발행실적보고서)', x['report_nm']):
                    cand[x['corp_code']] = x
                if x['corp_code'] in corps:
                    lst = store.setdefault(x['corp_code'], [])
                    if not any(y['r'] == x['rcept_no'] for y in lst):
                        lst.append(_slim(x))
                        new += 1
        log('disclosures incremental new', new)
        add_new_listings(cand)
        backfill_missing(store, t)
    cut = (t - timedelta(days=365 * 3 + 7)).isoformat()
    for k in store:
        store[k] = sorted([x for x in store[k] if x['d'] and x['d'] >= cut], key=lambda x: x['d'], reverse=True)
    save(p(RAW, 'disc.json'), store)


# ------------------------------------------------------------------ 신규 상장 바이오 자동 편입
BIO_IND = (('21', '의약품'), ('271', '의료기기'), ('701', '자연과학 연구개발'), ('2721', '측정·시험기기'))


def add_new_listings(cand):
    """공모 관련 공시를 낸 상장(예정) 회사 중 KSIC가 바이오·헬스케어면 config/universe.json에 추가"""
    if not cand:
        return
    uni = load(p(CFG, 'universe.json'), [])
    have = {u['corp'] for u in uni}
    added = []
    for cc, x in cand.items():
        if cc in have or not x.get('stock_code') or re.search(r'스팩|기업인수목적', x['corp_name']):
            continue
        c = api('company', corp_code=cc)
        ind = c.get('induty_code', '')
        sec = next((lab for pre, lab in BIO_IND if ind.startswith(pre)), None)
        if not sec:
            continue
        uni.append({'name': x['corp_name'], 'dart_name': x['corp_name'], 'code': x['stock_code'], 'corp': cc,
                    'mkt': '코스피' if x['corp_cls'] == 'Y' else '코스닥', 'sec': sec, 'ind': ind[:3], 'watch': False,
                    'added': today().isoformat()})
        added.append(x['corp_name'])
    if added:
        save(p(CFG, 'universe.json'), uni)
        log('신규 상장 편입', added)


# ------------------------------------------------------------------ news
def news():
    import urllib.parse
    import subprocess
    store = load(p(RAW, 'news.json'), {})
    cut = (today() - timedelta(days=45)).isoformat()

    def f(u):
        q = urllib.parse.quote(f'"{u["name"]}"')
        txt = subprocess.run(['curl', '-s', '-m', '20',
                              f'https://news.google.com/rss/search?q={q}+when:30d&hl=ko&gl=KR&ceid=KR:ko'],
                             capture_output=True, text=True).stdout
        items = []
        try:
            for it in ET.fromstring(txt).iter('item'):
                title = it.findtext('title') or ''
                src = it.findtext('source') or ''
                if src and title.endswith(' - ' + src):
                    title = title[:-len(src) - 3]
                d = datetime.strptime(it.findtext('pubDate'), '%a, %d %b %Y %H:%M:%S %Z')
                items.append({'t': title, 's': src, 'd': d.strftime('%Y-%m-%d'), 'u': it.findtext('link')})
        except Exception:
            pass
        return u['code'], items
    W = [u for u in U if u.get('watch')]
    with ThreadPoolExecutor(4) as ex:
        for code, items in ex.map(f, W):
            old = {x['t']: x for x in store.get(code, [])}
            for x in items:
                old.setdefault(x['t'], x)
            store[code] = sorted([x for x in old.values() if x['d'] >= cut], key=lambda x: x['d'], reverse=True)[:40]
    save(p(RAW, 'news.json'), store)
    log('news done', len(W))


# ------------------------------------------------------------------ fin (재무·자금조달·CB)
def _periods(t):
    """최신 보고서 후보 (연도, 보고서코드) 순서대로."""
    y = t.year
    return [(y, '11014'), (y, '11012'), (y, '11013'), (y - 1, '11011'), (y - 1, '11014')]


def _fs(corp, y, rc, prefer='CFS'):
    for fs in (prefer, 'OFS' if prefer == 'CFS' else 'CFS'):
        j = api('fnlttSinglAcntAll', corp_code=corp, bsns_year=str(y), reprt_code=rc, fs_div=fs)
        if j.get('status') == '000':
            return fs, [{k: x.get(k) for k in ('sj_div', 'account_id', 'account_nm', 'thstrm_amount', 'thstrm_add_amount')}
                        for x in j['list'] if x.get('sj_div') in ('BS', 'IS', 'CIS', 'CF')]
    return None, None


REFIX = re.compile(r'(전환가액|행사가액|교환가액).*조정|전환주식의전환가액조정')


def fin_one(u):
    corp = u['corp']
    t = today()
    d = {'corp': corp, 'name': u['name']}
    for y, rc in _periods(t):
        fs, rows = _fs(corp, y, rc)
        if rows:
            d.update(fs=fs, period=[y, rc], cur=rows)
            break
    if 'period' in d:
        y, rc = d['period']
        fy = y if rc == '11011' else y - 1
        for yy in (fy, fy - 1):
            _, rows = _fs(corp, yy, '11011', d['fs'])
            if rows:
                d[f'fy{yy}'] = rows
        if rc != '11011':
            _, rows = _fs(corp, y - 1, rc, d['fs'])
            if rows:
                d['prev_same'] = rows
    bgn = (t - timedelta(days=365 * 3 + 7)).strftime('%Y%m%d')
    end = t.strftime('%Y%m%d')
    for ep, key in (('cvbdIsDecsn', 'cb'), ('bdwtIsDecsn', 'bw'), ('exbdIsDecsn', 'eb'), ('piicDecsn', 'ri')):
        d[key] = api(ep, corp_code=corp, bgn_de=bgn, end_de=end).get('list', []) or []
    # 유무상증자결정은 별도 API. 유상 부분 필드가 piic_ 로 시작하므로 접두어를 떼어 유상증자(ri)와 같은 모양으로 합친다
    for x in api('pifricDecsn', corp_code=corp, bgn_de=bgn, end_de=end).get('list', []) or []:
        y0 = {re.sub(r'^piic_', '', k): v for k, v in x.items()}
        y0['mixed'] = True
        if x.get('rcept_no') not in {r.get('rcept_no') for r in d['ri']}:
            d['ri'].append(y0)
    if 'period' in d:
        y, rc = d['period']
        d['mh'] = api('hyslrSttus', corp_code=corp, bsns_year=str(y), reprt_code=rc).get('list', []) or []
    # 전환가·행사가 조정 공시 (최근 18개월) 파싱
    disc = load(p(RAW, 'disc.json'), {}).get(corp, [])
    cut = (t - timedelta(days=550)).isoformat()
    fixes = []
    for x in sorted([x for x in disc if x['d'] >= cut and REFIX.search(x['t'])], key=lambda x: x['d']):
        txt = doctext(x['r'], 1)
        fixes.append({'d': x['d'], 'r': x['r'], 't': x['t'], 'txt': txt[:6000]})
    d['fix'] = fixes
    return corp, d


FUND_EV = re.compile(r'분기보고서|반기보고서|사업보고서|유상증자|전환사채|신주인수권|교환사채|전환가액|행사가액|교환가액|주요사항보고서|증권신고서|증권발행실적|감자|자기주식|최대주주')


def fin(incremental=False):
    """재무·조달. incremental이면 지난 실행 뒤 재무·조달 관련 공시가 뜬 회사만 다시 받는다."""
    store = load(p(RAW, 'fin.json'), {}) if incremental else {}
    since = store.get('_asof', '0000-00-00')
    if incremental:
        disc = load(p(RAW, 'disc.json'), {})
        todo = [u for u in U if 'eb' not in (store.get(u['corp']) or {}) or  # 교환사채 항목이 없는 예전 자료는 한 번 다시 받음
                any(x['d'] >= since and FUND_EV.search(x['t']) for x in disc.get(u['corp'], []))]
    else:
        todo = list(U)
    log('fin', '증분' if incremental else '전체', len(todo), '/', len(U), 'since', since)
    with ThreadPoolExecutor(4) as ex:
        for k, (corp, d) in enumerate(ex.map(fin_one, todo), 1):
            store[corp] = d
            if k % 50 == 0:
                log('fin', k, '/', len(todo))
    store['_asof'] = today().isoformat()
    save(p(RAW, 'fin.json'), store)
    save_doc_cache()
    import cashev
    cashev.main()  # 결산 이후 납입 결과·자기사채 매도/취득
    log('fin done', sum(1 for v in store.values() if isinstance(v, dict) and 'period' in v))


# ------------------------------------------------------------------ ipo
def ipo():
    """유니버스 종목 중 최근 3년 내 '증권발행실적보고서'(기업공개) 공시가 있는 회사."""
    disc = load(p(RAW, 'disc.json'), {})
    out = load(p(RAW, 'ipo.json'), {})
    for u in U:
        xs = [x for x in disc.get(u['corp'], []) if '증권발행실적보고서' in x['t']]
        for x in sorted(xs, key=lambda x: x['d']):
            if u['code'] in out and out[u['code']].get('r') == x['r']:
                break
            txt = doctext(x['r'], 3)
            if '기업공개' not in txt[:4000]:
                continue
            i = txt.find('인수기관별 인수금액')
            seg = txt[i:i + 1500].split('3. 청약')[0] if i >= 0 else ''
            m = re.search(r'계\s+([\d,]{4,})\s+([\d,]{6,})', seg)
            price = None
            if m:
                q, a = num(m.group(1)), num(m.group(2))
                if q and a:
                    price = round(a / q / 10) * 10
            uw = []
            for nm, role in re.findall(r'([가-힣A-Za-z&()㈜]+?(?:증권|투자증권|금융투자)\s*(?:\(주\)|㈜|주식회사)?)\s+[\d,]+\s+[\d,]+\s+[\d.]+\s*((?:공동)?\s*대표\s*주관(?:회사|사)?|공동\s*주관(?:회사|사)?|인수(?:회사|단)?|-)?', seg):
                nm = re.sub(r'\(주\)|㈜|주식회사', '', nm).strip()
                nm = {'케이비증권': 'KB증권', '엔에이치투자증권': 'NH투자증권', '아이비케이투자증권': 'IBK투자증권',
                      '디비금융투자': 'DB금융투자', '에스케이증권': 'SK증권'}.get(nm, nm)
                tag = '(공동)' if role and '공동' in role and '대표' not in role else ''
                if nm and nm + tag not in uw:
                    uw.append(nm + tag)
            out[u['code']] = {'name': u['name'], 'code': u['code'], 'r': x['r'], 'filed': x['d'], 'price': price, 'uw': ', '.join(uw)}
            break
    save(p(RAW, 'ipo.json'), out)
    save_doc_cache()
    log('ipo done', len(out))


if __name__ == '__main__':
    args = sys.argv[1:] or ['all']
    full = '--full' in args
    jobs = [a for a in args if not a.startswith('--')]
    if 'all' in jobs:
        jobs = ['prices', 'disclosures', 'news', 'fin', 'ipo']
    for j in jobs:
        if j == 'disclosures':
            disclosures(full)
        elif j == 'fin':
            fin(incremental='--inc' in args)
        else:
            globals()[j]()
