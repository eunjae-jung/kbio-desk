"""수집 원본(data/raw) → 화면용 파일(site/data). 사용법: python scripts/build.py"""
import bisect
import math
import re
import shutil
from datetime import date, datetime, timedelta

from common import CFG, KST, RAW, SITE, dart_url, load, log, num, p, save, today, universe, ymd

U = universe()
BY_CORP = {u['corp']: u for u in U}
T = today()
PR = load(p(RAW, 'prices.json'), {})
SH = load(p(RAW, 'shares.json'), {})
DISC = load(p(RAW, 'disc.json'), {})
NEWS = load(p(RAW, 'news.json'), {})
FIN = load(p(RAW, 'fin.json'), {})
IPO_RAW = load(p(RAW, 'ipo.json'), {})
IPO_OV = load(p(CFG, 'ipo_overrides.json'), {})
KDR = {'코오롱티슈진': 5}
BADJ = {x['co']: x for x in load(p(CFG, 'burn_adj.json'), {'items': []})['items']}  # 일회성 무형자산 취득 제외
OVM = load(p(CFG, 'overhang_manual.json'), {'rows': [], 'fix': {}})
CBB = load(p(RAW, 'cbbal.json'), {})
FNOTE = load(p(RAW, 'finnote.json'), {})  # 주석 기반 비유동 FVPL 중 채권·펀드류, 분기 후 기술료 수령 (scripts/finnote.py)
CEV = load(p(RAW, 'cashev.json'), {})  # 결산 이후 납입 결과·자기사채 매도/취득 (scripts/cashev.py)
LKU = load(p(RAW, 'lockup.json'), {})  # IPO 의무보유 물량 (scripts/lockup.py)  # 정기보고서 미상환 CB·BW 잔액 (scripts/cbbal.py)  # 보통주 1주 = KDR 5주

MINOR = re.compile(r'분기보고서|반기보고서|사업보고서|기업설명회|대량보유|소유상황|소유주식|대규모기업집단|공정거래|지급수단|지속가능|권리락|매매거래정지|본점|주식매수선택권|자기주식|기업지배구조|감사보고서|정정신고서제출요구|기타경영사항\(자율공시\)\(투자설명회')


def tick(u):
    return u['code'] + ('.KS' if u['mkt'] == '코스피' else '.KQ')


def downsample(d, c, keep_days=730):
    cut = (T - timedelta(days=keep_days)).isoformat()
    od, oc = [], []
    for i, (a, b) in enumerate(zip(d, c)):
        if a >= cut:
            od.append(a); oc.append(b); continue
        nxt = d[i + 1] if i + 1 < len(d) else None
        if nxt is None or date.fromisoformat(nxt).isocalendar()[1] != date.fromisoformat(a).isocalendar()[1]:
            od.append(a); oc.append(b)
    return od, oc


def start_date(asof, per):
    a = date.fromisoformat(asof)
    if per == 'YTD':
        return date(a.year - 1, 12, 31).isoformat()
    months = {'1개월': 1, '3개월': 3, '6개월': 6, '1년': 12, '3년': 36, '5년': 60}[per]
    y, m = a.year, a.month - months
    while m <= 0:
        m += 12; y -= 1
    return date(y, m, min(a.day, 28)).isoformat()


def ret(d, c, asof, per):
    s = start_date(asof, per)
    i = next((k for k, x in enumerate(d) if x >= s), None)
    if i is None or not c:
        return None
    if d[i] > s and i > 0:
        i -= 1
    if d[0] > s and per not in ('1개월', '3개월'):
        return None  # 기간 전체 데이터 없음
    return round((c[-1] / c[i] - 1) * 100, 2)


# ================================================================ 주가·요약·종목 파일
def build_prices():
    kq, ks = PR.get('^KQ11'), PR.get('^KS11')
    # 기준일 = 종목 다수의 마지막 거래일. 지수가 하루 늦게 들어와도 기준일이 밀리지 않게 한다.
    from collections import Counter
    lasts = [PR[tick(u)]['d'][-1] for u in U if PR.get(tick(u))]
    asof = Counter(lasts).most_common(1)[0][0] if lasts else kq['d'][-1]
    idx_asof = min(kq['d'][-1], ks['d'][-1])
    if idx_asof < asof:
        log('WARNING index lags stocks', 'index', idx_asof, 'stocks', asof)
    PERS = ['1개월', '3개월', '6개월', 'YTD', '1년', '3년', '5년']
    idx = {'코스닥': {per: ret(kq['d'], kq['c'], asof, per) for per in PERS},
           '코스피': {per: ret(ks['d'], ks['c'], asof, per) for per in PERS}}
    comps = []
    for u in U:
        s = PR.get(tick(u))
        if not s:
            continue
        last = s['c'][-1]
        sh = SH.get(u['code'])
        r = {per: ret(s['d'], s['c'], asof, per) for per in PERS}
        ex = None
        if r['YTD'] is not None and idx[u['mkt']]['YTD'] is not None and idx_asof >= asof and s['d'][-1] == asof:
            ex = round(r['YTD'] - idx[u['mkt']]['YTD'], 2)
        comps.append({'n': u['name'], 'c': u['code'], 'm': u['mkt'], 's': u['sec'], 'w': bool(u.get('watch')),
                      'last': last, 'mc': round(last * sh) if sh else None, 'r': r, 'ex': ex, 'first': s['d'][0]})
        d, c = downsample(s['d'], s['c'])
        disc = [x for x in DISC.get(u['corp'], []) if not (MINOR.search(x['t']) and x['d'] < (T - timedelta(days=365)).isoformat())]
        save(p(SITE, 'co', u['code'] + '.json'), {'d': d, 'c': c, 'disc': disc, 'news': NEWS.get(u['code'], [])})
    kd, kc = downsample(kq['d'], kq['c'])
    sd, sc = downsample(ks['d'], ks['c'])
    save(p(SITE, 'summary.json'), {'asof': asof, 'idx_asof': idx_asof, 'generated': datetime.now(KST).strftime('%Y-%m-%d %H:%M'),
                                   'idx': {'코스닥': {'d': kd, 'c': kc}, '코스피': {'d': sd, 'c': sc}},
                                   'idxr': idx, 'companies': comps})
    log('summary', len(comps), 'asof', asof)
    return asof


def build_feeds():
    cut = (T - timedelta(days=90)).isoformat()
    rec = []
    for u in U:
        for x in DISC.get(u['corp'], []):
            if x['d'] >= cut:
                rec.append({'c': u['code'], **x})
    rec.sort(key=lambda x: x['d'], reverse=True)
    save(p(SITE, 'disc_recent.json'), rec)
    nw = []
    cut30 = (T - timedelta(days=31)).isoformat()
    for u in U:
        for x in NEWS.get(u['code'], []):
            if x['d'] >= cut30:
                nw.append({'c': u['code'], **x})
    nw.sort(key=lambda x: x['d'], reverse=True)
    save(p(SITE, 'news.json'), nw)
    log('feeds disc', len(rec), 'news', len(nw))


# ================================================================ 재무·자금조달·CB
def rows_pick(rows, sj, ids=(), names=(), field='thstrm_amount'):
    for r in rows or []:
        if sj and r['sj_div'] not in sj:
            continue
        nm = re.sub(r'\s', '', r['account_nm'] or '')
        if r['account_id'] in ids or nm in names:
            v = num(r.get(field))
            if v is not None:
                return v
    return None


INTAN = re.compile(r'(?:무형자산|개발비|\(무형\)).*(?:취득|증가|지출)|취득중인무형자산')
INTAN_NO = re.compile(r'처분|상각|손상|감액|폐기|조정|경상|환입|환급|보조금|미지급|선급|차입원가|유ㆍ무형|유·무형')


def intangible_out(rows):
    """현금흐름표의 무형자산(개발비 포함) 취득 현금유출 합계(원). 회사마다 부호가 달라 절댓값으로 더한다. 자료 없으면 None."""
    if not rows:
        return None
    t = 0.0
    for r in rows:
        nm = re.sub(r'\s', '', r['account_nm'] or '')
        if r['sj_div'] == 'CF' and INTAN.search(nm) and not INTAN_NO.search(nm):
            t += abs(num(r['thstrm_amount']) or 0)
    return t


def intangible_ltm(cur, prev_same, fy, fy_prev, months):
    """최근 1년 무형자산 취득(억원), 확인 필요 사유. 연간 금액이 9개월 누적보다 작으면 LTM 대신 올해 누적을 쓴다."""
    c, p0, a, a0 = (intangible_out(x) for x in (cur, prev_same, fy, fy_prev))
    if c is None:
        return 0.0, None
    e = 1e8
    if months == 12:
        v = c
    elif a is None or p0 is None:
        v = c * 12 / months
    else:
        v = a - p0 + c
    surge = (months < 12 and p0 is not None and c >= 30 * e and c > 2 * p0) or (a0 is not None and v >= 30 * e and v > 2 * a0)
    why = '무형자산 취득 급증(일회성 여부 확인)' if surge else None
    if not surge and months < 12 and c == 0 and p0 == 0 and v >= 30 * e:
        why = '무형자산 취득이 작년 4분기에 몰림(일회성 여부 확인)'
    if months < 12 and a is not None and p0 is not None and a < p0 * 0.98:
        v = c if surge else c * 12 / months
        if v >= 10 * e:
            why = (why + ' · ' if why else '') + '연간 공시액이 전년 동기 누적보다 작음'
    return v / e, why


INC = re.compile(r'현금|금융상품|금융자산|투자자산|단기투자|예치|예금|신탁|수익증권|채무증권|당기손익|상각후원가')
EXC = re.compile(r'매출채권|파생|대여금|미수|선급|비금융|채권|법인세|보증금|관계기업|종속|공동기업|리스')


def liquidity(rows):
    sec = None; core = 0; ext = 0; items = []
    for r in rows or []:
        if r['sj_div'] != 'BS':
            continue
        aid = r['account_id']; nm = re.sub(r'\s', '', r['account_nm'] or ''); v = num(r['thstrm_amount'])
        if aid == 'ifrs-full_CurrentAssets' or nm == '유동자산':
            sec = 'C'; continue
        if aid == 'ifrs-full_NoncurrentAssets' or nm == '비유동자산':
            sec = 'N'; continue
        if aid in ('ifrs-full_Liabilities', 'ifrs-full_CurrentLiabilities') or nm == '부채총계':
            sec = 'L'
        if not v or v <= 0 or sec not in ('C', 'N'):
            continue
        if sec == 'C' and INC.search(nm) and not EXC.search(nm):
            core += v; items.append(['C', nm, round(v / 1e8, 1)])
        elif sec == 'N' and (nm in ('장기금융상품', '금융기관예치금', '장기예금') or aid == 'dart_LongTermDepositsNotClassifiedAsCashEquivalents'):
            core += v; items.append(['C', nm, round(v / 1e8, 1)])
        elif sec == 'N' and ('금융자산' in nm or '투자부동산' in nm or '금융상품' in nm or '투자자산' in nm) and not EXC.search(nm):
            ext += v; items.append(['E', nm, round(v / 1e8, 1)])
    return core, ext, items


OCF_IDS = ('ifrs-full_CashFlowsFromUsedInOperatingActivities',)
OCF_NM = ('영업활동현금흐름', '영업활동으로인한현금흐름', '영업활동으로인한순현금흐름')
EQ_IDS = ('ifrs-full_Equity',); EQ_NM = ('자본총계',)
PBT_IDS = ('ifrs-full_ProfitLossBeforeTax',)
PBT_NM = ('법인세비용차감전순이익(손실)', '법인세비용차감전순손실', '법인세비용차감전순이익', '법인세차감전순이익(손실)')
REV_IDS = ('ifrs-full_Revenue',); REV_NM = ('매출액', '수익(매출액)', '영업수익', '매출')
MONTHS = {'11013': 3, '11012': 6, '11014': 9, '11011': 12}
PEND = {'11013': '03-31', '11012': '06-30', '11014': '09-30', '11011': '12-31'}


def parse_fix(fx):
    """전환가·행사가 조정 공시 → [{key,before,after,amt,shares_after,floor,pct,pref}]"""
    t = fx['txt']; out = []
    kind = 'BW' if '행사가액' in fx['t'] else 'CB'
    pref = '전환주식' in fx['t']
    fl = None
    for pat in (r'최저\s*조정\s*가액[^0-9]{0,60}?([\d,]{3,})\s*원', r'조정\s*한도[^0-9]{0,15}?([\d,]{3,})', r'최저\s*전환가액[^0-9]{0,30}?([\d,]{3,})'):
        m = re.search(pat, t)
        if m:
            fl = num(m.group(1)); break
    pm = re.search(r'(?:최저|하한|한도|발행\s*당시\s*전환가[격액])[^%]{0,90}?(\d{2})\s*%', t)
    pct = int(pm.group(1)) if pm else None
    if pref:
        m = re.search(r'조정후\s*전환가액\s*\(원\)\s*(?:비상장|상장)?\s*([\d,]+)\s+([\d,]+)', t)
        s = re.search(r'조정후\s*전환가능\s*주식수\s*\(주\)\s*([\d,]+)\s+([\d,]+)\s+([\d,]+)', t)
        if m:
            b, a = num(m.group(1)), num(m.group(2))
            sh_b = num(s.group(2)) if s else None; sh_a = num(s.group(3)) if s else None
            out.append({'key': 'PREF:' + fx['d'][:7], 'kind': 'RCPS' if '상환' in t[:800] else 'CPS', 'no': fx['d'][:7].replace('-', '.') + ' 발행분',
                        'before': b, 'after': a, 'amt': (sh_b * b) if (sh_b and b) else None, 'sh_after': sh_a,
                        'floor': fl, 'pct': pct, 'date': fx['d'], 'r': fx['r']})
        return out
    i = t.find('조정에 관한 사항'); seg = t[i:i + 700] if i >= 0 else t[:900]
    for no, b, a in re.findall(r'(\d+)\s+(?:비상장|상장)\s+([\d,]+)\s+([\d,]+)', seg):
        j = t.find('주식수 변동'); seg2 = t[j:j + 900] if j >= 0 else ''
        m = re.search(rf'(?:^|\s){no}\s+([\d,]{{6,}})\s+(?:KRW|USD|원화|[A-Z]{{3}})?[^0-9]*?([\d,]+)\s+([\d,]+)', seg2)
        out.append({'key': f'{kind}{no}', 'kind': kind, 'no': f'{no}회', 'before': num(b), 'after': num(a),
                    'amt': num(m.group(1)) if m else None, 'sh_after': num(m.group(3)) if m else None,
                    'floor': fl if fl and fl <= num(b) else fl, 'pct': pct, 'date': fx['d'], 'r': fx['r']})
    return out


DEBT_NM = re.compile(r'차입금|차입부채|차입|사채|유동성장기부채')
DEBT_X = re.compile(r'전환|교환|신주인수|리스|파생|할인|우선주|비유동|현재가치|상환할증|이자')


def short_debt(rows):
    """유동부채 중 차입금·일반사채(1년 안에 갚거나 연장해야 하는 돈). CB·BW·EB·리스는 제외"""
    sec = None; xs = []
    for r in rows or []:
        if r['sj_div'] != 'BS':
            continue
        aid = r['account_id']; nm = re.sub(r'\s', '', r['account_nm'] or '')
        if aid == 'ifrs-full_CurrentLiabilities' or nm == '유동부채':
            sec = 'C'; continue
        if aid in ('ifrs-full_NoncurrentLiabilities', 'ifrs-full_Equity') or nm in ('비유동부채', '자본'):
            sec = None
        v = num(r['thstrm_amount']) or 0
        if sec == 'C' and v > 0:
            xs.append((nm, v, bool(DEBT_NM.search(nm)) and not DEBT_X.search(nm.replace('비유동차입금(사채포함)의유동성대체부분', '유동성차입금'))))
    tot = 0
    for i, (nm, v, ok) in enumerate(xs):
        if not ok:
            continue
        acc = 0; head = False
        for _, w, _ in xs[i + 1:i + 8]:  # 바로 아래 세부 항목들의 합과 같으면 소계 행이므로 건너뜀
            acc += w
            if abs(acc - v) <= max(v * 0.0001, 2):
                head = True
        if not head:
            tot += v
    return tot


def near(a, b):
    return bool(a and b and abs(a / b - 1) <= 0.02)


def cash_events(corp, f, pend):
    """결산일 이후 현금 증감. 납입이 공시로 확인된 돈만 in 에 넣고, 납입일이 남은 것은 plan, 납입일이 지났는데 결과 공시가 없는 것은 chk."""
    now = T.isoformat()
    ev = [o for o in (CEV.get(corp) or {}).values() if not o.get('wd')]
    wd = [o for o in (CEV.get(corp) or {}).values() if o.get('wd')]
    ev.sort(key=lambda o: (o['d'], o['r']))
    dec = {o['r']: o for o in ev if o['k'] == 'dec'}
    # 납입 결과: 정정공시와 '발행실적보고서'가 같은 건을 두 번 알리므로 금액·종류가 같고 날짜가 가까우면 하나로
    res = []
    for o in sorted([o for o in ev if o['k'] == 'res' and o.get('a') and o.get('pd')], key=lambda o: (bool(o.get('rep')), o['d'])):
        dup = next((x for x in res if x['sk'] == o['sk'] and near(x['a'], o['a']) and
                    (x['pd'] == o['pd'] and x['d'] != o['d'] or (o.get('rep') and abs((date.fromisoformat(x['pd']) - date.fromisoformat(o['pd'])).days) <= 15))), None)
        if dup:
            continue
        res.append(dict(o))
    out = {'in': [], 'out': [], 'plan': [], 'chk': [], 'bought': 0}
    for o in res:
        if pend < o['pd'] <= now and not o.get('nc'):
            out['in'].append({'k': o['sk'], 'a': o['a'], 'd': o['pd'], 'r': o['r'], 't': '납입 완료'})
    # 발행 결정 중 아직 결과 공시가 없는 것
    left = list(res)
    D_ = [(k, num(c.get('bd_fta')), ymd(c.get('bddd')), ymd(c.get('pymd')), c['rcept_no'], False)
          for key, k in (('cb', 'CB'), ('bw', 'BW'), ('eb', 'EB')) for c in f.get(key, []) or []]
    for c in f.get('ri', []) or []:
        a = sum(num(c.get(k)) or 0 for k in ('fdpp_fclt', 'fdpp_bsninh', 'fdpp_op', 'fdpp_dtrp', 'fdpp_ocsa', 'fdpp_etc'))
        x = dec.get(c['rcept_no']) or {}
        D_.append(('유증', a, ymd(c['rcept_no'][:8]), x.get('pd'), c['rcept_no'], bool(x.get('nc'))))
    for k, a, bd, pay, r, nc in D_:
        if not a or nc or not (pay or bd) or (pay or bd) <= pend:
            continue
        hit = next((o for o in left if o['sk'] == k and (k == '유증' or o['d'] >= (bd or '')) and (near(o['a'], a) or near(o.get('plan'), a) or (k != '유증' and o.get('bd') == bd))), None)
        if hit:
            left.remove(hit)
            continue
        grp = [o for o in left if o['sk'] == k and o['pd'] == pay]
        if len(grp) > 1 and near(sum(o['a'] for o in grp), a):  # 결정은 한 건, 결과는 주식 종류별로 나뉜 경우
            left = [o for o in left if o not in grp]
            continue
        out['plan' if (pay and pay > now) else 'chk'].append({'k': k, 'a': a, 'd': pay or bd, 'r': r, 't': '납입 예정' if (pay and pay > now) else '납입 결과 공시 없음'})
    # 자기사채 매도·취득: 정정은 (회차, 결정일)이 같은 마지막 공시, 결정 공시와 취득 공시는 회차·금액으로 하나로
    for typ in ('sell', 'buy'):
        last = {}
        for o in ev:
            if o['k'] == typ and o.get('a') and (o.get('pd') or o['d'] > pend) and not o.get('nc'):
                last[(o['sk'], o.get('no'), o.get('dd') or o.get('pd'), o['a'] if typ == 'sell' or not o.get('dd') else 0)] = o
        xs = list(last.values())
        done = [o for o in xs if not o.get('plan')]
        for o in xs:
            if o.get('plan') and any(x.get('no') == o.get('no') and near(x['a'], o['a']) for x in done):
                continue
            if any(w['k'] == typ and w.get('no') in (None, o.get('no')) and w['d'] >= o['d'] and (date.fromisoformat(w['d']) - date.fromisoformat(o['d'])).days <= 30 for w in wd):
                continue
            if o.get('pd') and o['pd'] <= pend:
                continue
            nm = f"자기 {o['sk']}{' ' + o['no'] + '회' if o.get('no') else ''} {'재매각' if typ == 'sell' else '취득'}"
            y = {'k': nm, 'a': o['a'], 'd': o.get('pd') or o['d'], 'r': o['r'], 't': '대금 수령' if typ == 'sell' else '지급'}
            if not o.get('pd') or o['pd'] > now:
                y['t'] = ('수령' if typ == 'sell' else '지급') + (' 예정' if o.get('pd') else '일 미정'); y['neg'] = typ == 'buy'; out['plan'].append(y)
            else:
                out['in' if typ == 'sell' else 'out'].append(y)
                if typ == 'buy' and o['sk'] == 'CB':
                    out['bought'] += o.get('face') or o['a']
    return out


OTH = re.compile(r'단기차입금증가결정|자기주식처분결정|유형자산(?:양도|처분)결정|타법인주식및출자증권(?:양도|처분)결정|영업양도결정|마일스톤|기술료|계약금수령')


def other_ev(corp, pend):
    """현금에 자동 반영하지 않는 결산 이후 공시(차입·자산매각·기술료 등). 링크만 보여준다."""
    out = []; seen = set()
    for x in sorted(DISC.get(corp, []), key=lambda x: x['d'], reverse=True):
        t = re.sub(r'\s', '', x['t'])
        m = OTH.search(t)
        if x['d'] <= pend or not m or '철회' in t or '자회사' in t:
            continue
        nm = m.group(0).replace('결정', '').replace('주식및출자증권', ' 지분 ').replace('및', '·')
        if t.startswith('[') and nm in seen:
            continue
        seen.add(nm); out.append({'t': nm, 'd': x['d'], 'u': dart_url(x['r'])})
    return out[:6]


def cf_out(xs):
    return [{'k': x['k'], 'a': round(x['a'] / 1e8, 1), 'd': x['d'], 't': x['t'], 'u': dart_url(x['r'])} | ({'neg': True} if x.get('neg') else {}) for x in sorted(xs, key=lambda x: x['d'])]


def coverage():
    """조달 공시 원문 건수와 수집 건수 대조. 부족하면 화면 하단에 경고."""
    cut = (T - timedelta(days=365 * 3)).isoformat(); out = []
    for u in U:
        f = FIN.get(u['corp'])
        if not isinstance(f, dict) or 'cur' not in f:
            continue
        for key, pat, nm in (('cb', r'전환사채권발행결정', 'CB'), ('bw', r'신주인수권부사채권발행결정', 'BW'), ('eb', r'교환사채권발행결정', 'EB'), ('ri', r'유(무)?상증자결정', '유증')):
            n = sum(1 for x in DISC.get(u['corp'], []) if x['d'] >= cut and re.search(r'^주요사항보고서\(' + pat, re.sub(r'\s', '', x['t'])) and '자회사' not in x['t'])
            if n > len(f.get(key) or []):
                out.append({'n': u['name'], 'k': nm, 'disc': n, 'got': len(f.get(key) or [])})
    return out


def build_fund(asof, summ):
    by_code = {c['c']: c for c in summ}
    ipo = load(p(SITE, 'ipo.json'), [])
    ipo_by = {x['code']: x for x in ipo}
    rows = []; ovh = []
    for u in U:
        f = FIN.get(u['corp'])
        if not f or 'cur' not in f:
            continue
        sc = by_code.get(u['code'], {})
        px = sc.get('last'); sh_out = SH.get(u['code'])
        y, rc = f['period']; cur = f['cur']
        cash, ext, litems = liquidity(cur)
        fn = FNOTE.get(u['code']) or {}
        fv = fn.get('fv') or {}
        if fv.get('ok') and fv.get('r') and fv.get('nc'):
            add = max(0.0, min(fv['nc'], fv['liq'] - fv.get('c', 0)))  # 유동 FVPL 은 이미 현금성에 있음
            if add >= 1e8:
                cash += add; ext = max(0.0, ext - add)
                litems.append(['C', '비유동 FVPL 중 채권·펀드(주석' + (', 공정가치 수준2 기준 추정' if fv.get('est') else '') + ')', round(add / 1e8, 1)])
        fvnote = '주석 확인' if fv.get('ok') else ('주석 미확인' if fv and not fv.get('skip') else None)
        o = rows_pick(cur, ('CF',), OCF_IDS, OCF_NM)
        fyp = f.get(f'fy{y - 1 if rc != "11011" else y}')
        ltm = None
        if rc == '11011':
            ltm = o
        else:
            a = rows_pick(fyp, ('CF',), OCF_IDS, OCF_NM); b = rows_pick(f.get('prev_same'), ('CF',), OCF_IDS, OCF_NM)
            if None not in (a, b, o):
                ltm = a - b + o
        ann = o * 12 / MONTHS[rc] if o is not None else None
        basis = 'LTM' if ltm is not None else ('연환산' if ann is not None else None)
        oo = ltm if ltm is not None else ann
        # 연 소진 = 영업활동 순유출 + 무형자산 취득(자산으로 처리한 개발비·기술료). 둘 다 현금흐름표 숫자
        fy_ = y - 1 if rc != '11011' else y
        intan, intwhy = intangible_ltm(cur, f.get('prev_same'), fyp, f.get(f'fy{fy_ - 1}'), MONTHS[rc])
        adj = BADJ.get(u['name']); adjn = None
        if adj and T.isoformat() <= adj['until']:
            intan = max(intan - adj['oneoff'], 0); adjn = adj['note']; intwhy = None
        if intwhy and '일회성' in intwhy and oo is not None and oo >= 0:
            intwhy += ' — 영업활동 흑자라 소진액에는 넣지 않음'; intan_b = 0  # 품목 인수 등으로 흑자 회사가 현금 부족으로 잡히는 것 방지
        else:
            intan_b = intan
        burnOp = -oo / 1e8 if (oo is not None and oo < 0) else 0
        burn = max(-oo / 1e8 + intan_b, 0) if oo is not None else 0
        intanA = (intangible_out(cur) or 0) / 1e8 * 12 / MONTHS[rc]
        burnA = max(-ann / 1e8 + (intanA if intan_b else 0), 0) if ann is not None else 0
        runop = None
        eq = rows_pick(cur, ('BS',), EQ_IDS, EQ_NM)
        cbc = (rows_pick(cur, ('BS',), ('dart_CurrentPortionOfConvertibleBonds',), ('유동성전환사채', '전환사채(유동)')) or 0) / 1e8
        cbn = (rows_pick(cur, ('BS',), ('dart_ConvertibleBonds',), ('전환사채', '비유동전환사채')) or 0) / 1e8

        def lb(rws, mult=1):
            pbt = rows_pick(rws, ('IS', 'CIS'), PBT_IDS, PBT_NM, 'thstrm_add_amount') if rws is cur else None
            if pbt is None:
                pbt = rows_pick(rws, ('IS', 'CIS'), PBT_IDS, PBT_NM)
            e = rows_pick(rws, ('BS',), EQ_IDS, EQ_NM)
            if pbt is None or not e or e <= 0:
                return None
            return round(-pbt * mult / e * 100) if pbt < 0 else 0
        fy1 = y - 1 if rc != '11011' else y
        lbs = [lb(f.get(f'fy{fy1 - 1}')), lb(f.get(f'fy{fy1}')), lb(cur, 12 / MONTHS[rc]) if rc != '11011' else None]
        rev = rows_pick(f.get(f'fy{fy1}'), ('IS', 'CIS'), REV_IDS, REV_NM)
        # 조달 이력
        raises = []
        for c in f.get('cb', []):
            raises.append({'d': ymd(c.get('bddd')), 'k': 'CB', 'a': num(c.get('bd_fta')), 'p': num(c.get('cv_prc')), 'h': c.get('bdis_mthn') or '', 'r': c['rcept_no']})
        for c in f.get('bw', []):
            raises.append({'d': ymd(c.get('bddd')), 'k': 'BW', 'a': num(c.get('bd_fta')), 'p': num(c.get('ex_prc')), 'h': c.get('bdis_mthn') or '', 'r': c['rcept_no']})
        for c in f.get('eb', []):
            raises.append({'d': ymd(c.get('bddd')), 'k': 'EB', 'a': num(c.get('bd_fta')), 'p': num(c.get('ex_prc')), 'h': c.get('bdis_mthn') or '', 'r': c['rcept_no']})
        for c in f.get('ri', []):
            a = sum(num(c.get(k)) or 0 for k in ('fdpp_fclt', 'fdpp_bsninh', 'fdpp_op', 'fdpp_dtrp', 'fdpp_ocsa', 'fdpp_etc'))
            raises.append({'d': ymd(c['rcept_no'][:8]), 'k': '유증', 'a': a or None, 'p': None, 'h': c.get('ic_mthn') or '', 'r': c['rcept_no']})
        if u['code'] in ipo_by:
            ip = ipo_by[u['code']]
            raises.append({'d': ip['listed'], 'k': 'IPO', 'a': None, 'p': ip['price'], 'h': '공모', 'r': ip.get('r', '')})
        raises = sorted([r for r in raises if r['d']], key=lambda r: r['d'], reverse=True)
        pend = f'{y}-{PEND[rc]}'
        cf = cash_events(u['corp'], f, pend)
        post = sum(x['a'] for x in cf['in']) / 1e8 - sum(x['a'] for x in cf['out']) / 1e8
        ms = [x for x in (fn.get('ms') or []) if x['d'] > pend]
        msa = sum(x['a'] for x in ms) / 1e8
        post += msa
        mh = f.get('mh', [])
        tot = [num(r.get('trmend_posesn_stock_qota_rt')) for r in mh if r.get('nm') == '계' and str(r.get('stock_knd', '')).startswith('보통')]
        maj = tot[0] if tot else (sum(num(r.get('trmend_posesn_stock_qota_rt')) or 0 for r in mh if str(r.get('stock_knd', '')).startswith('보통')) or None)
        # CB 시리즈
        ser = {}
        for c in f.get('cb', []):
            k = 'CB' + str(c.get('bd_tm', '')).strip()
            ser[k] = {'kind': 'CB', 'no': f"{str(c.get('bd_tm', '')).strip()}회", 'amt': num(c.get('bd_fta')), 'p0': num(c.get('cv_prc')), 'cp': num(c.get('cv_prc')),
                      'floor': num(c.get('act_mktprcfl_cvprc_lwtrsprc')), 'pct': None, 'start': ymd(c.get('cvrqpd_bgd')), 'mat': ymd(c.get('bd_mtd')),
                      'sh': num(c.get('cvisstk_cnt')), 'date': ymd(c.get('bddd')), 'r': c['rcept_no'], 'src': '발행'}
        for c in f.get('bw', []):
            k = 'BW' + str(c.get('bd_tm', '')).strip()
            ser[k] = {'kind': 'BW', 'no': f"{str(c.get('bd_tm', '')).strip()}회", 'amt': num(c.get('bd_fta')), 'p0': num(c.get('ex_prc')), 'cp': num(c.get('ex_prc')),
                      'floor': None, 'pct': None, 'start': ymd(c.get('expd_bgd')), 'mat': ymd(c.get('bd_mtd')), 'sh': None,
                      'date': ymd(c.get('bddd')), 'r': c['rcept_no'], 'src': '발행'}
        for fx in f.get('fix', []):
            for z in parse_fix(fx):
                s = ser.get(z['key']) or {'kind': z['kind'], 'no': z['no'], 'amt': None, 'p0': None, 'start': None, 'mat': None}
                s.update(cp=z['after'], date=z['date'], r=z['r'], src='조정 ' + z['date'][2:7].replace('-', '.'))
                if z.get('amt'):
                    s['amt'] = z['amt']
                if z.get('sh_after'):
                    s['sh'] = z['sh_after']
                if z.get('floor'):
                    s['floor'] = z['floor']
                if z.get('pct'):
                    s['pct'] = z['pct']
                ser[z['key']] = s
        bal = CBB.get(u['code']) or {}
        basof = bal.get('asof') or ''
        hasbal = set()
        for K, kk in (('CB', 'cb'), ('BW', 'bw')):
            tab = bal.get(kk) or {}
            if not tab or not basof or tab.get('_bad'):
                continue
            hasbal.add(K)
            for no, x in tab.items():
                key = K + no
                s = ser.get(key)
                if x['rem'] <= 0:
                    if s:
                        s['gone'] = True
                    continue
                if s is None:
                    ser[key] = {'kind': K, 'no': f'{no}회', 'amt': x['rem'], 'p0': None, 'cp': x['cp'], 'floor': None, 'pct': None, 'start': None,
                                'mat': x['mat'], 'sh': x['sh'], 'date': bal['d'], 'r': bal['r'], 'src': '잔액', 'bal': basof}
                    continue
                if (s.get('date') or '') <= basof and x.get('cp') and s.get('cp') and x['cp'] != s['cp']:
                    k = x['cp'] / s['cp']
                    if s.get('floor') and k >= 1.8 and abs(k - round(k)) < 0.05:
                        s['floor'] *= round(k)  # 보고서 전환가가 주식병합으로 배수만큼 오른 경우 하한도 같이
                    s['cp'] = x['cp']
                if (s.get('date') or '') <= basof or not s.get('src', '').startswith('조정'):
                    s['amt'] = x['rem']
                    s['sh'] = x['sh'] if (x.get('sh') and s.get('cp') == x['cp']) else (x['rem'] / s['cp'] if s.get('cp') else x.get('sh'))
                    s['bal'] = basof
                    if not s.get('cp'):
                        s['cp'] = x['cp']
            for key, s in ser.items():
                if s.get('kind') == K and key[len(K):] not in tab and (s.get('date') or '9999') <= basof:
                    s['gone'] = True
        S = []
        prs = PR.get(tick(u)) or {}
        for s in ser.values():
            if s.get('gone'):
                continue
            # 발행 당시 전환가가 지금 주가(병합 반영된 수정주가) 기준보다 한참 낮으면 이후 주식병합 → 배수 보정(추정)
            if s.get('cp') and s.get('date') and prs.get('d') and s.get('src') == '발행' and (not s.get('p0') or s['cp'] == s['p0']) and any(
                    x['d'] > s['date'] and re.search(r'주식병합결정|^주요사항보고서\(감자결정\)$', x['t']) and '철회' not in x['t'] for x in DISC.get(u['corp'], [])):
                i = bisect.bisect_right(prs['d'], s['date']) - 1
                pxd = prs['c'][i] if i >= 0 else None
                if pxd and pxd / s['cp'] > 1.8:
                    r = pxd / s['cp']
                    k = min((2, 3, 4, 5, 10, 20, 25, 50), key=lambda k: abs(math.log(r / k)))
                    if abs(math.log(r / k)) < 0.35:
                        s['cp'] *= k
                        if s.get('floor'):
                            s['floor'] *= k
                        if s.get('sh'):
                            s['sh'] /= k
                        s['adjk'] = k
            if not s.get('cp') or (s.get('mat') and s['mat'] <= T.isoformat()):
                continue
            if s.get('floor') and not s.get('pct') and s.get('p0'):
                s['pct'] = round(s['floor'] / s['p0'] * 100)
            S.append(s)
        ref = None
        if S:
            w = [(s.get('amt') or 0) for s in S]
            ref = sum(s['cp'] * (a or 1) for s, a in zip(S, w)) / sum((a or 1) for a in w)
        ratio = px / ref if (px and ref) else None
        refi = 0
        if cbc > 0:
            refi = 0 if (ratio is not None and ratio >= 1) else max(cbc - cf['bought'] / 1e8, 0)  # 결산 뒤 이미 되산 CB는 제외
        liq = max(cash / 1e8 + post, 0)
        debt = short_debt(cur)
        run = liq / (burn / 12) if burn > 0 else None
        runop = liq / (burnOp / 12) if burnOp > 0 else None
        runcb = max((liq - refi) / (burn / 12), 0) if burn > 0 else None
        op = max(burn - liq, 0)
        tags = []
        if run is not None and run < 12:
            tags.append('현금 부족')
        if refi > 0:
            tags.append('CB 차환 수요')
        elif cbc > 0:
            tags.append('CB 전환 예상')
        if len([x for x in lbs[:2] if x is not None and x > 50]) >= 2:
            tags.append('관리종목 요건 해당')  # 확정 실적(24·25년) 두 해 모두 법차손 50% 초과
        elif len([x for x in lbs if x is not None and x > 50]) >= 2:
            tags.append('관리종목 위험(26년 추정)')  # 26년 연환산 추정치를 넣어야 두 해가 됨
        last_raise = raises[0]['d'] if raises else None
        if burn > 0 and (not last_raise or last_raise < (T - timedelta(days=365)).isoformat()):
            tags.append('조달 공백')
        if burn > 0 and maj is not None and maj < 15:
            tags.append('최대주주 지분 낮음')
        if cash / 1e8 + post < 0:
            tags.append('결산 후 현금 확인')  # 결산 뒤 되산 CB 가 현금보다 많음 → 차입·자산매각 등 다른 자금원을 봐야 함
        if intwhy:
            tags.append('소진액 확인 필요')
        mc = sc.get('mc')
        rows.append({'n': u['name'], 'c': u['code'], 'i': u['sec'], 'mc': round(mc / 1e8) if mc else None, 'px': px,
                     'period': f'{y}.{PEND[rc][:2]}', 'cash': round(cash / 1e8), 'post': round(post), 'ms': round(msa), 'cfi': cf_out(cf['in']), 'cfo': cf_out(cf['out']), 'cfp': cf_out(cf['plan']), 'cfq': cf_out(cf['chk']), 'debt': round(debt / 1e8), 'oth': other_ev(u['corp'], pend), 'msl': [[x['d'], x['t'], round(x['a'] / 1e8), dart_url(x['r'])] for x in ms], 'fvn': fvnote, 'ext': round(ext / 1e8), 'li': litems,
                     'burnOp': round(burnOp), 'ocf': round(oo / 1e8) if oo is not None else None, 'intan': round(intan), 'intwhy': intwhy, 'adjn': adjn, 'runop': round(runop, 1) if runop is not None else None,
                     'burn': round(burn), 'burnA': round(burnA), 'basis': basis,
                     'run': round(run, 1) if run is not None else None, 'runcb': round(runcb, 1) if runcb is not None else None,
                     'cbc': round(cbc), 'cbn': round(cbn), 'refi': round(refi), 'ratio': round(ratio * 100) if ratio else None,
                     'op': round(op), 'short': round(op + refi), 'tags': tags, 'rev': round(rev / 1e8) if rev is not None else None,
                     'lb': lbs, 'last': last_raise, 'maj': maj,
                     'rs': [{'d': r['d'], 'k': r['k'], 'a': round(r['a'] / 1e8) if r['a'] else None, 'p': r['p'], 'h': r['h'], 'u': dart_url(r['r']) if r['r'] else ''} for r in raises[:12]]})
        # 오버행 행: 최근 3년 발행 또는 18개월 내 조정 공시가 있는 시리즈
        k5 = KDR.get(u['name'], 1)
        for s in S:
            if s['kind'] not in hasbal and (s.get('date') or '') < (T - timedelta(days=365)).isoformat():
                continue  # 보고서 잔액표가 없는 회사만: 1년 넘게 발행·조정 공시가 없으면 전환·상환 완료 가능성이 높아 제외
            if s['kind'] in ('CPS', 'RCPS') and any(m['co'] == u['name'] for m in OVM['rows']):
                continue  # 수동 확인한 우선주 행 사용
            fx = OVM['fix'].get(f"{u['name']}|{s['kind']}|{s['no']}", {})
            s.update(fx)
            if s.get('floor') and s['floor'] > s['cp'] * 1.001:
                s['floor'] = None; s['pct'] = None
            if s.get('pct') and not 60 <= s['pct'] <= 100:
                s['pct'] = None
            cp_eq = s['cp'] / k5
            shs = s.get('sh') or ((s['amt'] / s['cp']) if s.get('amt') else None)
            dil = round(shs * k5 / sh_out * 100, 2) if (shs and sh_out) else None
            atf = bool(s.get('floor') and s['cp'] <= s['floor'] * 1.001)
            ovh.append({'co': u['name'], 'code': u['code'], 'kind': s['kind'], 'no': s['no'], 'amt': round(s['amt'] / 1e8, 1) if s.get('amt') else None,
                        'cp': s['cp'], 'floor': s.get('floor'), 'fpct': s.get('pct'), 'atfloor': atf,
                        'gap': round((px / cp_eq - 1) * 100, 1) if px else None, 'dil': dil, 'start': s.get('start') if s.get('start') and s['start'] > T.isoformat() else '',
                        'date': s['date'], 'src': '조정' if s.get('src', '').startswith('조정') else ('잔액' if s.get('src') == '잔액' else '발행'), 'url': dart_url(s['r']),
                        'note': '; '.join(x for x in [('KDR 기준 환산(보통주 1주=KDR 5주)' if k5 > 1 else ''), (f"주식병합 반영 전환가 ×{s['adjk']}(추정)" if s.get('adjk') else ''), (f"잔액은 {basof[2:7].replace('-', '.')} 보고서 미상환 기준" if s.get('bal') else ('' if s.get('src', '').startswith('조정') else '발행액 기준(이후 전환·상환 미반영)')), ('; '.join(bal.get('note') or []) if s.get('bal') else '')] if x)})
        for m in OVM['rows']:
            if m['co'] != u['name']:
                continue
            shs = m['amt'] * 1e8 / m['cp']
            ovh.append({**m, 'src': m.get('src', '조정'), 'code': u['code'], 'atfloor': bool(m.get('floor') and m['cp'] <= m['floor'] * 1.001),
                        'gap': round((px / m['cp'] - 1) * 100, 1) if px else None, 'dil': round(shs / sh_out * 100, 2) if sh_out else None, 'pref': True})
    cov = coverage()
    if cov:
        log('경고: 공시보다 수집이 적음', len(cov), cov[:10])
    save(p(SITE, 'fund.json'), {'n': len(rows), 'rows': rows, 'cov': cov})
    save(p(SITE, 'cb.json'), ovh)
    log('fund', len(rows), 'overhang rows', len(ovh))


# ================================================================ IPO
def build_ipo(summ):
    by_code = {c['c']: c for c in summ}
    out = []
    cut = (T - timedelta(days=365 * 3)).isoformat()
    raw = dict(IPO_RAW)
    for nm, ov in IPO_OV.items():
        if ov.get('manual') and not (raw.get(ov['code']) or {}).get('price'):
            raw[ov['code']] = {'name': nm, 'price': ov['price'], 'uw': ov.get('uw', ''), 'filed': ov['listed']}
    for code, x in raw.items():
        u = next((u for u in U if u['code'] == code), None)
        s = PR.get(tick(u)) if u else None
        if not s or not x.get('price'):
            continue
        ov = IPO_OV.get(x['name'], {})
        after = ov.get('listed_after', x['filed'])
        i = next((k for k, d in enumerate(s['d']) if d >= after), None)
        if i is None:
            continue
        listed = ov.get('listed', s['d'][i])
        if listed < cut:
            continue
        y1d = (date.fromisoformat(listed) + timedelta(days=365)).isoformat()
        j = next((k for k, d in enumerate(s['d']) if d >= y1d), None)
        out.append({'name': x['name'], 'code': code, 'sec': u['sec'], 'price': ov.get('price', x['price']), 'uw': x.get('uw', ''), 'listed': listed,
                    'last': s['c'][-1], 'mcap': (by_code.get(code) or {}).get('mc'), 'y1': s['c'][j] if j is not None else None, 'r': x.get('r', '')})
        lk = LKU.get(code) or {}
        h, chk = lk.get('hold') or {}, lk.get('chk')
        hok = bool(h and chk and abs(sum(h.values()) - chk) / chk <= 0.02)  # 표 합계와 맞을 때만 기존주주 물량 사용
        if hok or lk.get('inst'):
            out[-1]['lk'] = {'h': {str(k): v for k, v in h.items()} if hok else None, 'i': {str(k): v for k, v in (lk.get('inst') or {}).items() if v},
                             'tot': lk.get('tot'), 'u': dart_url(lk['pros']) if lk.get('pros') else ''}
    out.sort(key=lambda x: x['listed'], reverse=True)
    save(p(SITE, 'ipo.json'), out)
    log('ipo', len(out))


# ================================================================ 딜
LIC = re.compile(r'기술이전|기술수출|라이선스|라이센스|License|기술도입|공동개발|기술실시')
LIC_X = re.compile(r'마일스톤|기술료|수령|해지|반환|종료|자회사의 주요경영사항|주식양수도|주주간계약|정정')


def build_deals():
    manual = load(p(CFG, 'deals_manual.json'), [])
    seen = {(d['co'], d['date'][:7]) for d in manual}
    auto = []
    cut = '2026-12-06'  # 수동 목록 이후 신규 공시만 자동 추가
    for u in U:
        for x in DISC.get(u['corp'], []):
            if x['d'] >= cut and LIC.search(x['t']) and not LIC_X.search(x['t']) and (u['name'], x['d'][:7]) not in seen:
                dr = '도입' if re.search(r'도입|인\s*계약|Licensein|라이선스 인', x['t']) else '수출'
                asset = re.sub(r'^.*?\(|\)\s*$', '', x['t'])
                auto.append({'date': x['d'], 'co': u['name'], 'dir': dr, 'partner': '공시 원문 확인', 'asset': asset[:80], 'eok': None,
                             'total': '공시 원문', 'up': '', 'url': dart_url(x['r']), 'src': '공시', 'lst': '상장'})
    allx = sorted(manual + auto, key=lambda d: d['date'])
    save(p(SITE, 'deals.json'), allx)
    log('deals', len(allx), 'auto', len(auto))


# ================================================================ 임상 3상 펀드 후보
def build_phase3():
    cfg = load(p(CFG, 'phase3.json'), {'items': [], 'excluded': []})
    clin = load(p(RAW, 'clin.json'), {})
    by_name = {u['name']: u for u in U}
    items = []
    for it in cfg['items']:
        u = by_name.get(it['co'])
        if not u:
            continue
        evs = [e for e in clin.get(u['code'], []) if re.search(it['kw'], e['subj'] + e['t'], re.I) and not e['t'].startswith('[기재정정]')]
        items.append({k: v for k, v in it.items() if k != 'kw'} | {'code': u['code'],
                     'ev': [{'d': e['d'], 's': (e['subj'] or e['t'])[:90], 'u': dart_url(e['r'])} for e in evs[:4]]})
    known = {i['co'] for i in cfg['items']} | {e['co'] for e in cfg['excluded']}
    cut = (T - timedelta(days=730)).isoformat()
    auto = []
    for u in U:
        if u['name'] in known:
            continue
        hits = [e for e in clin.get(u['code'], []) if e['d'] >= cut and not e['t'].startswith('[기재정정]') and (
            (e['phase'] in ('3', '2/3') and e['kind'] in ('ind', 'change', 'result')) or e['kind'] == 'cond' or
            (e['phase'] in ('2',) and e['kind'] == 'result' and e.get('outcome') == 'success'))]
        if hits:
            e = hits[0]
            auto.append({'co': u['name'], 'code': u['code'], 'why': f"P{e['phase'] or '?'} {e['kind']}", 'd': e['d'], 's': (e['subj'] or e['t'])[:90], 'u': dart_url(e['r'])})
    # 정기보고서 파이프라인 표에서 잡힌 후보(수시공시 없는 회사 보강)
    pipe = load(p(RAW, 'pipe.json'), {})
    STRONG = re.compile(r'2b?a?상\s*(시험\s*)?(완료|종료)|3상\s*(준비|진입|진행|계획|개시|중|IND|승인)|2/3상|2b/3상|조건부\s*(품목)?\s*허가|피보탈')
    seen = {a['co'] for a in auto}
    for u in U:
        if u['name'] in known or u['name'] in seen or re.search(r'의료기기|소프트웨어|진단', u['sec']):
            continue
        v = pipe.get(u['code']) or {}
        hs = [h for h in v.get('hits', []) if STRONG.search(h)]
        if hs:
            auto.append({'co': u['name'], 'code': u['code'], 'why': '정기보고서', 'd': v['d'], 's': re.sub(r'\s+', ' ', hs[0])[-140:], 'u': dart_url(v['r'])})
    for it in items:  # 정기보고서 근거 링크 추가
        v = pipe.get(it['code'])
        if v and not it['ev']:
            it['ev'] = [{'d': v['d'], 's': v['rep'] + ' 연구개발 현황', 'u': dart_url(v['r'])}]
    save(p(SITE, 'phase3.json'), {'items': items, 'auto': auto})
    log('phase3 ok', sum(i['status'] == 'ok' for i in items), 'review', sum(i['status'] != 'ok' for i in items), 'auto', len(auto))


# ================================================================ IPO 진행 현황(상장 전)
def build_ipo_pipe():
    raw = load(p(RAW, 'ipo_pipe.json'), {})
    cfg = load(p(CFG, 'ipo_pipeline.json'), {'items': []})
    T0 = T.isoformat()
    items = []
    seen = set()
    for x in raw.values():
        if x.get('withdrawn') and x['withdrawn'] < (T - timedelta(days=30)).isoformat():
            continue
        stage = '철회' if x.get('withdrawn') else ('상장 임박' if x.get('result') else ('청약 완료' if x.get('sub') and x['sub'][1] < T0 else '공모 진행'))
        it = {'name': x['name'], 'stage': stage, 'band': x.get('band'), 'price': x.get('price') if x.get('fixed') else None,
              'shares': x.get('shares'), 'demand': x.get('demand'), 'sub': x.get('sub'), 'pay': x.get('pay'), 'uw': x.get('uw', ''), 'doc': x.get('filed_doc'),
              'withdrawn': x.get('withdrawn'), 'url': dart_url(x['r']), 'src': 'DART'}
        c = next((m for m in cfg['items'] if m['name'] == x['name']), None)
        if c:
            it.update({k: c[k] for k in ('filed', 'approved', 'biz', 'tech') if c.get(k)})
        items.append(it)
        seen.add(x['name'])
    for c in cfg['items']:
        if c['name'] in seen or c.get('stage') in ('상장', '철회') and (c.get('updated') or '') < (T - timedelta(days=30)).isoformat():
            continue
        items.append({'name': c['name'], 'stage': c.get('stage', '청구'), 'filed': c.get('filed'), 'approved': c.get('approved'),
                      'uw': c.get('uw', ''), 'biz': c.get('biz', ''), 'tech': c.get('tech'), 'url': c.get('url', ''), 'src': c.get('src', '보도')})
    order = {'상장 임박': 0, '청약 완료': 1, '공모 진행': 2, '승인': 3, '청구': 4, '철회': 9}
    items.sort(key=lambda i: (order.get(i['stage'], 5), (i.get('sub') or [i.get('approved') or i.get('filed') or ''])[0]))
    save(p(SITE, 'ipo_pipe.json'), {'asof': T0, 'items': items})
    log('ipo_pipe', len(items))


# ================================================================ 오늘의 주요(KIPAI 선정, 없으면 규칙)
def build_highlights():
    h = load(p(CFG, 'highlights.json'), {})
    save(p(SITE, 'highlights.json'), h)


if __name__ == '__main__':
    asof = build_prices()
    summ = load(p(SITE, 'summary.json'))['companies']
    build_feeds()
    build_ipo(summ)
    build_fund(asof, summ)
    build_deals()
    build_phase3()
    build_ipo_pipe()
    build_highlights()
    for f in ('events.json', 'an.json'):
        shutil.copy(p(CFG, f), p(SITE, f))
    save(p(SITE, 'universe.json'), [{'n': u['name'], 'c': u['code'], 'm': u['mkt'], 's': u['sec'], 'w': bool(u.get('watch'))} for u in U])
    log('build done')
