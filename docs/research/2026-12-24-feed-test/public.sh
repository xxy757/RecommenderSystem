for url in 'https://api.tickdb.ai/v1/market/trades?symbol=600519.SH' 'https://api.tickdb.ai/v1/market/trades?symbol=000001.SZ' 'https://xtp.zts.com.cn/' 'https://huatech.htsc.com.cn/productDetailInsight' 'https://sim.myquant.cn/sim/home' 'https://dict.thinktrader.net/nativeApi/xtdata.html' 'https://docs.dolphindb.cn/zh/tutorials/amd_best_prac.html'; do
(printf '%s %s\n' "$url" "$(curl --compressed -sSL --max-time 9 -w ' HTTP=%{http_code}' "$url" | python3 -c 'import sys; x=sys.stdin.read(); print((x[:160] if x.strip().startswith("{") else "")+x[-9:])')") &
done
wait
