//! 리플레이: 과거 데이터(data/{SYM}USDT_{tf}.csv.gz)로 시계를 돌려 봇 전체 흐름을 그대로 시험.
use std::cell::Cell;
use std::collections::HashMap;
use std::io::{BufRead, BufReader};
use std::rc::Rc;

use crate::config::tf_ms;
use crate::market::{Kline, Market, SymInfo};

pub struct Replay {
    pub clock: Rc<Cell<i64>>,
    data: HashMap<(String, String), Vec<Kline>>, // (symbol, tf) → 봉
    qv: HashMap<String, Vec<f64>>,               // 15m 거래대금 (24시간 합 계산용)
    symbols: Vec<String>,
}

fn parse_time(s: &str) -> i64 {
    chrono::DateTime::parse_from_str(s, "%Y-%m-%d %H:%M:%S%:z").map(|d| d.timestamp_millis()).unwrap_or(0)
}

impl Replay {
    pub fn load(dir: &str, coins: &[String], tfs: &[String], clock: Rc<Cell<i64>>) -> Replay {
        let mut data = HashMap::new();
        let mut qv = HashMap::new();
        let mut symbols = vec![];
        for c in coins {
            let sym = format!("{c}USDT");
            let mut ok = true;
            for tf in tfs {
                let path = format!("{dir}/{sym}_{tf}.csv.gz");
                let Ok(f) = std::fs::File::open(&path) else {
                    ok = false;
                    break;
                };
                let rd = BufReader::new(flate2::read::GzDecoder::new(f));
                let step = tf_ms(tf);
                let mut ks = vec![];
                let mut q = vec![];
                for line in rd.lines().skip(1).map_while(Result::ok) {
                    let p: Vec<&str> = line.split(',').collect();
                    if p.len() < 5 {
                        continue;
                    }
                    let t = parse_time(p[0]);
                    let v: Vec<f64> = p[1..].iter().map(|x| x.parse().unwrap_or(f64::NAN)).collect();
                    if v[..4].iter().any(|x| x.is_nan()) {
                        continue;
                    }
                    ks.push(Kline { open_time: t, open: v[0], high: v[1], low: v[2], close: v[3], close_time: t + step - 1, volume: v.get(4).copied().unwrap_or(0.0) });
                    q.push(v.get(5).copied().unwrap_or(v[3] * v.get(4).copied().unwrap_or(0.0)));
                }
                if tf == "15m" {
                    qv.insert(sym.clone(), q);
                }
                data.insert((sym.clone(), tf.clone()), ks);
            }
            if ok {
                symbols.push(sym);
            }
        }
        Replay { clock, data, qv, symbols }
    }

    /// 이미 받아둔 봉으로 만들기 (대시보드 백테스트). 15m 거래대금은 종가 × 거래량으로 근사
    pub fn from_data(data: HashMap<(String, String), Vec<Kline>>, clock: Rc<Cell<i64>>) -> Replay {
        let mut qv = HashMap::new();
        let mut symbols = vec![];
        for ((sym, tf), ks) in &data {
            if tf == "15m" {
                qv.insert(sym.clone(), ks.iter().map(|k| k.close * k.volume).collect());
                symbols.push(sym.clone());
            }
        }
        symbols.sort();
        Replay { clock, data, qv, symbols }
    }

    pub fn into_data(self) -> HashMap<(String, String), Vec<Kline>> {
        self.data
    }

    fn idx(&self, sym: &str, tf: &str) -> Option<(&Vec<Kline>, usize)> {
        let ks = self.data.get(&(sym.to_string(), tf.to_string()))?;
        let now = self.clock.get();
        // now 이전에 시작한 봉 개수
        let n = ks.partition_point(|k| k.open_time <= now);
        Some((ks, n))
    }
}

impl Market for Replay {
    fn now_ms(&self) -> i64 {
        self.clock.get()
    }
    fn perps(&mut self) -> Result<Vec<SymInfo>, String> {
        Ok(self
            .symbols
            .iter()
            .map(|s| SymInfo { symbol: s.clone(), step: "0.000001".into(), tick: "0.00000001".into(), min_qty: 0.000001, min_notional: 5.0 })
            .collect())
    }
    fn quote_volumes(&mut self) -> Result<HashMap<String, f64>, String> {
        let mut out = HashMap::new();
        for s in &self.symbols {
            if let (Some((_, n)), Some(q)) = (self.idx(s, "15m"), self.qv.get(s)) {
                if n > 0 {
                    let lo = n.saturating_sub(96);
                    out.insert(s.clone(), q[lo..n - 1].iter().sum());
                }
            }
        }
        Ok(out)
    }
    fn prices(&mut self) -> Result<HashMap<String, f64>, String> {
        let mut out = HashMap::new();
        for s in &self.symbols {
            if let Some((ks, n)) = self.idx(s, "15m") {
                if n >= 2 {
                    out.insert(s.clone(), ks[n - 2].close); // 마지막 '마감된' 봉 종가
                }
            }
        }
        Ok(out)
    }
    fn klines(&mut self, sym: &str, tf: &str, limit: usize) -> Result<Vec<Kline>, String> {
        let (ks, n) = self.idx(sym, tf).ok_or(format!("{sym} {tf} 데이터 없음"))?;
        Ok(ks[n.saturating_sub(limit)..n].to_vec())
    }
}
