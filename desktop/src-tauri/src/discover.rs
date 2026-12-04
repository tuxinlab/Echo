// 本机 Echo 实例发现(T54): 桌面壳首次配置时, 用户机器上往往已经跑着一份自己启动的
// `python main.py`(带全部数据)。让用户手动去翻 config.yaml 抄令牌才能连上, 是纯粹的折磨 ——
// 这里主动扫 8317-8326, 把活着的实例连同候选令牌一起交给向导.
//
// 只做只读探测: TCP 连上 + GET /api/health, 不写任何东西.
use std::net::{SocketAddr, TcpStream};
use std::time::Duration;

use tauri::Manager;

#[derive(serde::Serialize, Clone)]
pub struct LocalInstance {
    pub port: u16,
    /// 免认证实例为空串; 需要令牌的实例填从磁盘找到的候选令牌(可能猜不中, 前端会再试)
    pub token: String,
    pub auth_required: bool,
    /// 该实例数据目录(从 config.yaml 的 storage.data_dir 读; 读不到留空)
    pub data_dir: String,
}

const PORTS: std::ops::RangeInclusive<u16> = 8317..=8326;

/// 极简 HTTP GET, 返回 (状态码, 响应体). 超时很短: 探测不能拖慢向导.
fn http_get(port: u16, path: &str, token: &str) -> Option<(u16, String)> {
    use std::io::{Read, Write};
    let addr = SocketAddr::from(([127, 0, 0, 1], port));
    let mut s = TcpStream::connect_timeout(&addr, Duration::from_millis(400)).ok()?;
    s.set_read_timeout(Some(Duration::from_millis(700))).ok()?;
    s.set_write_timeout(Some(Duration::from_millis(700))).ok()?;
    let auth = if token.is_empty() {
        String::new()
    } else {
        format!("Authorization: Bearer {token}\r\n")
    };
    let req = format!(
        "GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n{auth}Connection: close\r\n\r\n"
    );
    s.write_all(req.as_bytes()).ok()?;
    let mut buf = Vec::new();
    s.read_to_end(&mut buf).ok()?;
    let text = String::from_utf8_lossy(&buf);
    let status = text.split_whitespace().nth(1)?.parse().ok()?;
    let body = text.split_once("\r\n\r\n").map(|(_, b)| b.to_string()).unwrap_or_default();
    Some((status, body))
}

/// 候选令牌来源(按可信度排序):
/// 1. 壳自己管理的 sidecar 令牌(%LOCALAPPDATA%/<id>/echo-desktop.json)
/// 2. 用户配置目录里的 config.yaml(Roaming, 桌面实例)
/// 3. 项目根的 config.yaml(开发/源码运行场景)
fn candidate_tokens(app: &tauri::AppHandle) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    let mut push = |t: String| {
        let t = t.trim().to_string();
        if !t.is_empty() && !out.contains(&t) {
            out.push(t);
        }
    };
    // 1. 壳的 sidecar 令牌
    if let Ok(dir) = app.path().app_config_dir() {
        if let Ok(s) = std::fs::read_to_string(dir.join("echo-desktop.json")) {
            if let Ok(v) = serde_json::from_str::<serde_json::Value>(&s) {
                if let Some(t) = v.get("token").and_then(|x| x.as_str()) {
                    push(t.to_string());
                }
            }
        }
    }
    // 2/3. 各候选 config.yaml 里的 auth.tokens
    let mut cfgs: Vec<std::path::PathBuf> = Vec::new();
    if let Ok(dir) = app.path().app_config_dir() {
        cfgs.push(dir.join("config.yaml"));
    }
    // 开发场景: src-tauri/../../config.yaml(项目根)
    cfgs.push(std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../../config.yaml"));
    for p in cfgs {
        if let Ok(s) = std::fs::read_to_string(&p) {
            for t in parse_yaml_tokens(&s) {
                push(t);
            }
        }
    }
    out
}

/// 从 config.yaml 文本里抠 auth.tokens 列表(不引 YAML 库: 只有这一处需求).
/// 认这两种写法:
///   auth:\n  tokens:\n  - xxx\n  - yyy
///   auth:\n  tokens: [a, b]
fn parse_yaml_tokens(src: &str) -> Vec<String> {
    let mut out = Vec::new();
    let mut in_auth = false;
    let mut in_tokens = false;
    for line in src.lines() {
        let trimmed = line.trim_end();
        let indent = trimmed.len() - trimmed.trim_start().len();
        let body = trimmed.trim_start();
        if indent == 0 && !body.starts_with('#') {
            in_auth = body.starts_with("auth:");
            in_tokens = false;
            continue;
        }
        if !in_auth {
            continue;
        }
        if body.starts_with("tokens:") {
            in_tokens = true;
            // 行内数组写法
            if let Some(rest) = body.split_once('[').map(|(_, r)| r) {
                for item in rest.trim_end_matches(']').split(',') {
                    let v = item.trim().trim_matches('"').trim_matches('\'');
                    if !v.is_empty() {
                        out.push(v.to_string());
                    }
                }
            }
            continue;
        }
        if in_tokens {
            if let Some(rest) = body.strip_prefix("- ") {
                let v = rest.trim().trim_matches('"').trim_matches('\'');
                if !v.is_empty() {
                    out.push(v.to_string());
                }
            } else if !body.is_empty() && !body.starts_with('#') {
                in_tokens = false;   // tokens 段结束
            }
        }
    }
    out
}

/// 读某个实例的配置来拿数据目录(需要令牌; 拿不到就返回空串)
fn instance_data_dir(port: u16, token: &str) -> String {
    let Some((200, body)) = http_get(port, "/api/config", token) else { return String::new() };
    serde_json::from_str::<serde_json::Value>(&body)
        .ok()
        .and_then(|v| v.get("storage").and_then(|s| s.get("data_dir")).and_then(|d| d.as_str()).map(|s| s.to_string()))
        .unwrap_or_default()
}

/// 探测本机在跑的 Echo 实例(端口 8317-8326)。
/// 每个端口先不带令牌探一次: 200 = 免认证实例; 401 = 需要令牌, 用候选令牌逐个试.
#[tauri::command]
pub async fn discover_local_instances(app: tauri::AppHandle) -> Vec<LocalInstance> {
    tauri::async_runtime::spawn_blocking(move || {
        let tokens = candidate_tokens(&app);
        let mut found = Vec::new();
        for port in PORTS {
            let Some((status, _)) = http_get(port, "/api/health", "") else { continue };
            if status == 200 {
                found.push(LocalInstance {
                    port,
                    token: String::new(),
                    auth_required: false,
                    data_dir: instance_data_dir(port, ""),
                });
                continue;
            }
            if status != 401 {
                continue;   // 端口被别的程序占着
            }
            // 需要令牌: 逐个候选试, 命中即记下
            for tok in &tokens {
                if let Some((200, _)) = http_get(port, "/api/health", tok) {
                    found.push(LocalInstance {
                        port,
                        token: tok.clone(),
                        auth_required: true,
                        data_dir: instance_data_dir(port, tok),
                    });
                    break;
                }
            }
            // 全部候选都不对: 仍然报告这个实例存在(只是没令牌), 前端提示用户手填
            if !found.iter().any(|i| i.port == port) {
                found.push(LocalInstance {
                    port,
                    token: String::new(),
                    auth_required: true,
                    data_dir: String::new(),
                });
            }
        }
        found
    })
    .await
    .unwrap_or_default()
}

/// 当前内置后端(壳管理的 sidecar)是否已经有数据: 看它配置目录里有没有 echo.db。
/// 用于内置后端启动前提示"本机已有数据, 要不要改用现有实例"。
#[tauri::command]
pub fn builtin_has_data(app: tauri::AppHandle) -> bool {
    let Ok(dir) = app.path().app_config_dir() else { return false };
    dir.join("data").join("echo.db").exists() || dir.join("echo.db").exists()
}

#[cfg(test)]
mod tests {
    use super::parse_yaml_tokens;

    #[test]
    fn 解析块状_tokens() {
        let src = "auth:\n  tokens:\n  - abc\n  - \"def\"\npersona:\n  name: x\n";
        assert_eq!(parse_yaml_tokens(src), vec!["abc", "def"]);
    }

    #[test]
    fn 解析行内_tokens() {
        let src = "auth:\n  tokens: [a1, 'b2']\n";
        assert_eq!(parse_yaml_tokens(src), vec!["a1", "b2"]);
    }

    #[test]
    fn 无_tokens_段返回空() {
        assert!(parse_yaml_tokens("llm:\n  model: x\n").is_empty());
        assert!(parse_yaml_tokens("auth:\n  enabled: true\n").is_empty());
    }

    #[test]
    fn tokens_段结束不误读后续列表() {
        let src = "auth:\n  tokens:\n  - a\nother:\n- should_not_appear\n";
        assert_eq!(parse_yaml_tokens(src), vec!["a"]);
    }
}
