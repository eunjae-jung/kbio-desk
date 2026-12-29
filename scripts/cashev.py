"""결산 이후 실제 현금 유입·유출 공시 → data/raw/cashev.json
사용법: python scripts/cashev.py [회사명 ...]   (collect.py fin 이 끝날 때 자동 실행. 새 공시만 읽는다)

- res  : 증권발행결과·발행실적(납입 완료). 실제 발행금액과 납입일
- sell : 자기 CB·BW·EB 매도(재매각). 매도금액과 대금 수령(예정)일
- buy  : 자기 CB·BW·EB 만기 전 취득. 취득금액과 지급(예정)일
- dec  : 유상증자 결정의 납입(예정)일 (OpenDART API 에는 납입일이 없다)
현금에는 납입이 확인된 돈만 더한다는 원칙으로 build.py 가 사용한다."""
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from common import RAW, _doc_once, load, log, num, p, save, today, universe, ymd

V = 2  # 해석 규칙을 바꾸면 올린다 → 전부 다시 읽음
DT = r'(\d{4}\s*(?:년|\.|-)\s*\d{1,2}\s*(?:월|\.|-)\s*\d{1,2})'
SELL = re.compile(r'자기\S*사채\S*매도결정')
BUY = re.compile(r'만기전(?:사채)?취득')
RES = re.compile(r'발행결과|증권발행실적보고서')
NONCASH = re.compile(r'출자전환|현물출자|대용납입|상계\s*납입|납입\S*\s*상계|영업양수')


def kind(s):
    s = re.sub(r'\s', '', s or '')
    for w, k in (('교환사채', 'EB'), ('신주인수권부사채', 'BW'), ('전환사채', 'CB')):
        if w in s:
            return k
    return '유증'


def read(rcp):
    import time
    for i in range(4):  # DART가 간헐적으로 빈 화면을 준다
        t = _doc_once(rcp, 6)
        if len(t) >= 400:
            return t
        time.sleep(1.5 * (i + 1))
    return t


def last(pat, t):
    m = re.findall(pat, t)  # 정정공시는 앞에 정정표, 뒤에 최종 본문이 오므로 마지막 값을 쓴다
    return m[-1] if m else None


def parse(x, t):
    ti = re.sub(r'\s', '', x['t'])
    o = {'d': x['d'], 'r': x['r'], 'v': V}
    if '철회' in ti:
        o['wd'] = True
    if ti.startswith('#RI'):
        pd = last(r'\d+\.\s*납입일\s*' + DT, t) or last(r'납입일[^0-9]{0,60}' + DT + r'\s*일?\s*' + DT, t)
        o.update(k='dec', pd=ymd(pd[-1] if isinstance(pd, tuple) else pd))  # 뒤쪽은 정정표(정정 전 → 정정 후)
        if re.search(r'현물출자\s*방식으로|출자전환\s*방식', t):
            o['nc'] = True
    elif '실적보고서' in ti:
        seg = t[t.find('발행 개요'):][:400]
        m = re.search(r'(기업공개|유상증자|기타)\s*([\d,]{7,})', seg)
        o.update(k='res', sk='IPO' if '기업공개' in seg else '유증', a=num(m.group(2)) if m else None, pd=x['d'], rep=True)
    elif RES.search(ti):
        s = re.search(r'1\.\s*증권의 종류(.*?)3\.\s*발행내역', t)
        o.update(k='res', sk=kind(s.group(1) if s else t[:1500]), a=num(last(r'실제발행금액\s*\(원\)\s*([\d,]+)', t)),
                 plan=num(last(r'발행예정금액\s*\(원\)\s*([\d,]+)', t)), pd=ymd(last(r'납입일\s*' + DT, t)),
                 bd=ymd(last(r'최초 이사회결의일\s*' + DT, t)))
        if NONCASH.search(ti + t[t.find('실제발행금액'):].split('관련공시')[0]):
            o['nc'] = True
    elif SELL.search(ti):
        o.update(k='sell', sk=kind(ti), a=num(last(r'매도금액\s*금액\s*\(원\)\s*([\d,]+)', t)), pd=ymd(last(r'수령\s*\(예정\)\s*일\s*' + DT, t)),
                 no=last(r'회차\s*(\d+)', t), dd=ymd(last(r'매도 결정일\s*' + DT, t)))
    else:
        o.update(k='buy', sk=kind(ti))
        if '결정' in ti:
            o.update(a=num(last(r'취득금액\s*금액\s*\(원\)\s*([\d,]+)', t)), pd=ymd(last(r'지급\s*\(예정\)\s*일\s*' + DT, t)),
                     face=num(last(r'취득 대상 사채의 권면\s*\(전자등록\)\s*금액\s*\(원\)\s*([\d,]+)', t)),
                     no=last(r'회차\s*(\d+)', t), dd=ymd(last(r'취득 결정일\s*' + DT, t)), plan=True)
        else:
            o.update(a=num(last(r'사채 취득금액\s*\(통화단위\)\s*([\d,]+)', t)), pd=ymd(last(r'취득일자\s*' + DT, t)),
                     face=num(last(r'취득한 사채의 권면\s*\(전자등록\)\s*총액\s*\(통화단위\)\s*([\d,]+)', t)),
                     no=last(r'(\d+)\s*회차', t))
            cur = last(r'사채 취득금액\s*\(통화단위\)\s*[\d,.]+\s*([A-Z]{3})', t)
            if cur and cur != 'KRW':
                o['a'] = None; o['face'] = None
        if re.search(r'취득자금의 원천[^0-9]{0,40}상계', t):
            o['nc'] = True
    return o


def main(only=()):
    disc = load(p(RAW, 'disc.json'), {}); fin = load(p(RAW, 'fin.json'), {})
    store = load(p(RAW, 'cashev.json'), {})
    cut = (today() - timedelta(days=400)).isoformat()
    todo = []; keep = {}
    for u in universe():
        c = u['corp']
        if only and u['name'] not in only:
            keep[c] = store.get(c, {}); continue
        xs = {x['r']: x for x in disc.get(c, []) if x['d'] >= cut and any(q.search(re.sub(r'\s', '', x['t'])) for q in (SELL, BUY, RES))}
        f = fin.get(c)
        for r in (f.get('ri') or []) if isinstance(f, dict) else []:
            d = ymd(r['rcept_no'][:8])
            if d >= cut:
                xs[r['rcept_no']] = {'d': d, 'r': r['rcept_no'], 't': '#RI'}
        old = store.get(c, {})
        keep[c] = {k: old[k] for k in xs if k in old and old[k].get('v') == V}
        todo += [(c, x) for k, x in xs.items() if k not in keep[c]]
    log('cashev new', len(todo))

    def one(a):
        try:
            t = read(a[1]['r'])
            return a[0], a[1]['r'], parse(a[1], t) if len(t) >= 400 else None
        except Exception as e:
            log('cashev 실패', a[1]['r'], type(e).__name__)
            return a[0], a[1]['r'], None
    bad = 0
    with ThreadPoolExecutor(4) as ex:
        for i, (c, r, o) in enumerate(ex.map(one, todo), 1):
            if o:
                keep[c][r] = o
            else:
                bad += 1  # 저장하지 않으므로 다음 실행에서 다시 읽는다
            if i % 100 == 0:
                log('cashev', i, '/', len(todo))
    save(p(RAW, 'cashev.json'), {c: v for c, v in keep.items() if v})
    log('cashev done', sum(len(v) for v in keep.values()), '읽기 실패', bad)


if __name__ == '__main__':
    main(tuple(sys.argv[1:]))
