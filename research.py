"""Historical / synthetic paper replay. No network access or order placement."""
import argparse
from collections import Counter
import csv
from dataclasses import dataclass, field
from datetime import date
from fractions import Fraction as Q
from hashlib import sha256
from io import BytesIO, TextIOWrapper
import json
from pathlib import Path
import re
import sqlite3
import sys
from zipfile import BadZipFile, ZipFile


ARCHIVE_SHA = "056e7331c1fda5625167fbb38aed31f7fbc22cb864c31bf8c41c887700e9023e"
ARCHIVE_SIZE = 9_033_000
PROTOCOL_SHA = "2f696a29ab93a32d23d615b7ea43f17ac9bbc6fe07cbfc91f907bd05e3005e3e"
YEARS = (2017, 2018)
POLICIES = ("FLAT", "M240", "B1")
COSTS = {"normal": (1, 4), "stress": (2, 6)}
LABELS = frozenset({"09:16", "09:59", "10:00", "10:01", "14:01", "15:29"})
UNIT = 1_000_000
ZERO = "0" * 64
PRICE = re.compile(r"[0-9]{1,9}(?:[.][0-9]{1,8})?")
TIME = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
SOURCE_DAY = re.compile(r"[0-9]{4}/[0-9]{2}/[0-9]{2}")


def expect(ok, reason):
    if not ok:
        raise ValueError("HOLD_" + reason)


def compact(x):
    return json.dumps(x, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(x):
    return sha256(compact(x).encode()).hexdigest()


def exact_price(value):
    if not isinstance(value, str) or not PRICE.fullmatch(value):
        return None
    p = Q(value)
    return p if p > 0 else None


@dataclass
class Tape:
    day: date
    bars: dict = field(default_factory=dict)

    def add(self, when, opening, close):
        self.bars[when] = None if when in self.bars else (exact_price(opening), exact_price(close))

    def mark(self, when, field_number):
        pair = self.bars.get(when)
        return None if pair is None else pair[field_number]


def pinned_archive(path):
    with Path(path).open("rb") as f:
        payload = f.read(ARCHIVE_SIZE + 1)
    expect(len(payload) == ARCHIVE_SIZE and sha256(payload).hexdigest() == ARCHIVE_SHA, "SOURCE")
    return payload


def pinned_tapes(payload):
    # Do not list, open or stream adjacent/holdout archive members.
    with ZipFile(BytesIO(payload)) as outer:
        for y in YEARS:
            member = outer.read(f"Nifty spot and futures data/{y}.zip")
            calendar = {}
            with ZipFile(BytesIO(member)) as year, year.open(f"{y}/NIFTY.csv") as series:
                for row in csv.reader(TextIOWrapper(series, encoding="ascii")):
                    expect(len(row) == 9 and row[0] == "NIFTY" and
                           SOURCE_DAY.fullmatch(row[1]) and TIME.fullmatch(row[2]), "FORMAT")
                    d = date.fromisoformat(row[1].replace("/", "-"))
                    expect(d.year == y, "SCOPE")
                    if d.weekday() >= 5:
                        continue
                    t = calendar.setdefault(d, Tape(d))
                    if row[2] in LABELS:
                        t.add(row[2], row[3], row[6])
            expect(bool(calendar), "SOURCE_YEAR_EMPTY")
            for d in sorted(calendar):
                yield calendar[d]


@dataclass(frozen=True)
class Features:
    previous_close: Q | None
    opening: Q | None
    prior_minute: Q | None
    decision: Q | None


def choose(f):
    p, o, c0, c1 = f.previous_close, f.opening, f.prior_minute, f.decision
    m = int(c1 > c0) - int(c1 < c0) if c0 is not None and c1 is not None else None
    b = None
    if p is not None and o is not None and c1 is not None:
        gap = o - p
        sign = int(gap > 0) - int(gap < 0)
        b = -sign if 10_000 * abs(gap) >= 35 * p and 2 * sign * (c1-p) >= abs(gap) else 0
    def label(side):
        if side is None:
            return 0, "NO_FEATURE"
        return side, "SIGNAL" if side else "FLAT"
    return {"FLAT": (0, "FLAT"), "M240": label(m), "B1": label(b)}


def anchor(previous, current):
    if not previous:
        return None
    older, mark = previous
    elapsed = (current - older).days
    if older.year == current.year and 1 <= elapsed <= 4:
        return mark
    return None


def economics(entry, exit_, side, slip, fee):
    expect(side in (-1, 1) and entry > 0 and exit_ > 0, "ECONOMICS")
    transacted_sum = entry * Q(10_000 + side * slip, 10_000) + exit_ * Q(10_000 - side * slip, 10_000)
    gross = round((exit_ - entry) * side * UNIT)
    friction = round((entry + exit_) * Q(slip, 10_000) * UNIT)
    charge = round(transacted_sum * Q(fee, 10_000) * UNIT)
    net = gross - friction - charge
    return dict(gross=gross, slippage=friction, fees=charge, net=net,
                net_bp_micro=round(net * 10_000 / entry))


class Ledger:
    def __init__(self, path, manifest, verify=False):
        self.path = path
        self.manifest = compact(manifest)
        self.verify = verify
        self.rows = {}
        self.events = self.cursor = 0
        self.tip = ZERO

    def __enter__(self):
        database = Path(self.path).resolve().as_uri()+"?mode=ro" if self.verify else self.path
        self._db = sqlite3.connect(database, uri=self.verify)
        try:
            return self._initialize()
        except BaseException:
            self._db.close()
            raise

    def _initialize(self):
        if not self.verify:
            self._db.executescript("""
                CREATE TABLE IF NOT EXISTS study (id INTEGER PRIMARY KEY CHECK(id=1), manifest TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS events (
                    seq INTEGER PRIMARY KEY, event TEXT UNIQUE NOT NULL, body TEXT NOT NULL, digest TEXT NOT NULL
                );""")
        expect(self._db.execute("PRAGMA quick_check").fetchall() == [("ok",)], "INTEGRITY")
        manifest = self._db.execute("SELECT id,manifest FROM study").fetchall()
        if not manifest and not self.verify:
            expect(self._db.execute("SELECT 1 FROM events LIMIT 1").fetchone() is None, "UNBOUND")
            with self._db:
                self._db.execute("INSERT INTO study VALUES(1,?)", (self.manifest,))
        else:
            expect(manifest == [(1, self.manifest)], "IDENTITY")
        for seq, key, body, hash_ in self._db.execute("SELECT seq,event,body,digest FROM events ORDER BY seq"):
            expect(seq == self.events + 1 and key not in self.rows and
                   hash_ == digest([self.tip, seq, key, json.loads(body)]), "CHAIN")
            self.rows[key] = (seq, body, hash_)
            self.events, self.tip = seq, hash_
        return self

    def __exit__(self, *exc_info):
        self._db.close()

    def record(self, key, body):
        self.cursor += 1
        text = compact(body)
        saved = self.rows.get(key)
        if saved is not None:
            expect(saved[:2] == (self.cursor, text), "REPLAY_CONFLICT")
            return saved[2]
        expect(not self.verify, "INCOMPLETE")
        expect(self.cursor == self.events + 1, "GAP")
        sha = digest([self.tip, self.cursor, key, body])
        with self._db:
            self._db.execute("INSERT INTO events VALUES(?,?,?,?)", (self.cursor, key, text, sha))
        self.rows[key] = (self.cursor, text, sha)
        self.events, self.tip = self.cursor, sha
        return sha

    def finish(self):
        expect(self.cursor == self.events, "INCOMPLETE")


def step(tape, prev_close, ledger, halted, pause=None):
    key = tape.day.isoformat()
    f = Features(prev_close, tape.mark("09:16", 0), tape.mark("09:59", 1), tape.mark("10:00", 1))
    sig = {p: (0, "HALTED") if p in halted else v for p, v in choose(f).items()}
    # Only the four known marks enter the model; do not fetch 10:01 before the receipt.
    signal_sha = ledger.record(key+"/signal", {
        "features": digest([key] + [str(v) for v in (f.previous_close, f.opening, f.prior_minute, f.decision)]),
        "directions": sig
    })
    if pause == "signal":
        return None
    entry = tape.mark("10:01", 0) if any(side for side, _ in sig.values()) else None
    state = {p: reason if not side else ("ENTERED" if entry is not None else "NO_ENTRY")
             for p, (side, reason) in sig.items()}
    entry_sha = ledger.record(key+"/entry", {"for": signal_sha, "state": state,
                                             "mark": digest([key,str(entry)]) if entry is not None else None})
    if pause == "entry":
        return None
    exit_ = tape.mark("14:01", 0) if "ENTERED" in state.values() else None
    outcomes = {}
    for p, v in state.items():
        if v != "ENTERED":
            outcomes[p] = {"state": v}
        elif exit_ is None:
            halted.add(p)
            outcomes[p] = {"state": "UNRESOLVED"}
        else:
            side = sig[p][0]
            outcomes[p] = dict(state="SETTLED", side=side,
                               **{c:economics(entry,exit_,side,*rates) for c,rates in COSTS.items()})
    ledger.record(key+"/settled", {"for": entry_sha, "outcomes": outcomes,
                                  "mark": digest([key,str(exit_)]) if exit_ is not None else None})
    return outcomes


def drawdown(values):
    balance = peak = largest = 0
    for v in values:
        balance += v
        peak = max(peak, balance)
        largest = max(largest, peak - balance)
    return largest


def summarize(rows):
    summary = {}
    keys = ("gross", "slippage", "fees", "net", "net_bp_micro")
    for p in POLICIES:
        states = [r[p]["state"] for r in rows]
        settled = [r[p] for r in rows if r[p]["state"] == "SETTLED"]
        matched = [r for r in rows if r[p]["state"] == r["M240"]["state"] == "SETTLED"]
        s = dict(slots=len(rows), statuses=dict(Counter(states)), settled=len(settled),
                 matched_M240=len(matched))
        for cost in COSTS:
            slices = [r[cost] for r in settled]
            economics_total = {k:sum(c[k] for c in slices) for k in keys}
            net = economics_total["net"]
            baseline = sum(r["M240"][cost]["net"] for r in rows if r["M240"]["state"]=="SETTLED")
            s[cost] = dict(**economics_total, wins=sum(v["net"] > 0 for v in slices),
                           expectancy_index_pts=round(net / UNIT / len(slices), 6) if slices else None,
                           drawdown_micro_pts=drawdown(v["net"] for v in slices),
                           drawdown_micro_bps=drawdown(v["net_bp_micro"] for v in slices),
                           delta_flat=net, delta_M240=net-baseline,
                           delta_M240_matched=sum(r[p][cost]["net"] - r["M240"][cost]["net"] for r in matched)
                           if matched else None)
        s["settled_coverage"] = round(len(settled) / len(rows), 6) if rows else 0.0
        summary[p] = s
    b = summary["B1"]
    tests = {
        "min_60_settled": b["settled"]>=60,
        "at_least_80pct_normal_net_wins": b["settled"] > 0 and b["normal"]["wins"] * 5 >= 4 * b["settled"],
        "drawdown_under_or_equal_1000_additive_bps": b["normal"]["drawdown_micro_bps"] <= 1000 * UNIT,
        "no_unresolved_or_halt": all(summary[p]["statuses"].get(k, 0) == 0 for p in ("B1", "M240")
                                      for k in ("UNRESOLVED", "HALTED"))
    }
    for cost in COSTS:
        tests[cost+"_beats_flat"] = b[cost]["net"] > 0
        tests[cost+"_beats_M240"] = b[cost]["delta_M240"] > 0
    b["screen"] = tests
    return summary


def replay(tapes, journal):
    last = prev = None
    results = {y: [] for y in YEARS}
    halted = set()
    for tape in tapes:
        d = tape.day
        expect(d.year in YEARS and d.weekday() < 5, "SCOPE")
        expect(last is None or last < d, "ORDER")
        results[d.year].append(step(tape, anchor(prev,d), journal, halted))
        # Store the exact previous marked close after all actions for this day.
        prev, last = (d, tape.mark("15:29",1)), d
    journal.finish()
    return dict(years={str(y):summarize(results[y]) for y in YEARS},
                by_policy=summarize(results[2017]+results[2018]), journal_events=journal.events,
                ledger_tip=journal.tip)


def demo():
    for y, days in ((2017,(2,3,4,5,6,9)), (2018,(2,3,4,5,8,9))):
        for day, o, prev, now, opening, exit_ in zip(days,
                ("100","100.50","99.50","100.60","100.12","100.80"),
                ("100","100.46","99.48","100.37","100.10","100.42"),
                ("100","100.45","99.55","100.42","100.15","100.51"),
                ("100","100.43","99.56","100.41","100.14","100.52"),
                ("100.01","100.08","100.35","100.95","100.3","100.12")):
            t = Tape(date(y,1,day))
            for label, p in zip(("09:16","09:59","10:00","10:01","14:01","15:29"),
                                (o,prev,now,opening,exit_,"100")):
                t.add(label,p,p)
            yield t


def main(args=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    for mode in ("demo", "historical"):
        p = sub.add_parser(mode)
        p.add_argument("--ledger", required=True)
        p.add_argument("--verify", action="store_true", help="check an existing complete journal without writing")
        if mode == "historical":
            p.add_argument("--archive", type=Path, required=True)
    a = parser.parse_args(args)
    try:
        historical = a.mode == "historical"
        manifest = dict(spec_sha256=sha256(Path(__file__).with_name("PROTOCOL.md").read_bytes()).hexdigest(),
                        source=ARCHIVE_SHA if historical else "FIXTURE_V1",
                        replay_code_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
                        study="B1")
        expect(manifest["spec_sha256"] == PROTOCOL_SHA, "PROTOCOL")
        tapes = pinned_tapes(pinned_archive(a.archive)) if historical else demo()
        with Ledger(a.ledger,manifest,a.verify) as j:
            report = replay(tapes,j)
        dev_pass = all(all(report["years"][str(y)]["B1"]["screen"].values()) for y in YEARS)
        status = ("DEVELOPMENT_REVIEW_ONLY" if dev_pass else "RETIRE_EXACT_CONFIGURATION") if historical else "SMOKE_TEST_ONLY"
        report.update(manifest=manifest, scope="REUSED_HISTORICAL_DEVELOPMENT_ONLY" if historical else "SYNTHETIC_DEMO_ONLY",
                      promotion="HOLD", status=status, real_orders=0, independent_or_prospective_sessions=0,
                      historical_performance_validated=False)
        print(json.dumps(report,sort_keys=True,indent=2,allow_nan=False))
        return 0
    except (ValueError, OSError, sqlite3.DatabaseError, BadZipFile, KeyError, csv.Error, UnicodeError) as error:
        # Keep paths, SQLite text and source data out of diagnostics intended for sharing.
        code = str(error)
        if not re.fullmatch(r"HOLD_[A-Z_]+",code):
            code = "HOLD_INPUT_OR_JOURNAL"
        print(json.dumps({"status":code,"promotion":"HOLD","real_orders":0}),file=sys.stderr)
        return 2


if __name__=="__main__":
    raise SystemExit(main())
