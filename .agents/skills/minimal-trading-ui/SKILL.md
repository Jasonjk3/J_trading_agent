---
name: minimal-trading-ui
description: Enforce the project's minimalist fintech UI design system (inspired by Fintrack) whenever creating, editing, or reviewing frontend views in agent_web. Use for any Vue component, CSS token, copy cleanup, chart overlay, or layout change in the trading workbench, backtest, analytics, or portfolio screens.
---

# Minimal Trading UI Design System (`agent_web`)

Keep every screen in `agent_web` calm, restrained, and immediately scannable by a real trader. Eliminate AI-template bloat, military/RPG jargon, rainbow badge soup, and duplicate numbers.

## 1. Visual & Color Discipline

- **Monochrome canvas + ink primary**:
  - Page canvas: `#FAFAFB` (`--color-bg-base`), sidebar: `#F7F7F8`, cards: `#FFFFFF`, subtle borders: `#ECECEF` / `#F2F2F5`, card radius: `14px`.
  - Primary action color is charcoal ink `#141416` (`--color-primary`), never loud default Element Plus blue (`#2563EB`).
- **Semantic color restraint**:
  - Reserve green (`#16A34A`) and red (`#DC2626`) strictly for real financial semantics: PnL, price change, long/short direction, stop-loss/take-profit, and destructive cancel/stop actions.
  - Never put 3+ colored status pills in the same header row.
  - Never use gradients, heavy colored left borders on cards, or bright solid colored badges for neutral metadata.
- **Typography & numbers**:
  - Always apply `font-variant-numeric: tabular-nums` to prices, balances, percentages, and timestamps.
  - Create clear contrast between hero figures (`20px–30px`, bold, `-0.03em` tracking) and muted labels (`11px–12px`, `#71717A`).

## 2. Anti-AI-Slop Copy Rules

- **No military / RPG / system-bragging jargon** on user-facing screens:
  - Avoid: `作战交易台`, `CIO 作战室`, `CIO 指挥舱`, `战斗盘`, `V8 极简狙击`, `1D 气候`, `筑底安全垫期`, `主脑`, `0-Token X次`, `唤醒哨兵`, `踏空撤单`, `A级·顺大势主浪`.
  - Prefer plain trader language: `交易`, `策略`, `账户资产`, `当前计划`, `执行记录`, `日线趋势`, `价格提醒`, `失效位`, `盈利目标`.
- **No self-explanatory helper paragraphs or emojis** (`🤖`, `💡`, `⚠`, `🔒`) on primary surfaces.
- **Tuck low-frequency system telemetry away**:
  - Exchange account details, LLM model names, margin/execution modes, uptime, latency, and drawdown reserves belong in a secondary modal/drawer (`运行参数`), not inline in the main command bar.

## 3. Layout & Deduplication Rules

- **Zero duplicate numbers in the same view**:
  - Do not display `实盘` or `看空` twice on the same screen.
  - Inside a trade plan card (`ActionPlanCard`), show the entry range once as the hero figure and SL/TP1/TP2 once along the price axis—never repeat the same prices across a bar, a 4-cell grid, and a footer row.
- **Progressive disclosure for AI rationale**:
  - Collapse long AI thesis text behind a clean toggle (`查看依据` / `收起依据`) by default so the card stays scannable at a glance.
- **Asymmetric portfolio-rail rhythm (Scheme C)**:
  - Pair a dedicated left portfolio & active-plan rail (`~336px`) with a full-width right chart + execution ledger column (`minmax(0, 1fr)`), collapsing cleanly to single column below `1180px`.
- **Chart overlays (`AgentKlineChart`)**:
  - Use thin dashed lines with lightweight right-aligned price tags (solid fill only when focused/emphasized). Avoid heavy colored bands spanning the full width of the candles.
