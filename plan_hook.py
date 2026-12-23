#!/usr/bin/env python3
"""Hook `PermissionRequest` do Claude Code: plano (`ExitPlanMode`) e passo de teste guiado (`AskUserQuestion`) no painel.

O plano aparece na página Planos e o passo (pergunta com `header` "Passo N/M") na página
Testes; o hook espera a resposta de lá. Sem painel no ar, sem página do painel aberta, com o botão
"Responder no terminal" ou com qualquer erro, o hook não imprime nada e o Claude faz a pergunta normal no terminal.
Como ligar no ~/.claude/settings.json: README, seções "Aprovar plano pelo painel" e "Testes guiados pelo painel".
"""

import json
import os
import re
import sys

from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

URL = os.environ.get('PAINEL_PLANO_URL', 'ws://127.0.0.1:8787/plano')
STEP_URL = os.environ.get('PAINEL_PASSO_URL', 'ws://127.0.0.1:8787/passo')
PLAN_MAX = 50_000  # o mesmo limite do painel.py
MODES = ('default', 'acceptEdits', 'auto', 'dontAsk', 'bypassPermissions')
STEP_HEADER = re.compile(r'Passo (\d{1,2})/(\d{1,2})')
STEP_LABELS = {'ok': 'OK', 'skip': 'Pular'}
STEP_OPTIONS = ['Deu errado', 'OK', 'Pular']  # em ordem alfabética; os botões da página


def previous_mode(transcript) -> str:
    """Último modo de permissão antes do plano, como ficou gravado no transcript da sessão."""
    mode = 'default'
    try:
        with open(transcript, errors='replace') as lines:
            for line in lines:
                if '"permissionMode"' not in line:
                    continue
                try:
                    value = json.loads(line).get('permissionMode')
                except (ValueError, AttributeError):
                    continue
                if value in MODES:
                    mode = value
    except (OSError, TypeError):
        pass
    return mode


def answer(tool_input: dict, decision: dict) -> dict | None:
    """Saída do hook para a decisão da página; None deixa a pergunta no terminal."""
    if decision.get('action') == 'approve' and decision.get('mode') in MODES:
        result = {'behavior': 'allow', 'updatedInput': tool_input,
                  'updatedPermissions': [{'type': 'setMode', 'mode': decision['mode'], 'destination': 'session'}]}
    elif decision.get('action') == 'reject':
        comment = str(decision.get('comment') or '').strip() or 'Sem comentário. Pergunte o que precisa mudar.'
        result = {'behavior': 'deny', 'message': f'Plano recusado no Wallcode. Ajuste pedido:\n\n{comment}'}
    else:
        return None
    return {'hookSpecificOutput': {'hookEventName': 'PermissionRequest', 'decision': result}}


def ask_painel(url: str, request: dict) -> dict | None:
    """Manda o pedido ao painel e espera a decisão; None quando o painel está fora do ar ou deixou para o terminal."""
    try:
        with connect(url, open_timeout=2, proxy=None) as painel:
            painel.send(json.dumps(request, ensure_ascii=False))
            reply = json.loads(painel.recv())
    except (OSError, ValueError, WebSocketException):
        return None  # painel fora do ar ou fechado no meio: o terminal assume
    decision = reply.get('decision') if isinstance(reply, dict) else None
    return decision if isinstance(decision, dict) else None


def step_question(tool_input: dict) -> tuple[dict, int, int] | None:
    """A pergunta do passo de teste guiado: uma só, com `header` "Passo N/M" e as opções OK, Pular e Deu errado.

    Pergunta com outras opções fica no terminal: a página só tem os botões do passo.
    """
    questions = tool_input.get('questions')
    if not isinstance(questions, list) or len(questions) != 1 or not isinstance(questions[0], dict):
        return None
    question = questions[0]
    match = STEP_HEADER.fullmatch(str(question.get('header') or '').strip())
    if not match or not isinstance(question.get('question'), str) or not question['question'].strip():
        return None
    options = question.get('options')
    labels = [str(o.get('label')) for o in options if isinstance(o, dict)] if isinstance(options, list) else []
    if sorted(labels) != STEP_OPTIONS:
        return None
    return question, int(match[1]), int(match[2])


def step_answer(tool_input: dict, question: dict, decision: dict) -> dict | None:
    """Saída do hook com a resposta do passo, no formato que o AskUserQuestion aceita (`answers` no `updatedInput`)."""
    action = decision.get('action')
    if action == 'fail':
        text = 'Deu errado: ' + (str(decision.get('comment') or '').strip() or 'sem descrição. Pergunte o que apareceu.')
    elif action in STEP_LABELS:
        text = STEP_LABELS[action]
    else:
        return None
    result = {'behavior': 'allow', 'updatedInput': {**tool_input, 'answers': {question['question']: text}}}
    return {'hookSpecificOutput': {'hookEventName': 'PermissionRequest', 'decision': result}}


def main() -> None:
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return
    if not isinstance(event, dict) or not isinstance(event.get('tool_input'), dict):
        return
    tool_input = event['tool_input']
    if event.get('tool_name') == 'AskUserQuestion':
        step = step_question(tool_input)
        if not step:
            return
        question, number, total = step
        decision = ask_painel(STEP_URL, {'agent': 'Claude', 'session_id': event.get('session_id'), 'cwd': event.get('cwd'),
                                         'step': number, 'total': total, 'text': question['question']})
        output = step_answer(tool_input, question, decision) if decision else None
    elif event.get('tool_name') == 'ExitPlanMode':
        plan = tool_input.get('plan')
        if not isinstance(plan, str) or not plan.strip():
            return
        decision = ask_painel(URL, {'session_id': event.get('session_id'), 'cwd': event.get('cwd'), 'plan': plan[:PLAN_MAX],
                                    'truncated': len(plan) > PLAN_MAX, 'previous_mode': previous_mode(event.get('transcript_path'))})
        output = answer(tool_input, decision) if decision else None
    else:
        return
    if output:
        print(json.dumps(output))


if __name__ == '__main__':
    main()
