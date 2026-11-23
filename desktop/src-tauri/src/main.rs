// Echo 桌面壳: 双模式(普通窗口/桌宠) + 托盘 + 关窗到托盘 + 单实例 + 原生通知.
// 业务全部在后端与 web 页面, 本壳零业务逻辑.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::sync::Mutex;

use tauri::{
    menu::{Menu, MenuItem},
    tray::TrayIconBuilder,
    AppHandle, Emitter, Manager, State,
};

fn show_main(app: &AppHandle) {
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.show();
        let _ = w.unminimize();
        let _ = w.set_focus();
    }
}

/// 桌宠窗口显隐: 只动宠物窗, 主会话框不跟随(两者各开各的).
/// 变化广播给主窗 —— 设置页的「显示/关闭宠物」按钮文案要跟着变(托盘/右键改的也算)。
fn set_pet_visible(app: &AppHandle, on: bool) {
    if let Some(pet) = app.get_webview_window("pet") {
        let _ = if on { pet.show() } else { pet.hide() };
    }
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.emit("pet-visibility", on);
    }
}

/// 智能点击穿透: 光标不在形象/待办卡/气泡/操作条区域时, 窗口对鼠标穿透.
/// 150ms 轮询全局光标位置, 对照页面交互区(逻辑坐标)判定.
fn spawn_pet_hit_test(app: AppHandle) {
    std::thread::spawn(move || {
        let mut last_inside = true;
        // 交互区 (x, y, w, h), 逻辑像素, 窗口 300x420, 与 pet.css 对齐
        // 形象与操作条(竖排在形象左侧)合并为一个大区, 光标在两者间移动不丢焦/不闪烁
        let zones: [(f64, f64, f64, f64); 3] = [
            (118.0, 292.0, 176.0, 128.0), // 形象(x166-294) + 竖排操作条(x126-158)
            (74.0, 30.0, 218.0, 260.0),   // 待办卡
            (40.0, 32.0, 240.0, 120.0),   // 气泡
        ];
        loop {
            std::thread::sleep(std::time::Duration::from_millis(150));
            let Some(pet) = app.get_webview_window("pet") else { continue };
            if !pet.is_visible().unwrap_or(false) {
                continue;
            }
            let (Ok(cur), Ok(pos), Ok(size), Ok(s)) = (
                app.cursor_position(),
                pet.outer_position(),
                pet.inner_size(),
                pet.scale_factor(),
            ) else {
                continue;
            };
            let lx = (cur.x - pos.x as f64) / s;
            let ly = (cur.y - pos.y as f64) / s;
            let inside_window =
                lx >= 0.0 && ly >= 0.0 && lx <= size.width as f64 / s && ly <= size.height as f64 / s;
            let inside = inside_window
                && zones.iter().any(|&(x, y, w, h)| lx >= x && lx <= x + w && ly >= y && ly <= y + h);
            if inside != last_inside {
                let _ = pet.set_ignore_cursor_events(!inside);
                last_inside = inside;
            }
        }
    });
}

#[tauri::command]
fn show_main_cmd(app: AppHandle) {
    show_main(&app);
}

#[tauri::command]
fn set_pet_mode(app: AppHandle, on: bool) {
    set_pet_visible(&app, on);
}

#[tauri::command]
fn get_pet_visible(app: AppHandle) -> bool {
    app.get_webview_window("pet")
        .is_some_and(|p| p.is_visible().unwrap_or(false))
}

/// 全局光标物理坐标(桌宠「跟随鼠标」用; JS 侧拿不到屏幕外光标).
#[tauri::command]
fn get_cursor_pos(app: AppHandle) -> Option<(f64, f64)> {
    app.cursor_position().ok().map(|p| (p.x, p.y))
}

// ---------- 内置后端 sidecar(可选): 随桌面壳启停, 数据/配置在系统配置目录 ----------
//
// 模式由前端首启向导选择并持久化(echo_backend_mode): "local" 时前端每个启动流程
// 调 backend_spawn; 换成 remote 后可调 backend_stop 收掉子进程。
// 壳退出(RunEvent::Exit, 托盘「退出」或系统关机)时统一杀子进程 —— 主窗关到托盘
// 不算退出, 后端继续活着, 主动提醒才不会断。

#[derive(serde::Serialize, Clone)]
struct BackendInfo {
    port: u16,
    token: String,
}

struct BackendProc(pub Mutex<Option<(std::process::Child, BackendInfo)>>);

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
async fn backend_spawn(app: AppHandle) -> Result<BackendInfo, String> {
    // 阻塞轮询放线程池, 别冻住 UI 线程; State 生命周期不满足 'static, 闭包内再取
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<BackendProc>();
        backend_spawn_blocking(app.clone(), &state)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
fn backend_stop(proc: State<BackendProc>) {
    if let Some((child, _)) = proc.0.lock().unwrap().as_mut() {
        let _ = child.kill();
        let _ = child.wait();
    }
    *proc.0.lock().unwrap() = None;
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            show_main(app);
        }))
        .plugin(tauri_plugin_notification::init())
        // 系统浏览器打开外链: webview 默认拒绝 target="_blank", 没有它回复里的链接点不动
        .plugin(tauri_plugin_opener::init())
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler(|app, _shortcut, event| {
                    // Alt+P 全局开关「跟随鼠标」: 桌宠窗口无键盘焦点, 必须走系统级快捷键
                    if event.state() == tauri_plugin_global_shortcut::ShortcutState::Pressed {
                        if let Some(pet) = app.get_webview_window("pet") {
                            if pet.is_visible().unwrap_or(false) {
                                let _ = pet.emit("pet-toggle-follow", ());
                            }
                        }
                    }
                })
                .build(),
        )
        .manage(BackendProc(Mutex::new(None)))
        .invoke_handler(tauri::generate_handler![
            show_main_cmd,
            set_pet_mode,
            get_pet_visible,
            get_cursor_pos,
            backend_spawn,
            backend_stop
        ])
        .setup(|app| {
            // 注册 Alt+P 为「跟随鼠标」全局开关(仅桌面平台); 被占用时不阻塞启动
            #[cfg(desktop)]
            {
                use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, Modifiers, Shortcut};
                if let Err(e) = app.handle().global_shortcut().register(
                    Shortcut::new(Some(Modifiers::ALT), Code::KeyP),
                ) {
                    eprintln!("Alt+P 全局快捷键注册失败(可能被占用): {e}");
                }
            }
            let show = MenuItem::with_id(app, "show", "显示主窗口", true, None::<&str>)?;
            let pet_show = MenuItem::with_id(app, "pet_show", "显示宠物", true, None::<&str>)?;
            let pet_close = MenuItem::with_id(app, "pet_close", "关闭宠物", true, None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", "退出", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&show, &pet_show, &pet_close, &quit])?;
            TrayIconBuilder::with_id("echo-tray")
                .icon(app.default_window_icon().unwrap().clone())
                .tooltip("Echo · 第二大脑")
                .menu(&menu)
                .show_menu_on_left_click(true)
                .on_menu_event(|app, ev| match ev.id.as_ref() {
                    "show" => show_main(app),
                    "pet_show" => set_pet_visible(app, true),
                    "pet_close" => set_pet_visible(app, false),
                    "quit" => app.exit(0),
                    _ => {}
                })
                .build(app)?;
            spawn_pet_hit_test(app.handle().clone());
            Ok(())
        })
        .on_window_event(|window, event| {
            // 主窗关窗 = 隐藏到托盘, 真正退出走托盘菜单
            if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                if window.label() == "main" {
                    let _ = window.hide();
                    api.prevent_close();
                }
            }
        })
        .build(tauri::generate_context!())
        .expect("Echo 桌面端启动失败")
        .run(|app, event| {
            // 壳真正退出(托盘「退出」/系统关机)时收掉内置后端子进程
            if let tauri::RunEvent::Exit = event {
                if let Some(p) = app.try_state::<BackendProc>() {
                    if let Some((child, _)) = p.0.lock().unwrap().as_mut() {
                        let _ = child.kill();
                        let _ = child.wait();
                    }
                }
            }
        });
}
