"""정기보고서(분기·반기·사업) '연구개발 진행 현황' → data/raw/pipe.json. 사용법: python scripts/pipeline.py
3상 펀드 후보 보강용: 수시공시를 안 하는 회사의 파이프라인 단계를 읽는다. 보고서가 바뀐 회사만 다시 받는다."""
import re
from concurrent.futures import ThreadPoolExecutor

from common import RAW, _clean, _dec, _raw, load, log, p, save, universe

REP = re.compile(r'^(분기보고서|반기보고서|사업보고서)')
NODE = re.compile(r"node\d\['text'\] = \"([^\"]+)\";\s*node\d\['id'\] = \"\d+\";\s*node\d\['rcpNo'\] = \"(\d+)\";\s*node\d\['dcmNo'\] = \"(\d+)\";"
                  r"\s*node\d\['eleId'\] = \"(\d+)\";\s*node\d\['offset'\] = \"(\d+)\";\s*node\d\['length'\] = \"(\d+)\";\s*node\d\['dtd'\] = \"([^\"]+)\"")
HIT = re.compile(r'(임상\s*)?(2b?상|2a상|Ⅱ상|II상|Phase\s*2|P2)\s*(시험\s*)?(완료|종료|결과)|3상\s*(준비|진입|진행|계획|승인|IND|개시|중)|(임상\s*)?3상|Phase\s*3|2/3상|2b/3상|피보탈|확증\s*임상|조건부\s*(품목)?\s*허가', re.I)


def fetch(rcp):
    m = _dec(_raw(f'https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcp}'))
    nodes = NODE.findall(m)
    sec = [n for n in nodes if '연구개발' in n[0]]
    if not sec:
        return ''
    t = _clean(_dec(_raw('https://dart.fss.or.kr/report/viewer.do?rcpNo=%s&dcmNo=%s&eleId=%s&offset=%s&length=%s&dtd=%s' % sec[0][1:])))
    i = -1
    for key in ('연구개발 진행 현황', '연구개발 진행현황', '연구개발 실적', '연구개발실적', '파이프라인', '진행 현황'):
        i = t.find(key)
        if i >= 0:
            break
    return t[max(i, 0):max(i, 0) + 12000]


def hits(text):
    out = []
    for m in HIT.finditer(text):
        a, b = max(0, m.start() - 160), min(len(text), m.end() + 60)
        s = text[a:b]
        if out and a < out[-1][1]:
            out[-1] = (out[-1][0], b, text[out[-1][0]:b])
        else:
            out.append((a, b, s))
    return [s for _, _, s in out][:15]


def main():
    disc = load(p(RAW, 'disc.json'), {})
    store = load(p(RAW, 'pipe.json'), {})
    todo = []
    for u in universe():
        reps = [x for x in disc.get(u['corp'], []) if REP.search(x['t'])]
        if not reps:
            continue
        r = reps[0]
        if store.get(u['code'], {}).get('r') != r['r']:
            todo.append((u, r))
    log('pipeline new', len(todo))

    def one(a):
        u, r = a
        try:
            t = fetch(r['r'])
        except Exception as e:
            log('pipeline 실패', u['name'], e)
            t = ''
        return u, r, t
    with ThreadPoolExecutor(6) as ex:
        for k, (u, r, t) in enumerate(ex.map(one, todo), 1):
            store[u['code']] = {'r': r['r'], 'd': r['d'], 'rep': r['t'][:20], 'text': t, 'hits': hits(t)}
            if k % 50 == 0:
                log('pipeline', k, '/', len(todo))
    save(p(RAW, 'pipe.json'), store)
    log('pipeline done', len(store), 'with hits', sum(1 for v in store.values() if v['hits']))


if __name__ == '__main__':
    main()
