/** 离线 / 在线提示条。
 *
 * 旧实现完全没有网络状态感知：实测 `setOffline(true)` 后页面无任何反应，
 * StaleIndicator 仍然显示「last sync just now」（数据其实已经刷不到了）。
 */
import { useEffect, useState } from "react";
import { WifiOff } from "lucide-react";

export function OfflineBanner() {
  const [offline, setOffline] = useState(() =>
    typeof navigator !== "undefined" ? !navigator.onLine : false,
  );

  useEffect(() => {
    const onOffline = () => setOffline(true);
    const onOnline = () => setOffline(false);
    window.addEventListener("offline", onOffline);
    window.addEventListener("online", onOnline);
    return () => {
      window.removeEventListener("offline", onOffline);
      window.removeEventListener("online", onOnline);
    };
  }, []);

  if (!offline) return null;
  return (
    <div
      role="status"
      className="flex items-center gap-2 border-b border-warning-strong/30 bg-warning-soft px-4 py-2 text-sm text-foreground-emphasis"
    >
      <WifiOff aria-hidden="true" className="size-4 shrink-0 text-warning" />
      <span>网络已断开 · 页面上的数据是最后一次成功获取的，恢复连接后会自动刷新。</span>
    </div>
  );
}
