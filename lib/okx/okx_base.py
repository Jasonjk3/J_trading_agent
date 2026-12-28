import asyncio
import base64
import datetime
import hmac
import inspect
import json
import os
import time
import weakref
from collections import deque
from typing import Any, Deque, Dict, List, Optional, Tuple, Union

import httpx
from loguru import logger

from lib.okx.utils import NonRetryableRequestError, format_transport_error, retry_async


class OkxTransportError(Exception):
    """OKX 网络传输/超时异常（写请求无法确认交易所是否已受理，禁止盲目重试）。"""


_HTTPX_SUPPORTS_PROXY_ARG = "proxy" in inspect.signature(httpx.AsyncClient.__init__).parameters
_LOOP_CLIENTS: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, Dict[Tuple[Optional[str], Union[bool, str], bool, int], Any]]" = weakref.WeakKeyDictionary()
_LOOP_SEMAPHORES: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore]" = weakref.WeakKeyDictionary()

# 轻量进程内 OKX 链路健康观测指标
_OKX_HEALTH: Dict[str, Any] = {
    "total_requests": 0,
    "total_errors": 0,
    "total_timeouts": 0,
    "consecutive_failures": 0,
    "last_ok_at": None,
    "last_error_at": None,
    "last_error": None,
    "last_latency_ms": None,
    "recent_latencies_ms": deque(maxlen=20),
}


def get_okx_transport_health() -> Dict[str, Any]:
    """返回当前进程 OKX REST 链路实时延迟与健康度快照。"""
    recents = list(_OKX_HEALTH["recent_latencies_ms"])
    avg_ms = round(sum(recents) / len(recents), 1) if recents else None
    return {
        "totalRequests": _OKX_HEALTH["total_requests"],
        "totalErrors": _OKX_HEALTH["total_errors"],
        "totalTimeouts": _OKX_HEALTH["total_timeouts"],
        "consecutiveFailures": _OKX_HEALTH["consecutive_failures"],
        "lastOkAt": _OKX_HEALTH["last_ok_at"],
        "lastErrorAt": _OKX_HEALTH["last_error_at"],
        "lastError": _OKX_HEALTH["last_error"],
        "lastLatencyMs": _OKX_HEALTH["last_latency_ms"],
        "avgLatencyMs": avg_ms,
    }


def _record_okx_success(latency_ms: float) -> None:
    ms = round(max(0.0, latency_ms), 1)
    _OKX_HEALTH["total_requests"] += 1
    _OKX_HEALTH["consecutive_failures"] = 0
    _OKX_HEALTH["last_ok_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    _OKX_HEALTH["last_latency_ms"] = ms
    _OKX_HEALTH["recent_latencies_ms"].append(ms)


def _record_okx_failure(exc: BaseException, *, is_timeout: bool = False) -> None:
    _OKX_HEALTH["total_requests"] += 1
    _OKX_HEALTH["total_errors"] += 1
    if is_timeout:
        _OKX_HEALTH["total_timeouts"] += 1
    _OKX_HEALTH["consecutive_failures"] += 1
    _OKX_HEALTH["last_error_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    _OKX_HEALTH["last_error"] = format_transport_error(exc)[:200]


def _build_okx_timeout(*, is_write: bool = False) -> httpx.Timeout:
    connect = max(2.0, float(os.getenv("OKX_CONNECT_TIMEOUT", "5.0")))
    read_default = "15.0" if is_write else "12.0"
    read = max(4.0, float(os.getenv("OKX_WRITE_READ_TIMEOUT" if is_write else "OKX_READ_TIMEOUT", read_default)))
    write = max(3.0, float(os.getenv("OKX_WRITE_TIMEOUT", "10.0")))
    pool = max(2.0, float(os.getenv("OKX_POOL_TIMEOUT", "5.0")))
    return httpx.Timeout(connect=connect, read=read, write=write, pool=pool)


def _get_loop_semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    sem = _LOOP_SEMAPHORES.get(loop)
    if sem is None:
        max_conc = max(2, min(30, int(os.getenv("OKX_MAX_CONCURRENCY", "10"))))
        sem = asyncio.Semaphore(max_conc)
        _LOOP_SEMAPHORES[loop] = sem
    return sem


def _get_pooled_httpx_client(
    proxy: Optional[str],
    ssl_verify: Union[bool, str],
    *,
    is_write: bool = False,
) -> httpx.AsyncClient:
    """按当前事件循环与代理配置复用持久化 httpx.AsyncClient 连接池（避免每次请求重建 TLS 握手）。"""
    loop = asyncio.get_running_loop()
    clients = _LOOP_CLIENTS.get(loop)
    if clients is None:
        clients = {}
        _LOOP_CLIENTS[loop] = clients

    client_cls = httpx.AsyncClient
    key = (proxy, ssl_verify, bool(is_write), id(client_cls))
    client = clients.get(key)
    if client is not None and not getattr(client, "is_closed", False):
        return client

    client_kwargs: Dict[str, Any] = {
        "verify": ssl_verify,
        "timeout": _build_okx_timeout(is_write=is_write),
        "limits": httpx.Limits(
            max_connections=30,
            max_keepalive_connections=15,
            keepalive_expiry=20.0,
        ),
    }
    if proxy:
        if _HTTPX_SUPPORTS_PROXY_ARG:
            client_kwargs["proxy"] = proxy
        else:
            client_kwargs["proxies"] = {"all://": proxy}

    client = client_cls(**client_kwargs)
    clients[key] = client
    return client


async def _close_client_with_timeout(client: Any, timeout: float = 2.0) -> None:
    """带超时安全关闭旧 httpx.AsyncClient，防止半开死连接阻塞新连接池恢复。"""
    if client is None or getattr(client, "is_closed", False) or not hasattr(client, "aclose"):
        return
    try:
        await asyncio.wait_for(client.aclose(), timeout=timeout)
    except Exception:
        pass


async def _evict_pooled_httpx_client(
    proxy: Optional[str],
    ssl_verify: Union[bool, str],
    *,
    is_write: Optional[bool] = None,
    failed_client: Any = None,
) -> bool:
    """传输层连接异常或 PoolTimeout 时立刻淘汰旧连接池并异步回收，强制下一次请求重建干净连接。"""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return False
    clients = _LOOP_CLIENTS.get(loop)
    if not clients:
        return False
    to_remove = [
        k for k in list(clients.keys())
        if k[0] == proxy and k[1] == ssl_verify and (is_write is None or k[2] == bool(is_write))
    ]
    evicted = False
    for key in to_remove:
        current = clients.get(key)
        if failed_client is not None and current is not failed_client:
            # 已被其他并发协程替换为新连接池，避免误杀健康的新客户端
            continue
        old = clients.pop(key, None)
        if old is not None:
            evicted = True
            # 立即从映射移除，旧客户端后台限时关闭，绝不阻塞新请求建连
            try:
                loop.create_task(_close_client_with_timeout(old, timeout=2.0))
            except Exception:
                await _close_client_with_timeout(old, timeout=1.0)
    if evicted:
        logger.warning("[OKX] 检测到连接池异常/断网残留，已淘汰旧 HTTP 连接池并准备重建")
    return evicted


async def close_okx_http_clients() -> None:
    """关闭当前事件循环下所有复用的 OKX HTTP 连接池（用于优雅停机）。"""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    clients = _LOOP_CLIENTS.pop(loop, None) or {}
    for client in clients.values():
        if not getattr(client, "is_closed", False) and hasattr(client, "aclose"):
            try:
                await client.aclose()
            except Exception:
                pass


class OkxBase:
    PUBLIC_PATH_PREFIXES = ("/market/", "/public/", "/system/")

    def __init__(
        self,
        API_KEY: str = "",
        SECRET_KEY: str = "",
        PASSPHRASE: str = "",
        IS_SANDBOX=False,
        proxy=None,
        ssl_verify: Optional[Union[bool, str]] = None,
    ):
        self.api_key = API_KEY or ""
        self.secret_key = SECRET_KEY or ""
        self.passphrase = PASSPHRASE or ""
        self.max_retries = 3
        self.proxy = proxy
        self.is_sandbox = IS_SANDBOX
        if ssl_verify is not None:
            self.ssl_verify: Union[bool, str] = ssl_verify
        else:
            ca_bundle = os.getenv("OKX_CA_BUNDLE", "").strip()
            if ca_bundle:
                self.ssl_verify = ca_bundle
            else:
                self.ssl_verify = (
                    os.getenv("OKX_SSL_VERIFY", "true").strip().lower()
                    not in {"false", "0", "no"}
                )

        # OKX 模拟盘 REST 仍然走正式 API 域名与路径，靠请求头切换环境。
        self.base_url = "https://www.okx.com/api/v5"

        self.root_url = "/api/v5"

    def _get_timestamp(self):
        now = datetime.datetime.now(datetime.timezone.utc)
        return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"

    def _sign(self, timestamp: str, method: str, request_path: str, body: str = "") -> str:
        """生成OKX API签名
        
        Args:
            timestamp: 时间戳
            method: HTTP方法
            request_path: 请求路径（包含查询参数）
            body: 请求体内容

        Returns:
            str: Base64编码的签名
        """
        # 构建签名字符串：timestamp + method + request_path + body
        message = timestamp + method + request_path + body

        # 使用HMAC-SHA256生成签名
        mac = hmac.new(
            bytes(self.secret_key, encoding='utf8'),
            bytes(message, encoding='utf-8'),
            digestmod='sha256'
        )
        d = mac.digest()
        return base64.b64encode(d).decode()

    async def _request(
        self,
        method: str,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        data: Optional[Union[Dict[str, Any], List[Any]]] = None,
        *,
        retryable: Optional[bool] = None,
    ) -> Dict:
        """发送HTTP请求到OKX API。

        安全约定：
        - GET 只读请求默认允许指数退避重试；
        - POST 写请求（下单/撤单/策略委托等）默认禁止自动重试，避免超时后重复下单。
        """
        method_upper = method.upper()
        allow_retry = (method_upper == "GET") if retryable is None else bool(retryable)
        if allow_retry:
            return await self._request_with_retry(method_upper, path, params=params, data=data)
        try:
            return await self._send_once(method_upper, path, params=params, data=data)
        except (
            httpx.ConnectError,
            httpx.TimeoutException,
            httpx.NetworkError,
            httpx.RemoteProtocolError,
        ) as exc:
            detail = format_transport_error(exc)
            raise OkxTransportError(
                f"OKX {method_upper} {path} 网络/超时异常（已禁止盲目重试，请查单对账）: {detail}"
            ) from exc

    @retry_async(max_retries=3, base_delay=0.5, max_delay=3.0)
    async def _request_with_retry(
        self,
        method: str,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        data: Optional[Union[Dict[str, Any], List[Any]]] = None,
    ) -> Dict:
        return await self._send_once(method, path, params=params, data=data)

    async def _send_once(
        self,
        method: str,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        data: Optional[Union[Dict[str, Any], List[Any]]] = None,
    ) -> Dict:
        timestamp = self._get_timestamp()

        # 构建请求路径（requestPath）
        # 根据官方文档：GET请求参数是requestPath的一部分，不是body
        request_path = path
        query_string = ""
        if params and method == "GET":
            sorted_params = sorted(params.items())
            query_string = "&".join([f"{k}={v}" for k, v in sorted_params])
            if query_string:
                request_path = f"{path}?{query_string}"

        # 构建请求体字符串（body）；POST 发送与签名完全一致的 JSON 字节串
        body = ""
        if data is not None and method == "POST":
            body = json.dumps(data, separators=(",", ":"), ensure_ascii=False)

        has_credentials = bool(self.api_key and self.secret_key and self.passphrase)
        is_public_endpoint = path.startswith(self.PUBLIC_PATH_PREFIXES)

        if not has_credentials and not is_public_endpoint:
            raise ValueError(f"OKX 私有接口 {path} 需要提供 API_KEY、SECRET_KEY 和 PASSPHRASE")

        headers = {
            "Content-Type": "application/json",
            "User-Agent": "OKX-API-Client/1.0.0",
        }

        if has_credentials:
            full_request_path = self.root_url + request_path
            signature = self._sign(timestamp, method, full_request_path, body)
            headers.update({
                "OK-ACCESS-KEY": self.api_key,
                "OK-ACCESS-SIGN": signature,
                "OK-ACCESS-TIMESTAMP": timestamp,
                "OK-ACCESS-PASSPHRASE": self.passphrase,
            })

        if self.is_sandbox:
            headers["x-simulated-trading"] = "1"

        if method == "GET" and query_string:
            url = f"{self.base_url}{path}?{query_string}"
        else:
            url = f"{self.base_url}{path}"

        logger.debug(
            f"[OKX] {method} {request_path} sandbox={self.is_sandbox} has_body={bool(body)}"
        )

        is_write = method == "POST"
        sem = _get_loop_semaphore()
        started = time.perf_counter()
        client = None

        try:
            async with sem:
                client = _get_pooled_httpx_client(self.proxy, self.ssl_verify, is_write=is_write)
                if method == "GET":
                    if query_string:
                        response = await client.get(url, headers=headers)
                    else:
                        response = await client.get(url, headers=headers, params=params)
                elif method == "POST":
                    response = await client.post(
                        url,
                        headers=headers,
                        content=body.encode("utf-8") if body else b"",
                    )
                else:
                    raise ValueError(f"不支持的HTTP方法: {method}")

            parsed = await self._parse_response(response)
            _record_okx_success((time.perf_counter() - started) * 1000.0)
            return parsed
        except (
            httpx.ConnectError,
            httpx.TimeoutException,
            httpx.NetworkError,
            httpx.RemoteProtocolError,
        ) as exc:
            _record_okx_failure(exc, is_timeout=isinstance(exc, httpx.TimeoutException))
            # 断网恢复后池内连接易出现 PoolTimeout / ConnectTimeout / 僵尸半开连接，
            # 命中池超时、连接/协议错误、写读错误或连续失败>=2次时，立刻淘汰并重建连接池
            should_evict = isinstance(
                exc,
                (
                    httpx.PoolTimeout,
                    httpx.ConnectError,
                    httpx.ConnectTimeout,
                    httpx.RemoteProtocolError,
                    httpx.ReadError,
                    httpx.WriteError,
                    httpx.CloseError,
                ),
            ) or _OKX_HEALTH["consecutive_failures"] >= 2
            if should_evict:
                await _evict_pooled_httpx_client(
                    self.proxy,
                    self.ssl_verify,
                    is_write=is_write,
                    failed_client=client,
                )
            raise

    async def _parse_response(self, response):
        """解析API响应，处理不同的错误码
        
        Args:
            response: HTTP响应对象
            
        Returns:
            Dict: 解析后的响应数据
            
        Raises:
            Exception: 如果响应包含错误
        """
        # 解析JSON响应（无论HTTP状态码是什么，都先尝试解析）
        try:
            result = response.json()
        except Exception as e:
            # 如果无法解析JSON，直接抛出HTTP错误
            if response.status_code != 200:
                raise Exception(f"HTTP错误: {response.status_code}, 响应内容: {response.text}")
            raise Exception(f"解析JSON响应失败: {str(e)}, 响应内容: {response.text}")

        # 检查HTTP状态码
        if response.status_code != 200:
            # HTTP状态码不是200，尝试从JSON响应中提取错误信息
            error_msg = result.get("msg", "未知错误")
            error_code = result.get("code", "未知")
            raise NonRetryableRequestError(
                f"HTTP错误: {response.status_code}, API错误码: {error_code}, 错误信息: {error_msg}"
            )

        # 获取错误码
        code = result.get("code")

        # 处理不同的错误码
        if code == "0":
            # 成功
            return result
        elif code == "1":
            # 操作全部失败
            raise NonRetryableRequestError(f"操作全部失败: {self._build_error_message(result)}")
        elif code == "2":
            # 批量操作部分成功
            logger.warning(f"[OKX] 批量操作部分成功: {result.get('msg', '未知错误')}")
            return result
        elif code and isinstance(code, str) and code.isdigit() and 50000 <= int(code) <= 59999:
            # REST API 错误
            error_msg = result.get("msg", "未知错误")
            if 50000 <= int(code) <= 53999:
                # 公共错误
                raise NonRetryableRequestError(f"公共错误 ({code}): {error_msg}")
            else:
                # 其他REST API错误
                raise NonRetryableRequestError(f"REST API错误 ({code}): {error_msg}")
        else:
            # 其他未知错误
            raise NonRetryableRequestError(f"API错误 ({code}): {self._build_error_message(result)}")

    def _build_error_message(self, result: Dict) -> str:
        messages: List[str] = []

        top_level_msg = str(result.get("msg") or "").strip()
        if top_level_msg:
            messages.append(top_level_msg)

        data = result.get("data")
        if isinstance(data, list):
            for index, item in enumerate(data):
                if not isinstance(item, dict):
                    continue

                sub_code = str(item.get("sCode") or "").strip()
                sub_msg = str(item.get("sMsg") or "").strip()
                if not sub_code and not sub_msg:
                    continue

                detail = sub_msg or "未知子错误"
                if sub_code and sub_code != "0":
                    detail = f"[{sub_code}] {detail}"
                if len(data) > 1:
                    detail = f"第{index + 1}项: {detail}"
                messages.append(detail)

        deduplicated = list(dict.fromkeys(msg for msg in messages if msg))
        return " | ".join(deduplicated) if deduplicated else "未知错误"
