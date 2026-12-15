// 托盘: 原生菜单(显示主窗/宠物开关/开机自启/检查更新/退出), 左键弹菜单.
// T22 开机自启勾选项 + T50 「检查更新」入口都从这里进.
// T62: 后两项同时开放给设置页(经 lib.rs 的窄命令 autostart_get/set 与 check_update),
// 页面改了自启后调 refresh() 让这里的勾选态跟上.
use tauri::{
    menu::{CheckMenuItem, Menu, MenuItem, PredefinedMenuItem},
    tray::TrayIconBuilder,
    AppHandle,
};

use crate::{autostart, show_main, set_pet_visible, updater};

const TRAY_ID: &str = "echo-tray";

pub fn init(app: &AppHandle) -> tauri::Result<()> {
    let menu = build_menu(app)?;
    TrayIconBuilder::with_id(TRAY_ID)
        .icon(app.default_window_icon().unwrap().clone())
        .tooltip("Echo · 第二大脑")
        .menu(&menu)
        .show_menu_on_left_click(true)
        .on_menu_event(|app, ev| handle(app, ev.id.as_ref()))
        .build(app)?;
    Ok(())
}

fn build_menu(app: &AppHandle) -> tauri::Result<Menu<tauri::Wry>> {
    let show = MenuItem::with_id(app, "show", "显示主窗口", true, None::<&str>)?;
    let pet_show = MenuItem::with_id(app, "pet_show", "显示宠物", true, None::<&str>)?;
    let pet_close = MenuItem::with_id(app, "pet_close", "关闭宠物", true, None::<&str>)?;
    // T22: 勾选态实时回读系统(True = 已注册自启), 而不是记住上次点了什么 ——
    // 用户在系统层面改掉注册表/启动项后菜单照样是对的
    let autostart =
        CheckMenuItem::with_id(app, "autostart", "开机自启", true, autostart::is_enabled(app), None::<&str>)?;
    let check_update = MenuItem::with_id(app, "check_update", "检查更新", true, None::<&str>)?;
    let sep1 = PredefinedMenuItem::separator(app)?;
    let sep2 = PredefinedMenuItem::separator(app)?;
    let quit = MenuItem::with_id(app, "quit", "退出", true, None::<&str>)?;
    Menu::with_items(app, &[&show, &pet_show, &pet_close, &sep1, &autostart, &check_update, &sep2, &quit])
}

fn handle(app: &AppHandle, id: &str) {
    match id {
        "show" => show_main(app),
        "pet_show" => set_pet_visible(app, true),
        "pet_close" => set_pet_visible(app, false),
        // T22: 切换后重建菜单刷新勾选态(set_checked 需要保留句柄, 重建更省心且幂等)
        "autostart" => {
            let on = !autostart::is_enabled(app);
            if let Err(e) = autostart::set_enabled(app, on) {
                eprintln!("开机自启切换失败: {e}");
            }
            refresh(app);
        }
        // T50: 网络检查放线程, 不冻住菜单线程; 同时唤出主窗并让前端切到更新卡片
        "check_update" => {
            show_main(app);
            updater::open_from_tray(app.clone());
        }
        "quit" => app.exit(0),
        _ => {}
    }
}

pub(crate) fn refresh(app: &AppHandle) {
    if let Some(tray) = app.tray_by_id(TRAY_ID) {
        if let Ok(menu) = build_menu(app) {
            let _ = tray.set_menu(Some(menu));
        }
    }
}
