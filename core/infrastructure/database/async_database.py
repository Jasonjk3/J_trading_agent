#!/usr/bin/env python
# -*- coding: utf-8 -*-
# @Time : 2025/11/17 15:39
# @Author : Jason
# @Email : Jasonforjob@qq.com
"""
异步数据库管理器
提供数据库连接、TCP 保活、断连检测与自动重置连接池恢复能力
"""
from __future__ import annotations

import asyncio
import logging
import os
import socket
import time
from contextlib import asynccontextmanager
from typing import Any, Optional

from sqlalchemy import event
from sqlalchemy.exc import OperationalError, TimeoutError as SATimeoutError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

logger = logging.getLogger(__name__)

# MySQL / PyMySQL / Windows 挂机息屏或 NAT 超时断连错误码与特征
_MYSQL_DISCONNECT_CODES = {1927, 2003, 2006, 2013, 2055, 4031}
_MYSQL_LOCK_TIMEOUT_CODES = {1205, 1213}
_DISCONNECT_PATTERNS = (
    "lost connection to mysql server",
    "mysql server has gone away",
    "winerror 121",
    "winerror 10054",
    "winerror 10053",
    "winerror 10060",
    "信号灯超时",
    "packet sequence number wrong",
    "connection reset by peer",
    "broken pipe",
    "can't connect to mysql server",
    "queuepool limit of size",
)
_LOCK_TIMEOUT_PATTERNS = (
    "lock wait timeout exceeded",
    "deadlock found when trying to get lock",
)
_LAST_DISPOSE_AT: dict[int, float] = {}


def is_db_lock_timeout_error(exc: BaseException) -> bool:
    """判断异常是否为 MySQL 行锁等待超时 (1205) 或死锁 (1213)。"""
    seen: set[int] = set()
    cur: Optional[BaseException] = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        args = getattr(cur, "args", None) or ()
        if args and isinstance(args[0], int) and args[0] in _MYSQL_LOCK_TIMEOUT_CODES:
            return True
        msg = str(cur).lower()
        if any(pat in msg for pat in _LOCK_TIMEOUT_PATTERNS):
            return True
        next_exc = getattr(cur, "orig", None) or getattr(cur, "__cause__", None) or getattr(cur, "__context__", None)
        cur = next_exc if isinstance(next_exc, BaseException) else None
    return False


def _is_non_db_http_error(exc: BaseException) -> bool:
    """识别来自 HTTP/交易所客户端（httpx / httpcore / requests / OKX）的异常，避免误判为数据库断开。"""
    mod = (type(exc).__module__ or "").lower()
    cls_name = type(exc).__name__
    if mod.startswith(("httpx", "httpcore", "requests", "urllib3", "aiohttp")):
        return True
    if cls_name in ("OkxTransportError", "PoolTimeout", "ReadTimeout", "ConnectTimeout", "WriteTimeout"):
        return True
    return False


def is_db_disconnect_error(exc: BaseException) -> bool:
    """判断异常是否由 MySQL 断连 / 电脑休眠挂机 / NAT 僵尸连接 / DB 连接池耗尽引起。"""
    chain: list[BaseException] = []
    seen: set[int] = set()
    cur: Optional[BaseException] = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        chain.append(cur)
        next_exc = getattr(cur, "orig", None) or getattr(cur, "__cause__", None) or getattr(cur, "__context__", None)
        cur = next_exc if isinstance(next_exc, BaseException) else None

    # 如果整条异常链源于 HTTP / 交易所传输层（如 OKX httpx.PoolTimeout），绝不能误判为数据库断连
    has_db_exception = any(
        isinstance(e, (SATimeoutError, OperationalError))
        or (type(e).__module__ or "").lower().startswith(("sqlalchemy", "pymysql", "aiomysql"))
        for e in chain
    )
    if not has_db_exception and any(_is_non_db_http_error(e) for e in chain):
        return False

    for cur in chain:
        if getattr(cur, "connection_invalidated", False):
            return True
        if isinstance(cur, SATimeoutError):
            return True
        if isinstance(cur, (ConnectionResetError, BrokenPipeError, ConnectionAbortedError, TimeoutError)):
            return True
        args = getattr(cur, "args", None) or ()
        if args and isinstance(args[0], int) and args[0] in _MYSQL_DISCONNECT_CODES:
            return True
        msg = str(cur).lower()
        if any(pat in msg for pat in _DISCONNECT_PATTERNS):
            return True
    return False


def _enable_tcp_keepalive(dbapi_connection: Any, _connection_record: Any) -> None:
    """在底层 TCP Socket 开启 OS 级 Keepalive，防止挂机/NAT 静默丢弃空闲 MySQL 连接。"""
    try:
        # 兼容 SQLAlchemy AsyncAdapt_aiomysql_connection -> aiomysql.Connection -> StreamWriter -> socket
        candidates = [
            dbapi_connection,
            getattr(dbapi_connection, "_connection", None),
            getattr(dbapi_connection, "driver_connection", None),
        ]
        sock = None
        for obj in candidates:
            if obj is None:
                continue
            writer = getattr(obj, "_writer", None)
            transport = getattr(writer, "transport", None) if writer is not None else getattr(obj, "_transport", None)
            if transport is not None and hasattr(transport, "get_extra_info"):
                sock = transport.get_extra_info("socket")
                if sock is not None:
                    break
            raw_sock = getattr(obj, "_sock", None)
            if raw_sock is not None:
                sock = raw_sock
                break

        if sock is None:
            return
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        if hasattr(socket, "SIO_KEEPALIVE_VALS"):
            # Windows: 空闲 10 秒后每 3 秒发送一次 TCP Keepalive 保活探测包，大幅缩短断网死连接感知时间
            sock.ioctl(socket.SIO_KEEPALIVE_VALS, (1, 10_000, 3_000))
        else:
            if hasattr(socket, "TCP_KEEPIDLE"):
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPIDLE, 15)
            if hasattr(socket, "TCP_KEEPINTVL"):
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPINTVL, 5)
            if hasattr(socket, "TCP_KEEPCNT"):
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPCNT, 3)
    except Exception:
        # 不同平台/驱动实现差异不影响正常建连
        pass


def _resolve_async_engine(engine_or_factory: Any) -> Optional[AsyncEngine]:
    if isinstance(engine_or_factory, AsyncEngine):
        return engine_or_factory
    if hasattr(engine_or_factory, "dispose") and not callable(engine_or_factory):
        return engine_or_factory
    # 兼容直接传入 AsyncDatabase 实例或其绑定方法（如 db.get_session）
    owner = getattr(engine_or_factory, "__self__", None)
    if owner is not None and owner is not engine_or_factory:
        resolved = _resolve_async_engine(owner)
        if resolved is not None:
            return resolved
    direct_engine = getattr(engine_or_factory, "engine", None)
    if direct_engine is not None:
        return direct_engine
    kw = getattr(engine_or_factory, "kw", None)
    if isinstance(kw, dict) and kw.get("bind") is not None:
        return kw["bind"]
    bind = getattr(engine_or_factory, "bind", None)
    if bind is not None:
        return bind
    return None


async def dispose_engine_safely(engine_or_factory: Any, *, min_interval_sec: float = 3.0) -> bool:
    """检测到断连后清空连接池中所有半开僵尸连接（带最小间隔限流 + 防关闭卡死兜底）。"""
    engine = _resolve_async_engine(engine_or_factory)
    if engine is None or not hasattr(engine, "dispose"):
        return False
    now = time.monotonic()
    key = id(engine)
    last = _LAST_DISPOSE_AT.get(key, 0.0)
    if (now - last) < min_interval_sec:
        return False
    _LAST_DISPOSE_AT[key] = now
    try:
        # 正常释放限时 3 秒；Windows 断网后关闭僵尸 socket 可能阻塞，超时则立即用 close=False 强切全新连接池
        await asyncio.wait_for(engine.dispose(), timeout=3.0)
        logger.warning("[AsyncDatabase] 检测到数据库连接中断，已自动清理失效连接池并准备重建新连接")
        return True
    except Exception as exc:
        try:
            await engine.dispose(close=False)
            logger.warning(
                f"[AsyncDatabase] 清理旧连接超时/异常({exc})，已强制切换全新数据库连接池（不等待僵尸连接关闭）"
            )
            return True
        except Exception as fallback_exc:
            logger.warning(f"[AsyncDatabase] 清理失效连接池失败（忽略）: {fallback_exc}")
            return False


def create_async_mysql_engine(config):
    """创建异步 MySQL 引擎（含短周期回收、建连超时、pre_ping 与 TCP Keepalive 保活）"""
    db_url = (
        f"mysql+aiomysql://{config.MYSQL_USERNAME}:{config.MYSQL_PASSWORD}"
        f"@{config.MYSQL_HOST}:{config.MYSQL_PORT}/{config.MYSQL_DB}"
        f"?charset=utf8mb4"
    )
    pool_recycle = max(60, int(os.getenv("MYSQL_POOL_RECYCLE", "240")))
    connect_timeout = max(3, int(os.getenv("MYSQL_CONNECT_TIMEOUT", "10")))
    lock_wait_timeout = max(3, int(os.getenv("MYSQL_LOCK_WAIT_TIMEOUT", "10")))
    engine = create_async_engine(
        db_url,
        pool_size=15,
        max_overflow=10,
        pool_timeout=20,
        pool_pre_ping=True,
        pool_recycle=pool_recycle,
        connect_args={
            "connect_timeout": connect_timeout,
            "init_command": f"SET SESSION innodb_lock_wait_timeout = {lock_wait_timeout}",
        },
        echo=str(os.getenv("SQL_DEBUG", "")).lower() in ("1", "true", "yes"),
    )
    event.listen(engine.sync_engine, "connect", _enable_tcp_keepalive)
    return engine


class AsyncDatabase:
    """异步数据库管理器"""

    def __init__(self, config):
        self.engine = create_async_mysql_engine(config)
        self.session_factory = sessionmaker(
            bind=self.engine,
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False
        )

    @asynccontextmanager
    async def get_session(self) -> AsyncSession:
        """获取异步会话（遇断连立即作废死连接并重置连接池，避免 rollback/close 卡死）"""
        session = self.session_factory()
        disconnected = False
        try:
            yield session
            await session.commit()
        except Exception as exc:
            disconnected = is_db_disconnect_error(exc)
            if disconnected:
                # 断连场景先直接作废底层连接，避免 rollback/close 在死 socket 上长时间阻塞
                try:
                    await asyncio.wait_for(session.invalidate(), timeout=2.0)
                except Exception:
                    pass
                await dispose_engine_safely(self.engine)
            else:
                try:
                    await asyncio.wait_for(session.rollback(), timeout=3.0)
                except Exception:
                    pass
            raise
        finally:
            try:
                await asyncio.wait_for(session.close(), timeout=2.0 if disconnected else 5.0)
            except Exception:
                pass

