# VETERAN Paper Research

A standalone offline test of one trading **hypothesis**, not a trading bot or a recommendation. Uses Python's standard library and an optional, separately downloaded checksum-verified academic archive. No accounts, API keys, broker connections, orders, online scheduler, network calls from the replay, or live prices. Staying flat is a valid result.

## Result: stay flat

Predeclared Batch B tested **one new idea**: fade a sufficiently large gap still present at 10:00, measured against the previous observed weekday, with an exact next-bar entry and a fixed four-hour exit. Flat is the decision benchmark; same-window one-minute momentum (M240) is a second control. Neither policy with positions beat flat on these reused development years. **Retire B1 as specified; nothing is promoted.**

| Policy | Paper positions | Slot coverage | Net winners | Gross pts | Modeled costs pts | Normal net pts | Stressed net pts | Normal net/trade | Normal max drawdown pts |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| FLAT | 0 | 0.00% | – | 0.00 | 0.00 | 0.00 | 0.00 | – | 0.00 |
| M240 | 482 | 97.57% | 173/482 | 868.55 | 4,902.04 | -4,033.49 | -6,974.72 | -8.37 | 4,186.30 |
| B1 | 115 | 23.28% | 40/115 | -61.35 | 1,177.83 | -1,239.18 | -1,945.87 | -10.78 | 1,390.32 |

| B1 by development year | Source weekdays | Settled | Normal winners | Normal net pts | Stressed net pts |
|---|---:|---:|---:|---:|---:|
| 2017 | 248 | 48 | 17 | -355.59 | -630.95 |
| 2018 | 246 | 67 | 23 | -883.59 | -1,314.93 |

B1 was negative before costs. It beat the losing M240 comparator by 181.70 points on the 114 occasions when both traded, but lost 1,239.18 points on its own positions after normal costs. Only 40 of its 115 positions were profitable after normal costs. No position had an unresolved exit. See [all counts and prespecified gates](evidence/report.json); the hurdle was required separately in each year, not pooled.

These are additive index-point marks on one historical **spot proxy**, not rupees, executable prices, futures results, future performance, or realized returns. Neither 2017 nor 2018 was blind. No 2019, 2020 or rolling recent holdout data was decoded or scored. Only aggregate evidence is shipped here, with no raw rows or journal in the repository.

## Method and verification

- [Public preregistration](https://github.com/khushifridayagent/veteran-paper-research/blob/e54b24686b58409eee2144b8b325afb923d41f04/PROTOCOL.md) and [scoring code freeze](https://github.com/khushifridayagent/veteran-paper-research/commit/06bef90d71eea118bd61291c69ddce22b8054fae) precede historical scoring. No tuning or parameter sweep.
- Source: Aparna Bhat, [Nifty spot, futures and options one-minute data from 2017 to 2020, v1](https://doi.org/10.5281/zenodo.10899828). The deposit is labelled CC0. Only the two specified spot members are decoded; the original file is never vendored.
- Signals are committed to a hash-linked SQLite journal before entry marks are used. A prior event cannot be overwritten by the replay; resume checks the complete chain and exact input, protocol and code hashes. Hash chaining here is an audit check, not cryptographic signing or a claim that a journal owner cannot regenerate it.
- **18 tests on each of Python 3.12 and 3.13**, including decision-before-price ordering, future-price perturbations, missing marks, missing exits, scope, restart and read-only audit. A fresh replay on each Python version and a read-only replay of the completed journal produced identical aggregate bytes. An [independent Decimal verifier](verify_report.py) matched **494 sessions, 1,482 policy decisions, 597 settled positions, 1,482 journal events** and **18 period/policy/cost aggregates**, including all screen flags. See [verification receipt](evidence/verification.json).

## Run

No installation beyond Python 3.12+.

```sh
python3 -B -m unittest -v test_research
python3 -B research.py demo --ledger demo.sqlite
python3 -B research.py demo --ledger demo.sqlite --verify
```

For the historical replay, use the `Nifty spot and futures data.zip` file from the source deposit as `archive.zip`. The CLI also checks its checksum before opening a journal. First run creates a local file:

```sh
python3 -B research.py historical --archive archive.zip --ledger replay.sqlite > result.json
python3 -B research.py historical --archive archive.zip --ledger replay.sqlite --verify | cmp result.json -
python3 -B verify_report.py archive.zip replay.sqlite result.json
sha256sum result.json
```

Expected result SHA-256: `d1255771aa6f1fc7e86a63d2274d8acd1b895169c84bc3771c4b1fb01e836dbd`.

**Next evidence gate:** Do not rerun unchanged data or tune this failed hypothesis into a winner. Further trials require a substantively different preregistered mechanism or a genuinely new authorized development block. Even a positive development outcome would still need independent sealed testing, forward paper evidence and appropriately verified costs and instrument data. This repository does not open that gate.
