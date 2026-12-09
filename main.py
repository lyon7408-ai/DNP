import re, math, csv, copy, sys
from array import array
from itertools import chain
from datetime import datetime
from pathlib import Path
from PySide6.QtWidgets import *
from PySide6.QtCore import QSettings, QSize, QLineF, Qt, QAbstractTableModel, QModelIndex, QItemSelection, QItemSelectionModel, QPointF, QRectF, QPoint, QTimer
from PySide6.QtGui import QFont, QPixmap, QIcon, QPalette, QPainterPathStroker, QCursor, QColor, QPen, QBrush, QPainter, QAction, QActionGroup, QPolygonF, QPainterPath, QShortcut, QKeySequence

UNIT_MODES={'auto':'자동','mm':'mm (METRIC)','inch':'inch'}
ZERO_MODES={'auto':'자동 판별','TZ':'TZ (앞자리 0 생략)','LZ':'LZ (뒷자리 0 생략)'}
def guess_zero(lines):
    """LZ/TZ 지정이 없을 때 정수 좌표의 모양으로 판별 → (zero, 설명, 최대 자릿수).
    LZ(앞 0 유지·뒤 0 생략)면 0으로 시작하는 좌표가 있고 0으로 끝나는 좌표는 거의 없음, TZ(뒤 0 유지·앞 0 생략)는 그 반대."""
    lead=trail=0; maxlen=0
    for raw in lines:
        st=_strip(raw)
        if not re.fullmatch(r'(?:T\d+)?(?:M02)?(?:X[+-]?[\d.]+)?(?:Y[+-]?[\d.]+)?(?:M\d+)*',st): continue
        for v in re.findall(r'[XY][+-]?(\d+)(?![\d.])',st):
            maxlen=max(maxlen,len(v))
            if len(v)>1 and set(v)!={'0'}:
                if v[0]=='0': lead+=1
                if v[-1]=='0': trail+=1
    if lead and not trail: return 'LZ',f'0으로 시작하는 좌표 {lead:,}개, 0으로 끝나는 좌표 없음 → LZ',maxlen
    if trail and not lead: return 'TZ',f'0으로 끝나는 좌표 {trail:,}개, 0으로 시작하는 좌표 없음 → TZ',maxlen
    if lead or trail:
        z='LZ' if lead>trail else 'TZ'
        return z,f'0으로 시작 {lead:,}개 / 0으로 끝 {trail:,}개 — 판별이 불확실함, 더 많은 쪽 {z}로 처리',maxlen
    return 'TZ','판별 근거 없음(좌표에 앞뒤 0이 없음) → Excellon 기본값 TZ',maxlen
REP_MODES={'auto':'자동 판별','abs':'원본 기준 (절대)','cum':'누적 (직전 반복 기준)'}
def _strip(raw): return re.sub(r'\(.*?\)','',raw.strip().upper()).split(';')[0].strip()
def guess_unit(lines):
    """단위 선언(METRIC/INCH/M71/M72)이 파일 어디에 있으면 그것, 없으면 공구 직경으로 추정.
    → (단위 배율, 설명). inch 파일의 공구는 거의 0.3 미만(=7.6mm), mm 파일은 0.3 이상 공구가 거의 항상 있음."""
    for raw in lines:
        s=_strip(raw)
        if s.startswith('METRIC') or s=='M71': return 1.0,'파일 뒤쪽의 METRIC/M71 선언'
        if s.startswith('INCH') or s=='M72': return 25.4,'파일 뒤쪽의 INCH/M72 선언'
    cs=[float(m[1]) for raw in lines for m in [re.fullmatch(r'T\d+(?:\s*[A-Z][+-]?[\d.]*)*?C(\d*\.?\d+).*',_strip(raw))] if m]
    if not cs: return 25.4,'단위·공구 정보 없음 → Excellon 기본값 inch'
    mx=max(cs)
    return (25.4,f'단위 선언 없음 → 최대 공구 C{mx:g} < 0.3 이므로 inch로 추정') if mx<0.3 else (1.0,f'단위 선언 없음 → 최대 공구 C{mx:g} ≥ 0.3 이므로 mm로 추정')
def _rep_D(offs,mode):
    """반복 오프셋 [(dx,dy,mx,my)] → 각 반복의 최종 이동량. abs=원본 기준, cum=직전 반복 기준(오프셋 누적). 미러는 각 반복에만 적용."""
    out=[]; cx=cy=0.0
    for dx,dy,mx,my in offs:
        if mode=='cum': cx+=dx; cy+=dy; out.append((cx,cy,mx,my))
        else: out.append((dx,dy,mx,my))
    return out
def _choose_rep(blocks,ref):
    """반복 2회 이상인 블록들을 원본 기준(abs)/누적(cum) 중 하나로 해석 (파일 전체에 같은 방식).
    실제로 홀을 펼쳐서 ① 패턴 밖 홀(기준홀 등)이 이루는 패널 범위를 벗어나는 홀 수 ② 보드(반복본)끼리 겹치는 면적
    ③ 전체 범위 면적 — 순으로 작은 쪽을 선택, 동률이면 원본 기준. → (mode, 설명)"""
    def score(mode):
        out=0; ovl=0.0; area=0.0
        for b in blocks:
            P=b['pat']; boxes=[]
            if not P: continue
            e=0.05                                   # 홀이 한 줄로만 있어도(폭/높이 0) 겹침을 잡도록 범위를 조금 넓힘
            xs=[p[0] for p in P]; ys=[p[1] for p in P]; boxes.append((min(xs)-e,min(ys)-e,max(xs)+e,max(ys)+e))
            for dx,dy,mx,my in _rep_D(b['offs'],mode):
                Q=[((-px if mx else px)+dx,(-py if my else py)+dy) for px,py in P]
                if ref: out+=sum(1 for x,y in Q if not (ref[0]<=x<=ref[2] and ref[1]<=y<=ref[3]))
                xs=[q[0] for q in Q]; ys=[q[1] for q in Q]; boxes.append((min(xs)-e,min(ys)-e,max(xs)+e,max(ys)+e))
            for i in range(len(boxes)):
                for j in range(i+1,len(boxes)):
                    a,c=boxes[i],boxes[j]; w=min(a[2],c[2])-max(a[0],c[0]); h=min(a[3],c[3])-max(a[1],c[1])
                    if w>1e-9 and h>1e-9: ovl+=w*h
            area+=(max(q[2] for q in boxes)-min(q[0] for q in boxes))*(max(q[3] for q in boxes)-min(q[1] for q in boxes))
        return (out,round(ovl,6),round(area,6))
    sa,sc=score('abs'),score('cum')
    mode='abs' if sa<=sc else 'cum'; win,lose=(sa,sc) if mode=='abs' else (sc,sa)
    if win[0]!=lose[0]: why=f'패널 기준홀 범위를 벗어나는 홀: {REP_MODES[mode]} {win[0]:,}개 / 다른 해석 {lose[0]:,}개'
    elif win[1]!=lose[1]: why='보드(반복본)끼리 겹치지 않는 쪽'
    elif win[2]!=lose[2]: why='배치가 더 촘촘한 쪽'
    else: why='두 해석 결과가 같음'
    return mode,why
def read_text_any(path):
    raw=Path(path).read_bytes()
    for enc in ('utf-8-sig','cp949','latin-1'):
        try: return raw.decode(enc)
        except UnicodeDecodeError: pass
    return raw.decode('latin-1','replace')
def is_report(path):
    """드릴 리포트(공구 사용 내역서) 여부: 'Drill Usage' 표 또는 [항목] : 값 머리글."""
    try: t=read_text_any(path)[:20000]
    except Exception: return False
    return bool(re.search(r'Drill\s+Usage',t,re.I)) or len(re.findall(r'^\s*\[[^\]]+\]\s*:',t,re.M))>=3
def parse_report(path):
    """드릴 리포트 → {'meta':[(항목,값)], 'tools':{T:(직경,홀수,비고)}, 'total':int|None, 'name':파일명}. 좌표는 없음."""
    meta=[]; tools={}; total=None; in_tbl=False
    for line in read_text_any(path).splitlines():
        s=line.strip()
        m=re.match(r'^\[([^\]]+)\]\s*:\s*(.*)$',s)
        if m: meta.append((m[1].strip(),m[2].strip())); continue
        if re.match(r'Drill\s+Usage',s,re.I): in_tbl=True; continue
        m=re.match(r'Totals?\s*:\s*([\d,]+)',s,re.I)
        if m: total=int(m[1].replace(',','')); continue
        if in_tbl:
            m=re.match(r'^T?(\d+)\s+([\d.]+)\s+([\d,]+)\s*(.*)$',s)
            if m: tools[int(m[1])]=(float(m[2]),int(m[3].replace(',','')),m[4].strip())
    if not tools and not meta: raise ValueError('드릴 리포트 형식을 알 수 없습니다')
    return {'meta':meta,'tools':tools,'total':total,'name':Path(path).name}
def depth_key(x,y,d): return (round(x,4),round(y,4),round(d,4))
def parse(path,unit_mode='auto',rep_mode='auto',zero_mode='auto',depths=None):
    """Excellon 파서. (holes, warnings) 반환. 해석이 불확실하면 조용히 넘기지 않고 에러 또는 경고.
    unit_mode: auto(선언 우선, 없으면 추정)/mm/inch — 파일 선언보다 우선.  rep_mode: auto/abs/cum — M02 반복이 2회 이상일 때."""
    lines=Path(path).read_text(encoding='utf-8-sig').splitlines()
    cur_depth=None; hdepth={}; ndepth=0; ever_tool=False; msg_dia=None; npre=0   # G08 깊이 / 공구 지정 전 좌표
    tools={}; holes=[]; slots=[]; warn=[]; unit=None; tool=None; x=y=None
    fmt=None; zero=None; warned=set()
    def w(key,msg):
        if key not in warned: warned.add(key); warn.append(msg)
    forced={'mm':1.0,'inch':25.4}.get(unit_mode)
    if forced: unit=forced; w('uforce',f'단위를 {UNIT_MODES[unit_mode]}로 지정해서 읽음 (파일의 단위 선언 무시)')
    zforced=zero_mode if zero_mode in ('LZ','TZ') else None; fmt_default=False; zmax=0
    if zforced: zero=zforced; w('zforce',f'0 생략 방식을 {ZERO_MODES[zforced]}로 지정해서 읽음 (파일의 LZ/TZ 선언 무시)')
    def need_unit(n):
        nonlocal unit
        if unit is None:
            unit,why=guess_unit(lines)
            w('uguess',f'{n}: 공구/좌표보다 앞에 단위 선언이 없음 — {why} ({"mm" if unit==1.0 else "inch"}) · 다르면 파일 > 단위 지정해서 다시 열기')
    rec=None; pat=None; pat_tool=None; block=None; blocks=[]; free=[]   # free: 패턴 밖 홀 (패널 범위 판단용)   # 스텝앤리피트 상태 (반복은 끝에서 한꺼번에 전개)
    def conv(v,n):
        nonlocal fmt,zero,fmt_default,zmax
        if '.' in v: return float(v)
        if not zero:
            zero,why,zmax=guess_zero(lines)
            w('zguess',f'{n}: 정수 좌표인데 LZ/TZ 지정 없음 — {why} · 다르면 파일 > 0 생략 방식 지정해서 다시 열기')
        if not fmt:
            fmt=(3,3) if unit==1.0 else (2,4); fmt_default=True
            if zero=='LZ' and zmax>sum(fmt): fmt=(zmax-fmt[1],fmt[1])          # LZ는 전체 자릿수가 중요 → 가장 긴 좌표에 맞춤
            warn.append(f'{n}: 자릿수 지정이 없어 {fmt[0]}:{fmt[1]} 가정 — 원본 좌표와 반드시 대조')
        sign=-1 if v.startswith('-') else 1; digits=v.lstrip('+-')
        if len(digits)>sum(fmt) and not (zero=='TZ' and fmt_default): raise ValueError(f'{n}: 좌표 길이 오류 (자릿수 {fmt[0]}:{fmt[1]}보다 김)')
        if zero=='LZ': digits=digits.ljust(sum(fmt),'0')
        return sign*int(digits)/10**fmt[1]
    for n,raw in enumerate(lines,1):
        s=raw.strip().upper()
        m=re.search(r'FILE_FORMAT\s*=\s*(\d+):(\d+)',s)
        if m: fmt=tuple(map(int,m.groups()))
        s=re.sub(r'\(.*?\)','',s).split(';')[0].strip()   # (괄호 주석), ; 주석 제거
        if not s: continue
        if s.startswith(('METRIC','INCH')):
            if not forced: unit=1.0 if s.startswith('METRIC') else 25.4
            for tok in (t.strip() for t in s.split(',')[1:]):
                if tok in ('LZ','TZ'):
                    if not zforced: zero=tok
                else:
                    m=re.fullmatch(r'(0+)\.(0+)',tok)
                    if m: fmt=(len(m[1]),len(m[2]))
            continue
        # ---- 스텝앤리피트 ----
        if s=='M25':
            if rec is not None: raise ValueError(f'{n}: 중첩된 패턴(M25)은 지원하지 않음')
            if tool is None: raise ValueError(f'{n}: 공구 선택 없이 패턴 시작')
            rec=[]; pat_tool=tool; pat=None; block=None; continue          # 이전 패턴은 M08 없이도 종료로 처리
        if s=='M01':
            if rec is None: raise ValueError(f'{n}: M25 없이 M01')
            pat=rec; rec=None; continue
        m=re.fullmatch(r'M02(?:X([+-]?[\d.]+))?(?:Y([+-]?[\d.]+))?((?:M70|M80|M90)*)',s)
        if m:
            if pat is None: raise ValueError(f'{n}: 정의된 패턴 없이 M02')
            if 'M70' in m[3]: raise ValueError(f'{n}: 축 교환(M70)은 지원하지 않음')
            if m[1] is None and m[2] is None and not m[3]:
                w('m02bare',f'{n}: M02 단독 — 추가 홀 없이 처리 (CAM350 공구별 홀 수 일치로 확인된 해석)'); continue
            need_unit(n)
            dx=conv(m[1],n)*unit if m[1] else 0.0; dy=conv(m[2],n)*unit if m[2] else 0.0
            if block is None: block={'pat':pat,'tool':pat_tool,'offs':[],'line':n}; blocks.append(block)
            block['offs'].append((dx,dy,'M80' in m[3],'M90' in m[3]))
            holes.append(('REP',block,len(block['offs'])-1))                 # 자리 표시 → 끝에서 전개 (가공 순서 유지)
            continue
        if s=='M08':
            if rec is not None: raise ValueError(f'{n}: 패턴 정의 중 M08')
            pat=None; block=None; continue
        if re.match(r'(M31|M50|M51|M52|M70|M80|M90|R\d*M02|P\d+)',s):
            raise ValueError(f'{n}: 지원하지 않는 반복 명령({s[:20]}) — 로드 중단')
        if s in ('M48','M95','%','M30','M00','G90','G05','G5','ICI,OFF','M09') or re.fullmatch(r'(FMAT,[12]|VER,\d+)',s): continue
        if re.match(r'M(47|97|98|45),',s):                                 # 메시지 문구 (D#: 공구 지정 전 홀의 직경 단서)
            m=re.search(r'[,:]D(\d*\.?\d+)',s)
            if m: msg_dia=float(m[1])
            continue
        m=re.fullmatch(r'G0?8(?:\s*Z([+-]?[\d.]+))?',s)                       # G08 Z# = 깊이 제어 가공 시작, G09 = 끝
        if m: cur_depth=('Z'+m[1]) if m[1] else 'Z?'; ndepth+=1; continue
        if re.fullmatch(r'G0?9',s): cur_depth=None; continue
        if s in ('M06','M6'): continue                                    # 공구 교환
        if re.match(r'(BT|UP|DN),',s) or s=='/0' or s.startswith('Z,'):
            w(s[:3],f'{n}: 장비 전용 헤더({s[:12]}) 무시됨'); continue
        if re.fullmatch(r'G9[34]',s): w(s,f'{n}: {s} 의미 미확인 — 무시함(좌표 영향 여부 확인 필요)'); continue
        if re.match(r'G9[34]\s*[XY]',s): raise ValueError(f'{n}: 영점 설정 {s} 는 지원하지 않음')
        if s in ('G91','ICI,ON','ICI'): raise ValueError(f'{n}: 상대좌표(G91/ICI)는 지원하지 않음')
        if s in ('M71','M72'):
            if not forced: unit=1.0 if s=='M71' else 25.4
            continue
        # ---- 공구: 정의(T#..C#.., 파라미터 순서 무관) / 선택(T#) / 선택+좌표(T#X#Y#) ----
        m=re.fullmatch(r'T(\d+)((?:\s*[A-Z][+-]?[\d.]*)*)',s)
        if m:
            t=int(m[1]); params=re.findall(r'([A-Z])([+-]?[\d.]*)',m[2]); keys=[k for k,_ in params]
            if 'C' in keys:                                              # 공구 정의 (예: T1F200S65C0.0236)
                need_unit(n)
                if any(k in 'XY' for k in keys): raise ValueError(f'{n}: 공구 정의와 좌표가 한 줄에 있음 — 로드 중단')
                if keys.count('C')>1: raise ValueError(f'{n}: 직경(C)이 두 번 지정됨')
                cv=dict(params)['C']
                if not re.fullmatch(r'\+?(\d+\.?\d*|\.\d+)',cv): raise ValueError(f'{n}: 직경 값 오류 C{cv}')
                d=float(cv)*unit
                if d<=0: raise ValueError(f'{n}: T{t} 직경이 0 이하')
                if t in tools and abs(tools[t]-d)>1e-9: raise ValueError(f'{n}: T{t} 직경 재정의 불일치')
                tools[t]=d; continue
            if params and not all(k in 'XY' for k in keys): raise ValueError(f'{n}: 지원하지 않는 공구 명령 {s}')
            if rec is not None: raise ValueError(f'{n}: 패턴 정의 중 공구 변경')
            tool=None if t==0 else t
            if tool is not None: ever_tool=True
            if tool is not None and tool not in tools: raise ValueError(f'{n}: 정의되지 않은 공구 T{t}')
            if not params: continue
            s=m[2].replace(' ','')                                     # 공구 선택 + 좌표 (예: T01X1.0Y2.0) → 아래 좌표 처리로
        # ---- G85 슬롯: [X#][Y#]G85[X#][Y#] = 시작점에서 끝점까지 공구 직경 폭의 장공 (홀로 쪼개지 않고 슬롯으로 보관) ----
        m=re.fullmatch(r'(?:X([+-]?[\d.]+))?(?:Y([+-]?[\d.]+))?G85(?:X([+-]?[\d.]+))?(?:Y([+-]?[\d.]+))?',s)
        if m:
            if tool is None: raise ValueError(f'{n}: 공구 선택 없이 슬롯(G85)')
            if rec is not None: raise ValueError(f'{n}: 패턴(M25) 안의 슬롯은 지원하지 않음')
            need_unit(n)
            x1=conv(m[1],n)*unit if m[1] else x; y1=conv(m[2],n)*unit if m[2] else y
            if x1 is None or y1 is None: raise ValueError(f'{n}: 슬롯 시작점 XY 누락')
            x2=conv(m[3],n)*unit if m[3] else x1; y2=conv(m[4],n)*unit if m[4] else y1
            slots.append([x1,y1,x2,y2,tools[tool],tool]); x,y=x2,y2          # 다음 좌표의 생략된 축은 슬롯 끝점 기준
            w('slot','슬롯(G85)·원형 가공(G84)은 홀과 별도로 표시·저장됨 (선택/이동 대상 아님, T코드 삭제·범위 삭제·전체 미러에는 포함)')
            continue
        # ---- G84 원형 가공(Canned Circle): [X#][Y#]G84X# = 중심(X,Y)에서 지름 X#인 원을 현재 공구로 가공 ----
        m=re.fullmatch(r'(?:X([+-]?[\d.]+))?(?:Y([+-]?[\d.]+))?G84X([+-]?[\d.]+)',s)
        if m:
            if tool is None: raise ValueError(f'{n}: 공구 선택 없이 원형 가공(G84)')
            if rec is not None: raise ValueError(f'{n}: 패턴(M25) 안의 원형 가공(G84)은 지원하지 않음')
            need_unit(n)
            cx=conv(m[1],n)*unit if m[1] else x; cy=conv(m[2],n)*unit if m[2] else y
            if cx is None or cy is None: raise ValueError(f'{n}: 원형 가공 중심 XY 누락')
            D=abs(conv(m[3],n)*unit)
            if D<=0: raise ValueError(f'{n}: 원형 가공 지름이 0')
            slots.append([cx,cy,cx,cy,tools[tool],tool,D]); x,y=cx,cy       # 7번째 값 = 원 지름 (슬롯과 같은 목록에 보관)
            w('circle','원형 가공(G84): X# 값을 완성 구멍 지름으로 표시 (점선 = 공구 중심 경로, 지름 X# − 공구) · CAM의 구멍 크기와 대조')
            continue
        if re.search(r'G8\d',s): raise ValueError(f'{n}: G84/G85 외 슬롯/루트 명령({s[:20]})은 지원하지 않음 — 로드 중단')
        if re.fullmatch(r'(?:X[+-]?(?:\d+\.?\d*|\.\d+))?(?:Y[+-]?(?:\d+\.?\d*|\.\d+))?',s):
            if tool is None and ever_tool: raise ValueError(f'{n}: 공구 선택 없이 좌표')
            need_unit(n)
            for a,v in re.findall(r'([XY])([+-]?[\d.]+)',s):
                val=conv(v,n)*unit
                if a=='X': x=val
                else: y=val
            if x is None or y is None: raise ValueError(f'{n}: 초기 XY 누락')
            if tool is None:                                              # 공구 지정 전(헤더 앞) 좌표 → 끝에서 별도 공구로 배정
                holes.append(('PRE',x,y)); npre+=1; continue
            hh=[x,y,tools[tool],tool]; holes.append(hh)
            if cur_depth: hdepth[id(hh)]=cur_depth
            if rec is not None: rec.append((x,y))
            else: free.append((x,y))
        else: raise ValueError(f'{n}: 지원하지 않는 명령 {s}')
    if rec is not None: raise ValueError('패턴(M25)이 M01 없이 끝남')
    # ---- 스텝앤리피트 전개: 반복 2회 이상인 블록은 원본 기준/누적 중 하나로 해석 ----
    multi=[b for b in blocks if len(b['offs'])>1]
    if multi:
        if rep_mode in ('abs','cum'): mmode,why=rep_mode,'메뉴에서 지정'
        else:
            ref=None
            if len(free)>=2:
                fx=[p[0] for p in free]; fy=[p[1] for p in free]; ref=(min(fx)-1,min(fy)-1,max(fx)+1,max(fy)+1)   # 기준홀 범위 +1mm
            mmode,why=_choose_rep(multi,ref); why='자동 판별: '+why
        warn.append(f'패턴 반복 2회 이상 {len(multi)}블록(줄 {", ".join(str(b["line"]) for b in multi[:6])}{" ..." if len(multi)>6 else ""}) → {REP_MODES[mmode]} 오프셋으로 해석 ({why}) · 위치가 다르면 파일 > 스텝앤리피트 해석 바꿔서 다시 열기')
    for b in blocks:
        b['mode']=(mmode if len(b['offs'])>1 else 'abs'); b['D']=_rep_D(b['offs'],b['mode'])
    if blocks: w('sr','스텝앤리피트 전개됨 (원점 기준 미러 후 오프셋) — CAM의 홀 수·패널 위치와 대조하세요')
    pre_t=pre_d=None
    if npre:
        pre_t=max([0]+list(tools)+[r[5] for r in slots])+1
        pre_d=(msg_dia*unit if unit else msg_dia) if msg_dia else 1.0
        warn.append(f'공구 지정 전(M48 헤더 앞) 좌표 {npre}개 → T{pre_t:02d} Ø{pre_d:.3f}로 표시'+(' (앞 메시지의 D 값 기준)' if msg_dia else ' (직경 정보 없음 — 임시 1.0)')+' · 저장 시 이 공구로 기록됨')
    out=[]
    for h in holes:
        if isinstance(h,tuple) and h[0]=='PRE': out.append([h[1],h[2],pre_d,pre_t])
        elif isinstance(h,tuple):
            _,b,i=h; dx,dy,mx,my=b['D'][i]; d=tools[b['tool']]
            out.extend([(-px if mx else px)+dx,(-py if my else py)+dy,d,b['tool']] for px,py in b['pat'])
        else: out.append(h)
    holes=out
    if hdepth:
        nd=sum(1 for h in holes if id(h) in hdepth)
        warn.append(f'깊이 제어 가공(G08 Z…~G09) {ndepth}구간, 홀 {nd:,}개 — 홀 정보에 깊이 표시, 저장 시 G08/G09로 다시 기록 (이동·미러한 홀은 깊이 정보가 빠짐)')
        if depths is not None:
            for h in holes:
                if id(h) in hdepth: depths[depth_key(h[0],h[1],h[2])]=hdepth[id(h)]
    ns=sum(1 for r in slots if len(r)==6); nc=len(slots)-ns
    if ns: warn.append(f'슬롯(G85) {ns:,}개 읽음')
    if nc: warn.append(f'원형 가공(G84) {nc:,}개 읽음')
    if not holes and not slots: warn.append('홀이 하나도 없음')
    return holes,warn,slots

def arrow_points(dx,dy,size=5.0):
    """방향 (dx,dy)를 가리키는 화살표 머리 삼각형 (화면 픽셀 단위, 중심 기준)."""
    L=math.hypot(dx,dy)
    if L==0: return []
    ux,uy=dx/L,dy/L; bx,by=-ux*size*0.6,-uy*size*0.6
    return [(ux*size,uy*size),(bx-uy*size*0.45,by+ux*size*0.45),(bx+uy*size*0.45,by-ux*size*0.45)]

def arrow_positions(segs,scale,spacing_px=20.0,budget=6000):
    """segs: [(x1,y1,x2,y2,색)] (씬 좌표). 화면에서 spacing_px 간격마다 화살표 1개 → [(x,y,dx,dy,색)].
    구간이 budget보다 많으면 구간을 건너뛰고, 총 개수가 budget을 넘으면 비율로 줄인다."""
    m=len(segs)
    if m==0: return []
    step=1 if m<=budget else -(-m//budget)
    use=segs[::step]; counts=[]
    for x1,y1,x2,y2,c in use:
        L=math.hypot(x2-x1,y2-y1)*scale
        counts.append(0 if L<1e-9 else max(1,int(L/spacing_px)))
    tot=sum(counts)
    if tot>budget: counts=[0 if n==0 else max(1,int(n*budget/tot)) for n in counts]
    out=[]
    for (x1,y1,x2,y2,c),n in zip(use,counts):
        for k in range(n):
            t=(k+0.5)/n; out.append((x1+(x2-x1)*t,y1+(y2-y1)*t,x2-x1,y2-y1,c))
    return out

# ======================= 화면 테마 / 아이콘 =======================
APP_NAME='PCB DRILL MASTER'; APP_VERSION='2.19'
ACCENT='#2f9bff'; BG='#1b1f27'; PANEL='#232833'; PANEL2='#2b313d'; LINE='#3a4150'; TEXT='#d8dee9'; MUTED='#8b95a7'
QSS=f"""
* {{ font-family: "Malgun Gothic","Segoe UI","Noto Sans CJK KR",sans-serif; font-size: 9pt; color: {TEXT}; }}
QMainWindow, QDialog {{ background: {BG}; }}
QMenuBar {{ background: {PANEL}; border-bottom: 1px solid {LINE}; padding: 2px; }}
QMenuBar::item {{ padding: 5px 10px; border-radius: 4px; background: transparent; }}
QMenuBar::item:selected {{ background: {PANEL2}; }}
QMenu {{ background: {PANEL}; border: 1px solid {LINE}; padding: 4px; }}
QMenu::item {{ padding: 6px 28px 6px 24px; border-radius: 4px; }}
QMenu::item:selected {{ background: {ACCENT}; color: white; }}
QMenu::item:disabled {{ color: {MUTED}; }}
QMenu::separator {{ height: 1px; background: {LINE}; margin: 4px 8px; }}
QMenu::indicator {{ width: 14px; height: 14px; left: 6px; }}
QToolBar {{ background: {PANEL}; border: none; border-bottom: 1px solid {LINE}; padding: 3px 6px; spacing: 2px; }}
QToolBar::separator {{ width: 1px; background: {LINE}; margin: 6px 6px; }}
QToolBar[orientation="2"] {{ border-bottom: none; border-right: 1px solid {LINE}; padding: 6px 3px; }}
QToolBar[orientation="2"]::separator {{ height: 1px; width: 26px; margin: 6px 6px; }}
QToolButton {{ background: transparent; border: 1px solid transparent; border-radius: 6px; padding: 4px 6px; color: {TEXT}; }}
QToolButton:hover {{ background: {PANEL2}; border-color: {LINE}; }}
QToolButton:pressed, QToolButton:checked {{ background: #1f4f80; border-color: {ACCENT}; color: white; }}
QPushButton {{ background: {PANEL2}; border: 1px solid {LINE}; border-radius: 5px; padding: 6px 12px; }}
QPushButton:hover {{ border-color: {ACCENT}; }}
QPushButton:pressed {{ background: #1f4f80; }}
QPushButton#danger {{ background: #4a2329; border-color: #7a3540; }}
QPushButton#danger:hover {{ background: #5e2b33; border-color: #e5484d; }}
QLabel#panelTitle {{ font-weight: bold; font-size: 10pt; color: white; padding: 8px 10px 6px 10px; background: {PANEL}; border-bottom: 1px solid {LINE}; }}
QWidget#leftPanel {{ background: {PANEL}; border-right: 1px solid {LINE}; }}
QListWidget {{ background: {PANEL}; border: none; outline: none; padding: 4px; }}
QListWidget::item {{ padding: 5px 4px; border-radius: 4px; }}
QListWidget::item:hover {{ background: {PANEL2}; }}
QListWidget::item:selected {{ background: #1f4f80; color: white; }}
QListWidget::indicator, QTableView::indicator {{ width: 15px; height: 15px; }}
QTableView, QTableWidget, QPlainTextEdit, QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    background: #161a21; border: 1px solid {LINE}; border-radius: 4px; selection-background-color: {ACCENT}; selection-color: white; }}
QTableView {{ gridline-color: {LINE}; alternate-background-color: #1b2029; }}
QHeaderView::section {{ background: {PANEL2}; border: none; border-right: 1px solid {LINE}; border-bottom: 1px solid {LINE}; padding: 5px; font-weight: bold; }}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{ padding: 4px 6px; min-height: 20px; }}
QComboBox QAbstractItemView {{ background: {PANEL}; border: 1px solid {LINE}; selection-background-color: {ACCENT}; }}
QStatusBar {{ background: {PANEL}; border-top: 1px solid {LINE}; color: {MUTED}; }}
QStatusBar QLabel {{ color: {TEXT}; padding: 0 10px; border-left: 1px solid {LINE}; }}
QStatusBar QLabel#warnBadge {{ color: #f5a524; }}
QSplitter::handle {{ background: {LINE}; }}
QSplitter::handle:horizontal {{ width: 1px; }}
QScrollBar:vertical {{ background: transparent; width: 11px; margin: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 11px; margin: 0; }}
QScrollBar::handle {{ background: #485062; border-radius: 4px; min-height: 24px; min-width: 24px; margin: 2px; }}
QScrollBar::handle:hover {{ background: #5a6478; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QToolTip {{ background: {PANEL2}; color: {TEXT}; border: 1px solid {LINE}; padding: 4px 6px; }}
QDialogButtonBox QPushButton {{ min-width: 72px; }}
QMessageBox QLabel {{ color: {TEXT}; }}
"""
def make_icon(kind,size=32,color='#d8dee9'):
    """간단한 선 아이콘 (이미지 파일 없이 코드로 그림 — 오프라인/단일 EXE에서도 동작)."""
    pm=QPixmap(size,size); pm.fill(Qt.transparent); p=QPainter(pm); p.setRenderHint(QPainter.Antialiasing)
    s=size/32.0; p.scale(s,s); pen=QPen(QColor(color)); pen.setWidthF(2.2); pen.setCapStyle(Qt.RoundCap); pen.setJoinStyle(Qt.RoundJoin); p.setPen(pen); p.setBrush(Qt.NoBrush)
    acc=QColor(ACCENT); red=QColor('#e5484d')
    if kind=='open':
        p.drawPolyline(QPolygonF([QPointF(4,9),QPointF(12,9),QPointF(15,12),QPointF(28,12),QPointF(28,26),QPointF(4,26),QPointF(4,9)]))
        p.setPen(QPen(acc,2.2)); p.drawLine(QPointF(16,16),QPointF(16,23)); p.drawLine(QPointF(12.5,19.5),QPointF(16,16)); p.drawLine(QPointF(19.5,19.5),QPointF(16,16))
    elif kind=='save':
        p.drawRoundedRect(QRectF(5,5,22,22),3,3); p.drawRect(QRectF(10,5,12,7)); p.setPen(QPen(acc,2.2)); p.drawRect(QRectF(10,17,12,8))
    elif kind in ('undo','redo'):
        path=QPainterPath(); path.moveTo(9,13); path.cubicTo(14,6,26,8,26,18); path.cubicTo(26,24,20,27,15,26)
        if kind=='redo': p.translate(32,0); p.scale(-1,1)
        p.drawPath(path); p.drawLine(QPointF(9,13),QPointF(9,6)); p.drawLine(QPointF(9,13),QPointF(16,13))
    elif kind=='fit':
        for x,y,dx,dy in ((5,5,1,1),(27,5,-1,1),(5,27,1,-1),(27,27,-1,-1)):
            p.drawLine(QPointF(x,y),QPointF(x+6*dx,y)); p.drawLine(QPointF(x,y),QPointF(x,y+6*dy))
        p.setPen(QPen(acc,2.2)); p.drawEllipse(QPointF(16,16),5,5)
    elif kind=='add':
        p.drawEllipse(QPointF(14,18),8,8); p.setPen(QPen(acc,2.6)); p.drawLine(QPointF(24,4),QPointF(24,14)); p.drawLine(QPointF(19,9),QPointF(29,9))
    elif kind=='erase':
        dp=QPen(QColor(color),1.8); dp.setStyle(Qt.DashLine); p.setPen(dp); p.drawRect(QRectF(4,6,20,16))
        p.setPen(QPen(QColor(color),2.2)); p.drawEllipse(QPointF(11,13),2.5,2.5); p.drawEllipse(QPointF(18,16),2.5,2.5)
        p.setPen(QPen(red,2.6)); p.drawLine(QPointF(20,20),QPointF(28,28)); p.drawLine(QPointF(28,20),QPointF(20,28))
    elif kind=='measure':
        p.drawLine(QPointF(5,27),QPointF(27,5)); p.drawEllipse(QPointF(7,25),3,3); p.drawEllipse(QPointF(25,7),3,3)
        p.setPen(QPen(acc,2.0))
        for t in (0.35,0.5,0.65): x=5+22*t; y=27-22*t; p.drawLine(QPointF(x-2.5,y-2.5),QPointF(x+2.5,y+2.5))
    elif kind=='mirror':
        dp=QPen(acc,2.0); dp.setStyle(Qt.DashLine); p.setPen(dp); p.drawLine(QPointF(16,3),QPointF(16,29)); p.setPen(pen)
        p.drawPolygon(QPolygonF([QPointF(13,8),QPointF(13,24),QPointF(4,24)])); p.drawPolygon(QPolygonF([QPointF(19,8),QPointF(19,24),QPointF(28,24)]))
    elif kind=='info':
        p.drawEllipse(QPointF(16,16),12,12); p.setPen(QPen(acc,3)); p.drawLine(QPointF(16,14),QPointF(16,23)); p.drawPoint(QPointF(16,9.5))
    elif kind=='order':
        pts=[QPointF(6,24),QPointF(13,10),QPointF(20,22),QPointF(27,8)]
        p.drawPolyline(QPolygonF(pts)); p.setBrush(acc); p.setPen(Qt.NoPen)
        for q in pts: p.drawEllipse(q,2.6,2.6)
    elif kind=='dia':
        p.drawEllipse(QPointF(9,22),5,5); p.setPen(QPen(acc,2.2)); p.drawPolyline(QPolygonF([QPointF(13,18),QPointF(20,10),QPointF(27,13)]))
        p.drawLine(QPointF(27,13),QPointF(23,11)); p.drawLine(QPointF(27,13),QPointF(24.5,16.5))
        p.setBrush(acc); p.setPen(Qt.NoPen); p.drawEllipse(QPointF(20,10),2.4,2.4)
    elif kind=='move':
        for a,b,c in (((16,4),(16,28),0),((4,16),(28,16),1)): p.drawLine(QPointF(*a),QPointF(*b))
        for x,y,dx,dy in ((16,4,0,1),(16,28,0,-1),(4,16,1,0),(28,16,-1,0)):
            p.drawLine(QPointF(x,y),QPointF(x+4*dx-4*dy,y+4*dy-4*dx)); p.drawLine(QPointF(x,y),QPointF(x+4*dx+4*dy,y+4*dy+4*dx))
    elif kind=='app':
        p.setPen(Qt.NoPen); p.setBrush(QColor('#13324f')); p.drawRoundedRect(QRectF(1,1,30,30),7,7)
        p.setPen(QPen(acc,2.4)); p.setBrush(Qt.NoBrush); p.drawEllipse(QPointF(16,16),9,9)
        p.setPen(QPen(QColor('white'),1.8)); p.drawLine(QPointF(16,3),QPointF(16,29)); p.drawLine(QPointF(3,16),QPointF(29,16))
        p.setBrush(QColor('white')); p.setPen(Qt.NoPen); p.drawEllipse(QPointF(16,16),3,3)
    p.end(); return QIcon(pm)
def swatch_icon(color,size=14):
    pm=QPixmap(size,size); pm.fill(Qt.transparent); p=QPainter(pm); p.setRenderHint(QPainter.Antialiasing)
    p.setPen(QPen(QColor(color).lighter(140),1)); p.setBrush(QColor(color)); p.drawEllipse(QRectF(1.5,1.5,size-3,size-3)); p.end(); return QIcon(pm)
def letter_icon(text,size=32):
    """그림 아이콘이 없는 메뉴 기능용: 둥근 사각형 안에 첫 글자."""
    pm=QPixmap(size,size); pm.fill(Qt.transparent); p=QPainter(pm); p.setRenderHint(QPainter.Antialiasing)
    s=size/32.0; p.scale(s,s); p.setPen(QPen(QColor(MUTED),1.8)); p.setBrush(Qt.NoBrush); p.drawRoundedRect(QRectF(4,4,24,24),6,6)
    f=QFont(); f.setBold(True); f.setPixelSize(15); p.setFont(f); p.setPen(QColor(TEXT)); p.drawText(QRectF(4,4,24,24),Qt.AlignCenter,(text.strip() or '?')[0]); p.end()
    return QIcon(pm)
class ToolbarEditor(QDialog):
    """도구 모음 편집: 왼쪽(넣을 수 있는 기능) ↔ 오른쪽(도구 모음), 순서·구분선·표시 방식·크기·위치."""
    SEP='──────── 구분선 ────────'
    def __init__(self,win):
        super().__init__(win); self.win=win; self.setWindowTitle('도구 모음 편집'); self.resize(720,560)
        lay=QVBoxLayout(self); top=QHBoxLayout(); lay.addLayout(top,1)
        lv=QVBoxLayout(); lv.addWidget(QLabel('<b>넣을 수 있는 기능</b>')); self.avail=QListWidget(); lv.addWidget(self.avail); top.addLayout(lv,1)
        mid=QVBoxLayout(); mid.addStretch()
        def btn(t,f,tip):
            b=QPushButton(t); b.setToolTip(tip); b.clicked.connect(f); mid.addWidget(b); return b
        btn('추가  →',self.add,'왼쪽에서 고른 기능을 도구 모음에 추가 (더블클릭도 가능)'); btn('←  빼기',self.remove,'도구 모음에서 고른 버튼 빼기 (더블클릭도 가능)')
        mid.addSpacing(12); btn('▲ 위로',lambda:self.move(-1),'고른 버튼을 앞으로'); btn('▼ 아래로',lambda:self.move(1),'고른 버튼을 뒤로')
        mid.addSpacing(12); btn('구분선 추가',self.add_sep,'고른 위치 뒤에 구분선 추가'); mid.addSpacing(12); btn('기본값으로',self.reset,'처음 도구 모음으로 되돌리기'); mid.addStretch(); top.addLayout(mid)
        rv=QVBoxLayout(); rv.addWidget(QLabel('<b>도구 모음</b>  <span style="color:#8b95a7">(끌어서 순서 변경 가능)</span>')); self.cur=QListWidget(); self.cur.setDragDropMode(QAbstractItemView.InternalMove); rv.addWidget(self.cur); top.addLayout(rv,1)
        form=QFormLayout(); lay.addLayout(form)
        self.style=QComboBox(); self.style.addItems([t for t,_ in win.TB_STYLES]); self.style.setCurrentIndex(win.tb_style); form.addRow('표시 방식',self.style)
        self.size=QComboBox(); self.size.addItems([t for t,_ in win.TB_SIZES]); self.size.setCurrentIndex(win.tb_size); form.addRow('아이콘 크기',self.size)
        self.area=QComboBox(); self.area.addItems([t for t,_ in win.TB_AREAS]); self.area.setCurrentIndex(win.tb_area); form.addRow('위치',self.area)
        bb=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel); bb.accepted.connect(self.accept); bb.rejected.connect(self.reject); lay.addWidget(bb)
        self.avail.itemDoubleClicked.connect(lambda *_: self.add()); self.cur.itemDoubleClicked.connect(lambda *_: self.remove())
        self.fill(win.tb_items)
    def item(self,key):
        if key=='|': it=QListWidgetItem(self.SEP); it.setForeground(QBrush(QColor(MUTED)))
        else: a=self.win.tb_reg[key]; it=QListWidgetItem(a.icon(),a.iconText()); it.setToolTip(a.toolTip())
        it.setData(Qt.UserRole,key); return it
    def fill(self,items):
        self.cur.clear(); self.avail.clear()
        for k in items: self.cur.addItem(self.item(k))
        used=set(items)
        for k in self.win.tb_reg:
            if k not in used: self.avail.addItem(self.item(k))
    def result_items(self): return [self.cur.item(i).data(Qt.UserRole) for i in range(self.cur.count())]
    def add(self):
        it=self.avail.currentItem()
        if it is None: return
        row=self.cur.currentRow()+1 if self.cur.currentRow()>=0 else self.cur.count()
        self.cur.insertItem(row,self.item(it.data(Qt.UserRole))); self.cur.setCurrentRow(row); self.avail.takeItem(self.avail.row(it))
    def remove(self):
        it=self.cur.currentItem()
        if it is None: return
        k=it.data(Qt.UserRole); self.cur.takeItem(self.cur.row(it))
        if k!='|':
            keys=list(self.win.tb_reg); pos=keys.index(k); i=0
            while i<self.avail.count() and keys.index(self.avail.item(i).data(Qt.UserRole))<pos: i+=1
            self.avail.insertItem(i,self.item(k))
    def move(self,dr):
        r=self.cur.currentRow(); n=r+dr
        if r<0 or not 0<=n<self.cur.count(): return
        it=self.cur.takeItem(r); self.cur.insertItem(n,it); self.cur.setCurrentRow(n)
    def add_sep(self):
        row=self.cur.currentRow()+1 if self.cur.currentRow()>=0 else self.cur.count(); self.cur.insertItem(row,self.item('|')); self.cur.setCurrentRow(row)
    def reset(self):
        self.fill(self.win.TB_DEFAULT); self.style.setCurrentIndex(0); self.size.setCurrentIndex(1); self.area.setCurrentIndex(0)
def apply_theme(app):
    app.setStyle('Fusion')
    pal=QPalette()
    for role,c in ((QPalette.Window,BG),(QPalette.WindowText,TEXT),(QPalette.Base,'#161a21'),(QPalette.AlternateBase,PANEL),(QPalette.Text,TEXT),
                   (QPalette.Button,PANEL2),(QPalette.ButtonText,TEXT),(QPalette.Highlight,ACCENT),(QPalette.HighlightedText,'#ffffff'),
                   (QPalette.ToolTipBase,PANEL2),(QPalette.ToolTipText,TEXT),(QPalette.PlaceholderText,MUTED)):
        pal.setColor(role,QColor(c))
    pal.setColor(QPalette.Disabled,QPalette.Text,QColor(MUTED)); pal.setColor(QPalette.Disabled,QPalette.ButtonText,QColor(MUTED))
    # 체크박스: 어두운 배경에서도 잘 보이도록 직접 그린 체크 표시를 임시 폴더에 저장해 사용 (인터넷 불필요)
    import tempfile
    ck=Path(tempfile.gettempdir())/'pcb_drill_master_check.png'
    try:
        pm=QPixmap(30,30); pm.fill(Qt.transparent); p=QPainter(pm); p.setRenderHint(QPainter.Antialiasing)
        pen=QPen(QColor('white'),4.2); pen.setCapStyle(Qt.RoundCap); pen.setJoinStyle(Qt.RoundJoin); p.setPen(pen)
        p.drawPolyline(QPolygonF([QPointF(7,15.5),QPointF(12.5,21),QPointF(23,9.5)])); p.end(); pm.save(str(ck))
        url=ck.as_posix()
        extra=f"""
QListWidget::indicator:unchecked, QCheckBox::indicator:unchecked, QMenu::indicator:non-exclusive:unchecked {{ border: 1.5px solid #6b7488; border-radius: 3px; background: #161a21; }}
QListWidget::indicator:unchecked:hover, QCheckBox::indicator:unchecked:hover {{ border-color: {ACCENT}; }}
QListWidget::indicator:checked, QCheckBox::indicator:checked, QMenu::indicator:non-exclusive:checked {{ border: 1.5px solid {ACCENT}; border-radius: 3px; background: {ACCENT}; image: url("{url}"); }}
"""
    except Exception: extra=''
    app.setPalette(pal); app.setStyleSheet(QSS+extra); app.setWindowIcon(make_icon('app',64))

class DrillView(QGraphicsView):
    def __init__(self,scene,win): super().__init__(scene); self.win=win; self._pan=None; self._erase0=None
    def wheelEvent(self,e): self.win.wheel(e)
    CANVAS=QColor('#0f141b')
    def drawBackground(self,p,rect):
        """배경: 단색만 (격자·원점 축 없음)."""
        p.fillRect(rect,self.CANVAS)
    def dragEnterEvent(self,e): self.win.dragEnterEvent(e)
    def dragMoveEvent(self,e): self.win.dragMoveEvent(e)
    def dropEvent(self,e): self.win.dropEvent(e)
    def mouseMoveEvent(self,e):
        if self._pan is not None:      # 오른쪽/가운데 버튼 드래그 = 화면 이동
            p=e.position(); dx=p.x()-self._pan.x(); dy=p.y()-self._pan.y(); self._pan=p
            hb=self.horizontalScrollBar(); vb=self.verticalScrollBar(); hb.setValue(int(hb.value()-dx)); vb.setValue(int(vb.value()-dy)); return
        w=self.win; w.update_coords(e.position())
        if w.mv: w.move_drag(e); return
        if w.measuring: w.measure_move(e)
        elif w.draw_mode: w.draw_move(e)
        else: w.hover_move(e)
        super().mouseMoveEvent(e)
    def mousePressEvent(self,e):
        w=self.win; b=e.button()
        if b in (Qt.RightButton,Qt.MiddleButton):
            self._pan=e.position(); self.viewport().setCursor(Qt.ClosedHandCursor); return
        if b==Qt.LeftButton:
            if w.measuring and self.dragMode()!=QGraphicsView.ScrollHandDrag: w.measure_click(e); return
            if w.draw_mode: w.draw_click(e); return
            if w.move_mode and w.move_start(e): return
            if w.erase_mode: self._erase0=e.position(); w.clear_card(); w.clear_hover(); return super().mousePressEvent(e)   # 고무줄 범위 시작
        super().mousePressEvent(e)
        if b==Qt.LeftButton: w.hole_click(e)
    def mouseReleaseEvent(self,e):
        b=e.button()
        if self._pan is not None and b in (Qt.RightButton,Qt.MiddleButton):
            self._pan=None; self.win.restore_cursor(); return
        if self.win.mv and b==Qt.LeftButton: self.win.move_end(e); return
        super().mouseReleaseEvent(e)
        if b==Qt.LeftButton and self._erase0 is not None:
            p0=self._erase0; self._erase0=None
            if self.win.erase_mode: self.win.erase_rect(p0,e.position())
    def leaveEvent(self,e):
        self.win.clear_hover(); super().leaveEvent(e)
    # ESC는 Window의 창 전체 단축키(on_escape)에서 처리 — 포커스가 표 등에 있어도 동작

class HoleModel(QAbstractTableModel):
    """홀 목록을 가상 테이블로 표시 (수만 홀에서도 빠르게)."""
    HEAD=['순서','X (mm)','Y (mm)','직경 (mm)','Tool']
    def __init__(self,win): super().__init__(); self.win=win
    def rowCount(self,parent=QModelIndex()): return 0 if parent.isValid() else len(self.win.h)
    def columnCount(self,parent=QModelIndex()): return 0 if parent.isValid() else 5
    def data(self,index,role=Qt.DisplayRole):
        if not index.isValid() or role!=Qt.DisplayRole: return None
        i=index.row()
        if i>=len(self.win.h): return None
        x,y,d,t=self.win.h[i]
        return (str(i+1),f'{x:.6f}',f'{y:.6f}',f'{d:.4f}',str(t))[index.column()]
    def headerData(self,section,orientation,role=Qt.DisplayRole):
        if role==Qt.DisplayRole and orientation==Qt.Horizontal: return self.HEAD[section]
        return None
    def reload(self): self.beginResetModel(); self.endResetModel()

class Window(QMainWindow):
    MAX_HISTORY=20
    def __init__(self):
        super().__init__(); self.setWindowTitle(self.TITLE); self.resize(1360,860)
        self.h=[]; self.original=[]; self.history=[]; self.future=[]; self.path=None; self.over=[]; self.items=[]; self.warnings=[]; self.ov_items=[]; self.auto_mode='off'; self.measuring=False; self.m_a=None; self.m_tmp=[]; self.m_final=[]; self.style_mode='base'; self.show_overlap=False; self.h_tmp=[]; self.card_items=[]; self.arrow_segs=[]; self.arrow_heads=[]; self.draw_added=0; self.tool_count={}; self.tool_dia={}; self.tool_items={}; self.hl_tools=set(); self.hot=set(); self.move_mode=False; self.draw_mode=False; self.erase_mode=False; self.mv=None; self.draw_cfg={'tool':1,'dia':0.3,'snap':0.0}
        self.draw_insert=None; self.report=None; self.depth_map={}   # depth_map: depth_key(x,y,d) -> 'Z…' (G08 깊이 제어)
        self.sel=[]; self._ovl=None; self.slots=[]; self.slot_count={}   # slots: [x1,y1,x2,y2,직경,tool] (G85)
        self.scene=QGraphicsScene(self); self.setAcceptDrops(True); self.view=DrillView(self.scene,self); self.view.setAcceptDrops(True); self.view.viewport().setAcceptDrops(True); self.view.viewport().setMouseTracking(True); self.view.setRenderHint(QPainter.Antialiasing)
        self.view.setDragMode(QGraphicsView.RubberBandDrag); self.view.setFrameShape(QFrame.NoFrame)
        self.view.setTransformationAnchor(QGraphicsView.AnchorUnderMouse); self.view.setResizeAnchor(QGraphicsView.AnchorUnderMouse)
        self.model=HoleModel(self); self.table=QTableView(); self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows); self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.selectionModel().selectionChanged.connect(self.select_table); self.scene.selectionChanged.connect(self.select_scene)
        self.info=QListWidget(); self.info.itemChanged.connect(self.on_tool_check)
        left=QWidget(); left.setObjectName('leftPanel'); lv=QVBoxLayout(left); lv.setContentsMargins(0,0,0,8); lv.setSpacing(6)
        title=QLabel('공구 목록  (T코드)'); title.setObjectName('panelTitle'); lv.addWidget(title); lv.addWidget(self.info,1)
        btns=QHBoxLayout(); btns.setContentsMargins(8,0,8,0); btns.setSpacing(6)
        bclr=QPushButton('체크 해제'); bclr.setToolTip('모든 T코드 체크 해제'); bclr.clicked.connect(self.clear_tool_checks); btns.addWidget(bclr)
        bdel=QPushButton('체크 T코드 삭제'); bdel.setObjectName('danger'); bdel.setToolTip('체크한 T코드의 홀·슬롯 삭제 (실행 취소 가능)'); bdel.clicked.connect(self.delete_checked_tools); btns.addWidget(bdel)
        lv.addLayout(btns); left.setMinimumWidth(230)
        self.table.setAlternatingRowColors(True); self.table.verticalHeader().setVisible(False); self.table.horizontalHeader().setStretchLastSection(True)
        split=QSplitter(); split.setHandleWidth(1); split.addWidget(left); split.addWidget(self.view); split.addWidget(self.table); split.setSizes([250,1100,360]); split.setStretchFactor(1,1); self.setCentralWidget(split); self.table.setVisible(False)
        menus=[('파일',[('열기',self.load),('겹쳐 보기',self.overlay),('겹쳐 보기 모두 지우기',self.clear_layers),('CSV 가져오기',self.import_csv),('드릴 리포트 불러오기 (대조용)',self.open_report),('새 데이터',self.new),('드릴 데이터 저장 (다운로드)',self.save),('CSV로 저장',self.save_csv),('PNG 저장',self.png)]),
               ('편집',[('홀 추가 (직경 지정 → 클릭)',self.add),('좌표로 홀 추가...',self.add_by_coord),('선택 홀 수정',self.edit),('삭제',self.delete),('복제',self.duplicate),('실행 취소',self.undo),('다시 실행',self.redo),('미러...',self.mirror_dialog),('홀 그리기 설정...',self.draw_settings)]),
               ('보기',[('전체 맞춤',self.fit),('이동 모드',lambda:self.view.setDragMode(QGraphicsView.ScrollHandDrag)),('선택 모드',lambda:self.view.setDragMode(QGraphicsView.RubberBandDrag)),('순서 화살표 표시',self.show_order),('직경별 전체 순서 화살표',self.show_diameter),('화살표 지우기',self.clear_overlay)]),
               ('측정',[('두 홀 거리 측정 (클릭)',self.start_measure),('거리 측정 종료 (ESC)',self.stop_measure),('선택한 두 홀 거리',self.measure_selected),('측정 표시 지우기',self.clear_measure)]),
               ('분석',[('종합 정보',self.show_info),('오류 검사',self.check),('원본 비교',self.compare),('드릴 리포트 대조',self.show_report),('공구별 정렬',self.sort)])]
        view_menu=edit_menu=file_menu=None; self.menu_acts={}
        for name,actions in menus:
            menu=self.menuBar().addMenu(name)
            if name=='보기': view_menu=menu
            if name=='편집': edit_menu=menu
            if name=='파일': file_menu=menu
            for label,fn in actions:
                a=QAction(label,self); a.triggered.connect(lambda checked=False,f=fn:f()); menu.addAction(a); self.menu_acts[label]=a
        # ---- 읽기 해석 옵션: 단위 / 스텝앤리피트 (바꾸면 현재 파일을 다시 읽음) ----
        self.unit_mode='auto'; self.rep_mode='auto'; self.zero_mode='auto'; file_menu.addSeparator()
        for title,attr,modes in (('단위 지정해서 다시 열기',"unit_mode",UNIT_MODES),('0 생략 방식 지정해서 다시 열기',"zero_mode",ZERO_MODES),('스텝앤리피트 해석 바꿔서 다시 열기',"rep_mode",REP_MODES)):
            sub=file_menu.addMenu(title); g=QActionGroup(self); g.setExclusive(True)
            for mode,label in modes.items():
                a=QAction(label,self); a.setCheckable(True); a.setChecked(mode=='auto')
                a.triggered.connect(lambda checked=False,at=attr,m=mode:self.set_read_mode(at,m)); g.addAction(a); sub.addAction(a)
        edit_menu.addSeparator()
        self.act_draw=QAction('홀 그리기 모드 (클릭으로 홀 추가)',self); self.act_draw.setCheckable(True); self.act_draw.toggled.connect(self.set_draw_mode); edit_menu.addAction(self.act_draw)
        self.act_erase=QAction('범위 드래그 삭제 모드 (드래그한 범위의 홀 삭제)',self); self.act_erase.setCheckable(True); self.act_erase.toggled.connect(self.set_erase_mode); edit_menu.addAction(self.act_erase)
        a=QAction('체크한 T코드 삭제',self); a.triggered.connect(lambda checked=False:self.delete_checked_tools()); edit_menu.addAction(a); self.menu_acts['체크한 T코드 삭제']=a
        self.del_key=QShortcut(QKeySequence(Qt.Key_Delete),self); self.del_key.activated.connect(self.delete)   # Delete 키: 선택한 홀 삭제
        self.act_move=QAction('홀 드래그 이동 모드',self); self.act_move.setCheckable(True); self.act_move.toggled.connect(self.set_move_mode); edit_menu.addAction(self.act_move)
        view_menu.addSeparator(); grp=QActionGroup(self); grp.setExclusive(True)
        self.act_dia=QAction('같은 직경 순서',self); self.act_dia.setCheckable(True); self.act_dia.toggled.connect(self.set_dia_toggle)   # 툴바 버튼 = '선택 시 같은 직경 전체 순서 자동 표시' 켜기/끄기
        self.auto_actions={}
        for label,mode in (('자동 표시 끄기','off'),('선택 시 앞뒤 5홀 자동 표시','nb'),('선택 시 같은 직경 전체 순서 자동 표시','dia')):
            a=QAction(label,self); a.setCheckable(True); a.setChecked(mode=='off'); a.triggered.connect(lambda checked=False,m=mode:self.set_auto(m)); grp.addAction(a); view_menu.addAction(a); self.auto_actions[mode]=a
        view_menu.addSeparator(); g2=QActionGroup(self); g2.setExclusive(True)
        for label,mode in (('홀 표시: 기본','base'),('홀 표시: 양각 (채움, 반투명)','raised'),('홀 표시: 음각 (속 비움)','sunken')):
            a=QAction(label,self); a.setCheckable(True); a.setChecked(mode=='base'); a.triggered.connect(lambda checked=False,m=mode:self.set_style(m)); g2.addAction(a); view_menu.addAction(a)
        view_menu.addSeparator()
        self.act_warp=QAction('휠 확대/축소 시 커서도 화면 중앙으로 이동',self); self.act_warp.setCheckable(True); self.act_warp.setChecked(True); view_menu.addAction(self.act_warp)
        ova=QAction('중첩 홀 빨간색 강조',self); ova.setCheckable(True); ova.toggled.connect(self.set_overlap); view_menu.addAction(ova)
        tba=QAction('홀 목록 표 보기',self); tba.setCheckable(True); tba.toggled.connect(self.table.setVisible); view_menu.addAction(tba)
        for a in (ova,tba,self.act_draw,self.act_warp): self.menu_acts[a.text()]=a
        view_menu.addSeparator(); self.view_menu=view_menu
        self.arrow_timer=QTimer(self); self.arrow_timer.setSingleShot(True); self.arrow_timer.setInterval(120); self.arrow_timer.timeout.connect(self.build_arrows)
        # ---- 도구 모음: 넣을 수 있는 모든 동작(레지스트리) + 사용자가 고른 배치(설정에 저장) ----
        self.tb_reg={}          # key -> QAction
        def tb(key,icon,label,fn,tip,shortcut=None):
            a=QAction(make_icon(icon),label,self); a.setToolTip(tip+(f'  ({QKeySequence(shortcut).toString()})' if shortcut else '')); a.triggered.connect(lambda checked=False,f=fn:f())
            if shortcut: a.setShortcut(shortcut)
            self.tb_reg[key]=a; return a
        tb('open','open','열기',self.load,'드릴 파일 열기',QKeySequence.Open); tb('save','save','저장',self.save,'드릴 데이터 저장 (Excellon)',QKeySequence.Save)
        tb('undo','undo','실행 취소',self.undo,'실행 취소',QKeySequence.Undo); tb('redo','redo','다시 실행',self.redo,'다시 실행',QKeySequence.Redo)
        tb('fit','fit','전체 보기',self.fit,'전체 맞춤','F'); tb('add','add','홀 추가',self.add,'직경 입력 후 도면을 클릭해 홀 추가')
        for key,act,icon,label,tip in (('erase',self.act_erase,'erase','범위 삭제','드래그한 범위의 홀 삭제 (ESC: 종료)'),('move',self.act_move,'move','홀 이동','선택한 홀을 드래그로 이동 (ESC: 취소)'),
                                       ('dia',self.act_dia,'dia','직경 순서','선택 시 같은 직경 전체 순서 자동 표시 켜기/끄기 — 홀을 클릭하면 그 직경의 전체 가공 순서 표시, 다른 홀을 클릭하면 바뀜 (보기 메뉴와 연동)')):
            act.setIcon(make_icon(icon)); act.setIconText(label); act.setToolTip(tip); self.tb_reg[key]=act
        tb('mirror','mirror','미러',self.mirror_dialog,'좌우/상하/점대칭 미러'); tb('measure','measure','거리 측정',self.start_measure,'두 홀을 클릭해 거리 측정 (ESC: 종료)')
        tb('order','order','가공 순서',self.show_order,'가공 순서 화살표 표시'); tb('info','info','종합 정보',self.show_info,'파일 요약 · 공구별 홀 수 · 오류 검사')
        # 메뉴 기능도 도구 모음에 넣을 수 있게 (위 버튼과 같은 기능은 제외)
        same={'열기','드릴 데이터 저장 (다운로드)','실행 취소','다시 실행','전체 맞춤','홀 추가 (직경 지정 → 클릭)','미러...','두 홀 거리 측정 (클릭)','순서 화살표 표시','종합 정보'}
        for label,a in self.menu_acts.items():
            if label in same: continue
            short=re.sub(r'\s*\(.*?\)','',label).replace('...','').strip()
            if a.icon().isNull(): a.setIcon(letter_icon(short))
            a.setIconText(short); a.setToolTip(label); self.tb_reg['m:'+label]=a
        self.addActions(list(self.tb_reg.values()))            # 도구 모음에서 빼도 단축키는 계속 동작
        self.bar=QToolBar('도구 모음',self); self.bar.setObjectName('mainToolbar'); self.bar.setMovable(False)
        self.bar.setContextMenuPolicy(Qt.CustomContextMenu); self.bar.customContextMenuRequested.connect(self.toolbar_menu)
        self.settings=QSettings('PCBDrillMaster','PCB DRILL MASTER'); self.load_toolbar()
        a=self.bar.toggleViewAction(); a.setText('도구 모음 보이기'); self.view_menu.addAction(a)
        a=QAction('도구 모음 편집...',self); a.triggered.connect(lambda checked=False:self.edit_toolbar()); self.view_menu.addAction(a)
        # --- 상태 표시줄 (CAM 스타일 고정 칸) ---
        sb=self.statusBar(); sb.setSizeGripEnabled(False)
        self.lbl_count=QLabel('홀 0'); self.lbl_xy=QLabel('X  —    Y  —'); self.lbl_zoom=QLabel('배율 —'); self.lbl_badge=QLabel('검증용 · CNC 투입 전 원본 대조'); self.lbl_badge.setObjectName('warnBadge')
        self.lbl_xy.setMinimumWidth(250); self.lbl_zoom.setMinimumWidth(130); self.lbl_count.setMinimumWidth(150)
        for wdg in (self.lbl_count,self.lbl_xy,self.lbl_zoom,self.lbl_badge): sb.addPermanentWidget(wdg)
        self.esc=QShortcut(QKeySequence(Qt.Key_Escape),self); self.esc.setContext(Qt.WindowShortcut); self.esc.activated.connect(self.on_escape)
        self.statusBar().showMessage('준비'); self.refresh()
    TB_DEFAULT=['open','save','|','undo','redo','|','fit','|','add','erase','move','mirror','|','measure','order','dia','|','info']
    TB_STYLES=[('아이콘 + 글자 (아래)',Qt.ToolButtonTextUnderIcon),('아이콘 + 글자 (옆)',Qt.ToolButtonTextBesideIcon),('아이콘만',Qt.ToolButtonIconOnly),('글자만',Qt.ToolButtonTextOnly)]
    TB_SIZES=[('작게',16),('보통',22),('크게',30)]
    TB_AREAS=[('위',Qt.TopToolBarArea),('왼쪽',Qt.LeftToolBarArea),('오른쪽',Qt.RightToolBarArea),('아래',Qt.BottomToolBarArea)]
    def load_toolbar(self):
        st=self.settings
        items=st.value('toolbar/items',None)
        if isinstance(items,str): items=[items]
        items=[k for k in (items or self.TB_DEFAULT) if k=='|' or k in self.tb_reg] or list(self.TB_DEFAULT)
        def idx(key,n,default):
            try: v=int(st.value(key,default)); return v if 0<=v<n else default
            except Exception: return default
        self.apply_toolbar(items,idx('toolbar/style',len(self.TB_STYLES),0),idx('toolbar/size',len(self.TB_SIZES),1),idx('toolbar/area',len(self.TB_AREAS),0))
    def apply_toolbar(self,items,style,size,area,save=False):
        self.tb_items=list(items); self.tb_style=style; self.tb_size=size; self.tb_area=area
        b=self.bar; b.clear()
        for k in items:
            if k=='|': b.addSeparator()
            elif k in self.tb_reg: b.addAction(self.tb_reg[k])
        b.setToolButtonStyle(self.TB_STYLES[style][1]); sz=self.TB_SIZES[size][1]; b.setIconSize(QSize(sz,sz))
        self.removeToolBar(b); self.addToolBar(self.TB_AREAS[area][1],b); b.show()
        if save:
            st=self.settings; st.setValue('toolbar/items',list(items)); st.setValue('toolbar/style',style); st.setValue('toolbar/size',size); st.setValue('toolbar/area',area); st.sync()
    def toolbar_menu(self,pos):
        m=QMenu(self); m.addAction('도구 모음 편집...',self.edit_toolbar)
        a=self.bar.actionAt(pos)
        if a is not None:
            key=next((k for k,v in self.tb_reg.items() if v is a),None)
            if key: m.addAction(f'"{a.iconText()}" 버튼 빼기',lambda k=key: self.apply_toolbar([x for x in self.tb_items if x!=k],self.tb_style,self.tb_size,self.tb_area,save=True))
        m.addSeparator(); m.addAction('도구 모음 숨기기',lambda: self.bar.setVisible(False))
        m.exec(self.bar.mapToGlobal(pos))
    def edit_toolbar(self):
        d=ToolbarEditor(self)
        if d.exec(): self.apply_toolbar(d.result_items(),d.style.currentIndex(),d.size.currentIndex(),d.area.currentIndex(),save=True); self.statusBar().showMessage('도구 모음을 바꿨습니다 (다음 실행 때도 유지)')
    def update_coords(self,pos):
        pt=self.view.mapToScene(pos.toPoint()); self.lbl_xy.setText(f'X {pt.x():10.3f}   Y {-pt.y():10.3f}  mm')
    def update_zoom(self):
        sc=abs(self.view.transform().m11()); self.lbl_zoom.setText(f'1 mm = {sc:,.1f} px' if sc>=1 else f'1 px = {1/sc:,.2f} mm' if sc>0 else '배율 —')
    def on_escape(self):
        """ESC: 측정 종료 → 이동 취소 → 그리기 종료 → 정보 카드/호버 닫기 (우선순위 순)."""
        if self.measuring: return self.stop_measure()
        if self.mv: return self.cancel_move()
        if self.draw_mode: return self.act_draw.setChecked(False)
        if self.erase_mode: return self.act_erase.setChecked(False)
        if self.auto_mode=='dia': return self.act_dia.setChecked(False)
        self.clear_card(); self.clear_hover()
    def wheel(self,e):
        """휠 확대/축소: 커서가 가리킨 곳을 항상 화면 중앙으로 이동 (도면 가장자리·축소 상태에서도).
        커서도 화면 중앙으로 옮겨서, 휠을 계속 돌리면 같은 지점을 기준으로 확대/축소됨 (보기 메뉴에서 끌 수 있음)."""
        dy=e.angleDelta().y()
        if dy==0: return
        v=self.view; f=1.2 if dy>0 else 1/1.2
        pt=v.mapToScene(e.position().toPoint())
        v.scale(f,f)
        self.center_on_point(pt)
        if self.act_warp.isChecked():
            QCursor.setPos(v.viewport().mapToGlobal(v.viewport().rect().center()))
        self.arrow_timer.start()               # 확대/축소 후 화살표 간격을 다시 계산 (잠시 멈추면 실행)
        self.update_zoom()
    def center_on_point(self,pt):
        """pt를 화면 중앙에 놓음. 씬 범위가 모자라면(가장자리/축소) 중앙 정렬이 가능하도록 씬 범위를 넓힘."""
        v=self.view; vp=v.viewport(); t=v.transform()
        sx=abs(t.m11()) or 1.0; sy=abs(t.m22()) or 1.0
        w=vp.width()/sx; h=vp.height()/sy
        need=QRectF(pt.x()-w,pt.y()-h,2*w,2*h)
        sr=self.scene.sceneRect()
        if not sr.contains(need): self.scene.setSceneRect(sr.united(need))
        v.centerOn(pt); v.centerOn(pt)        # 두 번째: 씬 범위 변경으로 스크롤바가 생겨 화면 크기가 바뀐 경우 보정
    def error(self,e): QMessageBox.warning(self,'확인',str(e))
    # ---- 실행 취소 / 다시 실행: 홀 목록 + 원본 + 파일 경로를 함께 복원 ----
    # over/warnings는 항상 새 리스트로 교체되므로(제자리 수정 없음) 참조만 저장해도 안전
    # 홀 목록은 array('d')로 압축 저장 (리스트 복사 대비 메모리 약 1/3)
    @staticmethod
    def pack(h): return array('d',chain.from_iterable(h))
    @staticmethod
    def unpack(a):
        it=iter(a); return [[x,y,d,int(t)] for x,y,d,t in zip(it,it,it,it)]
    def state(self): return (self.pack(self.h),self.original,self.path,self.over,self.warnings,[r[:] for r in self.slots],self.depth_map)
    def restore(self,s):
        h,self.original,self.path,self.over,self.warnings,sl,self.depth_map=s; self.h=self.unpack(h); self.slots=[r[:] for r in sl]
        self.setWindowTitle(f'{self.TITLE} — {self.path.name}' if self.path else self.TITLE)
    def snap(self):
        self.history.append(self.state()); del self.history[:-self.MAX_HISTORY]; self.future.clear()
    def undo(self):
        if self.history: self.future.append(self.state()); self.restore(self.history.pop()); self.refresh()
    def redo(self):
        if self.future: self.history.append(self.state()); self.restore(self.future.pop()); self.refresh()
    def info_data(self):
        n=len(self.h); tools={}
        for x,y,d,t in self.h:
            e=tools.setdefault(t,[0,set()]); e[0]+=1; e[1].add(round(d,4))
        if n:
            xs=[h[0] for h in self.h]; ys=[h[1] for h in self.h]; x0,x1,y0,y1=min(xs),max(xs),min(ys),max(ys)
            rng=f'X: {x0:.3f} ~ {x1:.3f} mm (폭 {x1-x0:.3f})\nY: {y0:.3f} ~ {y1:.3f} mm (높이 {y1-y0:.3f})\n※ 홀이 분포한 범위이며 기판 외곽선이 아님'
        else: rng='데이터 없음'
        sc={}
        for r in self.slots:
            d,t=r[4],r[5]; e=tools.setdefault(t,[0,set()]); e[1].add(round(d,4)); sc[t]=sc.get(t,0)+1
        summary=f'파일: {self.path.name if self.path else "(없음)"}\n총 홀 수: {n:,}'+''.join(f'  + {lab} {k:,}개' for lab,k in zip(('슬롯(G85)','원형 가공(G84)'),self.route_counts()) if k)+(f'\n깊이 제어(G08) 홀: {sum(1 for h in self.h if self.depth_of(h)):,}개' if self.depth_map else '')+f'\n공구 종류: {len(tools)}개\n'+rng
        rows=[(f'T{t:02d}',' / '.join(f'{d:.4f}' for d in sorted(e[1])),f'{e[0]:,}'+(f'  (+슬롯/원형 {sc[t]:,})' if t in sc else '')) for t,e in sorted(tools.items())]
        errs,warns=self.split_issues(self.issue_items())
        issue_text=(f'오류 {len(errs):,}건 (저장 차단) / 경고 {len(warns):,}건 (확인 후 저장 가능)\n'+'\n'.join((errs+warns)[:100])) if errs or warns else '문제 없음 (중복 좌표 / 비정상 값 / 공구 직경 불일치 검사 통과)\n※ 외곽·장비 적합성은 검사하지 않음'
        pairs=self.overlaps() if len(self.h)<=150000 else None
        if pairs is not None: issue_text+=f'\n\n[중첩 홀] {len(pairs):,}쌍 (중심 거리 < 반지름 합)'+(''.join(f'\n  #{i+1} ↔ #{j+1}' for i,j in pairs[:20])+('\n  ...' if len(pairs)>20 else '') if pairs else ' — 없음')+'\n※ 보기 > 중첩 홀 빨간색 강조로 도면에서 확인'
        notes='\n'.join(self.warnings) if self.warnings else '파서 경고 없음'
        notes+=f'\n\n[원본 비교]\n원본 {len(self.original):,}홀 / 현재 {n:,}홀\n순서 포함 완전 일치: {"예" if self.original==self.h else "아니오 (편집됨)"}'
        return summary,rows,issue_text,notes
    def show_info(self):
        summary,rows,issue_text,notes=self.info_data()
        d=QDialog(self); d.setWindowTitle('종합 정보'); d.resize(620,800); lay=QVBoxLayout(d)
        lay.addWidget(QLabel('<b>파일 요약</b>')); lab=QLabel(summary); lab.setTextInteractionFlags(Qt.TextSelectableByMouse); lay.addWidget(lab)
        lay.addWidget(QLabel('<b>공구별 홀 수 / 직경</b>'))
        tb=QTableWidget(len(rows),3); tb.setHorizontalHeaderLabels(['Tool','직경 (mm)','홀 수']); tb.setEditTriggers(QAbstractItemView.NoEditTriggers)
        tb.verticalHeader().setVisible(False); tb.setAlternatingRowColors(True); tb.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch); tb.setSelectionBehavior(QAbstractItemView.SelectRows)
        for i,r in enumerate(rows):
            for j,v in enumerate(r): tb.setItem(i,j,QTableWidgetItem(v))
        lay.addWidget(tb,3)
        lay.addWidget(QLabel('<b>오류 검사</b>')); e=QPlainTextEdit(issue_text); e.setReadOnly(True); lay.addWidget(e,1)
        lay.addWidget(QLabel('<b>파서 경고 / 원본 비교</b>')); nt=QPlainTextEdit(notes); nt.setReadOnly(True); lay.addWidget(nt,2)
        b=QPushButton('닫기'); b.clicked.connect(d.accept); lay.addWidget(b); d.exec()
    TITLE=f'{APP_NAME}  v{APP_VERSION}'
    HL_COLOR='#ffffff'; MOVE_MAX=5000; BASE_COLOR='#4dd2ff'; LAYER_COLORS=['#ff9f43','#e056fd','#2ed573','#ffd32a','#ff6b6b','#a29bfe']
    def load(self):
        p,_=QFileDialog.getOpenFileName(self,'드릴 파일 열기','','All (*)')   # 확장자가 제각각이라 항상 모든 파일 표시
        if p: self.load_path(p)
    def load_path(self,p):
        if is_report(p): return self.load_report(p)
        try:
            dm={}; h,w,sl=parse(p,self.unit_mode,self.rep_mode,self.zero_mode,depths=dm); self.snap(); self.h=h; self.slots=sl; self.depth_map=dm; self.nodepth_keys={depth_key(*q[:3]) for q in h if depth_key(*q[:3]) not in dm} if dm else set(); self.original=[r[:] for r in h]; self.path=Path(p); self.over=[]; self.warnings=w
            self.setWindowTitle(f'{self.TITLE} — {Path(p).name}'); self.refresh(); self.fit(); self.show_info()
            if self.report: self.show_report()                         # 리포트가 있으면 새 데이터와 바로 대조
        except Exception as e: self.error(e)
    # ---- 드릴 리포트(공구 사용 내역서): 좌표가 없으므로 드릴 데이터와 공구별 직경·홀 수 대조용 ----
    def open_report(self):
        p,_=QFileDialog.getOpenFileName(self,'드릴 리포트 불러오기','','All (*)')
        if p: self.load_report(p)
    def load_report(self,p):
        try: self.report=parse_report(p)
        except Exception as e: return self.error(f'드릴 리포트를 읽을 수 없습니다: {e}')
        self.fill_legend(); self.statusBar().showMessage(f'드릴 리포트 불러옴: {self.report["name"]} (공구 {len(self.report["tools"])}개) — 좌표가 없는 파일이라 도면은 바뀌지 않음, 드릴 데이터와 대조')
        self.show_report()
    def clear_report(self):
        self.report=None; self.fill_legend(); self.statusBar().showMessage('드릴 리포트 대조 해제')
    def report_rows(self):
        """[(T, 리포트직경, 데이터직경, 리포트홀수, 데이터홀수, 결과, 비고)]."""
        rp=self.report['tools']; cnt={}; dia={}
        for h in self.h: cnt[h[3]]=cnt.get(h[3],0)+1; dia.setdefault(h[3],h[2])
        for r in self.slots: cnt[r[5]]=cnt.get(r[5],0)+1; dia.setdefault(r[5],r[4])
        rows=[]
        for t in sorted(set(rp)|set(cnt)):
            rs,rh,rm=rp.get(t,(None,None,''))
            ds=dia.get(t); dh=cnt.get(t)
            if not self.h and not self.slots: res='데이터 없음'
            elif rs is None: res='리포트에 없음'
            elif ds is None: res='데이터에 없음'
            else:
                bad=[]
                if abs(rs-ds)>0.0015: bad.append('직경')
                if rh!=dh: bad.append('홀 수')
                res='일치' if not bad else ' · '.join(bad)+' 다름'
            rows.append((t,rs,ds,rh,dh,res,rm))
        return rows
    def show_report(self):
        if not self.report: return self.error('드릴 리포트를 먼저 불러오세요 (파일 > 드릴 리포트 불러오기)')
        R=self.report; rows=self.report_rows(); has=bool(self.h or self.slots)
        ok=sum(1 for r in rows if r[5]=='일치'); bad=[r for r in rows if r[5] not in ('일치','데이터 없음')]
        d=QDialog(self); d.setWindowTitle(f'드릴 리포트 대조 — {R["name"]}'); d.resize(860,760); lay=QVBoxLayout(d)
        lay.addWidget(QLabel('<b>리포트 정보</b>  <span style="color:%s">(좌표가 없는 공구 사용 내역서 — 도면은 드릴 데이터로 표시)</span>'%MUTED))
        meta=QLabel('\n'.join(f'{k} : {v}' for k,v in R['meta']) or '(없음)'); meta.setTextInteractionFlags(Qt.TextSelectableByMouse); lay.addWidget(meta)
        if has:
            total=len(self.h)+len(self.slots)
            msg=f'대조 결과: 공구 {len(rows)}개 중 일치 {ok}개, 다름 {len(bad)}개  ·  홀 합계 리포트 {R["total"] if R["total"] is not None else sum(v[1] for v in R["tools"].values()):,} / 데이터 {total:,}'
        else: msg='드릴 데이터가 열려 있지 않습니다. 같은 제품의 드릴 데이터를 열면 공구별로 자동 대조합니다.'
        res=QLabel(f'<b>{msg}</b>'); res.setStyleSheet('color:%s'%('#f5a524' if bad else '#3ccf6e' if has else TEXT)); lay.addWidget(res)
        tb=QTableWidget(len(rows),7); tb.setHorizontalHeaderLabels(['Tool','리포트 직경','데이터 직경','리포트 홀 수','데이터 홀 수','결과','비고']); tb.setEditTriggers(QAbstractItemView.NoEditTriggers)
        tb.verticalHeader().setVisible(False); tb.setAlternatingRowColors(True); tb.setSelectionBehavior(QAbstractItemView.SelectRows)
        fmt=lambda v,f: '—' if v is None else format(v,f)
        for i,(t,rs,ds,rh,dh,rr,rm) in enumerate(rows):
            vals=[f'T{t:02d}',fmt(rs,'.3f'),fmt(ds,'.3f'),fmt(rh,','),fmt(dh,','),rr,rm]
            for j,v in enumerate(vals):
                it=QTableWidgetItem(v)
                if j==5 and rr not in ('일치','데이터 없음'): it.setForeground(QBrush(QColor('#f5a524')))
                if j==5 and rr=='일치': it.setForeground(QBrush(QColor('#3ccf6e')))
                tb.setItem(i,j,it)
        hh=tb.horizontalHeader(); hh.setSectionResizeMode(QHeaderView.ResizeToContents); hh.setStretchLastSection(True); lay.addWidget(tb,1)
        bb=QHBoxLayout(); b1=QPushButton('리포트 대조 해제'); b1.clicked.connect(lambda: (self.clear_report(),d.accept())); bb.addWidget(b1); bb.addStretch()
        b2=QPushButton('닫기'); b2.clicked.connect(d.accept); bb.addWidget(b2); lay.addLayout(bb); d.exec()
    def set_read_mode(self,attr,mode):
        setattr(self,attr,mode)
        label={'unit_mode':UNIT_MODES,'zero_mode':ZERO_MODES,'rep_mode':REP_MODES}[attr][mode]
        if self.path and self.path.is_file():
            if self.h!=self.original and QMessageBox.question(self,'다시 열기',f'편집한 내용이 있습니다. "{label}"(으)로 다시 읽으면 편집 내용은 사라집니다(실행 취소로 복구 가능). 계속할까요?')!=QMessageBox.Yes: return
            self.load_path(str(self.path)); self.statusBar().showMessage(f'{label}(으)로 다시 읽음: {self.path.name}')
        else: self.statusBar().showMessage(f'다음에 여는 파일부터 적용: {label}')
    def overlay(self):
        p,_=QFileDialog.getOpenFileName(self,'비교 파일 (겹쳐 보기)','','All (*)')
        if p: self.overlay_path(p)
    def overlay_path(self,p):
        try:
            h,w,sl=parse(p,self.unit_mode,self.rep_mode,self.zero_mode); self.snap(); k=len(self.over); self.over=self.over+[{'name':Path(p).name,'holes':h,'slots':sl,'color':self.LAYER_COLORS[k%len(self.LAYER_COLORS)]}]; self.warnings=self.warnings+[f'[겹쳐보기 {k+1}] '+x for x in w]; self.refresh(); self.fit(); self.show_info()
        except Exception as e: self.error(e)
    # ---- 파일 드래그 앤 드롭 ----
    def dragEnterEvent(self,e):
        if e.mimeData().hasUrls(): e.acceptProposedAction()
        else: e.ignore()
    def dragMoveEvent(self,e): self.dragEnterEvent(e)
    def dropEvent(self,e):
        paths=[u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        shift=bool(e.modifiers() & Qt.ShiftModifier)
        e.acceptProposedAction()
        QTimer.singleShot(0,lambda: self.open_dropped(paths,shift))   # 탐색기가 멈추지 않도록 드롭 처리를 끝낸 뒤 실행
    def open_dropped(self,paths,shift=False):
        if not paths: return self.error('로컬 파일만 열 수 있습니다')
        pp=Path(paths[0])
        if not pp.is_file(): return self.error(f'파일이 아닙니다: {pp}')
        if pp.suffix.lower()=='.csv': self.import_csv_path(str(pp))
        elif shift: self.overlay_path(str(pp))
        else: self.load_path(str(pp))
        if len(paths)>1: self.statusBar().showMessage(f'파일 {len(paths)}개 중 첫 번째({pp.name})만 열었습니다')
    def new(self): self.snap(); self.h=[]; self.slots=[]; self.depth_map={}; self.original=[]; self.path=None; self.over=[]; self.warnings=[]; self.setWindowTitle(self.TITLE); self.refresh()
    def import_csv(self):
        p,_=QFileDialog.getOpenFileName(self,'CSV','','CSV (*.csv)')
        if p: self.import_csv_path(p)
    def import_csv_path(self,p):
        try:
            with open(p,encoding='utf-8-sig') as f: h=[[float(r['x']),float(r['y']),float(r['diameter']),int(r['tool'])] for r in csv.DictReader(f)]
            self.snap(); self.h.extend(h); self.refresh(); self.fit()
        except Exception as e: self.error(e)
    def make_style(self,c,layer=False,hot=False):
        """홀 그리기 스타일. 양각=반투명 채움+밝은 테두리, 음각=속을 어둡게 비우고 테두리만. 반투명이라 겹침이 진하게 보임."""
        m=self.style_mode
        if m=='raised': fill=QColor(c); fill.setAlpha(150); edge=c.lighter(170); w=1.2
        elif m=='sunken': fill=QColor(4,8,16,150); edge=QColor(c); w=1.6
        elif layer: fill=QColor(c); fill.setAlpha(60); edge=QColor(c); w=1.6
        else: fill=QColor(c); edge=QColor(c); w=1.0
        if hot: edge=QColor('#ff3b3b'); w=max(w,2.0)
        pen=QPen(edge); pen.setCosmetic(True); pen.setWidthF(w); return pen,QBrush(fill)
    def set_style(self,mode): self.style_mode=mode; self.refresh()
    def set_overlap(self,on): self.show_overlap=bool(on); self.refresh()
    def clear_layers(self):
        if not self.over: return
        self.snap(); self.over=[]; self.refresh()
    def overlaps(self):
        """find_overlaps 결과를 캐시 (데이터가 바뀌면 refresh/add_hole_fast에서 무효화)."""
        if self._ovl is None: self._ovl=self.find_overlaps()
        return self._ovl
    def find_overlaps(self):
        """중심 거리 < 반지름 합인 홀 쌍 [(i,j)] (i<j, 정렬됨). 격자 해시 + 앞쪽 이웃 칸만 비교(쌍마다 1회)."""
        hs=self.h
        if len(hs)<2: return []
        cell=max(max(h[2] for h in hs),1e-6); grid={}
        for i,(x,y,d,_) in enumerate(hs): grid.setdefault((int(x//cell),int(y//cell)),[]).append((i,x,y,d*0.5))
        out=[]; app=out.append
        def cmp(A,B):
            for i,xi,yi,ri in A:
                for j,xj,yj,rj in B:
                    s=ri+rj-1e-6
                    if s>0:
                        dx=xi-xj; dy=yi-yj
                        if dx*dx+dy*dy<s*s: app((i,j) if i<j else (j,i))
        for (cx,cy),A in grid.items():
            for a in range(len(A)-1): cmp(A[a:a+1],A[a+1:])
            for k in ((cx+1,cy-1),(cx+1,cy),(cx+1,cy+1),(cx,cy+1)):
                B=grid.get(k)
                if B: cmp(A,B)
        out.sort(); return out
    def tool_style(self,t,hot=False):
        if t in self.hl_tools: c=QColor(self.HL_COLOR)
        elif self.over: c=QColor(self.BASE_COLOR)
        else: c=QColor.fromHsv((t*67)%360,190,240)
        return self.make_style(c,hot=hot)
    def fill_legend(self):
        self.info.blockSignals(True); self.info.clear(); layers=self.over
        if layers:
            self.legend_header('겹쳐 보기')
            it=QListWidgetItem(swatch_icon(self.BASE_COLOR),f'기준: {self.path.name if self.path else "현재 데이터"} ({len(self.h):,}홀)'); self.info.addItem(it)
            for k,L in enumerate(layers):
                it=QListWidgetItem(swatch_icon(L['color']),f'겹침{k+1}: {L["name"]} ({len(L["holes"]):,}홀)'); self.info.addItem(it)
            self.legend_note('채움 = 기준, 링 = 겹침 파일'); self.legend_header('공구별')
        for t in sorted(set(self.tool_count)|set(self.slot_count)):
            n=self.tool_count.get(t,0); k=self.slot_count.get(t,0)
            col=self.BASE_COLOR if self.over else QColor.fromHsv((t*67)%360,190,240).name()
            it=QListWidgetItem(swatch_icon(col),f'T{t:02d}   Ø{self.tool_dia.get(t,0):.3f}   {n:,}홀'+(f' + 슬롯·원형 {k:,}' if k else '')); it.setData(Qt.UserRole,t)
            rp=self.report['tools'].get(t) if self.report else None
            it.setToolTip(f'T{t:02d}  직경 {self.tool_dia.get(t,0):.4f} mm\n홀 {n:,}개'+(f'\n슬롯·원형 {k:,}개' if k else '')+(f'\n리포트: Ø{rp[0]:.3f} · {rp[1]:,}홀'+(f' · {rp[2]}' if rp[2] else '') if rp else '')+'\n체크 → 흰색 강조')
            if rp and (abs(rp[0]-self.tool_dia.get(t,0))>0.0015 or rp[1]!=n+k): it.setForeground(QBrush(QColor('#f5a524')))   # 리포트와 다르면 주황
            it.setFlags(it.flags()|Qt.ItemIsUserCheckable); it.setCheckState(Qt.Checked if t in self.hl_tools else Qt.Unchecked); self.info.addItem(it)
        if self.tool_count or self.slot_count: self.legend_note('체크 → 흰색 강조 (여러 개 가능)')
        else: self.legend_note('파일 > 열기 또는 창에 파일을 끌어다 놓으세요')
        self.info.blockSignals(False)
    def legend_header(self,text):
        it=QListWidgetItem(text.upper()); it.setFlags(Qt.NoItemFlags); f=it.font(); f.setBold(True); f.setPointSizeF(8); it.setFont(f); it.setForeground(QBrush(QColor(MUTED))); self.info.addItem(it)
    def legend_note(self,text):
        it=QListWidgetItem(text); it.setFlags(Qt.NoItemFlags); f=it.font(); f.setPointSizeF(8); it.setFont(f); it.setForeground(QBrush(QColor(MUTED))); self.info.addItem(it)
    def on_tool_check(self,item):
        t=item.data(Qt.UserRole)
        if t is not None: self.set_tool_checked(int(t),item.checkState()==Qt.Checked)
    def restyle_tool(self,t):
        pen,brush=self.tool_style(t)
        for i,it in self.tool_items.get(t,[]):
            if i not in self.hot: it.setPen(pen); it.setBrush(brush)
    def set_tool_checked(self,t,on):
        if on==(t in self.hl_tools): return
        (self.hl_tools.add if on else self.hl_tools.discard)(t); self.bulk(); self.restyle_tool(t)
        if self.hl_tools:
            ts=sorted(self.hl_tools); n=sum(self.tool_count.get(x,0) for x in ts); k=sum(self.slot_count.get(x,0) for x in ts)
            self.statusBar().showMessage('체크(흰색): '+', '.join(f'T{x:02d}' for x in ts)+f' | {n:,}홀'+(f' + 슬롯·원형 {k:,}' if k else '')+' | [체크한 T코드 삭제]로 삭제 가능')
        else: self.statusBar().showMessage('T코드 체크 해제')
    def set_tool_highlight(self,t): self.set_tool_checked(t,t not in self.hl_tools); self.fill_legend()   # 토글 (이전 API 호환)
    def clear_tool_checks(self):
        old=set(self.hl_tools); self.hl_tools.clear(); self.bulk()
        for t in old: self.restyle_tool(t)
        self.fill_legend(); self.statusBar().showMessage('T코드 체크 모두 해제')
    def delete_checked_tools(self):
        ts=sorted(self.hl_tools)
        if not ts: return self.error('삭제할 T코드를 왼쪽 목록에서 체크하세요')
        n=sum(1 for h in self.h if h[3] in self.hl_tools); k=sum(1 for r in self.slots if r[5] in self.hl_tools)
        msg=', '.join(f'T{t:02d}' for t in ts)+f' 의 홀 {n:,}개'+(f'와 슬롯·원형 {k:,}개' if k else '')+'를 삭제할까요?\n(실행 취소로 되돌릴 수 있음)'
        if QMessageBox.question(self,'T코드 삭제',msg)!=QMessageBox.Yes: return
        self.snap(); keep=self.hl_tools
        self.h=[h for h in self.h if h[3] not in keep]; self.slots=[r for r in self.slots if r[5] not in keep]; self.hl_tools=set()
        self.refresh(); self.statusBar().showMessage(f'{", ".join(f"T{t:02d}" for t in ts)} 삭제: 홀 {n:,}개'+(f', 슬롯·원형 {k:,}개' if k else '')+' | 실행 취소 가능')
    # ---- 대량 갱신: 항목마다 화면 영역을 계산하지 않도록 잠시 전체 화면 갱신 모드로 (약 10배 빠름) ----
    def bulk(self):
        v=self.view
        if v.viewportUpdateMode()!=QGraphicsView.FullViewportUpdate:
            v.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)
            QTimer.singleShot(0,lambda: v.setViewportUpdateMode(QGraphicsView.MinimalViewportUpdate))   # 대기 중인 갱신 처리 후 복귀
    def data_rect(self):
        """홀 데이터(기준+겹쳐 보기)의 범위를 씬 좌표로 계산 (itemsBoundingRect보다 빠르고 화살표/라벨 영향 없음)."""
        hs=[self.h]+[L['holes'] for L in self.over]; x0=y0=math.inf; x1=y1=-math.inf
        for H in hs:
            if not H: continue
            r=max(h[2] for h in H)/2
            x0=min(x0,min(h[0] for h in H)-r); x1=max(x1,max(h[0] for h in H)+r)
            y0=min(y0,min(h[1] for h in H)-r); y1=max(y1,max(h[1] for h in H)+r)
        for S in [self.slots]+[L.get('slots',[]) for L in self.over]:
            for q in S:
                a,b,c,e,d=q[:5]; r=(q[6]/2 if len(q)>6 else d/2); x0=min(x0,a-r,c-r); x1=max(x1,a+r,c+r); y0=min(y0,b-r,e-r); y1=max(y1,b+r,e+r)
        if x0==math.inf: return QRectF()
        return QRectF(x0,-y1,x1-x0,y1-y0)   # 씬에서는 Y가 뒤집혀 있음
    def route_path(self,r):
        """슬롯(6개 값) 또는 원형 가공(7개 값, 마지막=원 지름)의 가공 영역 모양."""
        if len(r)>6:                                   # 원형 가공: G84 X# = 완성 구멍 지름 → 그 지름의 원
            c=QPainterPath(); c.addEllipse(QPointF(r[0],-r[1]),r[6]/2,r[6]/2); return c
        return self.slot_path(*r[:5])
    def route_counts(self):
        ns=sum(1 for r in self.slots if len(r)==6); return ns,len(self.slots)-ns
    def route_text(self,sep=' + '):
        ns,nc=self.route_counts()
        return (f'{sep}슬롯 {ns:,}' if ns else '')+(f'{sep}원형 {nc:,}' if nc else '')
    @staticmethod
    def slot_path(x1,y1,x2,y2,d):
        """슬롯(장공) 외곽: 시작→끝 선분을 직경 폭·둥근 끝으로 두껍게 만든 모양 (씬 좌표, Y 반전)."""
        c=QPainterPath(QPointF(x1,-y1)); c.lineTo(x2,-y2)
        if abs(x1-x2)<1e-12 and abs(y1-y2)<1e-12: c=QPainterPath(); c.addEllipse(QPointF(x1,-y1),d/2,d/2); return c
        st=QPainterPathStroker(); st.setWidth(d); st.setCapStyle(Qt.RoundCap); st.setCurveThreshold(0.001); p=st.createStroke(c); p.setFillRule(Qt.WindingFill); return p
    def pad_scene_rect(self,r=None):
        r=self.data_rect() if r is None else r
        if r.isNull() or not r.isValid(): self.scene.setSceneRect(QRectF(-300,-300,600,600))
        else:
            w=max(r.width(),1.0); h=max(r.height(),1.0)
            self.scene.setSceneRect(r.adjusted(-w,-h,w,h))   # 화면 이동 여유
    def new_scene(self):
        """scene.clear()는 항목을 하나씩 제거해 수만 홀에서 수 초 걸림 → 새 씬으로 교체하고 이전 씬은 나중에 통째로 삭제."""
        old=self.scene; self.scene=QGraphicsScene(self); self.scene.selectionChanged.connect(self.select_scene)
        self.view.setScene(self.scene)
        if old is not None: old.blockSignals(True); old.deleteLater()
    def refresh(self):
        sm=self.table.selectionModel(); sm.blockSignals(True); self.view.setUpdatesEnabled(False)
        self._ovl=None; self.sel=[]; self.new_scene(); self.scene.blockSignals(True)
        self.items=[]; self.ov_items=[]; self.m_tmp=[]; self.m_final=[]; self.m_a=None; self.h_tmp=[]; self.card_items=[]; self.mv=None; self.arrow_heads=[]; self.arrow_segs=[]; self.tool_items={}; counts={}; diam={}; styles={}
        self.hl_tools&={h[3] for h in self.h}|{r[5] for r in self.slots}       # 없어진 T코드는 체크 해제
        layers=self.over
        hot=set(i for pr in self.overlaps() for i in pr) if self.show_overlap else set(); self.hot=hot
        add=self.scene.addEllipse; sel_flag=QGraphicsItem.ItemIsSelectable; items=self.items; titems=self.tool_items
        for k,L in enumerate(layers):      # 겹쳐 보기 파일: 파일마다 다른 색, 기준 위에 표시
            pen,brush=self.make_style(QColor(L['color']),layer=True)
            for j,(x,y,d,t) in enumerate(L['holes']):
                it=add(x-d/2,-y-d/2,d,d,pen,brush); it.setZValue(1+k); it.setAcceptedMouseButtons(Qt.NoButton); it.setData(1,(k,j))   # 클릭/호버 정보용
            for q in L.get('slots',[]):
                it=self.scene.addPath(self.route_path(q),pen,brush); it.setZValue(1+k); it.setAcceptedMouseButtons(Qt.NoButton)
        scount={}
        for q in self.slots:     # 슬롯/원형: 선택/편집 대상이 아니므로 data(0) 없음, Tool 강조에는 포함(번호 -1)
            d,t=q[4],q[5]; pen,brush=self.tool_style(t); it=self.scene.addPath(self.route_path(q),pen,brush); it.setAcceptedMouseButtons(Qt.NoButton)
            if len(q)>6:
                it.setToolTip(f'원형 가공(G84)  T{t:02d}\n중심 X {q[0]:.4f}  Y {q[1]:.4f}\n완성 지름 Ø{q[6]:.4f} mm\n공구 Ø{d:.4f} · 공구 중심 경로 Ø{max(q[6]-d,0):.4f}')
                dp=QPen(QColor('#ffffff')); dp.setCosmetic(True); dp.setStyle(Qt.DashLine); dp.setWidthF(1.0)   # 공구 중심 경로 (점선)
                pr=max(q[6]-d,0)/2
                if pr>0: e=self.scene.addEllipse(q[0]-pr,-q[1]-pr,2*pr,2*pr,dp); e.setAcceptedMouseButtons(Qt.NoButton); e.setZValue(0.5)
            titems.setdefault(t,[]).append((-1,it)); scount[t]=scount.get(t,0)+1; diam.setdefault(t,d)
        for i,(x,y,d,t) in enumerate(self.h):
            key=(t,i in hot)
            if key not in styles: styles[key]=self.tool_style(t,hot=key[1])
            pen,brush=styles[key]
            item=add(x-d/2,-y-d/2,d,d,pen,brush); item.setFlag(sel_flag); item.setData(0,i)
            items.append(item)
            lst=titems.get(t)
            if lst is None: lst=titems[t]=[]; counts[t]=0
            lst.append((i,item)); counts[t]+=1; diam[t]=d
        self.tool_count=counts; self.tool_dia=diam; self.slot_count=scount; self.model.reload(); self.fill_legend(); self.pad_scene_rect()
        self.view.setUpdatesEnabled(True); sm.blockSignals(False); self.scene.blockSignals(False)
        mode={'base':'기본','raised':'양각','sunken':'음각'}[self.style_mode]
        self.statusBar().showMessage(f'전체 {len(self.h):,} 홀'+self.route_text()+f' | 공구 {len(set(counts)|set(scount))}개 | 표시: {mode}'+(f' | 중첩 홀 {len(hot):,}개 강조' if self.show_overlap else ''))
        self.lbl_count.setText(f'홀 {len(self.h):,}'+self.route_text('  ·  ')+f'  ·  공구 {len(set(counts)|set(scount))}'); self.update_zoom()
    def fit(self):
        r=self.data_rect()
        if r.isNull() or not r.isValid():
            if not self.h and not self.over: return
            r=QRectF(r.x(),r.y(),max(r.width(),0.0),max(r.height(),0.0))
        if r.width()<5 and r.height()<5: r=r.adjusted(-5,-5,5,5)
        m=max(r.width(),r.height())*0.03; r=r.adjusted(-m,-m,m,m)          # 가장자리 여백 3%
        self.view.fitInView(r,Qt.KeepAspectRatio); self.update_zoom()
    # ---- 선택: self.sel(정렬된 행 번호)이 기준. 표 선택은 연속 구간으로 묶어 한 번에 반영 ----
    def rows(self): return list(self.sel)
    @staticmethod
    def runs(ids):
        """정렬된 번호 → 연속 구간 [(시작,끝)]."""
        out=[]
        for i in ids:
            if out and i==out[-1][1]+1: out[-1][1]=i
            else: out.append([i,i])
        return out
    def sync_table(self):
        sm=self.table.selectionModel(); sm.blockSignals(True); sel=QItemSelection()
        for a,b in self.runs(self.sel): sel.select(self.model.index(a,0),self.model.index(b,4))
        sm.select(sel,QItemSelectionModel.ClearAndSelect|QItemSelectionModel.Rows); sm.blockSignals(False)
        self.table.viewport().update()
    def select_indices(self,idx):
        """코드에서 홀을 선택: 도면·표·self.sel을 한 번에 맞춤 (항목마다 신호가 발생하지 않게)."""
        n=len(self.items); idx=sorted({i for i in idx if 0<=i<n})
        self.bulk(); self.scene.blockSignals(True); self.scene.clearSelection()
        for i in idx: self.items[i].setSelected(True)
        self.scene.blockSignals(False); self.sel=idx; self.sync_table(); self.update_auto()
    def select_table(self,*a):
        sm=self.table.selectionModel(); n=len(self.items)
        r=sorted({i for rg in sm.selection() for i in range(rg.top(),rg.bottom()+1) if i<n})
        self.sel=r; self.bulk(); self.scene.blockSignals(True); self.scene.clearSelection()
        for i in r: self.items[i].setSelected(True)
        self.scene.blockSignals(False)
        if len(r)==1: self.view.centerOn(self.items[r[0]])
        self.update_auto()
    def select_scene(self):
        self.sel=sorted(it.data(0) for it in self.scene.selectedItems() if it.data(0) is not None)
        self.sync_table()
        if self.sel and self.table.isVisible(): self.table.scrollTo(self.model.index(self.sel[0],0))
        self.update_auto()
    def ask(self,default):
        s,ok=QInputDialog.getText(self,'홀 정보','X, Y, 직경(mm), Tool',text=','.join(map(str,default)))
        if not ok: return None
        try:
            x,y,d,t=s.split(','); v=[float(x),float(y),float(d),int(t)]
            if not all(math.isfinite(a) for a in v) or v[2]<=0 or v[3]<=0: raise ValueError('유효한 직경과 공구 번호 필요')
            return v
        except Exception as e: self.error(e)
    def add_by_coord(self):
        v=self.ask([0,0,0.3,1])
        if v: self.snap(); self.h.append(v); self.refresh(); self.fit()
    def tool_for_diameter(self,d):
        """같은 직경의 기존 공구를 재사용하고, 없으면 비어 있는 가장 작은 번호를 새로 배정."""
        for t,dd in sorted(self.tool_dia.items()):
            if abs(dd-d)<1e-6: return t
        t=1
        while t in self.tool_dia: t+=1
        return t
    def used_tools(self): return {h[3]:h[2] for h in self.h}|{r[5]:r[4] for r in self.slots}
    def ask_tool_position(self,d):
        """새 직경일 때 새 T코드를 넣을 위치를 묻는다 → 고른 Tool 번호(0=맨 앞, -1=맨 끝) 또는 None(취소)."""
        tools=sorted(self.used_tools().items())
        if not tools: return -1
        dlg=QDialog(self); dlg.setWindowTitle('새 T코드 위치'); lay=QVBoxLayout(dlg)
        lay.addWidget(QLabel(f'<b>Ø{d:.4f} mm</b>는 새 직경입니다. 새 T코드를 어느 Tool 밑에 넣을까요?'))
        cb=QComboBox(); cb.addItem('맨 앞 (T01)',0)
        for t,dd in tools: cb.addItem(f'T{t:02d}  Ø{dd:.4f}  밑',t)
        cb.addItem(f'맨 끝 (T{tools[-1][0]+1:02d})',-1)
        smaller=[t for t,dd in tools if dd<d]                       # 기본값: 직경이 바로 작은 공구 밑 (직경 순서 유지)
        cb.setCurrentIndex(cb.findData(max(smaller,key=lambda t:self.used_tools()[t])) if smaller else 0); lay.addWidget(cb)
        info=QLabel(); info.setWordWrap(True); info.setStyleSheet(f'color:{MUTED}'); lay.addWidget(info)
        def upd():
            c=cb.currentData(); used=set(self.used_tools())
            if c==-1: new=max(used)+1; msg=f'새 공구 번호는 T{new:02d}입니다. 기존 번호는 바뀌지 않습니다.'
            else:
                new=c+1; after=sorted(t for t in used if t>=new)
                msg=f'새 공구 번호는 T{new:02d}이고, '+(f'기존 T{after[0]:02d}~T{after[-1]:02d}는 한 칸씩 뒤로 밀립니다 (T{after[0]+1:02d}~T{after[-1]+1:02d}).' if new in used and after else '기존 번호는 바뀌지 않습니다.')
            info.setText(msg+'\n추가한 홀은 가공 순서에서도 그 Tool 다음에 들어갑니다. (실행 취소 가능)')
        cb.currentIndexChanged.connect(upd); upd()
        bb=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel); bb.accepted.connect(dlg.accept); bb.rejected.connect(dlg.reject); lay.addWidget(bb)
        return cb.currentData() if dlg.exec() else None
    def shift_tools(self,start,delta):
        """T번호 start 이상(delta<0이면 start 초과)을 delta만큼 이동 (홀·슬롯·체크 상태)."""
        hit=(lambda t:t>=start) if delta>0 else (lambda t:t>start)
        for h in self.h:
            if hit(h[3]): h[3]+=delta
        for r in self.slots:
            if hit(r[5]): r[5]+=delta
        self.hl_tools={t+delta if hit(t) else t for t in self.hl_tools}
    def add(self):
        d,ok=QInputDialog.getDouble(self,'홀 추가','홀 직경 (mm):',self.draw_cfg['dia'],0.001,50.0,4)
        if not ok: return
        if self.draw_mode: self.act_draw.setChecked(False)            # 진행 중이던 추가를 먼저 마무리
        used=self.used_tools(); t=next((tt for tt,dd in sorted(used.items()) if abs(dd-d)<1e-6),None); ins=None
        if t is None:                                                  # 새 직경 → 넣을 위치 선택
            c=self.ask_tool_position(d)
            if c is None: return
            if c==-1: t=(max(used)+1) if used else 1; ren=False
            else:
                t=c+1; ren=t in used
                if ren: self.snap(); self.shift_tools(t,1); self.refresh()
            ins={'tool':t,'renumbered':ren,'start':len(self.h),'end':c==-1}
        if not self.apply_draw_settings(t,d,self.draw_cfg['snap']): return
        self.act_draw.setChecked(True)
        if not self.draw_mode: self.set_draw_mode(True)
        self.draw_insert=ins
        self.statusBar().showMessage(f'홀 추가: Ø{d:.4f} mm → T{t:02d} ({"새 공구" if ins else "기존 공구"}) | 도면을 클릭하면 홀이 추가됩니다 | ESC: 종료 후 저장')
    def edit(self):
        r=self.rows()
        if r:
            v=self.ask(self.h[r[0]])
            if v: self.snap(); self.h[r[0]]=v; self.refresh()
    def delete(self):
        r=set(self.rows())
        if not r: return
        self.snap(); self.h=[h for i,h in enumerate(self.h) if i not in r]; self.refresh()
    def duplicate(self):
        r=self.rows()
        if not r: return
        self.snap(); self.h.extend([self.h[i][:] for i in r]); self.refresh()
    # ---- 가공 순서 화살표 (순서 = 목록의 순서) ----
    ARROW_MAX=3000; ARROW_SIZE=5.0; ARROW_SPACING_PX=20.0; ARROW_BUDGET=6000
    def _ov(self,item,z=10):
        item.setZValue(z); item.setAcceptedMouseButtons(Qt.NoButton); self.ov_items.append(item); return item
    def clear_overlay(self):
        for it in self.ov_items+self.arrow_heads:
            try: self.scene.removeItem(it)
            except Exception: pass
        self.ov_items=[]; self.arrow_heads=[]; self.arrow_segs=[]
    def build_arrows(self):
        """등록된 구간에 화살표 머리를 현재 확대 배율 기준으로 다시 그림 (확대/축소해도 화면 간격 유지)."""
        for it in self.arrow_heads:
            try: self.scene.removeItem(it)
            except Exception: pass
        self.arrow_heads=[]
        if not self.arrow_segs: return
        sc=abs(self.view.transform().m11()) or 1.0
        for px,py,dx,dy,col in arrow_positions(self.arrow_segs,sc,self.ARROW_SPACING_PX,self.ARROW_BUDGET):
            pts=arrow_points(dx,dy,self.ARROW_SIZE)
            if pts:
                it=self.scene.addPolygon(QPolygonF([QPointF(a,b) for a,b in pts]),QPen(Qt.NoPen),QBrush(col))
                it.setFlag(QGraphicsItem.ItemIgnoresTransformations); it.setPos(px,py); it.setZValue(11); it.setAcceptedMouseButtons(Qt.NoButton); self.arrow_heads.append(it)
    def set_dia_toggle(self,on):
        """툴바 [직경 순서] 버튼: 보기 메뉴의 '선택 시 같은 직경 전체 순서 자동 표시'를 켜고 끔 (메뉴 체크와 연동)."""
        mode='dia' if on else 'off'
        if self.auto_mode==mode: return
        self.auto_actions[mode].setChecked(True); self.set_auto(mode)
        self.statusBar().showMessage('같은 직경 전체 순서 자동 표시 켬 — 홀을 클릭하면 그 직경의 전체 가공 순서를 표시합니다' if on else '자동 표시 끔')
    def set_auto(self,mode):
        self.auto_mode=mode
        self.act_dia.blockSignals(True); self.act_dia.setChecked(mode=='dia'); self.act_dia.blockSignals(False)   # 툴바 버튼 상태 맞춤
        if mode=='off': self.clear_overlay()
        else: self.update_auto()
    def update_auto(self):
        if self.auto_mode=='off': return
        r=self.rows()
        if self.auto_mode=='nb':
            if len(r)==1: self.draw_neighbors(r[0],zoom=False)
            else: self.clear_overlay()
        elif r: self.show_diameter(rows=r,quiet=True)
        else: self.clear_overlay()
    def neighbor_range(self,r): return list(range(max(0,r-5),min(len(self.h),r+6)))
    def order_mode(self):
        r=self.rows(); n=len(self.h)
        if len(r)>=2: return ('sel' if len(r)<=self.ARROW_MAX else 'toomany'),r
        if len(r)==1: return 'one',r
        return 'all',list(range(n))
    def label(self,i,text,color='white'):
        x,y,d,t=self.h[i]
        it=self.scene.addSimpleText(text); it.setBrush(QBrush(QColor(color))); it.setPos(x,-y); it.setFlag(QGraphicsItem.ItemIgnoresTransformations)
        it.setToolTip(f'#{i+1}  X {x:.4f}  Y {y:.4f}  Ø{d:.4f}  T{t:02d}'); self._ov(it,12)
    def draw_path(self,idx,seg_color):
        for k in range(len(idx)-1):
            a=self.h[idx[k]]; b=self.h[idx[k+1]]; x1,y1,x2,y2=a[0],-a[1],b[0],-b[1]; col=seg_color(k)
            pen=QPen(col); pen.setCosmetic(True); pen.setWidthF(1.6); self._ov(self.scene.addLine(x1,y1,x2,y2,pen))
            self.arrow_segs.append((x1,y1,x2,y2,col))
    def draw_sequence(self,idx,color_fn,numbers=True):
        """idx 순서대로 이은 경로. 3,000홀 이하는 구간마다 화살표+번호, 초과는 선 하나 + 일정 간격 화살표."""
        m=len(idx)
        if m==1: return self.label(idx[0],f'{idx[0]+1}','#ffffff')
        if m<=self.ARROW_MAX:
            self.draw_path(idx,color_fn)
            if numbers:
                for j,i in enumerate(idx): self.label(i,f'{i+1}','#7CFC00' if j==0 else '#ff6b6b' if j==m-1 else '#ffffff')
                return
        else:
            col=color_fn(0); path=QPainterPath(); path.moveTo(self.h[idx[0]][0],-self.h[idx[0]][1])
            for i in idx[1:]: path.lineTo(self.h[i][0],-self.h[i][1])
            pen=QPen(col); pen.setCosmetic(True); pen.setWidthF(0.8); self._ov(self.scene.addPath(path,pen),9)
            for k in range(m-1):
                a=self.h[idx[k]]; b=self.h[idx[k+1]]; self.arrow_segs.append((a[0],-a[1],b[0],-b[1],col))
        self.label(idx[0],f'START #{idx[0]+1}','#7CFC00'); self.label(idx[-1],f'END #{idx[-1]+1}','#ff6b6b')
    def fit_points(self,idx):
        xs=[self.h[i][0] for i in idx]; ys=[-self.h[i][1] for i in idx]; w=max(xs)-min(xs); hh=max(ys)-min(ys); m=max(w,hh,2.0)*0.25
        self.view.fitInView(QRectF(min(xs)-m,min(ys)-m,w+2*m,hh+2*m),Qt.KeepAspectRatio); self.build_arrows()
    def draw_neighbors(self,r,zoom=False):
        self.clear_overlay(); idx=self.neighbor_range(r); lo,hi=idx[0],idx[-1]
        PREV=QColor('#ffa94d'); NEXT=QColor('#4dd2ff')
        self.draw_path(idx,lambda k: PREV if idx[k+1]<=r else NEXT)
        for i in idx:
            if i==r: self.label(i,f'{i+1} ●','#ffffff')
            else: self.label(i,f'{i+1} ({i-r:+d})','#ffd9a8' if i<r else '#b8ecff')
        x,y=self.h[r][0],-self.h[r][1]; ring=QPen(QColor('white')); ring.setCosmetic(True); ring.setWidthF(2.0)
        it=self.scene.addEllipse(-10,-10,20,20,ring); it.setFlag(QGraphicsItem.ItemIgnoresTransformations); it.setPos(x,y); self._ov(it,11)
        before=f'앞 {r-lo}홀 #{lo+1}~#{r}' if r>lo else '앞 없음'; after=f'뒤 {hi-r}홀 #{r+2}~#{hi+1}' if hi>r else '뒤 없음'
        self.statusBar().showMessage(f'#{r+1} 선택 | {before} (주황) | {after} (하늘색)')
        self.build_arrows()
        if zoom: self.fit_points(idx)
    def show_order(self):
        n=len(self.h)
        if not n: return self.error('표시할 홀이 없습니다')
        mode,idx=self.order_mode()
        if mode=='toomany': return self.error(f'선택한 홀이 {self.ARROW_MAX:,}개를 넘습니다. 더 적게 선택하세요')
        if mode=='one': return self.draw_neighbors(idx[0],zoom=True)
        self.clear_overlay(); m=len(idx)
        grad=lambda k: QColor.fromHsv(int(240*(1-k/max(1,m-2)))%360,220,255)
        self.draw_sequence(idx,grad if m<=self.ARROW_MAX else (lambda k: QColor('#7fdc8a')))
        if m<=self.ARROW_MAX: self.statusBar().showMessage(f'가공 순서 {m:,}홀 | 파랑→빨강 = 시작→끝 | 초록=시작 번호, 빨강=끝 번호')
        else: self.statusBar().showMessage(f'전체 {m:,}홀: 선 + 화살표(화면 약 {int(self.ARROW_SPACING_PX)}px 간격, 최대 {self.ARROW_BUDGET:,}개) | 번호는 {self.ARROW_MAX:,}홀 이하 또는 선택 구간에서 표시')
        self.build_arrows()
        if mode=='sel': self.fit_points(idx)
    # ---- 직경별 전체 순서 화살표 ----
    def show_diameter(self,rows=None,quiet=False):
        if not self.h: return None if quiet else self.error('표시할 홀이 없습니다')
        key=lambda d: round(d,4); groups={}
        for i,h in enumerate(self.h): groups.setdefault(key(h[2]),[]).append(i)
        rows=rows if rows is not None else self.rows()
        if rows: dias=sorted({key(self.h[i][2]) for i in rows[:2000]})
        elif quiet: return
        else:
            items={f'Ø{d:.4f} mm · T{",".join(f"{t:02d}" for t in sorted({self.h[i][3] for i in idx}))} · {len(idx):,}홀':d for d,idx in sorted(groups.items())}
            text,ok=QInputDialog.getItem(self,'직경 선택','순서 화살표를 표시할 직경:',list(items),0,False)
            if not ok: return
            dias=[items[text]]
        if len(dias)>8:
            if quiet: self.clear_overlay(); self.statusBar().showMessage('선택한 홀의 직경이 8종을 넘어 표시하지 않음')
            else: self.error('직경이 8종을 넘습니다. 홀을 더 적게 선택하세요')
            return
        self.clear_overlay(); msgs=[]; allidx=[]
        for j,d in enumerate(dias):
            idx=groups[d]; m=len(idx); allidx+=idx
            if len(dias)==1 and m<=self.ARROW_MAX: fn=lambda k,m=m: QColor.fromHsv(int(240*(1-k/max(1,m-2)))%360,220,255)
            else:
                col=QColor.fromHsv((200+j*67)%360,200,255); fn=lambda k,col=col: col
            self.draw_sequence(idx,fn,numbers=(len(dias)==1))
            msgs.append(f'Ø{d:.4f} {m:,}홀(T{",".join(f"{t:02d}" for t in sorted({self.h[i][3] for i in idx}))})')
        self.statusBar().showMessage('같은 직경 전체 순서 | '+' | '.join(msgs)+(' | 파랑→빨강 = 시작→끝' if len(dias)==1 else ''))
        self.build_arrows()
        if not quiet: self.fit_points(allidx)
    # ---- 홀 정보: 커서를 올리면 간단히, 클릭하면 전체 ----
    def clear_hover(self): self._rm(self.h_tmp)
    def clear_card(self): self._rm(self.card_items)
    def hover_move(self,e):
        if self.card_items or (e.buttons() & Qt.LeftButton): return
        self._rm(self.h_tmp); ep=e.position(); pt=self.view.mapToScene(ep.toPoint()); b=self.pick_hole(pt)
        ov=self.pick_overlay(pt) if self.over else []
        if b is None and not ov: return
        parts=[]
        if b is not None:
            x,y,d,t=self.h[b]; dz=self.depth_of(self.h[b]); parts.append(('[기준] ' if ov else '')+f'T{t:02d} · {self.tool_count.get(t,0):,}홀'+(f' · 깊이 {dz}' if dz else '')+f'\n#{b+1}   X {x:.4f}   Y {y:.4f}')
        parts+=[self.overlay_card_text(k,j,short=True) for k,j in ov]
        self.text_near('\n'.join(parts),ep,self.h_tmp)
    def depth_of(self,h): return self.depth_map.get(depth_key(h[0],h[1],h[2])) if self.depth_map else None
    def card_text(self,b):
        x,y,d,t=self.h[b]; n=len(self.h); hyp=math.hypot
        order=sum(1 for h in self.h[:b+1] if h[3]==t)
        L=[f'#{b+1} / {n:,}',f'T{t:02d}   Ø{d:.4f} mm',f'X {x:.6f}',f'Y {y:.6f}',f'공구 내 순번 {order:,} / {self.tool_count.get(t,0):,}']
        dz=self.depth_of(self.h[b])
        if dz: L.insert(2,f'깊이 제어(G08) {dz}')
        L.append(f'앞 #{b}   거리 {hyp(x-self.h[b-1][0],y-self.h[b-1][1]):.4f} mm' if b>0 else '앞 홀 없음 (첫 홀)')
        L.append(f'뒤 #{b+2}   거리 {hyp(x-self.h[b+1][0],y-self.h[b+1][1]):.4f} mm' if b<n-1 else '뒤 홀 없음 (마지막 홀)')
        ov=[j for j,h in enumerate(self.h) if j!=b and hyp(x-h[0],y-h[1])<(d+h[2])/2-1e-6]
        L.append('중첩: 없음' if not ov else '중첩: '+', '.join(f'#{j+1}' for j in ov[:5])+(f' 외 {len(ov)-5}개' if len(ov)>5 else ''))
        return '\n'.join(L)
    def hole_click(self,e):
        if self.measuring: return
        self.clear_card(); self.clear_hover(); ep=e.position(); pt=self.view.mapToScene(ep.toPoint()); b=self.pick_hole(pt)
        ov=self.pick_overlay(pt) if self.over else []
        if b is None and not ov: return
        parts=[]
        if b is not None: parts.append(('[기준] '+(self.path.name if self.path else '현재 데이터')+'\n' if ov else '')+self.card_text(b))
        parts+=[self.overlay_card_text(k,j) for k,j in ov]
        self.text_near('\n─────────────\n'.join(parts),ep,self.card_items)
    # ---- 미러 ----
    def apply_mirror(self,axis,base,mode,cx=0.0,cy=0.0,idx=None):
        """axis: x(X값 반전)/y(Y값 반전)/xy(점 대칭), base: center/origin/custom, mode: copy(거울상 추가)/move(대체)."""
        whole=not idx                        # 선택 없이 전체 미러 → 슬롯도 함께 미러
        idx=list(idx) if idx else list(range(len(self.h)))
        if not idx: return 0,cx,cy
        if base=='center':
            xs=[self.h[i][0] for i in idx]; ys=[self.h[i][1] for i in idx]; cx=(min(xs)+max(xs))/2; cy=(min(ys)+max(ys))/2
        elif base=='origin': cx=cy=0.0
        def mp(h):
            x,y=h[0],h[1]
            if axis in ('x','xy'): x=round(2*cx-x,9)
            if axis in ('y','xy'): y=round(2*cy-y,9)
            return x,y
        self.snap()
        if mode=='move':
            for i in idx: self.h[i][0],self.h[i][1]=mp(self.h[i])
        else: self.h.extend([[*mp(self.h[i]),self.h[i][2],self.h[i][3]] for i in idx])
        if whole and self.slots:
            ms=[[*mp(r[0:2]),*mp(r[2:4]),*r[4:]] for r in self.slots]
            if mode=='move': self.slots=ms
            else: self.slots=self.slots+ms
        self.refresh(); self.fit()
        return len(idx),cx,cy
    def mirror_dialog(self):
        if not self.h: return self.error('미러할 홀이 없습니다')
        r=self.rows(); d=QDialog(self); d.setWindowTitle('미러'); form=QFormLayout(d)
        axis=QComboBox(); axis.addItems(['좌우 반전 (X 값 반전)','상하 반전 (Y 값 반전)','상하좌우 반전 (점 대칭)'])
        base=QComboBox(); base.addItems(['대상 범위의 중심','원점 (0, 0)','직접 입력'])
        cx=QDoubleSpinBox(); cy=QDoubleSpinBox()
        for sp in (cx,cy): sp.setRange(-1000000,1000000); sp.setDecimals(6)
        bb=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel); bb.accepted.connect(d.accept); bb.rejected.connect(d.reject)
        form.addRow(QLabel(f'대상: 선택한 {len(r):,}홀 (슬롯 제외)' if r else f'대상: 전체 {len(self.h):,}홀'+self.route_text()))
        form.addRow('축',axis); form.addRow('기준',base); form.addRow('기준 X (직접 입력)',cx); form.addRow('기준 Y (직접 입력)',cy); form.addRow(QLabel('원본을 거울상으로 바꿉니다 (실행 취소 가능)')); form.addRow(bb)
        if not d.exec(): return
        n,ux,uy=self.apply_mirror(('x','y','xy')[axis.currentIndex()],('center','origin','custom')[base.currentIndex()],'move',cx.value(),cy.value(),r)
        self.statusBar().showMessage(f'미러 완료: {n:,}홀 | 기준 X {ux:.4f}, Y {uy:.4f} | 실행 취소 가능')
    # ---- 모드 전환 / 커서 ----
    def restore_cursor(self):
        vp=self.view.viewport()
        if self.measuring or self.draw_mode or self.erase_mode: vp.setCursor(Qt.CrossCursor)
        elif self.move_mode: vp.setCursor(Qt.SizeAllCursor)
        else: vp.unsetCursor()
    def set_move_mode(self,on):
        self.move_mode=bool(on)
        if on:
            if self.draw_mode: self.act_draw.setChecked(False)
            if self.erase_mode: self.act_erase.setChecked(False)
            if self.measuring: self.stop_measure()
            self.statusBar().showMessage('홀 이동 모드: 홀을 드래그하면 선택한 홀 전체가 이동 (ESC: 취소, 실행 취소 가능) | 화면 이동은 오른쪽 버튼 드래그')
        else: self.cancel_move()
        self.restore_cursor()
    def set_erase_mode(self,on):
        self.erase_mode=bool(on)
        if on:
            if self.move_mode: self.act_move.setChecked(False)
            if self.draw_mode: self.act_draw.setChecked(False)
            if self.measuring: self.stop_measure()
            self.view.setDragMode(QGraphicsView.RubberBandDrag)
            self.statusBar().showMessage('범위 삭제 모드: 왼쪽 버튼으로 드래그하면 범위 안(중심 기준)의 홀을 삭제 (확인 후, 실행 취소 가능) | ESC: 종료 | 화면 이동: 오른쪽 드래그')
        else: self.statusBar().showMessage('범위 삭제 모드 종료')
        self.restore_cursor()
    def erase_rect(self,p0,p1):
        """화면 좌표 p0~p1 사각형 안에 중심이 있는 홀(슬롯은 양 끝점이 모두 안에 있을 때)을 삭제."""
        if math.hypot(p1.x()-p0.x(),p1.y()-p0.y())<4: return self.statusBar().showMessage('범위 삭제: 드래그해서 범위를 지정하세요')
        a=self.view.mapToScene(p0.toPoint()); b=self.view.mapToScene(p1.toPoint())
        x0,x1=sorted((a.x(),b.x())); y0,y1=sorted((-a.y(),-b.y()))           # 씬 Y 반전 → 데이터 좌표
        inside=lambda x,y: x0<=x<=x1 and y0<=y<=y1
        hi={i for i,h in enumerate(self.h) if inside(h[0],h[1])}
        si={k for k,r in enumerate(self.slots) if inside(r[0],r[1]) and inside(r[2],r[3])}
        self.scene.clearSelection()
        if not hi and not si: return self.statusBar().showMessage('범위 안에 홀이 없습니다')
        if QMessageBox.question(self,'범위 삭제',f'드래그한 범위의 홀 {len(hi):,}개'+(f'와 슬롯·원형 {len(si):,}개' if si else '')+'를 삭제할까요?\n(실행 취소로 되돌릴 수 있음)')!=QMessageBox.Yes:
            return self.statusBar().showMessage('범위 삭제 취소')
        self.snap(); self.h=[h for i,h in enumerate(self.h) if i not in hi]; self.slots=[r for k,r in enumerate(self.slots) if k not in si]
        self.refresh(); self.statusBar().showMessage(f'범위 삭제: 홀 {len(hi):,}개'+(f', 슬롯·원형 {len(si):,}개' if si else '')+f' | 남은 홀 {len(self.h):,} | 실행 취소 가능 | ESC: 모드 종료')
    def set_draw_mode(self,on):
        self.draw_mode=bool(on)
        if on:
            if self.move_mode: self.act_move.setChecked(False)
            if self.erase_mode: self.act_erase.setChecked(False)
            if self.measuring: self.stop_measure()
            if not self.h: self.view.resetTransform(); self.view.scale(6,6); self.view.centerOn(0,0)
            self.draw_added=0; c=self.draw_cfg; self.statusBar().showMessage(f'홀 그리기: 클릭하면 T{c["tool"]:02d} Ø{c["dia"]:.4f} 홀 추가 | ESC: 종료 | 설정: 편집 > 홀 그리기 설정 | 확대/축소: 휠, 이동: 오른쪽 드래그')
        else: self.clear_hover(); self.finish_draw()
        self.restore_cursor()
    def finish_draw(self):
        n=self.draw_added; self.draw_added=0; ins=getattr(self,'draw_insert',None); self.draw_insert=None
        if ins:
            t=ins['tool']
            if n<=0:
                if ins['renumbered']:                                   # 홀을 하나도 안 넣었으면 번호를 원래대로
                    self.shift_tools(t,-1)
                    if self.history: self.history.pop()
                    self.refresh()
                return
            if not ins['end']:                                          # 새 홀을 가공 순서에서 고른 Tool 다음으로 이동
                new=[h for i,h in enumerate(self.h) if i>=ins['start'] and h[3]==t]
                rest=[h for i,h in enumerate(self.h) if not (i>=ins['start'] and h[3]==t)]
                pos=max((i+1 for i,h in enumerate(rest) if h[3]<t),default=0)
                moved=rest[:pos]+new+rest[pos:]
                if moved!=self.h: self.snap(); self.h=moved; self.refresh()
            self.statusBar().showMessage(f'T{t:02d} 홀 {n:,}개 추가 완료 (가공 순서: T{t-1:02d} 다음)' if not ins['end'] and t>1 else f'T{t:02d} 홀 {n:,}개 추가 완료')
        if n<=0: return
        if QMessageBox.question(self,'드릴 데이터 저장',f'추가한 홀 {n:,}개를 포함한 드릴 데이터(전체 {len(self.h):,}홀)를 지금 저장할까요?\n(나중에는 파일 > 드릴 데이터 저장 또는 위쪽 [드릴 데이터 저장] 버튼)')==QMessageBox.Yes: self.save()
    # ---- 홀 그리기: 도면을 클릭해 홀 생성 ----
    def apply_draw_settings(self,t,d,g):
        if t<=0 or d<=0 or g<0: self.error('Tool 번호와 직경은 0보다 커야 하고 스냅 간격은 0 이상이어야 합니다'); return False
        ex={h[3]:h[2] for h in self.h}
        if t in ex and abs(ex[t]-d)>1e-6: self.error(f'T{t:02d}는 이미 Ø{ex[t]:.4f} mm로 사용 중입니다. 같은 직경을 쓰거나 다른 Tool 번호를 선택하세요'); return False
        self.draw_cfg={'tool':int(t),'dia':float(d),'snap':float(g)}; return True
    def draw_settings(self):
        c=self.draw_cfg; d=QDialog(self); d.setWindowTitle('홀 그리기 설정'); form=QFormLayout(d)
        tool=QSpinBox(); tool.setRange(1,99); tool.setValue(c['tool'])
        dia=QDoubleSpinBox(); dia.setDecimals(4); dia.setRange(0.001,50); dia.setValue(c['dia'])
        snap=QDoubleSpinBox(); snap.setDecimals(4); snap.setRange(0,100); snap.setValue(c['snap'])
        ex=', '.join(f'T{t:02d} Ø{self.tool_dia[t]:.4f}' for t in sorted(self.tool_dia)[:12])
        bb=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel); bb.accepted.connect(d.accept); bb.rejected.connect(d.reject)
        form.addRow(QLabel('현재 데이터의 공구: '+(ex or '없음'))); form.addRow('Tool 번호',tool); form.addRow('직경 (mm)',dia); form.addRow('격자 스냅 간격 (mm, 0=없음)',snap); form.addRow(bb)
        if d.exec() and self.apply_draw_settings(tool.value(),dia.value(),snap.value()):
            self.statusBar().showMessage(f'홀 그리기 설정: T{self.draw_cfg["tool"]:02d} Ø{self.draw_cfg["dia"]:.4f} mm, 스냅 {self.draw_cfg["snap"]:.4f}')
    def draw_point(self,e):
        pt=self.view.mapToScene(e.position().toPoint()); x,y=pt.x(),-pt.y(); g=self.draw_cfg['snap']
        if g>0: x=round(x/g)*g; y=round(y/g)*g
        return round(x,6),round(y,6)
    def draw_move(self,e):
        self._rm(self.h_tmp); x,y=self.draw_point(e); c=self.draw_cfg
        pen=QPen(QColor('#ffe66d')); pen.setCosmetic(True); pen.setStyle(Qt.DashLine); pen.setWidthF(1.4)
        self._mk(self.scene.addEllipse(x-c['dia']/2,-y-c['dia']/2,c['dia'],c['dia'],pen),self.h_tmp)
        for a,b,cc,dd in ((-9,0,9,0),(0,-9,0,9)):
            ln=self.scene.addLine(a,b,cc,dd,pen); ln.setFlag(QGraphicsItem.ItemIgnoresTransformations); ln.setPos(x,-y); self._mk(ln,self.h_tmp)
        self.text_near(f'T{c["tool"]:02d}  Ø{c["dia"]:.4f}\nX {x:.4f}  Y {y:.4f}',e.position(),self.h_tmp)
    def add_hole_fast(self,x,y,d,t):
        """전체를 다시 그리지 않고 홀 1개만 추가 (대용량 데이터에서도 빠름)."""
        self.snap(); self.h.append([x,y,d,t]); i=len(self.h)-1; pen,brush=self.tool_style(t)
        item=self.scene.addEllipse(x-d/2,-y-d/2,d,d,pen,brush); item.setFlag(QGraphicsItem.ItemIsSelectable); item.setData(0,i)
        self.items.append(item); self.tool_items.setdefault(t,[]).append((i,item)); self.tool_count[t]=self.tool_count.get(t,0)+1; self.tool_dia[t]=d
        self._ovl=None
        self.model.beginInsertRows(QModelIndex(),i,i); self.model.endInsertRows()   # 표 전체를 다시 읽지 않음 (선택 유지)
        self.fill_legend()
        sr=self.scene.sceneRect(); hr=QRectF(x-d/2,-y-d/2,d,d)
        if not sr.contains(hr): self.pad_scene_rect(self.data_rect())                # 범위를 벗어날 때만 다시 계산
    def draw_click(self,e):
        x,y=self.draw_point(e); c=self.draw_cfg
        if not self.apply_draw_settings(c['tool'],c['dia'],c['snap']): return
        if any(abs(h[0]-x)<1e-6 and abs(h[1]-y)<1e-6 for h in self.h): return self.statusBar().showMessage(f'같은 위치(X {x:.4f}, Y {y:.4f})에 이미 홀이 있어 추가하지 않았습니다')
        self.add_hole_fast(x,y,c['dia'],c['tool']); self.draw_added+=1
        self.statusBar().showMessage(f'홀 #{len(self.h):,} 추가: T{c["tool"]:02d} Ø{c["dia"]:.4f} X {x:.4f} Y {y:.4f} | 총 {len(self.h):,}홀 | 실행 취소 가능')
    # ---- 홀 드래그 이동 ----
    def move_start(self,e):
        pt=self.view.mapToScene(e.position().toPoint()); b=self.pick_hole(pt)
        if b is None: return False
        sel=self.rows()
        if b not in sel: self.select_indices([b]); sel=[b]
        if len(sel)>self.MOVE_MAX: self.error(f'한 번에 {self.MOVE_MAX:,}홀까지만 이동할 수 있습니다'); return True
        self.clear_card(); self.clear_hover(); self.mv={'idx':sel,'p0':pt,'d':(0.0,0.0)}; return True
    def move_drag(self,e):
        mv=self.mv; pt=self.view.mapToScene(e.position().toPoint()); dx=pt.x()-mv['p0'].x(); dys=pt.y()-mv['p0'].y(); mv['d']=(dx,dys)
        self.bulk()
        for i in mv['idx']: self.items[i].setPos(dx,dys)
        self._rm(self.h_tmp); self.text_near(f'{len(mv["idx"]):,}홀 이동\nΔX {dx:.4f}  ΔY {-dys:.4f} mm\n(놓으면 확정, ESC 취소)',e.position(),self.h_tmp)
    def move_end(self,e):
        mv=self.mv
        if mv is None: return
        self.move_drag(e); dx,dys=mv['d']; self.mv=None; self.clear_hover()
        self.bulk()
        if math.hypot(dx,dys)<1e-9:
            for i in mv['idx']: self.items[i].setPos(0,0)
            return
        self.snap()
        for i in mv['idx']: self.h[i][0]=round(self.h[i][0]+dx,9); self.h[i][1]=round(self.h[i][1]-dys,9)
        if self.show_overlap: self.refresh(); self.select_indices(mv['idx'])           # 중첩 강조 색을 다시 계산해야 함
        else:                                                                           # 전체를 다시 그리지 않고 이동한 홀만 갱신
            for i in mv['idx']:
                x,y,d,t=self.h[i]; it=self.items[i]; it.setPos(0,0); it.setRect(x-d/2,-y-d/2,d,d)
            self._ovl=None; lo,hi=min(mv['idx']),max(mv['idx'])
            self.model.dataChanged.emit(self.model.index(lo,1),self.model.index(hi,2)); self.pad_scene_rect()
        self.statusBar().showMessage(f'{len(mv["idx"]):,}홀 이동 완료: ΔX {dx:.4f}  ΔY {-dys:.4f} mm | 실행 취소 가능')
    def cancel_move(self):
        if self.mv:
            self.bulk()
            for i in self.mv['idx']: self.items[i].setPos(0,0)
            self.mv=None; self.clear_hover(); self.statusBar().showMessage('이동 취소')
    # ---- 거리 측정: 도면에서 홀 두 개 클릭, 값은 커서 옆에 표시 ----
    def _mk(self,item,lst,z=20):
        item.setZValue(z); item.setAcceptedMouseButtons(Qt.NoButton); lst.append(item); return item
    def _rm(self,lst):
        for it in lst:
            try: self.scene.removeItem(it)
            except Exception: pass
        lst.clear()
    def clear_measure(self): self._rm(self.m_tmp); self._rm(self.m_final)
    def start_measure(self):
        if not self.h: return self.error('측정할 홀이 없습니다')
        if self.move_mode: self.act_move.setChecked(False)
        if self.draw_mode: self.act_draw.setChecked(False)
        if self.erase_mode: self.act_erase.setChecked(False)
        self.clear_measure(); self.measuring=True; self.m_a=None
        self.view.setDragMode(QGraphicsView.NoDrag); self.view.viewport().setCursor(Qt.CrossCursor); self.view.viewport().setMouseTracking(True)
        self.statusBar().showMessage('거리 측정: 첫 번째 홀을 클릭하세요 (ESC: 종료)')
    def stop_measure(self):
        was=self.measuring; self.measuring=False; self.m_a=None; self._rm(self.m_tmp)
        self.view.setDragMode(QGraphicsView.RubberBandDrag); self.restore_cursor()
        if was: self.statusBar().showMessage('거리 측정 종료')
    def pick_hole(self,pt):
        r=12.0/(abs(self.view.transform().m11()) or 1.0); best=None; bd=r
        for it in self.scene.items(QRectF(pt.x()-r,pt.y()-r,2*r,2*r)):
            i=it.data(0)
            if i is None or i>=len(self.h): continue
            d=math.hypot(self.h[i][0]-pt.x(),-self.h[i][1]-pt.y())
            if d<=bd: best,bd=i,d
        return best
    def pick_overlay(self,pt):
        """커서 근처의 겹쳐 보기 홀 → 레이어마다 가장 가까운 것 [(k,j)] (레이어 순)."""
        r=12.0/(abs(self.view.transform().m11()) or 1.0); best={}
        for it in self.scene.items(QRectF(pt.x()-r,pt.y()-r,2*r,2*r)):
            v=it.data(1)
            if not v: continue
            k,j=v
            if k>=len(self.over) or j>=len(self.over[k]['holes']): continue
            h=self.over[k]['holes'][j]; d=math.hypot(h[0]-pt.x(),-h[1]-pt.y())
            if d<=r and (k not in best or d<best[k][1]): best[k]=(j,d)
        return [(k,best[k][0]) for k in sorted(best)]
    def overlay_card_text(self,k,j,short=False):
        L0=self.over[k]; H=L0['holes']; x,y,d,t=H[j]; n=len(H); hyp=math.hypot
        head=f'[겹침{k+1}] {L0["name"]}'
        if short: return f'{head}\nT{t:02d}   #{j+1}   X {x:.4f}   Y {y:.4f}'
        cnt=sum(1 for h in H if h[3]==t); order=sum(1 for h in H[:j+1] if h[3]==t)
        out=[head,f'#{j+1} / {n:,}',f'T{t:02d}   Ø{d:.4f} mm',f'X {x:.6f}',f'Y {y:.6f}',f'공구 내 순번 {order:,} / {cnt:,}']
        out.append(f'앞 #{j}   거리 {hyp(x-H[j-1][0],y-H[j-1][1]):.4f} mm' if j>0 else '앞 홀 없음 (첫 홀)')
        out.append(f'뒤 #{j+2}   거리 {hyp(x-H[j+1][0],y-H[j+1][1]):.4f} mm' if j<n-1 else '뒤 홀 없음 (마지막 홀)')
        if self.h:                                                     # 기준 데이터와 비교: 가장 가까운 홀
            i=min(range(len(self.h)),key=lambda i:(self.h[i][0]-x)**2+(self.h[i][1]-y)**2); b=self.h[i]
            out.append(f'기준 데이터 가장 가까운 홀: #{i+1} T{b[3]:02d} Ø{b[2]:.4f}')
            out.append(f'  거리 {hyp(b[0]-x,b[1]-y):.4f} mm   ΔX {x-b[0]:+.4f}   ΔY {y-b[1]:+.4f}')
        return '\n'.join(out)
    @staticmethod
    def dist_info(a,b):
        dx=abs(a[0]-b[0]); dy=abs(a[1]-b[1]); return dx,dy,math.hypot(dx,dy)
    def ring_at(self,x,y,lst):
        pen=QPen(QColor('#ffe66d')); pen.setCosmetic(True); pen.setWidthF(2.0)
        it=self.scene.addEllipse(-9,-9,18,18,pen); it.setFlag(QGraphicsItem.ItemIgnoresTransformations); it.setPos(x,y); self._mk(it,lst)
    def text_at(self,text,p,lst):
        it=self.scene.addSimpleText(text); it.setBrush(QBrush(QColor('#ffe66d'))); it.setFlag(QGraphicsItem.ItemIgnoresTransformations); it.setPos(p)
        bg=self.scene.addRect(it.boundingRect(),QPen(Qt.NoPen),QBrush(QColor(16,27,43,225))); bg.setFlag(QGraphicsItem.ItemIgnoresTransformations); bg.setPos(p)
        self._mk(bg,lst,21); self._mk(it,lst,22)
    def text_near(self,text,ep,lst):
        self.text_at(text,self.view.mapToScene(QPoint(int(ep.x())+16,int(ep.y())+16)),lst)
    def measure_move(self,e):
        ep=e.position(); pt=self.view.mapToScene(ep.toPoint()); self._rm(self.m_tmp); b=self.pick_hole(pt)
        if self.m_a is None:
            if b is not None:
                x,y,d,t=self.h[b]; self.ring_at(x,-y,self.m_tmp); self.text_near(f'#{b+1}  T{t:02d}  Ø{d:.4f}\nX {x:.4f}  Y {y:.4f}',ep,self.m_tmp)
            return
        a=self.h[self.m_a]; self.ring_at(a[0],-a[1],self.m_tmp)
        if b is not None and b!=self.m_a:
            tx,ty=self.h[b][0],-self.h[b][1]; dx,dy,dist=self.dist_info(a,self.h[b]); self.ring_at(tx,ty,self.m_tmp)
            txt=f'#{self.m_a+1} → #{b+1}\n거리 {dist:.4f} mm\nΔX {dx:.4f}  ΔY {dy:.4f}'
        else:
            tx,ty=pt.x(),pt.y(); dx,dy,dist=self.dist_info(a,[tx,-ty]); txt=f'#{self.m_a+1} → 커서 {dist:.3f} mm\n(홀 위에 올리면 홀 간 거리)'
        pen=QPen(QColor('#ffe66d')); pen.setCosmetic(True); pen.setStyle(Qt.DashLine); self._mk(self.scene.addLine(a[0],-a[1],tx,ty,pen),self.m_tmp)
        self.text_near(txt,ep,self.m_tmp)
    def measure_click(self,e):
        ep=e.position(); pt=self.view.mapToScene(ep.toPoint()); b=self.pick_hole(pt)
        if b is None: return self.statusBar().showMessage('홀 위를 클릭하세요 (ESC: 종료)')
        if self.m_a is None:
            self.m_a=b; self._rm(self.m_final); self.statusBar().showMessage(f'첫 번째 #{b+1} 선택 — 두 번째 홀을 클릭하세요 (ESC: 종료)'); return self.measure_move(e)
        if b==self.m_a: return
        a=self.h[self.m_a]; c=self.h[b]; dx,dy,dist=self.dist_info(a,c); self._rm(self.m_tmp); self._rm(self.m_final)
        pen=QPen(QColor('#ffe66d')); pen.setCosmetic(True); pen.setWidthF(1.6); self._mk(self.scene.addLine(a[0],-a[1],c[0],-c[1],pen),self.m_final)
        self.ring_at(a[0],-a[1],self.m_final); self.ring_at(c[0],-c[1],self.m_final)
        self.text_near(f'#{self.m_a+1} → #{b+1}\n거리 {dist:.4f} mm\nΔX {dx:.4f}  ΔY {dy:.4f}',ep,self.m_final)
        self.statusBar().showMessage(f'#{self.m_a+1} → #{b+1} | 중심 거리 {dist:.6f} mm | ΔX {dx:.6f} | ΔY {dy:.6f}  (다음 측정: 첫 홀 클릭, ESC: 종료)')
        self.m_a=None
    def measure_selected(self):
        r=self.rows()
        if len(r)!=2: return self.error('홀 두 개를 선택하세요 (표에서 Ctrl+클릭, 또는 도면에서 드래그 선택)')
        self.clear_measure(); a,b=self.h[r[0]],self.h[r[1]]; dx,dy,dist=self.dist_info(a,b)
        pen=QPen(QColor('#ffe66d')); pen.setCosmetic(True); pen.setWidthF(1.6); self._mk(self.scene.addLine(a[0],-a[1],b[0],-b[1],pen),self.m_final)
        self.ring_at(a[0],-a[1],self.m_final); self.ring_at(b[0],-b[1],self.m_final)
        self.text_at(f'#{r[0]+1} → #{r[1]+1}\n거리 {dist:.4f} mm\nΔX {dx:.4f}  ΔY {dy:.4f}',QPointF((a[0]+b[0])/2,-(a[1]+b[1])/2),self.m_final)
        self.statusBar().showMessage(f'#{r[0]+1} → #{r[1]+1} | 중심 거리 {dist:.6f} mm | ΔX {dx:.6f} | ΔY {dy:.6f}')
    DIA_TOL=1e-6   # 같은 공구의 직경 비교 허용 오차 (mm)
    def issue_items(self):
        """[(등급, 메시지)]. 'err'=저장 차단(비정상 값, 동일 공구 직경 불일치), 'warn'=확인 후 저장 가능(중복 좌표)."""
        seen=set(); tools={}; out=[]
        for i,(x,y,d,t) in enumerate(self.h,1):
            if not all(math.isfinite(v) for v in (x,y,d)) or d<=0 or t<=0: out.append(('err',f'{i}: 비정상 값')); continue
            k=(round(x,4),round(y,4))
            if k in seen: out.append(('warn',f'{i}: 중복 좌표'))
            seen.add(k)
            if t in tools and abs(tools[t]-d)>self.DIA_TOL: out.append(('err',f'{i}: 동일 공구 직경 불일치'))
            else: tools.setdefault(t,d)
        for k,q in enumerate(self.slots,1):
            a,b,c,e,d,t=q[:6]
            if not all(math.isfinite(v) for v in q[:5]+q[6:]) or d<=0 or t<=0: out.append(('err',f'슬롯/원형 {k}: 비정상 값')); continue
            if t in tools and abs(tools[t]-d)>self.DIA_TOL: out.append(('err',f'슬롯 {k}: 같은 공구의 홀과 직경 불일치 (T{t:02d})'))
            else: tools.setdefault(t,d)
        return out
    def issues(self): return [m for _,m in self.issue_items()]
    @staticmethod
    def split_issues(items): return [m for l,m in items if l=='err'],[m for l,m in items if l=='warn']
    def check(self):
        errs,warns=self.split_issues(self.issue_items())
        if not errs and not warns: return self.error('기본 검사 통과 (외곽/장비 적합성 미검증)')
        txt=f'오류 {len(errs):,}건 (저장 차단)\n'+'\n'.join(errs[:50])
        txt+=f'\n\n경고 {len(warns):,}건 (확인 후 저장 가능)\n'+'\n'.join(warns[:50])
        self.error(txt)
    def compare(self): self.error(f'원본 {len(self.original):,}홀 / 현재 {len(self.h):,}홀\n순서 포함 완전 일치: {self.original==self.h}')
    def sort(self): self.snap(); self.h.sort(key=lambda h:h[3]); self.refresh()
    def png(self):
        p,_=QFileDialog.getSaveFileName(self,'현재 화면 저장','','PNG (*.png)')
        if p: self.view.grab().save(p,'PNG')
    def default_save_name(self,ext):
        stem=(self.path.stem+'_edit') if self.path else 'drill_new'; folder=self.path.parent if self.path else Path.home()
        return str(folder/f'{stem}_{datetime.now():%Y%m%d_%H%M%S}{ext}')
    def check_before_save(self):
        if not self.h and not self.slots: self.error('저장할 홀이 없습니다'); return False
        errs,warns=self.split_issues(self.issue_items())
        if errs: self.error(f'오류 {len(errs):,}건을 먼저 수정하세요 (분석 > 오류 검사)\n'+'\n'.join(errs[:5])); return False
        if warns:
            msg=f'경고 {len(warns):,}건이 있습니다 (분석 > 오류 검사)\n'+'\n'.join(warns[:5])+('\n...' if len(warns)>5 else '')+'\n\n경고를 그대로 둔 채 저장할까요?'
            if QMessageBox.question(self,'저장 전 확인',msg)!=QMessageBox.Yes: return False
        return True
    def save(self):
        if not self.check_before_save(): return
        p,_=QFileDialog.getSaveFileName(self,'드릴 데이터 저장 (Excellon)',self.default_save_name('.drl'),'Excellon Drill (*.drl);;Text (*.txt);;All (*)')
        if not p: return
        if not Path(p).suffix: p+='.drl'
        if Path(p).exists(): return self.error('기존 파일 덮어쓰기 금지: 새 이름을 사용하세요')
        if self.depth_map:                                   # 깊이 제어 파일: 깊이를 잃는 홀이 있으면 확인
            lost=sum(1 for h in self.h if not self.depth_of(h) and depth_key(h[0],h[1],h[2]) not in getattr(self,'nodepth_keys',set()))   # 원래 깊이 없던 홀은 제외
            if lost and QMessageBox.question(self,'깊이 정보 확인',f'깊이 제어(G08) 정보가 없는 홀 {lost:,}개가 있습니다 (추가·이동·미러한 홀 등).\n이 홀은 깊이 지정 없이 일반 드릴로 기록됩니다. 저장할까요?')!=QMessageBox.Yes: return
        tools={r[5]:r[4] for r in self.slots}; tools.update({h[3]:h[2] for h in self.h})
        lines=['M48','METRIC']+[f'T{t:02d}C{d:.9f}' for t,d in sorted(tools.items())]+['%','G90']; prev=None; cz=None
        for h in self.h:
            x,y,d,t=h; z=self.depth_of(h)
            if t!=prev:
                if cz: lines.append('G09'); cz=None
                lines.append(f'T{t:02d}'); prev=t
            if z!=cz:                                          # 깊이 구간: G08Z… ~ G09
                if cz: lines.append('G09')
                if z: lines.append(f'G08{z}' if z!='Z?' else 'G08')
                cz=z
            lines.append(f'X{x:.9f}Y{y:.9f}')
        if cz: lines.append('G09')
        for q in self.slots:          # 슬롯은 G85, 원형 가공은 G84로 홀 뒤에 기록
            a,b,c,e,d,t=q[:6]
            if t!=prev: lines.append(f'T{t:02d}'); prev=t
            lines.append(f'X{a:.9f}Y{b:.9f}G84X{q[6]:.9f}' if len(q)>6 else f'X{a:.9f}Y{b:.9f}G85X{c:.9f}Y{e:.9f}')
        Path(p).write_text('\n'.join(lines+['M30'])+'\n',encoding='ascii')
        self.statusBar().showMessage(f'저장 완료: {p} ({len(self.h):,}홀'+self.route_text()+f', 공구 {len(tools)}개)')
    def save_csv(self):
        if not self.check_before_save(): return
        p,_=QFileDialog.getSaveFileName(self,'CSV로 저장',self.default_save_name('.csv'),'CSV (*.csv)')
        if not p: return
        if not Path(p).suffix: p+='.csv'
        if Path(p).exists(): return self.error('기존 파일 덮어쓰기 금지: 새 이름을 사용하세요')
        with open(p,'w',encoding='utf-8',newline='') as f:
            wr=csv.writer(f); wr.writerow(['x','y','diameter','tool'])
            for x,y,d,t in self.h: wr.writerow([f'{x:.9f}',f'{y:.9f}',f'{d:.9f}',t])
        self.statusBar().showMessage(f'CSV 저장 완료: {p} ({len(self.h):,}홀)'+(f' — 슬롯/원형 가공 {len(self.slots):,}개는 CSV 형식에 담을 수 없어 제외 (드릴 데이터 저장에는 포함)' if self.slots else ''))
if __name__=='__main__':
    app=QApplication(sys.argv); app.setApplicationName(APP_NAME); apply_theme(app)
    w=Window(); w.show(); sys.exit(app.exec())
