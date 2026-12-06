"""정기보고서 '증권의 발행을 통한 자금조달' → 미상환 전환사채·신주인수권부사채 잔액 → data/raw/cbbal.json
사용법: python scripts/cbbal.py   (보고서가 바뀐 회사만 다시 받는다)
오버행 잔액을 '발행액'이 아니라 최근 보고서 기준 미상환 권면총액으로 맞추는 데 쓴다."""
import re
import sys
from concurrent.futures import ThreadPoolExecutor

from common import RAW, _clean, _dec, _raw, load, log, p, save, universe
from pipeline import NODE, REP

D = r'(\d{4})(?:년\s*|\.\s*)(\d{1,2})(?:월\s*|\.\s*)(\d{1,2})일?'
ROW = re.compile(r'(?<![\d,.])(?:제\s*)?(\d{1,3})\s*(?:회차|회|차)?\s+' + D + r'\s+' + D + r'\s+([\d,]{3,})\s+(.{0,100}?)\s(\d{1,3}(?:\.\d+)?)\s+([\d,]+)\s+([\d,]+|-)\s+([\d,]+|-)(?=\s|$)')
num = lambda s: None if s in ('-', '', None) else float(s.replace(',', ''))


def ymd(y, m, d):
    return f'{y}-{int(m):02d}-{int(d):02d}'


def table(t, keys):
    for k in keys:
        mm = re.search(k, t)
        i = mm.start() if mm else -1
        if i >= 0:
            j = t.find('합 계', i)
            j2 = t.find('합계', i)
            ends = [x for x in (j, j2) if x > 0]
            return t[i:(min(ends) if ends else i + 4000) + 4]
    return None


def parse(seg):
    out = {}
    if not seg:
        return out
    u = re.search(r'단위\s*:\s*(백만원|천원|원)', seg)
    k = {'백만원': 1e6, '천원': 1e3}.get(u.group(1) if u else '원', 1)
    for m in ROW.finditer(seg):
        no = m.group(1)
        rem = (num(m.group(12)) or 0) * k
        cp, sh = num(m.group(11)), num(m.group(13))
        if rem and (not cp or cp < 200 or (sh and abs(rem / cp / sh - 1) > 0.08)):
            out['_bad'] = True  # 열이 어긋난 표: 잔액·전환가·주식수가 서로 안 맞으면 표 전체를 쓰지 않음
            continue
        out[no] = {'iss': ymd(*m.group(2, 3, 4)), 'mat': ymd(*m.group(5, 6, 7)), 'face': num(m.group(8)) * k,
                   'cp': num(m.group(11)), 'rem': rem or 0, 'sh': num(m.group(13))}
    return out


def fetch(rcp):
    m = _dec(_raw(f'https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcp}'))
    sec = [n for n in NODE.findall(m) if '증권의 발행을 통한' in n[0] or '자금조달' in n[0] and '증권' in n[0]]
    if not sec:
        return None
    t = _clean(_dec(_raw('https://dart.fss.or.kr/report/viewer.do?rcpNo=%s&dcmNo=%s&eleId=%s&offset=%s&length=%s&dtd=%s' % sec[0][1:])))
    am = re.search(r'미상환\s*(?:전환사채|신주인수권부\s*사채)[^()]{0,20}발행\s*현황\s*\(?\s*기준일\s*:\s*' + D, t)
    cbt = table(t, [r'미상환\s*전환사채[^()]{0,20}발행\s*현황'])
    bwt = table(t, [r'미상환\s*신주인수권부\s*사채[^()]{0,20}발행\s*현황'])
    i = t.find('미상환 전환사채')
    note = re.findall(r'\*[^*]{0,240}?자기사채[^*]{0,200}', t[i:i + 6000]) if i >= 0 else []
    return {'asof': ymd(*am.groups()) if am else None, 'cb': parse(cbt), 'bw': parse(bwt), 'has_cb': cbt is not None,
            'has_bw': bwt is not None, 'note': [re.sub(r'\s+', ' ', x).split(' [')[0].strip()[:240] for x in note]}


def main():
    disc = load(p(RAW, 'disc.json'), {})
    store = load(p(RAW, 'cbbal.json'), {})
    only = sys.argv[1:]
    todo = []
    for u in universe():
        if only and u['name'] not in only:
            continue
        reps = [x for x in disc.get(u['corp'], []) if REP.search(x['t'])]
        if reps and (only or store.get(u['code'], {}).get('r') != reps[0]['r']):
            todo.append((u, reps[0]))
    log('cbbal new', len(todo))

    def one(a):
        u, r = a
        for _ in range(3):
            try:
                return u, r, fetch(r['r'])
            except Exception as e:
                err = e
        log('cbbal 실패', u['name'], err)
        return u, r, None
    with ThreadPoolExecutor(6) as ex:
        for k, (u, r, v) in enumerate(ex.map(one, todo), 1):
            if v is None:
                continue
            store[u['code']] = {'r': r['r'], 'd': r['d'], 'rep': r['t'][:20], **v}
            if only:
                log(u['name'], v)
            if k % 50 == 0:
                log('cbbal', k, '/', len(todo))
    save(p(RAW, 'cbbal.json'), store)
    log('cbbal done', len(store), 'cb tables', sum(1 for v in store.values() if v.get('cb')))


if __name__ == '__main__':
    main()
