"""Cross-language golden indicator tests (XUE-26)."""

import json
from pathlib import Path

import duckdb

import history_build
from app.indicators import rolling, sentiment

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "indicator_golden.json"


def load_fixture():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _to_builtin(value):
    if isinstance(value, dict):
        return {str(k): _to_builtin(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_builtin(v) for v in value]
    return value


def test_golden_sentiment_cases_v1_v2():
    fixture = load_fixture()
    assert fixture["sentiment_cases"], "golden fixture must contain sentiment cases"
    for case in fixture["sentiment_cases"]:
        for version, expected_key in (
            (sentiment.VERSION_SENTIMENT_V1, "expected_v1"),
            (sentiment.VERSION_SENTIMENT_V2, "expected_v2"),
        ):
            got = sentiment.compute_sentiment(case["inputs"], version)
            expected = case[expected_key]
            for key, value in expected.items():
                assert got.get(key) == value, f"{case['id']} {version} {key}: {got.get(key)!r} != {value!r}"


def test_golden_stage_boundaries_and_st_names():
    fixture = load_fixture()
    for row in fixture["stage_boundaries"]:
        assert sentiment.classify_stage(row["score"]) == (row["stage"], row["stage_label"])
    for row in fixture["st_name_cases"]:
        assert sentiment.is_st_stock(row["name"]) is row["is_st"]


def test_golden_st_scope_overview():
    fixture = load_fixture()
    case = fixture["st_scope_case"]
    for scope, expected_key in (
        (sentiment.ST_SCOPE_INCLUDE, "expected_include_st"),
        (sentiment.ST_SCOPE_EXCLUDE, "expected_exclude_st"),
    ):
        got = sentiment.build_overview(case["overview_inputs"], sentiment.VERSION_SENTIMENT_V2, st_scope=scope)
        expected = case[expected_key]
        for key, value in expected.items():
            assert got.get(key) == value, f"{scope} {key}: {got.get(key)!r} != {value!r}"


def test_golden_rolling_rules_default_and_nondefault():
    fixture = load_fixture()
    case = fixture["rolling_case"]
    for rule_case in case["rules"]:
        rules = rolling.FocusRules(
            hold_days=rule_case["hold_days"],
            gains=tuple((int(d), float(p)) for d, p in rule_case["gains"]),
            rule_version=rule_case["rule_version"],
        )
        got = rolling.evaluate_rolling(
            case["trade_date"],
            rules,
            case["trading_days"],
            case["signals"],
            case["bars"],
            case["adjustments"],
        )
        got_builtin = _to_builtin(got)
        assert got_builtin == rule_case["expected"], (rule_case["id"], got_builtin)
    # 22% five-day gain: included in default (20%), excluded from non-default (25%).
    default, nondefault = case["rules"]
    assert "000001" in default["expected"]
    assert "000001" not in nondefault["expected"]


def test_backfill_daily_sentiment_disclosure_no_intraday_fabrication():
    fixture = load_fixture()
    by_id = {case["id"]: case for case in fixture["sentiment_cases"]}
    daily_inputs = [
        by_id["true_zero"]["inputs"],
        by_id["partial_missing_prev_zt"]["inputs"],
        by_id["all_missing"]["inputs"],
        {
            "trade_date": "2026-12-05",
            "overview_inputs": fixture["st_scope_case"]["overview_inputs"],
        },
    ]
    result = sentiment.backfill_daily_sentiment(daily_inputs)
    assert result["total_days"] == 4
    assert result["calculable_days"] == 2  # true-zero + complete ST-scope overview
    assert result["partial_days"] == 1  # missing prev-ZT only
    assert result["missing_days"] == 1  # all missing
    assert result["intraday_reconstructible"] is False
    assert "intraday" in result["note"].lower()
    assert all("time_label" not in row or "points" not in row for row in result["rows"])
    rows = {row["trade_date"]: row for row in result["rows"]}
    assert rows["2026-12-02"]["sentiment_score"] == 0.0
    assert rows["2026-12-02"]["sentiment_stage"] == "freezing"
    assert rows["2026-12-03"]["sentiment_score"] is None
    assert rows["2026-12-03"]["sentiment_missing_reasons"] == ["prev_zt_missing"]
    assert rows["2026-12-01"]["sentiment_score"] is None
    assert rows["2026-12-01"]["sentiment_stage"] == "unavailable"


def test_history_build_sentiment_backfill_parity():
    fixture = load_fixture()
    by_id = {case["id"]: case for case in fixture["sentiment_cases"]}
    inputs = [
        by_id["true_zero"]["inputs"],
        by_id["partial_missing_prev_zt"]["inputs"],
        by_id["all_missing"]["inputs"],
        {
            "trade_date": "2026-12-05",
            "overview_inputs": fixture["st_scope_case"]["overview_inputs"],
        },
    ]
    app_result = sentiment.backfill_daily_sentiment(inputs)
    hist_result = history_build.compute_daily_sentiment_rows(inputs)
    assert history_build.backfill_daily_sentiment is history_build.compute_daily_sentiment_rows
    assert {k: hist_result[k] for k in ("total_days", "calculable_days", "partial_days", "missing_days", "intraday_reconstructible")} == {
        k: app_result[k] for k in ("total_days", "calculable_days", "partial_days", "missing_days", "intraday_reconstructible")
    }
    assert hist_result["intraday_reconstructible"] is False
    for app_row, hist_row in zip(app_result["rows"], hist_result["rows"]):
        for key in (
            "trade_date",
            "formula_version",
            "sentiment_score",
            "sentiment_stage",
            "sentiment_stage_label",
            "sentiment_quality",
            "sentiment_st_scope",
            "snapshot_id",
            "sentiment_components",
            "sentiment_missing_reasons",
        ):
            assert app_row.get(key) == hist_row.get(key), (key, app_row.get(key), hist_row.get(key))
    # Forced exclude_st scope must also match exactly across both implementations.
    scope_inputs = [
        {
            "trade_date": "2026-12-05",
            "overview_inputs": fixture["st_scope_case"]["overview_inputs"],
        }
    ]
    app_ex = sentiment.backfill_daily_sentiment(scope_inputs, st_scope="exclude_st")
    hist_ex = history_build.compute_daily_sentiment_rows(scope_inputs, st_scope="exclude_st")
    assert app_ex["rows"][0]["sentiment_score"] == 78.9
    assert hist_ex["rows"][0] == app_ex["rows"][0] or (
        hist_ex["rows"][0]["sentiment_score"] == app_ex["rows"][0]["sentiment_score"]
        and hist_ex["rows"][0]["sentiment_components"] == app_ex["rows"][0]["sentiment_components"]
        and hist_ex["rows"][0]["sentiment_st_scope"] == "exclude_st"
    )


def test_rules_from_env_and_resolver_parity():
    env = {
        "HUB_FOCUS_DAYS": "7",
        "HUB_SHORT_DAYS": "5",
        "HUB_SHORT_GAIN_PCT": "25",
        "HUB_LONG_DAYS": "10",
        "HUB_LONG_GAIN_PCT": "35",
    }
    rules = rolling.rules_from_env(env)
    assert rules == rolling.FocusRules(hold_days=7, gains=((5, 25.0), (10, 35.0)), rule_version="focus.rolling.v1")
    history_rules = history_build.resolve_focus_rules(environ=env)
    assert tuple(history_rules) == (7, 5, 25.0, 10, 35.0)
    default_rules = history_build.resolve_focus_rules({}, environ={})
    assert tuple(default_rules) == (10, 5, 20.0, 10, 30.0)
    override = history_build.resolve_focus_rules(environ={}, hold_days=7, short_gain=25.0, long_gain=35.0)
    assert tuple(override) == (7, 5, 25.0, 10, 35.0)


def _history_db_from_golden(case):
    db = duckdb.connect()
    db.execute("CREATE TABLE sessions(trade_date DATE, n INTEGER)")
    db.execute("CREATE TABLE bars(trade_date DATE, thscode VARCHAR, close_price DOUBLE)")
    db.execute("CREATE TABLE actions(trade_date DATE, thscode VARCHAR, dividend DOUBLE, new_shares DOUBLE, payment DOUBLE)")
    db.execute("CREATE TABLE pools(trade_date DATE, kind VARCHAR, thscode VARCHAR, detail JSON)")
    db.execute("CREATE TABLE coverage(trade_date DATE, kind VARCHAR)")
    sessions = {day: idx + 1 for idx, day in enumerate(case["trading_days"])}
    for day, n in sessions.items():
        db.execute("INSERT INTO sessions VALUES (?, ?)", [day, n])
        for kind in ("limit-up", "limit-break"):
            db.execute("INSERT INTO coverage VALUES (?, ?)", [day, kind])
    for bar in case["bars"]:
        thscode = bar["code"] + (".SZ" if not bar["code"].startswith("6") else ".SH")
        db.execute("INSERT INTO bars VALUES (?, ?, ?)", [bar["trade_date"], thscode, bar["close_price"]])
    for adj in case["adjustments"]:
        thscode = adj["code"] + (".SZ" if not adj["code"].startswith("6") else ".SH")
        db.execute(
            "INSERT INTO actions VALUES (?, ?, ?, ?, ?)",
            [adj["trade_date"], thscode, adj["dividend"], adj["new_shares"], adj["payment"]],
        )
    for sig in case["signals"]:
        kind = "limit-up" if sig["reason"] == "limit_up" else sig["reason"]
        thscode = sig["code"] + (".SZ" if not sig["code"].startswith("6") else ".SH")
        db.execute(
            "INSERT INTO pools VALUES (?, ?, ?, ?)",
            [sig["trade_date"], kind, thscode, json.dumps({"ticker": sig["code"]})],
        )
    return db, sessions[case["trade_date"]]


def test_history_build_replay_nondefault_config_parity():
    fixture = load_fixture()
    case = fixture["rolling_case"]
    for rule_case, kwargs in (
        (case["rules"][0], {}),
        (case["rules"][1], {"hold_days": 7, "short_gain": 25.0, "long_gain": 35.0}),
    ):
        db, trade_n = _history_db_from_golden(case)
        history_build.replay(db, **kwargs)
        rows = db.execute(
            "SELECT ticker, last_trigger_date, reason FROM members WHERE n = ? ORDER BY ticker",
            [trade_n],
        ).fetchall()
        expected = rule_case["expected"]
        got = {ticker: (str(last), reason) for ticker, last, reason in rows}
        assert got == {
            code: (window["last_trigger_date"], window["trigger_reason"])
            for code, window in expected.items()
        }, (rule_case["id"], got)
