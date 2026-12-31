# SPDX-License-Identifier: Apache-2.0
"""Метрики завершённого запроса без текста диалога и ID."""
import math


def parse_done(line, generated, *, max_depth=3,context=4096,max_proposals=None):
    tag,count,eos,ttft,decode,total,*extra=line.split()
    if tag!=b'DONE' or int(count)!=generated or generated<0 or eos not in (b'0',b'1'):
        raise RuntimeError('Неполная выдача')
    ttft,decode,total=map(float,(ttft,decode,total))
    if not all(math.isfinite(x) and x>=0 for x in (ttft,decode,total)):
        raise RuntimeError('Некорректное время выдачи')
    rate=(generated-1)*1000/decode if decode>0 and generated>1 else 0
    timings=dict(ttft_ms=ttft,decode_ms=decode,total_ms=total,tokens_per_second=round(rate,2))
    # У ранее собранных P35 и P36 нет счётчиков. Не подставляем нули.
    if extra:
        if (extra[0],len(extra)) not in ((b'D1',12),(b'D2',16),(b'D3',20),(b'D4',21)):
            raise RuntimeError('Неизвестный формат счётчиков DFlash2')
        counts=list(map(int,extra[1:9]))
        depth,calls,proposed,accepted,rollbacks,solo,paused,discarded=counts
        draft,verify,rollback=map(float,extra[9:12])
        waves=calls-discarded
        if (min(counts)<0 or depth>max_depth or (depth==0 and calls)
                or not waves<=proposed<=waves*(max_proposals or depth) or accepted>proposed
                or rollbacks>waves or paused+discarded>solo
                or not all(math.isfinite(x) and x>=0 for x in (draft,verify,rollback))):
            raise RuntimeError('Несогласованные счётчики DFlash2')
        timings['dflash']=dict(depth=depth,calls=calls,proposed=proposed,accepted=accepted,
            rollbacks=rollbacks,solo=solo,paused=paused,discarded=discarded,
            propose_ms=draft,save_verify_ms=verify,rollback_ms=rollback)
        if extra[0] in (b'D2',b'D3',b'D4'):
            one,inject,build=map(float,(extra[12],extra[13],extra[15]))
            moved=int(extra[14])
            if moved<0 or not all(math.isfinite(x) and x>=0 for x in (one,inject,build)):
                raise RuntimeError('Некорректные данные профиля')
            timings['dflash'].update(solo_ms=one,inject_ms=inject,swap_bytes=moved,build_ms=build)
        if extra[0] in (b'D3',b'D4'):
            hit,cut=map(int,extra[16:18])
            if not 0<=hit<=cut<context or hit%128 or cut%128:
                raise RuntimeError('Граница кеша истории')
            timings.update(prefix_hit=hit,prefix_saved=cut)
        if extra[0]==b'D4':
            stop=extra[18].decode('ascii')
            correction,bonus=map(int,extra[19:21])
            if (stop not in ('eos','limit','cancelled') or (stop=='eos')!=(eos==b'1')
                    or min(correction,bonus)<0 or correction+bonus>waves
                    or correction>rollbacks or (stop=='limit' and correction+bonus!=waves)):
                raise RuntimeError('Причина остановки или число корректирующих ID')
            timings.update(stop_reason=stop)
            timings['dflash'].update(corrections=correction,bonus=bonus)
        if extra[0]==b'D3':
            hashes=[v.decode('ascii') for v in extra[18:20]]
            if any(len(h)!=64 or any(c not in '0123456789abcdef' for c in h) for h in hashes):
                raise RuntimeError('Отпечаток состояния')
            timings['_state']=hashes
    return eos==b'1',timings
