"""상장 전 바이오·헬스케어 IPO 진행 현황(공모 단계) → data/raw/ipo_pipe.json. 사용법: python scripts/ipo_pipe.py
DART 증권신고서(지분증권)·투자설명서를 낸 비상장 법인 중 KSIC 21·271·701을 찾아 공모가 밴드, 청약·납입일, 주관사를 읽는다.
예비심사 청구·승인 단계는 DART에 없어서 config/ipo_pipeline.json(KIPAI가 보도로 관리)에서 합친다(build.py)."""
import re
from datetime import timedelta

from common import RAW, _clean, _dec, _raw, api, dart_list, load, log, p, save, today, universe

BIO = ('21', '271', '701')
REP = re.compile(r'증권신고서\(지분증권\)|투자설명서|증권발행실적보고서|철회신고서')
NODE = re.compile(r"node\d\['text'\] = \"([^\"]+)\";\s*node\d\['id'\] = \"\d+\";\s*node\d\['rcpNo'\] = \"(\d+)\";\s*node\d\['dcmNo'\] = \"(\d+)\";"
                  r"\s*node\d\['eleId'\] = \"(\d+)\";\s*node\d\['offset'\] = \"(\d+)\";\s*node\d\['length'\] = \"(\d+)\";\s*node\d\['dtd'\] = \"([^\"]+)\"")


def body(rcp, n=7):
    m = ''
    for _ in range(3):
        m = _dec(_raw(f'https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcp}'))
        if m:
            break
    out = []
    for nd in NODE.findall(m)[:n]:
        out.append(_clean(_dec(_raw('https://dart.fss.or.kr/report/viewer.do?rcpNo=%s&dcmNo=%s&eleId=%s&offset=%s&length=%s&dtd=%s' % nd[1:]))))
    return re.sub(r'\s+', ' ', ' '.join(out))


def d8(s):
    return s.replace('.', '-')


def parse(t):
    r = {}
    m = re.search(r'(?:공모희망가|희망공모가액인?)\s*([\d,]{4,})\s*원?\s*~\s*([\d,]{4,})\s*원', t)
    if m:
        r['band'] = [int(m.group(1).replace(',', '')), int(m.group(2).replace(',', ''))]
    m = re.search(r'확정\s*공모가액?(?:은|는|을|이)?\s*(?:주당\s*)?([\d,]{4,})\s*원', t)
    if m:
        r['price'] = int(m.group(1).replace(',', ''))
    m = re.search(r'청약기일\s*납입기일.{0,60}?(\d{4}\.\d{2}\.\d{2})\s*~\s*(\d{4}\.\d{2}\.\d{2})\s*(\d{4}\.\d{2}\.\d{2})', t)
    if m:
        r['sub'] = [d8(m.group(1)), d8(m.group(2))]
        r['pay'] = d8(m.group(3))
    m = re.search(r'수요예측\s*(?:기간|일정|일시|기일)?\s*[:：]?\s*(\d{4})\s*[.년]\s*(\d{1,2})\s*[.월]\s*(\d{1,2})\s*일?\s*(?:\([^)]*\))?\s*~\s*(?:(\d{4})\s*[.년]\s*)?(\d{1,2})\s*[.월]\s*(\d{1,2})', t)
    if m:
        y = int(m.group(1))
        r['demand'] = [f'{y}-{int(m.group(2)):02d}-{int(m.group(3)):02d}', f'{int(m.group(4) or y)}-{int(m.group(5)):02d}-{int(m.group(6)):02d}']
    m = re.search(r'상장\s*예정\s*주식\s*수\s*(?:\(보통주\))?\s*[:：]?\s*([\d,]{6,})\s*주', t)
    if m:
        r['shares'] = int(m.group(1).replace(',', ''))
    uw = []
    for mm in re.finditer(r'(?:공동)?대표주관(?:회사)?\s+([가-힣A-Za-z]+(?:증권|투자증권|금융투자))', t):
        if mm.group(1) not in uw:
            uw.append(mm.group(1))
    if uw:
        r['uw'] = ', '.join(uw[:3])
    return r


def main():
    t = today()
    bgn = (t - timedelta(days=88)).strftime('%Y%m%d')
    xs = [x for x in dart_list(None, bgn, t.strftime('%Y%m%d'), corp_cls='E', pblntf_ty='C') if REP.search(x['report_nm'])]
    listed = {u['corp'] for u in universe()}
    by = {}
    for x in xs:
        if x['corp_code'] not in listed and not re.search(r'스팩|기업인수목적|리츠|위탁관리|은행|캐피탈|카드|증권$', x['corp_name']):
            by.setdefault(x['corp_code'], []).append(x)
    ind = load(p(RAW, 'corp_ind.json'), {})
    store = load(p(RAW, 'ipo_pipe.json'), {})
    out = {}
    for cc, v in by.items():
        if cc not in ind:
            ind[cc] = api('company', corp_code=cc).get('induty_code', '')
        if not ind[cc].startswith(BIO):
            continue
        v.sort(key=lambda x: x['rcept_no'], reverse=True)
        wd = next((x for x in v[:2] if '철회' in x['report_nm']), None)
        docs = [x for x in v if re.search(r'증권신고서\(지분증권\)|투자설명서', x['report_nm'])]
        if not docs:
            continue
        doc = docs[0]
        old = store.get(cc, {})
        if old.get('r') == doc['rcept_no'] and 'shares' in old:
            info = old
        else:
            info = {'r': doc['rcept_no'], **parse(body(doc['rcept_no']))}
        info.update(name=v[0]['corp_name'], corp=cc, ind=ind[cc], filed_doc=doc['rcept_dt'][:4] + '-' + doc['rcept_dt'][4:6] + '-' + doc['rcept_dt'][6:],
                    result=next((x['rcept_no'] for x in v if '증권발행실적' in x['report_nm']), None),
                    fixed=any('발행조건확정' in x['report_nm'] for x in v),
                    withdrawn=(wd['rcept_dt'][:4] + '-' + wd['rcept_dt'][4:6] + '-' + wd['rcept_dt'][6:]) if wd else None)
        out[cc] = info
        log('ipo_pipe', info['name'], {k: info.get(k) for k in ('band', 'price', 'sub', 'pay', 'uw')})
    save(p(RAW, 'corp_ind.json'), ind)
    save(p(RAW, 'ipo_pipe.json'), out)
    log('ipo_pipe done', len(out))


if __name__ == '__main__':
    main()
