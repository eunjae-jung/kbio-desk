# K-바이오 데스크

국내 상장 바이오·헬스케어 326개사의 주가·공시·뉴스·자금조달·오버행·IPO·딜을 한 화면에서 보는 대시보드.
GitHub Actions가 평일 아침(06:17 KST) 자동으로 데이터를 모아 GitHub Pages에 올린다.

## 구조

| 경로 | 내용 |
|---|---|
| `config/universe.json` | 대상 종목(이름·코드·DART 고유번호·시장·분야·watch). 종목 추가/삭제는 여기서 |
| `config/deals_manual.json` | 비상장사 포함 기술이전 딜(언론 기반, 수동 관리) |
| `config/events.json` | 캘린더의 예정 이벤트(학회·임상 발표 등, 수동 관리) |
| `config/an.json` | 기업분석 탭의 요약 문구 |
| `config/burn_adj.json` | 연 소진에서 뺄 일회성 무형자산 취득 |
| `config/ipo_overrides.json` | IPO 상장일 보정 |
| `scripts/collect.py` | 수집: `prices` · `disclosures [--full]` · `news` · `fin` · `ipo` |
| `scripts/cashev.py` | 결산 이후 납입 결과·자기 CB 매도/취득·유증 납입일 공시 판독(`fin` 끝에 자동 실행) |
| `scripts/build.py` | 수집 원본(`data/raw`) → 화면용 파일(`site/data`) |
| `site/index.html` | 화면 |

## 갱신 주기

- 매일(평일): 주가, 공시(최근 10일 증분), 뉴스(watch 종목)
- 월요일: 재무(분기보고서)·CB/BW·리픽싱 공시·IPO 재수집
- 수동 실행: Actions → daily-update → Run workflow (`full` 체크 시 재무·IPO 포함)

## 설정

1. Settings → Secrets and variables → Actions → `DART_API_KEY` 등록 (OpenDART 인증키)
2. Settings → Pages → Source: **GitHub Actions**

## 로컬 실행

```bash
pip install -r requirements.txt
export DART_API_KEY=...
python scripts/collect.py prices && python scripts/collect.py disclosures --full
python scripts/collect.py news && python scripts/collect.py fin && python scripts/collect.py ipo
python scripts/build.py
cd site && python -m http.server
```

## 주의

- 자금조달 런웨이는 영업활동 순유출 + 무형자산 취득(LTM) 기준, CB 차환 수요는 별도 표시. 일회성 취득은 `config/burn_adj.json`에서 제외. 현금성자산은 유동 금융자산 + 장기금융상품.
- 결산 후 현금은 납입이 공시로 확인된 금액만 더하고 만기 전에 되산 CB·BW는 뺀다. 납입 예정·결과 공시 없음·차입금은 따로 표시. 조달 공시 건수보다 수집 건수가 적으면 화면 '계산 방법과 한계'에 경고.
- 오버행 잔액·전환가·리픽싱 하한은 DART 공시 문서 파싱 결과라 일부 누락·오류 가능. 투자 판단 전 원문 확인.
- 데이터: Yahoo Finance, OpenDART, Google 뉴스.
