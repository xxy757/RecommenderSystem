package provider

import (
	"math"
	"strings"

	"github.com/stockadvisor/server-go/internal/model"
)

// LimitThresholdPct returns the exact A-share limit-up / limit-down percentage threshold
// (with a tiny rounding tolerance) for a stock based on its board and ST status.
// Fixes the legacy hardcoded ±9.8% / -9.9% bug across ST, ChiNext, STAR, and BSE.
func LimitThresholdPct(code, name string) float64 {
	upper := strings.ToUpper(strings.TrimSpace(name))
	if strings.HasPrefix(upper, "ST") ||
		strings.HasPrefix(upper, "*ST") ||
		strings.HasPrefix(upper, "SST") ||
		strings.HasPrefix(upper, "S*ST") {
		return 4.8
	}

	c := strings.TrimSpace(code)
	if strings.HasPrefix(c, "300") || strings.HasPrefix(c, "301") ||
		strings.HasPrefix(c, "688") || strings.HasPrefix(c, "689") {
		return 19.6
	}
	if strings.HasPrefix(c, "8") || strings.HasPrefix(c, "4") || strings.HasPrefix(c, "92") {
		return 29.4
	}
	return 9.8
}

// IsAtLimitUp checks whether a stock quote is currently at its limit-up price.
// Prefers the exchange-provided LimitUpPrice when available; falls back to board threshold.
func IsAtLimitUp(q model.StockQuote) bool {
	if q.Price <= 0 {
		return false
	}
	if q.LimitUpPrice > 0 {
		return q.Price >= q.LimitUpPrice-0.005
	}
	return q.PctChange >= LimitThresholdPct(q.Code, q.Name)
}

// IsAtLimitDown checks whether a stock quote is currently at its limit-down price.
func IsAtLimitDown(q model.StockQuote) bool {
	if q.Price <= 0 {
		return false
	}
	if q.LimitDownPrice > 0 {
		return q.Price <= q.LimitDownPrice+0.005
	}
	return q.PctChange <= -LimitThresholdPct(q.Code, q.Name)
}

// TouchedLimitUpButBroken detects a stock whose intraday High reached limit-up
// while its current Price fell below limit-up.
func TouchedLimitUpButBroken(q model.StockQuote) bool {
	if q.Price <= 0 || q.High <= 0 || q.PreClose <= 0 {
		return false
	}
	if IsAtLimitUp(q) {
		return false
	}
	if q.LimitUpPrice > 0 {
		return q.High >= q.LimitUpPrice-0.005
	}
	highPct := (q.High - q.PreClose) / q.PreClose * 100
	return highPct >= LimitThresholdPct(q.Code, q.Name)
}

// MarketPrefix maps a 6-digit A-share code to its exchange prefix ("sh", "sz", "bj").
func MarketPrefix(code string) string {
	c := strings.TrimSpace(code)
	if strings.HasPrefix(c, "6") || strings.HasPrefix(c, "900") {
		return "sh"
	}
	if strings.HasPrefix(c, "8") || strings.HasPrefix(c, "4") || strings.HasPrefix(c, "92") {
		return "bj"
	}
	return "sz"
}

// EastMoneySecID builds EastMoney's secid ("1.600000" for SH, "0.000001" for SZ/BJ).
func EastMoneySecID(code string) string {
	if MarketPrefix(code) == "sh" {
		return "1." + code
	}
	return "0." + code
}

// Round2 rounds a float to 2 decimal places.
func Round2(v float64) float64 {
	return math.Round(v*100) / 100
}
