# -*- coding: utf-8 -*-
"""KlineFetcher 严格连续性缺口扫描与历史回退单测。"""

import asyncio
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from backtest import kline_fetcher as kf_module
from backtest.backtest_runner import _validate_real_kline_coverage, _lookback_bars
from backtest.kline_fetcher import KlineFetcher, ensure_kline_data


def _make_okx_candle(ts: datetime, close: str = "1600.0") -> list:
    ms = str(int(ts.timestamp() * 1000))
    return [ms, close, close, close, close, "100", "160000"]


class _FakeSession:
    def __init__(self):
        self.committed = 0

    async def commit(self):
        self.committed += 1


class _FakeMarketService:
    def __init__(self, candles_by_call=None, history_by_call=None, all_bars=None):
        self.candles_calls = []
        self.history_calls = []
        self._candles_by_call = candles_by_call
        self._history_by_call = history_by_call
        self._all_bars = sorted(all_bars or [], key=lambda r: int(r[0]), reverse=True)

    def _slice_after(self, after_ts: str, limit: int):
        cutoff = int(after_ts)
        rows = [row for row in self._all_bars if int(row[0]) < cutoff]
        return rows[:limit]

    async def get_candlesticks(self, inst_id: str, bar: str = "1h", before=None, after=None, limit: int = 300):
        self.candles_calls.append({"inst_id": inst_id, "bar": bar, "after": after, "limit": limit})
        if self._candles_by_call is not None:
            return self._candles_by_call(inst_id, bar, after, limit)
        return self._slice_after(after, limit)

    async def get_history_candlesticks(self, inst_id: str, bar: str = "1h", before=None, after=None, limit: int = 100):
        self.history_calls.append({"inst_id": inst_id, "bar": bar, "after": after, "limit": limit})
        if self._history_by_call is not None:
            return self._history_by_call(inst_id, bar, after, limit)
        return self._slice_after(after, limit)


def test_plan_missing_gap_segments_merging_and_splitting():
    fetcher = KlineFetcher("okx")
    base = datetime(2026, 12, 1, 0, 0, 0)
    end = base + timedelta(hours=25)
    # 缺失: 2, 3 | (隔 4 一根 -> 合并) | 5, 6 | (隔 7..16 十根 -> 拆开) | 17, 18
    missing_idx = {2, 3, 5, 6, 17, 18}
    existing = [
        base + timedelta(hours=i)
        for i in range(26)
        if i not in missing_idx
    ]
    segments = fetcher._plan_missing_gap_segments(existing, base, end, 3600, max_merge_gap_bars=2)
    assert segments == [
        (base + timedelta(hours=2), base + timedelta(hours=6)),
        (base + timedelta(hours=17), base + timedelta(hours=18)),
    ]


def test_strict_continuous_high_coverage_backfills_exact_middle_gap(monkeypatch):
    async def _run():
        base = datetime(2026, 12, 1, 0, 0, 0)
        total_bars = 100
        end = base + timedelta(hours=total_bars - 1)
        # 覆盖率 = 95% (缺中间 5 根 60..64)
        missing_indices = set(range(60, 65))
        db_rows = {
            base + timedelta(hours=i): _make_okx_candle(base + timedelta(hours=i))
            for i in range(total_bars)
            if i not in missing_indices
        }
        all_exchange_bars = [
            _make_okx_candle(base + timedelta(hours=i)) for i in range(total_bars)
        ]
        fake_market = _FakeMarketService(all_bars=all_exchange_bars)
        saved_chunks = []

        async def fake_get_ts(session, exchange, symbol, interval, start_time, end_time):
            return sorted(ts for ts in db_rows.keys() if start_time <= ts <= end_time)

        async def fake_batch_create(session, klines):
            saved_chunks.append(list(klines))
            for row in klines:
                db_rows[row["timestamp"]] = _make_okx_candle(row["timestamp"])
            return len(klines)

        monkeypatch.setattr(kf_module, "get_kline_timestamps", fake_get_ts)
        monkeypatch.setattr(kf_module, "batch_create_klines", fake_batch_create)

        fetcher = KlineFetcher("okx")
        fetcher._market_service = fake_market
        session = _FakeSession()

        # 用 ensure_kline_data 的默认 strict_continuous=True 语义
        monkeypatch.setattr(
            kf_module,
            "KlineFetcher",
            lambda exchange: fetcher,
        )
        res = await ensure_kline_data(
            session=session,
            exchange="okx",
            symbols=["ETHUSDT"],
            interval="1h",
            start_time=base,
            end_time=end,
        )

        assert res == {"ETHUSDT": 5}
        assert len(fake_market.candles_calls) == 1
        expected_after_ms = int((base + timedelta(hours=64)).timestamp() * 1000) + 1
        assert fake_market.candles_calls[0]["after"] == str(expected_after_ms)
        saved_ts = [row["timestamp"] for chunk in saved_chunks for row in chunk]
        assert saved_ts == [base + timedelta(hours=i) for i in range(60, 65)]
        assert session.committed == 1

    asyncio.run(_run())


def test_single_bar_gap_includes_end_time_boundary(monkeypatch):
    async def _run():
        target_ts = datetime(2026, 12, 25, 17, 0, 0)
        fake_market = _FakeMarketService(all_bars=[_make_okx_candle(target_ts, "1575.5")])
        saved = []

        async def fake_get_ts(session, exchange, symbol, interval, start_time, end_time):
            return []

        async def fake_batch_create(session, klines):
            saved.extend(klines)
            return len(klines)

        monkeypatch.setattr(kf_module, "get_kline_timestamps", fake_get_ts)
        monkeypatch.setattr(kf_module, "batch_create_klines", fake_batch_create)

        fetcher = KlineFetcher("okx")
        fetcher._market_service = fake_market
        session = _FakeSession()

        count = await fetcher.fetch_and_store_klines(
            session=session,
            symbol="ETHUSDT",
            interval="1h",
            start_time=target_ts,
            end_time=target_ts,
            strict_continuous=True,
        )

        assert count == 1
        assert len(fake_market.candles_calls) == 1
        assert fake_market.candles_calls[0]["after"] == str(int(target_ts.timestamp() * 1000) + 1)
        assert [r["timestamp"] for r in saved] == [target_ts]

    asyncio.run(_run())


def test_fallback_to_history_candles_when_recent_endpoint_empty(monkeypatch):
    async def _run():
        start = datetime(2026, 11, 1, 0, 0, 0)
        # 130 根 1h K线，history-candles 每页最多 100 根，验证翻页继续走 history
        end = start + timedelta(hours=129)
        all_bars = [_make_okx_candle(start + timedelta(hours=i)) for i in range(130)]
        all_bars_desc = list(reversed(all_bars))

        def empty_recent(inst_id, bar, after, limit):
            return []

        def paged_history(inst_id, bar, after, limit):
            assert limit == 100
            cutoff = int(after)
            return [r for r in all_bars_desc if int(r[0]) < cutoff][:limit]

        fake_market = _FakeMarketService(
            candles_by_call=empty_recent,
            history_by_call=paged_history,
        )
        saved = []

        async def fake_get_ts(session, exchange, symbol, interval, start_time, end_time):
            return []

        async def fake_batch_create(session, klines):
            saved.extend(klines)
            return len(klines)

        monkeypatch.setattr(kf_module, "get_kline_timestamps", fake_get_ts)
        monkeypatch.setattr(kf_module, "batch_create_klines", fake_batch_create)

        fetcher = KlineFetcher("okx")
        fetcher._market_service = fake_market
        session = _FakeSession()

        count = await fetcher.fetch_and_store_klines(
            session=session,
            symbol="ETHUSDT",
            interval="1h",
            start_time=start,
            end_time=end,
            strict_continuous=True,
        )

        assert count == 130
        assert len(fake_market.candles_calls) == 1
        assert len(fake_market.history_calls) == 2
        assert len(saved) == 130
        assert saved[0]["timestamp"] == start
        assert saved[-1]["timestamp"] == end

    asyncio.run(_run())


def test_backfilled_klines_pass_validate_real_kline_coverage(monkeypatch):
    async def _run():
        lookback = _lookback_bars("1h")
        bt_start = datetime(2026, 12, 1, 0, 0, 0)
        fetch_start = bt_start - timedelta(hours=lookback)
        bt_end = datetime(2026, 12, 10, 0, 0, 0)
        total_hours = int((bt_end - fetch_start).total_seconds() // 3600) + 1

        missing_ts = {bt_start + timedelta(hours=h) for h in range(40, 52)}
        store = {
            fetch_start + timedelta(hours=i): _make_okx_candle(fetch_start + timedelta(hours=i))
            for i in range(total_hours)
            if (fetch_start + timedelta(hours=i)) not in missing_ts
        }
        exchange_bars = [
            _make_okx_candle(fetch_start + timedelta(hours=i))
            for i in range(total_hours)
        ]
        fake_market = _FakeMarketService(all_bars=exchange_bars)

        async def fake_get_ts(session, exchange, symbol, interval, start_time, end_time):
            return sorted(ts for ts in store.keys() if start_time <= ts <= end_time)

        async def fake_batch_create(session, klines):
            for row in klines:
                store[row["timestamp"]] = _make_okx_candle(row["timestamp"])
            return len(klines)

        monkeypatch.setattr(kf_module, "get_kline_timestamps", fake_get_ts)
        monkeypatch.setattr(kf_module, "batch_create_klines", fake_batch_create)

        fetcher = KlineFetcher("okx")
        fetcher._market_service = fake_market
        session = _FakeSession()

        saved_count = await fetcher.fetch_and_store_klines(
            session=session,
            symbol="ETHUSDT",
            interval="1h",
            start_time=fetch_start,
            end_time=bt_end,
            strict_continuous=True,
        )
        assert saved_count == len(missing_ts)

        rows = [SimpleNamespace(timestamp=ts) for ts in sorted(store.keys())]
        _validate_real_kline_coverage(
            rows,
            symbol="ETHUSDT",
            interval="1h",
            start_time=bt_start,
            end_time=bt_end,
        )

    asyncio.run(_run())
