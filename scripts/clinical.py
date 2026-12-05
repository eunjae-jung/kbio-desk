"""임상·허가 공시 본문 → 파이프라인 이벤트(data/raw/clin.json). 사용법: python scripts/clinical.py
3상 펀드 필터용. 후보 자동 추출만 하고, 단계·권리 확정은 config/phase3.json(수동 검토)에서."""
import re
from concurrent.futures import ThreadPoolExecutor

from common import RAW, doctext, load, log, p, save, save_doc_cache, universe

CL = re.compile(r'FDA|EMA|CRL|보완요구|임상|톱라인|탑라인|품목허가|조건부\s*(?:품목|제조판매)?\s*허가|허가신청|허가 신청|NDA|BLA|IND|시판허가|판매허가|판매승인|MAA')


def field(t, label, n=160):
    m = re.search(r'\d+\)\s*' + label + r'\s*(.{0,%d}?)(?=\s\d+\)\s|\s\d+\.\s|$)' % n, t)
    return m.group(1).strip() if m else ''


def phase_of(s):
    s = s.replace(' ', '')
    for pat, ph in ((r'2/3상|2b/3상|IIb/III|II/III', '2/3'), (r'3상|제3상|III상|PhaseIII|Phase3', '3'), (r'1/2상|1b/2|1,2상|I/II', '1/2'),
                    (r'2b상|2a상|2상|II상|Phase2|PhaseII', '2'), (r'1상|1b상|1a상|I상|Phase1', '1')):
        if re.search(pat, s, re.I):
            return ph
    return ''


def kind_of(title, body):
    s = title + ' ' + body[:600]
    if re.search(r'자진취하|중단|조기종료|철회', s):
        return 'stop'
    if re.search(r'CRL|보완요구|재승인|재신청', s):
        return 'approval'
    if re.search(r'톱라인|탑라인|결과|top-?line', s, re.I) and not re.search(r'계획', title):
        return 'result'
    if re.search(r'조건부\s*(?:품목|제조판매)?\s*(?:품목)?\s*허가', s):
        return 'cond'
    if re.search(r'품목허가|시판허가|판매허가|판매승인|NDA|BLA|MAA|허가\s*신청|허가\s*승인', title):
        return 'approval'
    if re.search(r'변경', title):
        return 'change'
    return 'ind'


def one(x):
    body = doctext(x['r'], 1)
    i = body.find('1. 제목')
    b = body[i:i + 6000] if i >= 0 else body[:6000]
    subj = re.search(r'1\.\s*제목\s*(.{0,200}?)\s2\.\s', b)
    ev = {'d': x['d'], 'r': x['r'], 't': x['t'], 'subj': subj.group(1).strip() if subj else '',
          'ph': field(b, r'임상시험\s*단계', 40), 'reg': field(b, r'임상시험\s*승인기관', 60), 'cty': field(b, r'임상시험\s*실시국가', 80),
          'dz': field(b, r'대상\s*질환', 120), 'spon': field(b, r'(?:임상시험\s*)?의뢰자', 60)}
    ev['phase'] = phase_of(ev['ph'] or ev['subj'] or x['t'])
    ev['kind'] = kind_of(x['t'], b)
    if ev['kind'] == 'result':
        ev['outcome'] = 'fail' if re.search(r'미충족|미달성|실패|유의성\s*(을|를)?\s*확보하지|통계적\s*유의성\s*미', b[:4000]) else ('success' if re.search(r'충족|달성|유의성\s*(을|를)?\s*확보|통계적으로\s*유의', b[:4000]) else '')
    return ev


def main():
    disc = load(p(RAW, 'disc.json'), {})
    old = load(p(RAW, 'clin.json'), {})
    seen = {e['r'] for es in old.values() for e in es}
    todo = []
    for u in universe():
        for x in disc.get(u['corp'], []):
            if re.search(r'투자판단|기타경영사항|기타주요경영사항', x['t']) and CL.search(x['t']) and '소송' not in x['t'] and x['r'] not in seen:
                todo.append((u['code'], x))
    log('clinical new', len(todo))
    with ThreadPoolExecutor(6) as ex:
        for k, ((code, _), ev) in enumerate(zip(todo, ex.map(lambda a: one(a[1]), todo)), 1):
            old.setdefault(code, []).append(ev)
            if k % 100 == 0:
                log('clinical', k, '/', len(todo))
    for k in old:
        old[k].sort(key=lambda e: e['d'], reverse=True)
    save(p(RAW, 'clin.json'), old)
    save_doc_cache()
    log('clinical done', sum(map(len, old.values())))


if __name__ == '__main__':
    main()
