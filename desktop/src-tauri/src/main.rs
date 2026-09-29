// Echo 桌面壳: 双模式(普通窗口/桌宠) + 托盘 + 关窗到托盘 + 单实例 + 原生通知.
// 业务全部在后端与 web 页面, 本壳零业务逻辑.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::sync::Mutex;

use tauri::{
    menu::{CheckMenuItem, Menu, MenuItem},
    tray::TrayIconBuilder,
    AppHandle, Emitter, Manager, State,
};

struct PetToggle(pub Mutex<Option<CheckMenuItem<tauri::Wry>>>);

fn show_main(app: &AppHandle) {
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.show();
        let _ = w.unminimize();
        let _ = w.set_focus();
    }
}

/// 桌宠窗口显隐 + 主窗互补切换 + 托盘勾选同步.
fn apply_pet_mode(app: &AppHandle, on: bool, toggle: &State<PetToggle>) {
    if let Some(pet) = app.get_webview_window("pet") {
        let _ = if on { pet.show() } else { pet.hide() };
    }
    if let Some(w) = app.get_webview_window("main") {
        let _ = if on { w.hide() } else { w.show() };
    }
    if let Some(item) = toggle.0.lock().unwrap().as_ref() {
        let _ = item.set_checked(on);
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
fn set_pet_mode(app: AppHandle, on: bool, toggle: State<PetToggle>) {
    apply_pet_mode(&app, on, &toggle);
}

/// 全局光标物理坐标(桌宠「跟随鼠标」用; JS 侧拿不到屏幕外光标).
#[tauri::command]
fn get_cursor_pos(app: AppHandle) -> Option<(f64, f64)> {
    app.cursor_position().ok().map(|p| (p.x, p.y))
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
        .manage(PetToggle(Mutex::new(None)))
        .invoke_handler(tauri::generate_handler![show_main_cmd, set_pet_mode, get_cursor_pos])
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
            let pet = CheckMenuItem::with_id(app, "pet_toggle", "桌宠模式", true, false, None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", "退出", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&show, &pet, &quit])?;
            // 存引用供命令/菜单事件同步勾选态
            app.state::<PetToggle>().0.lock().unwrap().replace(pet.clone());
            TrayIconBuilder::with_id("echo-tray")
                .icon(app.default_window_icon().unwrap().clone())
                .tooltip("Echo · 第二大脑")
                .menu(&menu)
                .show_menu_on_left_click(true)
                .on_menu_event(|app, ev| match ev.id.as_ref() {
                    "show" => show_main(app),
                    "pet_toggle" => {
                        let on = app
                            .state::<PetToggle>()
                            .0
                            .lock()
                            .unwrap()
                            .as_ref()
                            .and_then(|i| i.is_checked().ok())
                            .unwrap_or(false);
                        apply_pet_mode(app, on, &app.state::<PetToggle>());
                    }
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
        .run(tauri::generate_context!())
        .expect("Echo 桌面端启动失败");
}
