package provider

import (
	"testing"

	"github.com/stockadvisor/server-go/internal/model"
)

func TestLimitRulesAcrossBoards(t *testing.T) {
	// Main board +10%
	mainUp := model.StockQuote{Code: "600519", Name: "贵州茅台", Price: 11.00, PreClose: 10.00, PctChange: 10.0, LimitUpPrice: 11.00, LimitDownPrice: 9.00}
	if !IsAtLimitUp(mainUp) || IsAtLimitDown(mainUp) {
		t.Errorf("expected main board stock to be at limit up")
	}

	// ChiNext +15% is NOT limit up (threshold 20%)
	gem15 := model.StockQuote{Code: "300750", Name: "宁德时代", Price: 11.50, PreClose: 10.00, PctChange: 15.0}
	if IsAtLimitUp(gem15) {
		t.Errorf("300xxx at +15%% must not be classified as limit up")
	}
	// ChiNext -15% is NOT limit down!
	gemDown15 := model.StockQuote{Code: "300750", Name: "宁德时代", Price: 8.50, PreClose: 10.00, PctChange: -15.0}
	if IsAtLimitDown(gemDown15) {
		t.Errorf("300xxx at -15%% must not be classified as limit down")
	}

	// ST -5% IS limit down
	stDown := model.StockQuote{Code: "000004", Name: "*ST国华", Price: 9.50, PreClose: 10.00, PctChange: -5.0}
	if !IsAtLimitDown(stDown) {
		t.Errorf("ST stock at -5%% must be classified as limit down")
	}

	// Broken limit-up detection
	broken := model.StockQuote{Code: "603838", Name: "四通股份", Price: 14.21, High: 15.57, PreClose: 14.15, LimitUpPrice: 15.57}
	if !TouchedLimitUpButBroken(broken) {
		t.Errorf("expected stock with high == limit_up_price and price < limit_up_price to be broken")
	}
}
