#!/usr/bin/env python3
"""Status line do Claude Code: mostra o uso do plano e grava para o painel (claude-usage.json).

O Claude Code manda um JSON no stdin; `rate_limits` só vem em plano Pro/Max e depois da
primeira resposta da sessão (https://code.claude.com/docs/en/statusline.md).
"""

import json
import sys
import time
from pathlib import Path

OUT = Path(__file__).with_name('claude-usage.json')

try:
    data = json.load(sys.stdin)
except json.JSONDecodeError:
    data = {}

limits = data.get('rate_limits') or {}
windows = [
    {'minutes': minutes, 'used': w['used_percentage'], 'resets_at': w['resets_at']}
    for key, minutes in (('five_hour', 300), ('seven_day', 10080))
    if (w := limits.get(key)) and w.get('used_percentage') is not None
]

if windows:
    tmp = OUT.with_suffix('.tmp')
    tmp.write_text(json.dumps({'as_of': time.time(), 'windows': windows}))
    tmp.replace(OUT)  # troca atômica: o painel nunca lê o arquivo pela metade

names = {300: '5h', 10080: 'semana'}
print(' · '.join(f"{names[w['minutes']]} {round(w['used'])}%" for w in windows) or 'uso: aguardando 1ª resposta')
