// 点击穿透分区计算(纯函数, 无 DOM 依赖): pet.js 把可见交互元素的
// getBoundingClientRect 摘成 {x,y,w,h} 喂进来, 这里输出净化+容差外扩后的分区表.
// 坐标系: getBoundingClientRect 已含 CSS zoom(实测 Chrome/WebView2: zoom=1.5 时
// left:100px 的元素 rect.left=150), 即 Rust hit_test 用的窗口逻辑坐标, 无需再乘 zoom.
// 零构建 ESM(ADR-007), node 可直接 import 单测: tools/test_pet_zones.mjs
export const ZONE_PAD = 2;   // 外扩容差: 防光标贴分区边缘时 150ms 轮询间隙穿透抖动
export const MAX_ZONES = 16; // 分区数量上限, 与 Rust hit_test::MAX_ZONES 对齐

/** 净化(丢退化/非有限矩形, 截上限)+ 容差外扩, 返回 [[x,y,w,h], ...] */
export function collectZones(entries) {
  const zones = [];
  for (const e of entries ?? []) {
    const { x, y, w, h } = e ?? {};
    if (![x, y, w, h].every(Number.isFinite) || w <= 0 || h <= 0) continue;
    zones.push([x - ZONE_PAD, y - ZONE_PAD, w + ZONE_PAD * 2, h + ZONE_PAD * 2]);
    if (zones.length >= MAX_ZONES) break;
  }
  return zones;
}

/** 亚像素去抖: 任一分区位置/尺寸差 ≥0.5px 或数量不同才算变化(CSS transition 中间态不重发) */
export function zonesChanged(a, b) {
  if (a.length !== b.length) return true;
  return a.some(([x, y, w, h], i) => {
    const [x2, y2, w2, h2] = b[i];
    return [x - x2, y - y2, w - w2, h - h2].some((d) => Math.abs(d) >= 0.5);
  });
}
