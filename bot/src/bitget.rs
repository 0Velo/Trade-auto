//! 비트겟 v2 USDT 선물 (productType=USDT-FUTURES). 서명은 공식 SDK(v3-bitget-api-sdk) 와 같음:
//! sign = Base64(HMAC_SHA256(timestamp(ms) + METHOD + requestPath(+?쿼리) + body)), 헤더 ACCESS-KEY/SIGN/TIMESTAMP/PASSPHRASE
//! 데모 트레이딩은 공식 SDK 에 방법이 없어 지원 안 함 (페이퍼 → 소액 실전).
use std::collections::HashMap;

use serde_json::{json, Value};

use crate::binance::now_ms;
use crate::config::tf_ms;
use crate::exchange::{self, err, num, sval, ApiErr, CloseInfo, ExPos, Exchange, R};
use crate::keystore::Creds;
use crate::market::{Kline, Market, SymInfo};

const BASE: &str = "https://api.bitget.com";
const PT: &str = "USDT-FUTURES";

pub struct Bitget {
    c: Creds,
    agent: ureq::Agent,
    offset: i64,
}

fn check(v: Value) -> R<Value> {
    let code = sval(&v["code"]);
    if code != "00000" {
        return Err(ApiErr { code: code.parse().unwrap_or(-1), msg: sval(&v["msg"]) });
    }
    Ok(v)
}

impl Bitget {
    pub fn new(creds: Option<Creds>) -> Bitget {
        Bitget { c: creds.unwrap_or_default(), agent: exchange::agent(), offset: 0 }
    }

    fn qs(q: &[(&str, String)]) -> String {
        let s = q.iter().filter(|(_, v)| !v.is_empty()).map(|(k, v)| format!("{k}={v}")).collect::<Vec<_>>().join("&");
        if s.is_empty() { s } else { format!("?{s}") }
    }

    fn public(&self, path: &str, q: &[(&str, String)]) -> R<Value> {
        let (_, v) = exchange::send(&self.agent, "GET", &format!("{BASE}{path}{}", Self::qs(q)), &[], None)?;
        check(v)
    }

    fn private(&self, method: &str, path: &str, q: &[(&str, String)], body: Option<Value>) -> R<Value> {
        if !self.has_keys() {
            return Err(err("API 키가 없어요 (대시보드 → 설정 → API 키)"));
        }
        let ts = (now_ms() + self.offset).to_string();
        let req_path = format!("{path}{}", Self::qs(q));
        let body_s = body.map(|b| b.to_string());
        let sign = exchange::b64(&exchange::hmac_sha256(&self.c.secret, &format!("{ts}{method}{req_path}{}", body_s.clone().unwrap_or_default())));
        let headers = vec![
            ("ACCESS-KEY".to_string(), self.c.key.clone()),
            ("ACCESS-SIGN".to_string(), sign),
            ("ACCESS-TIMESTAMP".to_string(), ts),
            ("ACCESS-PASSPHRASE".to_string(), self.c.passphrase.clone()),
            ("locale".to_string(), "en-US".to_string()),
        ];
        let (_, v) = exchange::send(&self.agent, method, &format!("{BASE}{req_path}"), &headers, body_s.as_deref())?;
        check(v)
    }

    fn detail(&self, sym: &str, id: &str) -> R<Value> {
        let v = self.private("GET", "/api/v2/mix/order/detail", &[("symbol", sym.into()), ("productType", PT.into()), ("orderId", id.into())], None)?;
        Ok(v["data"].clone())
    }

    fn place(&self, body: Value) -> R<String> {
        let v = self.private("POST", "/api/v2/mix/order/place-order", &[], Some(body))?;
        Ok(sval(&v["data"]["orderId"]))
    }
}

impl Exchange for Bitget {
    fn name(&self) -> &'static str {
        "bitget"
    }
    fn has_keys(&self) -> bool {
        !self.c.key.is_empty() && !self.c.secret.is_empty() && !self.c.passphrase.is_empty()
    }
    fn sync_time(&mut self) -> R<()> {
        let v = self.public("/api/v2/public/time", &[])?;
        self.offset = num(&v["data"]["serverTime"]) as i64 - now_ms();
        Ok(())
    }
    fn balance_usdt(&self) -> R<f64> {
        let v = self.private("GET", "/api/v2/mix/account/accounts", &[("productType", PT.into())], None)?;
        let a = v["data"].as_array().into_iter().flatten().find(|a| a["marginCoin"] == "USDT").cloned().unwrap_or(Value::Null);
        Ok(if a["isolatedMaxAvailable"].is_null() { num(&a["available"]) } else { num(&a["isolatedMaxAvailable"]) })
    }
    fn positions(&self) -> R<HashMap<String, ExPos>> {
        let v = self.private("GET", "/api/v2/mix/position/all-position", &[("productType", PT.into()), ("marginCoin", "USDT".into())], None)?;
        let mut out = HashMap::new();
        for p in v["data"].as_array().into_iter().flatten() {
            let total = num(&p["total"]);
            if total > 0.0 {
                out.insert(
                    sval(&p["symbol"]),
                    ExPos { side: if p["holdSide"] == "short" { -1 } else { 1 }, qty: total, mark: num(&p["markPrice"]), liq: num(&p["liquidationPrice"]) },
                );
            }
        }
        Ok(out)
    }
    fn prepare(&self, sym: &str, lev: u32) -> R<u32> {
        // 격리로 바꾸기 (이미 격리면 오류가 나도 무시하고 진행. 주문에 marginMode=isolated 를 넣으므로 안 맞으면 주문이 거부됨)
        let _ = self.private("POST", "/api/v2/mix/account/set-margin-mode", &[], Some(json!({ "symbol": sym, "productType": PT, "marginCoin": "USDT", "marginMode": "isolated" })));
        let v = self.private("POST", "/api/v2/mix/account/set-leverage", &[], Some(json!({ "symbol": sym, "productType": PT, "marginCoin": "USDT", "leverage": lev.to_string() })))?;
        let d = &v["data"];
        let got = if d["longLeverage"].is_null() { num(&d["crossMarginLeverage"]) } else { num(&d["longLeverage"]) };
        Ok(if got > 0.0 { got as u32 } else { lev })
    }
    fn market(&self, sym: &str, side: i32, qty: &str, reduce_only: bool) -> R<(f64, f64)> {
        let id = self.place(json!({ "symbol": sym, "productType": PT, "marginMode": "isolated", "marginCoin": "USDT", "size": qty,
                                    "side": if side > 0 { "buy" } else { "sell" }, "orderType": "market", "reduceOnly": if reduce_only { "YES" } else { "NO" } }))?;
        for _ in 0..10 {
            std::thread::sleep(std::time::Duration::from_millis(300));
            let o = self.detail(sym, &id)?;
            let st = sval(&o["state"]);
            if st == "filled" || st == "canceled" {
                return Ok((num(&o["baseVolume"]), num(&o["priceAvg"])));
            }
        }
        Err(err(format!("{sym} 시장가 주문 {id} 체결 확인 안 됨 (거래소에서 직접 확인하세요)")))
    }
    fn limit_reduce(&self, sym: &str, side: i32, qty: &str, price: &str) -> R<String> {
        self.place(json!({ "symbol": sym, "productType": PT, "marginMode": "isolated", "marginCoin": "USDT", "size": qty, "price": price,
                           "side": if side > 0 { "sell" } else { "buy" }, "orderType": "limit", "force": "gtc", "reduceOnly": "YES" }))
    }
    fn cancel_all(&self, sym: &str) -> R<()> {
        let ids = self.open_order_ids(sym)?;
        if ids.is_empty() {
            return Ok(());
        }
        let list: Vec<Value> = ids.iter().map(|id| json!({ "orderId": id })).collect();
        self.private("POST", "/api/v2/mix/order/batch-cancel-orders", &[], Some(json!({ "symbol": sym, "productType": PT, "marginCoin": "USDT", "orderIdList": list })))
            .map(|_| ())
    }
    fn order_filled(&self, sym: &str, id: &str) -> R<bool> {
        Ok(self.detail(sym, id)?["state"] == "filled")
    }
    fn open_order_ids(&self, sym: &str) -> R<Vec<String>> {
        let v = self.private("GET", "/api/v2/mix/order/orders-pending", &[("productType", PT.into()), ("symbol", sym.into())], None)?;
        Ok(v["data"]["entrustedList"].as_array().into_iter().flatten().map(|o| sval(&o["orderId"])).collect())
    }
    fn close_info(&self, sym: &str, since: i64) -> R<CloseInfo> {
        let v = self.private("GET", "/api/v2/mix/position/history-position", &[("productType", PT.into()), ("symbol", sym.into()), ("startTime", since.to_string())], None)?;
        let rows: Vec<Value> = v["data"]["list"].as_array().cloned().unwrap_or_default();
        let pnl = rows.iter().map(|r| if r["netProfit"].is_null() { num(&r["pnl"]) } else { num(&r["netProfit"]) }).sum();
        let exit = rows.first().map(|r| num(&r["closeAvgPrice"])).unwrap_or(0.0);
        Ok(CloseInfo { pnl, exit, liquidated: false }) // 강제청산 여부는 손익 크기로 판단 (broker)
    }
}

impl Market for Bitget {
    fn now_ms(&self) -> i64 {
        now_ms() + self.offset
    }
    fn perps(&mut self) -> Result<Vec<SymInfo>, String> {
        let v = self.public("/api/v2/mix/market/contracts", &[("productType", PT.into())]).map_err(|e| e.to_string())?;
        Ok(v["data"]
            .as_array()
            .into_iter()
            .flatten()
            .filter(|s| s["symbolStatus"] == "normal" && s["quoteCoin"] == "USDT" && (s["symbolType"].is_null() || s["symbolType"] == "perpetual"))
            .map(|s| {
                let place: i32 = sval(&s["pricePlace"]).parse().unwrap_or(2);
                let end: f64 = num(&s["priceEndStep"]).max(1.0);
                SymInfo {
                    symbol: sval(&s["symbol"]),
                    step: sval(&s["sizeMultiplier"]),
                    tick: exchange::fmt_step(end / 10f64.powi(place)),
                    min_qty: num(&s["minTradeNum"]),
                    min_notional: num(&s["minTradeUSDT"]).max(5.0),
                }
            })
            .collect())
    }
    fn quote_volumes(&mut self) -> Result<HashMap<String, f64>, String> {
        let v = self.public("/api/v2/mix/market/tickers", &[("productType", PT.into())]).map_err(|e| e.to_string())?;
        Ok(v["data"].as_array().into_iter().flatten().map(|t| (sval(&t["symbol"]), num(&t["quoteVolume"]))).collect())
    }
    fn prices(&mut self) -> Result<HashMap<String, f64>, String> {
        let v = self.public("/api/v2/mix/market/tickers", &[("productType", PT.into())]).map_err(|e| e.to_string())?;
        Ok(v["data"].as_array().into_iter().flatten().map(|t| (sval(&t["symbol"]), num(&t["lastPr"]))).collect())
    }
    fn klines(&mut self, sym: &str, tf: &str, limit: usize) -> Result<Vec<Kline>, String> {
        let step = tf_ms(tf);
        let v = self
            .public("/api/v2/mix/market/candles", &[("symbol", sym.into()), ("productType", PT.into()), ("granularity", exchange::tf_upper_h(tf)), ("limit", limit.min(1000).to_string())])
            .map_err(|e| e.to_string())?;
        let mut ks: Vec<Kline> = v["data"]
            .as_array()
            .into_iter()
            .flatten()
            .map(|k| {
                let t = num(&k[0]) as i64;
                Kline { open_time: t, open: num(&k[1]), high: num(&k[2]), low: num(&k[3]), close: num(&k[4]), close_time: t + step - 1, volume: num(&k[5]) }
            })
            .collect();
        ks.sort_by_key(|k| k.open_time);
        Ok(ks)
    }
}
