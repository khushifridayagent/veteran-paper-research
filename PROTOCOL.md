# Frozen protocol B1: persistent cross-session gap fade

**Question:** In reused 2017–18 NIFTY spot development bars, does fading a large displacement from the previous observed session that persists well into the next session beat staying flat after both normal and stressed friction? A prior intraday continuation or retracement rule does not inform the signal here. One hypothesis; one frozen evaluation; never trade live.

## Rationale and scope

The [New York Fed's research on overnight drift](https://libertystreeteconomics.newyorkfed.org/2021/05/the-overnight-drift-in-us-equity-returns/) distinguishes overnight and regular-session behavior on U.S. instruments. That motivates looking at separate time windows; it is not evidence the premise applies on NIFTY. Repeatedly using the same years for development can create false discoveries; see [Bailey et al.](https://escholarship.org/uc/item/4w1110bb). No model fitting, predictor selection, threshold sweep, cost reduction, hidden attempts or live trading is permitted in this batch.

Only read the NIFTY spot members for 2017 and 2018 from [Bhat's academic data deposit](https://doi.org/10.5281/zenodo.10899828), version v1, labelled CC0 by Zenodo. Pinned file: `Nifty spot and futures data.zip`, 9,033,000 bytes, SHA-256 `056e7331c1fda5625167fbb38aed31f7fbc22cb864c31bf8c41c887700e9023e`. No other years or products may be read. No raw vendor data, per-day evidence or database in the public repository. Both years have already been used for other development; neither is a blind, validation or holdout period here.

## Decision, marks and budget

One slot per source-observed weekday. All labels are source-local Asia/Kolkata; [normal NSE equity hours](https://www.nseindia.com/market-data/market-timings) are background, not proof of a historical exchange calendar or vendor label alignment. Use only these exact minute labels, never a nearby substitute. Let:

- `P` be the previous observed weekday's 15:29 close, in the same calendar year and no more than four calendar days earlier. Record this mark only after the previous day's replay. Never carry an earlier mark over a missing preceding mark or across a year boundary.
- `O` be the current 09:16 open; `C` be the current 10:00 close. The three marks are research proxies, not the official auction or index close.
- `g = O-P`, `r = C-P`. If `10000*abs(g) >= 35*P` AND `2*sign(g)*r >= abs(g)`, go opposite `sign(g)`. Otherwise flat. The 35 bp threshold exceeds twice stressed round-trip friction; 50% retention tests a gap that has not mostly erased itself already. These are hypotheses rather than learned thresholds.

Controls: FLAT never enters. M240 is fixed 09:59→10:00 close momentum, its direction set by that move alone. B1 and M240 take the same entry at the **10:01 open** after signal commitment and exit at the **14:01 open** exactly, 240 minutes later. No overlapping positions and no other candidate, stops, price selection, tuning or fits. Seal both signals before asking for entry; persist all events in chronological hash-linked order. A missing or ambiguous required mark is explicit abstention. A missing exact entry means no position. An entered position lacking the exact exit is unresolved; halt that policy for the rest of the batch. Any disagreement with a prior event or different code/protocol/input refuses resume.

## Economics, decision and stopping

Each policy has identical directions/entries across cost scenarios: normal per leg 1 bp adverse slippage plus 4 bp fee calculated on slipped marks; stress 2 bp plus 6 bp. Round components independently to millionths of an index point, ties to even. One additive index research unit, not rupees, futures fills, compounded returns, leverage, or a verified broker fee schedule. Report separate 2017/2018 and pooled participation, win counts, coverage, costs, expectancy, closed-trade drawdown, net delta against flat and same-window momentum, plus the matched settled subset.

Stop at the end of this pass. The development screen is conjunctive in **each year**: at least 60 settled trades (one slot a day here), at least 80% of settled trades net-positive under normal costs, positive net/expectancy over flat under both cost scenarios, positive full-stream delta over M240 under both costs, normal realized peak-to-trough drawdown at most 1,000 additive trade bps, and no unresolved positions. Failing any criterion retires this exact configuration. A passing screen would permit only an independently owned evaluation plan with new authorized inputs; it is not a successful strategy, authorization or promotion. No reading holdout, 2019/20 or any later market data, live endpoints, schedules, external alerts, broker credentials or orders.
