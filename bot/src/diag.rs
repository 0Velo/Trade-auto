//! 진입 조건을 하나씩 따져서 '왜 들어갔는지 / 왜 안 들어가는지' 를 사람이 읽을 수 있게.
use serde::Serialize;

use crate::config::{tf_ms, StratCfg};
use crate::indicators::{daily_vol_pct, ema, ret_24h_pct, rsi, Bars};

#[derive(Clone, Debug, Serialize)]
pub struct Check {
    pub name: String,
    pub ok: bool,
    pub detail: String,
    /// 조건까지 남은 거리 (작을수록 가까움, 통과면 0)
    #[serde(skip)]
    pub gap: f64,
}

fn chk(name: &str, ok: bool, detail: String, gap: f64) -> Check {
    Check { name: name.into(), ok, detail, gap: if ok || !gap.is_finite() { 0.0 } else { gap.abs() } }
}

/// 봉만으로 확인 가능한 조건들 (진입 신호 · 추세 · 변동성 · 24시간 등락 · 거래량)
pub fn base_checks(b: &Bars, s: &StratCfg, side: i32) -> Vec<Check> {
    let mut out = vec![];
    let n = b.len();
    if n < 210 {
        return out;
    }
    let i = n - 1;
    let c = &b.close;
    let long = side > 0;
    let lv = if long { s.level } else { 100.0 - s.level };
    match s.trigger.as_str() {
        "rsi14" | "rsi2" | "pull" => {
            let p = if s.trigger == "rsi2" { 2 } else { 14 };
            let r = rsi(c, p)[i];
            let ok = if long { r < lv } else { r > lv };
            out.push(chk("진입 신호", ok, format!("RSI{p} {r:.1} ({} {lv:.0} 필요)", if long { "<" } else { ">" }), r - lv));
        }
        "bb" => {
            let w = &c[i + 1 - 20..=i];
            let m = w.iter().sum::<f64>() / 20.0;
            let sd = (w.iter().map(|x| (x - m) * (x - m)).sum::<f64>() / 20.0).sqrt();
            let band = if long { m - 2.0 * sd } else { m + 2.0 * sd };
            let ok = if long { c[i] < band } else { c[i] > band };
            out.push(chk("진입 신호", ok, format!("볼린저 {} 밴드까지 {:+.2}%", if long { "아래" } else { "위" }, (band / c[i] - 1.0) * 100.0), (band / c[i] - 1.0) * 100.0));
        }
        "brk" | "vbrk" => {
            let k = (s.level as usize).max(2);
            let hh = b.high[i - k..i].iter().cloned().fold(f64::MIN, f64::max);
            let ll = b.low[i - k..i].iter().cloned().fold(f64::MAX, f64::min);
            let lvl = if long { hh } else { ll };
            let ok = if long { c[i] > hh } else { c[i] < ll };
            let d = (c[i] / lvl - 1.0) * 100.0;
            let det = if ok { format!("{k}봉 {} {:+.2}% {}", if long { "최고가보다" } else { "최저가보다" }, d, if long { "위 (돌파)" } else { "아래 (이탈)" }) } else { format!("{k}봉 {} {:.2}% 남음", if long { "최고가 돌파까지" } else { "최저가 이탈까지" }, d.abs()) };
            out.push(chk("진입 신호", ok, det, d));
            if s.trigger == "vbrk" {
                if let Some(m) = s.vol_mult {
                    let va = b.volume[i - 20..i].iter().sum::<f64>() / 20.0;
                    let x = if va > 0.0 { b.volume[i] / va } else { 0.0 };
                    out.push(chk("거래량", x > m, format!("평균의 {x:.1}배 ({m}배 필요)"), m - x));
                }
            }
        }
        _ => {}
    }
    let e200 = ema(c, 200)[i];
    match s.trend.as_str() {
        "ema200" => {
            let ok = if long { c[i] > e200 } else { c[i] < e200 };
            out.push(chk("추세", ok, format!("EMA200 대비 {:+.1}%", (c[i] / e200 - 1.0) * 100.0), (c[i] / e200 - 1.0) * 100.0));
        }
        "stack" => {
            let e50 = ema(c, 50)[i];
            let ok = if long { c[i] > e200 && e50 > e200 } else { c[i] < e200 && e50 < e200 };
            out.push(chk("추세", ok, format!("EMA50/200 {}", if e50 > e200 { "정배열" } else { "역배열" }), 1.0));
        }
        _ => {}
    }
    let bar_ms = tf_ms(&s.tf);
    if let Some(x) = s.min_daily_vol_pct {
        let v = daily_vol_pct(b, bar_ms);
        out.push(chk("변동성", v >= x, format!("하루 {v:.1}% ({x}% 이상 필요)"), x - v));
    }
    if let Some(x) = s.min_ret_24h_pct {
        let r = ret_24h_pct(b, bar_ms);
        let ok = side as f64 * r > side as f64 * x;
        out.push(chk("24시간 등락", ok, format!("{r:+.1}% ({}{x}% 필요)", if long { ">" } else { "<" }), r - x));
    }
    out
}

/// 사람이 읽는 한 줄 요약
pub fn summary(checks: &[Check]) -> String {
    checks.iter().map(|c| format!("{} {}: {}", if c.ok { "✓" } else { "✗" }, c.name, c.detail)).collect::<Vec<_>>().join(" · ")
}
