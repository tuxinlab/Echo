// 智能点击穿透: 光标不在交互区时, 窗口对鼠标穿透.
// 150ms 轮询全局光标位置, 对照分区(逻辑坐标)判定. 分区由 pet.js 按可见元素实测
// (getBoundingClientRect, 已含 CSS zoom)经 set_pet_zones 下发 —— 折叠的待办卡、
// 没显示的气泡不再占据大块透明拦截区. JS 未下发前的保底初始值 = 旧静态三分区.
use std::sync::Mutex;

use tauri::{AppHandle, Manager};

/// 交互区 [x, y, w, h], 逻辑像素. 保底初始值 = 旧静态三分区(窗口 300x420 基准, 与 pet.css 对齐),
/// 形象与操作条(竖排在形象左侧)合并为一个大区, 光标在两者间移动不丢焦/不闪烁.
pub const BASE_ZONES: [[f64; 4]; 3] = [
    [118.0, 292.0, 176.0, 128.0], // 形象(x166-294) + 竖排操作条(x126-158)
    [74.0, 30.0, 218.0, 260.0],   // 待办卡
    [40.0, 32.0, 240.0, 120.0],   // 气泡
];

/// 分区数量上限: 防 JS 侧异常载荷
pub const MAX_ZONES: usize = 16;

/// 当前生效的点击穿透分区. pet.js 实测可见交互元素矩形后经 set_pet_zones 下发.
pub struct PetZones(pub Mutex<Vec<[f64; 4]>>);

impl Default for PetZones {
    fn default() -> Self {
        Self(Mutex::new(BASE_ZONES.to_vec()))
    }
}

/// 光标是否落在任一分区内(闭区间). 空表 = 全穿透(JS 侧全部元素隐藏时的合法状态).
pub fn hit(zones: &[[f64; 4]], lx: f64, ly: f64) -> bool {
    zones.iter().any(|&[x, y, w, h]| lx >= x && lx <= x + w && ly >= y && ly <= y + h)
}

/// 净化 JS 下发的分区: 丢退化(宽高非正)与非有限值矩形, 截断到上限.
pub fn sanitize(zones: &[[f64; 4]]) -> Vec<[f64; 4]> {
    zones
        .iter()
        .filter(|[x, y, w, h]| {
            x.is_finite() && y.is_finite() && w.is_finite() && h.is_finite() && *w > 0.0 && *h > 0.0
        })
        .take(MAX_ZONES)
        .copied()
        .collect()
}

pub fn spawn(app: AppHandle) {
    std::thread::spawn(move || {
        let mut last_inside = true;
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
            // 每轮从 state 取最新分区(pet.js 实测下发); 锁只护住 clone, 不挡 set_pet_zones
            let zones = app
                .state::<PetZones>()
                .0
                .lock()
                .map(|z| z.clone())
                .unwrap_or_default();
            let lx = (cur.x - pos.x as f64) / s;
            let ly = (cur.y - pos.y as f64) / s;
            let inside_window =
                lx >= 0.0 && ly >= 0.0 && lx <= size.width as f64 / s && ly <= size.height as f64 / s;
            let inside = inside_window && hit(&zones, lx, ly);
            if inside != last_inside {
                let _ = pet.set_ignore_cursor_events(!inside);
                last_inside = inside;
            }
        }
    });
}

/// pet.js 下发实测分区(逻辑像素, getBoundingClientRect 已含 CSS zoom, 直接就是窗口坐标).
/// 载荷先过 sanitize: JS 侧 bug 不至于把穿透区写坏.
#[tauri::command]
pub fn set_pet_zones(state: tauri::State<'_, PetZones>, zones: Vec<[f64; 4]>) {
    if let Ok(mut cur) = state.0.lock() {
        *cur = sanitize(&zones);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn 分区命中_点在矩形内() {
        let zones = vec![[118.0, 292.0, 176.0, 128.0]];
        assert!(hit(&zones, 118.0, 292.0)); // 左上角(闭区间)
        assert!(hit(&zones, 294.0, 420.0)); // 右下角
        assert!(hit(&zones, 200.0, 350.0)); // 正中
    }

    #[test]
    fn 分区未中_点在矩形外() {
        let zones = vec![[118.0, 292.0, 176.0, 128.0]];
        assert!(!hit(&zones, 117.9, 350.0)); // 左缘外
        assert!(!hit(&zones, 294.1, 350.0)); // 右缘外
        assert!(!hit(&zones, 200.0, 291.9)); // 上缘外
        assert!(!hit(&zones, 200.0, 420.1)); // 下缘外
    }

    #[test]
    fn 空分区列表_全穿透() {
        // JS 侧所有交互元素都隐藏时下发空表是合法状态: 窗口对鼠标完全穿透
        assert!(!hit(&[], 200.0, 350.0));
    }

    #[test]
    fn 净化_过滤退化与非有限矩形() {
        let zones = vec![
            [100.0, 100.0, 50.0, 40.0],        // 正常: 保留
            [0.0, 0.0, 0.0, 0.0],              // 全零: 退化, 丢弃
            [50.0, 50.0, -10.0, 20.0],         // 负宽: 丢弃
            [f64::NAN, 10.0, 10.0, 10.0],      // NaN: 丢弃
            [10.0, f64::INFINITY, 10.0, 10.0], // 无穷: 丢弃
        ];
        assert_eq!(sanitize(&zones), vec![[100.0, 100.0, 50.0, 40.0]]);
    }

    #[test]
    fn 净化_数量截断到上限() {
        let zones: Vec<[f64; 4]> = (0..30u32).map(|i| [f64::from(i), 0.0, 10.0, 10.0]).collect();
        assert_eq!(sanitize(&zones).len(), MAX_ZONES);
    }

    #[test]
    fn 初始分区_保底等于旧静态三分区() {
        // JS 未下发前行为不倒退: 默认值必须是改造前的 BASE_ZONES
        let d = PetZones::default();
        let cur = d.0.lock().unwrap();
        assert_eq!(cur.as_slice(), &BASE_ZONES);
    }
}
