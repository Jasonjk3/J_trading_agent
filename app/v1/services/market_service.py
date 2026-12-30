#!/usr/bin/env python
# -*- coding: utf-8 -*-
# @Time : 2026/03/10
# @Author : Jason
# @Email : Jasonforjob@qq.com
"""
市场数据服务层
"""
from datetime import datetime, timedelta
from typing import Any, List, Dict, Optional, Tuple
from decimal import Decimal
import asyncio
import os
import re
import time
from loguru import logger
from sqlalchemy import and_, desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from lib.okx.okx_market_service import OkxMarketService
from lib.okx.symbol_utils import normalize_okx_symbol
from lib.okx.stock_perps import (
    OKX_COMMODITY_INST_CATEGORY,
    OKX_STOCK_INST_CATEGORY,
    POPULAR_COMMODITY_PERPS,
    POPULAR_US_STOCK_PERPS,
    all_commodity_perp_bases,
    all_stock_perp_bases,
    commodity_perp_inst_id,
    extract_stock_perp_base,
    get_commodity_perp_meta,
    get_stock_perp_meta,
    register_commodity_perp_bases,
    register_stock_perp_bases,
    stock_perp_inst_id,
)
from app.v1.crud import favorite_symbol_crud

_POPULAR_BASES = frozenset(item["base"] for item in POPULAR_US_STOCK_PERPS)
_POPULAR_COMMODITY_BASES = frozenset(item["base"] for item in POPULAR_COMMODITY_PERPS)
# 股票永续 instruments 进程内缓存：(monotonic 时间戳, {base: instrument})
_STOCK_INSTRUMENTS_TTL_SECONDS = 600
_STOCK_INSTRUMENTS_CACHE: Tuple[float, Dict[str, Dict]] = (0.0, {})
# 大宗商品永续 instruments 进程内缓存：(monotonic 时间戳, {base: instrument})
_COMMODITY_INSTRUMENTS_CACHE: Tuple[float, Dict[str, Dict]] = (0.0, {})
# 全市场 Tickers 进程内短缓存：inst_type -> (monotonic 时间戳, {instId: ticker})
_ALL_TICKERS_TTL_SECONDS = 15
_ALL_TICKERS_CACHE: Dict[str, Tuple[float, Dict[str, Dict[str, Any]]]] = {}

DEFAULT_WATCHLIST_GROUPS: Tuple[str, ...] = (
    "默认自选",
    "重点观察",
    "待触发建仓",
    "趋势候选",
    "美股永续",
)
MAX_FAVORITE_SYMBOLS = 100


def normalize_watchlist_symbol(
    raw_symbol: str,
    inst_type: Optional[str] = None,
) -> Dict[str, str]:
    """将任意格式交易对规范化为自选存储结构。"""
    cleaned = re.sub(r"\s+", "", (raw_symbol or "").strip().upper().replace("/", "-").replace("_", "-"))
    if not cleaned:
        raise ValueError("交易对不能为空")

    stock_base = extract_stock_perp_base(cleaned)
    if stock_base:
        meta = get_stock_perp_meta(stock_base)
        return {
            "symbol": stock_perp_inst_id(stock_base),
            "canonicalSymbol": f"{stock_base}USDT",
            "baseAsset": stock_base,
            "defaultName": f"{stock_base} · {meta['name']}" if meta.get("name") else stock_base,
            "assetClass": "us_stock",
            "instType": "SWAP",
        }

    is_swap = cleaned.endswith("-SWAP") or (cleaned.endswith("SWAP") and "-" not in cleaned and len(cleaned) > 4)
    if inst_type and inst_type.upper() == "SWAP":
        is_swap = True
    elif inst_type and inst_type.upper() == "SPOT":
        is_swap = False

    core = cleaned
    if core.endswith("-SWAP"):
        core = core[:-5]
    elif core.endswith("SWAP") and "-" not in core and len(core) > 4:
        core = core[:-4]

    base, quote = core, "USDT"
    if "-" in core:
        parts = [p for p in core.split("-") if p]
        if len(parts) >= 2:
            base, quote = parts[0], parts[1]
        elif parts:
            base = parts[0]
    else:
        for q in ("USDT", "USDC", "USD", "BTC", "ETH"):
            if core.endswith(q) and len(core) > len(q):
                base, quote = core[: -len(q)], q
                break

    inst_id = f"{base}-{quote}-SWAP" if is_swap else f"{base}-{quote}"
    return {
        "symbol": inst_id,
        "canonicalSymbol": f"{base}{quote}",
        "baseAsset": base,
        "defaultName": base,
        "assetClass": "crypto",
        "instType": "SWAP" if is_swap else "SPOT",
    }


class MarketService:
    """市场数据服务类"""

    def __init__(self):
        self._market_service: Optional[OkxMarketService] = None
        self._market_services_by_env: Dict[bool, OkxMarketService] = {}

    def _resolve_okx_inst_id(self, symbol: str, inst_type: Optional[str] = None) -> str:
        """按市场类型解析 OKX instId（SWAP 统一映射为 *-USDT-SWAP，其余保持原逻辑）。"""
        okx_symbol = self._convert_symbol_to_okx(symbol)
        if not okx_symbol:
            return okx_symbol
        if inst_type and inst_type.strip().upper() == "SWAP":
            upper = okx_symbol.upper()
            if not upper.endswith("-SWAP"):
                return f"{upper}-SWAP"
            return upper
        return okx_symbol

    def _get_market_service(self, is_sandbox: Optional[bool] = None) -> OkxMarketService:
        """获取市场服务实例（延迟初始化，公共行情免 API Key 直连，按实盘/模拟盘隔离）。"""
        if is_sandbox is not None:
            env_flag = bool(is_sandbox)
            cached = self._market_services_by_env.get(env_flag)
            if cached is None:
                proxy = os.getenv("OKX_PROXY")
                cached = OkxMarketService(
                    api_key="",
                    secret_key="",
                    passphrase="",
                    is_sandbox=env_flag,
                    proxy=proxy,
                )
                self._market_services_by_env[env_flag] = cached
            return cached

        if self._market_service is None:
            api_key = os.getenv("OKX_API_KEY", "")
            secret_key = os.getenv("OKX_SECRET_KEY", "")
            passphrase = os.getenv("OKX_PASSPHRASE", "")
            has_credentials = all([api_key, secret_key, passphrase])
            default_sandbox = (
                os.getenv("OKX_IS_SANDBOX", "false").lower() == "true"
                if has_credentials
                else False
            )
            proxy = os.getenv("OKX_PROXY")

            self._market_service = OkxMarketService(
                api_key=api_key,
                secret_key=secret_key,
                passphrase=passphrase,
                is_sandbox=default_sandbox,
                proxy=proxy
            )
        return self._market_service

    async def search_symbols(self, keyword: Optional[str] = None) -> List[Dict]:
        """搜索交易对（现货 + 美股等股票类 USDT 永续）
        
        Args:
            keyword: 搜索关键词，如 BTC / AAPL
            
        Returns:
            List[Dict]: 交易对列表
        """
        try:
            market_service = self._get_market_service()
            symbols = await market_service.get_supported_symbols()
            
            result = []
            for item in symbols:
                inst_id = item.get("instId", "")
                base_ccy = item.get("baseCcy", "")
                quote_ccy = item.get("quoteCcy", "")
                
                if keyword:
                    keyword_upper = keyword.upper()
                    if keyword_upper not in inst_id.upper():
                        continue
                
                result.append({
                    "symbol": inst_id,
                    "baseAsset": base_ccy,
                    "quoteAsset": quote_ccy,
                    "assetClass": "crypto",
                    "instType": "SPOT",
                })

            # 美股永续不阻断现货搜索：获取失败时降级为本地注册表
            try:
                stock_items = await self.list_stock_perps()
            except Exception as exc:
                logger.warning(f"获取美股永续列表失败，跳过: {exc}")
                stock_items = []
            keyword_raw = (keyword or "").strip()
            keyword_upper = keyword_raw.upper()
            for item in stock_items:
                if keyword_upper and keyword_upper not in item["symbol"] and keyword_upper not in item["name"].upper():
                    continue
                result.append({
                    "symbol": item["symbol"],
                    "baseAsset": item["baseAsset"],
                    "quoteAsset": "USDT",
                    "assetClass": "us_stock",
                    "instType": "SWAP",
                    "name": item["name"],
                })

            # 大宗商品永续（黄金/白银/原油等）同样仅存在 -USDT-SWAP，不阻断主搜索
            try:
                commodity_items = await self.list_commodity_perps()
            except Exception as exc:
                logger.warning(f"获取大宗商品永续列表失败，跳过: {exc}")
                commodity_items = []
            commodity_group_hit = keyword_raw in {"商品", "大宗", "贵金属", "大宗商品"}
            for item in commodity_items:
                if (
                    keyword_upper
                    and not commodity_group_hit
                    and keyword_upper not in item["symbol"]
                    and keyword_upper not in item["name"].upper()
                ):
                    continue
                result.append({
                    "symbol": item["symbol"],
                    "baseAsset": item["baseAsset"],
                    "quoteAsset": "USDT",
                    "assetClass": "commodity",
                    "instType": "SWAP",
                    "name": item["name"],
                })
            
            return result
        except Exception as e:
            logger.error(f"搜索交易对失败: {e}")
            raise

    async def list_stock_perps(self, popular_only: bool = False) -> List[Dict]:
        """列出 OKX 股票类（美股为主）USDT 永续合约。

        优先读交易所 /public/instruments（instCategory=3, state=live）并登记新上线标的；
        交易所不可用时回退到本地注册表。热门标的排在前面。
        """
        bases: List[str] = []
        specs: Dict[str, Dict] = {}
        if not popular_only:
            global _STOCK_INSTRUMENTS_CACHE
            cached_at, cached_specs = _STOCK_INSTRUMENTS_CACHE
            if cached_specs and (time.monotonic() - cached_at) < _STOCK_INSTRUMENTS_TTL_SECONDS:
                specs = dict(cached_specs)
                bases = list(specs.keys())
            else:
                try:
                    rows = await self._get_market_service().api.get_instruments("SWAP")
                    for row in rows or []:
                        inst_id = str(row.get("instId", ""))
                        if (
                            str(row.get("instCategory", "")) == OKX_STOCK_INST_CATEGORY
                            and inst_id.endswith("-USDT-SWAP")
                            and row.get("state", "live") == "live"
                        ):
                            base = inst_id[: -len("-USDT-SWAP")]
                            bases.append(base)
                            specs[base] = row
                    if specs:
                        register_stock_perp_bases(bases)
                        _STOCK_INSTRUMENTS_CACHE = (time.monotonic(), dict(specs))
                except Exception as exc:
                    logger.warning(f"拉取 OKX 股票永续 instruments 失败，使用本地注册表: {exc}")
                    bases = []
            if not bases:
                bases = all_stock_perp_bases()

        popular = [item["base"] for item in POPULAR_US_STOCK_PERPS]
        live_set = set(bases)
        ordered = [b for b in popular if popular_only or b in live_set]
        ordered += sorted(b for b in live_set if b not in set(popular))

        result: List[Dict] = []
        for base in ordered:
            meta = get_stock_perp_meta(base)
            spec = specs.get(base) or {}
            result.append({
                "symbol": stock_perp_inst_id(base),
                "canonical": f"{base}USDT",
                "baseAsset": base,
                "name": meta["name"],
                "category": meta["category"],
                "popular": base in _POPULAR_BASES,
                "maxLeverage": spec.get("lever"),
                "lotSz": spec.get("lotSz"),
                "minSz": spec.get("minSz"),
            })
        return result

    async def list_commodity_perps(self, popular_only: bool = False) -> List[Dict]:
        """列出 OKX 大宗商品（黄金/白银/原油等）USDT 永续合约。

        优先读交易所 /public/instruments（instCategory=4, state=live）并登记新上线标的；
        交易所不可用时回退到本地注册表。热门标的排在前面。
        """
        bases: List[str] = []
        specs: Dict[str, Dict] = {}
        if not popular_only:
            global _COMMODITY_INSTRUMENTS_CACHE
            cached_at, cached_specs = _COMMODITY_INSTRUMENTS_CACHE
            if cached_specs and (time.monotonic() - cached_at) < _STOCK_INSTRUMENTS_TTL_SECONDS:
                specs = dict(cached_specs)
                bases = list(specs.keys())
            else:
                try:
                    rows = await self._get_market_service().api.get_instruments("SWAP")
                    for row in rows or []:
                        inst_id = str(row.get("instId", ""))
                        if (
                            str(row.get("instCategory", "")) == OKX_COMMODITY_INST_CATEGORY
                            and inst_id.endswith("-USDT-SWAP")
                            and row.get("state", "live") == "live"
                        ):
                            base = inst_id[: -len("-USDT-SWAP")]
                            bases.append(base)
                            specs[base] = row
                    if specs:
                        register_commodity_perp_bases(bases)
                        _COMMODITY_INSTRUMENTS_CACHE = (time.monotonic(), dict(specs))
                except Exception as exc:
                    logger.warning(f"拉取 OKX 大宗商品永续 instruments 失败，使用本地注册表: {exc}")
                    bases = []
            if not bases:
                bases = all_commodity_perp_bases()

        popular = [item["base"] for item in POPULAR_COMMODITY_PERPS]
        live_set = set(bases)
        ordered = [b for b in popular if popular_only or b in live_set]
        ordered += sorted(b for b in live_set if b not in set(popular))

        result: List[Dict] = []
        for base in ordered:
            meta = get_commodity_perp_meta(base)
            spec = specs.get(base) or {}
            result.append({
                "symbol": commodity_perp_inst_id(base),
                "canonical": f"{base}USDT",
                "baseAsset": base,
                "name": meta["name"],
                "category": meta["category"],
                "popular": base in _POPULAR_COMMODITY_BASES,
                "maxLeverage": spec.get("lever"),
                "lotSz": spec.get("lotSz"),
                "minSz": spec.get("minSz"),
            })
        return result

    async def get_kline(
        self, 
        symbol: str, 
        interval: str, 
        limit: int = 100,
        session: Optional[AsyncSession] = None,
        inst_type: Optional[str] = None,
        is_sandbox: Optional[bool] = None,
    ) -> List[Dict]:
        """获取K线数据
        
        Args:
            symbol: 交易对，如 BTC-USDT (OKX格式) 或 BTCUSDT (前端格式)
            interval: 时间周期，如 15m, 1h, 4h, 1d
            limit: 获取数量
            session: 数据库会话；传入时优先读 MySQL 缓存，不足再补拉
            inst_type: 可选市场类型（SPOT / SWAP）；传入 SWAP 时映射为 *-USDT-SWAP 并直连实时行情
            is_sandbox: 可选环境标记（True 模拟盘 / False 实盘）；模拟盘严格跳过实盘缓存
            
        Returns:
            List[Dict]: K线数据列表
        """
        try:
            okx_symbol = self._resolve_okx_inst_id(symbol, inst_type=inst_type)
            db_interval = interval.lower()
            bypass_cache = bool(is_sandbox) or bool(inst_type and inst_type.strip().upper() == "SWAP")

            if session is not None and not bypass_cache:
                cached = await self._get_kline_from_cache(
                    session, okx_symbol, db_interval, limit
                )
                if cached:
                    logger.debug(
                        f"K线大盘缓存命中: {okx_symbol} {db_interval} bars={len(cached)}"
                    )
                    return cached

            okx_interval = self._convert_interval_to_okx(interval)
            market_service = self._get_market_service(is_sandbox=is_sandbox)
            kline_data = await market_service.get_candlesticks(
                inst_id=okx_symbol,
                bar=okx_interval,
                limit=limit
            )
            
            result = []
            for item in kline_data:
                if len(item) >= 6:
                    result.append({
                        "time": item[0],
                        "open": item[1],
                        "high": item[2],
                        "low": item[3],
                        "close": item[4],
                        "volume": item[5]
                    })
            
            result.reverse()
            return result
        except Exception as e:
            logger.error(f"获取K线数据失败: {symbol}, {e}")
            raise

    async def _get_kline_from_cache(
        self,
        session: AsyncSession,
        symbol: str,
        db_interval: str,
        limit: int,
    ) -> List[Dict]:
        """从 historical_klines 读取 K 线，不足时增量补拉。"""
        from backtest.kline_fetcher import KlineFetcher, ensure_and_get_klines

        interval_seconds = KlineFetcher.INTERVAL_SECONDS.get(db_interval, 900)
        end_time = datetime.now()
        start_time = end_time - timedelta(seconds=interval_seconds * max(limit, 1))

        rows = await ensure_and_get_klines(
            session,
            exchange="okx",
            symbol=symbol,
            interval=db_interval,
            start_time=start_time,
            end_time=end_time,
            limit=limit,
        )
        if len(rows) < min(limit, 5):
            return []

        result = []
        for row in rows[-limit:]:
            ts_ms = str(int(row.timestamp.timestamp() * 1000))
            result.append({
                "time": ts_ms,
                "open": str(row.open_price),
                "high": str(row.high_price),
                "low": str(row.low_price),
                "close": str(row.close_price),
                "volume": str(row.volume),
            })
        return result

    async def get_indicators(
        self,
        symbol: str,
        interval: str,
        session: Optional[AsyncSession] = None,
        inst_type: Optional[str] = None,
        is_sandbox: Optional[bool] = None,
    ) -> Dict:
        """获取市场指标数据
        
        Args:
            symbol: 交易对
            interval: 时间周期
            session: 数据库会话；传入时 K 线优先读 MySQL 缓存（ticker 仍走交易所）
            inst_type: 可选市场类型（SPOT / SWAP）
            is_sandbox: 可选环境标记（True 模拟盘 / False 实盘）
            
        Returns:
            Dict: 市场指标数据
        """
        try:
            okx_symbol = self._resolve_okx_inst_id(symbol, inst_type=inst_type)
            okx_interval = self._convert_interval_to_okx(interval)
            market_service = self._get_market_service(is_sandbox=is_sandbox)
            bypass_cache = bool(is_sandbox) or bool(inst_type and inst_type.strip().upper() == "SWAP")

            ticker = await market_service.get_ticker(okx_symbol)

            closes: List[Decimal] = []
            bars_through = None
            if session is not None and not bypass_cache:
                cached_klines = await self._get_kline_from_cache(
                    session, okx_symbol, interval.lower(), limit=50
                )
                if cached_klines:
                    bars_through = cached_klines[-1].get("time")
                for item in cached_klines:
                    try:
                        closes.append(Decimal(item["close"]))
                    except Exception:
                        pass

            if not closes:
                kline_data = await market_service.get_candlesticks(
                    inst_id=okx_symbol,
                    bar=okx_interval,
                    limit=50,
                )
                if kline_data:
                    bars_through = kline_data[0][0]
                for item in kline_data:
                    if len(item) >= 5:
                        try:
                            closes.append(Decimal(item[4]))
                        except Exception:
                            pass
                closes.reverse()

            latest_price = ticker.get("last", "0")
            open_24h = ticker.get("open24h", "0")
            high_24h = ticker.get("high24h", "0")
            low_24h = ticker.get("low24h", "0")
            vol_24h = ticker.get("volCcy24h", "0")
            
            try:
                last_val = Decimal(latest_price)
                open_val = Decimal(open_24h) if open_24h and open_24h != "0" else Decimal("1")
                change_24h = ((last_val - open_val) / open_val * 100).quantize(Decimal("0.01"))
            except Exception:
                change_24h = Decimal("0")
            
            ma5 = self._calculate_ma(closes, 5)
            ma10 = self._calculate_ma(closes, 10)
            ma20 = self._calculate_ma(closes, 20)
            rsi14 = self._calculate_rsi(closes, 14)
            macd, signal, histogram = self._calculate_macd(closes)
            volatility = self._calculate_volatility(closes)
            recommendation = self._get_recommendation(
                latest_price=Decimal(latest_price) if latest_price else Decimal("0"),
                ma5=ma5,
                ma20=ma20,
                rsi14=rsi14
            )
            
            return {
                "symbol": symbol,
                "instId": okx_symbol,
                "instType": "SWAP" if okx_symbol.upper().endswith("-SWAP") else "SPOT",
                "environment": "sandbox" if market_service.is_sandbox else "live",
                "interval": interval,
                "latestPrice": latest_price,
                "marketTime": ticker.get("ts"),
                "indicatorBarCount": len(closes),
                "indicatorBarsThrough": bars_through,
                "complete": len(closes) >= 26 and bool(ticker.get("ts")),
                "warnings": [] if len(closes) >= 26 else ["K线不足26根，部分指标不可可靠计算"],
                "change24h": str(change_24h),
                "high24h": high_24h,
                "low24h": low_24h,
                "volume24h": vol_24h,
                "ma5": str(ma5),
                "ma10": str(ma10),
                "ma20": str(ma20),
                "rsi14": str(rsi14),
                "macd": str(macd),
                "signal": str(signal),
                "histogram": str(histogram),
                "volatility": str(volatility),
                "recommendation": recommendation
            }
        except Exception as e:
            logger.error(f"获取市场指标失败: {symbol}, {e}")
            raise

    def _convert_symbol_to_okx(self, symbol: str) -> str:
        """转换交易对格式为OKX格式（与 ``lib.okx.symbol_utils.normalize_okx_symbol`` 一致）"""
        return normalize_okx_symbol(symbol)

    def _convert_interval_to_okx(self, interval: str) -> str:
        """转换时间周期格式为OKX格式
        
        前端格式: 15m, 1h, 4h, 1d
        OKX格式: 15m, 1H, 4H, 1D
        """
        interval_map = {
            "15m": "15m",
            "1h": "1H",
            "4h": "4H",
            "1d": "1D"
        }
        return interval_map.get(interval.lower(), interval)

    def _calculate_ma(self, closes: List[Decimal], period: int) -> Decimal:
        """计算移动平均线"""
        if len(closes) < period:
            return Decimal("0")
        
        recent = closes[-period:]
        return (sum(recent) / period).quantize(Decimal("0.01"))

    def _calculate_rsi(self, closes: List[Decimal], period: int = 14) -> Decimal:
        """计算RSI指标"""
        if len(closes) < period + 1:
            return Decimal("50")
        
        gains = []
        losses = []
        
        for i in range(1, len(closes)):
            change = closes[i] - closes[i-1]
            if change > 0:
                gains.append(change)
                losses.append(Decimal("0"))
            else:
                gains.append(Decimal("0"))
                losses.append(abs(change))
        
        if len(gains) < period:
            return Decimal("50")
        
        avg_gain = sum(gains[-period:]) / period
        avg_loss = sum(losses[-period:]) / period
        
        if avg_loss == 0:
            return Decimal("100")
        
        rs = avg_gain / avg_loss
        rsi = 100 - (100 / (1 + rs))
        
        return Decimal(str(rsi)).quantize(Decimal("0.01"))

    def _calculate_macd(
        self, 
        closes: List[Decimal], 
        fast: int = 12, 
        slow: int = 26, 
        signal_period: int = 9
    ) -> Tuple[Decimal, Decimal, Decimal]:
        """计算MACD指标"""
        if len(closes) < slow:
            return Decimal("0"), Decimal("0"), Decimal("0")
        
        ema_fast = self._calculate_ema(closes, fast)
        ema_slow = self._calculate_ema(closes, slow)
        
        macd = ema_fast - ema_slow
        
        signal = macd * Decimal("0.2")
        histogram = macd - signal
        
        return (
            macd.quantize(Decimal("0.01")),
            signal.quantize(Decimal("0.01")),
            histogram.quantize(Decimal("0.01"))
        )

    def _calculate_ema(self, closes: List[Decimal], period: int) -> Decimal:
        """计算指数移动平均线"""
        if len(closes) < period:
            return Decimal("0")
        
        multiplier = Decimal(2) / (period + 1)
        ema = sum(closes[:period]) / period
        
        for price in closes[period:]:
            ema = (price - ema) * multiplier + ema
        
        return ema

    def _calculate_volatility(self, closes: List[Decimal], period: int = 20) -> Decimal:
        """计算波动率"""
        if len(closes) < period:
            return Decimal("0")
        
        recent = closes[-period:]
        mean = sum(recent) / len(recent)
        
        if mean == 0:
            return Decimal("0")
        
        variance = sum((x - mean) ** 2 for x in recent) / len(recent)
        std_dev = variance.sqrt() if hasattr(variance, 'sqrt') else Decimal(str(float(variance) ** 0.5))
        
        volatility = (std_dev / mean * 100)
        
        return volatility.quantize(Decimal("0.01"))

    def _get_recommendation(
        self,
        latest_price: Decimal,
        ma5: Decimal,
        ma20: Decimal,
        rsi14: Decimal
    ) -> str:
        """获取交易建议
        
        基于简单的技术指标分析
        """
        bullish_signals = 0
        bearish_signals = 0
        
        if latest_price > ma5 > 0:
            bullish_signals += 1
        elif latest_price < ma5 > 0:
            bearish_signals += 1
        
        if ma5 > ma20 > 0:
            bullish_signals += 1
        elif ma5 < ma20 > 0:
            bearish_signals += 1
        
        if rsi14 < 30:
            bullish_signals += 1
        elif rsi14 > 70:
            bearish_signals += 1
        
        if bullish_signals > bearish_signals:
            return "bullish"
        elif bearish_signals > bullish_signals:
            return "bearish"
        else:
            return "neutral"

    # ==================== 自选交易对相关 ====================

    async def get_all_tickers_map(
        self,
        inst_type: str = "SWAP",
        force_refresh: bool = False,
    ) -> Dict[str, Dict[str, Any]]:
        """批量获取 OKX 全市场 Tickers（带 15 秒短缓存），供自选与机会分析复用。"""
        key = inst_type.upper()
        cached = _ALL_TICKERS_CACHE.get(key)
        now = time.monotonic()
        if not force_refresh and cached and (now - cached[0]) < _ALL_TICKERS_TTL_SECONDS:
            return cached[1]
        try:
            rows = await self._get_market_service().api.get_tickers(inst_type=key)
            mapping: Dict[str, Dict[str, Any]] = {}
            for row in rows or []:
                inst_id = str(row.get("instId") or "").upper()
                if inst_id:
                    mapping[inst_id] = row
            if mapping:
                _ALL_TICKERS_CACHE[key] = (now, mapping)
            return mapping
        except Exception as exc:
            logger.warning(f"批量获取 OKX {key} Tickers 失败: {exc}")
            return cached[1] if cached else {}

    @staticmethod
    def _candidate_symbols_for_lookup(raw_symbol: str, inst_type: Optional[str] = None) -> List[str]:
        norm = normalize_watchlist_symbol(raw_symbol, inst_type=inst_type)
        raw_clean = (raw_symbol or "").strip().upper()
        cands = [norm["symbol"]]
        if raw_clean and raw_clean not in cands:
            cands.append(raw_clean)
        if norm["instType"] == "SPOT":
            if norm["canonicalSymbol"] not in cands:
                cands.append(norm["canonicalSymbol"])
        return cands

    async def get_favorite_symbols(
        self,
        session: AsyncSession,
        user_id: str,
        group_name: Optional[str] = None,
        asset_class: Optional[str] = None,
        inst_type: Optional[str] = None,
    ) -> List[Dict]:
        """获取用户自选交易对列表"""
        try:
            favorites = await favorite_symbol_crud.get_user_favorites(
                session,
                user_id,
                group_name=group_name,
                asset_class=asset_class,
                inst_type=inst_type,
            )
            return [item.to_dict() for item in favorites]
        except Exception as e:
            logger.error(f"获取自选列表失败: {e}")
            raise

    async def get_enriched_favorites(
        self,
        session: AsyncSession,
        user_id: str,
        group_name: Optional[str] = None,
        asset_class: Optional[str] = None,
        inst_type: Optional[str] = None,
        force_refresh: bool = False,
    ) -> Dict[str, Any]:
        """获取带实时行情、入池涨跌、关注区触发状态、监控与深度研报角标的增强自选列表。"""
        all_rows = await favorite_symbol_crud.get_user_favorites(session, user_id)

        # 统计分组计数
        group_counts: Dict[str, int] = {}
        for row in all_rows:
            g = (row.group_name or "默认自选").strip() or "默认自选"
            group_counts[g] = group_counts.get(g, 0) + 1
        ordered_groups: List[Dict[str, Any]] = [{"name": "全部", "value": "all", "count": len(all_rows)}]
        seen_groups = set()
        for preset in DEFAULT_WATCHLIST_GROUPS:
            ordered_groups.append({"name": preset, "value": preset, "count": group_counts.get(preset, 0)})
            seen_groups.add(preset)
        for g_name, cnt in sorted(group_counts.items()):
            if g_name not in seen_groups:
                ordered_groups.append({"name": g_name, "value": g_name, "count": cnt})

        # 过滤当前视图记录
        filtered = [
            row
            for row in all_rows
            if (not group_name or group_name == "all" or (row.group_name or "默认自选") == group_name)
            and (not asset_class or asset_class == "all" or (row.asset_class or "crypto") == asset_class)
            and (not inst_type or inst_type == "all" or (row.inst_type or ("SWAP" if row.symbol.endswith("-SWAP") else "SPOT")) == inst_type)
        ]

        # 并发拉取全市场 SWAP + SPOT Tickers（只需 2 次请求覆盖全部自选）
        need_swap = any((r.inst_type == "SWAP") or r.symbol.endswith("-SWAP") or (r.asset_class == "us_stock") for r in filtered)
        need_spot = any((r.inst_type == "SPOT") and not r.symbol.endswith("-SWAP") for r in filtered)
        swap_task = self.get_all_tickers_map("SWAP", force_refresh=force_refresh) if need_swap else asyncio.sleep(0, result={})
        spot_task = self.get_all_tickers_map("SPOT", force_refresh=force_refresh) if need_spot else asyncio.sleep(0, result={})
        swap_map, spot_map = await asyncio.gather(swap_task, spot_task)

        # 聚合用户的启用数据监控 & 最近 7 天深度研报状态
        monitor_symbols: set[str] = set()
        research_map: Dict[str, Dict[str, Any]] = {}
        try:
            from models.inner_models.data_monitor_model import MonitorTaskModel
            m_rows = (
                await session.execute(
                    select(MonitorTaskModel.symbol).where(
                        and_(MonitorTaskModel.user_id == user_id, MonitorTaskModel.enabled.is_(True))
                    )
                )
            ).scalars().all()
            for sym in m_rows:
                if sym:
                    monitor_symbols.add(str(sym).upper())
                    monitor_symbols.add(str(sym).upper().replace("-SWAP", "").replace("-", ""))
        except Exception as exc:
            logger.debug(f"聚合自选监控状态失败（忽略）: {exc}")

        try:
            from models.inner_models.deep_research_model import DeepResearchReportModel
            cutoff = datetime.now() - timedelta(days=7)
            r_rows = (
                await session.execute(
                    select(DeepResearchReportModel)
                    .where(
                        and_(
                            DeepResearchReportModel.user_id == user_id,
                            DeepResearchReportModel.status == "completed",
                            DeepResearchReportModel.created_at >= cutoff,
                        )
                    )
                    .order_by(desc(DeepResearchReportModel.created_at))
                    .limit(100)
                )
            ).scalars().all()
            for rep in r_rows:
                key_full = (rep.symbol or "").upper()
                key_canon = key_full.replace("-SWAP", "").replace("-", "")
                info = {
                    "id": rep.id,
                    "overallBias": rep.overall_bias or "neutral",
                    "confidence": int(rep.confidence or 0),
                    "createdAt": rep.created_at.isoformat() if rep.created_at else None,
                }
                if key_full and key_full not in research_map:
                    research_map[key_full] = info
                if key_canon and key_canon not in research_map:
                    research_map[key_canon] = info
        except Exception as exc:
            logger.debug(f"聚合自选研报状态失败（忽略）: {exc}")

        enriched_items: List[Dict[str, Any]] = []
        in_zone_count = 0
        for row in filtered:
            item = row.to_dict()
            norm = normalize_watchlist_symbol(row.symbol, inst_type=row.inst_type)
            inst_id = norm["symbol"]
            canon = norm["canonicalSymbol"]
            ticker = (
                swap_map.get(inst_id)
                or spot_map.get(inst_id)
                or swap_map.get(f"{norm['baseAsset']}-USDT-SWAP")
                or spot_map.get(f"{norm['baseAsset']}-USDT")
            )

            latest_price: Optional[float] = None
            change_24h: Optional[float] = None
            high_24h: Optional[float] = None
            low_24h: Optional[float] = None
            volume_24h: Optional[float] = None

            if ticker:
                try:
                    last_f = float(ticker.get("last") or 0)
                    open_f = float(ticker.get("open24h") or 0)
                    if last_f > 0:
                        latest_price = last_f
                    if last_f > 0 and open_f > 0:
                        change_24h = round((last_f - open_f) / open_f * 100.0, 2)
                    high_f = float(ticker.get("high24h") or 0)
                    low_f = float(ticker.get("low24h") or 0)
                    if high_f > 0:
                        high_24h = high_f
                    if low_f > 0:
                        low_24h = low_f
                    # SWAP 的 volCcy24h 是基础币种张/币数，估算 USDT 成交额；SPOT 的 volCcy24h 已经是 USDT
                    vol_ccy = float(ticker.get("volCcy24h") or 0)
                    if norm["instType"] == "SWAP" and latest_price:
                        volume_24h = round(vol_ccy * latest_price, 2)
                    else:
                        volume_24h = round(vol_ccy, 2)
                except (TypeError, ValueError):
                    pass

            since_added_pct: Optional[float] = None
            if latest_price and row.added_price and row.added_price > 0:
                since_added_pct = round((latest_price - row.added_price) / row.added_price * 100.0, 2)

            zone_status = "none"
            if latest_price:
                low_z = row.target_entry_low
                high_z = row.target_entry_high
                inv = row.invalidation_price
                tgt = row.target_price
                bias = row.bias or "neutral"
                if low_z is not None and high_z is not None and min(low_z, high_z) <= latest_price <= max(low_z, high_z):
                    zone_status = "in_zone"
                    in_zone_count += 1
                elif bias == "short":
                    if tgt is not None and latest_price <= tgt:
                        zone_status = "hit_target"
                    elif inv is not None and latest_price >= inv:
                        zone_status = "invalidated"
                    elif low_z is not None or high_z is not None:
                        zone_status = "waiting"
                else:
                    if tgt is not None and latest_price >= tgt:
                        zone_status = "hit_target"
                    elif inv is not None and latest_price <= inv:
                        zone_status = "invalidated"
                    elif low_z is not None or high_z is not None:
                        zone_status = "waiting"

            item.update({
                "latestPrice": latest_price,
                "change24h": change_24h,
                "high24h": high_24h,
                "low24h": low_24h,
                "volume24h": volume_24h,
                "sinceAddedPct": since_added_pct,
                "zoneStatus": zone_status,
                "hasMonitor": (inst_id in monitor_symbols) or (canon in monitor_symbols),
                "latestResearch": research_map.get(inst_id) or research_map.get(canon),
            })
            enriched_items.append(item)

        return {
            "list": enriched_items,
            "groups": ordered_groups,
            "summary": {
                "total": len(all_rows),
                "filtered": len(enriched_items),
                "inZoneCount": in_zone_count,
                "updatedAt": datetime.now().isoformat(),
            },
        }

    async def add_favorite_symbol(
        self,
        session: AsyncSession,
        user_id: str,
        symbol: str,
        name: Optional[str] = None,
        *,
        inst_type: Optional[str] = None,
        group_name: Optional[str] = None,
        pinned: bool = False,
        source: str = "manual",
        bias: str = "neutral",
        added_price: Optional[float] = None,
        target_entry_low: Optional[float] = None,
        target_entry_high: Optional[float] = None,
        invalidation_price: Optional[float] = None,
        target_price: Optional[float] = None,
        opportunity_score: Optional[int] = None,
        thesis: Optional[str] = None,
        tags: Optional[List[str]] = None,
    ) -> Dict:
        """添加自选交易对（规范化标的并自动补齐入池价）"""
        try:
            norm = normalize_watchlist_symbol(symbol, inst_type=inst_type)
            norm_symbol = norm["symbol"]
            alt_symbols = self._candidate_symbols_for_lookup(symbol, inst_type=inst_type)

            exists = await favorite_symbol_crud.is_favorite(
                session, user_id, norm_symbol, alt_symbols=alt_symbols
            )
            if exists:
                raise ValueError(f"交易对 {norm_symbol} 已在自选列表中")

            count = await favorite_symbol_crud.get_favorites_count(session, user_id)
            if count >= MAX_FAVORITE_SYMBOLS:
                raise ValueError(f"自选数量已达上限（{MAX_FAVORITE_SYMBOLS}个）")

            resolved_added_price = added_price
            if resolved_added_price is None:
                try:
                    t_map = await self.get_all_tickers_map(norm["instType"])
                    t_row = t_map.get(norm_symbol)
                    if t_row and float(t_row.get("last") or 0) > 0:
                        resolved_added_price = float(t_row["last"])
                except Exception:
                    pass

            effective_group = group_name
            if not effective_group:
                effective_group = "美股永续" if norm["assetClass"] == "us_stock" else "默认自选"

            favorite = await favorite_symbol_crud.add_favorite(
                session,
                user_id,
                norm_symbol,
                canonical_symbol=norm["canonicalSymbol"],
                name=name or norm["defaultName"],
                asset_class=norm["assetClass"],
                inst_type=norm["instType"],
                group_name=effective_group,
                pinned=bool(pinned),
                source=source or "manual",
                bias=bias or "neutral",
                added_price=resolved_added_price,
                target_entry_low=target_entry_low,
                target_entry_high=target_entry_high,
                invalidation_price=invalidation_price,
                target_price=target_price,
                opportunity_score=opportunity_score,
                thesis=thesis,
                tags=tags,
            )
            return favorite.to_dict()
        except ValueError:
            raise
        except Exception as e:
            logger.error(f"添加自选失败: {e}")
            raise

    async def update_favorite_symbol(
        self,
        session: AsyncSession,
        user_id: str,
        favorite_id: int,
        updates: Dict[str, Any],
    ) -> Dict:
        """编辑自选记录的分组、置顶、方向、关注区间与备注"""
        favorite = await favorite_symbol_crud.get_favorite_by_id(session, favorite_id, user_id)
        if not favorite:
            raise ValueError("自选记录不存在")
        updated = await favorite_symbol_crud.update_favorite(session, favorite, updates)
        return updated.to_dict()

    async def remove_favorite_symbol(
        self,
        session: AsyncSession,
        user_id: str,
        symbol: str,
    ) -> bool:
        """移除自选交易对"""
        try:
            alt_symbols = self._candidate_symbols_for_lookup(symbol)
            result = await favorite_symbol_crud.remove_favorite(
                session, user_id, symbol, alt_symbols=alt_symbols
            )
            if not result:
                raise ValueError(f"交易对 {symbol} 不在自选列表中")
            return True
        except ValueError:
            raise
        except Exception as e:
            logger.error(f"移除自选失败: {e}")
            raise

    async def remove_favorite_by_id(
        self,
        session: AsyncSession,
        user_id: str,
        favorite_id: int,
    ) -> bool:
        result = await favorite_symbol_crud.remove_favorite_by_id(session, favorite_id, user_id)
        if not result:
            raise ValueError("自选记录不存在")
        return True

    async def batch_update_favorites(
        self,
        session: AsyncSession,
        user_id: str,
        favorite_ids: List[int],
        action: str,
        group_name: Optional[str] = None,
    ) -> int:
        if action == "move_group" and not (group_name or "").strip():
            raise ValueError("移动分组时请指定目标分组名称")
        return await favorite_symbol_crud.batch_update_favorites(
            session, user_id, favorite_ids, action, group_name=group_name
        )

    async def is_symbol_favorite(
        self,
        session: AsyncSession,
        user_id: str,
        symbol: str,
    ) -> bool:
        """判断交易对是否已自选"""
        try:
            alt_symbols = self._candidate_symbols_for_lookup(symbol)
            return await favorite_symbol_crud.is_favorite(
                session, user_id, symbol, alt_symbols=alt_symbols
            )
        except Exception as e:
            logger.error(f"判断自选状态失败: {e}")
            return False

    async def update_favorite_sort(
        self,
        session: AsyncSession,
        user_id: str,
        items: List[dict],
    ) -> bool:
        """更新自选排序"""
        try:
            return await favorite_symbol_crud.update_sort_order(session, user_id, items)
        except Exception as e:
            logger.error(f"更新自选排序失败: {e}")
            raise
