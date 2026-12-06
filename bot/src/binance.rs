//! 바이낸스 USDT-M 선물 REST. API 키는 환경변수 BINANCE_API_KEY / BINANCE_API_SECRET 에서만 읽음.
use hmac::{Hmac, Mac};
use serde_json::Value;
use sha2::Sha256;
use std::collections::HashMap;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use crate::market::{Kline, Market, SymInfo};

pub const LIVE: &str = "https://fapi.binance.com";
pub const DEMO: &str = "https://demo-fapi.binance.com";

#[derive(Debug)]
pub struct ApiErr {
    pub code: i64,
    pub msg: String,
}
impl std::fmt::Display for ApiErr {
    fn fmt(&self, f: &mut std::fmt::Formatter) -> std::fmt::Result {
        write!(f, "바이낸스 오류 {}: {}", self.code, self.msg)
    }
}
pub type R<T> = Result<T, ApiErr>;

fn err(msg: impl Into<String>) -> ApiErr {
    ApiErr { code: 0, msg: msg.into() }
}

pub fn now_ms() -> i64 {
    SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_millis() as i64
}

pub struct Futures {
    base: String,
    key: String,
    secret: String,
    agent: ureq::Agent,
    offset: i64,
}

#[derive(Clone, Debug)]
pub struct ExPos {
    pub side: i32,
    pub qty: f64,
    pub entry: f64,
    pub mark: f64,
    pub liq: f64,
}

fn f(v: &Value) -> f64 {
    match v {
        Value::String(s) => s.parse().unwrap_or(0.0),
        Value::Number(n) => n.as_f64().unwrap_or(0.0),
        _ => 0.0,
    }
}

impl Futures {
    pub fn new(base: &str, with_keys: bool) -> Futures {
        let (key, secret) = if with_keys {
            crate::keystore::load().map(|(k, s, _)| (k, s)).unwrap_or_default()
        } else {
            (String::new(), String::new())
        };
        Futures {
            base: base.trim_end_matches('/').to_string(),
            key,
            secret,
            agent: ureq::AgentBuilder::new().timeout(Duration::from_secs(15)).build(),
            offset: 0,
        }
    }

    pub fn has_keys(&self) -> bool {
        !self.key.is_empty() && !self.secret.is_empty()
    }

    fn req(&self, method: &str, path: &str, params: &[(&str, String)], signed: bool) -> R<Value> {
        let mut q: Vec<(String, String)> = params.iter().map(|(k, v)| (k.to_string(), v.clone())).collect();
        if signed {
            if !self.has_keys() {
                return Err(err("API 키가 없어요 (대시보드 → 설정 → API 키)"));
            }
            q.push(("timestamp".into(), (now_ms() + self.offset).to_string()));
            q.push(("recvWindow".into(), "5000".into()));
        }
        let mut qs = q.iter().map(|(k, v)| format!("{k}={v}")).collect::<Vec<_>>().join("&");
        if signed {
            let mut mac = Hmac::<Sha256>::new_from_slice(self.secret.as_bytes()).unwrap();
            mac.update(qs.as_bytes());
            qs.push_str(&format!("&signature={}", hex::encode(mac.finalize().into_bytes())));
        }
        let url = if qs.is_empty() { format!("{}{}", self.base, path) } else { format!("{}{}?{}", self.base, path, qs) };
        for attempt in 0..4 {
            let mut r = self.agent.request(method, &url);
            if signed {
                r = r.set("X-MBX-APIKEY", &self.key);
            }
            match r.call() {
                Ok(resp) => return resp.into_json::<Value>().map_err(|e| err(e.to_string())),
                Err(ureq::Error::Status(code, resp)) => {
                    if code == 429 || code == 418 {
                        let wait: u64 = resp.header("Retry-After").and_then(|s| s.parse().ok()).unwrap_or(30);
                        std::thread::sleep(Duration::from_secs(wait));
                        continue;
                    }
                    if code >= 500 && attempt < 3 {
                        std::thread::sleep(Duration::from_millis(1500 * (attempt + 1)));
                        continue;
                    }
                    let v: Value = resp.into_json().unwrap_or(Value::Null);
                    return Err(ApiErr { code: v["code"].as_i64().unwrap_or(code as i64), msg: v["msg"].as_str().unwrap_or("").to_string() });
                }
                Err(e) => {
                    if attempt == 3 {
                        return Err(err(e.to_string()));
                    }
                    std::thread::sleep(Duration::from_millis(1500 * (attempt + 1)));
                }
            }
        }
        Err(err("재시도 초과"))
    }

    pub fn sync_time(&mut self) -> R<()> {
        let v = self.req("GET", "/fapi/v1/time", &[], false)?;
        self.offset = v["serverTime"].as_i64().unwrap_or(0) - now_ms();
        Ok(())
    }

    // ---------- 계정 ----------
    pub fn balance_usdt(&self) -> R<f64> {
        let v = self.req("GET", "/fapi/v2/balance", &[], true)?;
        Ok(v.as_array().into_iter().flatten().find(|b| b["asset"] == "USDT").map(|b| f(&b["availableBalance"])).unwrap_or(0.0))
    }

    pub fn positions(&self) -> R<HashMap<String, ExPos>> {
        let v = self.req("GET", "/fapi/v2/positionRisk", &[], true)?;
        let mut out = HashMap::new();
        for p in v.as_array().into_iter().flatten() {
            let amt = f(&p["positionAmt"]);
            if amt != 0.0 {
                out.insert(
                    p["symbol"].as_str().unwrap_or("").to_string(),
                    ExPos { side: if amt > 0.0 { 1 } else { -1 }, qty: amt.abs(), entry: f(&p["entryPrice"]), mark: f(&p["markPrice"]), liq: f(&p["liquidationPrice"]) },
                );
            }
        }
        Ok(out)
    }

    pub fn set_isolated(&self, sym: &str) -> R<()> {
        match self.req("POST", "/fapi/v1/marginType", &[("symbol", sym.into()), ("marginType", "ISOLATED".into())], true) {
            Err(e) if e.code == -4046 => Ok(()), // 이미 격리
            r => r.map(|_| ()),
        }
    }

    pub fn set_leverage(&self, sym: &str, lev: u32) -> R<u32> {
        let v = self.req("POST", "/fapi/v1/leverage", &[("symbol", sym.into()), ("leverage", lev.to_string())], true)?;
        Ok(v["leverage"].as_u64().unwrap_or(0) as u32)
    }

    /// 시장가. 반환 (체결수량, 평균가)
    pub fn market(&self, sym: &str, side: i32, qty: &str, reduce_only: bool) -> R<(f64, f64)> {
        let mut p = vec![
            ("symbol", sym.to_string()),
            ("side", if side > 0 { "BUY" } else { "SELL" }.to_string()),
            ("type", "MARKET".into()),
            ("quantity", qty.to_string()),
            ("newOrderRespType", "RESULT".into()),
        ];
        if reduce_only {
            p.push(("reduceOnly", "true".into()));
        }
        let v = self.req("POST", "/fapi/v1/order", &p, true)?;
        Ok((f(&v["executedQty"]), f(&v["avgPrice"])))
    }

    /// 포지션(side) 을 price 에 닫는 지정가 reduceOnly GTC. 반환 orderId
    pub fn limit_reduce(&self, sym: &str, side: i32, qty: &str, price: &str) -> R<i64> {
        let v = self.req(
            "POST",
            "/fapi/v1/order",
            &[
                ("symbol", sym.into()),
                ("side", if side > 0 { "SELL" } else { "BUY" }.into()),
                ("type", "LIMIT".into()),
                ("timeInForce", "GTC".into()),
                ("quantity", qty.into()),
                ("price", price.into()),
                ("reduceOnly", "true".into()),
            ],
            true,
        )?;
        Ok(v["orderId"].as_i64().unwrap_or(0))
    }

    pub fn cancel_all(&self, sym: &str) -> R<()> {
        self.req("DELETE", "/fapi/v1/allOpenOrders", &[("symbol", sym.into())], true).map(|_| ())
    }

    pub fn order_status(&self, sym: &str, id: i64) -> R<String> {
        let v = self.req("GET", "/fapi/v1/order", &[("symbol", sym.into()), ("orderId", id.to_string())], true)?;
        Ok(v["status"].as_str().unwrap_or("").to_string())
    }

    pub fn open_order_ids(&self, sym: &str) -> R<Vec<i64>> {
        let v = self.req("GET", "/fapi/v1/openOrders", &[("symbol", sym.into())], true)?;
        Ok(v.as_array().into_iter().flatten().filter_map(|o| o["orderId"].as_i64()).collect())
    }

    /// (실현손익 - 수수료 합, 마지막 체결가)
    pub fn realized_since(&self, sym: &str, start: i64) -> R<(f64, f64)> {
        let v = self.req("GET", "/fapi/v1/userTrades", &[("symbol", sym.into()), ("startTime", start.to_string()), ("limit", "1000".into())], true)?;
        let arr = v.as_array().cloned().unwrap_or_default();
        let pnl = arr.iter().map(|t| f(&t["realizedPnl"]) - f(&t["commission"])).sum();
        let last = arr.last().map(|t| f(&t["price"])).unwrap_or(0.0);
        Ok((pnl, last))
    }

    pub fn liquidated_symbols_since(&self, start: i64) -> R<Vec<String>> {
        let v = self.req("GET", "/fapi/v1/forceOrders", &[("startTime", start.to_string()), ("limit", "100".into())], true)?;
        Ok(v.as_array().into_iter().flatten().filter_map(|o| o["symbol"].as_str().map(String::from)).collect())
    }
}

impl Market for Futures {
    fn now_ms(&self) -> i64 {
        now_ms() + self.offset
    }

    fn perps(&mut self) -> Result<Vec<SymInfo>, String> {
        let v = self.req("GET", "/fapi/v1/exchangeInfo", &[], false).map_err(|e| e.to_string())?;
        let mut out = vec![];
        for s in v["symbols"].as_array().into_iter().flatten() {
            if s["contractType"] != "PERPETUAL" || s["quoteAsset"] != "USDT" || s["status"] != "TRADING" {
                continue;
            }
            let mut info = SymInfo { symbol: s["symbol"].as_str().unwrap_or("").into(), step: "1".into(), tick: "0.01".into(), min_qty: 0.0, min_notional: 5.0 };
            for fl in s["filters"].as_array().into_iter().flatten() {
                match fl["filterType"].as_str().unwrap_or("") {
                    "MARKET_LOT_SIZE" => info.step = fl["stepSize"].as_str().unwrap_or("1").into(),
                    "LOT_SIZE" => info.min_qty = f(&fl["minQty"]),
                    "PRICE_FILTER" => info.tick = fl["tickSize"].as_str().unwrap_or("0.01").into(),
                    "MIN_NOTIONAL" => info.min_notional = f(&fl["notional"]),
                    _ => {}
                }
            }
            out.push(info);
        }
        Ok(out)
    }

    fn quote_volumes(&mut self) -> Result<HashMap<String, f64>, String> {
        let v = self.req("GET", "/fapi/v1/ticker/24hr", &[], false).map_err(|e| e.to_string())?;
        Ok(v.as_array().into_iter().flatten().map(|t| (t["symbol"].as_str().unwrap_or("").to_string(), f(&t["quoteVolume"]))).collect())
    }

    fn prices(&mut self) -> Result<HashMap<String, f64>, String> {
        let v = self.req("GET", "/fapi/v1/ticker/price", &[], false).map_err(|e| e.to_string())?;
        Ok(v.as_array().into_iter().flatten().map(|t| (t["symbol"].as_str().unwrap_or("").to_string(), f(&t["price"]))).collect())
    }

    fn klines(&mut self, sym: &str, tf: &str, limit: usize) -> Result<Vec<Kline>, String> {
        let v = self
            .req("GET", "/fapi/v1/klines", &[("symbol", sym.into()), ("interval", tf.into()), ("limit", limit.min(1500).to_string())], false)
            .map_err(|e| e.to_string())?;
        Ok(v.as_array()
            .into_iter()
            .flatten()
            .map(|k| Kline { open_time: k[0].as_i64().unwrap_or(0), open: f(&k[1]), high: f(&k[2]), low: f(&k[3]), close: f(&k[4]), close_time: k[6].as_i64().unwrap_or(0) })
            .collect())
    }
}
