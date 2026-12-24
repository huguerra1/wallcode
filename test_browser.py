"""Validação real da interface com Chrome e dados controlados, sem alterar agentes."""
import base64
import http.server
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch
from websockets.sync.client import connect
import fundos
import navegador
import painel
import revisao
import terminal
import wsl
from test_fundos import GIF, MP4, WEBM
from test_navegador import Site
from test_revisao import FAKE as FAKE_HUNK
from dashboard import decorate


def check_terminal(root, evaluate, wait, click, command, width, screenshot):
    """Devtator de verdade com um agente falso, que mostra cada tecla que chega."""
    folder = root / 'loja'
    subprocess.run(['git', 'init', '-q', str(folder)], check=True)
    (folder / 'novo.py').write_text('print("mudou")\n')
    fake = root / 'agente'
    fake.write_text('#!/bin/bash\nstty -icanon -echo -isig -icrnl lnext undef\necho "agente pronto"\nexec cat -v\n')
    fake.chmod(0o755)
    terminal.AGENTS = {'claude': {'label': 'Claude', 'command': str(fake)}}
    shown = lambda: terminal.tmux('capture-pane', '-p', '-t', '=loja:').stdout

    def on_screen(text):
        for _ in range(80):
            if text in shown():
                return
            time.sleep(.1)
        raise AssertionError((text, shown(), evaluate("document.body.innerText")))

    def key(name, code, number, modifiers=0, text=None):
        event = {'key': name, 'code': code, 'windowsVirtualKeyCode': number, 'modifiers': modifiers}
        command('Input.dispatchKeyEvent', {'type': 'keyDown', **event, **({'text': text} if text else {})})
        command('Input.dispatchKeyEvent', {'type': 'keyUp', **event})

    width(1366)
    command('Emulation.setEmulatedMedia', {'features': [{'name': 'prefers-color-scheme', 'value': 'dark'}]})
    evaluate("location.hash='#terminal'")
    evaluate(f"document.getElementById('terminal-dir').value={json.dumps(str(folder))}")
    click('#terminal-submit')
    wait("location.hash === '#terminal/loja'")
    on_screen('agente pronto')
    wait("document.querySelector('.xterm-rows')?.textContent.includes('agente pronto')")
    evaluate("window.semRecarregar = true")
    command('Input.insertText', {'text': 'olá'})
    on_screen('ol')
    key('Enter', 'Enter', 13, 8, '\r')
    on_screen('^[^M')  # Shift+Enter
    evaluate("""(() => { const d=new DataTransfer(); d.items.add(new File(['x'],'p.png',{type:'image/png'}));
        document.querySelector('#terminal-screen textarea').dispatchEvent(new ClipboardEvent('paste',{clipboardData:d,bubbles:true,cancelable:true})); })()""")
    on_screen('^V')
    key('F3', 'F3', 114)
    on_screen('novo.py')
    key('F5', 'F5', 116)
    time.sleep(.5)
    assert evaluate("window.semRecarregar === true"), 'o F5 recarregou a página'
    wait("document.querySelector('.xterm-rows').textContent.includes('novo.py')")
    wait('view.term.cols > 120 && view.term.rows > 40')  # ocupa a tela toda
    screenshot('terminal-devtator.png', beyond=False)  # a captura além da janela muda o tamanho do terminal
    assert evaluate('view.term.cols > 120'), 'o terminal encolheu sozinho'
    for size in (150, 100):
        evaluate(f'setLook({{size:{size}}})')
        wait('document.documentElement.scrollHeight <= innerHeight')
    # a última linha aparece inteira em qualquer altura de janela, liso e com vidro
    inside = '''(() => { const box = document.getElementById('terminal-screen'), css = getComputedStyle(box), r = box.getBoundingClientRect(),
        s = document.querySelector('.xterm-screen').getBoundingClientRect();
        return s.bottom <= r.bottom - parseFloat(css.paddingBottom) - 1 + .5 && s.right <= r.right - parseFloat(css.paddingRight) - 1 + .5; })()'''
    for glass in ('true', 'false'):
        evaluate(f'setWall({{glass:{glass}}})')
        for height in range(1000, 1018, 3):
            command('Emulation.setDeviceMetricsOverride', {'width': 1366, 'height': height, 'deviceScaleFactor': 1, 'mobile': False})
            wait(f'innerHeight === {height}')
            wait(inside)
    width(1366)
    assert not evaluate("Boolean(document.querySelector('.terminal-bar [data-beside]'))"), 'o Navegador abre pelas abas do topo'
    # dividir com o terminal ou o navegador em tela cheia: a página de fora sai de baixo das divisões
    for full in ('#terminal/loja', '#navegador'):
        evaluate(f"location.hash='{full}'")
        wait("document.querySelector('main').getBoundingClientRect().height > 200")
        click('[data-layout="terminal navegador"]')
        wait("layout && leaves(layout).every(l => paneWindow(l.id)?.document.querySelector('main'))")
        assert not evaluate("document.querySelector('main').checkVisibility()"), full + ' continuou atrás das divisões'
        assert evaluate("document.getElementById('panes').getBoundingClientRect().height > innerHeight - 90"), full
        click('[data-layout=""]')
        wait('!layout')
    evaluate("location.hash='#terminal/loja'")
    wait("document.querySelector('.xterm-rows')?.textContent.includes('novo.py')")
    wait('view.term.cols > 120')
    # botão direito numa divisão do tmux: só o menu dele, e aberto depois de soltar o botão
    terminal.tmux('split-window', '-h', '-t', '=loja:', 'sleep 60')
    evaluate("window.menus = []; addEventListener('contextmenu', e => setTimeout(() => menus.push(e.defaultPrevented)), true)")
    time.sleep(.5)

    def mouse(x, y, button, modifiers=0):
        command('Input.dispatchMouseEvent', {'type': 'mouseMoved', 'x': x, 'y': y, 'modifiers': modifiers})
        time.sleep(.2)
        for kind in ('mousePressed', 'mouseReleased'):
            command('Input.dispatchMouseEvent', {'type': kind, 'x': x, 'y': y, 'button': button, 'clickCount': 1, 'modifiers': modifiers})
        time.sleep(.5)

    in_menu = "Array.from(document.querySelectorAll('.xterm-rows > div')).find(e => e.textContent.includes('Dividir embaixo'))"
    mouse(900, 400, 'right', 8)  # Shift: o do navegador
    assert not evaluate(f"Boolean({in_menu})")
    mouse(900, 400, 'right')
    wait(in_menu)
    assert evaluate("JSON.stringify(menus)") == '[false,true]', evaluate("JSON.stringify(menus)")
    screenshot('terminal-menu.png', beyond=False)
    mouse(920, evaluate(f"(r => r.top + r.height / 2)({in_menu}.getBoundingClientRect())"), 'left')
    assert len(terminal.tmux('list-panes', '-t', '=loja:').stdout.splitlines()) == 3, 'o clique no item não dividiu'
    terminal.tmux('kill-pane', '-t', '=loja:')
    terminal.tmux('kill-pane', '-t', '=loja:')
    for value in (1366, 880, 390):
        width(value)
        wait(f"document.documentElement.scrollWidth <= {value} && document.querySelector('.xterm-screen').getBoundingClientRect().right <= {value}")
    width(1366)
    wait('view.term.cols > 120')  # volta ao tamanho depois de estreitar
    click('.terminal-bar a')
    wait("!document.querySelector('.xterm') && document.getElementById('terminal-list').checkVisibility()")
    assert [s['name'] for s in terminal.sessions()] == ['loja'], 'sair da página encerrou a sessão'
    evaluate("window.prompt = () => 'Deploy sábado'")
    click('#terminal-list [data-rename]')
    wait("document.querySelector('#terminal-list .task-title').textContent === 'Deploy sábado'")
    screenshot('terminal-lista.png')
    evaluate("location.hash='#terminal/loja'")
    wait("document.querySelector('.xterm-rows')?.textContent.includes('novo.py')")
    current = "document.querySelector('.term-tabs [aria-current]')"
    assert evaluate(f'{current}.textContent') == 'Deploy sábado'
    # abas: abre outro terminal e troca entre os dois sem passar pela lista
    other = root / 'estoque'
    other.mkdir()
    evaluate("location.hash='#terminal'")
    evaluate(f"document.getElementById('terminal-dir').value={json.dumps(str(other))}")
    click('#terminal-submit')
    wait("location.hash === '#terminal/estoque' && document.querySelectorAll('.term-tabs a').length === 2")
    wait("document.querySelector('.xterm-rows')?.textContent.includes('agente pronto')")
    screenshot('terminal-abas.png', beyond=False)
    click('.term-tabs a[href="#terminal/loja"]')
    wait("view?.name === 'loja' && document.querySelector('.xterm-rows')?.textContent.includes('novo.py')")
    assert evaluate(f'{current}.textContent') == 'Deploy sábado'
    assert evaluate("document.activeElement.closest('#terminal-screen') !== null"), 'trocar de aba não levou o teclado para o terminal'
    click('.term-tabs [aria-current]')
    assert evaluate("document.activeElement.closest('#terminal-screen') !== null"), 'clicar na aba atual tirou o teclado do terminal'
    evaluate("window.tabsBefore = terminals; terminals = [...terminals, ...Array.from({length:12}, (_, i) => ({name:'x' + i, label:'Terminal de teste ' + i}))]; renderTerminals()")
    for value in (1366, 880, 390):
        width(value)
        wait(f"document.documentElement.scrollWidth <= {value}")
    width(1366)
    screenshot('terminal-muitas-abas.png', beyond=False)
    evaluate('terminals = tabsBefore; renderTerminals()')
    click('.term-tabs a[href="#terminal/estoque"]')
    wait("view?.name === 'estoque'")
    # +: outro igual, colado na última aba
    gap = "document.querySelector('[data-more]').getBoundingClientRect().left - document.querySelector('.term-tabs .tab:last-child').getBoundingClientRect().right"
    assert 0 <= evaluate(gap) < 14, evaluate(gap)
    click('[data-more]')
    wait("view?.name === 'estoque-2' && document.querySelectorAll('.term-tabs a').length === 3")
    wait("document.querySelector('.xterm-rows')?.textContent.includes('agente pronto')")
    assert terminal.settings('estoque-2') == terminal.settings('estoque')
    assert evaluate("[...document.querySelectorAll('.term-tabs .label')].every(e => e.scrollWidth <= e.clientWidth)"), 'nome cortado com espaço sobrando'
    screenshot('terminal-mais.png', beyond=False)
    evaluate('setWall({glass:true})')
    screenshot('terminal-mais-vidro.png', beyond=False)
    evaluate('setWall({glass:false})')
    # x da aba: um clique encerra. Outra aba não tira da atual; a atual leva à vizinha
    assert not evaluate("Boolean(document.querySelector('#terminal-bar [data-end]'))")
    click('[data-end-now=estoque]')
    wait("document.querySelectorAll('.term-tabs a').length === 2 && view?.name === 'estoque-2'")
    assert evaluate("document.activeElement.closest('#terminal-screen') !== null"), 'encerrar outra aba tirou o teclado do terminal'
    click('[data-end-now=estoque-2]')
    wait("view?.name === 'loja'")
    click('[data-end-now=loja]')
    wait("location.hash === '#terminal'")
    assert terminal.sessions() == []
    evaluate("location.hash='#terminal/loja'")
    wait("document.getElementById('terminal-bar').textContent.includes('não está mais aberto')")
    evaluate("location.hash='#visao-geral'")


def check_windows(root, evaluate, wait, click, command, width, screenshot):
    """A janela do Chrome do Windows: a conexão chega como root, e só a entrada do atalho libera os terminais."""
    site = 'http://127.0.0.1:8799'
    shown = lambda: terminal.tmux('capture-pane', '-p', '-J', '-t', '=loja:').stdout

    def on_screen(text):
        for _ in range(80):
            if text in shown():
                return
            time.sleep(.1)
        raise AssertionError((text, shown()))

    def go(path):
        command('Page.navigate', {'url': 'about:blank'})  # sem isto, mudar só o # não recarrega a página
        command('Page.navigate', {'url': site + path})
        wait("typeof latest === 'object' && latest?.updated")

    terminal.open_session('claude', str(root / 'loja'))
    on_screen('agente pronto')
    painel.refresh_terminals()
    width(1366)
    with patch.object(wsl, 'ON', True), patch.object(wsl, 'KEY', root / 'chave'), patch.object(terminal, 'peer_uid', lambda *ports: 0):
        # aberta sem o atalho: explica, em vez de tentar para sempre
        go('/#terminal/loja')
        wait("document.getElementById('locked').checkVisibility()")
        wait("document.getElementById('terminal-bar').textContent.includes('sem acesso a este terminal')")
        screenshot('windows-sem-acesso.png', beyond=False)
        evaluate("location.hash='#navegador'")
        wait("document.getElementById('web-empty').textContent.includes('não abriu')")
        # pelo atalho: a entrada vira cookie, some do endereço e leva ao terminal pedido
        for permission, setting in (('notifications', 'prompt'), ('clipboard-read', 'granted'), ('clipboard-write', 'granted')):
            command('Browser.setPermission', {'origin': site, 'permission': {'name': permission}, 'setting': setting})
        go('/entrar?chave=' + wsl.new_entry() + '#terminal/loja')
        assert evaluate('location.href') == site + '/#terminal/loja', evaluate('location.href')
        assert evaluate('document.cookie') == '', 'o cookie não pode ficar ao alcance da página'
        wait("document.querySelector('.xterm-rows')?.textContent.includes('agente pronto')")
        assert not evaluate("document.getElementById('locked').checkVisibility()")
        # print: o caminho do arquivo é escrito no terminal
        evaluate("""(() => { const c = document.createElement('canvas'); c.width = 40; c.height = 20; const b = atob(c.toDataURL('image/png').split(',')[1]);
            const d = new DataTransfer(); d.items.add(new File([Uint8Array.from(b, x => x.charCodeAt(0))], 'p.png', {type:'image/png'}));
            document.querySelector('#terminal-screen textarea').dispatchEvent(new ClipboardEvent('paste', {clipboardData:d, bubbles:true, cancelable:true})); })()""")
        on_screen('/1.png')
        saved = Path(next(part for part in shown().split() if part.endswith('/1.png')))
        assert saved.parent.parent == painel.PRINTS and saved.read_bytes().startswith(b'\x89PNG'), saved
        wait("view.status === ''")
        # copiar dentro do tmux chega à área de transferência
        command('Page.bringToFront')
        terminal.tmux('set-buffer', '-w', 'copiado: ação ✓')
        wait("(navigator.clipboard.readText().then(t => { window.copied = t; }), window.copied === 'copiado: ação ✓')")
        # Abrir janela: só o terminal, sem abas, e sem mexer no arranjo da principal
        evaluate("(real => { window.open = (...args) => window.other = real.apply(window, args); })(window.open)")
        assert not evaluate("Boolean(document.querySelector('#terminal-bar :is([data-window], [data-rename])'))"), 'renomear e abrir janela ficam só na lista'
        evaluate("location.hash='#terminal'")
        wait("document.querySelector('#terminal-list [data-window]')?.checkVisibility()")
        evaluate("document.querySelector('#terminal-list [data-window]').scrollIntoView({block:'center'})")
        spot = json.loads(evaluate("(r => JSON.stringify([r.x + r.width / 2, r.y + r.height / 2]))(document.querySelector('#terminal-list [data-window]').getBoundingClientRect())"))
        for kind in ('mousePressed', 'mouseReleased'):  # clique de verdade: sem ele o Chrome bloqueia a janela
            command('Input.dispatchMouseEvent', {'type': kind, 'x': spot[0], 'y': spot[1], 'button': 'left', 'clickCount': 1})
        wait("window.other?.document.querySelector('.xterm-rows')?.textContent.includes('agente pronto')")
        inside = "Array.from(other.document.querySelectorAll('.topbar, .terminal-bar > a, .tab-row')).some(e => e.checkVisibility())"
        assert not evaluate(inside), 'a janela do terminal mostrou as abas'
        wait("other.document.title === 'loja · Wallcode' && other.document.querySelector('.xterm-screen').getBoundingClientRect().height > other.innerHeight - 90")
        before = evaluate("localStorage.getItem('painel:layout')")
        evaluate("other.document.querySelector('[data-beside]').click()")
        wait("other.document.querySelectorAll('.pane').length === 2")
        assert evaluate("localStorage.getItem('painel:layout')") == before, 'a janela do terminal mudou o arranjo da principal'
        evaluate('other.close()')
        # avisos: pede a permissão na Visão geral e some depois de ligado
        evaluate("location.hash='#visao-geral'")
        wait("document.querySelector('#notices-banner [data-notices]')?.checkVisibility()")
        for value in (390, 1366):
            width(value)
            assert evaluate("document.documentElement.scrollWidth <= window.innerWidth"), value
        screenshot('windows-avisos.png', beyond=False)
        command('Browser.setPermission', {'origin': site, 'permission': {'name': 'notifications'}, 'setting': 'granted'})
        evaluate("(Real => { window.toasts = []; window.Notification = class { static permission = Real.permission; constructor(title, options) { toasts.push({title, ...options}); } }; })(Notification)")
        painel.announce('Codex aguardando você', 'Trocar o botão', '#terminal/loja')
        wait("toasts.length === 1 && toasts[0].title === 'Codex aguardando você' && !document.querySelector('[data-notices]')")
        go('/#personalizacao')  # aberta direto, antes de o painel dizer que está no Windows
        wait("document.getElementById('voice').checkVisibility()")
    terminal.close_session('loja')
    painel.refresh_terminals()
    go('/')


def check_panes(evaluate, wait, click, command, width, screenshot, events, update):
    """Divisões: arrastar aba, dividir, redimensionar, ampliar, fechar, e nada do que se escrevia se perde."""
    pane = lambda n: f"paneWindow(leaves(layout)[{n}].id)"
    hashes = lambda: json.loads(evaluate("JSON.stringify(leaves(layout).map(l => l.hash))"))
    rect = lambda selector: json.loads(evaluate(f"JSON.stringify(document.querySelector({json.dumps(selector)}).getBoundingClientRect())"))
    box = lambda n: json.loads(evaluate(f"JSON.stringify(paneOf(leaves(layout)[{n}].id).getBoundingClientRect())"))

    def mouse(kind, x, y, **extra):
        command('Input.dispatchMouseEvent', {'type': kind, 'x': x, 'y': y, 'button': 'left', 'buttons': 1, 'clickCount': 1, **extra})

    def drag(selector, x, y, picture=None):
        """Arrasto de verdade: o Chrome entrega os dados e nós dizemos onde soltar."""
        start = rect(selector)
        sx, sy = start['x'] + 20, start['y'] + start['height'] / 2
        events[:] = [e for e in events if e.get('method') != 'Input.dragIntercepted']
        mouse('mousePressed', sx, sy)
        mouse('mouseMoved', sx + 5, sy + 5)
        mouse('mouseMoved', sx + 30, sy + 30)
        for _ in range(50):
            evaluate('1')
            found = [e for e in events if e.get('method') == 'Input.dragIntercepted']
            if found:
                break
            time.sleep(.05)
        data = found[0]['params']['data']
        wait("!document.getElementById('drop').hidden")
        for kind in ('dragEnter', 'dragOver'):
            command('Input.dispatchDragEvent', {'type': kind, 'x': x, 'y': y, 'data': data})
        if picture:
            wait("!document.querySelector('#drop > div').hidden")
            screenshot(picture, beyond=False)
        command('Input.dispatchDragEvent', {'type': 'drop', 'x': x, 'y': y, 'data': data})
        mouse('mouseReleased', x, y)
        wait("document.getElementById('drop').hidden")

    width(1366)
    command('Input.setInterceptDrags', {'enabled': True})
    with connect('ws://127.0.0.1:8799/passo', proxy=None) as hook:
        hook.send(json.dumps({'agent': 'Codex', 'session_id': 'd', 'cwd': '/projetos/portal', 'step': 1, 'total': 2,
                              'text': 'Passo 1 de 2 · Lista\nOnde: http://localhost:4200/usuarios\nFaça: abra\nEsperado: a lista'}))
        evaluate("location.hash='#testes'")
        wait("document.querySelector('[data-step-card]')?.checkVisibility()")
        click('[data-action="fail-open"]')
        command('Input.insertText', {'text': 'rascunho'})
        drag('.tabs a[href="#planos"]', 1300, 500, 'divisao-arrastando.png')
        wait(f"layout && {pane(0)}?.document.querySelector('.step-fail textarea')?.value === 'rascunho'")  # veio junto
        assert hashes() == ['#testes', '#planos'], hashes()
        assert evaluate("location.hash") == '' and not evaluate("document.querySelector('main').checkVisibility()")
        assert evaluate(f"!{pane(0)}.document.querySelector('.topbar').checkVisibility()"), 'a divisão repetiu o topo'
        # o rascunho de um passo não vai para outra divisão, mesmo que ela carregue antes
        assert evaluate(f"(() => {{ carry.drafts['step:z'] = 'fica'; handDrafts({pane(1)}); const kept = carry.drafts['step:z']; delete carry.drafts['step:z']; return kept; }})()") == 'fica'
        evaluate(f"{pane(0)}.marca = 1")
        # outra divisão não recarrega nem apaga a primeira
        drag('.tabs a[href="#sessoes"]', 1000, 990)
        wait(f"leaves(layout).length === 3 && {pane(2)}?.document.querySelector('#list > article')?.checkVisibility()")
        assert hashes() == ['#testes', '#planos', '#sessoes'], hashes()
        assert evaluate(f"{pane(0)}.marca === 1 && {pane(0)}.document.querySelector('.step-fail textarea').value === 'rascunho'")
        a, b, c = box(0), box(1), box(2)
        assert abs(a['width'] - b['width']) < 8 and b['bottom'] < c['top'] and b['left'] == c['left'], (a, b, c)
        assert evaluate("document.querySelector('.tabs a[aria-current=page]').getAttribute('href')") == '#sessoes'
        # o painel mudou de versão: com rascunho em alguma divisão, espera
        evaluate("window.semRecarregar = true; pageVersion = 1")
        update('espera')
        time.sleep(.3)
        assert evaluate("window.semRecarregar === true"), 'recarregou por cima do rascunho'
        # aba do topo troca a divisão ativa; clicar dentro de uma divisão a torna ativa
        click('.tabs a[href="#memoria"]')
        wait(f"{pane(2)}.document.getElementById('memory').checkVisibility()")
        mouse('mousePressed', b['x'] + 60, b['y'] + 120)
        mouse('mouseReleased', b['x'] + 60, b['y'] + 120)
        wait("document.querySelector('.tabs a[aria-current=page]').getAttribute('href') === '#planos'")
        # divisória: arrastar e setas
        bar = rect('.pane-bar.row')
        mouse('mousePressed', bar['x'] + 3, 500)
        mouse('mouseMoved', 400, 500)
        mouse('mouseReleased', 400, 500)
        assert abs(box(0)['width'] - 400) < 8, box(0)
        evaluate("document.querySelector('.pane-bar.row').focus()")
        command('Input.dispatchKeyEvent', {'type': 'keyDown', 'key': 'ArrowRight', 'code': 'ArrowRight', 'windowsVirtualKeyCode': 39})
        assert box(0)['width'] > 405, box(0)
        screenshot('divisoes.png', beyond=False)
        # mover pelo título: troca de lugar sem recarregar
        order = evaluate("leaves(layout)[0].id")
        target = box(1)
        drag('.pane-head', target['x'] + target['width'] / 2, target['y'] + target['height'] / 2)
        assert evaluate("leaves(layout)[1].id") == order and evaluate(f"{pane(1)}.marca === 1"), hashes()
        # ampliar, 4 no máximo, fechar
        evaluate("paneOf(leaves(layout)[1].id).querySelector('[data-pane-do=zoom]').click()")
        assert box(1)['width'] == 1366
        evaluate("paneOf(leaves(layout)[1].id).querySelector('[data-pane-do=zoom]').click()")
        evaluate("paneOf(leaves(layout)[0].id).querySelector('[data-pane-do=row]').click()")
        wait("leaves(layout).length === 4")
        assert evaluate("[...document.querySelectorAll('[data-pane-do=row]')].every(b => b.disabled)")
        evaluate("paneOf(leaves(layout)[1].id).querySelector('[data-pane-do=close]').click()")
        wait("leaves(layout).length === 3")
        for value in (880, 390):
            width(value)
            wait("document.querySelectorAll('.pane:not(.off)').length === 1")
            assert evaluate("document.documentElement.scrollWidth <= window.innerWidth"), value
            screenshot(f'divisoes-{value}.png', beyond=False)
        width(1366)
        # recarregar volta com o mesmo arranjo; o endereço de um aviso cai na divisão certa
        before = hashes()
        command('Page.reload')
        wait(f"typeof layout === 'object' && layout && {pane(0)}")
        assert hashes() == before, (before, hashes())
        wait(f"leaves(layout).every(l => paneWindow(l.id)?.document.readyState === 'complete')")
        evaluate("location.hash = '#testes'")
        wait("document.querySelector('.tabs a[aria-current=page]').getAttribute('href') === '#testes'")
        assert hashes() == before, hashes()
        # voltar a uma página só leva o rascunho de volta
        at = before.index('#testes')
        wait(f"{pane(at)}.document.querySelector('[data-action=\"fail-open\"]')")
        evaluate(f"{pane(at)}.document.querySelector('[data-action=\"fail-open\"]').click()")
        evaluate(f"(() => {{ const t = {pane(at)}.document.querySelector('.step-fail textarea'); t.value = 'volta'; t.dispatchEvent(new Event('input', {{bubbles:true}})); }})()")
        click('[data-layout=""]')
        wait("!layout && location.hash === '#testes' && document.querySelector('.step-fail textarea')?.value === 'volta'")
        assert not evaluate("document.querySelector('.pane')")
        click('[data-action="fail"]')
        assert json.loads(hook.recv(timeout=5))['decision']['comment'] == 'volta'
    # arranjo pronto
    click('[data-layout="terminal planos"]')
    wait("layout && leaves(layout).length === 2")
    assert hashes() == ['#terminal', '#planos'], hashes()
    click('[data-layout=""]')
    wait("!layout")
    command('Input.setInterceptDrags', {'enabled': False})
    evaluate("location.hash='#visao-geral'")


def check_web(evaluate, wait, click, command, width, screenshot):
    """Passo de teste com o navegador ao lado: abre, clica e digita na imagem, e o print entra no passo."""
    site = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Site)
    threading.Thread(target=site.serve_forever, daemon=True).start()
    url = f'http://localhost:{site.server_port}/'
    web = "paneWindow(leaves(layout)[1].id)"
    title = lambda: painel._browser.tabs['geral'].page.title

    def on_page(text):
        for _ in range(60):
            if title() == text:
                return
            time.sleep(.1)
        raise AssertionError((text, title(), evaluate(f"{web}.document.body.innerText")))

    def mouse(x, y):
        """Posição dentro da página aberta, em cima da imagem."""
        at = json.loads(evaluate(f"(() => {{ const f = paneOf(leaves(layout)[1].id).querySelector('iframe').getBoundingClientRect(), c = {web}.document.querySelector('#web-screen canvas').getBoundingClientRect(); return JSON.stringify([f.x + c.x, f.y + c.y]); }})()"))
        for kind, buttons in (('mouseMoved', 0), ('mousePressed', 1), ('mouseReleased', 0)):
            command('Input.dispatchMouseEvent', {'type': kind, 'x': at[0] + x, 'y': at[1] + y, 'button': 'none' if kind == 'mouseMoved' else 'left', 'buttons': buttons, 'clickCount': 1})
        time.sleep(.2)

    width(1366)
    try:
        with connect('ws://127.0.0.1:8799/passo', proxy=None) as hook:
            hook.send(json.dumps({'agent': 'Codex', 'session_id': 'w', 'cwd': '/projetos/portal', 'step': 2, 'total': 6,
                                  'text': f'Passo 2 de 6 · Cadastro de usuário\nOnde: {url}\nFaça: preencha o nome e salve\nEsperado: aparece o nome salvo'}))
            evaluate("location.hash='#testes'")
            wait("document.querySelector('[data-beside]')?.checkVisibility()")
            click('[data-beside]')
            wait(f"layout && {web}?.document.querySelector('#web-screen canvas').width > 300")
            on_page('Loja')
            wait(f"{web}.document.getElementById('web-url').value === {json.dumps(url)}")
            assert json.loads(evaluate("JSON.stringify(leaves(layout).map(l => l.hash))")) == ['#testes', '#navegador/geral']
            wait(f"{web}.document.querySelector('#web-screen canvas').width === {web}.document.getElementById('web-screen').clientWidth")
            mouse(40, 65)
            for char in 'Jo':
                command('Input.dispatchKeyEvent', {'type': 'keyDown', 'key': char, 'code': 'Key' + char.upper(), 'text': char, 'windowsVirtualKeyCode': ord(char.upper())})
                command('Input.dispatchKeyEvent', {'type': 'keyUp', 'key': char, 'code': 'Key' + char.upper(), 'windowsVirtualKeyCode': ord(char.upper())})
            command('Input.imeSetComposition', {'text': '~', 'selectionStart': 1, 'selectionEnd': 1})  # acento do teclado, em duas teclas
            command('Input.insertText', {'text': 'ã'})
            mouse(40, 115)
            on_page('Clicou Joã')
            evaluate("window.semRecarregar = true")
            command('Input.dispatchKeyEvent', {'type': 'keyDown', 'key': 'F5', 'code': 'F5', 'windowsVirtualKeyCode': 116})
            on_page('Loja')
            assert evaluate("window.semRecarregar === true"), 'o F5 recarregou o painel'
            mouse(40, 165)  # lista desenhada pelo painel
            wait(f"!{web}.document.getElementById('web-options').hidden && {web}.document.querySelectorAll('[data-option]').length === 3")
            screenshot('testes-navegador.png', beyond=False)
            evaluate(f"{web}.document.querySelectorAll('[data-option]')[1].click()")
            on_page('Perfil Admin')
            mouse(40, 215)  # confirm()
            wait(f"{web}.document.getElementById('web-dialog')")
            evaluate(f"{web}.document.querySelector('#web-dialog button').click()")
            on_page('Apagou')
            # copiar e colar pela sua área de transferência
            command('Browser.grantPermissions', {'origin': 'http://127.0.0.1:8799', 'permissions': ['clipboardReadWrite', 'clipboardSanitizedWrite']})
            wait(f"{web}.document.getElementById('web-print').textContent === 'Print no passo 2'")
            evaluate(f"{web}.document.getElementById('web-print').click()")
            wait("paneWindow(leaves(layout)[0].id).document.querySelector('.step-shot img')?.naturalWidth > 300")
            wait(f"{web}.document.getElementById('web-notes').textContent.includes('anexado ao passo 2')")
            screenshot('testes-print-navegador.png', beyond=False)
            evaluate("paneWindow(leaves(layout)[0].id).document.querySelector('[data-action=fail]').click()")
            saved = Path(json.loads(hook.recv(timeout=5))['decision']['comment'].splitlines()[-1])
            assert saved.read_bytes().startswith(b'\xff\xd8'), saved
        # recarregar o painel volta com o arranjo e a mesma página, sem repetir o pedido
        command('Page.reload')
        wait(f"typeof layout === 'object' && layout && {web}?.document.querySelector('#web-screen canvas').width > 300")
        assert title() == 'Apagou'
        for value in (880, 390):
            width(value)
            evaluate("activate(leaves(layout)[1].id)")
            wait(f"{web}.innerWidth <= {value} && {web}.document.documentElement.scrollWidth <= {web}.innerWidth")
            wait(f"{web}.document.querySelector('#web-screen canvas').width === {web}.document.getElementById('web-screen').clientWidth")
            screenshot(f'navegador-{value}.png', beyond=False)
        width(1366)
        evaluate(f"{web}.document.querySelector('[data-web=close]').click()")
        wait(f"{web}.document.getElementById('web-empty').textContent.includes('Navegador fechado')")
        evaluate(f"{web}.document.querySelector('[data-web=reopen]').click()")
        on_page_after = f"{web}.document.getElementById('web-url').value === {json.dumps(url)}"
        wait(on_page_after)  # volta ao último endereço
        click('[data-layout=""]')
        wait("!layout")
        evaluate("location.hash='#navegador'")  # sozinho, sem divisão
        wait("document.querySelector('#web-screen canvas').width > 1000 && document.documentElement.scrollHeight <= innerHeight")
        screenshot('navegador.png', beyond=False)
        evaluate("location.hash='#visao-geral'")
        wait("!web && document.getElementById('overview').checkVisibility()")
    finally:
        site.shutdown()


# Menor contraste de texto na tela, somando as camadas translúcidas por cima da cor do papel de parede.
CONTRAST = """(base => {
    const probe = Object.assign(document.createElement('canvas'), {width:1, height:1}).getContext('2d', {willReadFrequently:true});
    const rgba = css => { probe.clearRect(0, 0, 1, 1); probe.fillStyle = css; probe.fillRect(0, 0, 1, 1); const d = probe.getImageData(0, 0, 1, 1).data; return [d[0], d[1], d[2], d[3] / 255]; };
    const over = (top, under) => top.slice(0, 3).map((c, i) => c * top[3] + under[i] * (1 - top[3]));
    const light = c => c.map(v => (v /= 255) <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4).reduce((s, v, i) => s + v * [.2126, .7152, .0722][i], 0);
    const css = getComputedStyle(document.body), veil = rgba(css.getPropertyValue('--bg')); veil[3] = Number(css.getPropertyValue('--soft'));
    const ground = over(veil, base);
    let worst = [99];
    for (const el of document.querySelectorAll('.shell *')) {
        if (!el.checkVisibility() || ![...el.childNodes].some(n => n.nodeType === 3 && n.data.trim()) || el.closest('button:disabled')) continue;
        const layers = [];
        for (let up = el; up && up !== document.body; up = up.parentElement) layers.unshift(rgba(getComputedStyle(up).backgroundColor));
        const back = layers.reduce((under, top) => over(top, under), ground), ink = over(rgba(getComputedStyle(el).color), back);
        const [a, b] = [light(back), light(ink)].sort((x, y) => y - x), ratio = (a + .05) / (b + .05);
        if (ratio < worst[0]) worst = [ratio, el.className || el.tagName, el.textContent.trim().slice(0, 40)];
    }
    return JSON.stringify(worst);
})"""


def check_frost(evaluate, wait, click, command, themes):
    """Vidro fosco: só no Windows, legível em qualquer aba e tema, e alinhado com a janela dentro das divisões."""
    has = "document.body.classList.contains('frost')"
    assert not evaluate(has), 'no Linux, o Vidro é o de sempre'
    wsl.ON = True
    command('Page.reload')
    wait(f"typeof latest === 'object' && latest?.wsl && {has}")
    for theme in themes:
        evaluate('window.frostBefore = {...frost}')  # a chave troca na hora; a imagem, só depois do desfoque
        command('Emulation.setEmulatedMedia', {'features': [{'name': 'prefers-color-scheme', 'value': theme}]})
        wait(f"{has} && frost.url && frost.key.endsWith('{theme}') && (frost.key === frostBefore.key || frost.url !== frostBefore.url)")
        # a imagem respeita o limite que o --worst promete, ou a conta de contraste abaixo não valeria
        evaluate("""(() => { window.tones = null; const i = new Image(); i.onload = () => { const c = document.createElement('canvas'); c.width = 160; c.height = 90;
            const p = c.getContext('2d'); p.drawImage(i, 0, 0); const d = p.getImageData(0, 0, 160, 90).data, all = [];
            for (let n = 0; n < d.length; n += 4) all.push([.2126, .7152, .0722].reduce((s, w, k) => s + w * (d[n + k] / 255) ** 2.2, 0));
            window.tones = [Math.min(...all), Math.max(...all)]; }; i.src = frost.url; })()""")
        wait('window.tones')
        low, high = evaluate('window.tones')
        assert high <= .09 if theme == 'dark' else low >= .49, (theme, low, high)
        for tab in ('visao-geral', 'planos', 'revisao', 'terminal', 'navegador', 'sessoes', 'historico', 'memoria', 'testes', 'personalizacao'):
            evaluate(f"location.hash='#{tab}'")
            wait(f"document.querySelector('nav a[aria-current]').getAttribute('href') === '#{tab}'")
            for base in ([255, 255, 255], [0, 0, 0]):
                worst = json.loads(evaluate(CONTRAST + f'({base})'))
                assert worst[0] >= 4.5, ('fosco', theme, tab, base, worst)
    click('[data-layout="terminal planos"]')
    page = 'paneWindow(leaves(layout)[1].id)'
    wait(f"layout && {page}?.document.body.style.getPropertyValue('--frost-at')")
    wait(f"(() => {{ const w = {page}, left = w.frameElement.getBoundingClientRect().x, wide = Math.max(innerWidth, innerHeight * 16 / 9);"
         " return Math.abs(parseFloat(w.document.body.style.getPropertyValue('--frost-at')) - ((innerWidth - wide) / 2 - left)) < 1; })()")
    click('[data-layout=""]')
    wait('!layout')
    wsl.ON = False
    command('Page.reload')
    wait(f"typeof latest === 'object' && latest && !latest.wsl && !{has} && document.body.classList.contains('glass')")


def check_wallpaper(root, evaluate, wait, click, command, width, screenshot):
    """Papel de parede: envia GIF e vídeo, anima, ajusta, divide a tela, recarrega e apaga."""
    files = {'fundo.gif': GIF, 'fundo.webm': WEBM, 'fundo.mp4': MP4, 'falso.gif': b'nada'}
    for name, blob in files.items():
        (root / name).write_bytes(blob)
    corner = lambda: command('Page.captureScreenshot', {'format': 'png', 'clip': {'x': 2, 'y': 600, 'width': 4, 'height': 4, 'scale': 1}})['data']

    def moves(what):
        first = corner()
        for _ in range(60):
            if corner() != first:
                return
            time.sleep(.05)
        raise AssertionError(what + ' não anima')

    def send(name):
        node = command('Runtime.evaluate', {'expression': "document.getElementById('wall-file')"})['result']['objectId']
        command('DOM.setFileInputFiles', {'files': [str(root / name)], 'objectId': node})

    width(1366)
    evaluate("location.hash='#visao-geral'")
    assert not evaluate("document.body.classList.contains('has-wallpaper')")
    themes = ('dark', 'light')
    evaluate("location.hash='#personalizacao'")
    wait("document.getElementById('wall').checkVisibility()")
    send('fundo.gif')
    wait("document.querySelector('#wallpaper img')?.complete && document.querySelectorAll('.wall').length === 1")
    wait("document.querySelector('.wall img').naturalWidth === 320")
    width(1900)  # sobra fundo dos lados do painel
    moves('GIF')
    # texto legível nos valores iniciais, com qualquer imagem, liso e com vidro
    for theme, glass in [(t, g) for g in (False, True) for t in themes]:
        command('Emulation.setEmulatedMedia', {'features': [{'name': 'prefers-color-scheme', 'value': theme}]})
        if evaluate("document.body.classList.contains('glass')") != glass:
            click('#wall-glass')
        assert evaluate("document.body.classList.contains('glass')") == glass
        for tab in ('visao-geral', 'planos', 'revisao', 'terminal', 'navegador', 'sessoes', 'historico', 'memoria', 'testes', 'personalizacao') if glass else \
                ('visao-geral', 'revisao', 'memoria', 'sessoes', 'historico', 'testes', 'personalizacao'):
            evaluate(f"location.hash='#{tab}'")
            wait(f"document.querySelector('nav a[aria-current]').getAttribute('href') === '#{tab}'")
            for base in ([255, 255, 255], [0, 0, 0], [255, 0, 0], [0, 255, 0], [0, 0, 255]):
                worst = json.loads(evaluate(CONTRAST + f'({base})'))
                assert worst[0] >= 4.5, (theme, glass, tab, base, worst)
        evaluate("location.hash='#visao-geral'")
        screenshot(f"{'vidro' if glass else 'fundo'}-{theme}.png", beyond=False)
    check_frost(evaluate, wait, click, command, themes)
    for value in (1366, 880, 390):
        width(value)
        for tab in ('visao-geral', 'terminal', 'testes', 'personalizacao'):
            evaluate(f"location.hash='#{tab}'")
            wait(f"document.querySelector('nav a[aria-current]').getAttribute('href') === '#{tab}'")
            assert evaluate("document.documentElement.scrollWidth <= innerWidth"), ('vidro', value, tab)
    width(1900)
    click('[data-layout="terminal planos"]')  # vale nas divisões, inclusive ao desligar numa delas
    every = lambda on: f"layout && leaves(layout).every(l => paneWindow(l.id)?.document.body.classList.contains('glass') === {on})"
    wait(every('true'))
    evaluate("paneWindow(leaves(layout)[0].id).document.getElementById('wall-glass').click()")
    wait(every('false') + " && !document.body.classList.contains('glass')")
    click('[data-layout=""]')
    wait('!layout')
    command('Emulation.setEmulatedMedia', {'features': [{'name': 'prefers-color-scheme', 'value': 'dark'}]})
    evaluate("location.hash='#personalizacao'")
    send('falso.gif')
    wait("document.getElementById('wall-note').textContent.includes('Não deu para abrir')")
    for count, name in ((2, 'fundo.webm'), (3, 'fundo.mp4')):
        send(name)
        wait(f"document.querySelectorAll('.wall').length === {count} && document.querySelector('#wallpaper video')?.readyState >= 2")
        moves(name)
        wait("(window.antes ??= 0, window.voltou ||= video.currentTime < antes, antes = video.currentTime, voltou)".replace('video', "document.querySelector('#wallpaper video')"))  # repete
        evaluate('delete window.antes; delete window.voltou')
    # controles valem na hora e ficam salvos
    evaluate("(() => { const r = document.getElementById('wall-clear'); r.value = 50; r.dispatchEvent(new Event('input', {bubbles:true})); })()")
    assert evaluate("document.body.style.getPropertyValue('--panel')") == '50%'
    screenshot('personalizacao.png', beyond=False)
    for value in (1366, 880, 390):
        width(value)
        assert evaluate("document.documentElement.scrollWidth <= innerWidth"), value
    screenshot('fundo-390.png', beyond=False)
    width(1366)
    # galeria cheia: uma fileira (duas na tela estreita), com o fundo em uso sempre à vista, e o resto em "Ver todos"
    assert not evaluate("document.getElementById('wall-more').checkVisibility()"), 'botão sem nada escondido'
    # uma atualização do painel no meio devolveria a lista verdadeira: elas esperam até o fim deste trecho
    evaluate("window.wallBefore = [wallpapers, wall]; window.realReceive = receive; receive = () => {}; wallpapers = [...wallpapers, ...Array.from({length:19}, (_, i) => ({id:i.toString(16).padStart(16, '0'), video:false}))]; wall = {...wall, id:wallpapers[2].id}; showWallpaper()")
    seen = lambda: json.loads(evaluate("JSON.stringify([...document.querySelectorAll('.wall')].map((e, i) => e.checkVisibility() ? i : -1).filter(i => i >= 0))"))
    rows = lambda: evaluate("new Set([...document.querySelectorAll('.wall')].filter(e => e.checkVisibility()).map(e => e.offsetTop)).size")
    for value, lines in ((1366, 1), (390, 2), (1366, 1)):
        width(value)
        wait(f"new Set([...document.querySelectorAll('.wall')].filter(e => e.checkVisibility()).map(e => e.offsetTop)).size === {lines}")
        assert len(seen()) < 22 and seen() == list(range(len(seen()))), seen()
    screenshot('galeria-fechada.png', beyond=False)
    shown_first = len(seen())
    assert evaluate("document.getElementById('wall-more').textContent") == 'Ver todos (22)'
    click('#wall-more')
    assert len(seen()) == 22 and rows() > 1 and evaluate("document.getElementById('wall-more').textContent") == 'Ver menos'
    click('#wall-more')
    evaluate("wall = {...wall, id:wallpapers[20].id}; showWallpaper()")
    assert seen() == [*range(shown_first - 1), 20], seen()
    evaluate("[wallpapers, wall] = wallBefore; receive = realReceive; showWallpaper()")
    click('.wall:last-child .pick')  # o GIF, o mais antigo
    wait("document.querySelector('#wallpaper img')")
    # dividido: um fundo só, visto através das divisões
    click('[data-layout="terminal planos"]')
    wait("layout && leaves(layout).every(l => paneWindow(l.id)?.document.body.classList.contains('has-wallpaper'))")
    assert evaluate("leaves(layout).every(l => !paneWindow(l.id).document.querySelector('#wallpaper > *') && paneWindow(l.id).getComputedStyle(paneWindow(l.id).document.body).backgroundColor === 'rgba(0, 0, 0, 0)')")
    moves('fundo atrás da divisão')
    evaluate("showIn(leaves(layout)[1].id, '#personalizacao')")
    setting = "paneWindow(leaves(layout)[1].id)"
    wait(f"{setting}.document.querySelectorAll('.wall').length === 3")
    evaluate("(() => { const r = paneWindow(leaves(layout)[1].id).document.getElementById('wall-clear'); r.value = 30; r.dispatchEvent(new Event('input', {bubbles:true})); })()")
    wait("document.body.style.getPropertyValue('--panel') === '70%' && leaves(layout).every(l => paneWindow(l.id).document.body.style.getPropertyValue('--panel') === '70%')")
    evaluate(f"{setting}.document.querySelector('.wall .pick').click()")  # escolher dentro de uma divisão troca o fundo de tudo
    wait("document.querySelector('#wallpaper video')")
    evaluate(f"{setting}.document.querySelector('.wall:last-child .pick').click()")
    wait("document.querySelector('#wallpaper img')")
    screenshot('fundo-dividido.png', beyond=False)
    command('Page.reload')
    wait("typeof layout === 'object' && layout && document.querySelector('#wallpaper img')?.complete")
    wait("wallpapers?.length === 3")
    click('[data-layout=""]')
    wait("!layout")
    for tab, solid in (('#terminal-screen', 'rgb(18, 18, 18)'), ('#web-screen', 'rgb(255, 255, 255)')):
        assert evaluate(f"getComputedStyle(document.querySelector('{tab}')).backgroundColor") == solid
    # apagar o que está em uso pede confirmação e volta ao painel liso
    click('.wall:last-child .end')
    assert evaluate("document.querySelector('.wall:last-child .end').textContent") == 'Apagar?'
    click('#wall h2')
    assert evaluate("document.querySelector('.wall:last-child .end').textContent") == '×'
    click('.wall:last-child .end')
    click('.wall:last-child .end')
    wait("document.querySelectorAll('.wall').length === 2 && !document.body.classList.contains('has-wallpaper') && document.getElementById('wallpaper').hidden")
    click('.wall .pick')
    wait("document.querySelector('#wallpaper video')")
    click('[data-wall=""]')
    wait("!document.querySelector('#wallpaper > *') && !document.body.classList.contains('has-wallpaper')")
    evaluate("location.hash='#visao-geral'")


def check_topbar(evaluate, wait, command, width):
    """A barra do topo vai de ponta a ponta, na mesma altura em toda aba, e fica presa ao rolar."""
    place = lambda: json.loads(evaluate("(r => JSON.stringify([r.left, r.top, r.width, r.height]))(document.querySelector('.topbar').getBoundingClientRect())"))
    first = lambda: evaluate("document.querySelector('.tabs a').getBoundingClientRect().left")
    for value in (2560, 1366, 390):
        width(value)
        evaluate("location.hash='#visao-geral'")
        wait("document.getElementById('overview').checkVisibility()")
        bar, tab = place(), first()
        assert bar[:3] == [0, 0, evaluate("document.documentElement.clientWidth")], (value, bar)
        for name in ('planos', 'revisao', 'testes', 'terminal', 'navegador', 'sessoes', 'historico', 'memoria', 'personalizacao'):
            evaluate(f"location.hash='#{name}'")
            wait(f"document.querySelector('nav a[aria-current]').getAttribute('href') === '#{name}'")
            assert (place()[:2], place()[3], first()) == (bar[:2], bar[3], tab), (value, name, place(), bar)
        evaluate("location.hash='#sessoes'")
        evaluate("(() => { const e = document.createElement('div'); e.id = 'alto'; e.style.height = '3000px'; document.querySelector('main').append(e); scrollTo(0, 900); })()")
        assert evaluate("scrollY") == 900 and place()[1] == 0, (value, 'a barra rolou junto')
        evaluate("document.getElementById('alto').remove()")
    width(2027)
    evaluate("location.hash='#visao-geral'")


def check_document(evaluate, wait, click, screenshot):
    """Documento .md: abre pela lista, pede ajuste com comentário, e a aprovação recusada mostra o motivo."""
    before = painel._state
    painel._state = {**before, 'agents': [{**before['agents'][0], 'key': 'doc', 'session_key': 'claude:doc', 'pid': 1, 'kind': 'Claude', 'terminal': 'padaria', 'parent': None}]}
    text = '## O que muda\n\n> Card 587\n\n- [x] Teste versionado\n- [ ] Validar em homologação\n\n---\n\n| Tela | Antes |\n| --- | --- |\n| Análises | sem câmera |\n\nVeja o [card](https://example.com/x).'
    entries = painel.add_docs(painel.doc_entries({'session_id': 'doc', 'cwd': '/x/padaria', 'docs': [{'path': f'/tmp/{n}.md', 'text': text} for n in ('pr-587', 'guia')]}))
    evaluate("location.hash='#planos'")
    wait("document.querySelectorAll('#plans .plan-list a').length === 2")
    screenshot('documentos-lista.png', beyond=False)
    click('#plans .plan-list a')
    wait("document.querySelector('.plan-text blockquote') && document.querySelector('.plan-text hr') && document.querySelector('.plan-text a[href^=https]')")
    screenshot('documento.png', beyond=False)
    click('[data-follow]')  # a sessão de mentira não está em terminal nenhum: volta com o motivo
    wait("document.querySelector('#plans .error')?.textContent.includes('não está num terminal')")
    evaluate(f"location.hash='#planos/{entries[1]['id']}'")
    wait("document.querySelector('.plan-card h2')?.textContent === 'guia.md'")
    evaluate("(() => { const f = document.querySelector('[data-comment]'); f.value = 'Encurte'; f.dispatchEvent(new Event('input', {bubbles:true})); })()")
    click('[data-action=reject]')
    wait("document.querySelectorAll('#plans .plan-list a').length === 1")
    assert entries[1]['decision'] == {'action': 'reject', 'comment': 'Encurte'}, entries[1]
    with painel._state_changed:
        painel._plans.clear()
        painel._state = before
        painel.plans_changed()


def check_command(evaluate, wait, click, command, themes, screenshot):
    """Comando no freio: aparece inteiro, bloqueia sem comentário e se lê em qualquer tema."""
    entry = painel.command_entry({'session_id': 'x', 'cwd': '/projetos/portal', 'command': 'cd /srv/portal && git reset --hard origin/main', 'why': 'Joga fora o que ainda não foi commitado (git reset --hard)'})
    with painel._state_changed:
        painel._plans[entry['id']] = entry
        painel.plans_changed()
    evaluate("location.hash='#planos'")
    wait("document.querySelector('#plans .plan-list a')?.textContent.includes('Joga fora')")
    click('#plans .plan-list a')
    wait("document.querySelector('.held')?.textContent.includes('origin/main')")
    for theme in themes:
        command('Emulation.setEmulatedMedia', {'features': [{'name': 'prefers-color-scheme', 'value': theme}]})
        page = evaluate("getComputedStyle(document.body).backgroundColor.match(/\\d+/g).map(Number)")  # sem papel de parede, o fundo é o da página
        worst = json.loads(evaluate(CONTRAST + f'({page})'))
        assert worst[0] >= 4.5, (theme, worst)
        screenshot(f'freio-{theme}.png', beyond=False)
    click('.plan-card [data-action=reject]')
    wait("document.querySelector('#plans .empty')")
    assert entry['decision'] == {'action': 'reject', 'mode': None, 'comment': ''}, entry
    with painel._state_changed:
        painel._plans.clear()
        painel.plans_changed()


def check_review(root, evaluate, wait, click, command, width, screenshot):
    """Revisão com um Hunk falso que aceita moldura: o diff aparece dentro do painel e o comentário volta para a tela."""
    folder, before = root / 'revisada', painel._state
    subprocess.run(['git', 'init', '-q', str(folder)], check=True)
    (folder / 'a.txt').write_text('novo')
    (folder / '.git' / 'moldura').write_text('frame-ancestors http://127.0.0.1:8799')
    (folder / '.git' / 'comentarios').write_text(json.dumps({'comments': [{'filePath': 'a.txt', 'newRange': [1, 1], 'body': 'Por que mudou?'}]}))
    fake = root / 'hunk'
    fake.write_text(FAKE_HUNK % sys.executable)
    fake.chmod(0o755)
    with socket.create_server(('127.0.0.1', 0)) as free:
        port = free.getsockname()[1]
    with patch.object(revisao, 'HUNK', fake), patch.object(revisao, 'PORT', port):
        with painel._state_changed:
            painel._state = {**before, 'projects': [str(folder)], 'agents': [{**before['agents'][0], 'dir': str(folder)}, *before['agents'][1:]], 'updated': 'revisao'}
            painel._state_changed.notify_all()
        width(1366)
        evaluate("location.hash='#revisao'")
        wait(f"document.querySelector('#review-dirs option[value={json.dumps(str(folder))}]')")
        evaluate(f"document.getElementById('review-dir').value={json.dumps(str(folder))}")
        click('#review-submit')
        wait("document.getElementById('review-page').checkVisibility() && document.getElementById('review-page').src.includes('#capability=')")
        click('[data-review=comments]')
        wait("document.getElementById('review-bar').textContent.includes('Por que mudou?')")
        assert evaluate("document.getElementById('review-bar').textContent.includes('copie e cole')")
        screenshot('revisao.png', beyond=False)
        assert evaluate("(b => b.scrollWidth <= b.clientWidth)(document.querySelector('.tabs'))"), 'as abas não couberam em 1366 px'
        for value in (880, 390):
            width(value)
            assert evaluate('document.documentElement.scrollWidth <= innerWidth'), value
        evaluate("window.confirm = () => true")
        click('[data-review=close]')
        wait("!document.getElementById('review').checkVisibility()")
        assert revisao.current() == []
    width(1366)
    with painel._state_changed:
        painel._state = before
        painel._state_changed.notify_all()


def check_go_terminal(evaluate, wait, click, width, screenshot):
    """Agente esperando no terminal: o botão leva até lá, sem abrir um segundo terminal quando a tela já mostra um."""
    width(1366)
    base = dict(painel._state)
    waiting = {**base['agents'][0], 'key': 'go', 'session_key': 'claude:go', 'kind': 'Claude', 'activity': 'waiting', 'terminal': 'padaria', 'said': 'Rode o comando e me diga o que apareceu.', 'parent': None}
    with painel._state_changed:
        painel._step_log['claude:go'] = {'agent': 'Claude', 'project': 'padaria', 'dir': '/projetos/padaria', 'at': time.time(),
                                         'steps': [{'step': 1, 'total': 3, 'at': time.time(), 'title': 'Passo 1 de 3 · Fila', 'result': 'ok', 'comment': '', 'prints': 0}]}
        painel._state = {**base, 'agents': [*base['agents'], waiting], 'updated': 'go'}
        painel._state_changed.notify_all()
    button, target = "[data-go-terminal=\"padaria\"]", '#terminal/padaria'
    evaluate("location.hash='#testes'")
    wait(f"document.querySelector('{button}')?.checkVisibility()")
    screenshot('teste-no-terminal.png', beyond=False)
    click(button)
    wait(f"location.hash === '{target}' && document.getElementById('terminal-view').checkVisibility()")
    hashes = lambda: json.loads(evaluate("JSON.stringify(leaves(layout).map(l => l.hash))"))
    tests = lambda: f"leaves(layout).map(l => paneWindow(l.id)).find(w => w?.location.hash === '#testes')?.document.querySelector('{button}')"
    # já existe uma divisão com terminal: ela mostra o que pediu, e os Testes continuam na tela
    evaluate("setLayout({dir:'row', at:.5, a:newLeaf('#testes'), b:newLeaf('#terminal')})")
    wait(tests())
    evaluate(tests() + '.click()')
    wait(f"leaves(layout)[1].hash === '{target}' && paneWindow(leaves(layout)[1].id).location.hash === '{target}'")
    assert hashes() == ['#testes', target], hashes()
    # sem terminal na tela: abre no lugar dos Testes
    evaluate("setLayout({dir:'row', at:.5, a:newLeaf('#testes'), b:newLeaf('#planos')})")
    wait(tests())
    evaluate(tests() + '.click()')
    wait(f"leaves(layout)[0].hash === '{target}'")
    assert hashes() == [target, '#planos'], hashes()
    click('[data-layout=""]')
    wait("!layout")
    with painel._state_changed:
        del painel._step_log['claude:go']
        painel._state = {**base, 'updated': 'volta'}
        painel._state_changed.notify_all()
    evaluate("location.hash='#visao-geral'")
    wait("document.getElementById('overview').checkVisibility() && !Object.keys(stepLog).includes('claude:go')")


def check_text(evaluate, wait, click, command, width, screenshot):
    """Fonte, cor e tamanho dos textos: na hora, em todas as divisões, por tema, e o padrão volta igual."""
    style = lambda what, selector='#wall h2', page='window': evaluate(f"{page}.getComputedStyle({page}.document.querySelector({json.dumps(selector)})).{what}")

    def change(field, value, page='document', event='input'):
        evaluate(f"(() => {{ const f = {page}.getElementById('text-{field}'); f.value = {json.dumps(value)}; f.dispatchEvent(new Event('{event}', {{bubbles:true}})); }})()")

    def scheme(name):
        command('Emulation.setEmulatedMedia', {'features': [{'name': 'prefers-color-scheme', 'value': name}]})
        wait(f"document.getElementById('text-theme').textContent === 'tema {'escuro' if name == 'dark' else 'claro'}'")

    width(1366)
    scheme('dark')
    evaluate("location.hash='#personalizacao'")
    wait("document.getElementById('text-font').options.length > 5")
    before = [style(k) for k in ('fontSize', 'color', 'fontFamily')]
    assert before[:2] == ['17px', 'rgb(230, 230, 230)'], before
    assert evaluate("document.getElementById('text-color').value") == '#e6e6e6'
    font = evaluate("[...document.getElementById('text-font').options].find(o => o.value.includes('Serif')).value")
    change('font', font, event='change')
    change('size', 150)
    change('color', '#ffcc88')
    assert [style(k) for k in ('fontSize', 'color')] == ['25.5px', 'rgb(255, 204, 136)'] and font in style('fontFamily')
    assert evaluate("document.getElementById('text-warning').textContent") == ''
    assert evaluate("(n => n.scrollWidth <= n.clientWidth || document.getElementById('updated').clientWidth < 5)(document.querySelector('.tabs'))"), 'a hora tomou o lugar das abas'
    screenshot('textos-150.png', beyond=False)
    change('size', 50)
    assert style('fontSize') == '8.5px', style('fontSize')
    screenshot('textos-50.png', beyond=False)
    evaluate("look = readLook(); showLook()")
    assert style('fontSize') == '8.5px', 'o tamanho mínimo não ficou salvo'
    change('size', 150)
    for value in (1366, 880, 390):
        width(value)
        for tab in ('visao-geral', 'terminal', 'testes', 'personalizacao'):
            evaluate(f"location.hash='#{tab}'")
            wait(f"document.querySelector('nav a[aria-current]').getAttribute('href') === '#{tab}'")
            assert evaluate("document.documentElement.scrollWidth <= innerWidth"), (value, tab)
    screenshot('textos-390.png', beyond=False)
    width(1366)
    # cada tema tem a sua cor
    scheme('light')
    assert style('color') == 'rgb(31, 31, 31)', style('color')
    change('color', '#dddddd')
    assert 'pouco contraste' in evaluate("document.getElementById('text-warning').textContent")
    scheme('dark')
    assert style('color') == 'rgb(255, 204, 136)'
    # dividido: mudar numa divisão muda todas, e o terminal cabe na altura com a letra grande
    click('[data-layout="terminal planos"]')
    page = "paneWindow(leaves(layout)[1].id)"
    wait(f"layout && {page}")
    evaluate("showIn(leaves(layout)[1].id, '#personalizacao')")
    wait(f"{page}.document.getElementById('text').checkVisibility()")
    change('size', 120, page + '.document')
    wait("leaves(layout).every(l => paneWindow(l.id).document.documentElement.style.getPropertyValue('--fs') === '1.2') && document.documentElement.style.getPropertyValue('--fs') === '1.2'")
    assert style('color', '.terminal-form h2', 'paneWindow(leaves(layout)[0].id)') == 'rgb(255, 204, 136)'
    command('Page.reload')
    wait(f"typeof layout === 'object' && layout && {page}?.document.documentElement.style.getPropertyValue('--fs') === '1.2'")
    click('[data-layout=""]')
    wait("!layout")
    evaluate("location.hash='#personalizacao'")
    # valor estragado no navegador não quebra a página
    evaluate("save('text', {font:'x\";} body{display:none', size:'9', dark:'red'}); look = readLook(); showLook()")
    assert [style(k) for k in ('fontSize', 'color', 'fontFamily')] == before
    change('size', 150)
    click('#text-reset')
    assert [style(k) for k in ('fontSize', 'color', 'fontFamily')] == before
    scheme('light')
    assert style('color') == 'rgb(31, 31, 31)'
    scheme('dark')
    evaluate("location.hash='#visao-geral'")


def run():
    root = Path(tempfile.mkdtemp(prefix='painel-design-', dir='/tmp'))
    now = time.time()
    agents = []
    for key, provider, status, task, prompt in [
        ('work', 'Codex', 'trabalhando', {'started_at': now-120, 'active': True}, 'Validar conexão WebSocket do Portal'),
        ('wait', 'Claude', 'parado', {'started_at': now-300, 'finished_at': now-60}, 'Migrar catálogo de permissões do Padaria'),
        ('stall', 'Gemini', 'parado', {'active': True}, 'Revisar documentação de implantação'),
        ('empty', 'Claude', 'parado', {}, '(ainda sem sessão no log)'),
    ]:
        agents.append(decorate({'key':key, 'kind':provider, 'status':status, 'task':task,
            'prompt':prompt, 'dir':'/projetos/' + ('padaria' if key=='wait' else 'portal'),
            'pid':len(agents)+100, 'idle':400 if key=='stall' else 2, 'age':86400,
            'step':'python -m unittest', 'files':['painel.py'], 'steps':8,
            'final':'Migração concluída; testes passaram.' if key=='wait' else ''}, now))
    history = {**agents[1], 'key':'history:demo', 'pid':None, 'activity':'completed', 'status':'terminou'}
    pull = {'url':'https://github.com/ana/portal/pull/7','number':7,'title':'Conserta o frete','repo':'ana/portal','draft':False,'conflict':False,'review':'','failed':[],'updated_at':now-900}
    state = {'agents':agents, 'history':[history], 'updated':'fixture1', 'projects':['/projetos/portal'], 'reviews':[{'dir':'/projetos/padaria','mode':'work'}],
        'pulls':{'as_of':now,'items':[{**pull,'state':'failed','failed':['testes'],'conflict':True,'review':'changes'},{**pull,'number':8,'title':'Nova tela de pedidos','state':'running','draft':True},{**pull,'number':9,'title':'Atualiza o README','state':'passed','review':'approved'}]},
        'usage':{'claude': [{'model':'claude-sonnet', 'h5_in':1200,'h5_out':400,'d7_out':8000}],
                 'claude_limits':{'as_of':now-3600,'windows':[{'minutes':300,'used':80,'resets_at':now-10}]},
                 'memory':[{'type':'session','label':'Conversa','title':'Frete do portal','project':'portal','detail':'3 pedidos','updated_at':now-600,'place':{'workspace':'default','project':'portal','path':'sessions/a.md'}}],
                 'mail':[{'kind':'handoff','project':'portal','from':'codex','to':'','subject':'','body':'','at':now-7200},{'kind':'message','project':'padaria','from':'claude-code','to':'codex','subject':'A API mudou','body':'Use a rota nova','at':now-600}],
                 'waste':{place:{'sessions':28,'cost':44.18,'waste':4.57,'percent':10.3,'as_of':now-300,'items':[{'title':'Conversas compridas demais','tip':'Comece outra ao trocar de assunto.','tokens':4395966,'measured':True},{'title':'Servidores MCP ligados e nunca usados','tip':'Remova com claude mcp remove.','tokens':39947,'measured':False}]} for place in ('WSL','Windows')},
                 'codex':{'as_of':now,'windows':[{'minutes':300,'used':24,'resets_at':now+3600},{'minutes':10080,'used':74,'resets_at':now+3*86400}]}}}
    painel._state = state
    painel.PRINTS = root / 'prints'
    painel.notify_step = lambda entry: None
    wsl.ON = False  # o resto do teste é a página no Linux; check_windows liga
    terminal.SOCKET, terminal.SCOPE = f'painel-chrome-{os.getpid()}', []  # nunca o tmux de verdade
    navegador.PROFILE = root / 'navegador'
    fundos.FOLDER = root / 'fundos'
    painel._wallpapers = []
    painel._browser = navegador.Chrome(8799)
    server = painel.create_server(8799)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    log = (root/'chrome.log').open('w')
    browser = subprocess.Popen(['/usr/bin/google-chrome','--headless=new','--no-sandbox',
        '--disable-dev-shm-usage','--no-first-run','--no-proxy-server','--remote-debugging-port=0',
        '--user-data-dir='+str(root/'profile'),'about:blank'], stdout=log,stderr=log)
    try:
        port_file=root/'profile/DevToolsActivePort'
        for _ in range(100):
            if port_file.exists(): break
            if browser.poll() is not None: raise RuntimeError((root/'chrome.log').read_text())
            time.sleep(.1)
        port,endpoint=port_file.read_text().splitlines()[:2]
        with connect('ws://127.0.0.1:'+port+endpoint,proxy=None) as ws:
            seq=0; session=None; events=[]
            def command(method,params=None):
                nonlocal seq
                seq+=1
                message={'id':seq,'method':method,'params':params or {}}
                if session: message['sessionId']=session
                ws.send(json.dumps(message))
                while True:
                    response=json.loads(ws.recv(timeout=15))
                    if response.get('id')==seq:
                        assert 'error' not in response,response
                        return response.get('result',{})
                    events.append(response)
            target=command('Target.createTarget',{'url':'about:blank'})['targetId']
            session=command('Target.attachToTarget',{'targetId':target,'flatten':True})['sessionId']
            for method in ('Page.enable','Runtime.enable','Network.enable'): command(method)
            command('Emulation.setEmulatedMedia',{'features':[{'name':'prefers-color-scheme','value':'dark'}]})
            def evaluate(expression):
                result=command('Runtime.evaluate',{'expression':expression,'returnByValue':True})
                assert 'exceptionDetails' not in result,result
                return result.get('result',{}).get('value')
            def wait(expression):
                for _ in range(80):
                    if evaluate("Boolean(" + expression + ")"): return
                    time.sleep(.1)
                print("Diagnóstico:", evaluate("document.body.innerText"), [e for e in events if e.get("method")=="Runtime.exceptionThrown"], flush=True)
                raise AssertionError(expression)
            def update(name):
                with painel._state_changed:
                    painel._state={**state,'updated':name}
                    painel._state_changed.notify_all()
                wait("document.getElementById('updated').textContent.includes("+json.dumps(name)+")")
            def click(selector):
                evaluate("document.querySelector("+json.dumps(selector)+").click()")
            def width(value):
                command('Emulation.setDeviceMetricsOverride',{'width':value,'height':1000,'deviceScaleFactor':1,'mobile':False})
            def screenshot(name, beyond=True):
                data=command('Page.captureScreenshot',{'format':'png','captureBeyondViewport':beyond})['data']
                (root/name).write_bytes(base64.b64decode(data))
            width(2027)
            command('Page.navigate',{'url':'http://127.0.0.1:8799/'})
            wait("document.querySelector('[data-agent=\"work\"]')")
            assert evaluate("Array.from(document.querySelectorAll('.list > article')).map(e=>e.dataset.activity)") == ['working','waiting','stalled','unknown','completed']
            assert evaluate("document.getElementById('overview').textContent.includes('1 trabalhando')")
            assert evaluate("document.getElementById('consumption').textContent.includes('Leitura antiga')")
            assert evaluate("document.getElementById('consumption').textContent.includes('80%')")
            assert not evaluate("document.getElementById('list').checkVisibility()")  # Visão geral não mostra as sessões
            command('Runtime.evaluate',{'expression':"location.hash='#sessoes'"})
            wait("document.getElementById('list').checkVisibility() && !document.getElementById('consumption').checkVisibility()")
            click('[data-key=\"work:technical\"] > summary')
            time.sleep(.2)
            update('fixture2')
            assert evaluate("document.querySelector('[data-key=\"work:technical\"]').open")
            evaluate("document.getElementById('kind-filter').value='Claude';document.getElementById('kind-filter').dispatchEvent(new Event('change'))")
            assert evaluate("Array.from(document.querySelectorAll('.list .kind')).every(e=>e.textContent==='Claude')")
            evaluate("document.getElementById('kind-filter').value='';document.getElementById('kind-filter').dispatchEvent(new Event('change'))")
            evaluate("document.getElementById('project-filter').value='/projetos/padaria';document.getElementById('project-filter').dispatchEvent(new Event('change'))")
            assert evaluate("document.querySelectorAll('.list > article').length") == 2
            evaluate("document.getElementById('project-filter').value='';document.getElementById('project-filter').dispatchEvent(new Event('change'))")
            click('#empty-filter')
            assert not evaluate("Boolean(document.querySelector('[data-agent=\"empty\"]'))")
            evaluate("location.hash='#historico'")
            click('[data-hide=\"history:demo\"]')
            command('Page.reload')
            wait("document.querySelector('[data-agent=\"work\"]')")
            assert not evaluate("Boolean(document.querySelector('[data-agent=\"history:demo\"]'))")
            assert evaluate("document.getElementById('empty-filter').checked")
            assert evaluate("document.querySelector('[data-key=\"work:technical\"]').open")
            assert evaluate("document.getElementById('history-list').checkVisibility() && !document.getElementById('list').checkVisibility()")
            click('#restore-hidden')
            assert evaluate("Boolean(document.querySelector('[data-agent=\"history:demo\"]'))")
            click('[data-hide=\"work\"]')
            assert not evaluate("Boolean(document.querySelector('[data-agent=\"work\"]'))")
            click('#restore-hidden')
            click('#empty-filter')
            assert evaluate("Boolean(document.querySelector('[data-agent=\"work\"]'))")
            evaluate("location.hash='#visao-geral'")
            screenshot('desktop-dark.png')
            assert evaluate("Math.abs(document.querySelector('.shell').getBoundingClientRect().left - (window.innerWidth - document.querySelector('.shell').getBoundingClientRect().right)) < 2")
            assert evaluate("new Set(Array.from(document.querySelectorAll('.usage > .card')).map(e => e.getBoundingClientRect().top)).size") == 1
            click('.tabs a[href="#historico"]')
            assert evaluate("location.hash") == '#historico'
            assert evaluate("document.querySelector('.tabs a[aria-current=page]').getAttribute('href')") == '#historico'
            click('.tabs a[href="#memoria"]')
            assert evaluate("document.getElementById('memory').checkVisibility() && !document.getElementById('history-list').checkVisibility()")
            screenshot('memoria.png', beyond=False)
            click('.tabs a[href="#testes"]')
            assert evaluate("document.getElementById('steps').checkVisibility() && !document.getElementById('plans').checkVisibility()")
            assert evaluate("document.getElementById('steps').textContent.includes('Nenhum teste guiado em andamento')")
            # print colado de verdade no "Deu errado": vira miniatura, arquivo e caminho na resposta
            with connect('ws://127.0.0.1:8799/passo', proxy=None) as hook:
                hook.send(json.dumps({'agent':'Codex','session_id':'t','cwd':'/projetos/padaria','step':3,'total':8,
                    'text':'Passo 3 de 8 · Códigos em etiquetas\nOnde: http://localhost:4200/pedidos\nFaça: cole SKU-1,SKU-2\nEsperado: duas etiquetas\nRetorno: Erro meu: o campo fica em **Pedidos**, não em Relatórios.'}))
                wait("document.querySelector('[data-step-card]')")
                click('[data-action="fail-open"]')
                evaluate('''(() => { const c=document.createElement('canvas'); c.width=320; c.height=180; const x=c.getContext('2d');
                    x.fillStyle='#4a7'; x.fillRect(0,0,320,180); const b=atob(c.toDataURL('image/png').split(',')[1]);
                    const d=new DataTransfer(); d.items.add(new File([Uint8Array.from(b,ch=>ch.charCodeAt(0))],'p.png',{type:'image/png'}));
                    document.querySelector('.step-fail textarea').dispatchEvent(new ClipboardEvent('paste',{clipboardData:d,bubbles:true,cancelable:true})); })()''')
                wait("document.querySelector('.step-shot img')?.naturalWidth === 320")
                for value in (880, 390):
                    width(value)
                    assert evaluate("document.documentElement.scrollWidth <= window.innerWidth"),value
                    screenshot(f'testes-print-{value}.png')
                width(2027)
                click('[data-action="fail"]')
                comment = json.loads(hook.recv(timeout=5))['decision']['comment']
                saved = Path(comment.splitlines()[-1])
                assert comment.startswith('veja o print') and saved.parent.parent == painel.PRINTS, comment
                assert saved.read_bytes().startswith(b'\x89PNG'), saved
            wait("document.getElementById('steps').textContent.includes('1 print')")
            click('.tabs a[href="#sessoes"]')
            assert evaluate("location.hash") == '#sessoes'
            for value in (2027,1366,880,760,390):
                width(value)
                assert evaluate("document.documentElement.scrollWidth <= window.innerWidth"),value
                assert evaluate("document.querySelector('.tabs').checkVisibility()"),value
            # meia tela (painel lateral do VS Code): abas numa linha e consumo em 2 colunas
            width(880)
            click('.tabs a[href="#visao-geral"]')
            assert evaluate("new Set(Array.from(document.querySelectorAll('.tabs a')).map(e => e.getBoundingClientRect().top)).size") == 1
            assert evaluate("new Set(Array.from(document.querySelectorAll('.usage > .card')).map(e => e.getBoundingClientRect().top)).size") == 2
            screenshot('meia-tela-escura.png')
            command('Emulation.setEmulatedMedia',{'features':[{'name':'prefers-color-scheme','value':'light'}]})
            screenshot('meia-tela-clara.png')
            evaluate("location.hash='#sessoes'")
            screenshot('meia-tela-sessoes-clara.png')
            width(390)
            click('.tabs a[href="#historico"]')
            assert evaluate("location.hash") == '#historico'
            click('.tabs a[href="#visao-geral"]')
            screenshot('mobile-light.png')
            check_topbar(evaluate, wait, command, width)
            check_panes(evaluate, wait, click, command, width, screenshot, events, update)
            check_wallpaper(root, evaluate, wait, click, command, width, screenshot)
            check_go_terminal(evaluate, wait, click, width, screenshot)
            check_document(evaluate, wait, click, screenshot)
            check_command(evaluate, wait, click, command, ('light', 'dark'), screenshot)
            check_review(root, evaluate, wait, click, command, width, screenshot)
            check_text(evaluate, wait, click, command, width, screenshot)
            check_web(evaluate, wait, click, command, width, screenshot)
            check_terminal(root, evaluate, wait, click, command, width, screenshot)
            check_windows(root, evaluate, wait, click, command, width, screenshot)
            assert not [e for e in events if e.get('method')=='Runtime.exceptionThrown']
            assert not [e for e in events if e.get('method')=='Network.requestWillBeSent' and '/api/state' in e.get('params',{}).get('request',{}).get('url','')]
            print('Chrome: filtros, resumo, estados, detalhes preservados, histórico, ocultação e persistência: OK')
            print('Conteúdo centralizado, abas no topo mostram só a parte escolhida: OK')
            print('Larguras 2027/1366/880/760/390 px, sem rolagem horizontal; 880 px com consumo em 2 colunas: OK')
            print('Print colado no "Deu errado" vira arquivo e chega ao agente: OK')
            print('Divisões: arrastar aba, dividir, redimensionar, ampliar, mover, fechar, recarregar; rascunho preservado: OK')
            print('Papel de parede: GIF, WebM e MP4 animam, contraste, controles, divisões, recarregar e apagar: OK')
            print('Textos: fonte, cor por tema, tamanho até 150%, divisões, recarregar e voltar ao padrão: OK')
            print('Navegador: abre ao lado do passo, clica, digita com acento, lista, confirm, F5, print no passo, volta ao recarregar: OK')
            print('Comando no freio e revisão com o diff dentro do painel: OK')
            print('Terminal: abre o devtator, digita, F3, F5, Shift+Enter, print, sai e volta, encerra: OK')
            print('Windows: sem acesso fora do atalho, entrada, print, cópia, janela do terminal e avisos: OK')
            print('Capturas: '+str(root))
    finally:
        browser.terminate()
        try: browser.wait(timeout=5)
        except subprocess.TimeoutExpired:
            browser.kill();browser.wait()
        log.close()
        for name in list(painel._browser.tabs):
            painel._browser.close(name)
        if painel._browser.process:
            painel._browser.process.wait(timeout=10)
        server.shutdown()
        terminal.tmux('kill-server')
        Path(os.environ.get('TMUX_TMPDIR', '/tmp'), f'tmux-{os.getuid()}', terminal.SOCKET).unlink(missing_ok=True)


if __name__=='__main__':
    run()
