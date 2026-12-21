"""zh_replay_eval.py 的契约测试。

这个脚本要接进真实栈 CI 门禁，所以它的「行为契约」必须先被钉住：
请求体字段、task_id 来源、判分口径、退出码。

为什么单独钉 task_id：脚本原先按自己的命名约定拼
``memory-extract:{run}-{round_id}``，而服务端真实格式是
``memory-extract:{round_id}``（service.py）。拼错的后果不是报错，
而是**轮询一个永远查不到的任务**，空转到 420 秒超时，然后报「未通过」——
一个看起来像「召回质量不达标」的错误，实际是自己的 bug。
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from tests.script.eval import zh_replay_eval as zh

# 服务端真实的任务 ID 格式（service.py: task_id = f"memory-extract:{round_id}"）。
REAL_TASK_ID_TEMPLATE = "memory-extract:{round_id}"


class _FakeService:
    """最小可用的假服务：只实现脚本用到的那几个端点。

    记录收到的请求，用来断言脚本发出的 HTTP 契约；
    任务 ID 按服务端真实规则生成，好让「脚本用错 ID」这类漂移暴露出来。

    ``task_id_prefix`` 故意做成可配置：默认与服务端当前的命名一致，
    但测试会用一个**与约定不同**的前缀 —— 脚本如果还在自己拼 ID，
    拼出来的就与服务端签发的对不上，测试立刻红。这正是要防的漂移：
    服务端改了 ID 派生规则，脚本不该还在按老约定猜。
    """

    def __init__(
        self,
        recall_contents: str = "麻薯 小朋",
        task_id_prefix: str = "memory-extract:",
    ) -> None:
        self.recall_contents = recall_contents
        self.task_id_prefix = task_id_prefix
        self.appends: list[dict[str, object]] = []
        self.recalls: list[dict[str, object]] = []
        self.polled_task_ids: list[str] = []
        self.tasks: dict[str, str] = {}

    def handle_append(self, payload: dict[str, object]) -> dict[str, object]:
        self.appends.append(payload)
        event = payload["event"]
        assert isinstance(event, dict)
        round_id = event["event_id"]
        task_id = f"{self.task_id_prefix}{round_id}"
        self.tasks[task_id] = "completed"
        return {"status": "accepted", "task_id": task_id, "round_id": round_id, "l3_events": []}


def _make_handler(service: _FakeService) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def _send(self, code: int, body: dict[str, object]) -> None:
            raw = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler 约定
            if self.path.startswith("/health/ready"):
                self._send(200, {"status": "ready"})
                return
            if self.path.startswith("/v2/memory/tasks/"):
                task_id = self.path.split("/v2/memory/tasks/", 1)[1].split("?", 1)[0]
                service.polled_task_ids.append(task_id)
                status = service.tasks.get(task_id)
                if status is None:
                    self._send(404, {"detail": "memory task not found"})
                    return
                self._send(
                    200,
                    {
                        "task_id": task_id,
                        "request_id": "req",
                        "op_type": "write_round",
                        "status": status,
                        "scope": {},
                        "result": {},
                    },
                )
                return
            self._send(404, {"detail": "not found"})

        def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler 约定
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length) or b"{}")
            if self.path.startswith("/v2/memory/events"):
                self._send(200, service.handle_append(payload))
                return
            if self.path.startswith("/v2/memory/recall"):
                service.recalls.append(payload)
                self._send(
                    200,
                    {
                        "items": [{"content": service.recall_contents}],
                        "degraded": False,
                    },
                )
                return
            self._send(404, {"detail": "not found"})

    return Handler


@pytest.fixture
def fake_service() -> _FakeService:
    return _FakeService()


@pytest.fixture
def base_url(fake_service: _FakeService) -> Iterator[str]:
    handler = _make_handler(fake_service)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def test_append_returns_the_task_id_the_service_reported(
    fake_service: _FakeService, base_url: str
) -> None:
    """_append 必须回传服务端给的 task_id，不能自己拼。

    钉住这条是因为拼错不会报错 —— 轮询会安静地空转到超时。
    """
    client = httpx.Client(trust_env=False, timeout=30.0)
    try:
        task_id = zh._append(
            client,
            base_url,
            "run1234",
            "user-1",
            "session-1",
            "round-abc",
            1,
            "我养了一只猫，名字叫麻薯。",
            "麻薯听起来很可爱！",
        )
    finally:
        client.close()

    # 服务端的真实 ID 由 event.event_id 派生（schemas.py: round_id=self.event.event_id），
    # 脚本必须原样带回来，不能自己另拼一套。
    assert task_id == REAL_TASK_ID_TEMPLATE.format(round_id="run1234-round-abc")
    # 关键：task_id 必须来自响应，不能是脚本自己拼的另一个字符串。
    # （原先脚本按命名约定拼 f"memory-extract:{run}-{round_id}"，恰好与服务端
    #   当时的行为一致，但那是「约定碰巧对」——服务端一改 event_id 派生规则，
    #   脚本就会安静地轮询一个查不到的任务：空转 420 秒后报「召回不达标」，
    #   一个像质量问题的错误，实际是自己的 bug。）
    assert task_id in fake_service.tasks


def test_the_polled_task_id_is_the_one_the_service_issued(
    fake_service: _FakeService, base_url: str
) -> None:
    """端到端：脚本轮询的 task_id 必须是服务端签发过的那个。

    假服务对未知 task_id 返回 404 —— 如果脚本还在拼自己的 ID，
    这个测试会因为「轮询了服务端从未签发的 ID」而失败。
    """
    client = httpx.Client(trust_env=False, timeout=30.0)
    try:
        task_id = zh._append(
            client,
            base_url,
            "run1234",
            "user-1",
            "session-1",
            "round-abc",
            1,
            "我养了一只猫，名字叫麻薯。",
            "麻薯听起来很可爱！",
        )
        zh._wait_l3(client, base_url, [task_id], "user-1", timeout=5.0)
    finally:
        client.close()

    assert fake_service.polled_task_ids == [task_id]
    assert set(fake_service.polled_task_ids) <= set(fake_service.tasks)


def test_the_script_uses_the_task_id_from_the_response_even_when_it_breaks_the_naming_rule() -> (
    None
):
    """脚本必须用响应里的 task_id —— 即使它与服务端当前的命名约定不同。

    这是本文件最要紧的一条。脚本原先按命名约定自己拼
    ``memory-extract:{run}-{round_id}``，而服务端当时的规则恰好一致，
    于是它「能跑」。但那是巧合式耦合：服务端一旦改派生规则（比如换成
    摘要 ID 或加版本前缀），脚本就会轮询一个永远查不到的任务 ——
    空转到 420 秒超时，然后报「召回质量不达标」。

    那个错误信息会把排查方向指向 L3/embedding/召回质量，而真正的原因是
    脚本自己发了一个查不到的任务 ID。
    """
    service = _FakeService(task_id_prefix="extract-v2:")
    handler = _make_handler(service)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        client = httpx.Client(trust_env=False, timeout=30.0)
        try:
            task_id = zh._append(
                client,
                base,
                "run1234",
                "user-1",
                "session-1",
                "round-abc",
                1,
                "我养了一只猫，名字叫麻薯。",
                "麻薯听起来很可爱！",
            )
            zh._wait_l3(client, base, [task_id], "user-1", timeout=5.0)
        finally:
            client.close()
    finally:
        server.shutdown()
        server.server_close()

    # 脚本带回来的必须是服务端签发的那个。
    assert task_id.startswith("extract-v2:")
    assert task_id in service.tasks
    # 而且它轮询的正是同一个 ID（不是自己拼的另一个）。
    assert service.polled_task_ids == [task_id]


def test_the_append_request_carries_the_fields_the_service_requires(
    fake_service: _FakeService, base_url: str
) -> None:
    """append 的请求体必须带齐 service 需要的字段（extra=forbid，多一个就 422）。"""
    client = httpx.Client(trust_env=False, timeout=30.0)
    try:
        zh._append(
            client,
            base_url,
            "run1234",
            "user-1",
            "session-1",
            "round-abc",
            1,
            "我养了一只猫，名字叫麻薯。",
            "麻薯听起来很可爱！",
        )
    finally:
        client.close()

    assert len(fake_service.appends) == 1
    payload = fake_service.appends[0]
    assert payload["user_id"] == "user-1"
    assert payload["session_id"] == "session-1"
    assert payload["request_id"] == "req-run1234-round-abc"
    assert payload["round_index"] == 1
    event = payload["event"]
    assert isinstance(event, dict)
    assert event["role"] == "user"
    assert event["source"] == "chat_round"
    assert event["payload"] == "我养了一只猫，名字叫麻薯。"


def test_the_recall_request_carries_the_fields_the_service_requires(
    fake_service: _FakeService, base_url: str
) -> None:
    """recall 的请求体必须带齐 user_id / session_id / query。

    RecallMemoryRequest 是 extra=forbid：少 user_id 或 session_id 会被 422，
    多带已删除的 intent 轴也会 422。
    """
    client = httpx.Client(trust_env=False, timeout=30.0)
    try:
        zh._recall(client, base_url, "user-1", "session-1", "我的猫叫什么名字？")
    finally:
        client.close()

    assert len(fake_service.recalls) == 1
    payload = fake_service.recalls[0]
    assert payload["user_id"] == "user-1"
    assert payload["session_id"] == "session-1"
    assert payload["query"] == "我的猫叫什么名字？"
    assert "intent" not in payload


def test_every_question_has_a_non_empty_expectation() -> None:
    """每个问题都得有期望答案 —— 空期望会让「全命中」变成恒真断言。"""
    for scenario in zh.SCENARIOS:
        assert scenario.questions, f"场景 {scenario.name} 一个问题都没有"
        for question in scenario.questions:
            assert question.query.strip(), f"场景 {scenario.name} 有空查询"
            assert question.expected_in_answer, f"问题 {question.query!r} 没有期望答案"
            assert all(expected.strip() for expected in question.expected_in_answer)


def test_the_scenarios_cover_the_four_dimensions() -> None:
    """评测集本身是基线：场景数和问题数被钉住，避免悄悄改小评测集。

    4 场景 / 7 问题 —— 与 docs/report/RESEARCH.md 记的「基线 7/7」一致。
    """
    assert len(zh.SCENARIOS) == 4
    assert sum(len(scenario.questions) for scenario in zh.SCENARIOS) == 7
    # 「事实更新」场景必须存在且只问最新事实 —— 它是唯一能抓到
    # 「旧事实没被覆盖」的题目。
    update = next(s for s in zh.SCENARIOS if s.name == "事实更新（新事实优先）")
    assert [q.query for q in update.questions] == ["我的狗现在叫什么名字？"]
    assert update.questions[0].expected_in_answer == ["来福"]
