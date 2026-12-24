#!/usr/bin/env python3
"""Hook `PreToolUse` do Claude Code: segura comando perigoso até você liberar na aba Aprovações do painel.

As regras estão no freio.py. Comando comum passa direto, sem falar com o painel. Sem painel no ar, sem página aberta, com o botão "Responder no
terminal" ou com qualquer erro na conversa, quem pergunta é o próprio Claude, no terminal, mesmo no modo sem permissões.
Numa execução sem ninguém para responder (`claude -p`), essa pergunta vale como recusa. O Claude do Windows chama este mesmo arquivo pelo
`wsl.exe`, com `--windows`. Como ligar: README, seção "Freio para comando perigoso".
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # o `python -I` não procura aqui

import freio  # noqa: E402

URL = os.environ.get('PAINEL_COMANDO_URL', 'ws://127.0.0.1:8787/comando')
COMMAND_MAX = 20_000  # o mesmo limite do painel.py


def ask_painel(request: dict) -> dict | None:
    """Decisão da página; None quando o painel está fora do ar ou deixou para o terminal."""
    from websockets.exceptions import WebSocketException  # só aqui: carregar isto em todo comando custaria mais que o resto do hook
    from websockets.sync.client import connect
    try:
        with connect(URL, open_timeout=2, proxy=None) as painel:
            painel.send(json.dumps(request, ensure_ascii=False))
            reply = json.loads(painel.recv())
    except (OSError, ValueError, WebSocketException):
        return None
    decision = reply.get('decision') if isinstance(reply, dict) else None
    return decision if isinstance(decision, dict) else None


def answer(why: str, decision: dict | None) -> dict:
    action, comment = (decision or {}).get('action'), str((decision or {}).get('comment') or '').strip()
    if action == 'approve':
        result, reason = 'allow', 'Liberado por você no Wallcode.'
    elif action == 'reject':
        result = 'deny'
        reason = f'Bloqueado pelo usuário no Wallcode. Motivo do freio: {why}. ' + (f'Comentário do usuário:\n\n{comment}' if comment else
                                                                                   'Não tente o mesmo efeito por outro caminho: pergunte o que fazer.')
    else:
        result, reason = 'ask', f'Freio do Wallcode: {why}'
    return {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': result, 'permissionDecisionReason': reason}}


def main() -> None:
    windows = '--windows' in sys.argv
    try:
        event = json.loads(sys.stdin.buffer.read().decode('utf-8-sig', errors='replace'))
        command, tool = event['tool_input']['command'], event['tool_name']
    except (ValueError, KeyError, TypeError):
        return
    if tool not in ('Bash', 'PowerShell') or not isinstance(command, str):
        return
    folder = str(event.get('cwd') or '')
    home = re.match(r'(.*?)[\\/]\.claude[\\/]', str(event.get('transcript_path') or '')) if windows else None
    why = freio.check(command, folder, tool, windows, home[1] if home else None)
    if not why:
        return
    decision = ask_painel({'session_id': event.get('session_id'), 'cwd': folder, 'command': command[:COMMAND_MAX],
                           'truncated': len(command) > COMMAND_MAX, 'why': why, 'windows': windows})
    print(json.dumps(answer(why, decision)))


if __name__ == '__main__':
    main()
