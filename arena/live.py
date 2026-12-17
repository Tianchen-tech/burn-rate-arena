"""Write a self-refreshing live page next to a running season. Opens no network port.

The page holds hidden state from every studio, and one contestant sandbox may reach
localhost, so it is served from disk only.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import time

PAGE = '''<!doctype html><html lang="zh"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Burn Rate 直播</title>
<style>
*{box-sizing:border-box}html,body{height:100%}
body{margin:0;background:#0b0d11;color:#f3f4fa;font:14px/1.5 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif;display:flex;flex-direction:column}
header{display:flex;flex-wrap:wrap;gap:8px 14px;align-items:center;padding:10px 16px;border-bottom:1px solid #2a2e38}
#state{font-weight:600}#state.bad{color:#ff8a7a}
#seats{display:flex;flex-wrap:wrap;gap:6px;list-style:none;margin:0;padding:0;flex:1}
#seats li{border:1px solid #2a2e38;border-radius:6px;padding:2px 8px;color:#a2a9b8;font-variant-numeric:tabular-nums}
#seats li.run{color:#0b0d11;background:#f9c560;border-color:#f9c560}#seats li.done{color:#c0fa58;border-color:#47602a}
label{color:#a2a9b8;white-space:nowrap}iframe{flex:1;width:100%;border:0}
</style></head><body>
<header><span id="state" role="status">读取中</span><ul id="seats"></ul><label><input type="checkbox" id="follow" checked> 自动跳到最新月份</label></header>
<iframe id="view" title="比赛回放"></iframe>
<script>
const $=id=>document.getElementById(id);let shown=-1;
function LIVE(s){
 $('state').textContent=s.state;$('state').className=s.bad?'bad':'';
 $('seats').replaceChildren(...s.seats.map(v=>{const e=document.createElement('li');e.className=v.kind;e.textContent=v.name+' '+v.text;return e}));
 if(s.settled>0&&s.settled!==shown&&(shown<0||$('follow').checked)){shown=s.settled;$('view').src='replay.html?m='+shown}
}
function tick(){const e=document.createElement('script');e.src='live_status.js?t='+Date.now();e.onload=e.onerror=()=>e.remove();document.head.append(e)}
tick();setInterval(tick,3000);
</script></body></html>
'''


def status(log: str) -> dict:
    month = settled = 0
    seats: dict[str, dict] = {}
    bad, end = '', False
    for line in log.splitlines():
        if m := re.search(r'=== Month M(\d+)', line):
            month, seats, bad, end = int(m[1]), {}, '', False
        elif m := re.search(r'\[CACHED\] M\d+ (\S+)', line):
            seats[m[1]] = {'kind': 'done', 'text': '已交卷'}
        elif m := re.search(r'\[RUN\]\s+M\d+ (\S+)', line):
            seats[m[1]] = {'kind': 'run', 'text': '思考中'}
        elif m := re.search(r'\[DONE\]\s+M\d+ (\S+).*?ads=\$([\d,]+).* q=\d+/\d+ ([\d.]+)s(.*)', line):
            late = ' · 未交有效决策' if 'FALLBACK' in m[4] else ''
            seats[m[1]] = {'kind': 'done', 'text': f'买量 ${m[2]} · {float(m[3]):.0f} 秒{late}'}
        elif m := re.search(r'\[(PAUSED|ERROR)\]\s+M\d+ ([^\s:]+)', line):
            bad = m[2] + (' 额度用完，比赛暂停' if m[1] == 'PAUSED' else ' 出错，等待处理')
        elif m := re.search(r'\[SETTLED M(\d+)\]', line):
            settled = int(m[1])
        elif line.startswith('Done!'):
            end = True
    text = '比赛结束' if end else bad or f'第 {month} / 12 月进行中 · 已结算 {settled} 个月'
    return {'state': text, 'bad': bool(bad) and not end, 'end': end, 'settled': settled,
            'seats': [] if end else [{'name': n, **v} for n, v in seats.items()]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', type=Path, required=True, help='Season directory holding run.log and replay.html')
    out = ap.parse_args().out
    (out / 'live.html').write_text(PAGE, encoding='utf-8')
    last = None
    while True:
        s = status((out / 'run.log').read_text(encoding='utf-8', errors='replace'))
        if s != last:
            tmp = out / 'live_status.js.tmp'
            tmp.write_text('LIVE(' + json.dumps(s, ensure_ascii=False) + ')\n', encoding='utf-8')
            tmp.replace(out / 'live_status.js')
            last = s
        if s['end']:
            return
        time.sleep(2)


if __name__ == '__main__':
    main()
