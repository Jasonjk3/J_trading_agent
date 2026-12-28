# -*- ecoding: utf-8 -*-
# @ModuleName: utils.py
# @Author: jason
# @Email: jasonforjob@qq.com
# @Time: 2025/3/7
# @Desc:
import asyncio
import functools
import random
from typing import Tuple, Type

import httpx
from loguru import logger


class NonRetryableRequestError(Exception):
    """业务类错误，不应自动重试。"""


def format_transport_error(exc: BaseException) -> str:
    """将 httpx 等可能 str(exc) 为空的网络异常格式化为带类型名的可读描述。"""
    cls_name = type(exc).__name__
    msg = str(exc).strip()
    return f"{cls_name}: {msg}" if msg else cls_name


def retry_async(
    max_retries: int = 3,
    retry_exceptions: Tuple[Type[Exception], ...] = (
        httpx.ConnectError,
        httpx.TimeoutException,
        httpx.NetworkError,
        httpx.RemoteProtocolError,
    ),
    backoff_factor: float = 2.0,
    base_delay: float = 0.5,
    max_delay: float = 4.0,
):
    """
    异步函数重试装饰器（带抖动指数退避，仅重试瞬态传输异常）。

    Args:
        max_retries: 最大尝试次数（含首次）
        retry_exceptions: 需要重试的异常类型
        backoff_factor: 退避因子
        base_delay: 首次重试基础延迟（秒）
        max_delay: 单次重试最大延迟（秒）
    """

    def decorator(func):
        @functools.wraps(func)
        async def wrapper(*args, **kwargs):
            last_error = None

            for retry in range(max_retries):
                try:
                    return await func(*args, **kwargs)
                except retry_exceptions as e:
                    last_error = e
                    detail = format_transport_error(e)

                    if isinstance(e, httpx.ConnectError):
                        error_type = "连接错误"
                    elif isinstance(e, httpx.TimeoutException):
                        error_type = "请求超时"
                    else:
                        error_type = "网络异常"

                    if retry == max_retries - 1:
                        raise Exception(f"请求失败({error_type}): {detail}") from e

                    delay = min(max_delay, base_delay * (backoff_factor ** retry))
                    delay += random.uniform(0.0, delay * 0.25)
                    logger.warning(
                        f"[OKX] {error_type}，将在 {delay:.2f}s 后重试 ({retry + 1}/{max_retries - 1}): {detail}"
                    )
                    await asyncio.sleep(delay)

            raise last_error

        return wrapper

    return decorator
