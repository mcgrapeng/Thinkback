/** 总览 hero 的极光底：WebGL MeshGradient + GodRays（@paper-design/shaders-react，Apache-2.0）。
 *
 * 为什么懒加载：
 *  - shader 运行时（@paper-design/shaders）体积不小，且要 WebGL2。先渲染 null，
 *    hero 底色/文字先出来，就绪后极光渐显。
 *  - 不支持 WebGL2 的环境（禁用 GPU / jsdom）直接不加载：零 canvas、零报错。
 *  - 颜色从 CSS 令牌读（--background / --brand / --info-strong / --violet-strong），
 *    亮暗两套主题各读各的；主题切换用 MutationObserver 重读，不写死任何色值。
 *  - prefers-reduced-motion：speed=0（ShaderMount 在 speed 0 时完全停 rAF，
 *    只画第 0 帧的静态渐变）。
 *
 * 两层结构（ADR-0039 §8.1「整舱化的单点光源」）：
 *  - **MeshGradient**：极光底，铺满整舱（颜色由 ``.aurora-scrim`` 的径向
 *    压暗层裁出「哪一段亮」）。
 *  - **GodRays**：放射光束，**只画在光源那一块**（容器 44% 宽、居中偏右），
 *    不铺全屏 —— 铺全屏会变成「灯箱」，而且光束压在文字上会拉低对比度。
 */

import { useEffect, useState } from "react";
import { useReducedMotion } from "motion/react";

type MeshGradientComponent = (typeof import("@paper-design/shaders-react"))["MeshGradient"];
type GodRaysComponent = (typeof import("@paper-design/shaders-react"))["GodRays"];

function parseHex(hex: string): [number, number, number] | null {
  const match = hex.trim().match(/^#([0-9a-f]{6})$/i);
  if (!match) return null;
  const n = Number.parseInt(match[1]!, 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

function rgbString([r, g, b]: [number, number, number]): string {
  return `rgb(${r}, ${g}, ${b})`;
}

/** 与底色按比例混合：把饱和色压成「极光」那种淡色层。ratio=1 是原色。 */
function mix(foreground: string, background: string, ratio: number): string | null {
  const f = parseHex(foreground);
  const b = parseHex(background);
  if (!f || !b) return null;
  return rgbString([
    Math.round(f[0] * ratio + b[0] * (1 - ratio)),
    Math.round(f[1] * ratio + b[1] * (1 - ratio)),
    Math.round(f[2] * ratio + b[2] * (1 - ratio)),
  ]);
}

function readColors(): string[] {
  if (typeof document === "undefined") return [];
  const styles = getComputedStyle(document.documentElement);
  const token = (name: string) => styles.getPropertyValue(name).trim();
  const background = parseHex(token("--background"));
  if (!background) return [];
  // 左侧文字区有 CSS 蒙版遮住（.aurora-mask），所以右侧可以放开饱和度：
  // 品牌蓝为主 + 信息青 + 紫做副色，底槽留两个 --background 把整体拉回暖白调。
  return [
    mix(token("--brand"), token("--background"), 0.25),
    mix(token("--brand"), token("--background"), 0.85),
    mix(token("--info-strong"), token("--background"), 0.75),
    mix(token("--violet-strong"), token("--background"), 0.6),
    rgbString(background),
  ].filter((value): value is string => value !== null);
}

export function AuroraBackdrop({ className }: { className?: string }) {
  const reduced = useReducedMotion();
  const [Gradient, setGradient] = useState<MeshGradientComponent | null>(null);
  const [Rays, setRays] = useState<GodRaysComponent | null>(null);
  const [colors, setColors] = useState<string[]>([]);

  useEffect(() => {
    if (typeof document === "undefined") return;
    // 先探测 WebGL2：不支持就不拉 shader chunk（少一次网络 + 零 console 报错）。
    if (!document.createElement("canvas").getContext("webgl2")) return;

    setColors(readColors());
    let cancelled = false;
    void import("@paper-design/shaders-react")
      .then((mod) => {
        if (cancelled) return;
        setGradient(() => mod.MeshGradient);
        setRays(() => mod.GodRays);
      })
      .catch(() => {
        // 懒加载失败：保持 null，hero 退回纯 token 底色。
      });
    // 主题切换是给 <html> 加 / 去 .dark：重读令牌。
    const observer = new MutationObserver(() => setColors(readColors()));
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ["class"] });
    return () => {
      cancelled = true;
      observer.disconnect();
    };
  }, []);

  if (!Gradient || colors.length === 0) return null;

  // 光束的两种颜色：背景色（光束的暗侧）+ 品牌色（亮侧）。都取自令牌。
  const backdropColor = colors[colors.length - 1] ?? "#000000";
  // 亮侧用**原色**品牌色（colors[0] 是原色，后面的才是与背景混合过的淡色）
  // —— 用淡色做光束就没有「光」的感觉（实测：混 25% 的品牌蓝几乎看不出色）。
  const beamColor = colors[0] ?? colors[1] ?? "#ffffff";

  return (
    <div aria-hidden="true" className={className}>
      <Gradient
        colors={colors}
        speed={reduced ? 0 : 0.42}
        distortion={1.15}
        swirl={0.72}
        grainMixer={0.2}
        grainOverlay={0.2}
        minPixelRatio={1}
        maxPixelCount={1400 * 520}
        style={{ width: "100%", height: "100%" }}
      />
      {Rays ? (
        /* 光束只画在光源那一块（容器 46% 宽、居中偏右），不铺全屏：
           铺全屏会变成灯箱，而且光束压在文字上会拉低对比度。
           容器用 CSS 定位（.aurora-rays），尺寸与位置在 index.css 里 ——
           那里同时是「光源在哪」的唯一事实来源（与 .aurora-scrim 的
           径向中心 62%/46% 对齐）。 */
        <div className="aurora-rays">
          <Rays
            colorBack={backdropColor}
            colorBloom={beamColor}
            /* 自己给配色，不吃默认预设（默认是紫/蓝/白/青的随机预设，与
               仓库的品牌色系无关）。这里用令牌派生的冷色四档：品牌蓝 →
               信息青 → 紫（副色）→ 近白（光芯）。 */
            colors={[
              beamColor,
              colors[2] ?? beamColor,
              colors[3] ?? beamColor,
              "#ffffff",
            ]}
            /* 光源必须落在画布**中心**：GodRays 默认 ``offsetY=-0.55`` 把光源
               推到画布上方（实测：容器 30% 高时，光源整个跑到容器外，光变成
               一团横向的雾落在数字右侧，而不是从数字放射）。
               offset 归零后光源在画布中心，而容器中心与数字中心对齐
               （``.aurora-rays`` 的 left/top 就是光源位置）。 */
            offsetX={0}
            offsetY={0}
            intensity={0.62}
            density={0.86}
            spotty={0.08}
            midIntensity={0.32}
            midSize={0.28}
            bloom={0.52}
            speed={reduced ? 0 : 0.22}
            minPixelRatio={1}
            maxPixelCount={720 * 720}
            style={{ width: "100%", height: "100%" }}
          />
        </div>
      ) : null}
    </div>
  );
}
