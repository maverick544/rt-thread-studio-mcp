"""Display a verified PF9 trace beside the RT-Thread Studio MCP panel, with no hardware access."""
import argparse
import bisect
import csv
import hashlib
import io
import json
from pathlib import Path
import re

def unwrap_trace(info):
    """Accept a raw MCP result or a successful response from either CLI."""
    if not isinstance(info, dict):
        raise ValueError('Expected a JSON object for the trace')
    if 'result' in info or 'results' in info:
        if info.get('ok') is not True or ('result' in info and 'results' in info):
            raise ValueError('Unsuccessful or ambiguous MCP response')
        if 'result' in info:
            if info.get('tool') != 'studio_trace':
                raise ValueError('Expected a studio_trace response')
            info = info['result']
        else:
            group = info['results']
            info = group.get('studio_trace') if isinstance(group, dict) else None
    if not isinstance(info, dict) or info.get('ok') is not True or info.get('simulation_only') is not True:
        raise ValueError('A successful QEMU studio_trace capture is required')
    return info


def load_capture(trace,csvfile,project,expected):
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,96}',project) or not re.fullmatch('[a-fA-F0-9]{64}',expected):
        raise ValueError('Pass a valid project name and ELF SHA-256.')
    def read(p):
        with p.open('rb') as stream:raw=stream.read(1024*1024+1)
        if len(raw)>1024*1024:raise ValueError('Trace is too large')
        return raw
    info=unwrap_trace(json.loads(read(trace).decode('utf-8-sig')))
    raw=read(csvfile)
    sha=expected.lower()
    if (info.get('project')!=project or info.get('elf_sha256')!=sha or
        info.get('csv_sha256')!=hashlib.sha256(raw).hexdigest() or info.get('observations_passed') is not True):
        raise ValueError('Trace, CSV or build is not verified for this project.')
    rows=[]
    for item in csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))):
        if item['elf_sha256']!=sha:raise ValueError('Mixed ELF values in CSV.')
        row=[int(item[k]) for k in ('tick','pf9','flips','received','sent','gaps','errors','auto','output_mode')]
        if not all(0<=v<=0xffffffff for v in row) or row[1] not in (0,1) or row[5:]!=[0,0,1,1]:
            raise ValueError('Unusable trace sample.')
        rows.append(row)
    if (not 2<=len(rows)<=240 or len(rows)!=info['samples'] or rows[0][0]>=rows[-1][0] or
        any(a[0]>b[0] for a,b in zip(rows,rows[1:])) or
        sum(a[1]!=b[1] for a,b in zip(rows,rows[1:]))!=info['changes_seen']):
        raise ValueError('Trace counters or sample order do not match.')
    return info,rows

def view(report,rows):
    import tkinter as tk
    bg,card,grid,fg,sub,teal,blue,gold='#0e151e','#172434','#304358','#f3f7fc','#a8bbd2','#59e1c4','#71bbff','#ffcb76'
    win=tk.Tk()
    win.title(report['project']+'  ·  PF9 采样波形')
    sw,sh=win.winfo_screenwidth(),win.winfo_screenheight()
    w=min(1090,max(650,sw-635))
    h=564
    x=max(2,sw-45-490-33-w)
    y=max(12,min(113,sh-h-72))
    win.geometry(f'{w}x{h}+{x}+{y}')
    win.resizable(False,False)
    c=tk.Canvas(win,width=w,height=h,highlightthickness=0,bg=bg)
    c.pack()
    def label(x,y,text,size=15,color=fg,bold=False,mono=False,anchor='w',**k):
        return c.create_text(x,y,text=text,font=('Consolas' if mono else 'Microsoft YaHei UI',-size,'bold' if bold else 'normal'),
                             fill=color,anchor=anchor,**k)
    def box(a,b,d,e):c.create_rectangle(a,b,d,e,fill=card,outline=grid)
    ticks=[r[0] for r in rows]
    start,end=ticks[0],ticks[-1]
    span=end-start
    left,right=86,w-45
    high,low=164,278
    def X(t):return left+(t-start)*(right-left)/span
    def Y(level):return high if level else low
    c.create_oval(22,23,30,31,fill=teal,outline='')
    label(40,27,'MCP 采样记录   /   低电平点亮',13,teal,True)
    label(w-22,27,'ELF  '+report['elf_sha256'][:12],14,sub,True,True,'e')
    label(21,63,'PF9  电平波形',24,fg,True)
    label(w-22,63,report['project'][:30],17,blue,True,True,'e')
    box(20,90,w-20,354)
    label(38,114,f"{len(rows)} 个采样点     ·     {report['changes_seen']} 次翻转     ·     {span:,} 个内核节拍",14,fg,True)
    label(w-39,114,'定时器  '+str(report['configured_half_period_ticks'])+' tick',14,blue,True,False,'e')
    for v,s in ((1,'1  灭'),(0,'0  亮')):
        label(36,Y(v),s,14,sub,True)
        c.create_line(left,Y(v),right,Y(v),fill='#476176',dash=(4,5))
    n=8 if w>830 else 6
    for i in range(n+1):
        t=round(start+span*i/n)
        c.create_line(X(t),142,X(t),300,fill=grid)
        label(X(t),314,str(t),13,sub,False,True,'center')
    label((left+right)/2,337,'内核节拍  /  tick',12,sub,False,False,'center')
    for a,b in zip(rows,rows[1:]):
        if a[1]==0:c.create_rectangle(X(a[0]),high+2,X(b[0]),low-2,fill='#194048',outline='')
    points=[left,Y(rows[0][1])]
    for a,b in zip(rows,rows[1:]):
        pos=X(b[0]);points.extend([pos,Y(a[1]),pos,Y(b[1])])
    c.create_line(*points,fill=teal,width=3,joinstyle='round')
    ruler=c.create_line(0,142,0,299,fill=gold,width=1.8,dash=(4,3))
    dot=c.create_oval(0,0,1,1,fill=gold,outline=bg,width=2)
    captions=['内核节拍','PF9 电平','累计翻转','收到 / 发送']
    values=[]
    width=(w-40)/4
    for col,title in enumerate(captions):
        a=20+col*width;b=a+width-(7 if col!=3 else 0)
        box(a,369,b,452)
        label(a+15,390,title,13,sub)
        values.append(label(a+15,424,'',22,teal if col==1 else fg,True,col!=1))
    idx_text=label(w-24,478,'',14,gold,True,True,'e')
    label(22,478,'移动鼠标查看采样点，左右方向键逐点检查',14,fg)
    c.create_line(21,502,w-21,502,fill=grid)
    label(22,522,'这是一次独立采样。如已打开实时面板，面板计数从它自己的启动时刻累计。' if w>=790 else '本图为独立采样，面板和波形分别计数。',13,sub)
    missed=report.get('missed_flip_estimate',0)
    label(22,544,f'阶梯落在首次测得新电平的采样点。估计漏采 {missed} 次翻转。仅供 QEMU 仿真。',12,sub)
    i=0
    def show(j):
        nonlocal i
        i=min(max(int(j),0),len(rows)-1)
        t,level,flips,received,sent=rows[i][:5]
        a,b=X(t),Y(level)
        c.coords(ruler,a,142,a,299);c.coords(dot,a-5,b-5,a+5,b+5)
        for key,text in zip(values,(str(t),'1  灭' if level else '0  亮',str(flips),f'{received} / {sent}')):
            c.itemconfigure(key,text=text)
        c.itemconfigure(values[1],fill=blue if level else teal)
        c.itemconfigure(idx_text,text=f'{i+1} / {len(rows)}')
    def mouse(event):
        if 133<=event.y<=331:
            t=start+(event.x-left)*span/(right-left)
            j=bisect.bisect_left(ticks,t)
            if j and (j==len(ticks) or t-ticks[j-1]<ticks[j]-t):j-=1
            show(j)
    c.bind('<Motion>',mouse)
    c.bind('<Button-1>',mouse)
    win.bind('<Right>',lambda _:show(i+1))
    win.bind('<Left>',lambda _:show(i-1))
    win.bind('<Home>',lambda _:show(0))
    win.bind('<End>',lambda _:show(len(rows)-1))
    show(min((j for j,row in enumerate(rows) if row[1]==0),key=lambda j:abs(j-len(rows)*.52),default=0))
    win.mainloop()

if __name__=='__main__':
    parser=argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument('--trace',type=Path,required=True)
    parser.add_argument('--csv',type=Path,required=True)
    parser.add_argument('--project',required=True)
    parser.add_argument('--elf-sha256',required=True)
    parser.add_argument('--check-only',action='store_true')
    args=parser.parse_args()
    try:
        info,rows=load_capture(args.trace,args.csv,args.project,args.elf_sha256)
    except (OSError, ValueError, TypeError, KeyError, IndexError, csv.Error, RecursionError) as exc:
        print(json.dumps(dict(ok=False,error=str(exc)[:400])))
        raise SystemExit(1)
    if args.check_only:print(json.dumps(dict(ok=True,samples=len(rows),project=info['project'])))
    else:view(info,rows)
