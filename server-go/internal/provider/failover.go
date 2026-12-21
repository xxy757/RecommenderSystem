package provider

import (
	"context"
	"errors"
	"fmt"
	"strings"

	"github.com/stockadvisor/server-go/internal/model"
)

// FailoverMode controls how primary providers interact with the TDX backup.
type FailoverMode = string

const (
	// FailoverOff disables the TDX backup entirely.
	FailoverOff FailoverMode = "off"
	// FailoverAuto tries the primary source first and falls back to TDX on failure.
	FailoverAuto FailoverMode = "auto"
	// FailoverTDXOnly calls TDX directly for quotes/indices/ticks.
	FailoverTDXOnly FailoverMode = "tdx_only"
)

// NormalizeFailoverMode maps config/env values to a supported FailoverMode.
func NormalizeFailoverMode(mode string) FailoverMode {
	switch strings.ToLower(strings.TrimSpace(mode)) {
	case string(FailoverOff):
		return FailoverOff
	case string(FailoverTDXOnly):
		return FailoverTDXOnly
	case string(FailoverAuto):
		return FailoverAuto
	default:
		return FailoverAuto
	}
}

type detailHealthProvider interface {
	DetailHealths() []model.ProviderHealth
}

type singleHealthProvider interface {
	Health() model.ProviderHealth
}

func collectDetailHealths(primary any, backup *TDXProvider) []model.ProviderHealth {
	out := make([]model.ProviderHealth, 0, 4)
	if primary != nil {
		if dh, ok := primary.(detailHealthProvider); ok {
			details := dh.DetailHealths()
			if len(details) > 0 {
				out = append(out, details...)
			} else if hp, ok := primary.(singleHealthProvider); ok {
				out = append(out, hp.Health())
			}
		} else if hp, ok := primary.(singleHealthProvider); ok {
			out = append(out, hp.Health())
		}
	}
	if backup != nil {
		out = append(out, backup.Health())
	}
	return out
}

func combinedFailoverError(primaryName string, primaryErr error, backupName string, backupErr error) error {
	return fmt.Errorf("%s failed: %w; %s failover failed: %w", primaryName, primaryErr, backupName, backupErr)
}

var _ QuoteProvider = (*FailoverQuoteProvider)(nil)
var _ ChartDataProvider = (*FailoverQuoteProvider)(nil)

// FailoverQuoteProvider wraps a primary QuoteProvider and automatically falls
// back to TDXProvider for L1 + 5-level quotes and indices according to mode.
type FailoverQuoteProvider struct {
	primary QuoteProvider
	backup  *TDXProvider
	mode    FailoverMode
}

// NewFailoverQuoteProvider constructs a quote failover wrapper.
func NewFailoverQuoteProvider(primary QuoteProvider, backup *TDXProvider, mode FailoverMode) *FailoverQuoteProvider {
	return &FailoverQuoteProvider{
		primary: primary,
		backup:  backup,
		mode:    NormalizeFailoverMode(mode),
	}
}

func (f *FailoverQuoteProvider) Name() string {
	if f.primary != nil {
		return f.primary.Name()
	}
	if f.backup != nil {
		return f.backup.Name()
	}
	return "failover_quote"
}

func (f *FailoverQuoteProvider) Health() model.ProviderHealth {
	if f.primary != nil {
		return f.primary.Health()
	}
	if f.backup != nil {
		return f.backup.Health()
	}
	return model.ProviderHealth{Name: "failover_quote", Status: "idle"}
}

// DetailHealths exposes both primary and TDX health records.
func (f *FailoverQuoteProvider) DetailHealths() []model.ProviderHealth {
	return collectDetailHealths(f.primary, f.backup)
}

// FetchQuotes fetches 5-level quotes with mode
// controlled primary -> TDX failover.
func (f *FailoverQuoteProvider) FetchQuotes(ctx context.Context, codes []string) ([]model.StockQuote, error) {
	switch NormalizeFailoverMode(f.mode) {
	case FailoverOff:
		if f.primary == nil {
			return nil, errors.New("failover: primary quote provider not configured")
		}
		return f.primary.FetchQuotes(ctx, codes)
	case FailoverTDXOnly:
		if f.backup == nil {
			return nil, errors.New("failover: tdx backup provider not configured")
		}
		return f.backup.FetchQuotes(ctx, codes)
	default:
		if f.primary == nil {
			if f.backup == nil {
				return nil, errors.New("failover: no quote providers configured")
			}
			return f.backup.FetchQuotes(ctx, codes)
		}
		quotes, err := f.primary.FetchQuotes(ctx, codes)
		if err == nil && !(len(codes) > 0 && len(quotes) == 0) {
			return quotes, nil
		}
		if f.backup == nil {
			if err != nil {
				return nil, err
			}
			return quotes, nil
		}
		if err == nil {
			err = errors.New("primary returned empty quotes")
		}
		bquotes, berr := f.backup.FetchQuotes(ctx, codes)
		if berr != nil {
			return nil, combinedFailoverError(f.primary.Name(), err, f.backup.Name(), berr)
		}
		return bquotes, nil
	}
}

// FetchIndices fetches major indices with primary -> TDX failover.
func (f *FailoverQuoteProvider) FetchIndices(ctx context.Context) ([]model.IndexQuote, error) {
	switch NormalizeFailoverMode(f.mode) {
	case FailoverOff:
		if f.primary == nil {
			return nil, errors.New("failover: primary quote provider not configured")
		}
		return f.primary.FetchIndices(ctx)
	case FailoverTDXOnly:
		if f.backup == nil {
			return nil, errors.New("failover: tdx backup provider not configured")
		}
		return f.backup.FetchIndices(ctx)
	default:
		if f.primary == nil {
			if f.backup == nil {
				return nil, errors.New("failover: no quote providers configured")
			}
			return f.backup.FetchIndices(ctx)
		}
		indices, err := f.primary.FetchIndices(ctx)
		if err == nil && len(indices) > 0 {
			return indices, nil
		}
		if f.backup == nil {
			if err != nil {
				return nil, err
			}
			return indices, nil
		}
		if err == nil {
			err = errors.New("primary returned empty indices")
		}
		bindices, berr := f.backup.FetchIndices(ctx)
		if berr != nil {
			return nil, combinedFailoverError(f.primary.Name(), err, f.backup.Name(), berr)
		}
		return bindices, nil
	}
}

// FetchMinute fetches intraday minute points with mode-controlled primary -> TDX failover.
func (f *FailoverQuoteProvider) FetchMinute(ctx context.Context, code string) ([]model.MinutePoint, float64, string, string, error) {
	primaryChart, hasPrimary := f.primary.(ChartDataProvider)
	switch NormalizeFailoverMode(f.mode) {
	case FailoverOff:
		if !hasPrimary {
			return nil, 0, "", "", errors.New("failover: primary chart provider not configured")
		}
		return primaryChart.FetchMinute(ctx, code)
	case FailoverTDXOnly:
		if f.backup == nil {
			return nil, 0, "", "", errors.New("failover: tdx backup provider not configured")
		}
		return f.backup.FetchMinute(ctx, code)
	default:
		if !hasPrimary {
			if f.backup == nil {
				return nil, 0, "", "", errors.New("failover: no chart providers configured")
			}
			return f.backup.FetchMinute(ctx, code)
		}
		points, preClose, tradeDate, source, err := primaryChart.FetchMinute(ctx, code)
		if err == nil && len(points) > 0 {
			return points, preClose, tradeDate, source, nil
		}
		if f.backup == nil {
			if err != nil {
				return nil, 0, "", "", err
			}
			return points, preClose, tradeDate, source, nil
		}
		if err == nil {
			err = errors.New("primary returned empty minute points")
		}
		bpoints, bpreClose, btradeDate, bsource, berr := f.backup.FetchMinute(ctx, code)
		if berr != nil {
			return nil, 0, "", "", combinedFailoverError(f.Name(), err, f.backup.Name(), berr)
		}
		return bpoints, bpreClose, btradeDate, bsource, nil
	}
}

// FetchDailyKline fetches daily K-lines with mode-controlled primary -> TDX failover.
func (f *FailoverQuoteProvider) FetchDailyKline(ctx context.Context, code string, days int, adjust string) ([]model.KlineBar, string, error) {
	primaryChart, hasPrimary := f.primary.(ChartDataProvider)
	switch NormalizeFailoverMode(f.mode) {
	case FailoverOff:
		if !hasPrimary {
			return nil, "", errors.New("failover: primary chart provider not configured")
		}
		return primaryChart.FetchDailyKline(ctx, code, days, adjust)
	case FailoverTDXOnly:
		if f.backup == nil {
			return nil, "", errors.New("failover: tdx backup provider not configured")
		}
		return f.backup.FetchDailyKline(ctx, code, days, adjust)
	default:
		if !hasPrimary {
			if f.backup == nil {
				return nil, "", errors.New("failover: no chart providers configured")
			}
			return f.backup.FetchDailyKline(ctx, code, days, adjust)
		}
		bars, source, err := primaryChart.FetchDailyKline(ctx, code, days, adjust)
		if err == nil && len(bars) > 0 {
			return bars, source, nil
		}
		if f.backup == nil {
			if err != nil {
				return nil, "", err
			}
			return bars, source, nil
		}
		if err == nil {
			err = errors.New("primary returned empty daily klines")
		}
		bars, bsource, berr := f.backup.FetchDailyKline(ctx, code, days, adjust)
		if berr != nil {
			return nil, "", combinedFailoverError(f.Name(), err, f.backup.Name(), berr)
		}
		return bars, bsource, nil
	}
}

var _ HubDataProvider = (*FailoverHubProvider)(nil)

// FailoverHubProvider wraps a primary HubDataProvider and adds TDX backup for
// intraday focus ticks. Other hub methods always delegate to the primary.
type FailoverHubProvider struct {
	primary HubDataProvider
	backup  *TDXProvider
	mode    FailoverMode
}

// NewFailoverHubProvider constructs a hub failover wrapper.
func NewFailoverHubProvider(primary HubDataProvider, backup *TDXProvider, mode FailoverMode) *FailoverHubProvider {
	return &FailoverHubProvider{
		primary: primary,
		backup:  backup,
		mode:    NormalizeFailoverMode(mode),
	}
}

func (f *FailoverHubProvider) Name() string {
	if f.primary != nil {
		return f.primary.Name()
	}
	if f.backup != nil {
		return f.backup.Name()
	}
	return "failover_hub"
}

func (f *FailoverHubProvider) Health() model.ProviderHealth {
	if f.primary != nil {
		return f.primary.Health()
	}
	if f.backup != nil {
		return f.backup.Health()
	}
	return model.ProviderHealth{Name: "failover_hub", Status: "idle"}
}

// DetailHealths exposes primary hub (or its detail breakers) plus TDX health.
func (f *FailoverHubProvider) DetailHealths() []model.ProviderHealth {
	return collectDetailHealths(f.primary, f.backup)
}

func (f *FailoverHubProvider) FetchUniverse(ctx context.Context) ([]model.UniverseStock, error) {
	if f.primary == nil {
		return nil, errors.New("failover: primary hub provider not configured")
	}
	return f.primary.FetchUniverse(ctx)
}

func (f *FailoverHubProvider) FetchSectors(ctx context.Context, kind model.SectorKind) ([]model.SectorInfo, error) {
	if f.primary == nil {
		return nil, errors.New("failover: primary hub provider not configured")
	}
	return f.primary.FetchSectors(ctx, kind)
}

func (f *FailoverHubProvider) FetchSectorConstituents(ctx context.Context, sectorCode string) ([]string, error) {
	if f.primary == nil {
		return nil, errors.New("failover: primary hub provider not configured")
	}
	return f.primary.FetchSectorConstituents(ctx, sectorCode)
}

func (f *FailoverHubProvider) FetchLimitPool(ctx context.Context, tradeDate string, poolType model.PoolType) ([]model.LimitPoolItem, error) {
	if f.primary == nil {
		return nil, errors.New("failover: primary hub provider not configured")
	}
	return f.primary.FetchLimitPool(ctx, tradeDate, poolType)
}

func (f *FailoverHubProvider) FetchIntradayAlerts(ctx context.Context, limit int) ([]model.AlertEvent, error) {
	if f.primary == nil {
		return nil, errors.New("failover: primary hub provider not configured")
	}
	return f.primary.FetchIntradayAlerts(ctx, limit)
}

// FetchStockTicks retrieves intraday focus ticks with mode-controlled TDX failover.
func (f *FailoverHubProvider) FetchStockTicks(ctx context.Context, code string, tradeDate string, limit int, largeThreshold float64) ([]model.FocusTick, error) {
	switch NormalizeFailoverMode(f.mode) {
	case FailoverOff:
		if f.primary == nil {
			return nil, errors.New("failover: primary hub provider not configured")
		}
		return f.primary.FetchStockTicks(ctx, code, tradeDate, limit, largeThreshold)
	case FailoverTDXOnly:
		if f.backup == nil {
			return nil, errors.New("failover: tdx backup provider not configured")
		}
		return f.backup.FetchStockTicks(ctx, code, tradeDate, limit, largeThreshold)
	default:
		if f.primary == nil {
			if f.backup == nil {
				return nil, errors.New("failover: no hub providers configured")
			}
			return f.backup.FetchStockTicks(ctx, code, tradeDate, limit, largeThreshold)
		}
		ticks, err := f.primary.FetchStockTicks(ctx, code, tradeDate, limit, largeThreshold)
		if err == nil {
			return ticks, nil
		}
		if f.backup == nil {
			return nil, err
		}
		bticks, berr := f.backup.FetchStockTicks(ctx, code, tradeDate, limit, largeThreshold)
		if berr != nil {
			return nil, combinedFailoverError(f.primary.Name(), err, f.backup.Name(), berr)
		}
		return bticks, nil
	}
}
