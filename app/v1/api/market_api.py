#!/usr/bin/env python
# -*- coding: utf-8 -*-
# @Time : 2026/03/10
# @Author : Jason
# @Email : Jasonforjob@qq.com
"""
市场数据API路由
"""
from fastapi import APIRouter, Depends, Query, Body
from typing import Optional, Literal, List
from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession

from app.v1.services.market_service import MarketService
from app.v1.schemas.market_schema import (
    AddFavoriteRequest,
    BatchFavoriteRequest,
    RemoveFavoriteRequest,
    UpdateFavoriteRequest,
    UpdateFavoriteSortRequest,
)
from app.public.dependencies.response import ApiResponse, ResponseCode
from app.public.dependencies.auth import get_current_user
from app.public.dependencies.database import get_db_session
from models.inner_models.user_model import UserModel

router = APIRouter(prefix="/market", tags=["市场数据"])


def get_market_service() -> MarketService:
    """获取市场服务实例"""
    return MarketService()


@router.get("/symbols", summary="搜索交易对")
async def search_symbols(
    keyword: Optional[str] = Query(None, description="搜索关键词，如 BTC"),
    service: MarketService = Depends(get_market_service),
    current_user: UserModel = Depends(get_current_user)
):
    """
    搜索交易对列表
    
    - 支持按关键词模糊搜索
    - 返回交易对ID、基础币种、计价币种
    """
    try:
        symbols = await service.search_symbols(keyword)
        
        return ApiResponse.success_response(
            msg="获取成功",
            data={
                "list": symbols
            }
        )
    except ValueError as e:
        logger.error(f"搜索交易对失败(配置错误): {e}")
        return ApiResponse.failed_response(
            msg="OKX API配置不完整，请联系管理员",
            code=ResponseCode.FAILED.value
        )
    except Exception as e:
        logger.error(f"搜索交易对失败: {e}")
        return ApiResponse.failed_response(
            msg="搜索交易对失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value
        )


@router.get("/stock-perps", summary="美股 USDT 永续合约列表")
async def list_stock_perps(
    popular_only: bool = Query(False, alias="popularOnly", description="仅返回热门美股/ETF/指数"),
    service: MarketService = Depends(get_market_service),
    current_user: UserModel = Depends(get_current_user)
):
    """
    返回 OKX 股票类（美股为主）USDT 永续合约

    - symbol 为 OKX instId（如 AAPL-USDT-SWAP），canonical 为策略内标的（如 AAPLUSDT）
    - 热门标的排在前面；交易所不可用时回退本地注册表
    """
    try:
        items = await service.list_stock_perps(popular_only=popular_only)
        return ApiResponse.success_response(msg="获取成功", data={"list": items})
    except Exception as e:
        logger.error(f"获取美股永续列表失败: {e}")
        return ApiResponse.failed_response(
            msg="获取美股永续列表失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value
        )


@router.get("/kline", summary="获取K线数据")
async def get_kline(
    symbol: str = Query(..., description="交易对，如 BTCUSDT 或 BTC-USDT"),
    interval: Literal["15m", "1h", "4h", "1d"] = Query(..., description="时间周期"),
    limit: int = Query(100, ge=1, le=300, description="获取数量，最大300"),
    inst_type: Optional[Literal["SPOT", "SWAP"]] = Query(None, alias="instType", description="市场类型：SPOT 现货 / SWAP 永续合约"),
    environment: Optional[Literal["live", "sandbox"]] = Query(None, description="行情环境：live 实盘 / sandbox 模拟盘"),
    service: MarketService = Depends(get_market_service),
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user)
):
    """
    获取K线数据
    
    - 支持多种时间周期：15m, 1h, 4h, 1d
    - 支持通过 instType=SWAP 与 environment=live|sandbox 对齐实盘/模拟盘永续合约行情
    - 返回时间、开高低收、成交量及实际解析的 instId/environment
    """
    try:
        is_sandbox = True if environment == "sandbox" else (False if environment == "live" else None)
        resolved_inst_id = service._resolve_okx_inst_id(symbol, inst_type=inst_type)
        effective_env = "sandbox" if service._get_market_service(is_sandbox=is_sandbox).is_sandbox else "live"
        kline_data = await service.get_kline(
            symbol=symbol,
            interval=interval,
            limit=limit,
            session=session,
            inst_type=inst_type,
            is_sandbox=is_sandbox,
        )
        
        return ApiResponse.success_response(
            msg="获取成功",
            data={
                "list": kline_data,
                "instId": resolved_inst_id,
                "instType": "SWAP" if resolved_inst_id.upper().endswith("-SWAP") else "SPOT",
                "environment": effective_env,
            }
        )
    except ValueError as e:
        logger.error(f"获取K线数据失败(配置错误): {e}")
        return ApiResponse.failed_response(
            msg="OKX API配置不完整，请联系管理员",
            code=ResponseCode.FAILED.value
        )
    except Exception as e:
        logger.error(f"获取K线数据失败: {e}")
        return ApiResponse.failed_response(
            msg="获取K线数据失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value
        )


@router.get("/indicators", summary="获取市场指标")
async def get_indicators(
    symbol: str = Query(..., description="交易对，如 BTCUSDT 或 BTC-USDT"),
    interval: Literal["15m", "1h", "4h", "1d"] = Query(..., description="时间周期"),
    inst_type: Optional[Literal["SPOT", "SWAP"]] = Query(None, alias="instType", description="市场类型：SPOT 现货 / SWAP 永续合约"),
    environment: Optional[Literal["live", "sandbox"]] = Query(None, description="行情环境：live 实盘 / sandbox 模拟盘"),
    service: MarketService = Depends(get_market_service),
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user)
):
    """
    获取市场指标数据
    
    - 返回最新价、24小时涨跌幅、高低价、成交量
    - 支持通过 instType=SWAP 与 environment=live|sandbox 对齐实盘/模拟盘永续合约行情
    - 返回技术指标：MA5/10/20、RSI14、MACD
    - 返回交易建议：bullish/bearish/neutral
    """
    try:
        is_sandbox = True if environment == "sandbox" else (False if environment == "live" else None)
        indicators = await service.get_indicators(
            symbol=symbol,
            interval=interval,
            session=session,
            inst_type=inst_type,
            is_sandbox=is_sandbox,
        )
        
        return ApiResponse.success_response(
            msg="获取成功",
            data=indicators
        )
    except ValueError as e:
        logger.error(f"获取市场指标失败(配置错误): {e}")
        return ApiResponse.failed_response(
            msg="OKX API配置不完整，请联系管理员",
            code=ResponseCode.FAILED.value
        )
    except Exception as e:
        logger.error(f"获取市场指标失败: {e}")
        return ApiResponse.failed_response(
            msg="获取市场指标失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value
        )


# ============================================================================
# 自选交易对相关接口
# ============================================================================

@router.get("/favorites", summary="获取自选交易对列表")
async def get_favorite_symbols(
    group_name: Optional[str] = Query(None, alias="groupName", description="按分组筛选"),
    asset_class: Optional[str] = Query(None, alias="assetClass", description="按资产类别筛选：crypto / us_stock"),
    inst_type: Optional[str] = Query(None, alias="instType", description="按市场类型筛选：SWAP / SPOT"),
    session: AsyncSession = Depends(get_db_session),
    service: MarketService = Depends(get_market_service),
    current_user: UserModel = Depends(get_current_user)
):
    """获取当前用户的全局自选交易对列表"""
    try:
        favorites = await service.get_favorite_symbols(
            session,
            current_user.id,
            group_name=group_name,
            asset_class=asset_class,
            inst_type=inst_type,
        )
        return ApiResponse.success_response(msg="获取成功", data={"list": favorites})
    except Exception as e:
        logger.error(f"获取自选列表失败: {e}")
        return ApiResponse.failed_response(
            msg="获取自选列表失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value
        )


@router.get("/favorites/enriched", summary="获取增强自选列表（批量实时行情 + 入池表现 + 监控/研报状态）")
async def get_enriched_favorites(
    group_name: Optional[str] = Query(None, alias="groupName", description="按分组筛选"),
    asset_class: Optional[str] = Query(None, alias="assetClass", description="按资产类别筛选：crypto / us_stock"),
    inst_type: Optional[str] = Query(None, alias="instType", description="按市场类型筛选：SWAP / SPOT"),
    force_refresh: bool = Query(False, alias="forceRefresh", description="强制跳过短缓存刷新行情"),
    session: AsyncSession = Depends(get_db_session),
    service: MarketService = Depends(get_market_service),
    current_user: UserModel = Depends(get_current_user),
):
    """批量获取全局自选及实时行情、入池至今涨跌、关注区触达状态与关联监控/深度研报角标"""
    try:
        payload = await service.get_enriched_favorites(
            session,
            current_user.id,
            group_name=group_name,
            asset_class=asset_class,
            inst_type=inst_type,
            force_refresh=force_refresh,
        )
        return ApiResponse.success_response(msg="获取成功", data=payload)
    except Exception as e:
        logger.error(f"获取增强自选列表失败: {e}")
        return ApiResponse.failed_response(
            msg="获取自选行情失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.post("/favorites", summary="添加自选交易对")
async def add_favorite_symbol(
    request: AddFavoriteRequest,
    session: AsyncSession = Depends(get_db_session),
    service: MarketService = Depends(get_market_service),
    current_user: UserModel = Depends(get_current_user)
):
    """添加交易对到全局自选列表（最多 100 个，支持分组与计划上下文）"""
    try:
        favorite = await service.add_favorite_symbol(
            session=session,
            user_id=current_user.id,
            symbol=request.symbol,
            name=request.name,
            inst_type=request.instType,
            group_name=request.groupName,
            pinned=bool(request.pinned),
            source=request.source or "manual",
            bias=request.bias or "neutral",
            added_price=request.addedPrice,
            target_entry_low=request.targetEntryLow,
            target_entry_high=request.targetEntryHigh,
            invalidation_price=request.invalidationPrice,
            target_price=request.targetPrice,
            opportunity_score=request.opportunityScore,
            thesis=request.thesis,
            tags=request.tags,
        )
        await session.commit()
        return ApiResponse.success_response(msg="添加成功", data=favorite)
    except ValueError as e:
        return ApiResponse.failed_response(
            msg=str(e),
            code=ResponseCode.FAILED.value
        )
    except Exception as e:
        logger.error(f"添加自选失败: {e}")
        await session.rollback()
        return ApiResponse.failed_response(
            msg="添加自选失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value
        )


@router.put("/favorites/sort", summary="更新自选排序")
async def update_favorite_sort(
    request: UpdateFavoriteSortRequest,
    session: AsyncSession = Depends(get_db_session),
    service: MarketService = Depends(get_market_service),
    current_user: UserModel = Depends(get_current_user)
):
    """批量更新自选交易对的排序顺序"""
    try:
        await service.update_favorite_sort(
            session=session,
            user_id=current_user.id,
            items=request.items
        )
        await session.commit()
        return ApiResponse.success_response(msg="更新成功")
    except Exception as e:
        logger.error(f"更新自选排序失败: {e}")
        await session.rollback()
        return ApiResponse.failed_response(
            msg="更新自选排序失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value
        )


@router.post("/favorites/batch", summary="批量操作自选（删除/移分组/置顶）")
async def batch_update_favorites(
    request: BatchFavoriteRequest,
    session: AsyncSession = Depends(get_db_session),
    service: MarketService = Depends(get_market_service),
    current_user: UserModel = Depends(get_current_user),
):
    try:
        affected = await service.batch_update_favorites(
            session=session,
            user_id=current_user.id,
            favorite_ids=request.ids,
            action=request.action,
            group_name=request.groupName,
        )
        await session.commit()
        return ApiResponse.success_response(msg="操作成功", data={"affected": affected})
    except ValueError as e:
        return ApiResponse.failed_response(msg=str(e), code=ResponseCode.FAILED.value)
    except Exception as e:
        logger.error(f"批量操作自选失败: {e}")
        await session.rollback()
        return ApiResponse.failed_response(
            msg="批量操作自选失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.put("/favorites/{favorite_id}", summary="编辑自选详情")
async def update_favorite_symbol(
    favorite_id: int,
    request: UpdateFavoriteRequest,
    session: AsyncSession = Depends(get_db_session),
    service: MarketService = Depends(get_market_service),
    current_user: UserModel = Depends(get_current_user),
):
    """编辑自选分组、置顶、方向倾向、关注区间、失效位、目标位与备注"""
    try:
        updates = request.model_dump(exclude_unset=True)
        favorite = await service.update_favorite_symbol(
            session=session,
            user_id=current_user.id,
            favorite_id=favorite_id,
            updates=updates,
        )
        await session.commit()
        return ApiResponse.success_response(msg="更新成功", data=favorite)
    except ValueError as e:
        return ApiResponse.failed_response(msg=str(e), code=ResponseCode.FAILED.value)
    except Exception as e:
        logger.error(f"编辑自选失败: {e}")
        await session.rollback()
        return ApiResponse.failed_response(
            msg="编辑自选失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.delete("/favorites/{favorite_id}", summary="按ID移除自选交易对")
async def remove_favorite_symbol_by_id(
    favorite_id: int,
    session: AsyncSession = Depends(get_db_session),
    service: MarketService = Depends(get_market_service),
    current_user: UserModel = Depends(get_current_user),
):
    try:
        await service.remove_favorite_by_id(
            session=session,
            user_id=current_user.id,
            favorite_id=favorite_id,
        )
        await session.commit()
        return ApiResponse.success_response(msg="移除成功")
    except ValueError as e:
        return ApiResponse.failed_response(msg=str(e), code=ResponseCode.FAILED.value)
    except Exception as e:
        logger.error(f"移除自选失败: {e}")
        await session.rollback()
        return ApiResponse.failed_response(
            msg="移除自选失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.delete("/favorites", summary="移除自选交易对")
async def remove_favorite_symbol(
    symbol: str = Query(..., description="交易对，如 BTC-USDT"),
    session: AsyncSession = Depends(get_db_session),
    service: MarketService = Depends(get_market_service),
    current_user: UserModel = Depends(get_current_user)
):
    """从自选列表中移除交易对"""
    try:
        await service.remove_favorite_symbol(
            session=session,
            user_id=current_user.id,
            symbol=symbol
        )
        await session.commit()
        return ApiResponse.success_response(msg="移除成功")
    except ValueError as e:
        return ApiResponse.failed_response(
            msg=str(e),
            code=ResponseCode.FAILED.value
        )
    except Exception as e:
        logger.error(f"移除自选失败: {e}")
        await session.rollback()
        return ApiResponse.failed_response(
            msg="移除自选失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value
        )


@router.get("/favorites/check", summary="检查交易对是否已自选")
async def check_favorite_symbol(
    symbol: str = Query(..., description="交易对，如 BTC-USDT"),
    session: AsyncSession = Depends(get_db_session),
    service: MarketService = Depends(get_market_service),
    current_user: UserModel = Depends(get_current_user)
):
    """检查指定交易对是否已在自选列表中"""
    try:
        is_favorite = await service.is_symbol_favorite(
            session=session,
            user_id=current_user.id,
            symbol=symbol
        )
        return ApiResponse.success_response(
            msg="获取成功",
            data={"isFavorite": is_favorite}
        )
    except Exception as e:
        logger.error(f"检查自选状态失败: {e}")
        return ApiResponse.failed_response(
            msg="检查自选状态失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value
        )
