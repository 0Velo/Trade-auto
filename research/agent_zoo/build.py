"""agent_zoo: 모든 15분봉 진입점(롱/숏)에 대한 청산 사건 테이블.

진입 = 15분봉 e 의 시가. e 부터 최대 1344봉(336h) 스캔:
 - ks[q]  : 역행 S[q] (3,5,7,9.5%) 처음 닿은 오프셋, fs[q] 체결 gross (갭이면 시가)
 - kt[q]  : 순행 T[q] (1,2,4%) 처음 닿은 오프셋 (체결 = 정확히 T)
 - 트레일링 (시작 +1.5%, 간격 0.5%):
     C(보수) : 이전 봉까지 peak 로 만든 트레일 먼저 검사, 그다음 이번 봉 고가로 peak 갱신 후 같은 봉 저가가 새 트레일 밑이면 그 봉에서 청산 (same=1)
     O(낙관) : 이전 봉까지 peak 로 만든 트레일만 검사
 - cH[q]  : 오프셋 H-1 (96, 288, 1344 봉) 종가 gross
 - kend/rend : 데이터 끝이면 마지막 봉 종가
"""
import glob
import os
import sys
from multiprocessing import Pool

import numba as nb
import numpy as np
import pandas as pd

OUT = '/tmp/claude-0/s/731068033141/scratchpad/zoo/out'
DATA = '/home/user/bitback-signal/data'
S = np.array([0.03, 0.05, 0.07, 0.095])
T = np.array([0.01, 0.02, 0.04])
HS = np.array([96, 288, 1344])
H = 1344
TR_START, TR_GAP = 0.015, 0.005


@nb.njit(cache=True)
def scan(o, h, l, c, side, S, T, HS):
    n = len(o)
    ks = np.full((n, 4), -1, np.int16)
    fs = np.zeros((n, 4), np.float32)
    kt = np.full((n, 3), -1, np.int16)
    krc = np.full(n, -1, np.int16)
    frc = np.zeros(n, np.float32)
    src = np.zeros(n, np.bool_)
    kro = np.full(n, -1, np.int16)
    fro = np.zeros(n, np.float32)
    ch = np.full((n, 3), np.nan, np.float32)
    kend = np.zeros(n, np.int16)
    rend = np.zeros(n, np.float32)
    for e in range(n):
        en = o[e]
        last = min(n - 1, e + 1344 - 1)
        pc = 0.0
        po = 0.0
        dc = False
        do = False
        nst = 0
        ntp = 0
        for k in range(0, last - e + 1):
            b = e + k
            if side == 1:
                adv = (en - l[b]) / en
                fav = (h[b] - en) / en
                og = (o[b] - en) / en
                cg = (c[b] - en) / en
            else:
                adv = (h[b] - en) / en
                fav = (en - l[b]) / en
                og = (en - o[b]) / en
                cg = (en - c[b]) / en
            low_g = -adv
            for q in range(4):
                if ks[e, q] < 0 and adv >= S[q]:
                    ks[e, q] = k
                    f = -S[q]
                    if k > 0 and og < f:
                        f = og
                    fs[e, q] = f
                    nst += 1
            for q in range(3):
                if kt[e, q] < 0 and fav >= T[q]:
                    kt[e, q] = k
                    ntp += 1
            if not dc:
                if pc >= 0.015:
                    tr = pc - 0.005
                    if low_g <= tr:
                        krc[e] = k
                        f = tr
                        if k > 0 and og < tr:
                            f = og
                        frc[e] = f
                        dc = True
                if not dc:
                    if fav > pc:
                        pc = fav
                    if pc >= 0.015:
                        tr = pc - 0.005
                        if low_g <= tr:
                            krc[e] = k
                            frc[e] = tr
                            src[e] = True
                            dc = True
            if not do:
                if po >= 0.015:
                    tr = po - 0.005
                    if low_g <= tr:
                        kro[e] = k
                        f = tr
                        if k > 0 and og < tr:
                            f = og
                        fro[e] = f
                        do = True
                if fav > po:
                    po = fav
            for q in range(3):
                if k == HS[q] - 1:
                    ch[e, q] = cg
            kend[e] = k
            rend[e] = cg
            if nst == 4 and ntp == 3 and dc and do:
                break
    return ks, fs, kt, krc, frc, src, kro, fro, ch, kend, rend


def one(sym):
    d = pd.read_csv(f'{DATA}/{sym}_15m.csv.gz', index_col=0, parse_dates=True)
    o, h, l, c = (d[k].to_numpy(np.float64) for k in ('open', 'high', 'low', 'close'))
    res = {'t': d.index.values.astype('datetime64[m]').astype(np.int64)}
    for sd, nm in ((1, 'L'), (-1, 'S')):
        r = scan(o, h, l, c, sd, S, T, HS)
        for key, arr in zip(['ks', 'fs', 'kt', 'krc', 'frc', 'src', 'kro', 'fro', 'ch', 'kend', 'rend'], r):
            res[f'{nm}_{key}'] = arr
    np.savez(f'{OUT}/{sym}.npz', **res)
    return sym, len(d)


if __name__ == '__main__':
    os.makedirs(OUT, exist_ok=True)
    syms = sorted(os.path.basename(p).replace('_15m.csv.gz', '') for p in glob.glob(f'{DATA}/*USDT_15m.csv.gz'))
    if len(sys.argv) > 1:
        syms = sys.argv[1:]
    scan(np.ones(5), np.ones(5), np.ones(5), np.ones(5), 1, S, T, HS)
    with Pool(2) as p:
        for s, n in p.imap_unordered(one, syms):
            print(s, n, flush=True)
