import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.v1.services.exchange_account_service import ExchangeAccountService
from app.v1.services.live_trading_executor import (
    LiveAccountSnapshot,
    LiveTradingExecutor,
)
from app.v1.services.okx_swap_adapter import (
    OkxSwapAdapter,
    deterministic_cl_ord_id,
    to_canonical_symbol,
    to_okx_swap_inst_id,
)
from lib.okx.okx_api import ApiService
from lib.okx.okx_base import OkxTransportError
from models.inner_models.base import Base
from models.inner_models.exchange_account_model import ExchangeCode
from models.inner_models.trader_state_model import (
    TraderExecutionEventModel,
    TraderLiveRuntimeModel,
)
from models.inner_models.trading_agent_model import (
    AgentOperationModel,
    AgentProfitRecordModel,
    StrategyType,
    TradingAgentModel,
    TradingAgentStatus,
)


class FakeOkxApi:
    """可控的 OKX v5 SWAP Fake API，验证真实调用参数与边界行为。"""

    def __init__(self, *, pos_mode: str = "long_short_mode"):
        self.pos_mode = pos_mode
        self.balance_response = [
            {
                "totalEq": "1000.0",
                "details": [
                    {"ccy": "USDT", "availBal": "800.5", "eqUsd": "1000.0"},
                ],
            }
        ]
        self.positions_response = []
        self.pending_orders_response = []
        self.algo_pending_response = []
        self.tickers = {
            "BTC-USDT-SWAP": {"last": "100000"},
            "ETH-USDT-SWAP": {"last": "3000"},
            "SOL-USDT-SWAP": {"last": "150"},
            "DOGE-USDT-SWAP": {"last": "0.2"},
        }
        self.instruments = [
            {"instId": "BTC-USDT-SWAP", "ctVal": "0.01", "ctMult": "1", "lotSz": "1", "minSz": "1", "tickSz": "0.1"},
            {"instId": "ETH-USDT-SWAP", "ctVal": "0.1", "ctMult": "1", "lotSz": "1", "minSz": "1", "tickSz": "0.01"},
            {"instId": "SOL-USDT-SWAP", "ctVal": "1", "ctMult": "1", "lotSz": "1", "minSz": "1", "tickSz": "0.01"},
            {"instId": "DOGE-USDT-SWAP", "ctVal": "1000", "ctMult": "1", "lotSz": "1", "minSz": "1", "tickSz": "0.0001"},
        ]
        self.candlesticks = []
        self.placed_orders = []
        self.placed_algo_orders = []
        self.cancelled_orders = []
        self.cancelled_algo_batches = []
        self.leverage_calls = []
        self.order_lookup = {}
        self.fail_place_order_transport = False
        self.fail_place_algo = False
        self.fail_balance = False

    async def get_instruments(self, inst_type="SWAP", uly=None, inst_family=None):
        return list(self.instruments)

    async def get_account_config(self):
        return {"posMode": self.pos_mode}

    async def get_account_balance(self, ccy=None):
        if self.fail_balance:
            raise RuntimeError("OKX 余额接口暂时不可用")
        return list(self.balance_response)

    async def get_account_positions(self, inst_type=None, inst_id=None, pos_id=None):
        return list(self.positions_response)

    async def get_orders_pending(self, inst_type=None, uly=None, inst_id=None, **kwargs):
        return list(self.pending_orders_response)

    async def get_algo_orders_pending(self, inst_type=None, inst_id=None, ord_type=None, **kwargs):
        return [a for a in self.algo_pending_response if not ord_type or a.get("ordType") == ord_type]

    async def get_ticker(self, symbol):
        return self.tickers[symbol]

    async def get_candlesticks(self, inst_id, bar="15m", before=None, after=None, limit=100):
        return list(self.candlesticks)

    async def set_leverage(self, inst_id, lever, mgn_mode, pos_side=None, ccy=None):
        self.leverage_calls.append((inst_id, lever, mgn_mode, pos_side))
        return {"instId": inst_id, "lever": lever, "mgnMode": mgn_mode}

    async def place_order(self, **kwargs):
        self.placed_orders.append(kwargs)
        if self.fail_place_order_transport:
            raise OkxTransportError("read timeout after submit")
        ord_id = f"ord-{len(self.placed_orders)}"
        return {"ordId": ord_id, "clOrdId": kwargs.get("cl_ord_id"), "sCode": "0", "sMsg": ""}

    async def get_order(self, inst_id, ord_id=None, cl_ord_id=None):
        key = cl_ord_id or ord_id
        if key in self.order_lookup:
            return self.order_lookup[key]
        return {"ordId": ord_id or "ord-1", "clOrdId": cl_ord_id, "state": "filled", "avgPx": "100000"}

    async def place_algo_order(self, **kwargs):
        self.placed_algo_orders.append(kwargs)
        if self.fail_place_algo:
            raise RuntimeError("OKX algo rejected")
        return {"algoId": f"algo-{len(self.placed_algo_orders)}", "sCode": "0", "sMsg": ""}

    async def cancel_order(self, inst_id, ord_id=None, cl_ord_id=None):
        self.cancelled_orders.append((inst_id, ord_id, cl_ord_id))
        return {"ordId": ord_id, "sCode": "0", "sMsg": ""}

    async def cancel_algo_orders(self, items):
        self.cancelled_algo_batches.append(items)
        return [{"algoId": i.get("algoId"), "sCode": "0"} for i in items]


async def _make_session_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    tables = [
        TradingAgentModel.__table__,
        AgentOperationModel.__table__,
        AgentProfitRecordModel.__table__,
        TraderExecutionEventModel.__table__,
        TraderLiveRuntimeModel.__table__,
    ]
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync_conn: Base.metadata.create_all(sync_conn, tables=tables))
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def test_okx_swap_adapter_decrypts_exchange_credentials():
    svc = ExchangeAccountService()
    account = SimpleNamespace(
        exchange=ExchangeCode.OKX,
        read_only=False,
        api_key=svc.encrypt("plain-key-123"),
        api_secret=svc.encrypt("plain-secret-456"),
        passphrase=svc.encrypt("plain-pass-789"),
    )
    adapter = OkxSwapAdapter.from_exchange_account(account, is_sandbox=True)
    assert adapter.api.api_key == "plain-key-123"
    assert adapter.api.secret_key == "plain-secret-456"
    assert adapter.api.passphrase == "plain-pass-789"
    assert adapter.api.is_sandbox is True


def test_swap_contract_conversion_for_btc_eth_sol_doge_and_tick_rounding():
    api = FakeOkxApi()
    adapter = OkxSwapAdapter(api_key="k", secret_key="s", passphrase="p", api=api)

    async def _run():
        btc = await adapter.get_instrument_spec("BTCUSDT")
        eth = await adapter.get_instrument_spec("ETHUSDT")
        sol = await adapter.get_instrument_spec("SOLUSDT")
        doge = await adapter.get_instrument_spec("DOGEUSDT")

        # 0.035 BTC / 0.01 ctVal -> floor to 3 contracts -> 0.03 BTC
        assert btc.base_qty_to_contracts(Decimal("0.035")) == Decimal("3")
        assert btc.contracts_to_base_qty(Decimal("3")) == Decimal("0.03")

        # 0.25 ETH / 0.1 ctVal -> floor to 2 contracts -> 0.2 ETH
        assert eth.base_qty_to_contracts(Decimal("0.25")) == Decimal("2")
        assert eth.contracts_to_base_qty(Decimal("2")) == Decimal("0.2")

        # 3.9 SOL / 1 ctVal -> floor to 3 contracts -> 3 SOL
        assert sol.base_qty_to_contracts(Decimal("3.9")) == Decimal("3")

        # 2500 DOGE / 1000 ctVal -> floor to 2 contracts -> 2000 DOGE
        assert doge.base_qty_to_contracts(Decimal("2500")) == Decimal("2")
        assert doge.contracts_to_base_qty(Decimal("2")) == Decimal("2000")

        # tickSz 规整
        assert btc.quantize_price(Decimal("99999.94")) == Decimal("99999.9")
        assert doge.quantize_price(Decimal("0.20014")) == Decimal("0.2001")

    asyncio.run(_run())


def test_okx_balance_parsing_details_and_fail_closed_on_api_error():
    api = FakeOkxApi()
    adapter = OkxSwapAdapter(api_key="k", secret_key="s", passphrase="p", api=api)

    async def _run():
        equity, avail, details = await adapter.get_account_balance_summary()
        assert equity == Decimal("1000.0")
        assert avail == Decimal("800.5")
        assert len(details) == 1

        api.fail_balance = True
        with pytest.raises(RuntimeError, match="余额接口"):
            await adapter.get_account_balance_summary()

    asyncio.run(_run())


def test_okx_balance_parsing_ignores_non_usdt_spot_assets_for_swap_equity():
    """OKX 模拟盘/现货混仓账号含 BTC/OKB/ETH 时，USDT 永续合约权益必须只计 USDT 明细。"""
    from trader.playbook.schemas import compute_capital_snapshot

    api = FakeOkxApi()
    api.balance_response = [
        {
            "totalEq": "72441.89",
            "details": [
                {"ccy": "BTC", "availBal": "1", "eq": "1", "eqUsd": "57374.4"},
                {"ccy": "OKB", "availBal": "100", "eq": "100", "eqUsd": "8468"},
                {"ccy": "USDT", "availBal": "5000", "cashBal": "5000", "eq": "5000", "eqUsd": "4992.9"},
                {"ccy": "ETH", "availBal": "1", "eq": "1", "eqUsd": "1606.59"},
            ],
        }
    ]
    adapter = OkxSwapAdapter(api_key="k", secret_key="s", passphrase="p", api=api)

    async def _run():
        equity, avail, details = await adapter.get_account_balance_summary()
        assert equity == Decimal("5000")
        assert avail == Decimal("5000")
        assert len(details) == 4

        account = SimpleNamespace(
            equity=equity,
            balance=avail,
            peak_equity=equity,
            get_all_positions=lambda: [],
        )
        cap = compute_capital_snapshot(
            account,
            strategy_config={
                "initialCapital": 5000,
                "targetProfit": {"type": "percentage", "value": 100},
            },
        )
        assert cap["current_equity_usdt"] == 5000.0
        assert cap["current_profit_usdt"] == 0.0
        assert cap["target_profit_usdt"] == 5000.0
        assert cap["goal_progress_pct"] == 0.0
        assert cap["capital_posture"] == "normal_accumulation"

    asyncio.run(_run())


def test_okx_limit_order_attaches_atomic_stop_loss_via_attach_algo_ords():
    """预挂限价单带 stop_loss_price 时，必须通过 OKX attachAlgoOrds 原子绑定止损。"""
    api = FakeOkxApi()
    adapter = OkxSwapAdapter(api_key="k", secret_key="s", passphrase="p", api=api)

    async def _run():
        res = await adapter.place_swap_order(
            action="open_short",
            symbol="ETHUSDT",
            base_quantity=Decimal("0.5"),
            order_type="limit",
            limit_price=Decimal("1595.0"),
            leverage=Decimal("2"),
            margin_mode="isolated",
            stop_loss_price=Decimal("1620.0"),
            take_profit_price=Decimal("1518.0"),
        )
        assert res.status == "submitted"
        assert len(api.placed_orders) == 1
        placed = api.placed_orders[0]
        assert placed["ord_type"] == "limit"
        assert placed["px"] == "1595"
        algos = placed.get("attach_algo_ords")
        assert isinstance(algos, list) and len(algos) == 1
        assert algos[0]["slTriggerPx"] == "1620"
        assert algos[0]["slTriggerPxType"] == "mark"
        assert algos[0]["slOrdPx"] == "-1"
        assert algos[0]["tpTriggerPx"] == "1518"

    asyncio.run(_run())


def test_net_mode_negative_short_position_and_hedge_mode_params():
    async def _run():
        # 1) net_mode 空头 (pos < 0) 识别 + 平空时传 reduceOnly=True, posSide="net"
        net_api = FakeOkxApi(pos_mode="net_mode")
        net_api.positions_response = [
            {
                "instId": "BTC-USDT-SWAP",
                "posSide": "net",
                "pos": "-5",
                "avgPx": "100000",
                "markPx": "99000",
                "upl": "50",
                "uplRatio": "0.1",
                "margin": "500",
                "lever": "10",
                "mgnMode": "isolated",
            }
        ]
        net_adapter = OkxSwapAdapter(api_key="k", secret_key="s", passphrase="p", api=net_api)
        positions = await net_adapter.get_swap_positions(["BTCUSDT"])
        assert len(positions) == 1
        assert positions[0].side == "short"
        assert positions[0].contracts == Decimal("5")
        assert positions[0].quantity == Decimal("0.05")  # 5 * 0.01 BTC

        await net_adapter.place_swap_order(
            action="close_short",
            symbol="BTCUSDT",
            base_quantity=Decimal("0.05"),
            order_type="market",
            margin_mode="isolated",
            exact_contracts=Decimal("5"),
        )
        last_call = net_api.placed_orders[-1]
        assert last_call["side"] == "buy"
        assert last_call["pos_side"] == "net"
        assert last_call["reduce_only"] is True
        assert last_call["td_mode"] == "isolated"

        # 2) long_short_mode 平空时传 posSide="short"，严禁传 reduceOnly
        hedge_api = FakeOkxApi(pos_mode="long_short_mode")
        hedge_adapter = OkxSwapAdapter(api_key="k", secret_key="s", passphrase="p", api=hedge_api)
        await hedge_adapter.place_swap_order(
            action="close_short",
            symbol="BTCUSDT",
            base_quantity=Decimal("0.05"),
            order_type="market",
            margin_mode="isolated",
            exact_contracts=Decimal("5"),
        )
        hedge_call = hedge_api.placed_orders[-1]
        assert hedge_call["side"] == "buy"
        assert hedge_call["pos_side"] == "short"
        assert hedge_call["reduce_only"] is None

    asyncio.run(_run())


def test_okx_post_does_not_blind_retry_and_reconciles_by_cl_ord_id(monkeypatch):
    # 验证 OkxBase POST 网络超时只发一次，且直接抛出 OkxTransportError
    post_attempts = 0

    class DummyClient:
        def __init__(self, **kwargs):
            assert kwargs.get("verify") is True

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, *args, **kwargs):
            nonlocal post_attempts
            post_attempts += 1
            raise httpx.ReadTimeout("simulated timeout")

    monkeypatch.setattr(httpx, "AsyncClient", DummyClient)
    svc = ApiService("k", "s", "p", IS_SANDBOX=True)

    async def _run_base():
        with pytest.raises(OkxTransportError):
            await svc.place_order(
                inst_id="BTC-USDT-SWAP",
                td_mode="isolated",
                side="buy",
                ord_type="market",
                sz="1",
            )
        assert post_attempts == 1

    asyncio.run(_run_base())

    # 验证 Adapter 遇到传输超时时按确定性 clOrdId 查单对账，且不二次下单
    api = FakeOkxApi()
    api.fail_place_order_transport = True
    cl_id = deterministic_cl_ord_id("intent-xyz-001")
    assert len(cl_id) <= 32 and cl_id.isalnum()
    api.order_lookup[cl_id] = {
        "ordId": "okx-reconciled-99",
        "clOrdId": cl_id,
        "state": "filled",
        "avgPx": "100100",
    }
    adapter = OkxSwapAdapter(api_key="k", secret_key="s", passphrase="p", api=api)

    async def _run_adapter():
        res = await adapter.place_swap_order(
            action="open_long",
            symbol="BTCUSDT",
            base_quantity=Decimal("0.01"),
            order_type="market",
            leverage=Decimal("2"),
            client_intent_id="intent-xyz-001",
        )
        assert len(api.placed_orders) == 1
        assert res.reconciled is True
        assert res.status == "filled"
        assert res.order_id == "okx-reconciled-99"

    asyncio.run(_run_adapter())


def test_cancel_algo_order_sends_json_array_payload(monkeypatch):
    captured = {}

    async def fake_request(self, method, path, params=None, data=None, **kwargs):
        captured["method"] = method
        captured["path"] = path
        captured["data"] = data
        return {"code": "0", "data": [{"algoId": "a1", "sCode": "0"}]}

    monkeypatch.setattr(ApiService, "_request", fake_request)
    svc = ApiService("k", "s", "p", IS_SANDBOX=True)

    async def _run():
        await svc.cancel_algo_order(inst_id="BTC-USDT-SWAP", algo_id="a1")
        assert captured["method"] == "POST"
        assert captured["path"] == "/trade/cancel-algos"
        assert isinstance(captured["data"], list)
        assert captured["data"] == [{"instId": "BTC-USDT-SWAP", "algoId": "a1"}]

    asyncio.run(_run())


def test_closed_klines_filter_unclosed_candle():
    api = FakeOkxApi()
    t1 = int(datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc).timestamp() * 1000)
    t2 = int(datetime(2026, 1, 1, 10, 15, tzinfo=timezone.utc).timestamp() * 1000)
    t3 = int(datetime(2026, 1, 1, 10, 30, tzinfo=timezone.utc).timestamp() * 1000)
    # OKX 降序返回，最新一条 confirm="0" 必须被过滤
    api.candlesticks = [
        [str(t3), "102", "105", "101", "104", "50", "50", "5000", "0"],
        [str(t2), "100", "103", "99", "102", "40", "40", "4000", "1"],
        [str(t1), "98", "101", "97", "100", "30", "30", "3000", "1"],
    ]
    adapter = OkxSwapAdapter(api_key="k", secret_key="s", passphrase="p", api=api)

    async def _run():
        bars = await adapter.get_closed_klines("BTCUSDT", timeframe="15m", limit=10)
        assert len(bars) == 2
        assert bars[0].close == Decimal("100")
        assert bars[1].close == Decimal("102")
        assert bars[0].timestamp < bars[1].timestamp

    asyncio.run(_run())


def test_live_executor_attaches_oco_sl_enforces_drawdown_and_allows_oversized_close():
    async def _run():
        engine, session_factory = await _make_session_factory()
        try:
            api = FakeOkxApi()
            adapter = OkxSwapAdapter(api_key="k", secret_key="s", passphrase="p", api=api)

            async with session_factory() as session:
                agent = TradingAgentModel(
                    id="agent-live-1",
                    user_id="user-1",
                    name="SwapTest",
                    strategy_type=StrategyType.MOMENTUM,
                    status=TradingAgentStatus.RUNNING,
                    strategy_config={
                        "symbols": ["BTCUSDT"],
                        "decisionMode": "trader",
                        "marginMode": "isolated",
                        "initialCapital": 1000,
                        "minOrderAmount": 100,
                        "maxOrderAmount": 500,
                        "maxLeverage": 5,
                        "hardRiskPolicy": {
                            "allowedSymbols": ["BTCUSDT"],
                            "minOrderNotionalUSDT": 100,
                            "maxOrderNotionalUSDT": 2500,
                            "maxRiskPerTradePct": 5,
                            "maxPortfolioRiskPct": 10,
                            "maxDrawdownPct": 8,
                            "maxGrossExposurePct": 500,
                            "maxSymbolExposurePct": 500,
                            "maxMarginUsagePct": 100,
                        },
                    },
                )
                session.add(agent)
                await session.commit()

                exchange_acc = SimpleNamespace(exchange=ExchangeCode.OKX, read_only=False)
                executor = LiveTradingExecutor(agent, exchange_acc, is_sandbox=True, adapter=adapter)

                # 1) 首次快照：权益 1000，记录 peak_equity=1000
                snap = await executor.get_account_snapshot(["BTCUSDT"], session=session, fetch_klines=False)
                assert snap.peak_equity == Decimal("1000.0")

                # 2) 市价开多 0.01 BTC ($1000) -> 应自动挂 OCO 保护性止损/止盈单
                api.positions_response = [{
                    "instId": "BTC-USDT-SWAP", "posSide": "long", "pos": "1",
                    "avgPx": "100000", "markPx": "100000", "upl": "0", "uplRatio": "0",
                    "margin": "500", "lever": "2", "mgnMode": "isolated",
                }]
                ok, err, res = await executor.execute_decision(
                    session,
                    {
                        "decision_mode": "trader",
                        "client_intent_id": "open-long-1",
                        "action": "open_long",
                        "symbol": "BTCUSDT",
                        "quantity": 0.01,
                        "order_type": "market",
                        "requested_leverage": 2,
                        "stop_loss_price": 96000,
                        "take_profit_price": 108000,
                        "reason": "趋势突破开多",
                    },
                    snap,
                )
                assert ok is True, err
                assert len(api.placed_algo_orders) == 1
                algo_req = api.placed_algo_orders[0]
                assert algo_req["ord_type"] == "oco"
                assert algo_req["sl_trigger_px"] == "96000"
                assert algo_req["tp_trigger_px"] == "108000"
                assert algo_req["sl_ord_px"] == "-1"
                assert algo_req["sl_trigger_px_type"] == "mark"

                # 3) 即使持仓名义价值(5000) > maxOrderNotionalUSDT(2500)，平仓也不应被 strict_quantity 拦截！
                api.positions_response = [{
                    "instId": "BTC-USDT-SWAP", "posSide": "long", "pos": "5",
                    "avgPx": "100000", "markPx": "100000", "upl": "0", "uplRatio": "0",
                    "margin": "2500", "lever": "2", "mgnMode": "isolated",
                }]
                snap2 = await executor.get_account_snapshot(["BTCUSDT"], session=session, fetch_klines=False)
                ok_close, err_close, _ = await executor.execute_decision(
                    session,
                    {
                        "decision_mode": "trader",
                        "client_intent_id": "close-long-oversized",
                        "action": "close_long",
                        "symbol": "BTCUSDT",
                        "quantity": 0.05,
                        "order_type": "market",
                        "reason": "止盈全平",
                    },
                    snap2,
                )
                assert ok_close is True, err_close
                assert api.placed_orders[-1]["sz"] == "5"

                # 4) 权益跌至 900（相对峰值 1000 回撤 10% >= 8%）：max_drawdown_pct 必须阻断新开仓
                api.positions_response = []
                api.balance_response = [
                    {"totalEq": "900.0", "details": [{"ccy": "USDT", "availBal": "900.0", "eqUsd": "900.0"}]}
                ]
                snap3 = await executor.get_account_snapshot(["BTCUSDT"], session=session, fetch_klines=False)
                assert snap3.peak_equity == Decimal("1000.0")
                ok_dd, err_dd, _ = await executor.execute_decision(
                    session,
                    {
                        "decision_mode": "trader",
                        "client_intent_id": "open-during-dd",
                        "action": "open_long",
                        "symbol": "BTCUSDT",
                        "quantity": 0.01,
                        "order_type": "market",
                        "requested_leverage": 2,
                        "stop_loss_price": 96000,
                        "reason": "回撤期间尝试开仓",
                    },
                    snap3,
                )
                assert ok_dd is False
                assert "回撤" in (err_dd or "")
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_sl_placement_failure_triggers_emergency_close_and_pauses_agent():
    async def _run():
        engine, session_factory = await _make_session_factory()
        try:
            api = FakeOkxApi()
            api.fail_place_algo = True
            api.positions_response = [{
                "instId": "BTC-USDT-SWAP", "posSide": "long", "pos": "1",
                "avgPx": "100000", "markPx": "100000", "upl": "0", "uplRatio": "0",
                "margin": "500", "lever": "2", "mgnMode": "isolated",
            }]
            adapter = OkxSwapAdapter(api_key="k", secret_key="s", passphrase="p", api=api)

            async with session_factory() as session:
                agent = TradingAgentModel(
                    id="agent-sl-fail",
                    user_id="user-1",
                    name="SLFail",
                    strategy_type=StrategyType.MOMENTUM,
                    status=TradingAgentStatus.RUNNING,
                    strategy_config={
                        "symbols": ["BTCUSDT"],
                        "decisionMode": "trader",
                        "hardRiskPolicy": {
                            "allowedSymbols": ["BTCUSDT"],
                            "minOrderNotionalUSDT": 100,
                            "maxOrderNotionalUSDT": 5000,
                            "maxRiskPerTradePct": 10,
                            "maxPortfolioRiskPct": 20,
                            "maxGrossExposurePct": 500,
                            "maxSymbolExposurePct": 500,
                            "maxMarginUsagePct": 100,
                        },
                    },
                )
                session.add(agent)
                await session.commit()

                executor = LiveTradingExecutor(
                    agent,
                    SimpleNamespace(exchange=ExchangeCode.OKX, read_only=False),
                    is_sandbox=True,
                    adapter=adapter,
                )
                snap = LiveAccountSnapshot(
                    timestamp=datetime.now(timezone.utc),
                    prices={"BTCUSDT": Decimal("100000")},
                    equity=Decimal("1000"),
                    available_balance=Decimal("1000"),
                    peak_equity=Decimal("1000"),
                    positions=[],
                )
                ok, err, res = await executor.execute_decision(
                    session,
                    {
                        "decision_mode": "trader",
                        "client_intent_id": "open-sl-fail",
                        "action": "open_long",
                        "symbol": "BTCUSDT",
                        "quantity": 0.01,
                        "order_type": "market",
                        "requested_leverage": 2,
                        "stop_loss_price": 95000,
                        "reason": "测试止损失败应急平仓",
                    },
                    snap,
                )
                assert ok is False
                assert "应急平仓" in (err or "")
                assert res and res.get("emergencyClose") is True
                # 下单记录：第 1 笔开多，第 2 笔应急市价平多
                assert len(api.placed_orders) == 2
                assert api.placed_orders[0]["side"] == "buy"
                assert api.placed_orders[1]["side"] == "sell"
                await session.refresh(agent)
                assert agent.status == TradingAgentStatus.STOPPED
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_orders_tp_sl_extraction_and_status_bucketing():
    """验证委托记录从 OKX attachAlgoOrds / 顶层字段提取止盈止损，以及状态筛选归类。"""
    from app.v1.api.trading_agent_api import _extract_okx_order_tp_sl, _order_status_bucket

    tp1, sl1 = _extract_okx_order_tp_sl({
        "ordId": "1001",
        "attachAlgoOrds": [{"slTriggerPx": "1621.00", "tpTriggerPx": "1538.50"}],
    })
    assert tp1 == "1538.5"
    assert sl1 == "1621"

    tp2, sl2 = _extract_okx_order_tp_sl({
        "ordId": "1002",
        "slTriggerPx": "1585",
        "tpTriggerPx": "0",
    })
    assert tp2 is None
    assert sl2 == "1585"

    assert _order_status_bucket("live") == "open"
    assert _order_status_bucket("open") == "open"
    assert _order_status_bucket("partially_filled") == "open"
    assert _order_status_bucket("filled") == "filled"
    assert _order_status_bucket("canceled") == "cancelled"
    assert _order_status_bucket("cancelled") == "cancelled"


def test_okx_position_history_normalization_converts_contracts_and_fields():
    """验证 OKX 历史仓位标准化：张数按 ctVal 换算为币数量、净盈亏/手续费、平仓类型与时间戳。"""
    from app.v1.api.trading_agent_api import _normalize_okx_position_history_row

    raw_short = {
        "instId": "ETH-USDT-SWAP",
        "posId": "pos-123",
        "direction": "short",
        "posSide": "net",
        "openMaxPos": "10.12",
        "closeTotalPos": "10.12",
        "openAvgPx": "1569.29",
        "closeAvgPx": "1503.31",
        "pnl": "66.77",
        "realizedPnl": "65.12",
        "pnlRatio": "0.0842",
        "fee": "-1.65",
        "fundingFee": "0.0",
        "lever": "2",
        "mgnMode": "isolated",
        "type": "2",
        "cTime": "1733323200000",
        "uTime": "1733344800000",
    }
    item = _normalize_okx_position_history_row(raw_short, ct_val=Decimal("0.1"))
    assert item["symbol"] == "ETHUSDT"
    assert item["side"] == "short"
    assert item["quantity"] == "1.012"
    assert item["contracts"] == "10.12"
    assert item["openAvgPrice"] == "1569.29"
    assert item["closeAvgPrice"] == "1503.31"
    assert item["realizedPnl"] == "65.12"
    assert item["pnl"] == "66.77"
    assert item["pnlRatio"] == "0.0842"
    assert item["fee"] == "-1.65"
    assert item["fundingFee"] is None
    assert item["leverage"] == "2"
    assert item["marginMode"] == "isolated"
    assert item["closeType"] == "closed"
    assert item["openTime"] is not None
    assert item["closeTime"] is not None

    # 测试强平与部分平仓类型映射及无 realizedPnl 时回退 pnl
    raw_liq = {
        "instId": "BTC-USDT-SWAP",
        "direction": "long",
        "closeTotalPos": "2",
        "openAvgPx": "95000",
        "closeAvgPx": "90000",
        "pnl": "-100.5",
        "type": "3",
    }
    item_liq = _normalize_okx_position_history_row(raw_liq, ct_val=Decimal("0.01"))
    assert item_liq["symbol"] == "BTCUSDT"
    assert item_liq["quantity"] == "0.02"
    assert item_liq["realizedPnl"] == "-100.5"
    assert item_liq["closeType"] == "liquidated"


def test_agent_positions_history_filters_by_agent_start_timeline(monkeypatch):
    """验证历史仓位默认只展示开启 Agent 之后的时间线仓位，并支持关闭过滤查看整户历史。"""
    from types import SimpleNamespace
    from datetime import timedelta
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.v1.api.trading_agent_api import (
        _resolve_agent_started_at_utc,
        get_agent_positions_history,
    )
    from models.inner_models.trading_agent_model import (
        AgentOperationModel,
        AgentProfitRecordModel,
        OperationResult,
        OperationType,
        StrategyType,
        TradingAgentModel,
        TradingAgentStatus,
    )
    from models.inner_models.trader_state_model import TraderLiveRuntimeModel
    import app.v1.services.live_trading_executor as lte_mod

    async def _run():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(
                lambda sync_conn: TradingAgentModel.__table__.create(sync_conn, checkfirst=True)
            )
            await conn.run_sync(
                lambda sync_conn: AgentOperationModel.__table__.create(sync_conn, checkfirst=True)
            )
            await conn.run_sync(
                lambda sync_conn: AgentProfitRecordModel.__table__.create(sync_conn, checkfirst=True)
            )
            await conn.run_sync(
                lambda sync_conn: TraderLiveRuntimeModel.__table__.create(sync_conn, checkfirst=True)
            )

        session_factory = async_sessionmaker(engine, expire_on_commit=False)

        # 基准时间：开启 Agent 的 UTC 时间
        start_utc = datetime(2026, 12, 20, 10, 0, 0, tzinfo=timezone.utc)
        start_local_naive = start_utc.astimezone().replace(tzinfo=None)
        before_ms = str(int((start_utc - timedelta(days=5)).timestamp() * 1000))
        after_open_ms = str(int((start_utc + timedelta(hours=1)).timestamp() * 1000))
        after_close_ms = str(int((start_utc + timedelta(hours=3)).timestamp() * 1000))

        raw_rows = [
            {
                "instId": "ETH-USDT-SWAP",
                "posId": "pos-after",
                "direction": "long",
                "closeTotalPos": "10",
                "openAvgPx": "3000",
                "closeAvgPx": "3100",
                "realizedPnl": "100.0",
                "pnlRatio": "0.10",
                "lever": "10",
                "mgnMode": "isolated",
                "type": "2",
                "cTime": after_open_ms,
                "uTime": after_close_ms,
            },
            {
                "instId": "ETH-USDT-SWAP",
                "posId": "pos-before",
                "direction": "long",
                "closeTotalPos": "20",
                "openAvgPx": "2437.6",
                "closeAvgPx": "2140.74",
                "realizedPnl": "-6075.89",
                "pnlRatio": "-2.4926",
                "lever": "20",
                "mgnMode": "isolated",
                "type": "2",
                "cTime": before_ms,
                "uTime": before_ms,
            },
        ]

        okx_calls = []

        class _FakeAdapter:
            async def get_positions_history(self, symbol=None, limit=50):
                okx_calls.append((symbol, limit))
                return list(raw_rows)

            async def get_instrument_spec(self, sym):
                return SimpleNamespace(ct_val=Decimal("0.1"))

        async def _fake_create_live_executor(session, agent, allow_read_only=False):
            return SimpleNamespace(adapter=_FakeAdapter())

        monkeypatch.setattr(lte_mod, "create_live_executor", _fake_create_live_executor)

        user = SimpleNamespace(id="user-1")

        async with session_factory() as session:
            # 1) 从未开启过的 Agent：默认返回空且不误拉取旧账户历史
            never_started = TradingAgentModel(
                id="agent-never",
                user_id="user-1",
                name="Never Started",
                strategy_type=StrategyType.MOMENTUM,
                exchange_account_id="acc-1",
                status=TradingAgentStatus.STOPPED,
                strategy_config={"symbols": ["ETHUSDT"]},
            )
            # 2) 已开启过（且后续重启过）的 Agent：以首次开启时间为时间线起点
            started_agent = TradingAgentModel(
                id="agent-started",
                user_id="user-1",
                name="Started Agent",
                strategy_type=StrategyType.MOMENTUM,
                exchange_account_id="acc-1",
                status=TradingAgentStatus.RUNNING,
                strategy_config={"symbols": ["ETHUSDT"]},
                last_run_at=(start_utc + timedelta(days=2)).replace(tzinfo=None),
            )
            session.add_all([never_started, started_agent])
            session.add_all([
                AgentOperationModel(
                    id="op-start-1",
                    agent_id="agent-started",
                    type=OperationType.OTHER,
                    reason="Agent 启动",
                    result=OperationResult.SUCCESS,
                    created_at=start_local_naive,
                ),
                AgentOperationModel(
                    id="op-start-2",
                    agent_id="agent-started",
                    type=OperationType.OTHER,
                    reason="Agent 启动",
                    result=OperationResult.SUCCESS,
                    created_at=(start_utc + timedelta(days=1)).astimezone().replace(tzinfo=None),
                ),
                TraderLiveRuntimeModel(
                    agent_id="agent-started",
                    positions_meta_json={},
                    orders_meta_json={},
                    unknown_intents_json={},
                    created_at=(start_utc + timedelta(seconds=5)).replace(tzinfo=None),
                    updated_at=(start_utc + timedelta(seconds=5)).replace(tzinfo=None),
                ),
            ])
            await session.commit()

            class _FakeService:
                async def get_by_id(self, session, agent_id, user_id):
                    return never_started if agent_id == "agent-never" else started_agent

            fake_service = _FakeService()

            import json

            def _body(resp):
                return json.loads(resp.body.decode("utf-8"))

            # 验证未开启 Agent 解析为 None，且默认模式返回空列表
            assert await _resolve_agent_started_at_utc(session, never_started) is None
            res_never = _body(
                await get_agent_positions_history(
                    agent_id="agent-never",
                    limit=50,
                    symbol=None,
                    onlyAgentSymbols=True,
                    onlyAfterAgentStart=True,
                    session=session,
                    current_user=user,
                    service=fake_service,
                )
            )
            assert res_never["data"]["list"] == []
            assert res_never["data"]["total"] == 0
            assert res_never["data"]["agentStartedAt"] is None
            assert len(okx_calls) == 0

            # 验证已开启 Agent 解析为首次启动 UTC 时间（不是重启时间也不是 last_run_at）
            resolved_start = await _resolve_agent_started_at_utc(session, started_agent)
            assert resolved_start == start_utc

            # 默认 onlyAfterAgentStart=True：仅保留开启后的 pos-after
            res_after = _body(
                await get_agent_positions_history(
                    agent_id="agent-started",
                    limit=50,
                    symbol=None,
                    onlyAgentSymbols=True,
                    onlyAfterAgentStart=True,
                    session=session,
                    current_user=user,
                    service=fake_service,
                )
            )
            data_after = res_after["data"]
            assert data_after["total"] == 1
            assert [row["posId"] for row in data_after["list"]] == ["pos-after"]
            assert data_after["summary"]["winCount"] == 1
            assert data_after["summary"]["lossCount"] == 0
            assert data_after["summary"]["winRate"] == 100.0
            assert data_after["summary"]["totalRealizedPnl"] == "100.00"
            assert data_after["agentStartedAt"] == start_utc.isoformat()

            # 关闭过滤 onlyAfterAgentStart=False：返回全部 2 条历史仓位
            res_all = _body(
                await get_agent_positions_history(
                    agent_id="agent-started",
                    limit=50,
                    symbol=None,
                    onlyAgentSymbols=True,
                    onlyAfterAgentStart=False,
                    session=session,
                    current_user=user,
                    service=fake_service,
                )
            )
            data_all = res_all["data"]
            assert data_all["total"] == 2
            assert {row["posId"] for row in data_all["list"]} == {"pos-after", "pos-before"}

        await engine.dispose()

    asyncio.run(_run())


def test_trading_agent_pin_schema_and_mutually_exclusive_default():
    """验证置顶字段幂等迁移、单用户互斥置顶（默认进入）与跨用户隔离。"""
    import json
    from types import SimpleNamespace
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.v1.api.trading_agent_api import pin_trading_agent
    from app.v1.services.trading_agent_service import TradingAgentService
    from core.infrastructure.database.schema_compatibility import ensure_trading_agent_pin_schema
    from models.inner_models.trading_agent_model import (
        StrategyType,
        TradingAgentModel,
        TradingAgentStatus,
    )

    async def _run():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        # 先建一个缺少 is_pinned 列的旧版 trading_agents 表，验证启动期兼容补列
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    """
                    CREATE TABLE trading_agents (
                        id VARCHAR(36) PRIMARY KEY,
                        user_id VARCHAR(36) NOT NULL,
                        name VARCHAR(100) NOT NULL,
                        strategy_type VARCHAR(32) NOT NULL,
                        exchange_account_id VARCHAR(36),
                        llm_model_id INTEGER,
                        status VARCHAR(32) NOT NULL,
                        strategy_config JSON,
                        remark VARCHAR(255),
                        last_run_at DATETIME,
                        created_at DATETIME,
                        updated_at DATETIME
                    )
                    """
                )
            )

        assert await ensure_trading_agent_pin_schema(engine) is True
        # 幂等重复调用
        assert await ensure_trading_agent_pin_schema(engine) is True

        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        service = TradingAgentService()
        user1 = SimpleNamespace(id="u1")

        async with session_factory() as session:
            a1 = TradingAgentModel(
                id="a1",
                user_id="u1",
                name="V6测试",
                strategy_type=StrategyType.MOMENTUM,
                status=TradingAgentStatus.STOPPED,
            )
            a2 = TradingAgentModel(
                id="a2",
                user_id="u1",
                name="V7测试",
                strategy_type=StrategyType.MOMENTUM,
                status=TradingAgentStatus.STOPPED,
            )
            other_user_agent = TradingAgentModel(
                id="b1",
                user_id="u2",
                name="OtherUser",
                strategy_type=StrategyType.MOMENTUM,
                status=TradingAgentStatus.STOPPED,
                is_pinned=True,
            )
            session.add_all([a1, a2, other_user_agent])
            await session.commit()

            # 1) 置顶 a2
            resp1 = await pin_trading_agent(
                agent_id="a2",
                body={"pinned": True},
                session=session,
                current_user=user1,
                service=service,
            )
            body1 = json.loads(resp1.body.decode("utf-8"))
            assert body1["data"] == {"id": "a2", "isPinned": True}

            agents_u1, _ = await service.get_list(session=session, user_id="u1")
            assert agents_u1[0].id == "a2"
            assert service.model_to_response(agents_u1[0])["isPinned"] is True
            assert service.model_to_response(agents_u1[1])["isPinned"] is False

            # 2) 切换置顶到 a1：a2 自动取消置顶，不影响 u2 的 b1
            resp2 = await pin_trading_agent(
                agent_id="a1",
                body={"pinned": True},
                session=session,
                current_user=user1,
                service=service,
            )
            body2 = json.loads(resp2.body.decode("utf-8"))
            assert body2["data"] == {"id": "a1", "isPinned": True}

            agents_u1, _ = await service.get_list(session=session, user_id="u1")
            assert agents_u1[0].id == "a1"
            assert agents_u1[0].is_pinned is True
            assert agents_u1[1].is_pinned is False

            agents_u2, _ = await service.get_list(session=session, user_id="u2")
            assert agents_u2[0].id == "b1"
            assert agents_u2[0].is_pinned is True

            # 3) 取消 a1 置顶
            resp3 = await pin_trading_agent(
                agent_id="a1",
                body={"pinned": False},
                session=session,
                current_user=user1,
                service=service,
            )
            body3 = json.loads(resp3.body.decode("utf-8"))
            assert body3["data"] == {"id": "a1", "isPinned": False}

            agents_u1, _ = await service.get_list(session=session, user_id="u1")
            assert all(not ag.is_pinned for ag in agents_u1)

        await engine.dispose()

    asyncio.run(_run())
