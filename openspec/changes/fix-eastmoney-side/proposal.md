## Why
平安银行的 138 组近似匹配记录方向相反，影响资金统计。
## What Changes
- 校正东财分笔方向，保留中性与未知方向处理。
## Capabilities
### New Capabilities
- `eastmoney-side` 规定东财分笔买卖方向。
### Modified Capabilities
无。
## Impact
仅 Go 行情解析及测试，不回写历史库。
