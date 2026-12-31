"""审计链的库外锚定（ADR-0036）。

## 为什么链不够

哈希链防的是「**局部**改」：改一条就得把后面全部重算。链本身不阻止
攻击者重算 —— 他有整个库。

挡住重算的是**锚**：链头用 HMAC 签名，写进**库外**的文件。改库重算链 ⇒
新的链头 ⇒ 签名对不上（除非拿到密钥）。

所以分工是：

- **链** = 局部改动的自证（哪一条被改了）
- **锚** = 整体重算的终点（整条链被换过）

## 锚文件长什么样

JSONL，每行一条：

```json
{"version": 1, "recorded_at": "2026-12-31T02:00:00.000000Z", "head_hash": "…", "signature": "…", "entry_count": 42}
```

**逐行追加**而不是「覆盖当前链头」—— 覆盖会让旧锚消失。留着一串历史
锚点，才能看出「链头在某个时刻变过」这件事本身。

## 为什么锚在库外

锚在同一个库里 ⇒ 攻击者改库时顺手把锚也改了 ⇒ 什么也挡不住。

所以锚文件必须在**数据库之外**，且最好在**不同的存储介质**上（共享卷、
对象存储、另一台机器）。部署方自己决定放哪 —— 本模块只管读写格式。

## 密钥

HMAC 密钥由部署方提供，**不进仓库、不进数据库**。它应该：
- 至少 32 字节随机值；
- 存在与锚文件**不同的**位置（密钥在库里、锚在库外，或反之）；
- 轮换时保留旧密钥一段时间，否则旧锚会全部验不过。

密钥缺失时**不能降级成「无锚也算通过」** —— 那等于说「链头被人换过也没
关系」。核验器必须报「无法核验」并用**非零退出码**。

## 锚定时机

**每写一条审计就锚一次**是最严格的，但会产生大量文件追加。折中：
锚定可以是「每次写入」或「按间隔」（比如每 N 条或每 M 分钟），由部署方
配。**但两种情况下，链头推进与锚定之间必然有窗口** —— 窗口内的链头
没有锚，核验时要用**最近一个不晚于该链头的锚**。

本模块提供 :func:`find_anchor_for_head`，按链头匹配最近的锚 —— 窗口内的
链头因此仍可核验。
"""

from __future__ import annotations

import hmac
import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from thinkback.domain.audit_chain import sign_anchor

#: 锚文件的格式版本。
ANCHOR_FORMAT_VERSION = 1


@dataclass(frozen=True)
class AuditAnchor:
    """一条锚定记录。"""

    recorded_at: str
    head_hash: str
    signature: str
    entry_count: int

    def to_json(self) -> str:
        """序列化成一行 JSON（不含换行）。"""
        return json.dumps(
            {
                "version": ANCHOR_FORMAT_VERSION,
                "recorded_at": self.recorded_at,
                "head_hash": self.head_hash,
                "signature": self.signature,
                "entry_count": self.entry_count,
            },
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )

    @classmethod
    def from_json(cls, line: str) -> AuditAnchor:
        payload = json.loads(line)
        if not isinstance(payload, dict):
            raise ValueError("anchor line must be a JSON object")
        return cls(
            recorded_at=str(payload.get("recorded_at", "")),
            head_hash=str(payload.get("head_hash", "")),
            signature=str(payload.get("signature", "")),
            entry_count=int(payload.get("entry_count", 0)),
        )


def append_anchor(
    path: Path,
    *,
    head_hash: str,
    secret: bytes,
    entry_count: int,
    recorded_at: datetime | None = None,
) -> AuditAnchor:
    """把当前链头锚定到文件（追加一行）。

    **原子追加**：用 ``O_APPEND`` 打开并一次写完 —— 多个进程同时锚定
    不会互相截断。写完 ``fsync``，保证进程崩了也不丢锚（锚丢了就等于
    那一段链失去保护）。

    没有密钥时**抛错**，不静默跳过 —— 见模块说明「密钥缺失时不能降级」。
    """
    if not secret:
        raise ValueError("audit anchor secret is required")
    moment = recorded_at or datetime.now(UTC)
    recorded = moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f") + "Z"
    anchor = AuditAnchor(
        recorded_at=recorded,
        head_hash=head_hash,
        signature=sign_anchor(head_hash, secret=secret),
        entry_count=entry_count,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    line = (anchor.to_json() + "\n").encode("utf-8")
    handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(handle, line)
        os.fsync(handle)
    finally:
        os.close(handle)
    return anchor


def read_anchors(path: Path) -> list[AuditAnchor]:
    """读出全部锚定记录（按文件顺序）。

    文件不存在 ⇒ 空列表（**不是错误**）—— 还没锚定过是正常状态。
    读不出内容 ⇒ 抛错（文件坏了就是坏了，不能当成「没有锚」）。
    """
    if not path.exists():
        return []
    anchors: list[AuditAnchor] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        anchors.append(AuditAnchor.from_json(stripped))
    return anchors


def verify_anchor(anchor: AuditAnchor, *, secret: bytes) -> bool:
    """校验一条锚的签名。"""
    if not secret:
        return False
    expected = sign_anchor(anchor.head_hash, secret=secret)
    return hmac.compare_digest(expected, anchor.signature)


def find_anchor_for_head(
    anchors: list[AuditAnchor],
    *,
    entry_count: int,
) -> AuditAnchor | None:
    """找出能覆盖当前链头的锚。

    「覆盖」的定义：**锚记录的条数 ≤ 当前条数**。

    为什么按条数而不是按链头相等：链头推进与锚定之间有窗口（见模块
    说明）。窗口内的链头没有对应的锚，但**更早的那个锚仍然有效** ——
    它证明的是「到那个位置为止，链没被换过」。

    找不到就返回 ``None`` —— **核验器必须据此报「无锚」**，不能当作
    「校验通过」。
    """
    candidates = [anchor for anchor in anchors if anchor.entry_count <= entry_count]
    if not candidates:
        return None
    # 取「链头最靠后」的那条：条数最大的那条覆盖的范围最大。
    return max(candidates, key=lambda anchor: anchor.entry_count)


def parse_secret(raw: str) -> bytes:
    """把用户给的字符串转成 HMAC 密钥字节（**唯一的解码口径**）。

    为什么必须只有一个口径：仓库里有**两条**路径读同一个密钥 —— 配置
    （``Settings.memory_audit_anchor_secret``，传给仓储）与核验器
    （``load_secret_from_env``，读环境变量）。

    这里踩过一个**真实的坑**（端到端测试当场抓到）：核验器原来写
    「看起来像 hex 就按 hex 解，否则按原文」。于是一个 32 字符的密钥
    ``0123456789abcdef0123456789abcdef`` 恰好**也是合法 hex**：
    - 配置侧按 ``utf-8`` 解 ⇒ 32 字节；
    - 核验器侧按 hex 解 ⇒ 16 字节。
    两边算出不同的 HMAC ⇒ **链没被动过却报「锚签名不匹配 / 被篡改」**。

    所以规则改成**无歧义**的：
    - ``hex:`` 前缀 ⇒ 显式按十六进制解（明确声明这是编码后的密钥）；
    - ``base64:`` 前缀 ⇒ 显式按 base64 解；
    - 其它 ⇒ 一律按 **UTF-8 原文**处理，不做任何猜测。

    「猜编码」在密钥这种地方**永远**会出事：猜错的症状是误报篡改，
    而误报篡改比漏报更糟 —— 它会让人不再相信这条门禁。
    """
    stripped = raw.strip()
    if not stripped:
        return b""
    if stripped.startswith("hex:"):
        return bytes.fromhex(stripped[4:])
    if stripped.startswith("base64:"):
        import base64

        return base64.b64decode(stripped[7:])
    return stripped.encode("utf-8")


def load_secret_from_env(variable: str = "MEMORY_AUDIT_ANCHOR_SECRET") -> bytes:
    """从环境变量读 HMAC 密钥。

    支持 ``file:`` 前缀 —— 从文件读（适合 docker secret / k8s secret
    挂载）。文件里若是 ``hex:...`` / ``base64:...`` 前缀同样会按前缀解。

    密钥本身**不做编码猜测**（见 :func:`parse_secret`）：读不出来就是
    空字节（未配置），核验器会据此报「无密钥 ⇒ 无法核验」，而不是拿
    一个错密钥去算出一个「签名不匹配」再误报成篡改。
    """
    raw = os.environ.get(variable, "")
    if not raw:
        return b""
    stripped = raw.strip()
    if stripped.startswith("file:"):
        path = Path(stripped[5:]).expanduser()
        if not path.exists():
            return b""
        content = path.read_text(encoding="utf-8").strip()
        return parse_secret(content)
    return parse_secret(stripped)


def anchors_to_json(anchors: list[AuditAnchor]) -> str:
    """把锚列表序列化成 JSON（给 API 响应用）。"""
    return json.dumps(
        [
            {
                "recorded_at": anchor.recorded_at,
                "head_hash": anchor.head_hash,
                "signature": anchor.signature,
                "entry_count": anchor.entry_count,
            }
            for anchor in anchors
        ],
        ensure_ascii=False,
        indent=2,
    )
