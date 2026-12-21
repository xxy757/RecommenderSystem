package provider

import (
	"bytes"
	"compress/zlib"
	"encoding/binary"
	"fmt"
	"io"
	"math"
	"sort"
	"strconv"
	"strings"
	"time"

	"golang.org/x/text/encoding/simplifiedchinese"

	"github.com/stockadvisor/server-go/internal/model"
)

const (
	// TDXMarketSZ is Shenzhen (market byte 0).
	TDXMarketSZ = 0
	// TDXMarketSH is Shanghai (market byte 1).
	TDXMarketSH = 1
	// TDXMarketBJ is Beijing; not supported by the HQ quote server list.
	TDXMarketBJ = 2

	// TDXResponseHeaderLen is the fixed binary response header length (0x10).
	TDXResponseHeaderLen = 16
	tdxVarIntMaxBytes    = 10
)

// TDXSecurity identifies one market + 6-digit code pair in the TDX protocol.
type TDXSecurity struct {
	Market int
	Code   string
}

// tdxSetupPackets is the modern TDX HQ session setup frame (cmd 0x000d, Control=0x01).
var tdxSetupPackets = [][]byte{
	{0x0c, 0x01, 0x00, 0x00, 0x00, 0x01, 0x03, 0x00, 0x03, 0x00, 0x0d, 0x00, 0x01},
}

// TDXSetupPackets returns copies of the three standard TDX session setup frames.
func TDXSetupPackets() [][]byte {
	out := make([][]byte, len(tdxSetupPackets))
	for i, p := range tdxSetupPackets {
		out[i] = append([]byte(nil), p...)
	}
	return out
}

// ParseResponseHeader extracts zipSize and unzipSize from the 16-byte TDX header.
func ParseResponseHeader(header []byte) (zipSize, unzipSize int, err error) {
	if len(header) < TDXResponseHeaderLen {
		return 0, 0, fmt.Errorf("tdx: short response header (%d bytes)", len(header))
	}
	zipSize = int(binary.LittleEndian.Uint16(header[12:14]))
	unzipSize = int(binary.LittleEndian.Uint16(header[14:16]))
	return zipSize, unzipSize, nil
}

// DecodeResponseBody zlib-decompresses a TDX response body when zipSize != unzipSize.
func DecodeResponseBody(body []byte, zipSize, unzipSize int) ([]byte, error) {
	if len(body) != zipSize {
		return nil, fmt.Errorf("tdx: body size %d != header zipSize %d", len(body), zipSize)
	}
	if zipSize != unzipSize {
		zr, err := zlib.NewReader(bytes.NewReader(body))
		if err != nil {
			return nil, fmt.Errorf("tdx: zlib header: %w", err)
		}
		defer zr.Close()
		plain, err := io.ReadAll(io.LimitReader(zr, int64(unzipSize)+1))
		if err != nil {
			return nil, fmt.Errorf("tdx: zlib body: %w", err)
		}
		if len(plain) != unzipSize {
			return nil, fmt.Errorf("tdx: unzipped size %d != header unzipSize %d", len(plain), unzipSize)
		}
		return plain, nil
	}
	return body, nil
}

// EncodeResponseFrame builds a complete TDX response frame (16-byte header + body),
// optionally compressed with zlib. It is used by local mock servers in tests.
func EncodeResponseFrame(plain []byte, compress bool) ([]byte, error) {
	body := plain
	zipSize := len(plain)
	unzipSize := len(plain)
	if compress {
		var buf bytes.Buffer
		zw := zlib.NewWriter(&buf)
		if _, err := zw.Write(plain); err != nil {
			return nil, err
		}
		if err := zw.Close(); err != nil {
			return nil, err
		}
		body = buf.Bytes()
		zipSize = len(body)
		unzipSize = len(plain)
		if zipSize == unzipSize {
			// Ensure the size mismatch triggers decompression even in pathological cases.
			zipSize = len(body)
		}
	}
	if zipSize > 0xffff || unzipSize > 0xffff {
		return nil, fmt.Errorf("tdx: response too large zip=%d unzip=%d", zipSize, unzipSize)
	}
	out := make([]byte, TDXResponseHeaderLen+len(body))
	binary.LittleEndian.PutUint32(out[0:4], 0x0001000c)
	binary.LittleEndian.PutUint16(out[12:14], uint16(zipSize))
	binary.LittleEndian.PutUint16(out[14:16], uint16(unzipSize))
	copy(out[TDXResponseHeaderLen:], body)
	return out, nil
}

// ReadVarInt decodes one TDX signed variable-length integer (get_price) at pos.
func ReadVarInt(data []byte, pos int) (value int64, next int, err error) {
	if pos < 0 || pos >= len(data) {
		return 0, pos, fmt.Errorf("tdx: varint out of range at %d", pos)
	}
	b := data[pos]
	v := int64(b & 0x3f)
	negative := b&0x40 != 0
	shift := uint(6)
	if b&0x80 != 0 {
		for {
			pos++
			if pos >= len(data) {
				return 0, pos, fmt.Errorf("tdx: truncated varint at %d", pos)
			}
			if shift >= 63 {
				return 0, pos, fmt.Errorf("tdx: varint overflow at %d", pos)
			}
			b = data[pos]
			v += int64(b&0x7f) << shift
			shift += 7
			if b&0x80 == 0 {
				break
			}
		}
	}
	pos++
	if negative {
		v = -v
	}
	return v, pos, nil
}

// AppendVarInt appends the TDX signed variable-length encoding of v to dst.
func AppendVarInt(dst []byte, v int64) []byte {
	negative := v < 0
	var abs uint64
	if negative {
		abs = uint64(-v)
	} else {
		abs = uint64(v)
	}
	b := byte(abs & 0x3f)
	if negative {
		b |= 0x40
	}
	abs >>= 6
	if abs > 0 {
		b |= 0x80
	}
	dst = append(dst, b)
	for abs > 0 {
		nb := byte(abs & 0x7f)
		abs >>= 7
		if abs > 0 {
			nb |= 0x80
		}
		dst = append(dst, nb)
	}
	return dst
}

// EncodeVarInt returns the TDX signed variable-length encoding of v.
func EncodeVarInt(v int64) []byte {
	return AppendVarInt(make([]byte, 0, tdxVarIntMaxBytes), v)
}

// DecodeVolume decodes TDX's 4-byte float-like volume/amount representation.
func DecodeVolume(ivol uint32) float64 {
	logpoint := int(ivol >> 24)
	hleax := int((ivol >> 16) & 0xff)
	lheax := int((ivol >> 8) & 0xff)
	lleax := int(ivol & 0xff)

	dwEcx := logpoint*2 - 0x7f
	dwEdx := logpoint*2 - 0x86
	dwEsi := logpoint*2 - 0x8e
	dwEax := logpoint*2 - 0x96

	tmpEax := dwEcx
	if tmpEax < 0 {
		tmpEax = -tmpEax
	}
	dblXmm6 := math.Pow(2, float64(tmpEax))
	if dwEcx < 0 {
		dblXmm6 = 1.0 / dblXmm6
	}

	var dblXmm4 float64
	if hleax > 0x80 {
		dwtmpeax := dwEdx + 1
		tmpdblXmm3 := math.Pow(2, float64(dwtmpeax))
		dblXmm0 := math.Pow(2, float64(dwEdx))*128.0 +
			float64(hleax&0x7f)*tmpdblXmm3
		dblXmm4 = dblXmm0
	} else if dwEdx >= 0 {
		dblXmm4 = math.Pow(2, float64(dwEdx)) * float64(hleax)
	} else {
		dblXmm4 = (1.0 / math.Pow(2, float64(dwEdx))) * float64(hleax)
	}

	dblXmm3 := math.Pow(2, float64(dwEsi)) * float64(lheax)
	dblXmm1 := math.Pow(2, float64(dwEax)) * float64(lleax)
	if hleax&0x80 != 0 {
		dblXmm3 *= 2.0
		dblXmm1 *= 2.0
	}
	return dblXmm6 + dblXmm4 + dblXmm3 + dblXmm1
}

// EncodeVolume finds the closest TDX 4-byte float-like encoding for v.
func EncodeVolume(v float64) uint32 {
	if v <= 0 || math.IsNaN(v) || math.IsInf(v, 0) {
		return 0
	}
	bestErr := math.Inf(1)
	var best uint32
	for logpoint := 0; logpoint < 256; logpoint++ {
		ew := logpoint*2 - 0x7f
		ed := logpoint*2 - 0x86
		es := logpoint*2 - 0x8e
		ea := logpoint*2 - 0x96
		if ew < -60 || ew > 60 || ed < -60 || ed > 60 || es < -60 || es > 60 || ea < -60 || ea > 60 {
			continue
		}
		base6 := math.Pow(2, float64(ew))
		unitH := math.Pow(2, float64(ed))
		if v < base6*0.5 || v > base6*4.0 {
			continue
		}
		for h := 0; h < 256; h++ {
			var cH float64
			if h <= 0x80 {
				cH = float64(h) * unitH
			} else {
				cH = (128.0 + float64(h-128)*2.0) * unitH
			}
			rem := v - base6 - cH
			mult := 1.0
			if h&0x80 != 0 {
				mult = 2.0
			}
			cM := mult * math.Pow(2, float64(es))
			cL := mult * math.Pow(2, float64(ea))
			if rem < -255*(cM+cL) {
				continue
			}
			m := 0
			if cM > 0 {
				m = int(math.Round(rem / cM))
			}
			if m < 0 {
				m = 0
			}
			if m > 255 {
				m = 255
			}
			rem2 := rem - float64(m)*cM
			lo := 0
			if cL > 0 {
				lo = int(math.Round(rem2 / cL))
			}
			if lo < 0 {
				lo = 0
			}
			if lo > 255 {
				lo = 255
			}
			iv := uint32(logpoint)<<24 | uint32(h)<<16 | uint32(m)<<8 | uint32(lo)
			err := math.Abs(DecodeVolume(iv) - v)
			if err < bestErr {
				bestErr = err
				best = iv
			}
		}
	}
	return best
}

// BuildGetSecurityQuotesRequest builds a TDX cmd 0x053e quote request frame.
func BuildGetSecurityQuotesRequest(securities []TDXSecurity) ([]byte, error) {
	if len(securities) == 0 {
		return nil, fmt.Errorf("tdx: no securities requested")
	}
	n := len(securities)
	pkgDataLen := n*7 + 12
	if pkgDataLen > 0xffff {
		return nil, fmt.Errorf("tdx: quote batch too large (%d)", n)
	}
	pkt := make([]byte, 22+n*7)
	copy(pkt[0:6], []byte{0x0c, 0x02, 0x00, 0x00, 0x00, 0x01})
	binary.LittleEndian.PutUint16(pkt[6:8], uint16(pkgDataLen))
	binary.LittleEndian.PutUint16(pkt[8:10], uint16(pkgDataLen))
	binary.LittleEndian.PutUint32(pkt[10:14], 0x0005053e)
	binary.LittleEndian.PutUint32(pkt[14:18], 0)
	binary.LittleEndian.PutUint16(pkt[18:20], 0)
	binary.LittleEndian.PutUint16(pkt[20:22], uint16(n))
	for i, sec := range securities {
		if len(sec.Code) != 6 {
			return nil, fmt.Errorf("tdx: invalid code %q", sec.Code)
		}
		off := 22 + i*7
		pkt[off] = byte(sec.Market)
		copy(pkt[off+1:off+7], sec.Code)
	}
	return pkt, nil
}

// BuildGetTransactionDataRequest builds a TDX cmd 0x0fc5 intraday ticks request frame.
func BuildGetTransactionDataRequest(market int, code string, start, count uint16) ([]byte, error) {
	if len(code) != 6 {
		return nil, fmt.Errorf("tdx: invalid code %q", code)
	}
	pkt := make([]byte, 24)
	copy(pkt[0:12], []byte{0x0c, 0x17, 0x08, 0x01, 0x01, 0x01, 0x0e, 0x00, 0x0e, 0x00, 0xc5, 0x0f})
	binary.LittleEndian.PutUint16(pkt[12:14], uint16(market))
	copy(pkt[14:20], code)
	binary.LittleEndian.PutUint16(pkt[20:22], start)
	binary.LittleEndian.PutUint16(pkt[22:24], count)
	return pkt, nil
}

// BuildGetSecurityListRequest builds a TDX cmd 0x0f? security list request frame.
func BuildGetSecurityListRequest(market int, start uint16) []byte {
	pkt := make([]byte, 16)
	copy(pkt[0:12], []byte{0x0c, 0x01, 0x18, 0x64, 0x01, 0x01, 0x06, 0x00, 0x06, 0x00, 0x50, 0x04})
	binary.LittleEndian.PutUint16(pkt[12:14], uint16(market))
	binary.LittleEndian.PutUint16(pkt[14:16], start)
	return pkt
}

// TDXSecurityInfo is one stock entry from a TDX security list response.
type TDXSecurityInfo struct {
	Code     string
	Name     string
	VolUnit  uint16
	PreClose float64
}

// DecodeGBK decodes GBK bytes (used for TDX security names) into a trimmed string.
func DecodeGBK(raw []byte) string {
	if len(raw) == 0 {
		return ""
	}
	decoded, err := simplifiedchinese.GBK.NewDecoder().Bytes(raw)
	if err != nil {
		return strings.TrimRight(string(raw), "\x00 ")
	}
	return strings.TrimRight(string(decoded), "\x00 ")
}

// ParseGetSecurityList parses a TDX security list response body (29-byte records).
func ParseGetSecurityList(body []byte) ([]TDXSecurityInfo, error) {
	if len(body) < 2 {
		return nil, fmt.Errorf("tdx: short security list body (%d bytes)", len(body))
	}
	n := int(binary.LittleEndian.Uint16(body[0:2]))
	pos := 2
	out := make([]TDXSecurityInfo, 0, n)
	for i := 0; i < n; i++ {
		if pos+29 > len(body) {
			return nil, fmt.Errorf("tdx: truncated security list record %d", i)
		}
		code := strings.TrimRight(string(body[pos:pos+6]), "\x00 ")
		volUnit := binary.LittleEndian.Uint16(body[pos+6 : pos+8])
		name := DecodeGBK(body[pos+8 : pos+16])
		preCloseRaw := binary.LittleEndian.Uint32(body[pos+21 : pos+25])
		pos += 29
		out = append(out, TDXSecurityInfo{
			Code:     code,
			Name:     name,
			VolUnit:  volUnit,
			PreClose: DecodeVolume(preCloseRaw),
		})
	}
	return out, nil
}

// ParseGetSecurityQuotes parses a TDX 0x053e quote response body into StockQuote records.
func ParseGetSecurityQuotes(body []byte) ([]model.StockQuote, error) {
	if len(body) < 4 {
		return nil, fmt.Errorf("tdx: short quote response (%d bytes)", len(body))
	}
	pos := 2 // 0x01 0xcb prefix
	n := int(binary.LittleEndian.Uint16(body[pos : pos+2]))
	pos += 2
	now := time.Now()
	out := make([]model.StockQuote, 0, n)

	read := func() (int64, error) {
		v, next, err := ReadVarInt(body, pos)
		if err != nil {
			return 0, err
		}
		pos = next
		return v, nil
	}

	for i := 0; i < n; i++ {
		if pos+9 > len(body) {
			return nil, fmt.Errorf("tdx: truncated quote header %d", i)
		}
		market := int(body[pos])
		code := strings.TrimRight(string(body[pos+1:pos+7]), "\x00 ")
		pos += 9 // market(1) + code(6) + active1(2)

		priceRaw, err := read()
		if err != nil {
			return nil, err
		}
		lastCloseDiff, err := read()
		if err != nil {
			return nil, err
		}
		openDiff, err := read()
		if err != nil {
			return nil, err
		}
		highDiff, err := read()
		if err != nil {
			return nil, err
		}
		lowDiff, err := read()
		if err != nil {
			return nil, err
		}
		timeRaw, err := read()
		if err != nil {
			return nil, err
		}
		if _, err := read(); err != nil { // reversed_bytes1
			return nil, err
		}
		volLots, err := read()
		if err != nil {
			return nil, err
		}
		if _, err := read(); err != nil { // cur_vol
			return nil, err
		}
		if pos+4 > len(body) {
			return nil, fmt.Errorf("tdx: truncated quote amount")
		}
		amountRaw := binary.LittleEndian.Uint32(body[pos : pos+4])
		pos += 4

		sVol, err := read()
		if err != nil {
			return nil, err
		}
		bVol, err := read()
		if err != nil {
			return nil, err
		}
		if _, err := read(); err != nil { // reversed_bytes2
			return nil, err
		}
		if _, err := read(); err != nil { // reversed_bytes3
			return nil, err
		}

		var bids, asks [5]model.OrderLevel
		for lvl := 0; lvl < 5; lvl++ {
			bidDiff, err := read()
			if err != nil {
				return nil, err
			}
			askDiff, err := read()
			if err != nil {
				return nil, err
			}
			bidVol, err := read()
			if err != nil {
				return nil, err
			}
			askVol, err := read()
			if err != nil {
				return nil, err
			}
			bids[lvl] = model.OrderLevel{
				Price:      float64(priceRaw+bidDiff) / 100.0,
				VolumeLots: bidVol,
			}
			asks[lvl] = model.OrderLevel{
				Price:      float64(priceRaw+askDiff) / 100.0,
				VolumeLots: askVol,
			}
		}

		if pos+2 > len(body) {
			return nil, fmt.Errorf("tdx: truncated quote trailing fields")
		}
		pos += 2 // reversed_bytes4 uint16
		for j := 0; j < 4; j++ {
			if _, err := read(); err != nil { // reversed_bytes5..8
				return nil, err
			}
		}
		if pos+4 > len(body) {
			return nil, fmt.Errorf("tdx: truncated quote active2")
		}
		pos += 4 // reversed_bytes9 int16 + active2 uint16

		marketName := ""
		switch market {
		case TDXMarketSZ:
			marketName = "sz"
		case TDXMarketSH:
			marketName = "sh"
		default:
			continue
		}
		if isUnsupportedBJCode(code) {
			continue
		}

		price := float64(priceRaw) / 100.0
		preClose := float64(priceRaw+lastCloseDiff) / 100.0
		open := float64(priceRaw+openDiff) / 100.0
		high := float64(priceRaw+highDiff) / 100.0
		low := float64(priceRaw+lowDiff) / 100.0
		change := Round2(price - preClose)
		pct := 0.0
		if preClose > 0 {
			pct = Round2((price - preClose) / preClose * 100.0)
		}

		out = append(out, model.StockQuote{
			Code:         code,
			Market:       marketName,
			Price:        price,
			PreClose:     preClose,
			Open:         open,
			High:         high,
			Low:          low,
			Change:       change,
			PctChange:    pct,
			VolumeLots:   volLots,
			AmountYuan:   Round2(DecodeVolume(amountRaw)),
			OuterVolLots: bVol,
			InnerVolLots: sVol,
			Bids:         bids,
			Asks:         asks,
			QuoteTime:    formatQuoteTime(timeRaw),
			UpdatedAt:    now,
		})
	}
	return out, nil
}

// ParseGetTransactionData parses a TDX 0x0fc5 transaction response body into FocusTicks.
func ParseGetTransactionData(body []byte, code, tradeDate string, largeThreshold float64) ([]model.FocusTick, error) {
	if len(body) < 2 {
		return nil, fmt.Errorf("tdx: short transaction body (%d bytes)", len(body))
	}
	if largeThreshold <= 0 {
		largeThreshold = 500000
	}
	n := int(binary.LittleEndian.Uint16(body[0:2]))
	pos := 2
	lastPriceRaw := int64(0)
	out := make([]model.FocusTick, 0, n)

	for i := 0; i < n; i++ {
		if pos+2 > len(body) {
			return nil, fmt.Errorf("tdx: truncated tick %d", i)
		}
		tminutes := int(binary.LittleEndian.Uint16(body[pos : pos+2]))
		pos += 2

		priceDelta, next, err := ReadVarInt(body, pos)
		if err != nil {
			return nil, err
		}
		pos = next
		volLots, next, err := ReadVarInt(body, pos)
		if err != nil {
			return nil, err
		}
		pos = next
		tradeCount, next, err := ReadVarInt(body, pos)
		if err != nil {
			return nil, err
		}
		pos = next
		buyOrSell, next, err := ReadVarInt(body, pos)
		if err != nil {
			return nil, err
		}
		pos = next
		if _, next, err = ReadVarInt(body, pos); err != nil { // reserved
			return nil, err
		}
		pos = next

		lastPriceRaw += priceDelta
		price := float64(lastPriceRaw) / 100.0
		amount := Round2(price * float64(volLots) * 100.0)
		hour := tminutes / 60
		minute := tminutes % 60
		side := "N"
		switch buyOrSell {
		case 0:
			side = "B"
		case 1:
			side = "S"
		case 2:
			side = "N"
		}
		out = append(out, model.FocusTick{
			TradeDate:    tradeDate,
			Code:         code,
			TickTime:     fmt.Sprintf("%02d:%02d:00", hour, minute),
			Price:        price,
			VolumeLots:   volLots,
			AmountYuan:   amount,
			TradeCount:   int(tradeCount),
			Side:         side,
			IsLargeOrder: amount >= largeThreshold,
		})
	}
	return out, nil
}

// formatQuoteTime converts TDX's raw quote timestamp to YYYYMMDDHHMMSS in Shanghai time.
// TDX live quotes encode HHMM + seconds-fraction (e.g. 14339697 -> 14:33:58.182);
// a 14-digit raw value is already YYYYMMDDHHMMSS.
func formatQuoteTime(raw int64) string {
	if raw <= 0 {
		return ""
	}
	s := strconv.FormatInt(raw, 10)
	if len(s) >= 14 {
		return s[:14]
	}
	loc := time.FixedZone("CST", 8*3600)
	date := time.Now().In(loc).Format("20060102")
	var hh, mm, ss int
	switch {
	case raw >= 10000000:
		hh = int(raw / 1000000)
		rem := raw % 1000000
		mm = int(rem / 10000)
		frac := rem % 10000
		ss = int(float64(frac) * 60.0 / 10000.0)
	case raw >= 100000:
		hh = int(raw / 10000)
		mm = int((raw / 100) % 100)
		ss = int(raw % 100)
	default:
		return s
	}
	if hh < 0 || hh > 23 || mm < 0 || mm > 59 || ss < 0 || ss > 59 {
		return s
	}
	return fmt.Sprintf("%s%02d%02d%02d", date, hh, mm, ss)
}

func isUnsupportedBJCode(code string) bool {
	if len(code) != 6 {
		return false
	}
	return strings.HasPrefix(code, "8") || strings.HasPrefix(code, "4") || strings.HasPrefix(code, "92")
}

func isValidNumericCode(code string) bool {
	if len(code) != 6 {
		return false
	}
	for i := 0; i < 6; i++ {
		if code[i] < '0' || code[i] > '9' {
			return false
		}
	}
	return true
}

// tdxSecurityFromCode maps a user-supplied code (with optional sh/sz/bj prefix)
// to a TDX market/security pair. Unsupported BJ codes return ok=false.
func tdxSecurityFromCode(raw string) (TDXSecurity, bool) {
	s := strings.ToLower(strings.TrimSpace(raw))
	market := -1
	code := s
	switch {
	case strings.HasPrefix(s, "sh"):
		market = TDXMarketSH
		code = s[2:]
	case strings.HasPrefix(s, "sz"):
		market = TDXMarketSZ
		code = s[2:]
	case strings.HasPrefix(s, "bj"):
		return TDXSecurity{}, false
	}
	if !isValidNumericCode(code) {
		return TDXSecurity{}, false
	}
	if market >= 0 {
		return TDXSecurity{Market: market, Code: code}, true
	}
	switch {
	case strings.HasPrefix(code, "60") || strings.HasPrefix(code, "68") || strings.HasPrefix(code, "51"):
		return TDXSecurity{Market: TDXMarketSH, Code: code}, true
	case strings.HasPrefix(code, "00") || strings.HasPrefix(code, "30") ||
		strings.HasPrefix(code, "15") || strings.HasPrefix(code, "39"):
		return TDXSecurity{Market: TDXMarketSZ, Code: code}, true
	default:
		return TDXSecurity{}, false
	}
}

// BuildGetMinuteTimeDataRequest builds a TDX cmd 0x0537 intraday minute chart request frame.
func BuildGetMinuteTimeDataRequest(market int, code string) ([]byte, error) {
	if len(code) != 6 {
		return nil, fmt.Errorf("tdx: invalid code %q", code)
	}
	pkt := make([]byte, 24)
	copy(pkt[0:6], []byte{0x0c, 0x02, 0x00, 0x00, 0x00, 0x01})
	binary.LittleEndian.PutUint16(pkt[6:8], 14)
	binary.LittleEndian.PutUint16(pkt[8:10], 14)
	binary.LittleEndian.PutUint16(pkt[10:12], 0x0537)
	binary.LittleEndian.PutUint16(pkt[12:14], uint16(market))
	copy(pkt[14:20], code)
	return pkt, nil
}

// ParseGetMinuteTimeData parses a TDX 0x0537 minute response into MinutePoints.
// TDX returns 240 (or 241) minute slots where i==0 carries basePriceRaw (1/100 yuan) and
// baseAvgRaw (1/10000 yuan), and subsequent slots i>0 carry signed offsets relative to i==0.
func ParseGetMinuteTimeData(body []byte) ([]model.MinutePoint, error) {
	if len(body) < 4 {
		return nil, fmt.Errorf("tdx: short minute body (%d bytes)", len(body))
	}
	n := int(binary.LittleEndian.Uint16(body[0:2]))
	pos := 4 // skip count + 2 reserved bytes
	points := make([]model.MinutePoint, 0, n)
	var basePriceRaw int64
	var baseAvgRaw int64
	var cumVol int64
	var cumAmount float64
	for i := 0; i < n; i++ {
		priceVal, next, err := ReadVarInt(body, pos)
		if err != nil {
			return nil, err
		}
		pos = next
		avgVal, next, err := ReadVarInt(body, pos)
		if err != nil {
			return nil, err
		}
		pos = next
		vol, next, err := ReadVarInt(body, pos)
		if err != nil {
			return nil, err
		}
		pos = next
		var priceRaw int64
		var avgRaw int64
		if i == 0 {
			basePriceRaw = priceVal
			baseAvgRaw = avgVal
			priceRaw = basePriceRaw
			avgRaw = baseAvgRaw
		} else {
			priceRaw = basePriceRaw + priceVal
			if baseAvgRaw > 0 {
				avgRaw = baseAvgRaw + avgVal
			}
		}
		price := float64(priceRaw) / 100.0
		if vol < 0 {
			vol = 0
		}
		amount := Round2(price * float64(vol) * 100.0)
		cumVol += vol
		cumAmount += amount
		avgPrice := price
		if avgRaw > 0 {
			avgPrice = Round2(float64(avgRaw) / 10000.0)
		} else if cumVol > 0 && cumAmount > 0 {
			avgPrice = Round2(cumAmount / (float64(cumVol) * 100.0))
		}
		points = append(points, model.MinutePoint{
			Time:       tdxMinuteLabel(i, n),
			Price:      price,
			AvgPrice:   avgPrice,
			VolumeLots: vol,
			AmountYuan: amount,
		})
	}
	return points, nil
}

// tdxMinuteLabel maps a TDX minute slot index to an A-share HH:MM trading minute label.
// Standard TDX returns 240 slots: 09:31-11:30 (120) + 13:01-15:00 (120).
// Some servers include a 09:30 opening point making 241 slots.
func tdxMinuteLabel(idx, total int) string {
	if total == 241 {
		if idx == 0 {
			return "09:30"
		}
		idx--
	}
	var minutes int
	if idx < 120 {
		minutes = 9*60 + 31 + idx
	} else {
		minutes = 13*60 + 1 + (idx - 120)
	}
	return fmt.Sprintf("%02d:%02d", minutes/60, minutes%60)
}

// BuildGetSecurityBarsRequest builds a TDX cmd 0x052d K-line request frame.
// category=9 requests daily K-lines; start is the reverse offset from the latest bar.
func BuildGetSecurityBarsRequest(market int, code string, category, start, count uint16) ([]byte, error) {
	if len(code) != 6 {
		return nil, fmt.Errorf("tdx: invalid code %q", code)
	}
	pkt := make([]byte, 38)
	copy(pkt[0:6], []byte{0x0c, 0x02, 0x00, 0x00, 0x00, 0x01})
	binary.LittleEndian.PutUint16(pkt[6:8], 28)
	binary.LittleEndian.PutUint16(pkt[8:10], 28)
	binary.LittleEndian.PutUint16(pkt[10:12], 0x052d)
	binary.LittleEndian.PutUint16(pkt[12:14], uint16(market))
	copy(pkt[14:20], code)
	binary.LittleEndian.PutUint16(pkt[20:22], category)
	binary.LittleEndian.PutUint16(pkt[22:24], 1)
	binary.LittleEndian.PutUint16(pkt[24:26], start)
	binary.LittleEndian.PutUint16(pkt[26:28], count)
	return pkt, nil
}

// ParseGetSecurityBars parses a TDX 0x052d K-line response body.
// Prices are delta-encoded in 1/1000 yuan; volume/amount use TDX float-like encoding.
func ParseGetSecurityBars(body []byte, category int) ([]model.KlineBar, error) {
	if len(body) < 2 {
		return nil, fmt.Errorf("tdx: short bars body (%d bytes)", len(body))
	}
	n := int(binary.LittleEndian.Uint16(body[0:2]))
	pos := 2
	bars := make([]model.KlineBar, 0, n)
	preDiffBase := int64(0)
	for i := 0; i < n; i++ {
		if pos+4 > len(body) {
			return nil, fmt.Errorf("tdx: truncated bar date %d", i)
		}
		var tradeDate string
		if category < 4 || category == 7 || category == 8 {
			zipDay := binary.LittleEndian.Uint16(body[pos : pos+2])
			tminutes := binary.LittleEndian.Uint16(body[pos+2 : pos+4])
			pos += 4
			year := int(zipDay>>11) + 2004
			month := int(zipDay%2048) / 100
			day := int(zipDay%2048) % 100
			hour := int(tminutes) / 60
			minute := int(tminutes) % 60
			tradeDate = fmt.Sprintf("%04d-%02d-%02d %02d:%02d", year, month, day, hour, minute)
		} else {
			zipDay := int(binary.LittleEndian.Uint32(body[pos : pos+4]))
			pos += 4
			year := zipDay / 10000
			month := (zipDay % 10000) / 100
			day := zipDay % 100
			tradeDate = fmt.Sprintf("%04d-%02d-%02d", year, month, day)
		}

		openDiff, next, err := ReadVarInt(body, pos)
		if err != nil {
			return nil, err
		}
		pos = next
		closeDiff, next, err := ReadVarInt(body, pos)
		if err != nil {
			return nil, err
		}
		pos = next
		highDiff, next, err := ReadVarInt(body, pos)
		if err != nil {
			return nil, err
		}
		pos = next
		lowDiff, next, err := ReadVarInt(body, pos)
		if err != nil {
			return nil, err
		}
		pos = next
		if pos+8 > len(body) {
			return nil, fmt.Errorf("tdx: truncated bar volume/amount %d", i)
		}
		volRaw := binary.LittleEndian.Uint32(body[pos : pos+4])
		pos += 4
		amountRaw := binary.LittleEndian.Uint32(body[pos : pos+4])
		pos += 4

		openBase := preDiffBase + openDiff
		open := float64(openBase) / 1000.0
		closePrice := float64(openBase+closeDiff) / 1000.0
		high := float64(openBase+highDiff) / 1000.0
		low := float64(openBase+lowDiff) / 1000.0
		preDiffBase = openBase + closeDiff

		vol := DecodeVolume(volRaw)
		amount := DecodeVolume(amountRaw)
		if amount <= 0 && vol > 0 {
			amount = Round2(closePrice * vol * 100.0)
		}
		bars = append(bars, model.KlineBar{
			TradeDate:  tradeDate,
			Open:       open,
			High:       high,
			Low:        low,
			Close:      closePrice,
			VolumeLots: int64(math.Round(vol)),
			AmountYuan: Round2(amount),
		})
	}
	sort.SliceStable(bars, func(i, j int) bool { return bars[i].TradeDate < bars[j].TradeDate })
	fillKlinePctChange(bars)
	return bars, nil
}
