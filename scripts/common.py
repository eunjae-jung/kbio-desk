"""공통 유틸: 경로, OpenDART API, DART 문서 본문, JSON 입출력."""
import html
import json
import os
import re
import subprocess
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CFG = os.path.join(ROOT, 'config')
RAW = os.path.join(ROOT, 'data', 'raw')
SITE = os.path.join(ROOT, 'site', 'data')
KST = timezone(timedelta(hours=9))


def today():
    return datetime.now(KST).date()


def p(*a):
    return os.path.join(*a)


def load(path, default=None):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save(path, obj, compact=True):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        if compact:
            json.dump(obj, f, ensure_ascii=False, separators=(',', ':'))
        else:
            json.dump(obj, f, ensure_ascii=False, indent=1)


def universe():
    return load(p(CFG, 'universe.json'), [])


def num(s):
    try:
        return float(str(s).replace(',', ''))
    except (TypeError, ValueError):
        return None


def ymd(s):
    """'2026년 03월 18일' / '2026.03.18' / '20260318' -> '2026-03-18'"""
    if not s:
        return None
    s = str(s)
    m = re.search(r'(\d{4})\D*?(\d{1,2})\D*?(\d{1,2})', s)
    if not m:
        return None
    return f'{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}'


# ---------------- OpenDART ----------------
DART_KEY = os.environ.get('DART_API_KEY', '').strip()


def api(ep, **params):
    if not DART_KEY:
        raise SystemExit('DART_API_KEY 환경변수가 없습니다 (GitHub Secrets 확인).')
    params['crtfc_key'] = DART_KEY
    url = f'https://opendart.fss.or.kr/api/{ep}.json?' + urllib.parse.urlencode(params)
    for i in range(4):
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                j = json.loads(r.read())
            if j.get('status') == '020':  # 요청 제한 초과
                time.sleep(5)
                continue
            if j.get('status') not in ('000', '013'):
                log('DART 오류', ep, j.get('status'), j.get('message'))
            return j
        except Exception as e:
            log('DART 접속 실패', ep, type(e).__name__, str(e)[:120])
            time.sleep(2 + i * 2)
    return {}


def dart_list(corp=None, bgn=None, end=None, corp_cls=None, **extra):
    """OpenDART 공시검색 전체 페이지."""
    out, pg = [], 1
    while True:
        q = dict(bgn_de=bgn, end_de=end, page_no=pg, page_count=100, **extra)
        if corp:
            q['corp_code'] = corp
        if corp_cls:
            q['corp_cls'] = corp_cls
        j = api('list', **q)
        out += j.get('list', []) or []
        tp = int(j.get('total_page', 1) or 1)
        if pg >= tp:
            break
        pg += 1
    return out


def dart_url(rcp):
    return f'https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcp}'


# ---------------- DART 문서 본문 (캐시) ----------------
def _raw(url):
    return subprocess.run(['curl', '-s', '-m', '30', url], capture_output=True).stdout


def _dec(b):
    m = re.search(rb'charset=([A-Za-z0-9_-]+)', b[:3000])
    enc = m.group(1).decode().lower() if m else 'utf-8'
    try:
        return b.decode(enc)
    except Exception:
        return b.decode('cp949', errors='replace')


def _clean(v):
    v = re.sub(r'<style.*?</style>|<script.*?</script>|<[^>]+>', ' ', v, flags=re.S)
    return re.sub(r'\s+', ' ', html.unescape(v))


_DOC_CACHE = None


def doctext(rcp, maxn=3):
    """공시 원문 텍스트(앞 maxn개 섹션). data/raw/docs.json 에 캐시."""
    global _DOC_CACHE
    if _DOC_CACHE is None:
        _DOC_CACHE = load(p(RAW, 'docs.json'), {})
    key = f'{rcp}:{maxn}'
    if len(_DOC_CACHE.get(key) or '') >= 200:
        return _DOC_CACHE[key]
    t = ''
    for i in range(4):  # DART가 간헐적으로 빈 화면을 주므로, 비어 있으면 다시 받고 빈 결과는 캐시하지 않는다
        t = _doc_once(rcp, maxn)
        if len(t) >= 200:
            _DOC_CACHE[key] = t
            return t
        time.sleep(1.5 * (i + 1))
    return t


def _doc_once(rcp, maxn):
    m = _dec(_raw(f'https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcp}'))
    nodes = re.findall(
        r"node\d\['rcpNo'\] = \"(\d+)\";\s*node\d\['dcmNo'\] = \"(\d+)\";\s*node\d\['eleId'\] = \"(\d+)\";"
        r"\s*node\d\['offset'\] = \"(\d+)\";\s*node\d\['length'\] = \"(\d+)\";\s*node\d\['dtd'\] = \"([^\"]+)\"", m)
    if not nodes:
        v = re.search(r'viewDoc\("(\d+)", "(\d+)", "(\d+)", "(\d+)", "(\d+)", "([^"]+)"', m)
        if v:
            nodes = [v.groups()]
    t = ''
    for r, d, e, o, l, dtd in nodes[:maxn]:
        for i in range(4):
            x = _clean(_dec(_raw(
                f'https://dart.fss.or.kr/report/viewer.do?rcpNo={r}&dcmNo={d}&eleId={e}&offset={o}&length={l}&dtd={dtd}')))
            if len(x.strip()) >= 30:
                break
            time.sleep(1 + i)  # 섹션 하나만 비어 오는 경우가 있어 그 섹션만 다시 받는다
        t += x
    return t[:20000]


def save_doc_cache():
    if _DOC_CACHE is not None:
        save(p(RAW, 'docs.json'), _DOC_CACHE)


def log(*a):
    print(datetime.now(KST).strftime('%H:%M:%S'), *a, flush=True)
