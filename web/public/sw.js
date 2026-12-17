/**
 * Thinkback 管理台离线外壳。
 *
 * 为什么需要：这是一个内网运维台，但运维人员经常在**网络不稳**的环境里
 * 打开它（跳板机、VPN 抖动、会议室 WiFi）。旧实现没有任何离线能力：
 * 离线刷新直接是浏览器默认的 ERR_INTERNET_DISCONNECTED 错误页 ——
 * 用户连「页面打不开」都看不到自己的历史操作记录。
 *
 * 策略（分两类，语义不同）：
 *   - 应用外壳（HTML / JS / CSS / 字体）：**stale-while-revalidate**。
 *     先给缓存（秒开），后台再拉新的。壳变了会自动更新，不需要用户操作。
 *   - API 请求（/admin/api/*）：**network-first，失败回退缓存**。
 *     治理台的数据必须尽可能新鲜；断网时给上一次成功的结果，
 *     并由前端 OfflineBanner 明确提示「当前是缓存数据」。
 *     绝不用缓存覆盖成功的网络响应。
 *
 * 版本管理：CACHE_NAME 带构建版本号，activate 时删掉所有旧版本缓存。
 * 手动更新见页面上的「检查更新」按钮（message 事件触发 skipWaiting）。
 *
 * 注意：这是个**纯 JS 文件**，Vite 不处理它。构建时由 vite 插件把它
 * 原样拷进 dist/（见 vite.config.ts 的 copySwPlugin）。
 */

/** 缓存版本。改动 SW 逻辑时必须改，否则老用户拿不到新 SW。 */
const CACHE_VERSION = "v1";
const SHELL_CACHE = `thinkback-shell-${CACHE_VERSION}`;
const API_CACHE = `thinkback-api-${CACHE_VERSION}`;

/** 应用外壳：相对路径，部署在子路径时也成立。 */
const SHELL_ASSETS = ["./", "./index.html"];

self.addEventListener("install", (event) => {
  event.waitUntil(
    (async () => {
      const cache = await caches.open(SHELL_CACHE);
      await cache.addAll(SHELL_ASSETS);
      // 不自动 skipWaiting：让用户在页面空闲时再切到新版本，
      // 避免正在用的时候换掉 JS 导致白屏。页面上的「检查更新」按钮
      // 会 postMessage 触发 skipWaiting。
    })(),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      // 删掉所有旧版本缓存。
      const keys = await caches.keys();
      await Promise.all(
        keys
          .filter((key) => key.startsWith("thinkback-") && key !== SHELL_CACHE && key !== API_CACHE)
          .map((key) => caches.delete(key)),
      );
      await self.clients.claim();
    })(),
  );
});

self.addEventListener("message", (event) => {
  if (event.data === "SKIP_WAITING") {
    void self.skipWaiting();
  }
});

/** API 请求的网络优先策略：成功→更新缓存并返回；失败→返回缓存；都没有→失败。 */
async function networkFirst(request) {
  const cache = await caches.open(API_CACHE);
  try {
    const response = await fetch(request);
    // 只缓存成功的 GET。POST（治理操作）绝不缓存 ——
    // 缓存一个写操作的响应会让用户以为操作生效了。
    if (response.ok && request.method === "GET") {
      void cache.put(request, response.clone());
    }
    return response;
  } catch (error) {
    const cached = await cache.match(request);
    if (cached) {
      // 加一个 header 让前端知道这是缓存数据。
      const headers = new Headers(cached.headers);
      headers.set("X-Thinkback-Offline-Cache", "1");
      return new Response(cached.body, {
        status: cached.status,
        statusText: cached.statusText,
        headers,
      });
    }
    throw error;
  }
}

/** 应用外壳的 stale-while-revalidate：先给缓存，后台更新。 */
async function staleWhileRevalidate(request) {
  const cache = await caches.open(SHELL_CACHE);
  const cached = await cache.match(request);
  const network = fetch(request)
    .then((response) => {
      if (response.ok) void cache.put(request, response.clone());
      return response;
    })
    .catch(() => null);
  return cached ?? (await network) ?? Response.error();
}

self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (request.method !== "GET") return;

  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;

  // API：network-first
  if (url.pathname.startsWith("/admin/api/")) {
    event.respondWith(networkFirst(request));
    return;
  }

  // 导航请求：始终拿 index.html（SPA 路由）。
  if (request.mode === "navigate") {
    event.respondWith(
      (async () => {
        try {
          return await fetch(request);
        } catch {
          const cache = await caches.open(SHELL_CACHE);
          return (await cache.match("./index.html")) ?? Response.error();
        }
      })(),
    );
    return;
  }

  // 静态资源：stale-while-revalidate
  if (url.pathname.startsWith("/assets/") || url.pathname.endsWith(".js") || url.pathname.endsWith(".css")) {
    event.respondWith(staleWhileRevalidate(request));
  }
});
