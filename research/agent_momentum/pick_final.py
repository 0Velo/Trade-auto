"""검증 결과로 최종 후보 3개 확정 (최종 구간 실행 전에 고정).
규칙: 검증 평균>0, 보수체결 평균>0, 방향엣지>0, 플러스코인≥60% 통과 7개 (전부 돌파 계열) 중
 A = 검증 t값 1위, B = 다른 봉/양방향 (4h 양방향, 다양성), C = 사용자 선호 익절 +1% 고정 버전 중 통과한 것."""
import pandas as pd
d = pd.read_csv('cache/validate.csv')
v = d[d.period == 'val']
pick = {
    'A': ('{"k": 1, "N": 20, "vm": 2.5, "trend": "none", "regime": "align", "side": "short"}', '{"unit": "pct", "tp": 0, "sl": 5, "maxh": 336, "ta": 1.5, "td": 0.5}'),
    'B': ('{"k": 4, "N": 20, "vm": 1.5, "trend": "none", "regime": "align", "side": "both"}', '{"unit": "pct", "tp": 0, "sl": 7, "maxh": 336, "ta": 1.5, "td": 0.5}'),
    'C': ('{"k": 4, "N": 20, "vm": 1.5, "trend": "none", "regime": "align", "side": "short"}', '{"unit": "pct", "tp": 1, "sl": 7, "maxh": 336, "ta": 1.5, "td": 0.5}'),
}
rows = []
for name, (s, e) in pick.items():
    r = v[(v.sig == s) & (v.exit == e)]
    assert len(r) == 1
    rows.append(dict(name=name, fam='brk', sig=s, exit=e))
pd.DataFrame(rows).to_csv('cache/final_cands.csv', index=False)
print(pd.DataFrame(rows))
