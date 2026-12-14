"""정기보고서 재무제표 주석 → 당기손익-공정가치측정 금융자산(FVPL) 중 채권·펀드류(현금화 가능) 금액,
분기말 이후 기술료·마일스톤 수령 공시 → data/raw/finnote.json
사용법: python scripts/finnote.py [회사명 ...]   (보고서·공시가 바뀐 회사만 다시 받는다)

런웨이 현금에 '비유동 FVPL 중 채무상품'을 넣기 위한 것. 재무제표 API에는 주석이 없어서 원문 주석 표를 읽는다.
읽지 못하거나 합계가 재무상태표와 맞지 않으면 ok=False → build.py 는 지금처럼 참고 자산으로 둔다."""
import io
import re
import sys
import time
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor

from common import DART_KEY, RAW, _clean, _dec, _raw, doctext, load, log, p, save, save_doc_cache, universe
from pipeline import NODE

MIN_NC = 20e8  # 비유동 FVPL 이 이 이상인 회사만 주석을 읽는다
FV = re.compile(r'공정가치|당기손익')
LIQ = re.compile(r'채무상품|채무증권|수익증권|집합투자|펀드|MMF|국공채|국채|회사채|금융채|채권|전자단기|기업어음|CP|ELS|DLS|ELB|DLB|파생결합|신탁|RP|환매조건|발행어음|예금|금융상품|단기매매|저축성', re.I)
EQ = re.compile(r'지분|주식|출자|조합|우선주|전환사채|신주인수권|교환사채|보험|파생상품|비상장|상장|복합|기타포괄|전환어음|매출채권|미수|현금및')
PERIOD_MM = {'11013': '03', '11012': '06', '11014': '09', '11011': '12'}
HEAD = re.compile(r'(?:당기손익|공정가치)[^.]{0,40}?금융\s*(?:자산|상품)[^.]{0,60}?(?:구성\s*내역|구성\s*내용|내역|구성|내용|에\s*대한\s*공시)(?:[^.]{0,30}?(?:같습니다|같음))?')
HEAD_NO = re.compile(r'변동|위험|분류하였|서열|평가손익|약정|기타포괄손익-공정가치측정금융자산\s*구성')
NUMTOK = r'\(?-?[\d,]+\)?|-'
ROW = re.compile(r'([가-힣A-Za-z()·&/\s\-]{2,40}?)\s+((?:' + NUMTOK + r')(?:\s+(?:' + NUMTOK + r'))*)(?=\s|$)')
MS = re.compile(r'(마일스톤|기술료|계약금|선급금|선급기술료|업프론트|upfront).{0,30}수령(?!\s*예정)(?!예정)|수령.{0,10}(마일스톤|기술료)', re.I)
MS_NO = re.compile(r'예정|청구|달성\s*$')


def n(s):
    if s in ('-', '', None):
        return 0.0
    neg = s.startswith('(') or s.startswith('-')
    v = float(re.sub(r'[^\d]', '', s) or 0)
    return -v if neg else v


def bs_fvpl(rows):
    """재무상태표의 유동·비유동 FVPL 합계(원)."""
    sec = None; c = nc = 0
    for r in rows or []:
        if r['sj_div'] != 'BS':
            continue
        aid = r['account_id']; nm = re.sub(r'\s', '', r['account_nm'] or '')
        if aid == 'ifrs-full_CurrentAssets' or nm == '유동자산':
            sec = 'C'; continue
        if aid == 'ifrs-full_NoncurrentAssets' or nm == '비유동자산':
            sec = 'N'; continue
        if nm in ('부채총계', '유동부채') or aid in ('ifrs-full_Liabilities', 'ifrs-full_CurrentLiabilities'):
            sec = 'L'
        try:
            v = float(r['thstrm_amount'].replace(',', ''))
        except Exception:
            continue
        if v > 0 and FV.search(nm) and '금융' in nm and '부채' not in nm and '기타포괄' not in nm:
            if sec == 'C':
                c += v
            elif sec == 'N':
                nc += v
    return c, nc


def parse_table(seg):
    """FVPL 구성 표 → (채권·펀드류, 합계, 항목들) 원 단위. 실패하면 None."""
    u = re.search(r'단위\s*:\s*(백만원|천원|원)', seg)
    if not u or u.start() > 400:
        return None
    k = {'백만원': 1e6, '천원': 1e3}.get(u.group(1) if u else '원', 1)
    body = seg[u.end():] if u else seg
    e = re.search(r'다음과\s*같습니다|\(\d+\)\s|\s\d{1,2}\.\s+[가-힣]|\(주\d?\)\s*[가-힣]', body)
    if e:
        body = body[:e.start()]  # 표 끝(다음 문단·주석)에서 자름
    first = ROW.search(body)
    if not first:
        return None
    head = body[:first.start()] + first.group(1)
    split = '유동' in head and '비유동' in head
    hastot = bool(re.search(r'합\s*계|소\s*계', head))
    liq = tot = 0.0; items = []; total_row = None; seen = set()
    for m in ROW.finditer(body):
        lab = re.sub(r'\s+', '', m.group(1))
        lab = re.sub(r'^[^가-힣A-Za-z]+', '', lab)
        vals = [n(x) for x in m.group(2).split()]
        if re.fullmatch(r'(합계|계|총계|소계)', lab):
            total_row = (vals[2] if (split and hastot and len(vals) >= 3) else (sum(vals[:2]) if split else vals[0])) * k
            break
        while True:
            l2 = re.sub(r'^[()]*(구분|당분기말|당반기말|당기말|전기말|전분기말|전반기말|당분기|전분기|당기|전기|유동|비유동|합계|장부금액|공정가치)', '', lab)
            if l2 == lab:
                break
            lab = l2
        vals = [n(x) for x in m.group(2).split()]
        if split:
            v = vals[2] if (hastot and len(vals) >= 3) else sum(vals[:2])
        else:
            v = vals[0]
        if re.fullmatch(r'(합계|합\s*계|계|총계)', lab):
            total_row = v * k
            break
        if not lab or re.search(r'단위|당분기|전기|당기|반기', lab) and not re.search(r'[가-힣]{2,}상품|증권|펀드|채', lab):
            continue
        if lab in seen:
            break  # 같은 항목이 다시 나오면 전기 표가 이어진 것
        seen.add(lab)
        v *= k
        good = bool(LIQ.search(lab)) and not EQ.search(lab)
        if good:
            liq += v
        tot += v
        items.append([lab[:20], round(v / 1e8, 1), 'L' if good else 'X'])
        if len(items) > 25:
            break
    if not items:
        return None
    return liq, (total_row if total_row else tot), items


def get(url, tries=6):
    for i in range(tries):
        b = _raw(url)
        if b:
            return _dec(b)
        time.sleep(1 + i)  # DART 원문 서버가 간헐적으로 접속을 끊음
    return ''


def notes_text(rcp, fs):
    m = get(f'https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcp}')
    nodes = NODE.findall(m)
    want = [x for x in nodes if '주석' in x[0] and (('연결' in x[0]) == (fs == 'CFS'))]
    other = [x for x in nodes if '주석' in x[0] and x not in want]
    out = []
    for nd in want + other:
        t = _clean(get('https://dart.fss.or.kr/report/viewer.do?rcpNo=%s&dcmNo=%s&eleId=%s&offset=%s&length=%s&dtd=%s' % nd[1:]))
        if len(t) > 2000:
            out.append(t)
    return out


def api_text(rcp):
    """OpenDART 원문 API(document.xml, zip) → 본문 텍스트. 웹 뷰어보다 안정적(키 필요)."""
    url = f'https://opendart.fss.or.kr/api/document.xml?crtfc_key={DART_KEY}&rcept_no={rcp}'
    for i in range(4):
        try:
            with urllib.request.urlopen(url, timeout=90) as r:
                b = r.read()
            z = zipfile.ZipFile(io.BytesIO(b))
            out = []
            for nm in z.namelist():
                raw = z.read(nm)
                try:
                    x = raw.decode('utf-8')
                except UnicodeDecodeError:
                    x = raw.decode('cp949', errors='replace')
                out.append(_clean(x))
            return out
        except zipfile.BadZipFile:
            return []  # 오류 응답(JSON/XML)
        except Exception:
            time.sleep(3 + i * 3)
    return []


def fvpl_note(rcp, fs, c, nc):
    total_bs = c + nc
    ts = api_text(rcp) if DART_KEY else notes_text(rcp, fs)
    if not ts:
        return {'ok': False, 'why': '원문 접속 실패'}
    for t in ts:
        for h in HEAD.finditer(t):
            if HEAD_NO.search(h.group(0)):
                continue
            seg = t[h.end():h.end() + 3000]
            r = parse_table(seg)
            if not r:
                continue
            liq, tot, items = r
            if tot <= 0 or abs(tot / total_bs - 1) > 0.1:
                continue  # 다른 표(변동내역 등)이거나 열을 잘못 읽음
            liq = min(liq, tot)
            return {'ok': True, 'liq': liq, 'tot': tot, 'items': items}
    return {'ok': False, 'why': '표 인식 실패'}


REF = re.compile(r'매출|영업수익|자기자본|자산총|수익\(|100분의')


def _ok(t, m):
    return not REF.search(t[max(0, m.start() - 40):m.start()])


def amount(t):
    """수령 완료가 확인되고 금액이 공개된 경우만 금액(원). 매출액·자기자본 등 비교 기준 금액은 무시."""
    if not re.search(r'수령\s*하였|수령\s*했|수령\s*완료|입금\s*(?:되었|완료)', t):
        return None
    for m in re.finditer(r'약\s*([\d,.]+)\s*억\s*원', t):
        if _ok(t, m):
            return float(m.group(1).replace(',', '')) * 1e8
    for m in re.finditer(r'(?:수령\s*금액|기술료\s*(?:대상\s*)?금액|계약금|금액)\s*[:：]?\s*(?:금\s*)?([\d,]{8,})\s*원', t):
        if _ok(t, m):
            return n(m.group(1))
    for m in re.finditer(r'(?:USD|US\$|\$)\s*([\d,.]+)\s*(million|백만)?', t):
        if not _ok(t, m):
            continue
        v = float(m.group(1).replace(',', '')) * (1e6 if m.group(2) else 1)
        r = re.search(r'([\d,]{4,}(?:\.\d+)?)\s*/\s*USD|기준\s*환율[^\d]{0,20}([\d,]{4,}(?:\.\d+)?)', t)
        rate = float((r.group(1) or r.group(2)).replace(',', '')) if r else 1400
        return v * rate
    return None


def main():
    only = sys.argv[1:]
    fin = load(p(RAW, 'fin.json'), {})
    disc = load(p(RAW, 'disc.json'), {})
    store = load(p(RAW, 'finnote.json'), {})
    todo = []; ms_todo = []
    for u in universe():
        if only and u['name'] not in only:
            continue
        f = fin.get(u['corp'])
        if not f or 'period' not in f:
            continue
        y, rc = f['period']
        mm = PERIOD_MM[rc]
        pend = f'{y}-{mm}-{"31" if mm in ("03", "12") else "30"}'
        old = store.get(u['code'], {})
        # 분기말 이후 기술료 수령 공시 (정정공시가 있으면 같은 건으로 보고 최신 1건)
        ms = {}
        for x in sorted(disc.get(u['corp'], []), key=lambda x: x['d']):
            if x['d'] > pend and MS.search(x['t']) and not MS_NO.search(re.sub(r'\s+', '', x['t']).split('(')[-1].rstrip(')')):
                key = re.sub(r'\[[^\]]*\]|\s', '', x['t'])
                ms[key] = x
        ms_todo.append((u, pend, list(ms.values())))
        c, nc = bs_fvpl(f['cur'])
        if nc < MIN_NC:
            store.setdefault(u['code'], {})['fv'] = {'skip': True}
            continue
        reps = [x for x in disc.get(u['corp'], []) if re.search(r'(분기|반기|사업)보고서\s*\(' + f'{y}.{mm}', x['t'])]
        if not reps:
            store.setdefault(u['code'], {})['fv'] = {'ok': False, 'why': '보고서 없음'}
            continue
        r = sorted(reps, key=lambda x: x['d'])[-1]
        if not only and (old.get('fv') or {}).get('r') == r['r'] and 'ok' in old['fv'] and old['fv'].get('why') != '원문 접속 실패':
            continue
        todo.append((u, r, f.get('fs'), c, nc))
    log('finnote 주석', len(todo))

    for u, pend, xs in ms_todo:
        out = []
        for x in xs:
            t = doctext(x['r'], 1)
            for _ in range(4):
                if t.strip():
                    break
                import common
                common._DOC_CACHE.pop(f"{x['r']}:1", None)
                time.sleep(2)
                t = doctext(x['r'], 1)
            if not t.strip():
                import common
                common._DOC_CACHE.pop(f"{x['r']}:1", None)  # 접속 실패를 캐시하지 않음
                continue
            a = amount(t)
            if a and a > 0:
                out.append({'d': x['d'], 'r': x['r'], 'a': round(a), 't': re.sub(r'\s+', ' ', x['t'])[:120]})
        store.setdefault(u['code'], {})['ms'] = out
        store[u['code']]['pend'] = pend
    save(p(RAW, 'finnote.json'), store)
    save_doc_cache()

    def one(a):
        u, r, fs, c, nc = a
        for _ in range(2):
            try:
                v = fvpl_note(r['r'], fs, c, nc)
                break
            except Exception as e:
                v = {'ok': False, 'why': type(e).__name__}
        v.update(r=r['r'], c=round(c), nc=round(nc))
        return u, v
    with ThreadPoolExecutor(3) as ex:
        for k, (u, v) in enumerate(ex.map(one, todo), 1):
            store.setdefault(u['code'], {})['fv'] = v
            if k % 20 == 0:
                save(p(RAW, 'finnote.json'), store)  # 시간 제한으로 끊겨도 다음 실행이 이어서 받도록
                log('finnote', k, '/', len(todo))
    save(p(RAW, 'finnote.json'), store)
    save_doc_cache()
    ok = sum(1 for v in store.values() if (v.get('fv') or {}).get('ok'))
    bad = sum(1 for v in store.values() if (v.get('fv') or {}).get('ok') is False)
    log('finnote done', '주석 읽음', ok, '/ 실패', bad, '/ 기술료', sum(len(v.get('ms') or []) for v in store.values()))


if __name__ == '__main__':
    main()
