import asyncio

import httpx
from sqlalchemy.exc import TimeoutError as SATimeoutError

from core.infrastructure.database.async_database import (
    _LAST_DISPOSE_AT,
    dispose_engine_safely,
    is_db_disconnect_error,
)
from lib.okx.okx_base import (
    OkxBase,
    OkxTransportError,
    _evict_pooled_httpx_client,
    _get_pooled_httpx_client,
    close_okx_http_clients,
)


def test_okx_pool_timeout_is_not_misclassified_as_db_disconnect():
    # 模拟 lib/okx/utils.py 把 httpx.PoolTimeout（内部 __cause__ 为 TimeoutError）二次包装的场景
    try:
        try:
            raise TimeoutError("pool slot timeout")
        except TimeoutError as inner:
            raise httpx.PoolTimeout("") from inner
    except httpx.PoolTimeout as http_exc:
        try:
            raise Exception("获取账户余额失败: 请求失败(请求超时): PoolTimeout") from http_exc
        except Exception as wrapped:
            assert is_db_disconnect_error(wrapped) is False

    assert is_db_disconnect_error(OkxTransportError("OKX GET timeout")) is False


def test_sqlalchemy_queuepool_timeout_is_recognized_as_db_disconnect():
    sa_timeout = SATimeoutError(
        "QueuePool limit of size 15 overflow 10 reached, connection timed out, timeout 20.00"
    )
    assert is_db_disconnect_error(sa_timeout) is True


def test_dispose_engine_safely_falls_back_to_close_false_when_dispose_hangs():
    class _HangingEngine:
        def __init__(self):
            self.calls = []

        async def dispose(self, close: bool = True):
            self.calls.append(close)
            if close:
                raise asyncio.TimeoutError("simulated hung dead socket close")

    async def _run():
        _LAST_DISPOSE_AT.clear()
        engine = _HangingEngine()
        ok = await dispose_engine_safely(engine, min_interval_sec=0.0)
        assert ok is True
        assert engine.calls == [True, False]

    asyncio.run(_run())


def test_okx_pool_timeout_evicts_wedged_client_and_rebuilds_clean_pool(monkeypatch):
    async def _run():
        await close_okx_http_clients()
        old_client = _get_pooled_httpx_client(None, True, is_write=False)

        async def fake_get(*args, **kwargs):
            raise httpx.PoolTimeout("")

        monkeypatch.setattr(old_client, "get", fake_get)

        api = OkxBase(IS_SANDBOX=True)
        try:
            await api._send_once("GET", "/public/time")
            assert False, "expected PoolTimeout"
        except httpx.PoolTimeout:
            pass

        # 触发 PoolTimeout 后，下一次获取必须是全新客户端，不能再复用卡死的 old_client
        new_client = _get_pooled_httpx_client(None, True, is_write=False)
        assert new_client is not old_client

        # 并发旧协程若拿着 old_client 再次尝试淘汰，不应误杀健康的新客户端
        evicted_again = await _evict_pooled_httpx_client(
            None, True, is_write=False, failed_client=old_client
        )
        assert evicted_again is False
        assert _get_pooled_httpx_client(None, True, is_write=False) is new_client

        await close_okx_http_clients()

    asyncio.run(_run())
