"""IPO 의무보유(보호예수) 물량 → data/raw/lockup.json. 사용법: python scripts/lockup.py [회사명 ...]
- 기존 주주: 증권신고서(발행조건확정)·투자설명서의 '상장 후 유통가능 및 매각제한 물량' 표 → 기간별 매각제한 주식수
- 기관 확약: 증권발행실적보고서의 '기관투자자 의무보유확약기간별 배정현황' → 15일·1·3·6개월 확약 주식수
한 번 읽은 회사는 다시 받지 않는다(상장 후 내용이 바뀌지 않음)."""
import re
import sys
from concurrent.futures import ThreadPoolExecutor

from common import RAW, SITE, _clean, _dec, _raw, load, log, p, save, universe
from pipeline import NODE

PROS = re.compile(r'^(\[발행조건확정\])?증권신고서\(지분증권\)$|^(\[기재정정\])?투자설명서$')
HOLD = re.compile(r'([\d,]+)\s+[\d.]+\s*%\s+(?:[\d,]+\s+[\d.]+\s*%\s+|-\s+-\s+)?(?:상장일로부터|예탁일로부터|상장\s*후)?\s*(\d+)\s*(개월|년|일)(?![\d가-힣])')
INST = re.compile(r'(\d+)\s*(개월|일)\s*확약\s+(.*?)(?=\d+\s*(?:개월|일)\s*확약|미확약)', re.S)
num = lambda s: int(s.replace(',', ''))


def doc(rcp):
    m = _dec(_raw(f'https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcp}'))
    return ' '.join(_clean(_dec(_raw('https://dart.fss.or.kr/report/viewer.do?rcpNo=%s&dcmNo=%s&eleId=%s&offset=%s&length=%s&dtd=%s' % n[1:])))
                    for n in NODE.findall(m))


NUM = re.compile(r'^[\d,]+$')
PCT = re.compile(r'^[\d.]+%$')
PER = re.compile(r'^(\d+)(개월|년|일)$')
NOTE = re.compile(r'^\(?주\d+\)?\)?$')


def parse_rows(seg):
    """표를 토큰으로 훑는다. 기간 토큰 앞의 (주식수, 지분율) 쌍 중 '매각제한' 칸을 고른다. 소계 행은 건너뛴다."""
    seg = re.sub(r'(\d)\s*%', r'\1%', seg)
    seg = re.sub(r'(\d)\s+(개월|년)', r'\1\2', seg)
    tk = seg.split()
    out, skip, last = {}, False, None

    def back(j):
        pairs = []
        while j >= 1 and len(pairs) < 4:
            a, b = tk[j - 1], tk[j]
            if NUM.match(a) and PCT.match(b):
                pairs.append(num(a))
            elif a == '-' and b == '-':
                pairs.append(None)
            else:
                break
            j -= 2
        return pairs
    for i, w in enumerate(tk):
        pm = PER.match(w)
        if not pm:
            if re.search(r'[가-힣A-Za-z]', w) and w not in ('상장일로부터', '예탁일로부터', '상장', '후') and not NOTE.match(w):
                skip = '소계' in w or w in ('합계', '총계') or (w == '소' and i + 1 < len(tk) and tk[i + 1] == '계')
            continue
        if skip:
            continue
        j = i - 1
        while j >= 0 and tk[j] in ('상장일로부터', '예탁일로부터', '상장', '후'):
            j -= 1
        pairs = back(j)
        if not pairs:
            continue
        sh = pairs[1] if len(pairs) >= 2 else pairs[0]
        n, unit = int(pm.group(1)), pm.group(2)
        mo = n * 12 if unit == '년' else (round(n / 30, 1) if unit == '일' else n)
        last = mo
        if not sh:
            continue
        out[mo] = out.get(mo, 0) + sh
    return out


def holders(t):
    cands = [m.start() for m in re.finditer(r'매각\s*제한', t) if '지분율' in t[m.start():m.start() + 500] and '유통' in t[m.start() - 300:m.start() + 300]]
    best, chk = {}, None
    for c in cands:
        seg = t[c:c + 40000]
        e = re.search(r'(?<!소 )(?<!소)합\s*계|총\s*계', seg)
        tail = seg[e.start():e.start() + 200] if e else ''
        seg = seg[:e.start()] if e else seg
        out = parse_rows(seg)
        if out:
            best = out  # 마지막(최종 정정) 표를 쓴다
            m = re.match(r'(?:합\s*계|총\s*계)\s+(?:-\s+|보통주\s+)*[\d,]+\s+[\d.]+\s*%\s+[\d,]+\s+[\d.]+\s*%\s+([\d,]+)', tail)
            chk = num(m.group(1)) if m else None
    tot = re.search(r'상장\s*예정\s*주식\s*수[^0-9]{0,30}([\d,]{6,})\s*주', t)
    return best, (num(tot.group(1)) if tot else None), chk


def inst(t):
    i = t.find('의무보유확약기간별')
    if i < 0:
        return {}
    seg = t[i:i + 3000]
    out = {}
    for n, unit, body in INST.findall(seg):
        toks = re.findall(r'[\d,]+(?:\.\d+)?|-', body)
        if len(toks) >= 2 and toks[-2] != '-':
            days = int(n) * 30 if unit == '개월' else int(n)
            out[days] = num(toks[-2])
    return out


def main():
    only = sys.argv[1:]
    disc = load(p(RAW, 'disc.json'), {})
    store = load(p(RAW, 'lockup.json'), {})
    U = {u['code']: u for u in universe()}
    todo = []
    for i in load(p(SITE, 'ipo.json'), []):
        if only and i['name'] not in only:
            continue
        if not only and i['code'] in store:
            continue
        u = U.get(i['code'])
        if not u:
            continue
        ds = [x for x in disc.get(u['corp'], []) if PROS.search(x['t']) and x['d'] <= i['listed']]
        todo.append((i, ds[0]['r'] if ds else None))
    log('lockup new', len(todo))

    def one(a):
        i, pr = a
        rec = {'name': i['name'], 'pros': pr, 'perf': i.get('r')}
        for _ in range(3):
            try:
                if pr:
                    rec['hold'], rec['tot'], rec['chk'] = holders(doc(pr))
                if i.get('r'):
                    rec['inst'] = inst(doc(i['r']))
                return i, rec
            except Exception as e:
                err = e
        log('lockup 실패', i['name'], err)
        return i, None
    with ThreadPoolExecutor(4) as ex:
        for i, rec in ex.map(one, todo):
            if rec is None:
                continue
            store[i['code']] = rec
            log('lockup', i['name'], rec.get('hold'), sum((rec.get('hold') or {}).values()), '표 합계', rec.get('chk'), rec.get('inst'))
    save(p(RAW, 'lockup.json'), store)
    log('lockup done', len(store))


if __name__ == '__main__':
    main()
