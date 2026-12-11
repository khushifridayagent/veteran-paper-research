"""Verify a completed replay and its derived aggregate independently of research.py."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
import csv
from datetime import date
from decimal import Decimal as D
from hashlib import sha256
from io import BytesIO, TextIOWrapper
import json
from pathlib import Path
import re
import sqlite3
from zipfile import ZipFile


RATES = {"normal": (1, 4), "stress": (2, 6)}
Y = (2017, 2018)
P = ("B1", "FLAT", "M240")
POINT = 10**6


def insist(ok, code):
    if not ok:
        raise ValueError(code)


def hash_(obj):
    text = json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(text.encode()).hexdigest()


def row_mark(raw):
    if not re.fullmatch(r"[0-9]{1,9}(?:[.][0-9]{1,8})?", raw):
        return None
    v = D(raw)
    return v if v else None


def fraction_string(value):
    if value is None:
        return "None"
    a, b = value.as_integer_ratio()
    return f"{a}/{b}" if b != 1 else str(a)


def tape(binary, year):
    insist(year in Y, "YEARS")
    labels = {"09:16":3,"09:59":6,"10:00":6,"10:01":3,"14:01":3,"15:29":6}
    rowmap = defaultdict(dict)
    with ZipFile(BytesIO(binary)) as z, ZipFile(BytesIO(
         z.read(f"Nifty spot and futures data/{year}.zip"))) as q, q.open(f"{year}/NIFTY.csv") as f:
        for columns in csv.reader(TextIOWrapper(f, encoding="ascii")):
            d = date.fromisoformat(columns[1].replace("/","-"))
            insist(d.year == year, "DATA_SCOPE")
            if d.isoweekday()>5:
                continue
            entry = rowmap[d]
            when = columns[2]
            if when in labels:
                entry[when] = None if when in entry else row_mark(columns[labels[when]])
    return rowmap


def signals(previous, o, b, c):
    gap_fade = None
    if previous is not None and o is not None and c is not None:
        gap_fade = 0
        midpoint = (o + previous) / 2
        if o >= previous * D("1.0035") and c >= midpoint:
            gap_fade = -1
        elif o <= previous * D(".9965") and c <= midpoint:
            gap_fade = 1
    momentum = None if b is None or c is None else int(c.compare(b))
    def as_signal(s):
        return [0,"NO_FEATURE"] if s is None else [s, "SIGNAL" if s else "FLAT"]
    return {"B1":as_signal(gap_fade),"M240":as_signal(momentum),"FLAT":[0,"FLAT"]}


def pnl(entered, exited, side, displacement, fee):
    a, b = entered, exited
    slipped_buy = (a if side>0 else b) * (1 + D(displacement)/10000)
    slipped_sell = (b if side>0 else a) * (1 - D(displacement)/10000)
    gross = round((b-a)*side*POINT)
    slippage = round((a+b)*displacement*100)
    commission = round((slipped_buy+slipped_sell)*fee*100)
    net = gross-slippage-commission
    return {"gross":gross,"slippage":slippage,"fees":commission,"net":net,"net_bp_micro":round(net*10000/a)}


def summarize_independently(index, received):
    for p in P:
        lane = received[p]
        settled = [x[p] for x in index if x[p]["state"]=="SETTLED"]
        paired = [x for x in index if x[p]["state"]==x["M240"]["state"]=="SETTLED"]
        insist(lane["slots"]==len(index) and lane["settled"]==len(settled) and lane["matched_M240"]==len(paired),"SETTLED_COUNTS")
        insist(lane["statuses"]==dict(Counter(x[p]["state"] for x in index)),"STATUSES")
        insist(lane["settled_coverage"]==round(len(settled)/len(index),6),"COVERAGE")
        for costs in RATES:
            a = lane[costs]
            slices = [x[costs] for x in settled]
            for cell in ("gross","slippage","fees","net","net_bp_micro"):
                insist(a[cell]==sum(x[cell] for x in slices),"TOTAL_"+cell)
            insist(a["wins"]==sum(x["net"]>0 for x in slices),"WINS")
            insist(a["expectancy_index_pts"]==(round(a["net"]/POINT/len(slices),6) if slices else None),"EXPECTANCY")
            for source, target in (("net","drawdown_micro_pts"),("net_bp_micro","drawdown_micro_bps")):
                eq = [0]
                for x in slices:
                    eq.append(eq[-1]+x[source])
                theoretical = max((eq[i]-eq[j] for j in range(len(eq)) for i in range(j+1)))
                insist(a[target]==theoretical,"DRAWDOWN")
            full = sum(x["M240"][costs]["net"] for x in index if x["M240"]["state"]=="SETTLED")
            diff = sum(x[p][costs]["net"]-x["M240"][costs]["net"] for x in paired) if paired else None
            insist(a["delta_flat"]==a["net"] and a["delta_M240"]==a["net"]-full and
                   a["delta_M240_matched"]==diff,"DELTA")


def check(blob, ledger_path, report_path):
    with Path(blob).open("rb") as source_file:
        source = source_file.read(9033001)
    src_hash = sha256(source).hexdigest()
    expected = "056e7331c1fda5625167fbb38aed31f7fbc22cb864c31bf8c41c887700e9023e"
    insist(len(source)==9033000 and src_hash==expected,"ARCHIVE")
    rep_bytes = Path(report_path).read_bytes()
    rep = json.loads(rep_bytes)
    with closing(sqlite3.connect(Path(ledger_path).resolve().as_uri()+"?mode=ro",uri=True)) as db:
        stored = db.execute("select seq,event,body,digest from events order by seq").fetchall()
        manifest = db.execute("select manifest from study where id=1").fetchall()
    insist(manifest==[(json.dumps(rep["manifest"],sort_keys=True,separators=(",",":")),)] and rep["manifest"]["source"]==src_hash,
           "MANIFEST")
    states, tip = {}, "0"*64
    for n,(ordinal,key,serialized,receipt) in enumerate(stored,1):
        record = json.loads(serialized)
        insist(ordinal==n and key not in states and hash_([tip,n,key,record])==receipt,"CHAIN")
        states[key]=(record,receipt)
        tip=receipt
    insist(rep["journal_events"]==len(stored) and rep["ledger_tip"]==tip,"TIP")
    groups = {}
    blocked = set()
    marks_done = 0
    for year in Y:
        groups[str(year)] = []
        last = None
        by_day = tape(source,year)
        for day in sorted(by_day):
            t = by_day[day]
            key = str(day)
            prev = by_day[last].get("15:29") if last and 1<=(day-last).days<=4 else None
            f = [prev] + [t.get(at) for at in ["09:16","09:59","10:00"]]
            last = day
            decisions = signals(*f)
            for b in blocked:
                decisions[b] = [0,"HALTED"]
            sig, sig_sha = states[key+"/signal"]
            ent, ent_sha = states[key+"/entry"]
            out, _ = states[key+"/settled"]
            insist(sig["directions"]==decisions and sig["features"]==hash_([key]+[fraction_string(v) for v in f]),"DECISIONS")
            insist(ent["for"]==sig_sha and out["for"]==ent_sha,"LINK")
            opening = t.get("10:01") if any(a[0] for a in decisions.values()) else None
            insist(ent["mark"]==(hash_([key,fraction_string(opening)]) if opening else None),"ENTRY_MARK")
            close = t.get("14:01") if opening else None
            insist(out["mark"]==(hash_([key,fraction_string(close)]) if close else None),"EXIT_MARK")
            expected = {}
            for p,(direction, why) in decisions.items():
                state = why if not direction else ("ENTERED" if opening else "NO_ENTRY")
                insist(ent["state"][p]==state,"ENTRY_STATE")
                outcome = {"state":state}
                if state=="ENTERED":
                    if close is None:
                        outcome["state"] = "UNRESOLVED"
                        blocked.add(p)
                    else:
                        marks_done += 1
                        outcome = dict(state="SETTLED",side=direction,**{
                            cost:pnl(opening,close,direction,*rates) for cost,rates in RATES.items()})
                expected[p] = outcome
            insist(out["outcomes"]==expected,"SETTLEMENT")
            groups[str(year)].append(expected)
    full = groups["2017"]+groups["2018"]
    for y, series in {**groups, "combined": full}.items():
        cohort = rep["by_policy"] if y=="combined" else rep["years"][y]
        summarize_independently(series,cohort)
        q = cohort["B1"]
        rule = {
            "min_60_settled": q["settled"]>=60,
            "at_least_80pct_normal_net_wins": q["settled"]>0 and q["normal"]["wins"]*100>=80*q["settled"],
            "drawdown_under_or_equal_1000_additive_bps": q["normal"]["drawdown_micro_bps"]<=10**9,
            "no_unresolved_or_halt": not ({"UNRESOLVED","HALTED"} & (cohort["B1"]["statuses"].keys() | cohort["M240"]["statuses"].keys()))
        }
        for cost in RATES:
            rule.update({cost+"_beats_flat":q[cost]["net"]>0, cost+"_beats_M240":q[cost]["net"]>cohort["M240"][cost]["net"]})
        insist(q["screen"]==rule, "SCREEN")
    passes = all(all(rep["years"][str(y)]["B1"]["screen"].values()) for y in Y)
    status = "DEVELOPMENT_REVIEW_ONLY" if passes else "RETIRE_EXACT_CONFIGURATION"
    insist(rep["status"]==status, "STUDY_DECISION")
    insist(len(full)*3==len(stored) and rep["promotion"]=="HOLD" and not rep["real_orders"] and
           rep["independent_or_prospective_sessions"]==0 and rep["historical_performance_validated"] is False,"TERMINAL")
    return {"status":"INDEPENDENT_DECIMAL_RECONCILIATION_MATCH","code_sha256":rep["manifest"]["replay_code_sha256"],
            "source_sha256":src_hash, "report_sha256":sha256(rep_bytes).hexdigest(),"ledger_tip":tip,
            "development_years":list(Y),"session_slots":len(full),"policy_decisions":len(full)*len(P),
            "settled_policy_positions":marks_done,"ledger_events":len(stored),
            "period_policy_cost_reconciliations":3*len(P)*len(RATES),"real_orders":0}


if __name__=="__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("archive")
    p.add_argument("ledger")
    p.add_argument("report")
    a = p.parse_args()
    print(json.dumps(check(a.archive,a.ledger,a.report),indent=2,sort_keys=True))
