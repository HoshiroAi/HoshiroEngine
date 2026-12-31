# SPDX-License-Identifier: Apache-2.0
"""Общие настройки SM86 для сервера и измерения фиксированной длины."""
from .weights import resolve

# Включение только по замерам полных запросов на RTX 3060 12 ГиБ.
# Явно переданные параметры имеют приоритет. Запуск с --baseline
# воспроизводит базовые варианты без подбора ускорений.
# Ёмкости для 40 слоёв V4-Mid и V4-High. Оценены по исходным top-8 на входе
# essay, проверены отдельно на code и 3984 + 96. Планировщик пропускает
# эту карту при другом бюджете, в том числе после роста KV.
MID_SLOTS = (
    256, 256, 256, 256, 256, 256, 80, 88, 112, 104,
    72, 104, 256, 256, 256, 64, 80, 88, 256, 56,
    56, 88, 256, 96, 56, 88, 256, 80, 96, 256,
    104, 72, 80, 104, 88, 256, 256, 256, 256, 256,
)
HIGH_SLOTS = (
    256, 256, 256, 256, 256, 256, 40, 56, 256, 56,
    40, 48, 256, 256, 256, 40, 40, 56, 256, 32,
    40, 56, 256, 256, 32, 56, 256, 48, 56, 56,
    56, 40, 32, 48, 56, 256, 40, 56, 256, 256,
)
V4 = dict(hc_mma=3, draft_mma=2, bf_panel=1, router_panel=1, routed_pack=4, stage_misses=5,
          walk=3, cache_bands=2, moe_unroll=8, prefill_panel=1024, qsa_mode=5)
GLIMMER = dict(walk=5, accum=3, split_k=2, packed_quant=3, split_kv=2, chunk=64,
               branches=3, tree_rows=8, tree_scale=1.0, selector_scale=0.75)
# При переносе кодов с CPU второй блок DFlash2 частично скрыт за DMA.
# Режим 3 сохраняет одну раскладку кодов в RAM и VRAM при смене бюджета.
GLIMMER_SPLIT = dict(GLIMMER, branches=6, tree_rows=16, prefetch=3)
TUNING = {
    'qwen4-v4-low': dict(V4, quant_mma=5, cache_bands=1),
    'qwen4-v4-mid': dict(V4, layer_slots='prefer:' + ','.join(map(str, MID_SLOTS))),
    'qwen4-v4-high': dict(V4, layer_slots='prefer:' + ','.join(map(str, HIGH_SLOTS))),
    'glimmer-v3-low': dict(GLIMMER, graph=2, walk=7, split_kv=4),
    'glimmer-v3-mid': dict(GLIMMER_SPLIT),
    'glimmer-v3-high': dict(GLIMMER_SPLIT),
    # При замене FP32-пути относительного внимания в Inkling на HMMA
    # расходятся 2 из 192 argmax на общем входе. Сохраняем исходный.
    'inkling-2-mini': dict(walk=2, chunk=256, accum=3, split_k=2, split_kv=3, packed_quant=3, graph=2, grouped=10,
                           branches=2, tree_rows=8, tree_scale=0.35, selector_scale=0.5),
    'qwen38-low': dict(walk=11, chunk=64, accum=3, split_k=2, packed_quant=3, split_kv=4, graph=2,
                       branches=2, tree_rows=8, tree_scale=1.0, selector_scale=0.5),
    'qwen38-mid': dict(walk=6, accum=3, split_k=2, packed_quant=3, split_kv=4, prefetch=3,
                       branches=4, tree_rows=16, tree_scale=1.0, selector_scale=0.75),
}

FAST = {
    'glimmer-v3-low': dict(walk=10, chunk=1024, split_kv=7),
    'qwen38-low': dict(walk=10, chunk=1024, split_kv=7),
    'inkling-2-mini': dict(split_kv=7),
}


def fast_option(parser):
    parser.add_argument('--fast', action='store_true',
                        help='Glimmer Low, Qwen3.8 Low и Inkling. Ускоренные проекции и внимание могут менять ID ответа')


def configure(args, draft):
    model = resolve(args.profile)
    mid = model.startswith('qwen4-')
    n = args.ctx_size or (4096 if mid else 2048)
    base = {} if mid else dict(walk=0, graph=0, grouped=0, accum=0, split_k=1,
                               packed_quant=0, prefetch=0, split_kv=0, quant_mma=2,
                               kv_bits=4 if n>32768 else 8 if n>8192 else 16, chunk=32)
    fast = getattr(args, 'fast', False)
    if fast and (model not in FAST or getattr(args, 'baseline', False)):
        raise ValueError('--fast доступен для Glimmer Low, Qwen3.8 Low и Inkling без --baseline')
    if not getattr(args, 'baseline', False):
        base.update(TUNING[model])
        if fast:
            base.update(FAST[model])
            # Не отнимаем у KV, проектора и независимых ветвей память
            # под длинную панель. Точность KV задаётся отдельно.
            if n>4096 or getattr(args, 'fanout', 1)>1 or getattr(args, 'vision', False):
                base['chunk']=min(base['chunk'],256)
        if model in ('inkling-2-mini','qwen38-low') and n>8192:
            # При большом окне сохраняем резерв исходного профиля под KV.
            base['chunk']=32
        if model=='qwen4-v4-mid' and n>8192:
            # Временная копия KV в QSA для панели 128 на длинной истории.
            base['qsa_mode']=7
    if mid and getattr(args, 'slots', None) is not None:
        base.pop('layer_slots', None)
    if mid and getattr(args, 'hc_mma', None) in (0, 1, 2):
        base['prefill_panel'] = 512 if args.hc_mma else 128
    if not mid and getattr(args, 'sparse', 0):
        base['split_kv'] = 2
    if not draft:
        base.pop('draft_head', None)
        base.pop('draft_mma', None)
    if not mid and (getattr(args, 'fanout', 1)>1 or getattr(args, 'vision', False)):
        base['graph'] = 0
    # При четырёх ответах Glimmer Low проверяет по 8 строк на дерево.
    # Более широкие деревья вариантов с выгрузкой здесь не используются.
    single_chain = getattr(args, 'fanout', 1)>1 and model!='glimmer-v3-low'
    if not draft or single_chain or getattr(args, 'vision', False):
        for key in ('branches', 'tree_rows', 'tree_scale', 'selector_scale'):
            base.pop(key, None)
    for key, value in base.items():
        if getattr(args, key, None) is None:
            setattr(args, key, value)
    args.ctx_size = n
    return model
