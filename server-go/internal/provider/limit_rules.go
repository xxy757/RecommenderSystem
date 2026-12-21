package provider

import (
	"github.com/stockadvisor/server-go/internal/model"
)

// LimitThresholdPct forwards to the pure model rule.
func LimitThresholdPct(code, name string) float64 {
	return model.LimitThresholdPct(code, name)
}

// IsAtLimitUp forwards to the pure model rule.
func IsAtLimitUp(q model.StockQuote) bool {
	return model.IsAtLimitUp(q)
}

// IsAtLimitDown forwards to the pure model rule.
func IsAtLimitDown(q model.StockQuote) bool {
	return model.IsAtLimitDown(q)
}

// TouchedLimitUpButBroken forwards to the pure model rule.
func TouchedLimitUpButBroken(q model.StockQuote) bool {
	return model.TouchedLimitUpButBroken(q)
}

// MarketPrefix forwards to the pure model rule.
func MarketPrefix(code string) string {
	return model.MarketPrefix(code)
}

// EastMoneySecID builds EastMoney's secid ("1.600000" for SH, "0.000001" for SZ/BJ).
func EastMoneySecID(code string) string {
	if model.MarketPrefix(code) == "sh" {
		return "1." + code
	}
	return "0." + code
}

// Round2 forwards to the pure model rule.
func Round2(v float64) float64 {
	return model.Round2(v)
}
