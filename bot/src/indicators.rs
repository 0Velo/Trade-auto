//! 지표 계산. scripts/engine.py (pandas) 와 같은 값을 내도록 맞춤.
use crate::config::StratCfg;

#[allow(dead_code)]
pub struct Bars {
    pub open_time: Vec<i64>,
    pub open: Vec<f64>,
    pub high: Vec<f64>,
    pub low: Vec<f64>,
    pub close: Vec<f64>,
    pub volume: Vec<f64>,
}

impl Bars {
    pub fn len(&self) -> usize {
        self.close.len()
    }
}

const NAN: f64 = f64::NAN;

/// pandas ewm(span=n 또는 alpha, adjust=False, min_periods=n). 앞쪽 NaN 은 건너뛰고 첫 유효값에서 시작.
fn ewm(x: &[f64], alpha: f64, min_periods: usize) -> Vec<f64> {
    let mut out = vec![NAN; x.len()];
    let mut y = NAN;
    let mut cnt = 0usize;
    for (i, &v) in x.iter().enumerate() {
        if v.is_nan() {
            if cnt >= min_periods {
                out[i] = y;
            }
            continue;
        }
        y = if cnt == 0 { v } else { (1.0 - alpha) * y + alpha * v };
        cnt += 1;
        if cnt >= min_periods {
            out[i] = y;
        }
    }
    out
}

pub fn ema(x: &[f64], n: usize) -> Vec<f64> {
    ewm(x, 2.0 / (n as f64 + 1.0), n)
}

pub fn rsi(x: &[f64], n: usize) -> Vec<f64> {
    let mut up = vec![NAN; x.len()];
    let mut dn = vec![NAN; x.len()];
    for i in 1..x.len() {
        let d = x[i] - x[i - 1];
        up[i] = d.max(0.0);
        dn[i] = (-d).max(0.0);
    }
    let a = 1.0 / n as f64;
    let (u, d) = (ewm(&up, a, n), ewm(&dn, a, n));
    u.iter()
        .zip(d.iter())
        .map(|(&u, &d)| {
            if d == 0.0 || d.is_nan() || u.is_nan() {
                100.0 // pandas: rs=NaN → fillna(100)
            } else {
                100.0 - 100.0 / (1.0 + u / d)
            }
        })
        .collect()
}

pub fn atr(b: &Bars, n: usize) -> Vec<f64> {
    let mut tr = vec![NAN; b.len()];
    for i in 0..b.len() {
        let hl = b.high[i] - b.low[i];
        tr[i] = if i == 0 {
            hl
        } else {
            let pc = b.close[i - 1];
            hl.max((b.high[i] - pc).abs()).max((b.low[i] - pc).abs())
        };
    }
    ewm(&tr, 1.0 / n as f64, n)
}

fn rolling_mean_std(x: &[f64], n: usize) -> (Vec<f64>, Vec<f64>) {
    let mut m = vec![NAN; x.len()];
    let mut s = vec![NAN; x.len()];
    for i in (n - 1)..x.len() {
        let w = &x[i + 1 - n..=i];
        let mu = w.iter().sum::<f64>() / n as f64;
        let var = w.iter().map(|v| (v - mu) * (v - mu)).sum::<f64>() / n as f64;
        m[i] = mu;
        s[i] = var.sqrt();
    }
    (m, s)
}

/// ATR% 의 최근 500봉 백분위 (pandas rolling(500, min_periods=200).rank(pct=True)) — 마지막 봉만.
fn atr_rank_last(atr_pct: &[f64]) -> f64 {
    let i = atr_pct.len() - 1;
    let x = atr_pct[i];
    if x.is_nan() {
        return NAN;
    }
    let lo = i.saturating_sub(499);
    let w: Vec<f64> = atr_pct[lo..=i].iter().copied().filter(|v| !v.is_nan()).collect();
    if w.len() < 200 {
        return NAN;
    }
    let less = w.iter().filter(|&&v| v < x).count() as f64;
    let eq = w.iter().filter(|&&v| v == x).count() as f64;
    (less + (eq + 1.0) / 2.0) / w.len() as f64
}

/// 마지막 봉 종가 / EMA200 - 1 (%)
pub fn ema_gap_pct(b: &Bars) -> f64 {
    if b.len() < 200 {
        return f64::NAN;
    }
    let e = ema(&b.close, 200);
    (b.close[b.len() - 1] / e[b.len() - 1] - 1.0) * 100.0
}

/// 비트코인 국면: 종가 > 최근 n봉 단순평균 → +1, 아래 → -1, 데이터 부족 → 0
pub fn sma_regime(b: &Bars, n: usize) -> i32 {
    let c = &b.close;
    if n == 0 || c.len() < n {
        return 0;
    }
    let m = c[c.len() - n..].iter().sum::<f64>() / n as f64;
    if c[c.len() - 1] > m { 1 } else { -1 }
}

/// 하루 변동성 (%): 최근 7일 로그수익률 표준편차 × sqrt(하루 봉 수). pandas rolling std(ddof=1)
pub fn daily_vol_pct(b: &Bars, bar_ms: i64) -> f64 {
    let per_day = (86_400_000 / bar_ms) as usize;
    let n = per_day * 7;
    let minp = (n as f64 * 0.446).ceil() as usize; // 15분봉 기준 672개 중 300개
    let c = &b.close;
    if c.len() < 2 {
        return f64::NAN;
    }
    let lo = c.len().saturating_sub(n);
    let r: Vec<f64> = (lo.max(1)..c.len()).map(|i| (c[i] / c[i - 1]).ln()).collect();
    if r.len() < minp {
        return f64::NAN;
    }
    let m = r.iter().sum::<f64>() / r.len() as f64;
    let var = r.iter().map(|x| (x - m) * (x - m)).sum::<f64>() / (r.len() as f64 - 1.0);
    var.sqrt() * (per_day as f64).sqrt() * 100.0
}

/// 최근 24시간 등락 (%)
pub fn ret_24h_pct(b: &Bars, bar_ms: i64) -> f64 {
    let k = (86_400_000 / bar_ms) as usize;
    let n = b.len();
    if n <= k {
        return f64::NAN;
    }
    (b.close[n - 1] / b.close[n - 1 - k] - 1.0) * 100.0
}

/// 마지막 마감 봉 기준 신호: +1 롱, -1 숏, 0 없음.
pub fn signal_last(b: &Bars, s: &StratCfg) -> i32 {
    let n = b.len();
    if n < 210 {
        return 0;
    }
    let c = &b.close;
    let i = n - 1;
    let e200 = ema(c, 200);
    let e50 = ema(c, 50);
    let a = atr(b, 14);
    if a[i].is_nan() || e200[i].is_nan() {
        return 0;
    }
    let (lo, hi) = match s.trigger.as_str() {
        "rsi2" => {
            let r = rsi(c, 2);
            (r[i] < s.level, r[i] > 100.0 - s.level)
        }
        "rsi14" => {
            let r = rsi(c, 14);
            (r[i] < s.level, r[i] > 100.0 - s.level)
        }
        "pull" => {
            let r = rsi(c, 14);
            (r[i] < s.level && r[i - 1] >= s.level, r[i] > 100.0 - s.level && r[i - 1] <= 100.0 - s.level)
        }
        "brk" => {
            let k = s.level as usize;
            let hh = b.high[i - k..i].iter().cloned().fold(f64::MIN, f64::max);
            let ll = b.low[i - k..i].iter().cloned().fold(f64::MAX, f64::min);
            (c[i] > hh, c[i] < ll)
        }
        "bb" => {
            let (m, sd) = rolling_mean_std(c, 20);
            (c[i] < m[i] - 2.0 * sd[i], c[i] > m[i] + 2.0 * sd[i])
        }
        "vbrk" => {
            // 거래량 돌파: 종가가 직전 N봉 최고가(숏: 최저가) 돌파 + 거래량 > vol_mult × 직전 20봉 평균
            let k = s.level as usize;
            if i < k.max(20) {
                return 0;
            }
            let hh = b.high[i - k..i].iter().cloned().fold(f64::MIN, f64::max);
            let ll = b.low[i - k..i].iter().cloned().fold(f64::MAX, f64::min);
            let va = b.volume[i - 20..i].iter().sum::<f64>() / 20.0;
            let vok = s.vol_mult.map(|m| b.volume[i] > m * va).unwrap_or(true);
            (c[i] > hh && vok, c[i] < ll && vok)
        }
        "any" => (true, true),
        _ => (false, false),
    };
    let (up, dn) = match s.trend.as_str() {
        "ema200" => (c[i] > e200[i], c[i] < e200[i]),
        "stack" => (c[i] > e200[i] && e50[i] > e200[i], c[i] < e200[i] && e50[i] < e200[i]),
        _ => (true, true),
    };
    let calm = if s.vol_cap >= 1.0 {
        true
    } else {
        let ap: Vec<f64> = a.iter().zip(c.iter()).map(|(a, c)| a / c).collect();
        let r = atr_rank_last(&ap);
        (if r.is_nan() { 0.0 } else { r }) <= s.vol_cap
    };
    if s.side != "short" && lo && up && calm {
        1
    } else if (s.side == "both" || s.side == "short") && hi && dn && calm {
        -1
    } else {
        0
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn ema_basic() {
        let x: Vec<f64> = (0..10).map(|v| v as f64).collect();
        let e = ema(&x, 3);
        assert!(e[1].is_nan());
        assert!((e[2] - 1.25).abs() < 1e-12); // 0 → .5*0+.5*1=.5 → .5*.5+.5*2=1.25
    }
}
