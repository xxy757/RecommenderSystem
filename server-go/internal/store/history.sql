CREATE TABLE IF NOT EXISTS hub_daily_bars (
    trade_date TEXT NOT NULL, stock_code TEXT NOT NULL, open_price REAL, high_price REAL,
    low_price REAL, close_price REAL NOT NULL, volume_shares INTEGER, amount_yuan REAL,
    PRIMARY KEY(trade_date,stock_code)
);
CREATE TABLE IF NOT EXISTS hub_focus_signals (
    trade_date TEXT NOT NULL, stock_code TEXT NOT NULL, reason TEXT NOT NULL,
    PRIMARY KEY(trade_date,stock_code)
);
CREATE TABLE IF NOT EXISTS hub_adjustments (
    trade_date TEXT NOT NULL, stock_code TEXT NOT NULL,
    dividend REAL NOT NULL, new_shares REAL NOT NULL, payment REAL NOT NULL,
    PRIMARY KEY(trade_date,stock_code)
);
