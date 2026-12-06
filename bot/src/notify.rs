//! 알림: 텔레그램 · 디스코드. 주소/토큰은 암호화 키 파일(keystore)에 저장.
//! 보내는 건 별도 스레드 → 알림 서버가 느려도 봇은 안 멈춤.
use std::time::Duration;

use crate::keystore;

#[derive(Clone, Default)]
pub struct Notifier {
    pub discord: String,
    pub tg_token: String,
    pub tg_chat: String,
}

impl Notifier {
    /// 키 파일 + (예전 방식) 환경변수에서 읽기
    pub fn load(discord_env: &str) -> Notifier {
        let mut n = Notifier::default();
        if let Some((c, _)) = keystore::load("discord") {
            n.discord = c.key;
        } else if !discord_env.is_empty() {
            n.discord = std::env::var(discord_env).unwrap_or_default();
        }
        if let Some((c, _)) = keystore::load("telegram") {
            n.tg_token = c.key;
            n.tg_chat = c.secret;
        }
        n
    }

    pub fn active(&self) -> bool {
        !self.discord.is_empty() || (!self.tg_token.is_empty() && !self.tg_chat.is_empty())
    }

    /// 보내고 바로 돌아옴
    pub fn send(&self, text: &str) {
        if !self.active() {
            return;
        }
        let n = self.clone();
        let text = text.to_string();
        std::thread::spawn(move || {
            let _ = n.send_blocking(&text);
        });
    }

    /// 보내고 결과 확인 (설정 화면 '테스트' 버튼용)
    pub fn send_blocking(&self, text: &str) -> Result<(), String> {
        let agent = ureq::AgentBuilder::new().timeout(Duration::from_secs(10)).build();
        let mut errs = vec![];
        let mut sent = false;
        if !self.discord.is_empty() {
            match agent.post(&self.discord).send_json(serde_json::json!({ "content": text })) {
                Ok(_) => sent = true,
                Err(e) => errs.push(format!("디스코드: {e}")),
            }
        }
        if !self.tg_token.is_empty() && !self.tg_chat.is_empty() {
            let url = format!("https://api.telegram.org/bot{}/sendMessage", self.tg_token);
            match agent.post(&url).send_json(serde_json::json!({ "chat_id": self.tg_chat, "text": text })) {
                Ok(_) => sent = true,
                Err(e) => errs.push(format!("텔레그램: {}", e.to_string().replace(&self.tg_token, "***"))),
            }
        }
        if !sent && errs.is_empty() {
            return Err("알림 주소가 없어요".into());
        }
        if errs.is_empty() { Ok(()) } else { Err(errs.join(" / ")) }
    }
}

pub fn valid_discord(url: &str) -> bool {
    (url.starts_with("https://discord.com/api/webhooks/") || url.starts_with("https://discordapp.com/api/webhooks/")) && url.len() < 300 && !url.contains(char::is_whitespace)
}
