//! 거래소 공통 인터페이스. 바이낸스 · 바이비트 · OKX · 비트겟 이 같은 모양으로 동작.
//! 봇 내부 심볼은 모두 "BTCUSDT" 형태. 수량은 모두 코인 개수 (OKX 계약 수 변환은 어댑터가 처리).
use std::collections::HashMap;
use std::time::Duration;

use serde_json::Value;

use crate::keystore::Creds;
use crate::market::Market;

#[derive(Debug)]
pub struct ApiErr {
    pub code: i64,
    pub msg: String,
}
impl std::fmt::Display for ApiErr {
    fn fmt(&self, f: &mut std::fmt::Formatter) -> std::fmt::Result {
        if self.code != 0 {
            write!(f, "오류 {}: {}", self.code, self.msg)
        } else {
            write!(f, "{}", self.msg)
        }
    }
}
pub type R<T> = Result<T, ApiErr>;

pub fn err(msg: impl Into<String>) -> ApiErr {
    ApiErr { code: 0, msg: msg.into() }
}

#[derive(Clone, Debug)]
pub struct ExPos {
    pub side: i32,
    pub qty: f64,
    pub mark: f64,
    pub liq: f64,
}

/// 포지션이 닫힌 뒤 거래소에서 확인한 결과
pub struct CloseInfo {
    pub pnl: f64,
    pub exit: f64,
    pub liquidated: bool,
}

pub trait Exchange: Market {
    fn name(&self) -> &'static str;
    fn has_keys(&self) -> bool;
    fn sync_time(&mut self) -> R<()>;
    fn balance_usdt(&self) -> R<f64>;
    fn positions(&self) -> R<HashMap<String, ExPos>>;
    /// 격리 마진 + 레버리지 설정. 실제 적용된 레버리지 반환
    fn prepare(&self, sym: &str, lev: u32) -> R<u32>;
    /// 시장가. (체결 수량, 평균가)
    fn market(&self, sym: &str, side: i32, qty: &str, reduce_only: bool) -> R<(f64, f64)>;
    /// 보유 포지션(side) 을 price 에 닫는 지정가 (reduceOnly, GTC). 주문번호
    fn limit_reduce(&self, sym: &str, side: i32, qty: &str, price: &str) -> R<String>;
    fn cancel_all(&self, sym: &str) -> R<()>;
    fn order_filled(&self, sym: &str, id: &str) -> R<bool>;
    fn open_order_ids(&self, sym: &str) -> R<Vec<String>>;
    /// since 이후 이 심볼에서 닫힌 거래의 손익(수수료 포함)·청산가·강제청산 여부
    fn close_info(&self, sym: &str, since: i64) -> R<CloseInfo>;
}

pub const EXCHANGES: [&str; 4] = ["binance", "bybit", "okx", "bitget"];

pub fn label(ex: &str) -> &'static str {
    match ex {
        "bybit" => "바이비트",
        "okx" => "OKX",
        "bitget" => "비트겟",
        _ => "바이낸스",
    }
}

pub fn supports_demo(ex: &str) -> bool {
    ex != "bitget"
}

/// (테이커, 메이커) 기본 수수료 — 페이퍼 체결 계산용
pub fn fees(ex: &str) -> (f64, f64) {
    match ex {
        "bybit" => (0.00055, 0.0002),
        "bitget" => (0.0006, 0.0002),
        _ => (0.0005, 0.0002),
    }
}

/// 거래소 객체 만들기. demo=true 면 모의 서버, creds=None 이면 시세만
pub fn make(ex: &str, demo: bool, creds: Option<Creds>) -> Box<dyn Exchange> {
    match ex {
        "bybit" => Box::new(crate::bybit::Bybit::new(demo, creds)),
        "okx" => Box::new(crate::okx::Okx::new(demo, creds)),
        "bitget" => Box::new(crate::bitget::Bitget::new(creds)),
        _ => Box::new(crate::binance::Futures::new(if demo { crate::binance::DEMO } else { crate::binance::LIVE }, creds)),
    }
}

// ---------------- 공통 HTTP ----------------
pub fn agent() -> ureq::Agent {
    ureq::AgentBuilder::new().timeout(Duration::from_secs(15)).build()
}

/// 요청 보내고 JSON 받기. 429/5xx/네트워크 오류는 몇 번 재시도. 4xx 는 본문을 그대로 돌려줌 (거래소별로 해석)
pub fn send(agent: &ureq::Agent, method: &str, url: &str, headers: &[(String, String)], body: Option<&str>) -> R<(u16, Value)> {
    for attempt in 0..4u64 {
        let mut r = agent.request(method, url);
        for (k, v) in headers {
            r = r.set(k, v);
        }
        let res = match body {
            Some(b) => r.set("Content-Type", "application/json").send_string(b),
            None => r.call(),
        };
        match res {
            Ok(resp) => {
                let st = resp.status();
                return Ok((st, resp.into_json::<Value>().unwrap_or(Value::Null)));
            }
            Err(ureq::Error::Status(code, resp)) => {
                if code == 429 || code == 418 {
                    let wait: u64 = resp.header("Retry-After").and_then(|s| s.parse().ok()).unwrap_or(10);
                    std::thread::sleep(Duration::from_secs(wait.min(60)));
                    continue;
                }
                if code >= 500 && attempt < 3 {
                    std::thread::sleep(Duration::from_millis(1500 * (attempt + 1)));
                    continue;
                }
                return Ok((code, resp.into_json::<Value>().unwrap_or(Value::Null)));
            }
            Err(e) => {
                if attempt == 3 {
                    return Err(err(format!("접속 실패: {e}")));
                }
                std::thread::sleep(Duration::from_millis(1500 * (attempt + 1)));
            }
        }
    }
    Err(err("재시도 초과"))
}

pub fn num(v: &Value) -> f64 {
    match v {
        Value::String(s) => s.parse().unwrap_or(0.0),
        Value::Number(n) => n.as_f64().unwrap_or(0.0),
        _ => 0.0,
    }
}

pub fn sval(v: &Value) -> String {
    match v {
        Value::String(s) => s.clone(),
        Value::Number(n) => n.to_string(),
        _ => String::new(),
    }
}

/// 소수 자릿수 정리된 문자열 (step 계산용)
pub fn fmt_step(x: f64) -> String {
    let s = format!("{x:.12}");
    let s = s.trim_end_matches('0').trim_end_matches('.');
    if s.is_empty() { "0".into() } else { s.to_string() }
}

/// 내부 tf ("15m","1h","4h") → 거래소 표기
pub fn tf_upper_h(tf: &str) -> String {
    // OKX · 비트겟: 1m 5m 15m 30m 1H 2H 4H
    if let Some(h) = tf.strip_suffix('h') {
        format!("{h}H")
    } else {
        tf.to_string()
    }
}

pub fn hmac_sha256(secret: &str, msg: &str) -> Vec<u8> {
    use hmac::{Hmac, Mac};
    let mut mac = Hmac::<sha2::Sha256>::new_from_slice(secret.as_bytes()).unwrap();
    mac.update(msg.as_bytes());
    mac.finalize().into_bytes().to_vec()
}

pub fn b64(bytes: &[u8]) -> String {
    // 표준 base64 (외부 크레이트 없이)
    const T: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity((bytes.len() + 2) / 3 * 4);
    for c in bytes.chunks(3) {
        let n = (c[0] as u32) << 16 | (*c.get(1).unwrap_or(&0) as u32) << 8 | *c.get(2).unwrap_or(&0) as u32;
        out.push(T[(n >> 18) as usize & 63] as char);
        out.push(T[(n >> 12) as usize & 63] as char);
        out.push(if c.len() > 1 { T[(n >> 6) as usize & 63] as char } else { '=' });
        out.push(if c.len() > 2 { T[n as usize & 63] as char } else { '=' });
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn base64_and_hmac() {
        assert_eq!(b64(b"hello"), "aGVsbG8=");
        assert_eq!(b64(b"ab"), "YWI=");
        // RFC 4231 test case 2
        assert_eq!(hex::encode(hmac_sha256("Jefe", "what do ya want for nothing?")), "5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843");
        assert_eq!(fmt_step(0.0001), "0.0001");
        assert_eq!(fmt_step(1.0), "1");
        assert_eq!(tf_upper_h("4h"), "4H");
    }
    #[test]
    fn signatures_match_official() {
        // 바이낸스 공식 문서 예시
        let q = "symbol=LTCBTC&side=BUY&type=LIMIT&timeInForce=GTC&quantity=1&price=0.1&recvWindow=5000&timestamp=1499827319559";
        assert_eq!(hex::encode(hmac_sha256("NhqPtmdSJYdKjVHjA7PZj4Mge3R5YNiP1e3UZjInClVN65XAbvqqM6A7H5fATj0j", q)), "c8db56825ae71d6d79447849e617115f4a920fa2acdcab2b053c4b2838bd6b71");
        // OKX · 비트겟 방식 (파이썬 SDK 로 계산한 값과 비교)
        assert_eq!(b64(&hmac_sha256("secret", "2020-12-08T09:08:57.715ZGET/api/v5/account/balance?ccy=BTC")), "wpDvCwYCprcMQsQkxWJiWy+YADoQE4ep+OEKKLimMoY=");
        // 바이비트 방식: timestamp + key + recvWindow + 쿼리 (pybit 와 같은 계산)
        assert_eq!(hex::encode(hmac_sha256("YYYY", "1658384314791XXXXXXXXXX5000category=linear&symbol=BTCUSDT")), "d53c1c7ed85b65b99f44baba17d4c5f250436cfa97e1e3a7686cc6867eb058ee");
    }
}
