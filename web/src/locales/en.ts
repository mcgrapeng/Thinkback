/** English translations for the admin console.
 *
 * Key = the Simplified Chinese source string exactly as it appears in `t()` calls.
 * There is no zh-CN file: Chinese is the source language, so a missing key falls
 * back to the key itself. Values must not contain any Han character — the
 * language-isolation contract test enforces that.
 */

const en: Record<string, string> = {
  // ── app shell / navigation ────────────────────────────────────────────
  "Thinkback 记忆治理台": "Thinkback Console",
  "监控": "Monitor",
  "治理": "Governance",
  "集成": "Integration",
  "总览": "Overview",
  "记忆浏览器": "Memory Browser",
  "任务监控": "Tasks",
  "治理操作": "Governance",
  "审计日志": "Audit Log",
  "系统配置": "Configuration",
  "接入协议": "Integration Contract",
  "跳到主内容": "Skip to main content",
  "打开导航菜单": "Open navigation menu",
  "主导航": "Main navigation",
  "移动导航": "Mobile navigation",
  "产品引导": "Product tour",
  "展开侧栏": "Expand sidebar",
  "收起侧栏": "Collapse sidebar",
  "切到浅色": "Switch to light",
  "切到暗色": "Switch to dark",
  "切换语言": "Switch language",
  "切换语言到 {{language}}": "Switch language to {{language}}",
  "EN": "EN",
  "ZH": "ZH",
  "简体中文": "Simplified Chinese",
  "English": "English",
  "关闭": "Close",

  // ── shared vocabulary ────────────────────────────────────────────────
  "全部": "All",
  "全部动作": "All actions",
  "写操作": "Writes",
  "删除": "Delete",
  "更新": "Update",
  "重建": "Rebuild",
  "读取": "Read",
  "读原文": "Read source",
  "擦除": "Erase",
  "有效": "Active",
  "已删除": "Deleted",
  "已取代": "Superseded",
  "已抑制": "Suppressed",
  "等待中": "Pending",
  "运行中": "Running",
  "已完成": "Completed",
  "失败": "Failed",
  "死信": "Dead letter",
  "普通": "Normal",
  "个人": "Personal",
  "敏感": "Sensitive",
  "受限": "Restricted",
  "对话抽取": "Chat extraction",
  "人工修正": "Manual fix",
  "会话重建": "Session rebuild",
  "导入": "Import",
  "系统迁移": "System migration",
  "其他": "Other",
  "重试": "Retry",
  "刷新": "Refresh",
  "取消": "Cancel",
  "清空": "Clear",
  "清除": "Clear",
  "全选": "Select all",
  "上一页": "Previous",
  "下一页": "Next",
  "加载中…": "Loading…",
  "未知错误": "Unknown error",
  "加载失败": "Failed to load",
  "还没有数据": "No data yet",
  "关闭引导": "Close tour",
  "是": "Yes",
  "否": "No",
  "用户": "User",
  "助手": "Assistant",
  "范围": "Scope",
  "状态": "Status",
  "分类": "Classification",
  "召回": "Recall",
  "生效": "Valid from",
  "冲突槽": "Conflict slot",

  // ── shared actions / errors ──────────────────────────────────────────
  "已复制": "Copied",
  "复制失败：当前浏览器不支持剪贴板": "Copy failed: this browser has no clipboard",
  "复制失败：浏览器拒绝访问剪贴板": "Copy failed: clipboard access denied",
  "响应格式与预期不符：{{detail}}": "Response shape mismatch: {{detail}}",
  "{{what}} 应为对象": "{{what}} must be an object",
  "{{what}} 应为数组": "{{what}} must be an array",
  "{{what}} 缺少字段 {{missing}}": "{{what}} is missing fields {{missing}}",
  "{{what}}.{{key}} 应为对象": "{{what}}.{{key}} must be an object",
  "{{what}}.{{key}} 应为数组": "{{what}}.{{key}} must be an array",
  "请求超时（{{seconds}}s）:{{path}}": "Request timed out ({{seconds}}s): {{path}}",
  "health/detail.flags.memory_p0_slots 应为数组":
    "health/detail.flags.memory_p0_slots must be an array",

  // ── document titles / page headers ───────────────────────────────────
  "本地索引多用户视图 · 点击行查看详情与来源反链":
    "Multi-user view of the local index · Open a row for details and its source back-link",
  "治理台操作留痕 · 只读不可篡改": "Governance action trail · read-only, append-only",
  "后台任务队列实时视图 · 展开行查看错误与结果":
    "Live view of the background task queue · Expand a row for errors and results",
  "运行时只读视图 · 敏感值已脱敏（本端点不回明文）":
    "Read-only runtime view · sensitive values masked (this endpoint never returns plaintext)",
  "危险区 · 所有操作记录审计 · 不可逆操作要求复述确认":
    "Danger zone · every action is audited · irreversible actions require retyping to confirm",
  "业务面 /v2/memory/*，管理面 /admin/api/* · 接入契约参考":
    "Business plane /v2/memory/*, admin plane /admin/api/* · integration contract reference",

  // ── common page copy ─────────────────────────────────────────────────
  "请确认后端服务可达。": "Check that the backend service is reachable.",
  "请确认后端服务可达、且在内网可访问。":
    "Check that the backend service is reachable on the internal network.",
  "无法加载总览数据": "Cannot load the overview",
  "无法加载记忆列表": "Cannot load memories",
  "无法加载任务列表": "Cannot load tasks",
  "无法加载审计日志": "Cannot load the audit log",
  "无法加载配置": "Cannot load configuration",
  "刷新失败，下面是上一次成功的数据。": "Refresh failed — showing the last successful data.",
  "上次同步": "Last sync",
  "更新于": "Updated",
  "刚刚": "just now",
  "{{seconds}} 秒前": "{{seconds}}s ago",
  "{{minutes}} 分钟前": "{{minutes}}m ago",
  "{{hours}} 小时前": "{{hours}}h ago",
  "{{days}} 天前": "{{days}}d ago",
  "过去 5min 无数据": "No data in the last 5min",
  "过去 5min 无 append / recall 调用": "No append / recall calls in the last 5min",
  "少": "Less",
  "多": "More",
  "-5min ← 现在": "-5min ← now",
  "第 {{index}} 格 · {{count}} 次": "Cell {{index}} · {{count}}",
  "每格次数（从旧到新）：{{summary}}": "Counts per cell (oldest to newest): {{summary}}",
  "队列水位": "Queue level",
  "队列已用 {{pct}}%": "Queue {{pct}}% used",
  "，即将溢出": ", about to overflow",
  "，逼近上限": ", near capacity",
  "{{label}} 字段说明": "About {{label}}",
  "{{count}} 项": "{{count}} items",
  "{{value}}（点击复制）": "{{value}} (click to copy)",
  "已复制 {{label}}": "{{label}} copied",
  "复制{{label}}的值 {{value}}": "Copy the value of {{label}}: {{value}}",
  "{{label}} 的字段说明": "About {{label}}",
  "页面出现错误": "Something went wrong on this page",
  "这个页面的数据格式与预期不符，或渲染过程中抛错。导航仍然可用，可以先重试。":
    "This page received data in an unexpected shape, or threw while rendering. Navigation still works — you can retry.",
  "回到总览": "Back to overview",
  "网络已断开": "Network is offline",
  " · 当前显示的是最后一次成功获取的数据": " · showing the last successfully fetched data",
  "，恢复连接后会自动刷新。": ", it will refresh automatically once the connection is back.",
  "部分数据来自离线缓存（本次请求未走通），网络恢复后会自动刷新为最新值。":
    "Some data came from the offline cache (this request did not go through); it will refresh once the network is back.",

  // ── overview ─────────────────────────────────────────────────────────
  "存在需关注项": "Items need attention",
  "状态正常": "All healthy",
  "需关注": "Needs attention",
  "全部正常": "All clear",
  "正常": "Healthy",
  "个任务": "tasks",
  "已用 {{pct}}%": "{{pct}}% used",
  "稳定运行": "Stable",
  "立即刷新": "Refresh now",
  "没有需要回收的孤儿任务": "No orphan tasks to reclaim",
  "回收了 {{count}} 个孤儿任务": "Reclaimed {{count}} orphan tasks",
  "回收失败：{{message}}": "Reclaim failed: {{message}}",
  "回收孤儿 running 任务": "Reclaim orphaned running tasks",
  "回收孤儿": "Reclaim orphans",
  "系统脉搏": "System Pulse",
  "服务身份": "Service identity",
  "版本 / 环境 / 关键开关（运行时只读视图）":
    "Version / environment / feature flags (read-only runtime view)",
  "无法加载服务身份": "Cannot load service identity",
  "应用版本": "App version",
  "运行时间": "Uptime",
  "DB 连接池": "DB pool",
  "关键开关": "Feature flags",
  "P0 白名单": "P0 allowlist",
  "空 · 全部 slot 可见": "Empty · all slots visible",
  "未启用": "Disabled",
  "开": "on",
  "关": "off",
  "抽取": "Extraction",
  "任务状态": "Task status",
  "实时快照": "Live snapshot",
  "数据分类": "Classification",
  "合规审计": "Compliance audit",
  "记忆来源": "Memory source",
  "人工干预量": "Manual intervention",
  "记忆状态": "Memory status",
  "本地索引 · 长期趋势观察对象": "Local index · long-term trend subject",
  "L3 后台写": "L3 background writes",
  "执行器与队列": "Executor and queue",
  "写模式": "Write mode",
  "待写": "Pending",
  "清理": "Cleanup",
  "剩余容量": "Capacity left",
  "队列": "Queue",
  "5min 吞吐": "5min throughput",
  "滑动窗口（{{total}} 次操作）· 失败率仅统计 append":
    "Sliding window ({{total}} ops) · failure rate counts append only",
  "append 写入": "append writes",
  "recall 检索": "recall queries",
  "次 / 分钟": "ops / min",
  "后端未提供逐格分布": "Backend did not provide per-cell data",
  "最近治理动作": "Recent governance actions",
  "查看全部 →": "View all →",
  "过去 24h": "Last 24h",
  "起 {{value}}": "from {{value}}",
  "24h 净增 {{delta}}": "24h net {{delta}}",
  "后端未提供 24h 趋势数据": "Backend did not provide 24h trend data",
  "下方为当前快照值，30s 刷新一次": "Showing the current snapshot, refreshed every 30s",
  "下次刷新 ·": "Next refresh ·",
  "较上次刷新": "vs last refresh",
  "增加 {{delta}}": "+{{delta}}",
  "减少 {{delta}}": "-{{delta}}",
  "过去 24 小时有效记忆数趋势": "Active memories over the last 24 hours",
  "{{label}} 过去 24h 趋势": "{{label}} over the last 24h",
  "过去 5 分钟 append 写入分布": "append writes over the last 5 minutes",
  "过去 5 分钟 recall 检索分布": "recall queries over the last 5 minutes",
  "当前已索引 {{total}} 条有效记忆，覆盖 {{normal}} 条普通记忆与 {{personal}} 条个人偏好。":
    "{{total}} active memories are indexed, covering {{normal}} normal memories and {{personal}} personal preferences.",
  "ACTIVE MEMORIES · 实时索引": "ACTIVE MEMORIES · live index",
  "SYSTEM PULSE · 系统脉搏": "SYSTEM PULSE",
  "NEEDS ATTENTION · 需关注": "NEEDS ATTENTION",

  // ── memories ─────────────────────────────────────────────────────────
  "INDEXED MEMORIES · 索引记忆总数": "INDEXED MEMORIES · total indexed",
  "用户 ID": "User ID",
  "范围（默认全部）": "Scope (all by default)",
  "检索": "Search",
  "Quick switch": "Quick switch",
  "记忆状态筛选": "Memory status filter",
  "已加载 {{count}} 条记忆，共 {{total}} 条":
    "{{count}} memories loaded, {{total}} in total",
  "按回车或空格打开详情": "Press Enter or Space to open details",
  "没有匹配的记忆": "No matching memories",
  "还没有记忆": "No memories yet",
  "试试放宽筛选条件，或用「清空」回到全量视图。":
    "Try widening the filters, or use \"Clear\" to see everything.",
  "记忆会在对话抽取后出现在这里。":
    "Memories show up here after extraction from conversations.",
  "清空筛选": "Clear filters",
  "键盘：": "Keyboard:",
  "移动": "Move",
  "选中": "Select",
  "打开详情": "Open details",
  "选择记忆 {{id}} 以便对比": "Select memory {{id}} for comparison",
  "从未召回": "never recalled",
  "召回 {{count}}×": "recall {{count}}×",
  "无槽位": "no slot",
  "分页": "Pagination",
  "第 {{page}} / {{pages}} 页 · 共 {{total}} 条": "Page {{page}} / {{pages}} · {{total}} total",
  "共 {{total}} 条": "{{total}} total",
  "{{count}} 条已选": "{{count}} selected",
  "条已选": "selected",
  "对比": "Compare",
  "请选择恰好 2 条以对比": "Pick exactly 2 to compare",
  "MEMORY ·": "MEMORY ·",

  // ── tasks ────────────────────────────────────────────────────────────
  "此任务由回收机制收敛 · 非业务错误":
    "This task was closed by the reclaimer · not a business error",
  "收起 {{id}} 详情": "Collapse details for {{id}}",
  "展开 {{id}} 详情": "Expand details for {{id}}",
  "{{id}}（点击复制）": "{{id}} (click to copy)",
  "复制任务 ID {{id}}": "Copy task ID {{id}}",
  "已复制任务 ID": "Task ID copied",
  "已重试 {{count}} 次，5 次后进入死信":
    "Retried {{count}} times, dead-lettered after 5",
  "已重试 {{count}} 次 · 5 次后进入死信": "Retried {{count}}× · dead-lettered after 5",
  "无错误": "No error",
  "任务状态筛选": "Task status filter",
  "当前筛选下没有任务": "No tasks match this filter",
  "试试切换到其他状态（全部/运行中/失败/死信），或刷新等待新任务。":
    "Try another status (All / Running / Failed / Dead letter), or refresh for new tasks.",
  "第 {{page}} 页 · 本页 {{count}} 个任务": "Page {{page}} · {{count}} tasks on this page",
  " · 还有更多": " · more available",
  " · 已到底": " · end reached",
  "任务": "Tasks",

  // ── govern ───────────────────────────────────────────────────────────
  "正在提交「{{title}}」· 请勿重复提交": "Submitting \"{{title}}\" · do not submit again",
  "操作": "operation",
  "移动端仅可查看": "View-only on mobile",
  "治理操作请在桌面端执行": "Run governance actions from the desktop.",
  "治理操作类型": "Governance action type",
  "删除记忆": "Delete memory",
  "按范围删除指定用户的记忆并留下删除屏障；用户全局删除不可逆。":
    "Delete a user's memories by scope and leave a delete barrier; a user-wide delete is irreversible.",
  "删除范围": "Delete scope",
  "单条=精准删除一条记忆；会话=删一个 session 的所有记忆；用户全局=删该用户所有记忆且不可逆。":
    "Memory = one specific memory; Session = every memory of one session; User-wide = every memory of the user, irreversible.",
  "单条记忆": "Single memory",
  "整个会话": "Whole session",
  "用户全局（不可逆）": "User-wide (irreversible)",
  "记忆 ID": "Memory ID",
  "从记忆浏览器可复制；模糊匹配将精确到单条。":
    "Copy it from the memory browser; fuzzy matches resolve to a single memory.",
  "会话 ID": "Session ID",
  "复述该用户 ID 以确认（不可逆操作）": "Retype this user ID to confirm (irreversible)",
  "输入 {{user}} 后按钮才会启用。": "Type {{user}} to enable the button.",
  "与上方用户 ID 不一致，请重新输入。": "Does not match the user ID above — retype it.",
  "用户全局删除将抹除该用户全部记忆，且审计记录中标记为不可恢复。":
    "A user-wide delete wipes every memory of that user and marks the audit entry unrecoverable.",
  "操作 ID": "Operation ID",
  "幂等键。同一份表单内容重复提交会复用同一个任务不会重复执行；改内容才换新键。留空自动生成。":
    "Idempotency key. Resubmitting the same form reuses the same task; changing the form gets a new key. Leave empty to auto-generate.",
  "执行后进入后台任务队列，结果可在任务监控页跟踪。":
    "Runs as a background task; track it on the Tasks page.",
  "{{title}} 已提交": "{{title}} submitted",
  "任务 {{id}} · 后台执行中": "Task {{id}} · running in the background",
  "已进入后台任务队列": "Queued as a background task",
  "查看任务": "View task",
  "{{title}} 失败": "{{title}} failed",
  "将删除 {{user}} 的全部记忆并留下删除屏障，操作不可逆。":
    "Deletes every memory of {{user}} and leaves a delete barrier — irreversible.",
  "将对 {{user}} 执行 {{scope}}删除。": "Deletes ({{scope}}) for {{user}}.",
  "单条": "single memory",
  "会话": "session",
  "执行删除": "Run delete",
  "更新记忆正文": "Update memory text",
  "覆写指定记忆的文本内容，原内容进入审计留痕。":
    "Overwrite the text of a memory; the previous text is kept in the audit trail.",
  "目标用户 ID。": "Target user ID.",
  "要覆写的记忆 ID。": "Memory ID to overwrite.",
  "新的记忆正文": "New memory text",
  "将完整替换原内容；原内容会进审计可恢复。":
    "Replaces the content completely; the old content is recoverable from the audit trail.",
  "幂等键。同一份表单内容重复提交会复用同一个任务；留空自动生成。":
    "Idempotency key. Resubmitting the same form reuses the same task. Leave empty to auto-generate.",
  "将更新记忆 {{id}} 的正文。": "Updates the text of memory {{id}}.",
  "执行更新": "Run update",
  "重建记忆索引": "Rebuild memory index",
  "从 journal 原文重放，重建 L2 摘要与 L3 长期索引。":
    "Replays the raw journal to rebuild the L2 summary and the L3 long-term index.",
  "会话 ID（可选）": "Session ID (optional)",
  "留空重建该用户所有会话；填写则仅重建该会话。":
    "Leave empty to rebuild every session of that user; fill it to rebuild one session.",
  "重建 L2 摘要": "Rebuild L2 summary",
  "L2 是记忆的浓缩摘要；开启会重新生成。":
    "L2 is the condensed summary; turning it on regenerates it.",
  "重建 L3 索引": "Rebuild L3 index",
  "L3 是长期向量索引；开启会重新嵌入并入库。":
    "L3 is the long-term vector index; turning it on re-embeds and re-indexes.",
  "重建耗时与用户记忆量成正比，结果可在任务监控页跟踪。":
    "Rebuild time scales with the user's memory count; track it on the Tasks page.",
  "将对 {{user}}{{session}} 执行重建（L2: {{l2}}，L3: {{l3}}）。":
    "Rebuilds {{user}}{{session}} (L2: {{l2}}, L3: {{l3}}).",
  " 会话 {{session}}": " session {{session}}",
  "执行重建": "Run rebuild",
  "确认执行：{{title}}": "Confirm: {{title}}",
  "确认执行": "Confirm",
  "提交后可在": "After submitting, track it on the",
  "跟踪执行状态。": "page.",

  // ── audit ────────────────────────────────────────────────────────────
  "字段说明": "Field help",
  "审计日志是只读留痕，所有治理操作都会自动记录到这里，不可篡改。":
    "The audit log is read-only: every governance action is recorded here and cannot be altered.",
  "复制目标 ID {{target}}": "Copy target ID {{target}}",
  "已复制目标 ID": "Target ID copied",
  "详情": "Details",
  "（{{count}} 字段）": "({{count}} fields)",
  "由": "by",
  "执行": "performed",
  "动作筛选": "Action filter",
  "审计时间轴": "Audit timeline",
  "已显示 {{count}} 条": "{{count}} shown",
  "加载更多审计记录": "Load more audit entries",
  "加载更多（+50）": "Load more (+50)",
  "暂无审计记录": "No audit entries yet",
  "该筛选条件下还没有任何操作记录。试试切换动作类型或扩大时间范围。":
    "No operations match this filter yet. Try another action type or widen the time range.",
  "FILTERED BY": "FILTERED BY",

  // ── config ───────────────────────────────────────────────────────────
  "搜索配置项": "Search configuration",
  "搜索配置项名称 / 别名（如「数据库」「向量库」)…":
    "Search by key name or alias (e.g. \"database\", \"vector\")…",
  "提示：支持中英文搜索 + 分组别名。例如搜「数据库」命中 PostgreSQL，搜「向量库」命中 Milvus。":
    "Search matches both Chinese and English names plus group aliases, e.g. \"database\" hits PostgreSQL and \"vector\" hits Milvus.",
  "环境": "Environment",
  "项": "items",
  "敏感字段：值已脱敏，不回明文。": "Sensitive field: the value is masked and never returned in plaintext.",
  "敏感字段 {{name}}：值已脱敏，不回明文": "Sensitive field {{name}}: value masked, never plaintext",
  "配置项": "configuration value",
  "没有匹配的配置项": "No matching configuration items",
  "试试别的搜索词，或用别名（如「数据库」命中 PostgreSQL、「向量库」命中 Milvus)。":
    "Try another search term or an alias (\"database\" hits PostgreSQL, \"vector\" hits Milvus).",
  "应用标识": "App identity",
  "数据库": "Database",
  "记忆引擎": "Memory engine",
  "L2 摘要": "L2 summary",
  "遗忘衰减": "Decay",
  "任务治理": "Task governance",
  "治理台": "Console",
  "API 工作池": "API worker pool",
  "日志": "Logging",
  "可观测": "Observability",

  // ── integration page ─────────────────────────────────────────────────
  "业务端点": "Business endpoints",
  "管理端点": "Admin endpoints",
  "业务面免鉴权": "Business plane needs no auth",
  "管理面免鉴权": "Admin plane needs no auth",
  "信任边界 = 网络边界": "Trust boundary = network boundary",
  "同样只靠内网可达性": "Also relies only on internal reachability",
  "Idempotency-Key": "Idempotency-Key",
  "仅写操作 · 24h 缓存": "Writes only · 24h cache",
  "错误码 TB-1xxx": "Error codes TB-1xxx",
  "标准化错误响应": "Standardised error responses",
  "信任边界": "Trust boundary",
  "写入语义与幂等": "Write semantics and idempotency",
  "异步写入（默认）": "Async writes (default)",
  "返回": "Returns",
  "，L3 抽取在后台执行。轮询": ", with L3 extraction running in the background. Poll",
  "取终态：completed / failed / dead_letter。": "for the terminal state: completed / failed / dead_letter.",
  "同步写入（memory_l3_write_mode=sync）": "Sync writes (memory_l3_write_mode=sync)",
  "，L3 已落盘，无需再轮询任务。其余状态（already_done / running / failed）按响应体":
    ", L3 is persisted and there is no task to poll. Other states (already_done / running / failed) follow the response",
  "字段判断。": "field.",
  "Idempotency-Key（仅写操作）": "Idempotency-Key (writes only)",
  "只对": "Applies only to",
  "写入一条事件": "Append an event",
  "召回相关记忆": "Recall memories",
  "调用管理端点": "Call an admin endpoint",
  "必填字段：request_id、user_id、session_id、event[event_id, source, role, payload,":
    "Required fields: request_id, user_id, session_id, event[event_id, source, role, payload,",
  "occurred_at]；namespace、memory_type 与 metadata 可选。event_id 即幂等锚点，必须全局唯一。完整 schema 见":
    "occurred_at]; namespace, memory_type and metadata are optional. event_id is the idempotency anchor and must be globally unique. Full schema in",
  "，接口文档见": ", API docs in",
  "错误码": "Error codes",
  "标准化错误码": "Error codes",
  "标准化错误码：错误码 / HTTP 状态 / 语义": "Error codes: code / HTTP status / meaning",
  "方法": "Method",
  "路径": "Path",
  "说明": "Description",
  "语义": "Meaning",
  "复制代码": "Copy code",
  "业务端点清单（{{count}} 个）": "Business endpoints ({{count}})",
  "管理端点清单（{{count}} 个）": "Admin endpoints ({{count}})",
  "鉴权：无。业务面不做调用方鉴权，靠内网可达性约束调用方。":
    "Auth: none. The business plane does not authenticate callers; reachability on the internal network constrains them.",
  "鉴权：无。管理面同样只靠内网可达性约束调用方。":
    "Auth: none. The admin plane likewise relies only on internal reachability.",
  // 端点表第一行的描述 —— 旧实现里少了「写入」两个字，与后面那条
  // 「一条原始事件…」不是同一个 key，英文界面会静默回退成中文。
  "写入一条原始事件（event_id 即幂等锚点），触发 L1/L2 更新与 L3 沉淀":
    "Append one raw event (event_id is the idempotency anchor), triggering L1/L2 updates and L3 extraction",
  // 擦除后不可重写 / 限流 / operation_id 三段正文（原先是裸 JSX 文本，
  // 英文界面整段漏中文）。
  "某轮被": "Once a round has been",
  "物理擦除后，重放同一": "physically erased, replaying the same",
  "会返回 409（TB-1005，round_id conflict）——调用方必须换一个新的":
    "returns 409 (TB-1005, round_id conflict) — the caller has to use a new",
  "。": ".",
  "业务面按客户端 IP 分桶：600 请求/分钟、突发 50。超限返回 429（TB-1007）并带":
    "The business plane buckets by client IP: 600 requests/min with a burst of 50. Over the limit returns 429 (TB-1007) with a",
  "头，调用方应退避重试。": "header; callers should back off and retry.",
  "删除 / 下架 / 擦除 / 编辑 / 重建在请求体里带":
    "Delete / suppress / erase / edit / rebuild carry",
  "，同一 operation_id 的重复提交会合并到同一个后台任务，与 Idempotency-Key 是两套机制。":
    " in the request body; repeated submissions with the same operation_id merge into one background task — a separate mechanism from Idempotency-Key.",
  // curl 示例里的注释（示例数据保持中文，那是「用户说的话」）。
  "# 写入一条事件（写操作，带幂等键）": "# Append an event (a write; carries an idempotency key)",
  "# 异步模式下返回 status=\"accepted\"，轮询任务取终态":
    "# Async mode returns status=\"accepted\"; poll the task for its terminal state",
  "# 召回记忆（读操作：不带幂等键，不进幂等缓存）":
    "# Recall memory (a read: no idempotency key, never enters the idempotency cache)",
  "# 管理面：内网直连，无鉴权头": "# Admin plane: direct over the internal network, no auth header",
  "一条原始事件（event_id 即幂等锚点），触发 L1/L2 更新与 L3 沉淀":
    "Append one raw event (event_id is the idempotency anchor), triggering L1/L2 updates and L3 extraction",
  "按 user / session / query 召回 L1/L2/L3 记忆，返回降级状态与原因":
    "Recall L1/L2/L3 memory by user / session / query, with degradation state and reasons",
  "编辑单条 ACTIVE 长期记忆，并把相关 L1/L2 置脏":
    "Edit one ACTIVE long-term memory and mark the related L1/L2 stale",
  "按单条 / 会话 / 用户全局范围删除记忆": "Delete memory by single memory / session / user-wide scope",
  "逻辑下架：不再进入召回，原文与墓碑保留以供审计":
    "Logical takedown: excluded from recall while the text and tombstone are kept for audit",
  "物理擦除 L1 轮次原文、L2 摘要正文、L3 索引与后端向量":
    "Physically erase L1 round text, L2 summary text, the L3 index and backend vectors",
  "列出该 namespace 下已注册的记忆类型与策略（TTL / 分类 / 冲突 / 召回预算）；接入方靠它在运行时知道能写哪些类型":
    "List the memory types registered for this namespace and their policies (TTL / classification / conflict / recall budget); integrations use it to learn at runtime which types they may write",
  "列出可编辑 / 可删除的长期记忆（query: user_id 必填）":
    "List editable / deletable long-term memories (query: user_id required)",
  "查询单条长期记忆详情（query: user_id 必填）":
    "Fetch one long-term memory (query: user_id required)",
  "查询后台任务终态（需要 user_id / namespace，只返回归属该用户的任务）":
    "Fetch a background task's terminal state (requires user_id / namespace; only returns tasks owned by that user)",
  "导出可离线核验的记忆谱系报告（策略版本、保留期摘要与擦除证明）":
    "Export a memory lineage report verifiable offline (policy versions, retention summary, erase proofs)",
  "L3 后台写队列状态：写模式 / 线程数 / 剩余容量":
    "L3 background write queue status: write mode / worker count / remaining capacity",
  "总览聚合：状态计数、分布、5min 吞吐、Top-5 失败任务、最近审计":
    "Overview aggregate: status counts, distributions, 5min throughput, top-5 failed tasks, recent audit",
  "任务列表：按状态 / 年龄过滤，分页": "Task list: filter by status / age, paginated",
  "记忆检索：本地索引的多用户只读视图": "Memory search: multi-user read-only view of the local index",
  "来源反链：记忆条目 + 指向的回合原文": "Source back-link: the memory entry plus the round text it points at",
  "受控删除（幂等语义同业务路由）+ 审计留痕":
    "Governed delete (same idempotency semantics as the business route) + audit entry",
  "受控更新单条记忆 + 审计留痕（只记长度与指纹，不记正文）":
    "Governed update of one memory + audit entry (records length and digest only, never the text)",
  "触发 L2 / L3 重建 + 审计留痕": "Trigger an L2 / L3 rebuild + audit entry",
  "审计查询：created_at 倒序分页，只读不可篡改":
    "Audit query: newest-first, paginated, read-only and append-only",
  "维护：回收僵死的 running 任务为 failed": "Maintenance: reclaim stuck running tasks as failed",
  "运行时身份：uptime、alembic head、连接池、关键开关":
    "Runtime identity: uptime, alembic head, connection pool, feature flags",
  "运行配置只读视图（敏感值脱敏，不回明文）":
    "Read-only runtime configuration (sensitive values masked, never plaintext)",
  "逐份试载 memory type profile 目录下的全部配置文件，返回每份的 ok / error（遮蔽关系不继承）":
    "Trial-load every profile file in the memory type profile directory and report ok / error per file (shadowing is not inherited)",
  "请求业务规则校验失败": "Request failed a business-rule validation",
  "fail-closed 拒绝（敏感内容策略拦截）": "Rejected fail-closed (sensitive-content policy)",
  "资源不存在（记忆 / 记忆项 / 任务）": "Resource not found (memory / memory item / task)",
  "冲突：幂等键复用不同请求体、擦除后重写同一轮次":
    "Conflict: an idempotency key reused with a different body, or a round rewritten after erase",
  "请求体语义校验失败（字段缺失或类型错误）":
    "Request body failed semantic validation (missing field or wrong type)",
  "限流：按客户端 IP 分桶，超限带 Retry-After":
    "Rate limited: bucketed by client IP, with Retry-After on overflow",
  "服务内部错误": "Internal server error",
  "上游依赖故障（Milvus / Mem0）": "Upstream dependency failure (Milvus / Mem0)",
  "服务过载或依赖未就绪": "Service overloaded or a dependency is not ready",

  // ── palette / shortcuts / onboarding / dialogs ───────────────────────
  "命令面板": "Command palette",
  "输入页面名筛选，方向键选择，回车跳转，Esc 关闭。":
    "Type to filter page names, use arrow keys to pick, Enter to jump, Esc to close.",
  "跳转到页面...": "Jump to a page…",
  "命令面板搜索": "Command palette search",
  "可跳转的页面": "Pages you can jump to",
  "没有匹配的页面": "No matching pages",
  "↑↓ 选择 · ↵ 跳转 · esc 关闭": "↑↓ select · ↵ jump · esc close",
  "总览 Overview": "Overview",
  "记忆浏览器 Memory Browser": "Memory Browser",
  "任务监控 Tasks": "Tasks",
  "治理操作 Govern": "Governance",
  "审计日志 Audit": "Audit Log",
  "系统配置 Config": "Configuration",
  "接入协议 Integration": "Integration Contract",
  "QUICK NAVIGATION": "QUICK NAVIGATION",
  "键盘快捷键": "Keyboard shortcuts",
  "当前页面可用的键盘快捷键列表。": "Keyboard shortcuts available on this page.",
  "SHORTCUTS": "SHORTCUTS",
  "命令面板（搜索 + 跳转）": "Command palette (search + jump)",
  "打开快捷键列表": "Open the shortcuts list",
  "列表中下移": "Move down the list",
  "列表中上移": "Move up the list",
  "跳到首行 / 末行": "Jump to first / last row",
  "打开当前行详情": "Open the current row",
  "选中 / 取消选中当前行": "Select / deselect the current row",
  "全选当前页": "Select the whole page",
  "关闭弹层 / 清除选择": "Close overlay / clear selection",

  // ── onboarding ───────────────────────────────────────────────────────
  "一目了然看系统健康：有效记忆、失败任务、队列水位。":
    "System health at a glance: active memories, failed tasks, queue level.",
  "KPI 旁的 sparkline 是过去 24h 趋势；下方热力图是 5min 粒度。":
    "The sparkline beside each KPI is the last 24h trend; the heatmap below is 5-minute buckets.",
  "搜索、筛选、查看每条记忆的来源反链（journal 原文）。":
    "Search, filter, and open each memory's source back-link (the raw journal).",
  "点击任意记忆行打开详情；ⓘ 图标解释每个字段含义。":
    "Click any memory row for details; the ⓘ icon explains each field.",
  "查看后台任务：运行中 / 失败 / 死信，展开行看错误。":
    "Background tasks: running / failed / dead letter; expand a row for errors.",
  "失败任务的重试次数 5 次后自动进入死信队列。":
    "A failed task is dead-lettered after 5 retries.",
  "删除 / 更新 / 重建记忆。所有操作审计留痕。":
    "Delete / update / rebuild memories. Every action is audited.",
  "用户全局删除需要复述 user_id 确认，不可逆。":
    "A user-wide delete requires retyping user_id and is irreversible.",
  "所有治理操作的完整时间轴记录，只读。":
    "The full timeline of every governance action, read-only.",
  "每条记录可展开查看操作详情 JSON。": "Expand each entry for its detail JSON.",
  "运行时配置只读视图，敏感值已脱敏。":
    "Read-only runtime configuration with sensitive values masked.",
  "搜索支持别名：搜「数据库」命中 PostgreSQL。":
    "Search supports aliases: \"database\" hits PostgreSQL.",
  "什么是「记忆」?": "What is a \"memory\"?",
  "AI 从对话中自动抽取的用户事实、偏好或事件。每条记忆有生命周期（有效 / 已取代 / 已删除 / 已抑制）。":
    "A user fact, preference, or event extracted from conversations. Every memory has a lifecycle (active / superseded / deleted / suppressed).",
  "「来源反链」是什么？": "What is a \"source back-link\"?",
  "每条记忆都可以追溯到生成它的原始对话轮次，确保记忆有据可查。":
    "Every memory traces back to the conversation rounds it was taken from, so it can be verified.",
  "「冲突槽位」怎么理解？": "What is a \"conflict slot\"?",
  "同类偏好归类位置（如 dietary=饮食偏好）。新记忆会替换槽位中的旧记忆，旧的标为「已取代」。":
    "A slot for one class of preference (e.g. dietary). A new memory replaces the old one in that slot, marking the old one superseded.",
  "「L2 / L3」是什么？": "What are L2 / L3?",
  "L2 = 记忆的浓缩摘要（供模型快速理解上下文）；L3 = 长期向量索引（供语义检索）。":
    "L2 = a condensed summary for fast model context; L3 = the long-term vector index for semantic recall.",
  "记忆治理台 · 快速上手": "Thinkback Console · Quick tour",
  "Thinkback 帮你管理 AI 从对话中自动抽取的「记忆」。以下是 6 个核心页面和你需要知道的概念。":
    "Thinkback manages the memories AI extracts from conversations. Here are the 6 core pages and the concepts you need.",
  "步骤 {{index}}": "Step {{index}}",
  "跳过": "Skip",
  "下一步": "Next",
  "开始使用": "Get started",
  "WELCOME TO THINKBACK": "WELCOME TO THINKBACK",

  // ── memory detail / compare ──────────────────────────────────────────
  "并排比较": "Side by side",
  "COMPARISON · 记忆对比": "COMPARISON",
  "LEFT": "LEFT",
  "RIGHT": "RIGHT",
  "差异摘要": "Difference summary",
  "文本内容": "Text",
  "不同": " differs",
  "一致": " matches",
  "摘要": "Summary",
  "概要": "Summary",
  "来源反链": "Source",
  "记忆当前是否在用。有效=正常使用；已取代=被新版本替换但仍可查；已删除=软删除（可恢复）；已抑制=被人工标记不可检索。":
    "Whether the memory is in use. Active = normal; Superseded = replaced by a newer version but still readable; Deleted = soft-deleted (recoverable); Suppressed = manually marked unrecallable.",
  "同一类偏好在系统里的归类位置（如 dietary=饮食偏好）。冲突时新记忆会替换槽位里的旧记忆，旧记忆自动标为已取代。":
    "Where this class of preference lives in the system (e.g. dietary). A conflicting memory replaces the old one in the slot and marks it superseded.",
  "记忆的类型标签，如 preference=偏好、fact=事实、person=人物、event=事件。":
    "The memory's type label, e.g. preference, fact, person, event.",
  "记忆分类": "Memory type",
  "敏感等级": "Classification",
  "数据合规等级：普通=一般信息；个人=可识别到个人；敏感=健康/财务等；受限=最高保护，默认不可召回。":
    "Data classification: Normal = general; Personal = identifies a person; Sensitive = health/financial; Restricted = strongest protection, not recallable by default.",
  "生效时刻": "Valid from",
  "从这一刻起这条记忆被系统视为有效；在此之前的相关事实以新记忆为准。":
    "From this moment the memory counts as valid; earlier facts yield to it.",
  "失效时刻": "Valid until",
  "从这一刻起这条记忆不再被召回（但仍可查）；为空表示永久有效。":
    "From this moment the memory is no longer recalled (still readable); empty means valid forever.",
  "到期时刻": "Expires at",
  "TTL 到期时刻；为空表示永不过期。已过期时状态不会自动变成已删除（便于事后查看与擦除），需要自己判断是否仍然有效。":
    "TTL expiry; empty means it never expires. An expired memory is not auto-deleted (so it can be inspected and erased), so judge for yourself whether it still holds.",
  "（已过期）": " (expired)",
  "（{{scope}}）": " ({{scope}})",
  "{{target}}（点击复制）": "{{target}} (click to copy)",
  " · 可能还有更多": " · more available",
  "（{{count}}）": " ({{count}})",
  "最近召回": "Last recalled",
  "最近一次被模型在生成回复时引用到此记忆的本地时间。":
    "Local time when a model last cited this memory in a reply.",
  "召回次数": "Recall count",
  "累计被模型在生成回复时引用的次数；数字越大说明这条记忆越关键。":
    "How many times a model has cited this memory in replies; higher means more important.",
  "后端记忆 ID": "Backend memory ID",
  "存储层（Milvus / Postgres）里的真实 ID；治理台 ID 仅是前端展示用，后端 ID 才是持久化键。":
    "The real ID in the storage layer (Milvus / Postgres); the console ID is only for display, the backend ID is the persistence key.",
  "来源回合数": "Source rounds",
  "生成这条记忆时引用的对话轮数；≥1 表明有 journal 原文可追溯（来源反链 tab 可看）。":
    "Conversation rounds this memory was taken from; ≥1 means the raw journal can be traced (see the Source tab).",
  "记忆文本": "Memory text",
  "无法加载来源回合": "Cannot load source rounds",
  "无 journal 原文反链（可能来自本地槽位回填或历史数据）":
    "No raw journal back-link (may come from a local slot backfill or legacy data)",
  "会话 {{id}}": "session {{id}}",
  "治理操作（删除 / 更新）在治理操作台执行，操作将记录审计。":
    "Delete / update actions run on the Governance page and are audited.",
  "前往治理操作台处理此记忆": "Open this memory in Governance",
  "已复制记忆 ID": "Memory ID copied",
  "复制记忆 ID": "Copy memory ID",

  // ── integration page (long form) ─────────────────────────────────────
  "{{title}} 代码示例": "{{title}} code sample",
  "业务端点 {{path}} 不做调用方鉴权：没有 API Key、没有 Scope、没有 {{tenant}}。服务假定调用方位于受控内网，信任边界就是网络边界（k8s NetworkPolicy 默认拒绝 + 服务不对公网暴露）。":
    "Business endpoints {{path}} do not authenticate callers: no API key, no scope, no {{tenant}} header. The service assumes callers sit on a controlled internal network — the trust boundary is the network boundary (k8s NetworkPolicy deny-by-default plus no public exposure).",
  "管理端点 {{path}} 同样不做调用方鉴权：没有 Bearer token，也没有 fail-closed 的 503。它能删任意用户全部记忆、触发重建，因此必须由网络边界兜住。":
    "Admin endpoints {{path}} do not authenticate callers either: no Bearer token, no fail-closed 503. They can delete every memory of any user and trigger rebuilds, so the network boundary has to hold.",
  "v1 公开 API（{{path}}、API Key、Scope、租户头）已下线，本页只描述当前契约，不提供任何写操作。":
    "The v1 public API ({{path}}, API keys, scopes, tenant headers) is retired. This page describes the current contract only and performs no writes.",
  "只对 /v2/memory/* 的写操作生效，缓存 24h：同 key 同 body 回放上次响应（带 X-Idempotent-Replay），同 key 不同 body → 409。/v2/memory/recall 是读路径，不进缓存，也不接受幂等键。":
    "Applies only to writes under /v2/memory/*, cached for 24h: same key and same body replays the previous response (with X-Idempotent-Replay), same key with a different body → 409. /v2/memory/recall is a read path: it never enters the cache and rejects idempotency keys.",
  "擦除后不可重写": "No rewrite after erase",
  "限流（429）": "Rate limit (429)",
  "业务级幂等键 operation_id": "Business-level idempotency key: operation_id",
  "必填字段：request_id、user_id、session_id、event[event_id, source, role, payload, occurred_at]；namespace、memory_type 与 metadata 可选。event_id 即幂等锚点，必须全局唯一。完整 schema 见":
    "Required fields: request_id, user_id, session_id, event[event_id, source, role, payload, occurred_at]; namespace, memory_type and metadata are optional. event_id is the idempotency anchor and must be globally unique. Full schema in",

  // ── memory detail ────────────────────────────────────────────────────
  "冲突槽位": "Conflict slot",

  "要操作的目标用户唯一标识。": "Unique identifier of the target user.",
  "业务面 /v2/memory/* · 管理面 /admin/api/* · 内网部署，全部端点免鉴权":
    "Business plane /v2/memory/* · admin plane /admin/api/* · internal deployment, no endpoint requires auth",

  // ── memory graph ──────────────────────────────────────────────────
  "记忆图谱": "Memory Graph",
  "记忆图谱 Memory Graph": "Memory Graph",
  "记忆": "Memory",
  "槽位": "Slot",
  "来源会话": "Source session",
  // 实体边（B7(a) / ADR-0042）：图谱的第四类节点 —— 这条事实讲哪个实体。
  "实体": "Entity",
  "用户 / 槽位 / 来源会话": "User / Slot / Source session",
  // 图例分两行：NODES（形状 = 维度）与 EDGES（线型 = 关系类型）。
  "归属": "Ownership",
  "槽位冲突": "Slot conflict",
  // 布局说明：读者需要知道簇与泳道各是什么，否则看不懂图的分区。
  "左边每一格是一个用户，格内是它的记忆；右侧泳道是共享骨架（会话 / 槽位 / 实体）。标签按连接数排序，挤不下的不画 —— 完整列表在右侧。":
    "Each box on the left is one user, with its memories inside; the lanes on the right are the shared skeleton (sessions / slots / entities). Labels are ranked by connection count and dropped when they would collide — the full list is on the right.",
  // 实体维度（B7(a) / ADR-0042）：这条事实讲哪个实体。
  "{{count}} 个实体": "{{count}} entities",
  "实体（这条事实讲什么）": "Entity (what this fact is about)",
  "无法加载记忆图谱": "Cannot load the memory graph",
  "还没有可画的记忆": "No memories to draw yet",
  "本页没有取到记忆条目。先去接入协议页写入一轮对话，再回来看结构。":
    "No memory items were returned for this page. Write a conversation round through the integration page first, then come back for the structure.",
  "本图取样自最近一页记忆（最多 {{limit}} 条）":
    "This graph samples the most recent page of memories (at most {{limit}})",
  "{{count}} 条记忆": "{{count}} memories",
  "{{count}} 个用户": "{{count}} users",
  "{{count}} 个槽位": "{{count}} slots",
  "{{count}} 个来源会话": "{{count}} source sessions",
  "{{count}} 条无槽位、无来源引用": "{{count}} with no slot and no source reference",
  "{{count}} 个邻居": "{{count}} neighbors",
  "查看详情": "View detail",
  "去治理台": "Open in governance",
  "取消选中": "Clear selection",
  "全部节点": "All nodes",
  // 图谱的搜索 / 问答 / 路径面板（ADR-0039 §8.2）
  "搜记忆正文 / 槽位 / 会话 / 用户": "Search memory text / slot / session / user",
  "在图谱里搜索": "Search in the graph",
  "图里没有匹配「{{query}}」的节点。": "No node in the graph matches “{{query}}”.",
  "这些问题都能从图里直接算出来 —— 答案不是生成的，是结构事实。":
    "These questions are computed from the graph — the answers are structural facts, not generated text.",
  "起点": "From",
  "取消起点": "Clear start",
  "把当前选中设为路径起点": "Use the current selection as the path start",
  "取消路径": "Clear path",
  "取消路径起点": "Clear path start",
  // 证据链光路（ADR-0039 §8.3）
  "这条记忆的来源链：{{count}} 个来源回合": "Evidence chain for this memory: {{count}} source rounds",
  "记忆来源链": "Memory evidence chain",
  "这条记忆（抽取出的事实）": "This memory (the extracted fact)",
  "来源回合（journal 原文）": "Source round (journal original)",
  "L2 摘要是会话级聚合，不按单条记忆反链 —— 它不在这条链上，而是在同一会话的上下文里。":
    "L2 summaries are session-level aggregates and are not back-linked per memory — they live in the same session's context instead.",
  "这两个节点在图里没有连起来的路径（图只覆盖一页记忆，不连通不代表没有关系）。":
    "These two nodes have no connecting path in the graph (the graph covers one page of memories — no path does not mean no relation).",
  "正文匹配": "text match",
  "槽位匹配": "slot match",
  "会话匹配": "session match",
  "用户匹配": "user match",
  "谁的记忆最多？": "Who has the most memories?",
  "哪些槽位有多条记忆？": "Which slots hold more than one memory?",
  "哪些会话贡献了多条记忆？": "Which sessions contributed more than one memory?",
  "哪些记忆没有槽位也没有来源？": "Which memories have neither slot nor source?",
  "点击图上或下面列表里的节点，查看它连着哪些用户、槽位与会话。":
    "Select a node on the graph or in the list below to see which users, slots and sessions it connects to.",
};

export default en;
