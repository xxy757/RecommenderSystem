package model

// MinutePoint is one intraday minute bar (price + cumulative VWAP + per-minute volume/amount).
type MinutePoint struct {
	Time       string  `json:"time"` // "HH:MM"
	Price      float64 `json:"price"`
	AvgPrice   float64 `json:"avg_price"`       // cumulative VWAP (0 during unmatched virtual call auction)
	VolumeLots int64   `json:"volume_lots"`     // per-minute delta lots (手)
	AmountYuan float64 `json:"amount_yuan"`     // per-minute delta yuan (元)
	Phase      string  `json:"phase,omitempty"` // "open_auction" | "continuous" | "close_auction"
}

// MinutePhase classifies an A-share HH:MM timestamp into call auction vs continuous trading.
func MinutePhase(hhmm string) string {
	switch {
	case hhmm >= "09:15" && hhmm <= "09:29":
		return "open_auction"
	case hhmm >= "14:57" && hhmm <= "15:00":
		return "close_auction"
	default:
		return "continuous"
	}
}

// IntradayMinuteResp is the GET /api/v1/market/minute/{code} response payload.
type IntradayMinuteResp struct {
	Code          string        `json:"code"`
	Market        string        `json:"market"`
	Name          string        `json:"name"`
	TradeDate     string        `json:"trade_date"`
	PreClose      float64       `json:"pre_close"`
	Mode          string        `json:"mode"` // "live" | "replay"
	Source        string        `json:"source,omitempty"`
	Available     bool          `json:"available"`
	Points        []MinutePoint `json:"points"`
	MissingReason string        `json:"missing_reason,omitempty"`
}

// KlineBar is one daily K-line bar.
type KlineBar struct {
	TradeDate  string  `json:"trade_date"` // "YYYY-MM-DD"
	Open       float64 `json:"open"`
	High       float64 `json:"high"`
	Low        float64 `json:"low"`
	Close      float64 `json:"close"`
	VolumeLots int64   `json:"volume_lots"` // 手
	AmountYuan float64 `json:"amount_yuan"` // 元 (0 if unavailable)
	PctChange  float64 `json:"pct_change"`  // % vs previous bar close
}

// DailyKlineResp is the GET /api/v1/market/kline/{code} response payload.
type DailyKlineResp struct {
	Code          string     `json:"code"`
	Market        string     `json:"market"`
	Name          string     `json:"name"`
	Adjust        string     `json:"adjust"`     // "qfq" | "none"
	AsOfDate      string     `json:"as_of_date"` // "YYYY-MM-DD"
	Mode          string     `json:"mode"`       // "live" | "replay"
	Source        string     `json:"source,omitempty"`
	Bars          []KlineBar `json:"bars"`
	MissingReason string     `json:"missing_reason,omitempty"`
}
