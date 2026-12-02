// ---------- 内置后端 sidecar(可选): 随桌面壳启停, 数据/配置在系统配置目录 ----------
//
// 模式由前端首启向导选择并持久化(echo_backend_mode): "local" 时前端每个启动流程
// 调 backend_spawn; 换成 remote 后可调 backend_stop 收掉子进程。
// 壳退出(RunEvent::Exit, 托盘「退出」或系统关机)时统一杀子进程 —— 主窗关到托盘
// 不算退出, 后端继续活着, 主动提醒才不会断。

use std::sync::Mutex;

use tauri::{AppHandle, Manager, State};

#[derive(serde::Serialize, Clone)]
pub struct BackendInfo {
    pub port: u16,
    pub token: String,
}

pub struct BackendProc(pub Mutex<Option<(std::process::Child, BackendInfo)>>);

fn sidecar_exe() -> Option<std::path::PathBuf> {
    const NAME: &str = if cfg!(windows) { "echo-backend.exe" } else { "echo-backend" };
    let mut cands: Vec<std::path::PathBuf> = Vec::new();
    // 生产: 与壳同目录(NSIS 安装根); 开发: src-tauri/binaries/(build_backend.py 产出)
    if let Some(dir) = std::env::current_exe().ok().and_then(|p| p.parent().map(|d| d.to_path_buf())) {
        cands.push(dir.join(NAME));
    }
    if cfg!(debug_assertions) {
        cands.push(
            std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
                .join("binaries")
                .join(NAME),
        );
    }
    cands.into_iter().find(|p| p.exists())
}

/// 模式/令牌持久化: %APPDATA%/<identifier>/echo-desktop.json
fn mode_file(app: &AppHandle) -> Option<std::path::PathBuf> {
    app.path().app_config_dir().ok().map(|d| d.join("echo-desktop.json"))
}

fn read_mode(app: &AppHandle) -> serde_json::Value {
    mode_file(app)
        .and_then(|p| std::fs::read_to_string(p).ok())
        .and_then(|s| serde_json::from_str(&s).ok())
        .unwrap_or(serde_json::json!({}))
}

fn write_mode(app: &AppHandle, v: &serde_json::Value) {
    if let Some(p) = mode_file(app) {
        if let Some(dir) = p.parent() {
            let _ = std::fs::create_dir_all(dir);
        }
        let _ = std::fs::write(p, serde_json::to_string_pretty(v).unwrap_or_default());
    }
}

/// 令牌首启生成一次, 此后从模式文件读取(重启不变, 其他端可复用).
fn token_of(app: &AppHandle) -> String {
    let mut v = read_mode(app);
    if let Some(t) = v.get("token").and_then(|x| x.as_str()) {
        if !t.is_empty() {
            return t.to_string();
        }
    }
    let t = uuid::Uuid::new_v4().to_string();
    v["token"] = serde_json::json!(t);
    write_mode(app, &v);
    t
}

/// 极简 HTTP 探测: 连上 127.0.0.1:port 打一个带令牌的 GET /api/health, 看到 200 即就绪.
fn backend_probe(port: u16, token: &str) -> bool {
    use std::io::{Read, Write};
    if let Ok(mut s) = std::net::TcpStream::connect(("127.0.0.1", port)) {
        let _ = s.set_read_timeout(Some(std::time::Duration::from_millis(800)));
        let req = format!(
            "GET /api/health HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\
             Authorization: Bearer {token}\r\nConnection: close\r\n\r\n"
        );
        if s.write_all(req.as_bytes()).is_ok() {
            let mut buf = Vec::new();
            if s.read_to_end(&mut buf).is_ok() {
                return String::from_utf8_lossy(&buf).contains(" 200 ");
            }
        }
    }
    false
}

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000; // 后台子进程不闪控制台窗

fn backend_spawn_blocking(app: AppHandle, proc: &State<'_, BackendProc>) -> Result<BackendInfo, String> {
    let mut guard = proc.0.lock().unwrap();
    // 幂等: 已在跑就直接返回(前端刷新/重连不会重复拉起)
    if let Some((child, info)) = guard.as_mut() {
        if child.try_wait().ok().flatten().is_none() {
            return Ok(info.clone());
        }
    }
    let exe = sidecar_exe()
        .ok_or("未找到内置后端 (echo-backend.exe), 请改用「自定义后端地址」模式")?;
    let cfg_dir = app.path().app_config_dir().map_err(|e| e.to_string())?;
    std::fs::create_dir_all(&cfg_dir).map_err(|e| e.to_string())?;
    let cfg_path = cfg_dir.join("config.yaml");
    let token = token_of(&app);

    let mut last_err = String::from("未尝试任何端口");
    for port in 8317..8327u16 {
        // 端口被别的程序占住时后端自己会退出, 换下一个端口重试
        let mut cmd = std::process::Command::new(&exe);
        cmd.args([
            "--config",
            cfg_path.to_string_lossy().as_ref(),
            "--port",
            &port.to_string(),
            "--token",
            &token,
        ])
        .current_dir(&cfg_dir); // 相对 data_dir 就落在配置目录旁, 备份=拷目录依旧成立
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            cmd.creation_flags(CREATE_NO_WINDOW);
        }
        let mut child = match cmd.spawn() {
            Ok(c) => c,
            Err(e) => {
                last_err = e.to_string();
                continue;
            }
        };
        // 就绪等待: 最长 ~20s, 每 200ms 探一次; 子进程先退(端口占用/启动失败)就换端口
        for _ in 0..100 {
            match child.try_wait() {
                Ok(Some(_)) => {
                    last_err = format!("后端在端口 {port} 启动即退出(端口可能被占用)");
                    break;
                }
                Ok(None) => {}
                Err(e) => {
                    last_err = e.to_string();
                    break;
                }
            }
            if backend_probe(port, &token) {
                let info = BackendInfo { port, token };
                *guard = Some((child, info.clone()));
                return Ok(info);
            }
            std::thread::sleep(std::time::Duration::from_millis(200));
        }
        let _ = child.kill();
        let _ = child.wait();
    }
    Err(format!("内置后端启动失败: {last_err}"))
}

#[tauri::command]
pub async fn backend_spawn(app: AppHandle) -> Result<BackendInfo, String> {
    // 阻塞轮询放线程池, 别冻住 UI 线程; State 生命周期不满足 'static, 闭包内再取
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<BackendProc>();
        backend_spawn_blocking(app.clone(), &state)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub fn backend_stop(proc: State<BackendProc>) {
    if let Some((child, _)) = proc.0.lock().unwrap().as_mut() {
        let _ = child.kill();
        let _ = child.wait();
    }
    *proc.0.lock().unwrap() = None;
}
