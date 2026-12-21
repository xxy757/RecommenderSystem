-- 已收盘且触板回看窗口齐全。先固定查数日，再计算条件。
WITH candidates AS (
  SELECT m.trade_date, m.ticker, m.reason, m.remaining, r.pct5, r.pct10
  FROM members m
  JOIN replay d USING (trade_date)
  JOIN returns r ON r.trade_date=m.trade_date AND split_part(r.thscode,'.',1)=m.ticker
  WHERE d.pool_window AND m.trade_date=DATE '2026-12-18'
)
SELECT * FROM candidates
WHERE pct5 >= 20 - 1e-9
ORDER BY pct5 DESC, ticker;
