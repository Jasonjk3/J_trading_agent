# -*- coding: utf-8 -*-
"""
OKX 美股 / 股票类 USDT 永续合约（instCategory = 3）注册表。

背景：
- OKX 上的美股永续合约 instId 形如 ``AAPL-USDT-SWAP``，USDT 保证金、线性合约、ctVal=1（1 张 = 1 股）。
- 这些标的在 OKX **没有对应的现货交易对**（``AAPL-USDT`` 不存在），因此行情 / K 线 / 回测
  缓存等原本走现货 instId 的链路必须改走 ``-USDT-SWAP``。

本模块只做纯函数判断（无 IO），供 ``symbol_utils.normalize_okx_symbol``、深度研判、
行情搜索等处复用；可通过 :func:`register_stock_perp_bases` 用交易所实时列表增量刷新。
"""
from __future__ import annotations

from typing import Dict, FrozenSet, Iterable, List, Optional, Set

# OKX instCategory：1=加密货币 3=股票 4=大宗商品
OKX_STOCK_INST_CATEGORY = "3"
OKX_COMMODITY_INST_CATEGORY = "4"

# 前端 / 策略常用的大宗商品永续（无同名现货，仅 USDT 永续；注意 XAUT/PAXG 是现货代币，不列入此类）。
POPULAR_COMMODITY_PERPS: List[Dict[str, str]] = [
    {"base": "XAU", "name": "黄金", "category": "commodity"},
    {"base": "XAG", "name": "白银", "category": "commodity"},
    {"base": "CL", "name": "WTI原油", "category": "commodity"},
    {"base": "BZ", "name": "布伦特原油", "category": "commodity"},
    {"base": "NG", "name": "天然气", "category": "commodity"},
    {"base": "XPT", "name": "铂金", "category": "commodity"},
    {"base": "XPD", "name": "钯金", "category": "commodity"},
    {"base": "XCU", "name": "铜", "category": "commodity"},
]

_SNAPSHOT_COMMODITY_BASES: FrozenSet[str] = frozenset(
    {"XAU", "XAG", "CL", "BZ", "NG", "XPT", "XPD", "XCU"}
)
_commodity_bases: Set[str] = set(_SNAPSHOT_COMMODITY_BASES) | {
    item["base"] for item in POPULAR_COMMODITY_PERPS
}
_POPULAR_COMMODITY_BY_BASE: Dict[str, Dict[str, str]] = {
    item["base"]: item for item in POPULAR_COMMODITY_PERPS
}

# 前端 / 策略常用的热门美股永续（含 ETF 与指数），按类别分组。
POPULAR_US_STOCK_PERPS: List[Dict[str, str]] = [
    # 科技巨头
    {"base": "AAPL", "name": "苹果", "category": "stock"},
    {"base": "MSFT", "name": "微软", "category": "stock"},
    {"base": "NVDA", "name": "英伟达", "category": "stock"},
    {"base": "GOOGL", "name": "谷歌", "category": "stock"},
    {"base": "AMZN", "name": "亚马逊", "category": "stock"},
    {"base": "META", "name": "Meta", "category": "stock"},
    {"base": "TSLA", "name": "特斯拉", "category": "stock"},
    {"base": "AVGO", "name": "博通", "category": "stock"},
    {"base": "NFLX", "name": "奈飞", "category": "stock"},
    {"base": "ORCL", "name": "甲骨文", "category": "stock"},
    # 半导体
    {"base": "AMD", "name": "AMD", "category": "stock"},
    {"base": "TSM", "name": "台积电", "category": "stock"},
    {"base": "MU", "name": "美光科技", "category": "stock"},
    {"base": "INTC", "name": "英特尔", "category": "stock"},
    {"base": "ARM", "name": "ARM", "category": "stock"},
    {"base": "SMCI", "name": "超微电脑", "category": "stock"},
    # 加密概念股
    {"base": "COIN", "name": "Coinbase", "category": "stock"},
    {"base": "MSTR", "name": "Strategy", "category": "stock"},
    {"base": "HOOD", "name": "Robinhood", "category": "stock"},
    {"base": "CRCL", "name": "Circle", "category": "stock"},
    {"base": "MARA", "name": "MARA", "category": "stock"},
    # 其他热门
    {"base": "PLTR", "name": "Palantir", "category": "stock"},
    {"base": "JPM", "name": "摩根大通", "category": "stock"},
    {"base": "LLY", "name": "礼来", "category": "stock"},
    {"base": "PDD", "name": "拼多多", "category": "stock"},
    # ETF / 指数
    {"base": "SPY", "name": "标普500 ETF", "category": "etf"},
    {"base": "QQQ", "name": "纳指100 ETF", "category": "etf"},
    {"base": "IWM", "name": "罗素2000 ETF", "category": "etf"},
    {"base": "US500", "name": "标普500指数", "category": "index"},
    {"base": "US100", "name": "纳斯达克100指数", "category": "index"},
]

# OKX 全量股票类 USDT 永续 base（instCategory=3，2026-12 快照；均无同名现货，已核对无冲突）。
_SNAPSHOT_STOCK_BASES: FrozenSet[str] = frozenset("""
ANTHROPIC AAOI AAPL ABBV ACN ADBE ADI AEHR AGPU ALAB AMAT AMC AMD AMDL AMGN AMZN APLD APP ARM ASML
ASTS AVGO AXTI BAC BB BE BIDU BILI BMNR BOT BRKB BSP BWET BX CBRS CEG CGNX CIEN COHR COIN COST CRCL
CRDO CRM CRML CRWV CRWD CSCO CSOPSKHYNIX2L CSOPSAMSUNG2L CVNA CXMT CYPH DDOG DELL DIS DJT DKNG DRAM
EIDO EWJ EWY EWZ EWZS FLEX FLNC FLY FWDI GE GEV GIGADEV GILD GLW GME GOOGL GPRO GS GTLB HANMI HIMS
HOOD HPE HUT HYUNDAI IBKR IBM ILMN INFQ INTC INTW IONQ IREN ISRG IWM JD JNJ JP225 JPM KIOXIA KLAC KO
KORU KR200 KSTR KUAISHOU KWEB LGELECTRONICS LI LITE LLY LRCX LUNR LYTE MARA MCD MEITUAN MELI META
MINIMAX MOONSHOT MP MPWR MRK MRNA MRVL MSFT MSTR MSTU MU MURATA MUU MVLL NAVER NBIS NET NFLX NKE NOK
NOW NVDA NVDL NVO OKLO OKTA ON ONDS OPENAI ORCL OSCR OURA OUST OXY PANW PDD PENG PEP PFE PLTR POET
POPMART PURR PYPL QCOM QNT QQQ RAM RDDT RDW RIOT RIVN RKLB ROK RUM SAMSUNG SECZ SHAZ SHEIN SHLD SHOP
SIMO SKDD SKHYNIX SKHY SKUU SMCI SMH SMR SNDK SNOW SNXX SOFTBANK SOFI SONY SOXL SOXS SOXX SPCX SPCH
SPY SQQQ SSPC STRC TEAM TEM TENCENT TER TLT TMF TQQQ TSEM TSLA TSLL TSM TTMI TTWO TWLO TWST TXN UMC
UNH UNITREE URNM US100 US500 USAR USO UVXY V VICR VRT VST WDC WEN WMT WUXIBIO XBI XIAOMI XLE XLF XLV
XOM ZHIPU ZHONGJI ZM EWT
""".split())

_stock_bases: Set[str] = set(_SNAPSHOT_STOCK_BASES) | {item["base"] for item in POPULAR_US_STOCK_PERPS}
_POPULAR_BY_BASE: Dict[str, Dict[str, str]] = {item["base"]: item for item in POPULAR_US_STOCK_PERPS}


def is_stock_perp_base(base: Optional[str]) -> bool:
    """判断 base（如 ``AAPL``）是否为 OKX 股票类 USDT 永续标的。"""
    return bool(base) and str(base).strip().upper() in _stock_bases


def stock_perp_inst_id(base: str) -> str:
    """``AAPL`` -> ``AAPL-USDT-SWAP``。"""
    return f"{str(base).strip().upper()}-USDT-SWAP"


def extract_stock_perp_base(symbol: Optional[str]) -> Optional[str]:
    """
    若 symbol 指向股票类 USDT 永续，返回其 base，否则返回 None。

    支持 ``AAPL`` / ``AAPLUSDT`` / ``AAPL-USDT`` / ``AAPL-USDT-SWAP`` / ``aapl/usdt``。
    非 USDT 计价（如 ``AAPL-USDC``）一律不识别，避免误路由。
    """
    if not symbol or not isinstance(symbol, str):
        return None
    raw = symbol.strip().upper().replace("/", "-").replace("_", "-")
    if not raw:
        return None
    if raw.endswith("-SWAP"):
        raw = raw[:-5]
    if "-" in raw:
        parts = [p for p in raw.split("-") if p]
        if len(parts) == 2 and parts[1] == "USDT" and is_stock_perp_base(parts[0]):
            return parts[0]
        return None
    if raw.endswith("USDT") and len(raw) > 4 and is_stock_perp_base(raw[:-4]):
        return raw[:-4]
    if is_stock_perp_base(raw):
        return raw
    return None


def is_stock_perp_symbol(symbol: Optional[str]) -> bool:
    return extract_stock_perp_base(symbol) is not None


def get_stock_perp_meta(base: str) -> Dict[str, str]:
    """返回展示用元数据（热门列表外的标的给出通用描述）。"""
    key = str(base).strip().upper()
    meta = _POPULAR_BY_BASE.get(key)
    if meta:
        return dict(meta)
    return {"base": key, "name": key, "category": "stock"}


def register_stock_perp_bases(bases: Iterable[str]) -> int:
    """用交易所实时 instruments（instCategory=3）增量登记新上线标的，返回新增数量。"""
    added = 0
    for b in bases or []:
        key = str(b or "").strip().upper()
        if key and key not in _stock_bases:
            _stock_bases.add(key)
            added += 1
    return added


def all_stock_perp_bases() -> List[str]:
    return sorted(_stock_bases)


def is_commodity_perp_base(base: Optional[str]) -> bool:
    """判断 base（如 ``XAU``）是否为 OKX 大宗商品 USDT 永续标的。"""
    return bool(base) and str(base).strip().upper() in _commodity_bases


def commodity_perp_inst_id(base: str) -> str:
    """``XAU`` -> ``XAU-USDT-SWAP``。"""
    return f"{str(base).strip().upper()}-USDT-SWAP"


def extract_commodity_perp_base(symbol: Optional[str]) -> Optional[str]:
    """
    若 symbol 指向大宗商品 USDT 永续，返回其 base，否则返回 None。

    支持 ``XAU`` / ``XAUUSDT`` / ``XAU-USDT`` / ``XAU-USDT-SWAP`` / ``xau/usdt``。
    非 USDT 计价（如 ``XAU-USDC``）一律不识别，避免误路由；
    ``XAUT`` / ``PAXG`` 等现货代币不在注册表内，保持走现货路由。
    """
    if not symbol or not isinstance(symbol, str):
        return None
    raw = symbol.strip().upper().replace("/", "-").replace("_", "-")
    if not raw:
        return None
    if raw.endswith("-SWAP"):
        raw = raw[:-5]
    if "-" in raw:
        parts = [p for p in raw.split("-") if p]
        if len(parts) == 2 and parts[1] == "USDT" and is_commodity_perp_base(parts[0]):
            return parts[0]
        return None
    if raw.endswith("USDT") and len(raw) > 4 and is_commodity_perp_base(raw[:-4]):
        return raw[:-4]
    if is_commodity_perp_base(raw):
        return raw
    return None


def is_commodity_perp_symbol(symbol: Optional[str]) -> bool:
    return extract_commodity_perp_base(symbol) is not None


def get_commodity_perp_meta(base: str) -> Dict[str, str]:
    """返回大宗商品展示用元数据（热门列表外的标的给出通用描述）。"""
    key = str(base).strip().upper()
    meta = _POPULAR_COMMODITY_BY_BASE.get(key)
    if meta:
        return dict(meta)
    return {"base": key, "name": key, "category": "commodity"}


def register_commodity_perp_bases(bases: Iterable[str]) -> int:
    """用交易所实时 instruments（instCategory=4）增量登记新上线大宗商品永续，返回新增数量。"""
    added = 0
    for b in bases or []:
        key = str(b or "").strip().upper()
        if key and key not in _commodity_bases:
            _commodity_bases.add(key)
            added += 1
    return added


def all_commodity_perp_bases() -> List[str]:
    return sorted(_commodity_bases)
