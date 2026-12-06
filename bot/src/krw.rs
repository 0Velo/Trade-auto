//! 원화 환산 환율. 업비트 USDT 원화 시세(김프 포함) 또는 일반 달러 환율.
use std::time::Duration;

/// source: "upbit" | "fx". 실패하면 None
pub fn fetch(source: &str) -> Option<f64> {
    let agent = ureq::AgentBuilder::new().timeout(Duration::from_secs(8)).build();
    match source {
        "upbit" => {
            let v: serde_json::Value = agent.get("https://api.upbit.com/v1/ticker?markets=KRW-USDT").call().ok()?.into_json().ok()?;
            v[0]["trade_price"].as_f64().filter(|x| *x > 100.0)
        }
        "fx" => {
            let v: serde_json::Value = agent.get("https://open.er-api.com/v6/latest/USD").call().ok()?.into_json().ok()?;
            v["rates"]["KRW"].as_f64().filter(|x| *x > 100.0)
        }
        _ => None,
    }
}

/// 1,234,567원 형태
pub fn won(usdt: f64, rate: f64) -> String {
    let w = (usdt * rate).round() as i64;
    let s = w.abs().to_string();
    let mut out = String::new();
    for (i, c) in s.chars().enumerate() {
        if i > 0 && (s.len() - i) % 3 == 0 {
            out.push(',');
        }
        out.push(c);
    }
    format!("{}{}원", if w < 0 { "-" } else { "" }, out)
}

#[cfg(test)]
mod tests {
    #[test]
    fn won_fmt() {
        assert_eq!(super::won(1.5, 1400.0), "2,100원");
        assert_eq!(super::won(-1234.5, 1000.0), "-1,234,500원");
    }
}
