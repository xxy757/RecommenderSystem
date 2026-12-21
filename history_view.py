"""Build the offline, local-only daily membership explorer."""

import json
import os
from pathlib import Path

import duckdb

import history_build
from history_source import ROOT


def render(db, csv_href="replay.csv", source_href="../../history_view.py"):
    stats = db.execute("""select trade_date,active,added,renewed,exited
                        from replay where pool_window order by n""").fetchall()
    grouped = {
        day: [str(day), active, added, renewed, exited, []]
        for day, active, added, renewed, exited in stats
    }
    rows = db.execute("""
        select m.trade_date,m.ticker,m.remaining,case m.reason when 'limit-up' then 1 when 'limit-break'
             then 2 when 'gain_5d' then 3 else 4 end, r.pct5,round(r.pct10,2)
        from members m join replay x using(n,trade_date)
        left join returns r on m.trade_date=r.trade_date and m.ticker=split_part(r.thscode,'.',1)
        where x.pool_window order by m.n,m.remaining desc,r.pct5 desc nulls last,m.ticker
    """)
    while batch := rows.fetchmany(5000):
        for day, *item in batch:
            grouped[day][-1].append(item)
    assert all(len(d[-1]) == d[1] for d in grouped.values())
    names = dict(db.execute("select ticker,name from tickers").fetchall())
    values = json.dumps(
        [list(grouped.values()), names], ensure_ascii=False, separators=(",", ":")
    ).replace("<", "\\u003c")
    html = PAGE.replace("/*DATA*/", values)
    html = html.replace('href="replay.csv"', f'href="{csv_href}"')
    return html.replace('href="../../history_view.py"', f'href="{source_href}"')


PAGE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>强势股监控池 · 历史回放</title>
<style>
*{box-sizing:border-box}body{background:#f3f5f4;color:#192f30;font:15px/1.6 system-ui;margin:0}
main{max-width:1120px;margin:auto;padding:28px 3vw}h1{margin:0;font-size:28px;letter-spacing:.03em}
header,nav,.line{display:flex;gap:10px;align-items:center;justify-content:space-between;flex-wrap:wrap}
small,p{color:#536969;font-size:13px}section{border:1px solid #d9e2de;background:white;padding:18px;margin-top:17px;border-radius:10px}
button,select,input{padding:7px 10px;color:inherit;background:#fff;border:1px solid #bbcfc9;border-radius:5px;font:inherit}
button{cursor:pointer}button:hover{background:#eef5f1}button:disabled{opacity:.45}b{font-size:24px;font-weight:600}
canvas{display:block;width:100%;height:180px;cursor:crosshair}input[type=range]{width:100%;accent-color:#077865;padding:0;margin:0}
table{width:100%;border-collapse:collapse;white-space:nowrap;font-variant-numeric:tabular-nums}td,th{padding:8px;text-align:right;border-bottom:1px solid #e6eae8}td:first-child,th:first-child{text-align:left}th{color:#657a74;font-weight:500;background:#f7faf9}
#summary{display:flex;gap:20px;flex-wrap:wrap;margin-top:15px}#summary span{display:grid;color:#416259}
#summary b{color:#112f30}.up{color:#b94135}.down{color:#078058}a{color:#08776d}
</style><main><header><h1>强势股监控池 · 历史回放</h1><small id="span"></small></header>
<section><div class="line"><strong id="headline"></strong><nav><button id="peak">定位峰值</button><button id="last">最近收盘</button></nav></div>
<canvas id="chart"></canvas><input type="range" min="0" id="day" aria-label="选择交易日"><div class="line"><select id="date" aria-label="交易日"></select><small>拖动日期或点选折线，查看当日成员</small></div>
<div id="summary"></div></section>
<section><div class="line"><nav><select id="reason" aria-label="最近触发原因"></select>
<input id="q" placeholder="代码或当前简称" size="15"><label><input type="checkbox" id="strong"> 5 日涨幅 ≥ 20%</label></nav>
<strong id="hits"></strong></div><p>“还可跟踪”不含当天。0 表示当日到期。涨幅按除权参考价连乘，缺少连续行情时显示 —。</p>
<div style="overflow:auto"><table><thead><tr><th>股票 / 代码</th><th>最近触发</th><th>还可跟踪</th><th>5 日涨幅</th><th>10 日涨幅</th></tr></thead><tbody id="rows"></tbody></table></div>
<nav style="margin-top:15px"><button id="prev">上一页</button><small id="page"></small><button id="next">下一页</button></nav></section>
<p>数据来自同花顺本地历史库。只展示触板日及其前 10 个交易日均有涨停和炸板池的日期。当天触板优先展示，涨幅条件可同时满足。名称来自当前代码表，仅供查找。已退市证券的历史行情可能缺失，统计不含手动自选。</p>
<a href="replay.csv">下载逐日统计 CSV</a> · <a href="../../history_view.py">生成脚本</a></main>
<script>
const [days,names]=/*DATA*/, el=id=>document.getElementById(id),labels=['全部触发原因','涨停','炸板','5 日涨幅达标','10 日涨幅达标'];
let i=days.length-1,p=0;const peak=Math.max(...days.map(d=>d[1])),c=el('chart');
days.forEach((d,j)=>el('date').add(new Option(d[0],j)));labels.forEach((s,j)=>el('reason').add(new Option(s,j)));
el('span').textContent=days[0][0]+' 至 '+days[i][0]+' · '+days.length+' 个交易日';
el('headline').textContent='日均 '+Math.round(days.reduce((a,d)=>a+d[1],0)/days.length)+' 只 · 峰值 '+peak+' 只';
el('day').max=i;
function draw(){const w=c.clientWidth,h=c.clientHeight,r=devicePixelRatio;c.width=w*r;c.height=h*r;const ctx=c.getContext('2d');ctx.scale(r,r);
const x=j=>j*(w-1)/Math.max(1,days.length-1),y=v=>h-10-v*(h-32)/peak;
ctx.font='12px system-ui';for(let v=0;v<=peak;v+=500){ctx.strokeStyle='#e4ebe8';ctx.beginPath();ctx.moveTo(0,y(v));ctx.lineTo(w,y(v));ctx.stroke();ctx.fillStyle='#627473';ctx.fillText(v,3,y(v)-4)}
ctx.strokeStyle='#137869';ctx.lineWidth=2;ctx.beginPath();days.forEach((d,j)=>ctx.lineTo(x(j),y(d[1])));ctx.stroke();
ctx.beginPath();ctx.strokeStyle='#c27b31';ctx.moveTo(x(i),10);ctx.lineTo(x(i),h);ctx.stroke();ctx.beginPath();ctx.arc(x(i),y(days[i][1]),5,0,2*Math.PI);ctx.fillStyle='#c27b31';ctx.fill()}
function show(n){i=+n;el('date').value=i;el('day').value=i;draw();el('summary').innerHTML=['在池','新增','延期','退出'].map((l,k)=>'<span>'+l+'<b>'+days[i][k+1]+'</b></span>').join('');list(0)}
function list(n){p=n;const term=el('q').value.trim().toLowerCase(),cat=+el('reason').value;
const selected=days[i][5].filter(([code,left,reason,g])=>(!cat||cat===reason)&&(!el('strong').checked||g>=20-1e-9)&&(code+(names[code]||'')).toLowerCase().includes(term));
el('hits').textContent=selected.length+' 只';el('rows').replaceChildren();
for(const [code,left,reason,a,b] of selected.slice(n*25,n*25+25)){let tr=el('rows').insertRow();for(const v of [(names[code]||'')+' '+code,labels[reason],left+' 日',a,b]){
let cell=tr.insertCell();if(typeof v==='number'){cell.textContent=(v<20-1e-9&&v>=19.995?'<20.00':v.toFixed(2))+'%';cell.className=v>0?'up':v<0?'down':''}else cell.textContent=v??'—'}}
el('page').textContent=(n+1)+' / '+Math.max(1,Math.ceil(selected.length/25));el('prev').disabled=!p;el('next').disabled=(p+1)*25>=selected.length}
el('day').oninput=e=>show(e.target.value);el('date').onchange=e=>show(e.target.value);
el('peak').onclick=()=>show(days.findIndex(d=>d[1]===peak));el('last').onclick=()=>show(days.length-1);
el('prev').onclick=()=>list(p-1);el('next').onclick=()=>list(p+1);for(const k of ['reason','q','strong'])el(k).oninput=()=>list(0);
c.onclick=e=>show(Math.round(e.offsetX/c.clientWidth*(days.length-1)));window.onresize=draw;show(i);
</script></html>"""

if __name__ == "__main__":
    resolved = history_build.resolve_current(ROOT)
    output_dir = Path(resolved["output_dir"])
    csv_href = os.path.relpath(Path(resolved["replay_csv"]), output_dir).replace(
        os.sep, "/"
    )
    source_href = os.path.relpath(Path(__file__).resolve(), output_dir).replace(
        os.sep, "/"
    )
    with duckdb.connect(str(resolved["duckdb"]), read_only=True) as db:
        (output_dir / "index.html").write_text(
            render(db, csv_href=csv_href, source_href=source_href)
        )
