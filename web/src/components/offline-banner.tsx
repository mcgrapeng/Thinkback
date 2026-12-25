/** 离线 / 在线提示条。
 *
 * 旧实现完全没有网络状态感知：实测 `setOffline(true)` 后页面无任何反应，
 * StaleIndicator 仍然显示「last sync just now」（数据其实已经刷不到了）。
 *
 * 现在区分三种状态，因为它们对用户的含义不同：
 *   - 离线（navigator.onLine === false）：网络断了，提示「恢复连接后会自动刷新」。
 *   - 在线但数据来自离线缓存：SW 顶上了旧响应（网络时通时断时会出现）。
 *     这时**不能说「网络已断开」** —— 网络可能是通的，只是这次请求没走通。
 *     必须说清楚「当前显示的是缓存数据」。
 *   - 正常在线：不显示。
 */
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { WifiOff, Database } from "lucide-react";
import { isServingFromCache, subscribeServingFromCache } from "@/api/client";

export function OfflineBanner() {
  const { t } = useTranslation();
  const [offline, setOffline] = useState(() =>
    typeof navigator !== "undefined" ? !navigator.onLine : false,
  );
  const [fromCache, setFromCache] = useState(() => isServingFromCache());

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

  useEffect(() => subscribeServingFromCache(setFromCache), []);

  if (!offline && !fromCache) return null;

  // 离线且有缓存数据：一条提示说清两件事。
  if (offline) {
    return (
      <div
        role="status"
        className="flex items-center gap-2 border-b border-warning-strong/30 bg-warning-soft px-4 py-2 text-sm text-foreground-emphasis"
      >
        <WifiOff aria-hidden="true" className="size-4 shrink-0 text-warning" />
        <span>
          {t("网络已断开")}
          {fromCache ? t(" · 当前显示的是最后一次成功获取的数据") : ""}
          {t("，恢复连接后会自动刷新。")}
        </span>
      </div>
    );
  }

  // 在线但这次响应来自缓存：SW 在网络失败时顶上的旧数据。
  return (
    <div
      role="status"
      className="flex items-center gap-2 border-b border-info/30 bg-info-soft px-4 py-2 text-sm text-foreground-emphasis"
    >
      <Database aria-hidden="true" className="size-4 shrink-0 text-info" />
      <span>{t("部分数据来自离线缓存（本次请求未走通），网络恢复后会自动刷新为最新值。")}</span>
    </div>
  );
}
