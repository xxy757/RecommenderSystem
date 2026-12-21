package provider

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"time"
)

// HiThink supplies the A-share roster only. It does not supply capital flow.
type HiThink struct {
	Key     string
	BaseURL string
}

func (h HiThink) FetchUniverse(ctx context.Context) ([]UniverseStock, error) {
	base := h.BaseURL
	if base == "" {
		base = "https://fuyao.aicubes.cn"
	}
	var stocks []UniverseStock
	for offset := 0; ; offset += 10000 {
		req, err := http.NewRequestWithContext(ctx, http.MethodGet, fmt.Sprintf("%s/api/meta/tickers/list?asset_type=a-share&limit=10000&offset=%d", base, offset), nil)
		if err != nil {
			return nil, err
		}
		req.Header.Set("X-api-key", h.Key)
		resp, err := (&http.Client{Timeout: 15 * time.Second}).Do(req)
		if err != nil {
			return nil, err
		}
		var r struct {
			Code *int
			Data struct {
				Item []struct{ Ticker, Name string }
			}
		}
		err = json.NewDecoder(resp.Body).Decode(&r)
		resp.Body.Close()
		if err != nil || resp.StatusCode != 200 || r.Code == nil || *r.Code != 0 || r.Data.Item == nil {
			return nil, fmt.Errorf("HiThink ticker query failed (HTTP %d)", resp.StatusCode)
		}
		for _, v := range r.Data.Item {
			if len(v.Ticker) != 6 {
				return nil, fmt.Errorf("invalid ticker in HiThink roster")
			}
			stocks = append(stocks, UniverseStock{Code: v.Ticker, Name: v.Name, Market: MarketPrefix(v.Ticker)})
		}
		if len(r.Data.Item) < 10000 {
			break
		}
	}
	if len(stocks) == 0 {
		return nil, fmt.Errorf("empty HiThink roster")
	}
	return stocks, nil
}
