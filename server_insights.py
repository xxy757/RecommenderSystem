"""Publish date-bounded views from the encrypted history store on Go scheduler events."""

import argparse
import fcntl
import gzip
import json
import os
import re
import tempfile
import time
from collections import Counter, defaultdict
from datetime import date, datetime

import duckdb

import server_history
from history_source import SH, Source
from server_archive import A, Archive, I, S, StopBatch, chunks, roster
from server_history import CONFIG, DATABASE, ROOT, VAULT

OUT = ROOT.parent / "insights"
BATCH = "2026-12-26"
ORG_SEAT_ID = "THS59"
RANGE_TO_RANK = {1: 0, 3: 1}
RANK_TO_RANGE = {0: 1, 1: 3}
SEAT_DAYS_LIMIT = 20


def short_seat_name(name):
    if not name:
        return ""
    s = name.strip()
    for suffix in ("证券营业部", "营业部"):
        if s.endswith(suffix) and len(s) > len(suffix) + 3:
            s = s[: -len(suffix)]
    for token in ("股份有限公司", "有限责任公司", "有限公司", "（中国）"):
        s = s.replace(token, "")
    return s


def load_seat_archives(db):
    """Load stock-institution, department history, classic records and hot-money boards."""
    rows = db.execute(
        "SELECT path, payload FROM source_files "
        "WHERE path LIKE 'extra/%/a-share/special-data/dragon-tiger-%'"
    ).fetchall()
    parsed = []
    for path, raw in rows:
        try:
            obj = json.loads(raw)
        except Exception:
            continue
        parsed.append((obj.get("received") or "", path, obj))
    parsed.sort(key=lambda x: (x[0], x[1]))

    inst = {}
    dept_net = {}
    dept_hist = defaultdict(dict)
    dept_total = {}
    dept_names = {}
    dept_classic = {}
    classic_ids = set()
    hot_boards = {}

    for _, path, obj in parsed:
        ep = obj.get("endpoint") or ""
        params = obj.get("params") or {}
        data = obj.get("data")
        if not isinstance(data, dict):
            continue
        if ep.endswith("dragon-tiger-stock-institution"):
            sym = data.get("thscode")
            dt = data.get("trade_date")
            if not valid_symbol(sym) or not dt:
                continue
            for it in data.get("item") or []:
                rd = it.get("range_days")
                if rd is None:
                    continue
                inst[(dt, sym, rd)] = it
                for dep in (it.get("buy_departments") or []) + (
                    it.get("sell_departments") or []
                ):
                    did = dep.get("department_id")
                    dname = dep.get("name")
                    if did and dname:
                        dept_names[did] = dname
        elif ep.endswith("dragon-tiger-department-history"):
            did = data.get("department_id") or params.get("department_id")
            if not did:
                continue
            total = (data.get("pagination") or {}).get("total")
            if isinstance(total, int) and total > dept_total.get(did, 0):
                dept_total[did] = total
            if data.get("department_name") and did not in dept_names:
                dept_names[did] = data["department_name"]
            for it in data.get("item") or data.get("items") or []:
                sym = it.get("thscode")
                dt = it.get("trade_date")
                rt = it.get("rank_type")
                if not sym or not dt:
                    continue
                if rt is not None and it.get("net_buy_amount") is not None:
                    dept_net[(did, sym, dt, rt)] = it["net_buy_amount"]
                if valid_symbol(sym):
                    dept_hist[did][(sym, dt, rt)] = {
                        "thscode": sym,
                        "code": sym[:6],
                        "name": it.get("name") or sym[:6],
                        "day": dt,
                        "days": RANK_TO_RANGE.get(rt, 1),
                        "net": it.get("net_buy_amount"),
                        "pct": (
                            round(it["change_ratio"] * 100, 2)
                            if it.get("change_ratio") is not None
                            else None
                        ),
                    }
        elif ep.endswith("dragon-tiger-department-classic-record"):
            did = data.get("department_id") or params.get("department_id")
            if not did:
                continue
            classic_ids.add(did)
            if data.get("department_name") and did not in dept_names:
                dept_names[did] = data["department_name"]
            cr = data.get("classic_record") or {}
            if valid_symbol(cr.get("thscode")) and cr.get("name"):
                dept_classic[did] = {
                    "code": cr["thscode"][:6],
                    "name": cr["name"],
                    "pattern": cr.get("board_pattern") or "",
                }
        elif ep.endswith("dragon-tiger-list") and data.get("board_type") == "hot_money":
            dt = data.get("trade_date")
            if dt and data.get("hot_money_items"):
                hot_boards[dt] = data

    return {
        "inst": inst,
        "dept_net": dept_net,
        "dept_hist": dept_hist,
        "dept_total": dept_total,
        "dept_names": dept_names,
        "dept_classic": dept_classic,
        "classic_ids": classic_ids,
        "hot_boards": hot_boards,
    }


def load_return_index(db, seats_ctx):
    """Compute adjusted T+1 next-day returns and limit-up flags for seat operations."""
    pairs = set()
    for ops_map in seats_ctx["dept_hist"].values():
        for op in ops_map.values():
            pairs.add((op["thscode"], op["day"]))
    for dt, sym, _ in seats_ctx["inst"].keys():
        pairs.add((sym, dt))
    for dt, body in seats_ctx["hot_boards"].items():
        for grp in body.get("hot_money_items") or []:
            for r in grp.get("rows") or []:
                sym = r.get("thscode")
                if valid_symbol(sym):
                    pairs.add((sym, dt))
    if not pairs:
        return {"next": {}, "limit_up": set()}

    keys = sorted(f"{sym}|{dt}" for sym, dt in pairs)
    next_map = {}
    rows = db.execute(
        """WITH targets AS (
            SELECT split_part(k, '|', 1) AS thscode,
                   CAST(split_part(k, '|', 2) AS DATE) AS trade_date
            FROM (SELECT unnest(?) AS k)
        ),
        s AS (
            SELECT trade_date, lead(trade_date) OVER (ORDER BY trade_date) AS next_date
            FROM sessions
        )
        SELECT t.thscode, CAST(t.trade_date AS VARCHAR), CAST(s.next_date AS VARCHAR),
               round(100 * (b2.close_price * (1 + coalesce(a.new_shares, 0)) /
                     (b1.close_price - coalesce(a.dividend, 0) + coalesce(a.payment, 0)) - 1), 2)
        FROM targets t
        JOIN s ON s.trade_date = t.trade_date AND s.next_date IS NOT NULL
        JOIN bars b1 ON b1.thscode = t.thscode AND b1.trade_date = t.trade_date
             AND b1.volume > 0 AND b1.close_price > 0
        JOIN bars b2 ON b2.thscode = t.thscode AND b2.trade_date = s.next_date
             AND b2.volume > 0 AND b2.close_price > 0
        LEFT JOIN actions a ON a.thscode = b2.thscode AND a.trade_date = b2.trade_date
        WHERE (b1.close_price - coalesce(a.dividend, 0) + coalesce(a.payment, 0)) > 0""",
        [keys],
    ).fetchall()
    for sym, dt, ndt, pct in rows:
        next_map[(sym, dt)] = (ndt, pct)

    lu_rows = db.execute(
        """WITH targets AS (
            SELECT split_part(k, '|', 1) AS thscode,
                   CAST(split_part(k, '|', 2) AS DATE) AS trade_date
            FROM (SELECT unnest(?) AS k)
        )
        SELECT p.thscode, CAST(p.trade_date AS VARCHAR)
        FROM pools p
        JOIN targets t ON t.thscode = p.thscode AND t.trade_date = p.trade_date
        WHERE p.kind = 'limit-up'""",
        [keys],
    ).fetchall()
    return {"next": next_map, "limit_up": {(sym, dt) for sym, dt in lu_rows}}


def stamp():
    return datetime.now(SH).isoformat(timespec="seconds")


def publish(root, day, kind, data):
    """Replace a complete file before announcing its version."""
    assert date.fromisoformat(day).isoformat() == day

    def atomic(path, buf):
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(buf)
        tmp.replace(path)

    raw = json.dumps(
        dict(day=day, updated=stamp(), **data),
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    ).encode()
    atomic(root / f"{day}.{kind}.gz", gzip.compress(raw, compresslevel=2))
    atomic(root / "version", f"{kind} {day} {time.time_ns()}".encode())


def existing(root, day, kind):
    path = root / f"{day}.{kind}.gz"
    return json.loads(gzip.decompress(path.read_bytes())) if path.is_file() else {}


def valid_symbol(s):
    return bool(re.fullmatch(r"\d{6}\.(SH|SZ|BJ)", s or ""))


def dragon(root, day, boards, seats_ctx=None):
    """Keep dates, board ranges and missing values separate."""
    valid = {}
    for kind, body in boards.items():
        if not body or body.get("board_type") != kind or body.get("trade_date") != day:
            continue
        rows = body.get("hot_money_items" if kind == "hot_money" else "stock_items")
        if not rows or (kind != "hot_money" and body.get("count") != len(rows)):
            continue
        valid[kind] = rows
    old = existing(root, day, "dragon")
    if not valid or ("all" not in valid and not old):
        return False
    groups = defaultdict(list)
    group_nets = defaultdict(dict)
    for group in valid.get("hot_money", []):
        gname = group.get("name")
        if not gname:
            continue
        for r in group.get("rows") or []:
            k = (r.get("thscode"), r.get("range_days"))
            groups[k].append(gname)
            if r.get("hot_money_item_net_value") is not None:
                group_nets[k][gname] = r.get("hot_money_item_net_value")
    org = {(r.get("thscode"), r.get("range_days")): r for r in valid.get("org", [])}
    prior = {(r["symbol"], r["days"]): r for r in old.get("items", [])}
    entries = []
    for r in valid.get("all", []):
        sym = r.get("thscode")
        if not valid_symbol(sym):
            continue
        days = r.get("range_days")
        entries.append(
            {
                "symbol": sym,
                "code": sym[:6],
                "name": r.get("name"),
                "days": days,
                "net": r.get("net_value"),
                "buy": r.get("buy_value"),
                "sell": r.get("sell_value"),
                "org": r.get("org_net_value"),
                "money": r.get("hot_money_net_value"),
                "reason": r.get("limit_reason"),
                "themes": [
                    x["name"] for x in r.get("concept_list") or [] if x.get("name")
                ],
            }
        )
    if "all" in valid and not entries:
        return False
    inst_map = seats_ctx["inst"] if seats_ctx else {}
    dept_net = seats_ctx["dept_net"] if seats_ctx else {}
    for row in entries or prior.values():
        key = row["symbol"], row["days"]
        prev = prior.get(key, {})
        if "hot_money" in valid:
            tlist = sorted(set(groups[key]))
            row["traders"] = tlist
            row["trader_details"] = sorted(
                [{"name": n, "net": group_nets[key].get(n)} for n in tlist],
                key=lambda x: -abs(x["net"] or 0),
            )
        else:
            row["traders"] = prev.get("traders", [])
            row["trader_details"] = prev.get(
                "trader_details", [{"name": n, "net": None} for n in row["traders"]]
            )
        if key in org:
            row.update(
                org=org[key].get("org_net_value", row.get("org")),
                buyers=org[key].get("org_buy_num"),
                sellers=org[key].get("org_sell_num"),
            )
        elif "org" not in valid and "buyers" in prev:
            row.update({k: prev.get(k) for k in ("org", "buyers", "sellers")})

        rec = inst_map.get((day, row["symbol"], row["days"]))
        if rec:
            row["seats_ready"] = True
            row["org_buy"] = rec.get("org_buy_value")
            row["org_sell"] = rec.get("org_sell_value")
            if row.get("org") is None and rec.get("org_net_value") is not None:
                row["org"] = rec.get("org_net_value")
            if row.get("buyers") is None and (
                rec.get("org_buy_num") is not None or rec.get("org_sell_num") is not None
            ):
                row["buyers"] = rec.get("org_buy_num")
                row["sellers"] = rec.get("org_sell_num")
            buys = rec.get("buy_departments") or []
            sells = rec.get("sell_departments") or []
            buy_ids = {
                d.get("department_id")
                for d in buys
                if d.get("department_id") and d.get("department_id") != ORG_SEAT_ID
            }
            sell_ids = {
                d.get("department_id")
                for d in sells
                if d.get("department_id") and d.get("department_id") != ORG_SEAT_ID
            }
            both_ids = buy_ids & sell_ids
            rt = RANGE_TO_RANK.get(row["days"])

            def pack_seats(deps):
                out = []
                for d in deps:
                    did = d.get("department_id") or ""
                    dname = d.get("name") or ""
                    if not did and not dname:
                        continue
                    net = None
                    if did and did != ORG_SEAT_ID and rt is not None:
                        net = dept_net.get((did, row["symbol"], day, rt))
                    out.append(
                        {
                            "id": did,
                            "name": dname,
                            "short_name": short_seat_name(dname),
                            "net": net,
                            "both": bool(did in both_ids),
                        }
                    )
                return out

            row["buy_seats"] = pack_seats(buys)
            row["sell_seats"] = pack_seats(sells)
        elif prev.get("seats_ready"):
            for k in ("seats_ready", "org_buy", "org_sell", "buy_seats", "sell_seats"):
                row[k] = prev.get(k)
        else:
            row["seats_ready"] = False
            row["org_buy"] = None
            row["org_sell"] = None
            row["buy_seats"] = []
            row["sell_seats"] = []
    publish(
        root,
        day,
        "dragon",
        {
            "items": entries or list(prior.values()),
            "boards": sorted(set(old.get("boards", [])) | valid.keys()),
        },
    )
    return True


def seats_view(root, day, seats_ctx, ret_idx):
    """Publish point-in-time seat tracking profiles (brokerage seats + hot money) <= day."""
    next_map = ret_idx.get("next", {})
    lu_set = ret_idx.get("limit_up", set())

    def annotate(op):
        sym = op["thscode"]
        od = op["day"]
        nx = next_map.get((sym, od))
        next_pct = nx[1] if (nx and nx[0] <= day) else None
        return {
            "day": od,
            "code": op["code"],
            "name": op["name"],
            "days": op["days"],
            "net": op["net"],
            "pct": op["pct"],
            "next_pct": next_pct,
            "limit_up": (sym, od) in lu_set,
        }

    def dedup_ops(ops):
        # Never add 1-day and 3-day board amounts for the same stock on the same day.
        best = {}
        for o in ops:
            k = (o["day"], o["code"])
            cur = best.get(k)
            if cur is None or (o["days"] < cur["days"]):
                best[k] = o
        return sorted(best.values(), key=lambda x: (x["day"], abs(x["net"] or 0)), reverse=True)

    def summarize(ops):
        uniq_ops = dedup_ops(ops)
        today_ops = [o for o in uniq_ops if o["day"] == day]
        today_count = len(today_ops)
        today_nets = [o["net"] for o in today_ops if o["net"] is not None]
        today_net = round(sum(today_nets), 2) if today_nets else None
        recent = uniq_ops[:30]
        recent_nets = [o["net"] for o in recent if o["net"] is not None]
        recent_net = round(sum(recent_nets), 2) if recent_nets else None
        buy_next = [
            o["next_pct"]
            for o in uniq_ops
            if (o["net"] or 0) > 0 and o["next_pct"] is not None
        ][:30]
        next_samples = len(buy_next)
        win_rate = (
            round(100 * sum(1 for x in buy_next if x > 0) / next_samples, 1)
            if next_samples
            else None
        )
        avg_next_pct = (
            round(sum(buy_next) / next_samples, 2) if next_samples else None
        )
        limit_up_rate = (
            round(100 * sum(1 for o in recent if o["limit_up"]) / len(recent), 1)
            if recent
            else None
        )
        return {
            "today_count": today_count,
            "today_net": today_net,
            "recent_net": recent_net,
            "win_rate": win_rate,
            "avg_next_pct": avg_next_pct,
            "limit_up_rate": limit_up_rate,
            "next_samples": next_samples,
        }

    # Build buy-side co-occurrence peer graph strictly <= day (excluding THS59).
    peer_counts = defaultdict(Counter)
    inst_extra_ops = defaultdict(dict)
    stock_names = {}
    for ops_map in seats_ctx["dept_hist"].values():
        for op in ops_map.values():
            stock_names[op["thscode"]] = op["name"]
    for dt, body in seats_ctx["hot_boards"].items():
        if dt > day:
            continue
        for grp in body.get("hot_money_items") or []:
            for r in grp.get("rows") or []:
                if valid_symbol(r.get("thscode")) and r.get("name"):
                    stock_names[r["thscode"]] = r["name"]
    old_drag = existing(root, day, "dragon")
    for r in old_drag.get("items") or []:
        if r.get("symbol") and r.get("name"):
            stock_names[r["symbol"]] = r["name"]

    for (dt, sym, rd), rec in seats_ctx["inst"].items():
        if dt > day:
            continue
        buys = [
            d.get("department_id")
            for d in rec.get("buy_departments") or []
            if d.get("department_id") and d.get("department_id") != ORG_SEAT_ID
        ]
        uniq = sorted(set(buys))
        for i, a_id in enumerate(uniq):
            for b_id in uniq[i + 1 :]:
                peer_counts[a_id][b_id] += 1
                peer_counts[b_id][a_id] += 1
        rt = RANGE_TO_RANK.get(rd)
        for dep in (rec.get("buy_departments") or []) + (
            rec.get("sell_departments") or []
        ):
            did = dep.get("department_id")
            if not did:
                continue
            net = (
                seats_ctx["dept_net"].get((did, sym, dt, rt))
                if (did != ORG_SEAT_ID and rt is not None)
                else None
            )
            inst_extra_ops[did][(sym, dt, rt)] = {
                "thscode": sym,
                "code": sym[:6],
                "name": stock_names.get(sym, sym[:6]),
                "day": dt,
                "days": rd,
                "net": net,
                "pct": None,
            }

    items = []
    dept_ids = set(seats_ctx["dept_hist"].keys()) | set(inst_extra_ops.keys())
    for did in sorted(dept_ids):
        merged = dict(inst_extra_ops.get(did, {}))
        for k, op in seats_ctx["dept_hist"].get(did, {}).items():
            if op["day"] <= day:
                merged[k] = op
        raw_ops = [op for op in merged.values() if op["day"] <= day]
        if not raw_ops:
            continue
        raw_ops.sort(key=lambda o: (o["day"], abs(o["net"] or 0)), reverse=True)
        ops = [annotate(op) for op in raw_ops[:60]]
        full_name = seats_ctx["dept_names"].get(did) or did
        peers = [
            {
                "id": pid,
                "name": seats_ctx["dept_names"].get(pid, pid),
                "short_name": short_seat_name(seats_ctx["dept_names"].get(pid, pid)),
                "count": cnt,
            }
            for pid, cnt in peer_counts.get(did, Counter()).most_common(6)
        ]
        items.append(
            {
                "id": did,
                "kind": "dept",
                "name": full_name,
                "short_name": short_seat_name(full_name),
                "total_count": max(seats_ctx["dept_total"].get(did, 0), len(raw_ops)),
                "classic": seats_ctx["dept_classic"].get(did),
                **summarize(ops),
                "peers": peers,
                "ops": ops,
            }
        )

    hm_ops = defaultdict(dict)
    for dt, body in seats_ctx["hot_boards"].items():
        if dt > day:
            continue
        for grp in body.get("hot_money_items") or []:
            gname = grp.get("name")
            if not gname:
                continue
            for r in grp.get("rows") or []:
                sym = r.get("thscode")
                if not valid_symbol(sym):
                    continue
                rd = r.get("range_days") or 1
                hm_ops[gname][(sym, dt, rd)] = {
                    "thscode": sym,
                    "code": sym[:6],
                    "name": r.get("name") or sym[:6],
                    "day": dt,
                    "days": rd,
                    "net": r.get("hot_money_item_net_value"),
                    "pct": (
                        round(r["change"] * 100, 2)
                        if r.get("change") is not None
                        else None
                    ),
                }

    for gname, ops_map in sorted(hm_ops.items()):
        raw_ops = sorted(
            ops_map.values(),
            key=lambda o: (o["day"], abs(o["net"] or 0)),
            reverse=True,
        )
        if not raw_ops:
            continue
        ops = [annotate(op) for op in raw_ops[:60]]
        items.append(
            {
                "id": f"hm:{gname}",
                "kind": "hot_money",
                "name": gname,
                "short_name": gname,
                "total_count": len(raw_ops),
                "classic": None,
                **summarize(ops),
                "peers": [],
                "ops": ops,
            }
        )

    if not items:
        return False
    items.sort(
        key=lambda x: (
            x["today_count"] > 0,
            abs(x["today_net"] or 0),
            x["total_count"],
        ),
        reverse=True,
    )
    publish(root, day, "seats", {"items": items})
    return True


def complete_events(day, pages):
    ordered = sorted(pages, key=lambda x: x["pagination"]["page"])
    if not ordered:
        return None
    out = []
    for i, body in enumerate(ordered, 1):
        meta = body.get("pagination", {})
        if (
            body.get("trade_date") != day
            or meta.get("page") != i
            or meta.get("has_next") != (i < len(ordered))
        ):
            return None
        out.extend(body.get("item") or [])
    if any(b["pagination"].get("total") not in (None, len(out)) for b in ordered):
        return None
    return out


def auction(root, day, events, books, final, benchmark=None):
    old = existing(root, day, "auction")
    if old.get("final") and not final:
        return
    signals = old.get("events", []) if events is None or not final else []
    if events:
        seen = {(r["code"], r["time"], r["type"], r["amount"]) for r in signals}
        for x in events:
            sym = x.get("thscode")
            at = x.get("warn_timestamp")
            if not valid_symbol(sym) or not at:
                continue
            when = datetime.fromtimestamp(at / 1000, SH)
            if when.date().isoformat() != day:
                continue
            key = (sym[:6], at, x.get("warn_type"), x.get("bid_amount"))
            if not final and key in seen:
                continue
            seen.add(key)
            pct = x.get("bid_change_ratio")
            signals.append(
                {
                    "code": sym[:6],
                    "name": x.get("name"),
                    "time": at,
                    "type": x.get("warn_type"),
                    "label": x.get("warn_name") or x.get("warn_type"),
                    "amount": x.get("bid_amount"),
                    "pct": None if pct is None else pct * 100,
                    "price": x.get("bid_price"),
                    "previous": x.get("previous_amount"),
                }
            )
    rows = (
        {r["code"]: r for r in old.get("items", [])}
        if not final or old.get("final")
        else {}
    )
    for x in books:
        if not valid_symbol(x.get("thscode")):
            continue
        code = x["thscode"][:6]
        rows[code] = {
            "code": code,
            "name": x.get("name"),
            "price": x.get("auction_price"),
            "pct": x.get("auction_pct"),
            "amount": x.get("auction_amount"),
            "unmatched": x.get("auction_unmatched"),
            "ratio": x.get("auction_volume_ratio"),
            "turnover": x.get("auction_turnover_pct"),
            "observed": x.get("_observed"),
        }
    if final and not books and old.get("items") and not old.get("final"):
        # A page of late opportunities cannot certify a still provisional book.
        rows = {r["code"]: r for r in old["items"]}
    if not rows and not signals:
        return
    publish(
        root,
        day,
        "auction",
        {
            "items": list(rows.values()),
            "events": sorted(signals, key=lambda x: -x["time"]),
            "final": bool((final and books) or old.get("final")),
            "events_complete": (final and events is not None)
            or old.get("events_complete", False),
            "benchmark": benchmark or old.get("benchmark", []),
        },
    )


def sector_view(root, day, stocks):
    groups = {}
    for stock in stocks:
        if not valid_symbol(stock.get("thscode")):
            continue
        for x in stock.get("index_list", []):
            if not x.get("name") or not x.get("thscode"):
                continue
            g = groups.setdefault(
                (x["type"], x["thscode"]),
                {
                    "id": x["thscode"],
                    "name": x["name"],
                    "kind": x["type"],
                    "codes": set(),
                },
            )
            g["codes"].add(stock["thscode"][:6])
    if not groups:
        return
    for g in groups.values():
        g["codes"] = sorted(g["codes"])
    publish(root, day, "sectors", {"items": list(groups.values())})


def close_view(root, db, day):
    rows = db.execute(
        """WITH p AS (SELECT thscode,kind FROM pools WHERE trade_date=?),
      prev AS (SELECT thscode,close_price FROM bars WHERE trade_date=(select max(trade_date) from sessions where trade_date<?))
      SELECT left(b.thscode,6),coalesce(t.name,b.thscode),b.close_price,
      round(100*(b.close_price*(1+coalesce(a.new_shares,0))/(prev.close_price-coalesce(a.dividend,0)+coalesce(a.payment,0))-1),2),
      b.turnover,p.kind FROM bars b LEFT JOIN prev USING(thscode)
      LEFT JOIN tickers t USING(thscode) LEFT JOIN p USING(thscode)
      LEFT JOIN actions a ON a.thscode=b.thscode AND a.trade_date=b.trade_date
      WHERE b.trade_date=? AND b.volume>0""",
        [day, day, day],
    ).fetchall()
    if not rows:
        return
    publish(
        root,
        day,
        "pulse",
        {
            "items": [
                {
                    "code": c,
                    "name": n,
                    "price": x,
                    "pct": v,
                    "amount": m,
                    "up": k == "limit-up",
                    "broken": k == "limit-break",
                }
                for c, n, x, v, m, k in rows
            ]
        },
    )


def initial(db, root):
    """Read existing archives once. The weekend final snapshot was verified against 12/25 open prices."""
    boards = defaultdict(dict)
    for dt, raw in db.execute("select trade_date,detail from dragons").fetchall():
        boards[str(dt)]["all"] = json.loads(raw)
    events = defaultdict(list)
    books = []
    groups = []
    stats = {}
    for path in [
        "a-share/special-data/dragon-tiger-list",
        "a-share/special-data/auction-stock-opportunities",
        "a-share/auction/snapshot",
        "a-share-index/constituents/ths-index-list-by-stock",
        "a-share/auction/short-term-benchmark",
    ]:
        if path.endswith("dragon-tiger-list"):
            cur = db.execute(
                "select payload from source_files where path like ?",
                [f"extra/%/{path}/%"],
            )
        else:
            cur = db.execute(
                "select payload from source_files where starts_with(path,?)",
                [f"extra/{BATCH}/{path}/"],
            )
        while row := cur.fetchone():
            obj = json.loads(row[0])
            v = obj["data"]
            if path.endswith("dragon-tiger-list"):
                boards[v["trade_date"]][v["board_type"]] = v
            elif path.endswith("opportunities"):
                events[v["trade_date"]].append(v)
            elif path.endswith("snapshot") and v.get("data_status") == "final":
                books.extend(v["item"])
            elif path.endswith("benchmark"):
                stats[v["date"]] = v["item"]
            elif path.endswith("by-stock"):
                groups.extend(v["item"])
    seats_ctx = load_seat_archives(db)
    ret_idx = load_return_index(db, seats_ctx)
    for day, b in sorted(boards.items()):
        dragon(root, day, b, seats_ctx)
    seat_days = sorted(boards.keys(), reverse=True)[:SEAT_DAYS_LIMIT]
    seats_built = 0
    for day in reversed(seat_days):
        if seats_view(root, day, seats_ctx, ret_idx):
            seats_built += 1
    for day, pages in events.items():
        rows = complete_events(day, pages)
        if rows is not None:
            auction(
                root,
                day,
                rows,
                books if day == "2026-12-25" else [],
                True,
                stats.get(day),
            )
    sector_view(root, BATCH, groups)
    old = defaultdict(list)
    for dt, typ, sector, name, sym in db.execute(
        "select as_of,kind,sector,sector_name,thscode from sectors"
    ).fetchall():
        old[str(dt)].append(
            {
                "thscode": sym,
                "index_list": [{"type": typ, "thscode": sector, "name": name}],
            }
        )
    for day, records in old.items():
        sector_view(root, day, records)
    for (dt,) in db.execute(
        "select trade_date from sessions where trade_date>=(select min(as_of) from sectors)"
    ).fetchall():
        close_view(root, db, str(dt))
    print(
        "seeded",
        len(boards),
        "boards",
        seats_built,
        "seat days",
        len(events),
        "auction days",
        len(books),
        "final",
        len(groups),
        "stock mappings",
    )


def fetch_auction(a, root, day, selected, final):
    prior = existing(root, day, "auction")
    if prior.get("final") and prior.get("events_complete"):
        return
    codes = roster(a, "a-share") if final else selected
    if not codes:
        return
    books = []
    for group in chunks(codes, 100):
        batch = a.get(
            A + "auction/snapshot", stage="final" if final else "live", thscodes=group
        )
        if not batch or batch.get("data_status") not in (
            "live",
            "ready",
            "final",
            "real_time",
        ):
            continue
        if (
            final
            and batch.get("auction_phase") not in ("final", "closed")
            and batch.get("data_status") != "final"
        ):
            continue
        if (
            not batch.get("timestamp")
            or datetime.fromtimestamp(batch["timestamp"] / 1000, SH).date().isoformat()
            != day
        ):
            continue
        for x in batch["item"]:
            books.append(dict(x, _observed=stamp()))
    if final and {x.get("thscode") for x in books} != set(codes):
        print("incomplete final auction", len(books), len(codes))
        books = []
    pages = []
    for n in range(1, 301 if final else 4):
        b = a.get(S + "auction-stock-opportunities", date=day, page=n, size=20)
        if not b or b.get("trade_date") != day:
            break
        pages.append(b)
        if not b["pagination"].get("has_next"):
            break
    if final:
        events = complete_events(day, pages)
        base = a.get(A + "auction/short-term-benchmark", date=day)
        benchmark = base.get("item") if base and base.get("date") == day else None
    else:
        events = [x for b in pages for x in b["item"]]
        benchmark = None
    auction(root, day, events, books, final, benchmark)


def fetch_map(a, root, day):
    names = roster(a, "a-share")
    records = []
    for group in chunks(names, 100):
        b = a.get(I + "constituents/ths-index-list-by-stock", thscode=group)
        if not b:
            return False
        records.extend(b.get("item", []))
    if not records or {x["thscode"] for x in records} != set(names):
        return False
    sector_view(root, day, records)
    return True


def fetch_boards(a, root, day, seats_ctx=None):
    boards = {
        k: a.get(S + "dragon-tiger-list", date=day, board_type=k)
        for k in ("all", "org", "hot_money")
    }
    return dragon(root, day, boards, seats_ctx), boards


def fetch_seat_details(a, db, root, day, boards, followed_seats=()):
    """Collect buy5/sell5 departments and department history for listed stocks and followed seats."""
    current = existing(root, day, "dragon")
    symbols = sorted(
        {r["symbol"] for r in current.get("items") or [] if valid_symbol(r.get("symbol"))}
    )
    if not symbols:
        return False
    prior_ctx = load_seat_archives(db)
    classic_ids = set(prior_ctx["classic_ids"])
    active_seats = {
        s.strip()
        for s in followed_seats or ()
        if s and not s.startswith("hm:") and s.strip() != ORG_SEAT_ID
    }
    try:
        for sym in symbols:
            inst = a.get(S + "dragon-tiger-stock-institution", thscode=sym, date=day)
            if not isinstance(inst, dict):
                continue
            for it in inst.get("item") or []:
                for dep in (it.get("buy_departments") or []) + (
                    it.get("sell_departments") or []
                ):
                    did = dep.get("department_id")
                    if did and did != ORG_SEAT_ID:
                        active_seats.add(did)
        for did in sorted(active_seats):
            a.get(S + "dragon-tiger-department-history", department_id=did, page=1, size=30)
            if did not in classic_ids:
                a.get(S + "dragon-tiger-department-classic-record", department_id=did)
                classic_ids.add(did)
    except StopBatch as exc:
        print(day, "seat details partial", exc)

    seats_ctx = load_seat_archives(db)
    ret_idx = load_return_index(db, seats_ctx)
    if boards and any(boards.values()):
        dragon(root, day, boards, seats_ctx)
    seats_view(root, day, seats_ctx, ret_idx)
    return True


def run_job(root, job):
    day = job["day"]
    phase = job["phase"]
    now = datetime.now(SH)
    if (
        day != now.date().isoformat()
        or now.weekday() >= 5
        or phase not in ("live", "final", "close")
    ):
        return
    if phase == "live" and not "09:15" <= now.strftime("%H:%M") < "09:25":
        return
    if phase == "final" and now.strftime("%H:%M") < "09:25":
        return
    if phase == "close" and now.strftime("%H:%M") < "15:30":
        return
    with (ROOT / "update.lock").open("rb") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(day, phase, "history busy, skip this slot")
            return
        collect(root, day, phase, now, job.get("codes") or [], job.get("seats") or [])


def collect(root, day, phase, now, codes, followed_seats=()):
    """Collect one scheduled batch under the vault lock."""
    key = next(
        line.partition("=")[2].strip()
        for line in (VAULT / "config/runtime.cfg").read_text().splitlines()
        if line.startswith("HITHINK_API_KEY=")
    )
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        src = Source(tmp, key, interval=0.26)
        batch = day + "-" + now.strftime("%H%M%S")
        with duckdb.connect(str(DATABASE), config=CONFIG) as db:
            a = Archive(db, src, batch, 500, 2 * 1024**3)
            if phase != "close":
                fetch_auction(
                    a,
                    root,
                    day,
                    [x for x in codes if valid_symbol(x)],
                    phase == "final",
                )
                print(day, phase, dict(a.stats))
                return
            ok, boards = fetch_boards(a, root, day)
            if ok:
                # Use day-scoped batch so later close slots reuse completed seat requests.
                seat_arch = Archive(db, src, day, 700, 2 * 1024**3)
                fetch_seat_details(seat_arch, db, root, day, boards, followed_seats)
                print(day, "seats", dict(seat_arch.stats))
            if not (root / f"{day}.sectors.gz").exists():
                fetch_map(a, root, day)
            fetch_auction(a, root, day, [], True)
            print(day, phase, dict(a.stats))
        try:
            server_history.refresh(date.fromisoformat(day))
        except (ValueError, RuntimeError) as err:
            print(day, "closing data pending", type(err).__name__)
            return
        with duckdb.connect(str(DATABASE), config=CONFIG) as db:
            close_view(root, db, day)
            seats_ctx = load_seat_archives(db)
            ret_idx = load_return_index(db, seats_ctx)
            seats_view(root, day, seats_ctx, ret_idx)
            # The list and date archives use the same daily request keys on every pass.
            from server_archive import briefings, core, valuations

            a = Archive(db, src, day, 900, 2 * 1024**3)
            core(a, day)
            valuations(a, day)
            briefings(a, day)
            print(day, "archive", dict(a.stats))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", action="store_true")
    opts = parser.parse_args()
    os.umask(0o077)
    if not VAULT.is_mount() or not DATABASE.is_file():
        raise SystemExit("missing vault")
    if opts.seed:
        with duckdb.connect(str(DATABASE), read_only=True, config=CONFIG) as db:
            initial(db, OUT)
        return
    for path in sorted((OUT / "inbox").glob("*.job")):
        claim = OUT / "running"
        path.replace(claim)
        try:
            job = json.loads(claim.read_text())
            print("claimed", job["day"], job["phase"], flush=True)
            run_job(OUT, job)
        except StopBatch as exc:
            print("partial", exc)
        finally:
            claim.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
