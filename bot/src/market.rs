//! 시세 공급원 추상화: 실제 바이낸스 / 과거 데이터 리플레이.
use std::collections::HashMap;

#[derive(Clone, Debug)]
pub struct Kline {
    pub open_time: i64,
    pub open: f64,
    pub high: f64,
    pub low: f64,
    pub close: f64,
    pub close_time: i64,
    /// 거래량 (코인 개수)
    pub volume: f64,
}

#[derive(Clone, Debug)]
pub struct SymInfo {
    pub symbol: String,
    pub step: String,
    pub tick: String,
    pub min_qty: f64,
    pub min_notional: f64,
}

fn decimals(step: &str) -> usize {
    let s = step.trim_end_matches('0');
    s.find('.').map(|p| s.len() - p - 1).unwrap_or(0)
}

impl SymInfo {
    /// 수량을 step 에 맞춰 내림. (숫자, 주문용 문자열)
    pub fn qty(&self, q: f64) -> (f64, String) {
        let step: f64 = self.step.parse().unwrap_or(1.0);
        let d = decimals(&self.step);
        let v = (q / step + 1e-9).floor() * step;
        let s = format!("{:.*}", d, v);
        (s.parse().unwrap_or(0.0), s)
    }
    /// 가격을 tick 에 맞춤 (up=true 면 올림)
    pub fn price(&self, p: f64, up: bool) -> (f64, String) {
        let tick: f64 = self.tick.parse().unwrap_or(0.01);
        let d = decimals(&self.tick);
        let k = p / tick;
        let v = if up { (k - 1e-9).ceil() } else { (k + 1e-9).floor() } * tick;
        let s = format!("{:.*}", d, v);
        (s.parse().unwrap_or(0.0), s)
    }
}

pub trait Market {
    fn now_ms(&self) -> i64;
    fn perps(&mut self) -> Result<Vec<SymInfo>, String>;
    fn quote_volumes(&mut self) -> Result<HashMap<String, f64>, String>;
    fn prices(&mut self) -> Result<HashMap<String, f64>, String>;
    /// 최근 limit 개 봉 (마지막 봉은 진행 중일 수 있음 → close_time 으로 거를 것)
    fn klines(&mut self, sym: &str, tf: &str, limit: usize) -> Result<Vec<Kline>, String>;
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn rounding() {
        let s = SymInfo { symbol: "X".into(), step: "0.001".into(), tick: "0.10".into(), min_qty: 0.001, min_notional: 5.0 };
        assert_eq!(s.qty(1.23456).1, "1.234");
        assert_eq!(s.price(100.03, true).1, "100.1");
        assert_eq!(s.price(100.07, false).1, "100.0");
        let m = SymInfo { symbol: "Y".into(), step: "1".into(), tick: "0.0000001".into(), min_qty: 1.0, min_notional: 5.0 };
        assert_eq!(m.qty(1234.9).1, "1234");
        assert_eq!(m.price(0.00123456, true).1, "0.0012346");
    }
}
