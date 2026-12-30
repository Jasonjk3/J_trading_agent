#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
K线数据获取器
用于从交易所获取历史K线数据并存储到数据库
"""
import asyncio
from decimal import Decimal
from datetime import datetime, timedelta
from typing import Any, Iterable, List, Dict, Optional, Sequence, Tuple, TYPE_CHECKING

if TYPE_CHECKING:
    from models.inner_models.backtest_model import HistoricalKlineModel
from loguru import logger

from sqlalchemy.ext.asyncio import AsyncSession

from lib.okx.symbol_utils import normalize_okx_symbol
from app.v1.crud.backtest_crud import (
    get_klines,
    get_kline_timestamps,
    batch_create_klines,
    count_klines,
    get_latest_kline,
    get_earliest_kline,
)


def okx_timeframe_to_db_interval(okx_bar: str) -> str:
    """
    OKX bar（如 4H、1m、1M）转为库表 historical_klines.interval 使用的键。
    与回测 KlineInterval（1h、4h）一致；月线保留 1M，避免与 1 分钟 1m 混淆。
    """
    if okx_bar == "1M":
        return "1M"
    return okx_bar.lower()


def _normalize_db_symbol(symbol: str) -> str:
    """统一库内 symbol 键，避免 BTCUSDT / BTC-USDT 缓存穿透。"""
    return normalize_okx_symbol(symbol)


class KlineFetcher:
    """K线数据获取器"""
    
    # DB interval -> OKX bar（与技术分析 TIMEFRAME 对齐）
    INTERVAL_MAP = {
        '1m': '1m',
        '5m': '5m',
        '15m': '15m',
        '30m': '30m',
        '1h': '1H',
        '2h': '2H',
        '4h': '4H',
        '6h': '6H',
        '12h': '12H',
        '1d': '1D',
        '1w': '1W',
        '1M': '1M',
    }
    
    # 每根K线的秒数（1M 按 30 天近似，仅用于覆盖率估算）
    INTERVAL_SECONDS = {
        '1m': 60,
        '5m': 300,
        '15m': 900,
        '30m': 1800,
        '1h': 3600,
        '2h': 7200,
        '4h': 14400,
        '6h': 21600,
        '12h': 43200,
        '1d': 86400,
        '1w': 604800,
        '1M': 2592000,
    }

    CACHE_COVERAGE_RATIO = 0.95
    
    def __init__(self, exchange: str = 'okx'):
        self.exchange = exchange
        self._market_service = None
    
    async def _get_market_service(self):
        """获取交易所市场服务（懒加载）"""
        if self._market_service is None:
            try:
                from lib.okx.okx_market_service import OkxMarketService
                self._market_service = OkxMarketService()
            except Exception as e:
                logger.warning(f"无法初始化 OKX 市场服务: {e}")
                return None
        return self._market_service

    def _interval_seconds(self, interval: str) -> int:
        return self.INTERVAL_SECONDS.get(interval, 900)

    @staticmethod
    def _to_naive_dt(value: datetime) -> datetime:
        """统一转为库内使用的 naive 本地时间口径。"""
        if value.tzinfo is not None:
            return value.astimezone().replace(tzinfo=None)
        return value

    @staticmethod
    def _parse_okx_kline_volumes(
        okx_symbol: str,
        kline: Sequence[Any],
    ) -> Tuple[Decimal, Optional[Decimal]]:
        """解析 OKX V5 K 线成交量与成交额（区分 SPOT 与 -SWAP 列定义）。

        OKX 返回列: [ts, o, h, l, c, vol, volCcy, volCcyQuote, confirm]
        - -SWAP: vol 为合约张数，volCcy 为标的币数（如 XAU），volCcyQuote 为 USDT 成交额；
        - SPOT:  vol 为标的币数，volCcy/volCcyQuote 为计价币（USDT）成交额。
        """
        is_swap = str(okx_symbol or "").strip().upper().endswith("-SWAP")
        has_col6 = len(kline) > 6 and kline[6] not in (None, "")
        has_col7 = len(kline) > 7 and kline[7] not in (None, "")
        if is_swap:
            volume = Decimal(str(kline[6])) if has_col6 else Decimal(str(kline[5]))
            if has_col7:
                quote_volume: Optional[Decimal] = Decimal(str(kline[7]))
            elif has_col6:
                quote_volume = volume * Decimal(str(kline[4]))
            else:
                quote_volume = None
            return volume, quote_volume
        volume = Decimal(str(kline[5]))
        if has_col7:
            quote_volume = Decimal(str(kline[7]))
        elif has_col6:
            quote_volume = Decimal(str(kline[6]))
        else:
            quote_volume = None
        return volume, quote_volume

    def _plan_missing_gap_segments(
        self,
        existing_timestamps: Iterable[datetime],
        start_time: datetime,
        end_time: datetime,
        interval_seconds: int,
        max_merge_gap_bars: int = 2,
    ) -> List[Tuple[datetime, datetime]]:
        """逐时间戳精准扫描缺失点并聚合成连续缺失段（两端均包含）。"""
        start = self._to_naive_dt(start_time)
        end = self._to_naive_dt(end_time)
        if interval_seconds <= 0 or end < start:
            return []

        expected_count = int((end - start).total_seconds() // interval_seconds) + 1
        if expected_count <= 0:
            return []

        existing_set = {self._to_naive_dt(ts) for ts in existing_timestamps}
        bar_delta = timedelta(seconds=interval_seconds)
        merge_span = timedelta(seconds=(max(0, max_merge_gap_bars) + 1) * interval_seconds)

        segments: List[Tuple[datetime, datetime]] = []
        seg_start: Optional[datetime] = None
        seg_end: Optional[datetime] = None

        for index in range(expected_count):
            ts = start + timedelta(seconds=index * interval_seconds)
            if ts not in existing_set:
                if seg_start is None:
                    seg_start = ts
                    seg_end = ts
                elif seg_end is not None and ts - seg_end <= bar_delta:
                    seg_end = ts
                else:
                    segments.append((seg_start, seg_end))
                    seg_start = ts
                    seg_end = ts

        if seg_start is not None and seg_end is not None:
            segments.append((seg_start, seg_end))

        if len(segments) <= 1:
            return segments

        merged: List[Tuple[datetime, datetime]] = [segments[0]]
        for cur_start, cur_end in segments[1:]:
            prev_start, prev_end = merged[-1]
            if cur_start - prev_end <= merge_span:
                merged[-1] = (prev_start, cur_end)
            else:
                merged.append((cur_start, cur_end))
        return merged

    def _is_cache_sufficient(
        self,
        existing_count: int,
        expected_count: int,
        latest_ts: Optional[datetime],
        end_time: datetime,
        interval_seconds: int,
    ) -> bool:
        if expected_count <= 0:
            return existing_count > 0
        if existing_count < int(expected_count * self.CACHE_COVERAGE_RATIO):
            return False
        if latest_ts is None:
            return False
        freshness_cutoff = end_time - timedelta(seconds=interval_seconds)
        return latest_ts >= freshness_cutoff

    def _plan_fetch_segments(
        self,
        start_time: datetime,
        end_time: datetime,
        interval_seconds: int,
        existing_count: int,
        expected_count: int,
        latest: Optional["HistoricalKlineModel"],
        earliest: Optional["HistoricalKlineModel"],
    ) -> List[Tuple[datetime, datetime]]:
        """规划需从交易所补拉的区间（尾部增量 + 头部回填）。"""
        if self._is_cache_sufficient(
            existing_count, expected_count,
            latest.timestamp if latest else None,
            end_time, interval_seconds,
        ):
            return []

        segments: List[Tuple[datetime, datetime]] = []
        bar_delta = timedelta(seconds=interval_seconds)

        if latest and latest.timestamp >= start_time:
            tail_start = latest.timestamp
            if tail_start < end_time - bar_delta:
                segments.append((tail_start, end_time))
        else:
            segments.append((start_time, end_time))
            return segments

        if earliest and earliest.timestamp > start_time + bar_delta:
            head_end = earliest.timestamp
            if head_end > start_time:
                segments.insert(0, (start_time, head_end))

        if not segments:
            segments.append((start_time, end_time))
        return segments
    
    async def fetch_and_store_klines(
        self,
        session: AsyncSession,
        symbol: str,
        interval: str,
        start_time: datetime,
        end_time: datetime,
        strict_continuous: bool = False,
    ) -> int:
        """
        获取并存储K线数据（有缓存时跳过 API；不足时按缺口增量补拉）。

        Args:
            session: 数据库会话
            symbol: 交易对，如 "BTCUSDT" 或 "BTC-USDT"
            interval: K线周期
            start_time: 开始时间
            end_time: 结束时间
            strict_continuous: 是否启用逐时间戳精准缺口扫描（正式回测启用）

        Returns:
            int: 新增的K线数量
        """
        symbol = _normalize_db_symbol(symbol)
        interval_seconds = self._interval_seconds(interval)
        norm_start = self._to_naive_dt(start_time)
        norm_end = self._to_naive_dt(end_time)

        if strict_continuous and interval != "1M":
            existing_timestamps = await get_kline_timestamps(
                session, self.exchange, symbol, interval, norm_start, norm_end
            )
            segments = self._plan_missing_gap_segments(
                existing_timestamps, norm_start, norm_end, interval_seconds
            )
            if not segments:
                logger.info(
                    f"K线连续性校验命中缓存(100%): {symbol} {interval} "
                    f"[{norm_start.isoformat()} ~ {norm_end.isoformat()}], "
                    f"existing={len(existing_timestamps)}"
                )
                return 0
            logger.info(
                f"K线连续性扫描发现 {len(segments)} 个缺口段: {symbol} {interval}"
            )
        else:
            expected_count = max(
                1, int((norm_end - norm_start).total_seconds() / interval_seconds)
            )
            existing_count = await count_klines(
                session, self.exchange, symbol, interval, norm_start, norm_end
            )
            latest = await get_latest_kline(session, self.exchange, symbol, interval)
            earliest = await get_earliest_kline(
                session, self.exchange, symbol, interval, norm_start, norm_end
            )

            segments = self._plan_fetch_segments(
                norm_start, norm_end, interval_seconds,
                existing_count, expected_count, latest, earliest,
            )
            if not segments:
                logger.info(
                    f"K线缓存命中: {symbol} {interval} "
                    f"{existing_count}/{expected_count}, latest={getattr(latest, 'timestamp', None)}"
                )
                return 0

        market_service = await self._get_market_service()
        if not market_service:
            logger.warning("无法获取交易所服务，跳过数据获取")
            return 0

        okx_symbol = symbol
        okx_interval = self.INTERVAL_MAP.get(interval, '15m')
        total_saved = 0

        for seg_start, seg_end in segments:
            logger.info(
                f"K线增量补拉: {okx_symbol} {okx_interval} "
                f"[{seg_start.isoformat()} ~ {seg_end.isoformat()}]"
            )
            saved = await self._fetch_segment_from_exchange(
                session, market_service, symbol, okx_symbol, okx_interval,
                interval, seg_start, seg_end,
            )
            total_saved += saved

        return total_saved

    async def _fetch_segment_from_exchange(
        self,
        session: AsyncSession,
        market_service,
        db_symbol: str,
        okx_symbol: str,
        okx_interval: str,
        db_interval: str,
        start_time: datetime,
        end_time: datetime,
    ) -> int:
        """从交易所分页拉取一个时间区间（两端均包含）并写入库。"""
        norm_start = self._to_naive_dt(start_time)
        norm_end = self._to_naive_dt(end_time)
        interval_seconds = max(1, self._interval_seconds(db_interval))
        expected_bars = max(
            1, int((norm_end - norm_start).total_seconds() // interval_seconds) + 1
        )
        max_pages = max(10, (expected_bars // 80) + 10)
        start_ms = int(norm_start.timestamp() * 1000)

        dedup_by_ts: Dict[datetime, Dict] = {}
        # OKX after 为严格小于语义，起始偏移 +1ms 确保包含 end_time 当根 K 线
        current_end = norm_end + timedelta(milliseconds=1)
        use_history = False
        pages = 0

        try:
            while current_end > norm_start and pages < max_pages:
                pages += 1
                after_ts = str(int(current_end.timestamp() * 1000))

                if use_history:
                    klines = await market_service.get_history_candlesticks(
                        inst_id=okx_symbol,
                        bar=okx_interval,
                        after=after_ts,
                        limit=100,
                    )
                else:
                    klines = await market_service.get_candlesticks(
                        inst_id=okx_symbol,
                        bar=okx_interval,
                        after=after_ts,
                        limit=300,
                    )
                    if not klines and hasattr(market_service, "get_history_candlesticks"):
                        use_history = True
                        logger.info(
                            f"OKX /market/candles 返回空，自动回退 /market/history-candles: "
                            f"{okx_symbol} {okx_interval} after={after_ts}"
                        )
                        klines = await market_service.get_history_candlesticks(
                            inst_id=okx_symbol,
                            bar=okx_interval,
                            after=after_ts,
                            limit=100,
                        )

                if not klines:
                    break

                batch_oldest_ts = min(int(k[0]) for k in klines)
                for kline in klines:
                    # OKX 9列返回中 kline[8] == "0" 表示尚未收盘的实时 K 线，严禁写入历史库造成低成交量脏快照
                    if len(kline) > 8 and str(kline[8]).strip() == "0":
                        continue
                    ts = datetime.fromtimestamp(int(kline[0]) / 1000)
                    if ts < norm_start or ts > norm_end:
                        continue
                    parsed_vol, parsed_quote_vol = self._parse_okx_kline_volumes(
                        okx_symbol, kline
                    )
                    dedup_by_ts[ts] = {
                        'exchange': self.exchange,
                        'symbol': db_symbol,
                        'interval': db_interval,
                        'timestamp': ts,
                        'open_price': Decimal(kline[1]),
                        'high_price': Decimal(kline[2]),
                        'low_price': Decimal(kline[3]),
                        'close_price': Decimal(kline[4]),
                        'volume': parsed_vol,
                        'quote_volume': parsed_quote_vol,
                    }

                if batch_oldest_ts <= start_ms:
                    break

                next_end = datetime.fromtimestamp(batch_oldest_ts / 1000)
                if next_end >= current_end:
                    break

                current_end = next_end
                await asyncio.sleep(0.2)

            if dedup_by_ts:
                ordered_klines = [dedup_by_ts[k] for k in sorted(dedup_by_ts.keys())]
                total_saved = 0
                batch_size = 500
                for idx in range(0, len(ordered_klines), batch_size):
                    chunk = ordered_klines[idx:idx + batch_size]
                    total_saved += await batch_create_klines(session, chunk)
                await session.commit()
                logger.info(f"保存 {db_symbol} K线数据: {total_saved} 条")
                return total_saved
            return 0

        except Exception as e:
            logger.error(f"获取K线数据失败: {e}")
            return 0


async def ensure_and_get_klines(
    session: AsyncSession,
    exchange: str,
    symbol: str,
    interval: str,
    start_time: datetime,
    end_time: datetime,
    limit: int = 10000,
) -> List["HistoricalKlineModel"]:
    """
    缓存旁路：先按区间补全库内数据（不足则从交易所增量拉取并 INSERT IGNORE），再返回查询结果。
    """
    symbol = _normalize_db_symbol(symbol)
    fetcher = KlineFetcher(exchange)
    await fetcher.fetch_and_store_klines(
        session, symbol, interval, start_time, end_time
    )
    return await get_klines(
        session,
        exchange,
        symbol,
        interval,
        start_time,
        end_time,
        limit=limit,
    )


async def ensure_kline_data(
    session: AsyncSession,
    exchange: str,
    symbols: List[str],
    interval: str,
    start_time: datetime,
    end_time: datetime,
    strict_continuous: bool = True,
) -> Dict[str, int]:
    """
    确保K线数据存在，如果不存在则从交易所获取
    
    Args:
        session: 数据库会话
        exchange: 交易所
        symbols: 交易对列表
        interval: K线周期
        start_time: 开始时间
        end_time: 结束时间
        strict_continuous: 是否启用逐时间戳精准缺口扫描（默认 True）
        
    Returns:
        Dict[str, int]: 每个交易对获取的数据数量
    """
    fetcher = KlineFetcher(exchange)
    result = {}
    
    for symbol in symbols:
        norm_symbol = _normalize_db_symbol(symbol)
        count = await fetcher.fetch_and_store_klines(
            session,
            norm_symbol,
            interval,
            start_time,
            end_time,
            strict_continuous=strict_continuous,
        )
        result[symbol] = count
    
    return result
