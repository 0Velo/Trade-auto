//! 바이낸스 USDT-M 선물.
use std::collections::HashMap;
use std::time::{SystemTime, UNIX_EPOCH};

use serde_json::Value;

use crate::exchange::{self, err, num, ApiErr, CloseInfo, ExPos, Exchange, R};
use crate::keystore::Creds;
use crate::market::{Kline, Market, SymInfo};

pub const LIVE: &str = "https://fapi.binance.com";
pub const DEMO: &str = "https://demo-fapi.binance.com";

pub fn now_ms() -> i64 {
    SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_millis() as i64
}

pub struct Futures {
    base: String,
    c: Creds,
    agent: ureq::Agent,
    offset: i64,
}

impl Futures {
    pub fn new(base: &str, creds: Option<Creds>) -> Futures {
        Futures { base: base.trim_end_matches('/').to_string(), c: creds.unwrap_or_default(), agent: exchange::agent(), offset: 0 }
    }

    fn req(&self, method: &str, path: &str, params: &[(&str, String)], signed: bool) -> R<Value> {
        let mut q: Vec<(String, String)> = params.iter().map(|(k, v)| (k.to_string(), v.clone())).collect();
        let mut headers = vec![];
        if signed {
            if !self.has_keys() {
                return Err(err("API 키가 없어요 (대시보드 → 설정 → API 키)"));
            }
            q.push(("timestamp".into(), (now_ms() + self.offset).to_string()));
            q.push(("recvWindow".into(), "5000".into()));
            headers.push(("X-MBX-APIKEY".to_string(), self.c.key.clone()));
        }
        let mut qs = q.iter().map(|(k, v)| format!("{k}={v}")).collect::<Vec<_>>().join("&");
        if signed {
            qs.push_str(&format!("&signature={}", hex::encode(exchange::hmac_sha256(&self.c.secret, &qs))));
        }
        let url = if qs.is_empty() { format!("{}{}", self.base, path) } else { format!("{}{}?{}", self.base, path, qs) };
        let (st, v) = exchange::send(&self.agent, method, &url, &headers, None)?;
        if st >= 400 {
            return Err(ApiErr { code: v["code"].as_i64().unwrap_or(st as i64), msg: v["msg"].as_str().unwrap_or("").to_string() });
        }
        Ok(v)
    }
}

impl Futures {
    /// 기간 지정 봉 (대시보드 백테스트용, 공개 API)
    pub fn klines_range(&self, sym: &str, tf: &str, start: i64, end: i64) -> R<Vec<Kline>> {
        let step = crate::config::tf_ms(tf);
        let mut out: Vec<Kline> = vec![];
        let mut t = start;
        while t < end {
            let v = self.req("GET", "/fapi/v1/klines", &[("symbol", sym.into()), ("interval", tf.into()), ("startTime", t.to_string()), ("endTime", end.to_string()), ("limit", "1500".into())], false)?;
            let rows = v.as_array().cloned().unwrap_or_default();
            if rows.is_empty() {
                break;
            }
            for k in &rows {
                out.push(Kline { open_time: k[0].as_i64().unwrap_or(0), open: num(&k[1]), high: num(&k[2]), low: num(&k[3]), close: num(&k[4]), close_time: k[6].as_i64().unwrap_or(0), volume: num(&k[5]) });
            }
            let last = out.last().unwrap().open_time;
            if rows.len() < 1500 {
                break;
            }
            t = last + step;
            std::thread::sleep(std::time::Duration::from_millis(150)); // 요청 한도 여유
        }
        Ok(out)
    }
}

impl Exchange for Futures {
    fn name(&self) -> &'static str {
        "binance"
    }
    fn has_keys(&self) -> bool {
        !self.c.key.is_empty() && !self.c.secret.is_empty()
    }
    fn sync_time(&mut self) -> R<()> {
        let v = self.req("GET", "/fapi/v1/time", &[], false)?;
        self.offset = v["serverTime"].as_i64().unwrap_or(0) - now_ms();
        Ok(())
    }
    fn balance_usdt(&self) -> R<f64> {
        let v = self.req("GET", "/fapi/v2/balance", &[], true)?;
        Ok(v.as_array().into_iter().flatten().find(|b| b["asset"] == "USDT").map(|b| num(&b["availableBalance"])).unwrap_or(0.0))
    }
    fn positions(&self) -> R<HashMap<String, ExPos>> {
        let v = self.req("GET", "/fapi/v2/positionRisk", &[], true)?;
        let mut out = HashMap::new();
        for p in v.as_array().into_iter().flatten() {
            let amt = num(&p["positionAmt"]);
            if amt != 0.0 {
                out.insert(
                    p["symbol"].as_str().unwrap_or("").to_string(),
                    ExPos { side: if amt > 0.0 { 1 } else { -1 }, qty: amt.abs(), mark: num(&p["markPrice"]), liq: num(&p["liquidationPrice"]) },
                );
            }
        }
        Ok(out)
    }
    fn prepare(&self, sym: &str, lev: u32) -> R<u32> {
        match self.req("POST", "/fapi/v1/marginType", &[("symbol", sym.into()), ("marginType", "ISOLATED".into())], true) {
            Err(e) if e.code == -4046 => {} // 이미 격리
            Err(e) => return Err(e),
            Ok(_) => {}
        }
        let v = self.req("POST", "/fapi/v1/leverage", &[("symbol", sym.into()), ("leverage", lev.to_string())], true)?;
        Ok(v["leverage"].as_u64().unwrap_or(0) as u32)
    }
    fn market(&self, sym: &str, side: i32, qty: &str, reduce_only: bool) -> R<(f64, f64)> {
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
        Ok((num(&v["executedQty"]), num(&v["avgPrice"])))
    }
    fn limit_reduce(&self, sym: &str, side: i32, qty: &str, price: &str) -> R<String> {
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
        Ok(exchange::sval(&v["orderId"]))
    }
    fn cancel_all(&self, sym: &str) -> R<()> {
        self.req("DELETE", "/fapi/v1/allOpenOrders", &[("symbol", sym.into())], true).map(|_| ())
    }
    fn order_filled(&self, sym: &str, id: &str) -> R<bool> {
        let v = self.req("GET", "/fapi/v1/order", &[("symbol", sym.into()), ("orderId", id.into())], true)?;
        Ok(v["status"] == "FILLED")
    }
    fn open_order_ids(&self, sym: &str) -> R<Vec<String>> {
        let v = self.req("GET", "/fapi/v1/openOrders", &[("symbol", sym.into())], true)?;
        Ok(v.as_array().into_iter().flatten().map(|o| exchange::sval(&o["orderId"])).collect())
    }
    fn close_info(&self, sym: &str, since: i64) -> R<CloseInfo> {
        let v = self.req("GET", "/fapi/v1/userTrades", &[("symbol", sym.into()), ("startTime", since.to_string()), ("limit", "1000".into())], true)?;
        let arr = v.as_array().cloned().unwrap_or_default();
        let pnl = arr.iter().map(|t| num(&t["realizedPnl"]) - num(&t["commission"])).sum();
        let exit = arr.last().map(|t| num(&t["price"])).unwrap_or(0.0);
        let liq = self
            .req("GET", "/fapi/v1/forceOrders", &[("symbol", sym.into()), ("startTime", since.to_string()), ("limit", "10".into())], true)
            .map(|v| v.as_array().map(|a| !a.is_empty()).unwrap_or(false))
            .unwrap_or(false);
        Ok(CloseInfo { pnl, exit, liquidated: liq })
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
                    "LOT_SIZE" => info.min_qty = num(&fl["minQty"]),
                    "PRICE_FILTER" => info.tick = fl["tickSize"].as_str().unwrap_or("0.01").into(),
                    "MIN_NOTIONAL" => info.min_notional = num(&fl["notional"]),
                    _ => {}
                }
            }
            out.push(info);
        }
        Ok(out)
    }
    fn quote_volumes(&mut self) -> Result<HashMap<String, f64>, String> {
        let v = self.req("GET", "/fapi/v1/ticker/24hr", &[], false).map_err(|e| e.to_string())?;
        Ok(v.as_array().into_iter().flatten().map(|t| (t["symbol"].as_str().unwrap_or("").to_string(), num(&t["quoteVolume"]))).collect())
    }
    fn prices(&mut self) -> Result<HashMap<String, f64>, String> {
        let v = self.req("GET", "/fapi/v1/ticker/price", &[], false).map_err(|e| e.to_string())?;
        Ok(v.as_array().into_iter().flatten().map(|t| (t["symbol"].as_str().unwrap_or("").to_string(), num(&t["price"]))).collect())
    }
    fn klines(&mut self, sym: &str, tf: &str, limit: usize) -> Result<Vec<Kline>, String> {
        let v = self
            .req("GET", "/fapi/v1/klines", &[("symbol", sym.into()), ("interval", tf.into()), ("limit", limit.min(1500).to_string())], false)
            .map_err(|e| e.to_string())?;
        Ok(v.as_array()
            .into_iter()
            .flatten()
            .map(|k| Kline { open_time: k[0].as_i64().unwrap_or(0), open: num(&k[1]), high: num(&k[2]), low: num(&k[3]), close: num(&k[4]), close_time: k[6].as_i64().unwrap_or(0), volume: num(&k[5]) })
            .collect())
    }
}
