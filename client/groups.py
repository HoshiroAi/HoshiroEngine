# SPDX-License-Identifier: Apache-2.0
"""Групповой запрос с общим началом для Glimmer. Время измеряется по всей группе."""
import time

def prefix(prompts):
    n=min(map(len,prompts))-1
    for p in prompts[1:]:
        n=next((i for i in range(n) if p[i]!=prompts[0][i]),n)
    return n

def generate(send,read,prompts,limit,depth,private,special=None):
    n=len(prompts)
    shared=prefix(prompts)
    if shared<0 or max(map(len,prompts))-shared+limit>private:
        raise ValueError('Не помещается продолжение, уменьшите max_tokens или увеличьте --fanout-tail')
    request=' '.join(str(len(p))+' '+' '.join(map(str,p)) for p in prompts)
    tokens=[[] for _ in prompts]
    pieces=[bytearray() for _ in prompts]
    counters=[None]*n
    first=[None]*n
    last=[None]*n
    begin=time.monotonic()
    send(f'F {limit} {depth} {n} '+request)
    while True:
        row=read().split()
        if not row:
            raise RuntimeError('Остановлен вычислительный процесс')
        if row[0]==b'FDONE':
            break
        if row[0]==b'SLOT':
            i,count,stop,proposed,accepted=map(int,row[1:])
            if count!=len(tokens[i]) or not 0<=accepted<=proposed:
                raise RuntimeError('Счётчики группового запроса')
            counters[i]=dict(predicted_n=count,reason='stop' if stop else 'length',
                             draft_n=proposed,draft_n_accepted=accepted)
        elif row[0]==b'B' and row[2]==b'T':
            i=int(row[1])
            token=int(row[3])
            last[i]=time.monotonic()
            if first[i] is None:first[i]=last[i]
            tokens[i].append(token)
            if len(row)>4:
                pieces[i].extend(bytes.fromhex(row[4].decode()))
            elif special:
                pieces[i].extend(special.get(token,'').encode())
        else:
            raise RuntimeError('Ошибка в потоке группового запроса')
    end=time.monotonic()
    if any(v is None for v in counters) or int(row[1])!=shared or int(row[9]):
        raise RuntimeError('Групповой запрос выполнен не полностью')
    total=sum(map(len,tokens))
    inputs=sum(map(len,prompts))
    for i,c in enumerate(counters):
        if first[i] is not None:
            c['ttft_ms']=1000*(first[i]-begin)
            c['total_ms']=1000*(last[i]-begin)
            if len(tokens[i])>1 and last[i]>first[i]:
                c['decode_tps']=(len(tokens[i])-1)/(last[i]-first[i])
    start_decode=max((t for t in first if t is not None),default=None)
    participating=sum(t is not None for t in first)
    info=dict(fanout=n,prompt_n=inputs,computed_prompt_n=inputs-(n-1)*shared,
              shared_n=shared,predicted_n=total,depth=depth,calls=int(row[2]),rows=int(row[3]),
              prompt_ms=float(row[4]),engine_total_ms=float(row[5]),
              propose_ms=float(row[6]),verify_ms=float(row[7]),inject_ms=float(row[8]),
              slots=counters,total_ms=1000*(end-begin),aggregate_tps=total/(end-begin),
              aggregate_decode_tps=(total-participating)/(end-start_decode) if start_decode and total>participating else None)
    return [s.decode('utf-8','replace') for s in pieces],tokens,info

def complete(session,req):
    profile=session.profile
    prompts=req['prompt']
    if not 1<=len(prompts)<=profile.fanout or profile.fanout<=1:
        raise ValueError('Для группы нужен Glimmer с --fanout от 2 до 4')
    if req.get('stream') or req.get('stop') or req.get('temperature',profile.defaults['temperature'])!=0:
        raise ValueError('Для группы требуется temperature=0, без stream и stop')
    if not all(isinstance(p,(str,list)) for p in prompts):
        raise ValueError('Ожидается список строк или векторов токенов')
    rows=[session.prepare(dict(req,prompt=p),True) for p in prompts]
    ids=[row[0] for row in rows]
    limit=min(row[1] for row in rows)
    if not req.get('max_tokens') and not req.get('max_completion_tokens'):
        limit=min(128,limit,profile.tail-max(map(len,ids))+prefix(ids))
    if limit<1:raise ValueError('Под входные данные требуется увеличить --fanout-tail')
    answers,_,info=generate(session.send,session.get,ids,limit,profile.depth,profile.tail,session.fmt.special)
    if session.record:session.record(info)
    usage=dict(prompt_tokens=info['prompt_n'],completion_tokens=info['predicted_n'],
               total_tokens=info['predicted_n']+info['prompt_n'])
    choices=[dict(index=i,text=s,finish_reason=info['slots'][i]['reason']) for i,s in enumerate(answers)]
    return dict(choices=choices,usage=usage,timings=info)
