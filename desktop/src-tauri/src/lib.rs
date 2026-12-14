// Echo 桌面壳: 双模式(普通窗口/桌宠) + 托盘 + 关窗到托盘 + 单实例 + 原生通知.
// 业务全部在后端与 web 页面, 本壳零业务逻辑 —— 壳只做「平台事实检测 → 事件广播」
// (T49 密码/全屏感知), 打扰与否的决策留在前端页面与后端预算门(ADR-009/ADR-012).

mod autostart;
mod caption;
mod discover;
mod fullscreen;
mod hit_test;
mod pet_size;
mod privacy;
mod sidecar;
mod tray;
mod updater;

use tauri::{AppHandle, Emitter, Manager};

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

/// 平台事实广播(T49): pet + main 两个窗口都收(pet 管 🙈/气泡, main 管横幅静音)。
/// 无人监听时事件落地即弃, 零开销。
pub fn emit_all(app: &AppHandle, event: &str, payload: impl serde::Serialize + Clone) {
    for label in ["pet", "main"] {
        if let Some(w) = app.get_webview_window(label) {
            let _ = w.emit(event, payload.clone());
        }
    }
}

// 四个命令保持私有: #[tauri::command] 对 pub 函数会生成 #[macro_export] 的隐藏宏,
// 与 crate root 上的同名定义冲突(E0255); 模块内命令(sidecar/caption)不受影响.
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

// T62: 设置页接住原先只在托盘里的两项. 仍是窄命令 —— 参数只有布尔或没有参数,
// 页面无法指定任何路径/地址; 开机自启与托盘勾选项走同一套 autostart 模块,
// 检查更新的下载与安装确认仍由原生对话框逐步征得同意(页面只负责发起).
#[tauri::command]
fn autostart_get(app: AppHandle) -> bool {
    autostart::is_enabled(&app)
}

#[tauri::command]
fn autostart_set(app: AppHandle, on: bool) -> Result<(), String> {
    autostart::set_enabled(&app, on)?;
    tray::refresh(&app); // 托盘勾选态跟着变, 不必等到下次重建菜单
    Ok(())
}

#[tauri::command]
fn check_update(app: AppHandle) {
    updater::check_from_tray(app);
}

pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            show_main(app);
        }))
        .plugin(tauri_plugin_notification::init())
        // 系统浏览器打开外链: webview 默认拒绝 target="_blank", 没有它回复里的链接点不动
        .plugin(tauri_plugin_opener::init())
        // T22 开机自启: 只在 Rust 侧用 autolaunch; 插件的 JS 指令不下放(T62 经窄命令开放给设置页)
        .plugin(tauri_plugin_autostart::init(
            tauri_plugin_autostart::MacosLauncher::LaunchAgent,
            None,
        ))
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
        .manage(sidecar::BackendProc(std::sync::Mutex::new(None)))
        .manage(hit_test::PetZones::default()) // 点击穿透分区(pet.js 实测下发, 保底旧静态三分区)
        .invoke_handler(tauri::generate_handler![
            show_main_cmd,
            set_pet_mode,
            get_pet_visible,
            get_cursor_pos,
            caption::set_caption_color,
            sidecar::backend_spawn,
            sidecar::backend_stop,
            pet_size::set_pet_scale,
            hit_test::set_pet_zones,
            discover::discover_local_instances,
            discover::builtin_has_data,
            autostart_get,
            autostart_set,
            check_update,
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
            tray::init(app.handle())?;
            hit_test::spawn(app.handle().clone());
            fullscreen::spawn(app.handle().clone());
            privacy::spawn(app.handle().clone());
            updater::schedule_startup_check(app.handle().clone());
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
                if let Some(p) = app.try_state::<sidecar::BackendProc>() {
                    if let Some((child, _)) = p.0.lock().unwrap().as_mut() {
                        let _ = child.kill();
                        let _ = child.wait();
                    }
                }
            }
        });
}
