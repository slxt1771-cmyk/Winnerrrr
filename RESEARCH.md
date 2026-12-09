# Small-Capital Crypto Bot: Best Coins, Evidence-Backed Strategies, and a US Implementation Plan (December 2026)

Trade BTC as the core asset, with ETH as the second leg. The first strategy to pre-register and test is a slow, volatility-targeted, long-only trend-following system on daily bars. It has the strongest evidence that survives realistic costs. Funding-rate carry has largely decayed. Cross-sectional momentum does not hold up under realistic assumptions. High-turnover intraday ideas are not viable at US retail spot fees on a $500–$2,000 account. *Not financial advice. This is a research summary for building a proof of concept.*

> Venue note added after the report: the owner chose **Alpaca** as the venue (see BUILD_PLAN.md). Numbers in brackets like [3] refer to the Sources list at the end.

## TL;DR
- **Coins:** BTC is the primary asset and ETH the secondary. SOL is optional and should start as paper-only. BTC has the deepest books, the longest clean history, and the lowest listing and manipulation risk. ETH adds a second, partly independent trend stream. SOL's spreads are wider and its history only starts in 2020.
- **Strategies to test, in order:** (1) a Donchian-channel trend ensemble on BTC/ETH with volatility targeting, long-only spot, daily bars; (2) a "buy local lows inside an uptrend" mean-reversion sleeve, as a lower-correlated second test; (3) the BTC 21:00–23:00 UTC seasonality effect, paper-trade only unless your all-in cost is near zero. Do not build around funding-rate carry or cross-sectional altcoin momentum.
- **Venue and costs decide everything at this size.** US entry-tier spot fees are now 0.50%/0.90% maker/taker on Coinbase Advanced (since Sept 16, 2026) and 0.40%/0.80% on Kraken Pro (since July 9, 2026). Alpaca charges 0.15%/0.25% and Binance.US 0%/0.02%. Only low-turnover strategies survive the first two. Use Alpaca, which you already know, for paper trading and the first live phase, and compare its fills against a low-fee venue.

---

## Key Findings

### 1. Coin selection: BTC first, ETH second, SOL only as a shadow test

| Criterion | BTC | ETH | SOL | Long-tail alts / memecoins |
|---|---|---|---|---|
| Order-book depth | Deepest. Kaiko's Q1 2025 report put BTC 1% depth at about $500 million at quarter end | ~$243M 1% depth (Q1 2025), down 27% YTD then [1] | Thinner. A Kaiko snapshot showed SOL spreads ~8x wider than BTC/ETH [2] | Thin, fragmented |
| Spreads at your size | Negligible on major venues | Negligible | Small but measurable | Can exceed the fee itself |
| History for backtests | 2010+ (usable from ~2015) | 2015+ | Apr 2020+ (one full cycle) | Short, survivorship-biased |
| Trend-model fit (Concretum, 10 bps cost) | Sharpe 1.56, MDD 19% | Sharpe 1.51, MDD 15% | Sharpe 1.68, MDD 12% (short sample) | Mixed. Many with Sharpe < 0.6 [3] |
| US regulated perps | Coinbase nano BTC; Kraken US | Coinbase nano ETH; Kraken US | Coinbase nano SOL; Kraken US | Limited |
| Manipulation / listing risk | Lowest | Low | Moderate | High |

**Why BTC first.** At $500–$2,000 your orders never touch market depth, so depth matters for a different reason. It is a proxy for how robust prices are to manipulation and how reliable fills are when markets are stressed. Kaiko's Q1 2025 report found that CEX.IO, Kraken and Coinbase were the most liquid BTC markets, together holding over 60% of market depth. It also found that US platforms' share of global BTC depth reached a two-year high of 58%. That makes BTC the asset where a US-venue backtest is most likely to match live trading. BTC also has the longest history, which matters a lot for avoiding overfitting: a longer sample lowers the bar a strategy must clear to count as statistically real. [4]

**Why ETH second.** ETH's trend-model performance in the same study was nearly identical to BTC's (Sharpe 1.51 vs 1.56). [3] Running both roughly doubles the number of independent trend signals, and therefore trades, in your 3–6 month live test. That matters because one asset on daily bars may produce only a handful of trades in six months.

**Why SOL only as a shadow.** SOL's backtest numbers look best, but they come from a single market cycle since 2020. Its liquidity is noticeably thinner than BTC/ETH. Run it on paper alongside the live BTC/ETH bot and promote it only if it behaves as the backtest predicted.

**Avoid** small caps and memecoins for the proof of concept. The trend paper's own altcoin table shows wide dispersion: SHIB had 55% volatility, and BSV, UNI and AAVE had Sharpe ratios of 0.21–0.43. [3] Wash-trading and listing risk are highest there, and a buyer of your future product will discount results built on illiquid coins.

### 2. Strategy evidence scorecard

| Strategy | Evidence quality | Persisting out-of-sample? | Net-of-cost at small size | Verdict |
|---|---|---|---|---|
| Time-series momentum / trend (Donchian, MA), vol-targeted | **Strong**: peer-reviewed and practitioner research | Yes, broadly; crypto TSMOM strong under realistic assumptions | Viable if turnover is low | **Test first** |
| Volatility-targeted sizing | Strong (risk tool, not alpha) | Yes | Adds turnover; use rebalance thresholds | **Use as sizing layer** |
| Cross-sectional momentum across coins | Weak | Almost non-existent under realistic assumptions | Needs many coins and shorting | **Skip** |
| Funding-rate / basis carry (cash-and-carry) | Was strong, now decayed | No. Turned negative in 2025 | Capital- and fee-heavy | **Skip as core; monitor only** |
| Funding-rate-level directional signals | Weak | No reversal signal found in BTC funding quintiles | — | **Skip** |
| Intraday seasonality (21:00–23:00 UTC) | Moderate, mostly one research group; mixed elsewhere | Unclear; other studies find anomalies don't persist | Fatal at ≥0.25% per side | **Paper-only test** |
| Short-term mean reversion at local lows | Moderate (BTC bounces at minimums) | Partially, mostly within one research group | Viable at daily frequency | **Second test** |
| Order-flow / microstructure | Real but latency/capacity-bound | Professionals dominate | Not viable for a solo retail bot | **Skip** |
| Complex ML / "adaptive" systems | Often weak | High overfitting risk | — | **Skip for PoC** |

---

## Details

### Strategy #1 (test first): Volatility-targeted Donchian trend ensemble on BTC and ETH

**Logic.** Crypto prices trend, especially in parabolic moves and crashes. [3] Trend-following captures these moves and exits before the deepest drawdowns. The key academic support:

- **Han, Kang & Ryu**, "Momentum in the Cryptocurrency Market: A Comprehensive Analysis under Realistic Assumptions" (accepted at *Review of Asset Pricing Studies*). They model realistic frictions, including the liquidation of leveraged portfolios on daily price swings. They conclude that the evidence for time-series momentum is strong, while the evidence for cross-sectional momentum is almost non-existent. [5] They also warn that statistically significant mean returns can still produce negative profits once fat tails and liquidations are modelled. [5] That is a direct argument against leverage.
- **Zarattini, Pagani & Barbon**, "Catching Crypto Trends" (Concretum Research / Univ. of Parma / Univ. of St. Gallen, April 2025). On BTC, 2015 to March 2025, an equal-weighted ensemble of Donchian systems produced a Sharpe of 1.58, a max drawdown of 19% (versus more than 80% for buy-and-hold), and 14% annualized alpha versus BTC. These figures are gross of costs. With 10 bps costs and a 20% rebalance threshold, BTC delivered a Sharpe of 1.56 and ETH 1.51. At a punitive 50 bps cost, the fast 5-day model's CAGR fell from 34% to 18%, while slower models were less affected. [3]

**Skeptical read.** The Concretum results are backtests, and the authors say so explicitly. The lookback set and the 25% volatility target were chosen by the researchers, and their dataset is aggregated CoinMarketCap prices, not executable quotes from a US venue. [3] The 10 bps cost assumption is far below actual US entry-tier fees (on Alpaca, 15–25 bps per side). A separate 2026 arXiv paper ("AdaptiveTrend") reports a Sharpe of 2.41 on 150+ Binance perps. Treat numbers that high as likely optimistic until someone replicates them. The robust finding is the shape of the result: modest Sharpe, much smaller drawdowns than holding, and significant alpha versus BTC. The headline number is not the robust part.

**Pre-registrable starting rules (v1.0):** see BUILD_PLAN.md §4, which carries these rules forward exactly (lookbacks {20, 30, 60, 90, 150, 250, 360}; entry on n-day highest close; trailing stop = max(previous stop, Donchian midline); sizing min(25%/σ₉₀, 100%) averaged across sub-models; 50/50 BTC/ETH; 20% rebalance threshold; maker-first execution with taker fallback; failure criteria at 6 months / 20 trades).

**Expected behavior.** Win rates are low (the paper's BTC models won 40–60% of trades) with large winners (gain-to-loss ratios of 3.7–12.8). [3] Expect long flat periods and many small losses. This matters for both your psychology and your marketing.

### Strategy #2: Local-low mean reversion inside an uptrend (second, lower-correlated sleeve)

**Evidence.** Padyšák & Vojtko (Quantpedia / Comenius University, SSRN 4081000, 2022) find that BTC tends to keep trending when it is at a maximum and to bounce back when it is at a minimum. [6] Beluská & Vojtko revisited the idea in 2024 (SSRN 4955617). [7] The evidence is moderate: it is mostly one research group, published as working papers, and no independent cost-inclusive replication was found.

**Starting rules (v1.0):** see BUILD_PLAN.md §4.7. These are a simplified construction inspired by the paper, not its exact specification. It complements #1 because it buys weakness while the trend system buys strength. If live correlation with the trend sleeve exceeds 0.7, it adds nothing.

### Strategy #3: BTC 21:00–23:00 UTC seasonality, paper-only unless costs are near zero

**Evidence.** The same Quantpedia group documents a rule that buys BTC at 21:00 UTC and sells at 23:00 UTC. Vojtko & Javorská (2023) report a 40.64% annualized return for it on Gemini hourly data from 2015 to 2022. [8][9][10] Independent work only partly agrees. Brauneis, Mestel & Theissen (*Review of Quantitative Finance and Accounting*, 2025) find returns lowest at 01:00–05:00 UTC and highest at 15:00–16:00 UTC, which is a different peak. [11] Baur, Cahill, Godfrey & Liu (*Finance Research Letters* 31, 2019) studied over 15 million observations from seven Bitcoin exchanges. They found time-specific return anomalies, but none that persisted over time.

**Why costs kill it.** The rule makes about 365 round trips a year. At Alpaca's maker rate (0.30% round trip) that is roughly 110% of capital per year in fees. At Coinbase's US taker rate (1.80% round trip) it is over 600%. It is only conceivably viable on a venue with near-zero fees, such as Binance.US at 0% maker / 0.02% taker, and even then spreads and missed maker fills are the real test. [12] **Run it on paper, log the hypothetical fills, and do not deploy capital** unless the paper results survive 6 months with realistic spread assumptions.

### Strategies to deprioritize, and why

- **Funding-rate / basis carry.** A 2025 arXiv study ("Cryptocurrency as an Investable Asset Class: Coming of Age") finds the Schmeling–Schrimpf–Todorov carry trade (long spot, short perp) had a Sharpe of 6.45 over 2020–2025. The Sharpe fell to 4.06 from 2024 and turned negative in 2025. [13] Kaiko/Amberdata found the trade was attractive on only 31 days (8%) of 2025, with basis at 5.4% against T-bills around 4.5%. [14] BTC funding collected by a short summed to 30.6% in 2021 but only 5.1% in 2025. [15] Once you net out a 4–5% cash rate, the excess return is roughly zero, before exchange counterparty risk. [16] **Verdict:** log funding rates as a regime indicator only.
- **Cross-sectional momentum across coins.** Under realistic assumptions, Han et al. find it almost non-existent. [5] The CTREND factor reports a Sharpe of 1.55 out-of-sample for 2024–2026, but only at a 5 bps one-way cost and with a broad long/short universe. [17] That is impossible to replicate at retail fees with $1,000.
- **Order-flow and on-chain signals.** These are capacity- and latency-bound, require paid data, and compete with professional market makers. They are not a credible proof of concept for a solo developer.

---

## Practical Implementation for a US (Colorado) User

### Venue comparison (entry tier, December 2026)

| Venue | Spot maker / taker | Round-trip (taker both sides) | Derivatives for US retail | Sandbox / paper | Notes |
|---|---|---|---|---|---|
| **Coinbase Advanced** | 0.50% / 0.90% (US, from Sept 16, 2026); 0.35%/0.75% from $10K 30-day volume [18][19][20] | 1.80% | Nano perps: BTC 0.01, ETH 0.10, SOL 5, XRP 500 per contract; hourly funding; up to 10x intraday; fees "as low as 0.02%" with a $0.15/contract minimum [21][22][18] | **No Advanced Trade sandbox** [23] | Best data and API quality; official Python SDK; WebSocket connections limited to 8/sec per IP [24][25] |
| **Kraken Pro** | 0.40% / 0.80% (from July 9, 2026) [26]; 0.22%/0.38% at $10K volume or $20K held [27][28] | 1.60% | CFTC-regulated US perps via Bitnomial (launched June 15, 2026), 16–17 crypto contracts; flat $0.0113/contract per side; min BTC size 0.0001 [29][30][31][32] | Limited | Supported natively by NautilusTrader [33] |
| **Alpaca** | 0.15% / 0.25% (< $100K 30-day volume) [34] | 0.50% | None for crypto | **Yes, full paper environment** | Fee taken in coin; crypto availability varies by state, so confirm Colorado [35][36] |
| **Binance.US** | 0% / 0.02% on all pairs (since April 2026) [37] | 0.04% | None | No | Colorado listed as supported (Nov 4, 2026 support page) [38]; USD rails were suspended June 2023–Feb 2025 [39]; thinner books; counterparty-history risk [12][40][41] |

**Fee math decides strategy viability.** Annual fee drag is roughly round-trip cost × round trips per year.
- At ~10 round trips/year (a slow trend ensemble), Coinbase taker costs ~18%/yr of traded notional, Alpaca maker ~3%, and Binance.US ~0.4%.
- At 30/year, Coinbase taker costs ~54%, which is fatal, and Alpaca maker ~9%.
- At 365/year (seasonality), every venue except near-zero-fee ones is fatal.

**Conclusion:** at Coinbase and Kraken entry-tier spot fees, only slow strategies can survive. Kraken's US perps have a flat per-contract fee. On a ~$9 minimum BTC contract that works out to roughly 0.12% per side, which is competitive with Alpaca and also lets you short. Treat perps as a phase-2 option at most, because leverage and liquidations are exactly what Han et al. show destroying momentum profits.

**Recommended stack:**
1. Paper phase on Alpaca paper. Build the execution layer behind an abstract broker interface (e.g., CCXT-compatible), so venues can be swapped.
2. Live phase on Alpaca with post-only/passive limit orders. Optionally run the identical signal on a low-fee venue with a tiny allocation to measure the real fee and spread difference. Keep exchange balances to the minimum the strategy needs.
3. Do not use offshore venues (Binance.com, Bybit, Hyperliquid) from the US. It undermines both the legal standing and the sellability of the track record.

### Data sources
- **OHLCV:** exchange REST candles (Coinbase, Kraken, Alpaca market data) are free. For long BTC/ETH history, aggregated daily data like the CoinMarketCap panel used by Concretum works for research. [3] Validate against the venue you will actually trade on.
- **Funding rates:** Coinbase Advanced doesn't publish funding over WebSocket, so poll it via REST. [42]
- **Order book:** record your own L2 snapshots or quotes from day one. Free historical order-book data is scarce, and your own recordings will be needed for realistic slippage modelling.

### Age, KYC, and tax (high level; consult a tax professional)
- At 18 you can open accounts in your own name at US exchanges, subject to standard identity verification.
- **Every disposal is a taxable event**, including crypto-to-crypto swaps and each bot exit. [43] A bot running 50+ round trips creates 50+ Form 8949 lines.
- **Form 1099-DA.** Custodial brokers report gross proceeds for sales from January 1, 2025, and cost basis for covered assets acquired from January 1, 2026. The IRS will match these forms against your return, so reconcile your trade logs to them. [44]
- **Wash-sale rule.** As of December 2026, IRC §1091 does not apply to directly held crypto, which is treated as property. A House bill (H.R. 10357, approved by Ways and Means 38–5 on September 16, 2026) would extend it to digital assets sold after September 14, 2026 if enacted. [45][46][43] Do not build tax-loss harvesting into the bot's logic.
- Colorado state income tax also applies to net gains.

---

## Validation and Risk Plan

### Backtesting protocol
1. **Pre-register before touching data.** Write the rules, parameter set, cost assumptions and failure criteria into a dated, hashed document or git commit.
2. **Data splits.** Calibrate on 2015–2020, walk-forward on 2021–2024, and keep 2025–2026 as an untouched holdout. The ensemble needs no fitting.
3. **Costs.** Model your actual tier's maker/taker fee plus half the observed spread plus a slippage buffer. Then stress-test at 2x. Concretum's 10/25/50 bps sensitivity grid is a good template. [3]
4. **Bias controls.** Compute signals on closed bars only. Use the same UTC close definition in backtest and live. For any multi-coin test, use a point-in-time universe (Concretum built theirs survivorship-bias-free from 21,616 coins). [3]
5. **Overfitting statistics.** Report the **Deflated Sharpe Ratio** (Bailey & López de Prado, *Journal of Portfolio Management* 40(5), 2014) using the total number of variants you tried. Report the **Probability of Backtest Overfitting** (Bailey, Borwein, López de Prado & Zhu, *Journal of Computational Finance* 20(4), 2017). [47] This matters. A 2026 SSRN audit of six crypto factors on 137 Binance perps (2020–2024) found that naive evaluation inflated Sharpe ratios 3.6x on average. None of the six factors survived deflation, four went negative out-of-sample, and funding carry held up only under optimistic cost assumptions. Suhonen, Lennkh & Perez (*Journal of Portfolio Management*, 2017) studied 215 bank strategies and found a median Sharpe of 1.20 in backtests but 0.31 live, a 73% drop.
6. **Robustness.** Perturb the lookbacks ±20% and the volatility target between 15% and 35%. Bootstrap trade sequences with Monte Carlo (block bootstrap) to get drawdown distributions. Then size the kill switch from the 95th-percentile drawdown, not the historical maximum.

### Framework choice

| Tool | Best use here | Caveats |
|---|---|---|
| **vectorbt** | Fast research: sweeping lookbacks and robustness grids | Open-source version is in maintenance mode, with features moving to the paid PRO; no live trading; easy to introduce lookahead when slicing arrays [48][49][50] |
| **Freqtrade** | Fastest route to a live crypto bot with dry-run mode | Backtester doesn't model slippage and assumes every limit order fills, which flatters maker strategies; GPL-3.0, which matters if you later sell closed-source software [48][51] |
| **NautilusTrader** | Same code for backtest and live; Coinbase and Kraken adapters | Steep learning curve; LGPL-3.0 [33][52] |
| **CCXT** | Unified exchange API layer for your own execution code | You build risk and state management yourself |
| **backtrader** | Learning only | No release since 2023 [48] |
| **Hummingbot** | Market-making bots | Not suited to a trend proof of concept |

**Recommendation:** do research in vectorbt, then build a small custom live engine on the Alpaca SDK (or CCXT), with explicit state persistence. With AI-assisted coding, the main risk is subtle lookahead and timezone bugs rather than the framework. Write unit tests asserting that signals use only data at or before t−1.

### Live risk controls
Hard-coded, not discretionary. See BUILD_PLAN.md §5: no leverage, 60% max per asset, 25% drawdown and 5% daily-loss kill switches, halts on rejection loops, stale data and state mismatches, order sanity checks, and trade-only API keys.

---

## Path to Product

1. **A track record that buyers believe** needs: (a) pre-registration published before going live; (b) results from exchange records, not your own spreadsheet; (c) at least 12 months covering more than one market regime; (d) every number net of fees, slippage and funding. Six months of a trend system is statistically weak evidence, given low win rates.
2. **Regulation.** Signals on spot BTC/ETH sit in a grayer area than signals on futures or perps. [53] Advice on futures, perps, options or swaps can make you a **Commodity Trading Advisor**, requiring CFTC/NFA registration unless an exemption applies. [54][55] Exemptions include CFTC Rule 4.14(a)(9) for standardized, non-tailored advice delivered through newsletters, websites or software, and the under-15-clients exemption for advisors who don't hold themselves out publicly. [56][55] **Anti-fraud rules apply even when you are exempt**, and the CFTC has brought cases against unregistered crypto signal sellers. [57] Managing or pooling other people's money is a much heavier regime. Get a securities/commodities lawyer before taking payment.
3. **Product sequencing.** The cleanest route is to sell **software or analytics** (a non-personalized tool or dashboard with the live track record) rather than personalized calls or account management.

---

## Caveats
- **Fee data conflicts.** Many 2026 guides still quote outdated Coinbase and Kraken entry tiers. [58][59][60][26][61] Confirm on the exchanges' own fee pages, including Alpaca's, before building the cost model.
- **Strategy evidence** is mostly backtest-based. No peer-reviewed study provides a live, audited retail track record for any of these rules. Seasonality and local-low evidence relies heavily on one research group.
- **Regime risk.** After the October 10, 2025 liquidation cascade, Kaiko data reported that BTC's aggregated 2% market depth fell roughly 30% from its 2025 high. Trend systems can suffer extended whipsaw in range-bound years.
- **Counterparty risk.** Exchange failures and suspended USD rails (Binance.US, 2023–2025) are real risks. [62] Keep balances small and withdraw profits regularly.

---

## Sources
1. https://www.cryptopolitan.com/kaiko-q1-report-bitcoin-retains-liquidity-ethereum-and-altcoins-lost-market-depth/
2. https://www.kaiko.com/resources/digital-asset-snapshot-2026-rally-etf-inflows-positioning-shifts
3. https://concretumgroup.com/wp-content/uploads/2026/02/Catching-Crypto-Trends.pdf
4. https://arxiv.org/pdf/2209.04895
5. https://papers.ssrn.com/sol3/papers.cfm?abstract_id=4675565
6. https://papers.ssrn.com/sol3/Delivery.cfm/SSRN_ID4081000_code3056836.pdf?abstractid=4081000&mirid=1
7. https://papers.ssrn.com/sol3/cf_dev/AbsByAuth.cfm?per_id=2610529
8. https://blog.paperswithbacktest.com/p/bitcoin-never-sleeps-exploiting-seasonality
9. https://cryptomaximal.com/crypto-seasonality-patterns/
10. https://www.svedbergopen.com/files/1706875198_(2)_IJCCR202314071414SK_(p_26-35).pdf
11. https://link.springer.com/article/10.1007/s11156-024-01304-1
12. https://www.businesswire.com/news/home/20260422787826/en/Binance.US-Slashes-Spot-Trading-Fees-to-Near-Zero-for-All-Users
13. https://arxiv.org/pdf/2510.14435
14. https://blog.amberdata.io/the-carry-trade-that-broke-how-basis-compression-triggered-the-cascade
15. https://www.altrady.com/blog/crypto-trading-strategies/crypto-funding-rates-explained
16. https://github.com/zwmjj/funding-rate-arb
17. https://www.researchgate.net/publication/393711009_A_Trend_Factor_for_the_Cross_Section_of_Cryptocurrency_Returns
18. https://www.altrady.com/blog/crypto-trading-platforms/coinbase-advanced-trade
19. https://wealthvieu.com/banking/coinbase/fees/
20. https://cryptoresearch.news/guides/coinbase-advanced-fees
21. https://www.coinbase.com/blog/perpetual-futures-have-arrived-in-the-us
22. https://help.coinbase.com/en/derivatives/perpetual-style-futures/contract-specifications
23. https://siebly.io/blog/integrating-coinbase-advanced-trade-api-with-nodejs-a-2026-engineering-guide
24. https://docs.cdp.coinbase.com/coinbase-app/advanced-trade-apis/websocket/websocket-rate-limits
25. https://pypi.org/project/coinbase-advanced-py/1.8.0
26. https://investalternative.com/reviews/coinbase-review
27. https://www.datawallet.com/crypto/kraken-review
28. https://jorgai.com/blog/kraken-pro
29. https://support.kraken.com/articles/us-perpetual-futures
30. https://support.kraken.com/articles/us-futures-fees
31. https://blog.kraken.com/product/kraken-derivatives/us-fractional-crypto-perps
32. https://www.businesswire.com/news/home/20260615010932/en/Kraken-Launches-Perpetual-Futures-for-US-Clients
33. https://dev.to/jun_yin_6302a0bd8ff9871c1/is-backtrader-still-maintained-status-and-four-maintained-alternatives-4ami
34. https://docs.alpaca.markets/us/docs/crypto-fees
35. https://aistockpickerapp.com/reviews/alpaca/deep-dive
36. https://kagels-trading.com/blog/alpaca-review/
37. https://exchangereviewlab.com/coinbase-fees-review/
38. https://support.binance.us/en/articles/9842798-list-of-supported-and-unsupported-states-and-regions
39. https://www.cloudspress.com/can-you-use-binance-in-the-us/
40. https://digitalcurrencypulse.com/binance-us-review/
41. https://tradinglookup.com/crypto-exchanges/availability/binance-us/
42. https://nautilustrader.io/docs/nightly/integrations/coinbase/
43. https://insights.cryptobull.org/crypto-guides/crypto-tax-guide
44. https://taxstra.com/crypto-wash-sale-rules/
45. https://journalplus.co/regulations/wash-sale-rule-crypto/
46. https://valim.tax/blog/crypto-wash-sale-rule
47. https://arxiv.org/pdf/2603.09219
48. https://assetwhisper.com/python-libraries-algorithmic-trading/
49. https://quanttradingtools.com/python-backtesting-frameworks/
50. https://quantrading.space/post.php?slug=backtesting-frameworks-python
51. https://www.manifoldbt.com/guide/best-python-backtesting-libraries
52. https://bullalert.ai/blog/best-python-backtest-engines-2026/
53. https://theadamtracy.medium.com/adam-s-tracy-explains-cftc-compliance-for-trade-signal-providers-87393101f1cd
54. https://financefeeds.com/is-selling-crypto-trading-signals-illegal/
55. https://staxinvesting.com/blog/is-copy-trading-legal
56. https://astraea.law/insights/ai-trading-agent-cftc-registration
57. https://kelman.law/are-you-a-commodity-trading-advisor-crypto-kols-at-risk/
58. https://cryptofeediscount.com/academy/coinbase-fees-2026/
59. https://www.pipeflare.io/fees/coinbase-fees
60. https://cryptsy.com/kraken-fees/
61. https://daprofitclub.com/blog/coinbase-fees-2026/
62. https://financer.com/review/binance-us/
