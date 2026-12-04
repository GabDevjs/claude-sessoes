#!/usr/bin/env python3
"""Barra lateral de sessões do Claude Code, num pane do tmux à esquerda.
Faz parte do mod sessoes-hub (instalada pelo bin/install.py dele).

Cada sessão do tmux criada pelo `cs` tem dois panes: esta barra (esquerda) e o
Claude (direita). Trocar de sessão é `tmux switch-client`: a tela troca inteira,
sem cobrir janela nem deixar Claude pausado embaixo.

Uso:
  sidebar.py                 desenha a barra (roda dentro do pane da esquerda)
  sidebar.py new DIR [args]  cria uma sessão com o layout e imprime o nome
  sidebar.py ensure          põe a barra nas sessões cc-* que ainda não têm
  sidebar.py go next|prev|wait SESSÃO CLIENTE
                             shift+→ / shift+← (ou alt): sessão de baixo / de cima da lista;
                             shift+↓ (ou alt+↓): a próxima que terminou e você ainda não viu
  sidebar.py last            nome da sessão cc-* usada por último (cs @máquina)
  sidebar.py new DIR CARD    (cs PROJ-1234) a sessão do card: entra na que existe,
                             abre no worktree dele ou roda o comando de início
  sidebar.py card-info CARD  tabela de PRs e CI do card (janela por cima)

Configuração opcional em ~/.config/cs/config.json:
  {"cards": {"pattern": "[A-Z][A-Z0-9]+-[0-9]+",
             "worktrees": ["~/codigo/.worktrees/{card}"],
             "start": "/iniciar {card}"}}
"""
import curses
import datetime
import glob
import json
import locale
import os
import re
import subprocess
import fcntl
import hashlib
import sys
import threading
import time

H = os.path.expanduser('~/.claude')
SELF = os.path.abspath(__file__)
WIDTH = 40
RAIL = 6  # trilho: só os ícones das sessões, para janela estreita (celular, Termius)


def target_width(win):
    """Largura da barra para uma janela de `win` colunas (0 = esconder)."""
    if win >= 120:
        return WIDTH
    if win >= 96:
        return 30
    if win >= 44:
        return RAIL
    return 0
# A barra desenha a própria divisória, com folga dos dois lados:
#   texto · 2 de folga · │ · 1 em branco · borda do tmux (em branco) · Claude
PAD = 2
EDGE = 2  # a divisória e a coluna em branco depois dela
ASK_DIR = os.path.expanduser('~/.local/state/cs/asking')  # sessões pedindo algo (o mod grava)
SPIN = ['·', '✢', '✳', '✶', '✻', '✽', '✻', '✶', '✳', '✢']
EMPTY_MS = 10 * 60 * 1000


# ── tmux ─────────────────────────────────────────────────────────────────────
def tmux(*args, check=False):
    r = subprocess.run(['tmux', *args], capture_output=True, text=True, timeout=5)
    if check and r.returncode != 0:
        raise RuntimeError(r.stderr.strip() or 'tmux ' + args[0] + ' falhou')
    return r


def look():
    for k, v in (('mouse', 'on'), ('status', 'off'), ('detach-on-destroy', 'off'),
                 ('pane-border-style', 'fg=colour237'), ('pane-active-border-style', 'fg=colour237'),
                 ('focus-events', 'on'), ('message-style', 'fg=colour173,bg=default,bold'),
                 ('display-time', '2500')):
        tmux('set-option', '-g', k, v)
    # alt+← / alt+→ trocam de sessão na ordem da barra; fora das sessões cc-* a
    # tecla chega ao programa como sempre
    # shift+setas é o atalho principal: chega igual do foot, do iTerm do Mac (sem
    # configurar o Option) e de ssh, e nem o Hyprland nem o macOS usam. alt+setas
    # continua valendo onde o terminal manda o Alt.
    for mod in ('S', 'M'):
        for key, way in (('Left', 'prev'), ('Right', 'next'), ('Down', 'wait')):
            cmd = "run-shell -b \"python3 -I '%s' go %s '#{session_name}' '#{client_name}'\"" % (SELF, way)
            k = '%s-%s' % (mod, key)
            tmux('bind-key', '-n', k, 'if-shell', '-F', '#{m:cc-*,#{session_name}}', cmd, 'send-keys ' + k)
        # ↑ volta para a sessão de onde você veio
        k = mod + '-Up'
        tmux('bind-key', '-n', k, 'if-shell', '-F', '#{m:cc-*,#{session_name}}', 'switch-client -l', 'send-keys ' + k)
    # tela pequena: a barra some e fica uma linha embaixo; um toque nela abre a lista
    tmux('bind-key', '-n', 'MouseDown1Status', 'if-shell', '-F', '#{m:cc-*,#{session_name}}',
         list_popup_cmd(), 'select-window -t =')


def list_popup_cmd():
    return ("display-popup -E -w 100%% -h 100%% -B \"python3 -I '%s' list '#{session_name}' '#{client_name}'\""
            % SELF)


def mark_seen(name):
    """Guarda na sessão do tmux quando alguém a viu por último (ms): o que terminou
    depois disso é "não visto"."""
    tmux('set-option', '-t', '=' + name + ':', '@cs-seen', str(int(time.time() * 1000)))


def add_sidebar(name, claude_pane, cwd):
    """Põe a barra à esquerda do pane do Claude e devolve o foco ao Claude."""
    side = tmux('split-window', '-h', '-b', '-l', str(WIDTH), '-t', claude_pane, '-c', cwd or os.getcwd(),
                '-P', '-F', '#{pane_id}', 'python3', '-I', SELF, check=True).stdout.strip()
    tmux('set-option', '-t', '=' + name + ':', '@cs-sidebar', side)
    blank_border(claude_pane)
    tmux('set-option', '-t', '=' + name + ':', '@cs-claude', claude_pane)
    tmux('select-pane', '-t', claude_pane)
    return side


def new_session(cwd, args, name=None):
    name = name or 'cc-%d' % int(time.time())
    r = tmux('new-session', '-d', '-s', name, '-c', cwd, '-x', '200', '-y', '50',
             '-P', '-F', '#{pane_id}', 'claude', *args)
    if r.returncode != 0:
        if 'duplicate session' in r.stderr:
            return name
        raise RuntimeError(r.stderr.strip() or 'tmux new-session falhou')
    look()
    add_sidebar(name, r.stdout.strip(), cwd)
    return name


def last():
    """A sessão cc-* com a barra usada por último, ou nada."""
    best = ('', -1)
    for line in tmux('list-sessions', '-F', '#{session_name}\t#{session_last_attached}\t#{@cs-sidebar}').stdout.splitlines():
        name, at, side = (line.split('\t') + ['', ''])[:3]
        if name.startswith('cc-') and side:
            t = int(at) if at.isdigit() else 0
            if t > best[1]:
                best = (name, t)
    return best[0]


def blank_border(pane):
    """A borda do tmux entre a barra e o Claude fica invisível (vira folga): a
    linha que aparece é a que a barra desenha. Só na janela do cs."""
    for opt in ('pane-border-style', 'pane-active-border-style'):
        tmux('set-option', '-w', '-t', pane, opt, 'fg=colour237,hidden')


def ensure():
    r = tmux('list-sessions', '-F', '#{session_name}\t#{@cs-sidebar}')
    for line in r.stdout.splitlines():
        name, _, side = line.partition('\t')
        if name.startswith('cc-') and side:
            blank_border(side)  # a largura, a própria barra acerta pelo tamanho da janela
        if not name.startswith('cc-') or side:
            continue
        panes = tmux('list-panes', '-t', '=' + name, '-F', '#{pane_id}\t#{pane_current_command}\t#{pane_current_path}').stdout
        for p in panes.splitlines():
            pid, cmd, path = (p.split('\t') + ['', '', ''])[:3]
            if cmd == 'claude' or 'claude' in cmd:
                add_sidebar(name, pid, path)
                break
    look()


# ── cards (sessão por card) ──────────────────────────────────────────────────
CONFIG = os.path.expanduser('~/.config/cs/config.json')
CARD_DEFAULT = {
    'pattern': '[A-Z][A-Z0-9]+-[0-9]+', 'worktrees': [], 'start': '',
    # o que a barra manda para a sessão do card (f e c); {card} {pr} {repo} {checks} {prs}
    'onCiFail': 'O CI do PR {pr} ({repo}) falhou em: {checks}. Veja o log com gh run view --log-failed e corrija.',
    'onReview': 'Chegaram comentários novos de revisão nos PRs do card {card}: {prs}. Leia com gh pr view --comments e trate cada um.',
}
REVIEW_SEEN = os.path.expanduser('~/.local/state/cs/review-seen.json')  # PR → até quando você já viu (ms)
FAILED = ('FAILURE', 'ERROR', 'CANCELLED', 'TIMED_OUT', 'ACTION_REQUIRED', 'STARTUP_FAILURE')


def card_cfg():
    try:
        with open(CONFIG) as f:
            return dict(CARD_DEFAULT, **(json.load(f).get('cards') or {}))
    except Exception:
        return dict(CARD_DEFAULT)


def is_card(arg):
    return bool(arg) and re.fullmatch(card_cfg()['pattern'], arg) is not None


def card_in_path(path):
    """O card pela pasta: ~/x/.worktrees/PROJ-1234/be → ('PROJ-1234', ~/x/.worktrees/PROJ-1234)."""
    pat = card_cfg()['pattern']
    parts = path.split('/')
    for k in range(len(parts) - 1, 0, -1):
        m = re.search(r'(?<![A-Za-z0-9])(%s)(?![0-9])' % pat, parts[k])
        if m:
            return m.group(1), '/'.join(parts[:k + 1])
    return '', ''


def card_root(card, cwd=''):
    """A pasta do card: o worktree da configuração, ou a pasta do caminho com o card."""
    for tpl in card_cfg()['worktrees']:
        p = os.path.expanduser(tpl.replace('{card}', card))
        if os.path.isdir(p):
            return p
    c, root = card_in_path(cwd)
    return root if c == card else ''


def git_repos(root):
    if os.path.exists(os.path.join(root, '.git')):
        return [root]
    try:
        return sorted(os.path.join(root, d) for d in os.listdir(root)
                      if os.path.exists(os.path.join(root, d, '.git')))
    except OSError:
        return []


def ci_of(rollup):
    states = [str(c.get('conclusion') or c.get('state') or 'PENDING').upper() for c in rollup or []]
    if not states:
        return 'none'
    if any(x in FAILED for x in states):
        return 'fail'
    if any(x in ('PENDING', 'IN_PROGRESS', 'QUEUED', 'EXPECTED', 'WAITING', 'REQUESTED') for x in states):
        return 'run'
    return 'ok'


def pr_of(repo):
    """O PR da branch do worktree (gh), ou None."""
    try:
        branch = subprocess.run(['git', '-C', repo, 'branch', '--show-current'], capture_output=True,
                                text=True, timeout=5).stdout.strip()
        if not branch:
            return None
        r = subprocess.run(['gh', 'pr', 'view', branch, '--json',
                            'number,state,isDraft,reviewDecision,url,statusCheckRollup,comments,reviews'],
                           cwd=repo, capture_output=True, text=True, timeout=20)
        if r.returncode != 0:
            return dict(repo=os.path.basename(repo), path=repo, branch=branch, number=0)
        d = json.loads(r.stdout)
        rollup = d.get('statusCheckRollup') or []
        failed = [(c.get('name') or c.get('context') or '?', c.get('detailsUrl') or c.get('targetUrl') or '')
                  for c in rollup if str(c.get('conclusion') or c.get('state') or '').upper() in FAILED]
        me = gh_login()
        talk = []  # (quem, quando ms) de comentários e revisões de outras pessoas
        for c in d.get('comments') or []:
            a = c.get('author') or {}
            talk.append((a.get('login') or '', _iso_ms(c.get('createdAt') or ''), bool(a.get('is_bot'))))
        for v in d.get('reviews') or []:
            a = v.get('author') or {}
            talk.append((a.get('login') or '', _iso_ms(v.get('submittedAt') or ''), bool(a.get('is_bot'))))
        talk = [(w, t) for w, t, bot in talk if w and w != me and not bot and not w.endswith('[bot]')
                and w not in ('vercel', 'github-actions', 'claude')]
        return dict(repo=os.path.basename(repo), path=repo, branch=branch, number=d.get('number') or 0,
                    state=d.get('state') or '', draft=bool(d.get('isDraft')), review=d.get('reviewDecision') or '',
                    url=d.get('url') or '', ci=ci_of(rollup), failed=failed, talk=talk)
    except Exception:
        return None


_login = []


def gh_login():
    """Seu usuário no GitHub (comentários seus não contam como novos)."""
    if not _login:
        try:
            _login.append(subprocess.run(['gh', 'api', 'user', '-q', '.login'], capture_output=True,
                                         text=True, timeout=10).stdout.strip())
        except Exception:
            _login.append('')
    return _login[0]


def review_seen():
    try:
        with open(REVIEW_SEEN) as f:
            return json.load(f)
    except Exception:
        return {}


def mark_reviews_seen(prs, first_only=False):
    """Marca como vistos os comentários dos PRs até agora. first_only: só os PRs
    que a barra ainda não conhecia (o que já existia antes não é "novo")."""
    seen = review_seen()
    now = int(time.time() * 1000)
    changed = False
    for p in prs:
        u = p.get('url')
        if u and (not first_only or u not in seen):
            seen[u] = now
            changed = True
    if changed:
        os.makedirs(os.path.dirname(REVIEW_SEEN), exist_ok=True)
        with open(REVIEW_SEEN + '.tmp', 'w') as f:
            json.dump(seen, f)
        os.replace(REVIEW_SEEN + '.tmp', REVIEW_SEEN)


def card_state(prs):
    """O que o card pede de você: checks que falharam, comentários novos e se
    tudo já entrou."""
    if not prs:
        return dict(failed=[], news=[], merged=False)
    seen = review_seen()
    live = [p for p in prs if p.get('number') and p.get('state') == 'OPEN']
    failed = [(p, n, u) for p in live for n, u in p.get('failed') or []]
    news = [(p, w) for p in live for w, t in p.get('talk') or [] if t > seen.get(p.get('url'), 0)]
    merged = all(p.get('number') and p.get('state') == 'MERGED' for p in prs)
    return dict(failed=failed, news=news, merged=merged)


def card_prs(root):
    """Os PRs de todos os repositórios do card, lidos em paralelo (um épico tem 10)."""
    from concurrent.futures import ThreadPoolExecutor
    repos = git_repos(root)
    if not repos:
        return []
    with ThreadPoolExecutor(max_workers=min(8, len(repos))) as pool:
        return [x for x in pool.map(pr_of, repos) if x]


class CardInfo:
    """PRs e CI de cada card, lidos numa thread (o gh leva ~1 s por repo) e guardados
    por 90 s: a barra nunca espera o gh."""
    TTL = 90

    def __init__(self):
        self.data, self.want, self.lock = {}, set(), threading.Lock()
        threading.Thread(target=self.work, daemon=True).start()

    def get(self, root):
        with self.lock:
            hit = self.data.get(root)
            if not hit or time.time() - hit[0] > self.TTL:
                self.want.add(root)
            return hit[1] if hit else None

    DIR = os.path.expanduser('~/.local/state/cs/cards')

    def shared(self, root):
        """(quando, PRs) que outra barra já leu, do arquivo comum."""
        try:
            with open(os.path.join(self.DIR, hashlib.sha1(root.encode()).hexdigest() + '.json')) as f:
                d = json.load(f)
            return d['at'], d['prs']
        except Exception:
            return None

    def work(self):
        """Uma barra lê o gh por card e grava; as outras usam o arquivo. Com uma
        barra por sessão, sem isso cada uma chamava o gh para todos os cards."""
        os.makedirs(self.DIR, exist_ok=True)
        while True:
            with self.lock:
                root = self.want.pop() if self.want else None
            if not root:
                time.sleep(1)
                continue
            hit = self.shared(root)
            if not hit or time.time() - hit[0] > self.TTL:
                path = os.path.join(self.DIR, hashlib.sha1(root.encode()).hexdigest() + '.json')
                with open(path + '.lock', 'w') as lk:
                    try:
                        fcntl.flock(lk, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except OSError:
                        time.sleep(2)  # outra barra está lendo: usa o que ela gravar
                        with self.lock:
                            self.want.add(root)
                        continue
                    hit = self.shared(root)
                    if not hit or time.time() - hit[0] > self.TTL:
                        v = card_prs(root)
                        mark_reviews_seen(v, first_only=True)
                        hit = (time.time(), v)
                        with open(path + '.tmp', 'w') as f:
                            json.dump({'at': hit[0], 'prs': v}, f)
                        os.replace(path + '.tmp', path)
            with self.lock:
                self.data[root] = hit


def pr_summary(prs):
    """Segmentos (texto, cor) da linha de PRs de um cartão."""
    if prs is None:
        return [('⎇ lendo PRs…', 'line')]
    opened = [p for p in prs if p.get('number')]
    if not opened:
        return [('⎇ sem PR', 'subtle')] if prs else []
    merged = [p for p in opened if p.get('state') == 'MERGED']
    live = [p for p in opened if p.get('state') == 'OPEN']
    out = [('⎇ ', 'subtle')]
    if len(opened) == 1:
        p = opened[0]
        out.append(('#%d' % p['number'], 'text'))
        st = 'merged' if merged else 'rascunho' if p.get('draft') else 'aberto' if live else 'fechado'
        if not (st == 'aberto' and p.get('ci') not in (None, 'none')):  # com CI, o aberto é óbvio
            out.append((' · ' + st, 'success' if merged else 'inactive'))
    else:
        if live:
            out.append(('%d abertos' % len(live) if len(live) > 1 else '1 aberto', 'text'))
        elif merged:
            out.append(('%d merged' % len(merged), 'success'))
    if live:
        ci = [p.get('ci') for p in live]
        bits = []
        if ci.count('fail'):
            bits.append(('✗%d' % ci.count('fail') if len(live) > 1 else 'CI ✗', 'error'))
        if ci.count('run'):
            bits.append(('◌%d' % ci.count('run') if len(live) > 1 else 'CI ◌', 'warning'))
        if ci.count('ok'):
            bits.append(('✓%d' % ci.count('ok') if len(live) > 1 else 'CI ✓', 'success'))
        if bits:
            out.append((' · ', 'subtle'))
            for k, b in enumerate(bits):
                out.append(((' ' if k else '') + b[0], b[1]))
        rv = [p.get('review') for p in live]
        if 'CHANGES_REQUESTED' in rv:
            out.append((' · mudanças', 'error'))
        elif rv and all(r == 'APPROVED' for r in rv):
            out.append((' · aprovado', 'success'))
    if len(opened) > 1 and live and merged:  # o que já entrou importa menos: vai por último
        out.append((' · %d merged' % len(merged), 'success'))
    return out


def card_session(card, args, here_cwd):
    """cs PROJ-1234: a sessão do card. Entra na que existe; senão abre no worktree
    do card; sem worktree, abre rodando o comando de início da configuração."""
    name = 'cc-' + card
    if tmux('has-session', '-t', '=' + name).returncode == 0:
        return name
    # uma sessão do tmux já aberta na pasta do card serve
    root = card_root(card, here_cwd)
    for pid, d in registry():
        t = (d.get('tmux') or '').split(':')[0]
        if t and root and (d.get('cwd') == root or (d.get('cwd') or '').startswith(root + '/')):
            return t
    cfg = card_cfg()
    if root:
        name = new_session(root, args, name)
    elif cfg['start'] and not args:
        name = new_session(here_cwd, [cfg['start'].replace('{card}', card)], name)
    else:
        name = new_session(here_cwd, args, name)
    tmux('set-option', '-t', '=' + name + ':', '@cs-card', card)
    return name


def git(repo, *args):
    return subprocess.run(['git', '-C', repo, *args], capture_output=True, text=True, timeout=15)


def card_blockers(root):
    """Por que não dá para remover os worktrees do card ('' = pode): mudança sem
    commit, commit sem push, ou pasta que não é worktree."""
    for repo in git_repos(root):
        name = os.path.basename(repo)
        if git(repo, 'status', '--porcelain').stdout.strip():
            return '%s tem mudanças sem commit' % name
        ahead = git(repo, 'rev-list', '--count', '@{u}..HEAD')
        if ahead.returncode == 0 and ahead.stdout.strip() not in ('', '0'):
            return '%s tem commits sem push' % name
        common = git(repo, 'rev-parse', '--path-format=absolute', '--git-common-dir').stdout.strip()
        if not common or os.path.realpath(common) == os.path.realpath(os.path.join(repo, '.git')):
            return '%s não é um worktree (é o clone principal)' % name
    return ''


def remove_worktrees(root):
    """git worktree remove de cada repo do card (sem --force: o git recusa o que
    não estiver limpo). Devolve (removidos, problemas)."""
    done, bad = [], []
    for repo in git_repos(root):
        common = git(repo, 'rev-parse', '--path-format=absolute', '--git-common-dir').stdout.strip()
        main = os.path.dirname(common)
        r = subprocess.run(['git', '-C', main, 'worktree', 'remove', repo], capture_output=True, text=True, timeout=60)
        (done if r.returncode == 0 else bad).append(os.path.basename(repo))
    try:
        if not os.listdir(root):
            os.rmdir(root)
    except OSError:
        pass
    return done, bad


def osc_notify(text):
    """Notificação do sistema pelo terminal de cada tela do tmux (OSC 9: iTerm2,
    WezTerm, kitty, Ghostty…), que chega até por ssh."""
    clean = ''.join(ch for ch in text if ch >= ' ')
    for line in tmux('list-clients', '-F', '#{client_tty}\t#{client_termtype}').stdout.splitlines():
        tty, _, kind = line.partition('\t')
        if tty and re.search(r'iTerm|WezTerm|kitty|ghostty|foot|rio|konsole|contour|Windows', kind, re.I):
            try:
                with open(tty, 'w') as f:
                    f.write('\033]9;Claude Code · %s\007' % clean)
            except OSError:
                pass


class CardTable:
    """Janela com os PRs do card: repositório, PR, CI, revisão e link."""

    def __init__(self, scr, card, root):
        self.scr, self.card, self.root, self.prs = scr, card, root, None

    def draw(self):
        scr = self.scr
        scr.erase()
        h, w = scr.getmaxyx()
        put = lambda y, x, t, a=0: (0 <= y < h and 0 <= x < w) and scr.addnstr(y, x, t, max(0, w - x - (1 if y == h - 1 else 0)), a)
        put(0, 1, '⎇', C['claude'] | curses.A_BOLD)
        put(0, 3, self.card, curses.A_BOLD)
        put(0, 4 + len(self.card), self.root.replace(os.path.expanduser('~'), '~'), C['subtle'])
        put(1, 1, '─' * (w - 2), C['line'])
        if self.prs is None:
            put(3, 3, 'lendo os PRs no GitHub…', C['inactive'])
        elif not self.prs:
            put(3, 3, 'nenhum repositório git nesta pasta', C['inactive'])
        else:
            cols = [('repo', 18), ('PR', 7), ('estado', 10), ('CI', 6), ('revisão', 18)]
            x = 3
            for name, width in cols:
                put(2, x, name, C['subtle'])
                x += width
            y = 3
            ci_txt = {'ok': ('✓', 'success'), 'fail': ('✗', 'error'), 'run': ('◌', 'warning'), 'none': ('–', 'subtle')}
            rv_txt = {'APPROVED': ('aprovado', 'success'), 'CHANGES_REQUESTED': ('mudanças pedidas', 'error'),
                      'REVIEW_REQUIRED': ('esperando', 'warning')}
            for p in self.prs:
                put(y, 3, fit(p['repo'], 17), 0)
                if not p.get('number'):
                    put(y, 21, 'sem PR · ' + fit(p.get('branch', ''), w - 32), C['subtle'])
                    y += 1
                    continue
                st = 'rascunho' if p.get('draft') else {'OPEN': 'aberto', 'MERGED': 'merged', 'CLOSED': 'fechado'}.get(p.get('state'), p.get('state', ''))
                put(y, 21, '#%d' % p['number'], C['claude'])
                put(y, 28, st, C['success'] if st == 'merged' else C['inactive'])
                t, c = ci_txt.get(p.get('ci', 'none'))
                put(y, 38, t, C[c] | curses.A_BOLD)
                t, c = rv_txt.get(p.get('review'), ('', 'subtle'))
                put(y, 44, t, C[c])
                y += 1
                put(y, 5, fit(p.get('url', ''), w - 6), C['line'])
                y += 1
        put(h - 1, 2, 'r', C['claude'] | curses.A_BOLD)
        put(h - 1, 4, 'atualizar', C['subtle'])
        put(h - 1, 16, 'esc', C['claude'] | curses.A_BOLD)
        put(h - 1, 20, 'fechar', C['subtle'])
        scr.noutrefresh()
        curses.doupdate()

    def run(self):
        curses.curs_set(0)
        self.scr.keypad(True)
        colors()
        self.draw()
        self.prs = card_prs(self.root)
        while True:
            self.draw()
            k = self.scr.getch()
            if k in (27, ord('q'), 10, 13):
                return
            if k == ord('r'):
                self.prs = None
                self.draw()
                self.prs = card_prs(self.root)


def card_popup(client, card, root):
    subprocess.Popen(['tmux', 'display-popup', '-c', client, '-E', '-w', '78%', '-h', '60%', '-b', 'rounded',
                      '-S', 'fg=colour173', '-s', 'bg=default', '-T', ' ⎇ %s ' % card,
                      "python3 -I '%s' card-info '%s' '%s'" % (SELF, card, root)],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


# ── leitura das sessões (mesma regra do mod sessoes-hub) ─────────────────────
def is_claude(pid):
    """O processo é um Claude Code: `claude`, ou o binário da versão (`2.1.334`) nas
    sessões de fundo que o próprio Claude hospeda."""
    comm = subprocess.run(['ps', '-o', 'comm=', '-p', str(pid)], capture_output=True, text=True).stdout.strip()
    return comm == 'claude' or re.fullmatch(r'\d+\.\d+\.\d+', comm) is not None


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except Exception:
        return False


def parent(pid):
    try:
        return int(open('/proc/%d/stat' % pid).read().rsplit(')', 1)[1].split()[1])
    except Exception:
        return 0


def tail_meta(path):
    title, prompt = '', ''
    try:
        with open(path, 'rb') as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 600000))
            for raw in f.read().splitlines():
                if b'"ai-title"' in raw or b'"custom-title"' in raw:
                    try:
                        o = json.loads(raw)
                        title = o.get('customTitle') or o.get('aiTitle') or title
                    except Exception:
                        pass
                elif b'"last-prompt"' in raw:
                    try:
                        prompt = json.loads(raw).get('lastPrompt') or prompt
                    except Exception:
                        pass
    except Exception:
        pass
    return title, prompt


def jsonl_for(cwd, sid):
    return os.path.join(H, 'projects', re.sub(r'[^A-Za-z0-9]', '-', cwd), sid + '.jsonl')


_meta_cache = {}
_act_cache = {}
QUIET_MS = 10 * 60 * 1000  # trabalhando e sem nenhuma ação nova há tanto tempo: avisa


def _iso_ms(ts):
    try:
        return int(datetime.datetime.fromisoformat(ts.replace('Z', '+00:00')).timestamp() * 1000)
    except Exception:
        return 0


def describe(name, inp):
    """Uma ferramenta chamada, em poucas palavras: '$ npm run test', '✎ order.ts'…"""
    inp = inp if isinstance(inp, dict) else {}
    base = lambda p: os.path.basename(str(p or '').rstrip('/')) or str(p or '')
    if name == 'Bash':
        return '$ ' + ' '.join(str(inp.get('description') or inp.get('command') or '').split())
    if name in ('Edit', 'MultiEdit', 'Write', 'NotebookEdit'):
        return '✎ ' + base(inp.get('file_path') or inp.get('notebook_path'))
    if name == 'Read':
        return '◌ lendo ' + base(inp.get('file_path'))
    if name in ('Grep', 'Glob'):
        return '⌕ ' + str(inp.get('pattern') or '')
    if name in ('Task', 'Agent'):
        return '◇ ' + str(inp.get('description') or inp.get('subagent_type') or 'agente')
    if name in ('WebFetch', 'WebSearch'):
        return '↗ ' + str(inp.get('query') or inp.get('url') or 'web')
    if name == 'Skill':
        return '✦ ' + str(inp.get('skill') or inp.get('name') or 'skill')
    if name.startswith('mcp__'):
        return '⚙ ' + name.split('__')[-1].replace('_', ' ')
    if name in ('TodoWrite', 'TaskCreate', 'TaskUpdate'):
        return '☰ atualizando tarefas'
    return '⚙ ' + name


def last_action(path, limit=300000):
    """(o que está fazendo, desde quando em ms) pela última linha útil do histórico."""
    try:
        with open(path, 'rb') as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - limit))
            lines = f.read().splitlines()
    except Exception:
        return '', 0
    for raw in reversed(lines):
        if b'"type":"assistant"' not in raw and b'"tool_result"' not in raw:
            continue
        try:
            o = json.loads(raw)
        except Exception:
            continue
        at = _iso_ms(o.get('timestamp') or '')
        content = (o.get('message') or {}).get('content') or []
        if not isinstance(content, list):
            continue
        if o.get('type') == 'user' and any(isinstance(c, dict) and c.get('type') == 'tool_result' for c in content):
            return '✻ pensando', at
        if o.get('type') == 'assistant':
            tools = [c for c in content if isinstance(c, dict) and c.get('type') == 'tool_use']
            if tools:
                return describe(tools[-1].get('name') or '', tools[-1].get('input')), at
            if any(isinstance(c, dict) and c.get('type') == 'text' for c in content):
                return '✻ escrevendo', at
    return '', 0


def activity(path):
    """O que a sessão está fazendo agora, desde quando, e a última atividade (ms),
    contando os subagentes (que escrevem em <id>/subagents/ enquanto o histórico
    principal fica parado)."""
    subs = glob.glob(os.path.join(path[:-6], 'subagents', '*.jsonl'))
    try:
        mt = [os.path.getmtime(path)] + [os.path.getmtime(x) for x in subs]
    except Exception:
        return '', 0, 0
    key = tuple(mt)
    hit = _act_cache.get(path)
    if hit and hit[0] == key:
        return hit[1]
    doing, at = last_action(path)
    if doing.startswith('◇') and subs:
        # um agente trabalhando: mostra também o que ele está fazendo
        sub = max(subs, key=os.path.getmtime)
        inner, sat = last_action(sub, 120000)
        if inner and not inner.startswith('✻'):
            doing, at = doing + ' › ' + inner, max(at, sat)
    v = (doing, at, int(max(mt) * 1000))
    _act_cache[path] = (key, v)
    return v


AGENT_LIVE_S = 120  # subagente que escreveu há menos que isso ainda está trabalhando


def live_agents(path):
    """Quantos subagentes da conversa escreveram nos últimos AGENT_LIVE_S."""
    now = time.time()
    n = 0
    for x in glob.glob(os.path.join(path[:-6], 'subagents', '*.jsonl')):
        try:
            if now - os.path.getmtime(x) < AGENT_LIVE_S:
                n += 1
        except OSError:
            pass
    return n


def shell_kids():
    """pid → comandos do Bash ainda rodando abaixo dele. O Claude roda cada comando
    num shell que carrega o snapshot (shell-snapshots/snapshot-…); um desses vivo
    com a conversa parada é comando em segundo plano (dele ou de um subagente)."""
    kids = {}
    try:
        names = os.listdir('/proc')
    except OSError:
        return kids
    for d in names:
        if not d.isdigit():
            continue
        try:
            with open('/proc/%s/cmdline' % d, 'rb') as f:
                if b'shell-snapshots/snapshot-' not in f.read(600):
                    continue
        except OSError:
            continue
        q = parent(int(d))
        for _ in range(4):  # o processo da conversa, ou a janela que hospeda o motor
            if q <= 1:
                break
            kids[q] = kids.get(q, 0) + 1
            q = parent(q)
    return kids


def meta(path):
    try:
        m = os.path.getmtime(path)
    except Exception:
        return '', ''
    hit = _meta_cache.get(path)
    if hit and hit[0] == m:
        return hit[1]
    v = tail_meta(path)
    _meta_cache[path] = (m, v)
    return v


_cwd_cache = {}


def first_cwd(path):
    hit = _cwd_cache.get(path)
    if hit is not None:
        return hit
    cwd = ''
    try:
        with open(path, 'rb') as f:
            for raw in f.read(200000).splitlines():
                m = re.search(rb'"cwd":"([^"]+)"', raw)
                if m:
                    cwd = m.group(1).decode()
                    break
    except Exception:
        pass
    _cwd_cache[path] = cwd
    return cwd


ASK_WORDS = {
    'permission prompt': 'pedindo permissão',
    'input needed': 'esperando sua resposta',
    'dialog open': 'com uma pergunta aberta',
    'goal proposal': 'propondo um objetivo',
    'sandbox request': 'pedindo acesso',
    'worker request': 'pedindo algo',
}


def asking(sid):
    """O que a sessão está pedindo a você ('' se nada) e desde quando (ms)."""
    try:
        with open(os.path.join(ASK_DIR, sid + '.json')) as f:
            d = json.load(f)
        return ASK_WORDS.get(d.get('what', ''), 'pedindo algo'), int(d.get('at') or 0)
    except Exception:
        return '', 0


def in_ctx(cwd, ctx):
    return ctx in ('', '/') or cwd == ctx or cwd.startswith(ctx + '/')


def registry():
    """(pid da janela, entrada) de cada conversa viva.

    O Claude Code pode rodar a conversa num motor em segundo plano (kind "bg"),
    filho do processo da janela: as duas entradas são a MESMA conversa. Vira uma
    só: conversa e status do motor, janela/tmux/tty do processo de cima. O motor
    nunca aparece sozinho, porque fechar ele mataria a conversa."""
    raw = {}
    for f in glob.glob(os.path.join(H, 'sessions', '*.json')):
        try:
            d = json.load(open(f))
        except Exception:
            continue
        pid = d.get('pid')
        if pid and alive(pid):
            raw[pid] = d
    hosted = {}
    for epid in raw:
        q = parent(epid)
        for _ in range(12):
            if q <= 1:
                break
            if q in raw:
                hosted[epid] = q
                break
            q = parent(q)
    windows = set(hosted.values())
    out = []
    for epid, d in raw.items():
        if epid in windows:
            continue
        pid = hosted.get(epid, epid)
        wd = raw[pid]
        out.append((pid, dict(d, tmux=wd.get('tmux'), cwd=d.get('cwd') or wd.get('cwd', ''))))
    return out


def scan(ctx='', recents=True):
    """ctx = pasta em que o Claude desta sessão abriu: as recentes são só dela."""
    ctx = ctx.rstrip('/')
    hosts = set()
    att = {}
    r = tmux('list-clients', '-F', '#{client_pid}')
    for line in r.stdout.split():
        q = parent(int(line))
        for _ in range(12):
            if q <= 1:
                break
            hosts.add(q)
            q = parent(q)
    seen_at, card_opt = {}, {}
    for line in tmux('list-sessions', '-F', '#{session_name}\t#{session_attached}\t#{@cs-seen}\t#{@cs-card}').stdout.splitlines():
        k, a, v, c = (line.split('\t') + ['', '', ''])[:4]
        att[k] = a != '0'
        seen_at[k] = int(v) if v.isdigit() else 0
        card_opt[k] = c

    by, peers = {}, {}
    for pid, d in registry():
        sid, cwd = d.get('sessionId', ''), d.get('cwd', '')
        try:
            tty = os.readlink('/proc/%d/fd/0' % pid).replace('/dev/', '')
        except Exception:
            tty = ''
        s = dict(id=sid, pid=pid, cwd=cwd, status='busy' if d.get('status') == 'busy' else 'idle', raw=d.get('status'),
                 updatedAt=d.get('updatedAt') or d.get('startedAt') or 0, startedAt=d.get('startedAt') or 0,
                 since=d.get('statusUpdatedAt') or d.get('updatedAt') or 0,
                 tmux=(d.get('tmux') or '').split(':')[0], tty=tty, copies=1)
        peers.setdefault(sid, []).append(dict(pid=pid, tmux=s['tmux'], tty=tty, isHost=pid in hosts,
                                              attached=bool(s['tmux']) and att.get(s['tmux'], True)))
        old = by.get(sid)
        if old:
            s['copies'] = old['copies'] + 1
            if (bool(old['tmux']), old['updatedAt']) > (bool(s['tmux']), s['updatedAt']):
                old['copies'] = s['copies']
                s = old
        by[sid] = s
    out = list(by.values())
    kids = shell_kids()
    for s in out:
        s['title'], s['prompt'] = meta(jsonl_for(s['cwd'], s['id']))
        s['doing'], s['doingAt'], s['activeAt'] = activity(jsonl_for(s['cwd'], s['id']))
        s['peers'] = peers.get(s['id'], [])
        # a conversa respondeu, mas ainda há trabalho em segundo plano: não terminou
        s['bg'] = ''
        if s['status'] == 'idle':
            shells = sum(kids.get(p['pid'], 0) for p in s['peers'])
            agents = live_agents(jsonl_for(s['cwd'], s['id']))
            if agents:
                s['status'], s['bg'], s['agents'] = 'busy', 'agents', agents
            elif s.get('raw') == 'shell' or shells:
                s['status'], s['bg'] = 'busy', 'shell'
        s['seen'] = any(p['attached'] for p in s['peers'])
        s['asking'], s['askAt'] = asking(s['id'])
        c = card_opt.get(s['tmux'], '')
        s['card'], s['cardRoot'] = (c, card_root(c, s['cwd'])) if c else card_in_path(s['cwd'])
        # terminou depois da última vez que alguém olhou a sessão do tmux dela
        s['unread'] = (s['status'] == 'idle' and bool(s['tmux']) and not s['seen']
                       and s['since'] > seen_at.get(s['tmux'], 0))
    if not recents:
        return out
    n = 0
    # a pasta do projeto é o cwd com tudo que não é letra ou número trocado por '-':
    # o prefixo já separa as candidatas; o cwd gravado no histórico confirma
    enc = re.sub(r'[^A-Za-z0-9]', '-', ctx) if ctx else ''
    for p in sorted(glob.glob(os.path.join(H, 'projects', enc + '*', '*.jsonl')), key=os.path.getmtime, reverse=True):
        sid = os.path.basename(p)[:-6]
        if sid in by or os.path.getsize(p) < 2000:
            continue
        cwd = first_cwd(p)
        if not in_ctx(cwd, ctx):
            continue
        title, prompt = meta(p)
        if not title and not prompt:
            continue
        out.append(dict(id=sid, pid=0, cwd=cwd, status='closed', updatedAt=int(os.path.getmtime(p) * 1000), startedAt=0,
                        tmux='', tty='', copies=0, title=title, prompt=prompt, peers=[]))
        n += 1
        if n >= 6:
            break
    return out


def arrange(items, here, ctx):
    """Ordem da barra e das setas: vivas desta pasta, recentes, vivas de outras
    pastas. As vivas ficam na ordem em que abriram: a lista não pula quando uma
    sessão começa ou termina de trabalhar."""
    for s in items:
        s['isSelf'] = bool(here) and s['tmux'] == here and s['status'] != 'closed'
        s['group'] = 1 if s['status'] == 'closed' else (0 if s['isSelf'] or in_ctx(s['cwd'], ctx) else 2)
    items.sort(key=lambda s: (s['group'], -s['updatedAt'] if s['group'] == 1 else s.get('startedAt') or 0, s['id']))
    return items


def self_ctx(items, here):
    mine = next((s for s in items if s['tmux'] == here and s['status'] != 'closed' and s['cwd']), None)
    if mine:
        return mine['cwd']
    claude = tmux('show-options', '-t', '=' + here + ':', '-v', '@cs-claude').stdout.strip()
    if claude:
        path = tmux('display-message', '-p', '-t', claude, '#{pane_current_path}').stdout.strip()
        if path:
            return path
    return ''


# ── ações ────────────────────────────────────────────────────────────────────
def my_client(here):
    """A tela (cliente do tmux) que está nesta sessão. Com mais de uma tela aberta
    (o Mac e o PC, por exemplo), um switch-client sem -c troca a tela que o tmux
    escolher, que nem sempre é a sua: fica a mais recente usada aqui."""
    rows = tmux('list-clients', '-t', '=' + here, '-F', '#{client_activity}\t#{client_name}').stdout.splitlines()
    rows = sorted((r.split('\t') for r in rows if '\t' in r), key=lambda r: int(r[0] or 0), reverse=True)
    return rows[0][1] if rows else None


def enter(name, here, client=None):
    # volta o foco do Claude desta sessão antes de sair, para cair nele na volta
    claude = tmux('show-options', '-t', '=' + here + ':', '-v', '@cs-claude').stdout.strip()
    if claude:
        tmux('select-pane', '-t', claude)
    client = client or my_client(here)
    tmux('switch-client', *(['-c', client] if client else []), '-t', '=' + name, check=True)


def attention(live, here):
    """Quem precisa de você, na ordem: pedindo algo (o mais antigo primeiro), depois
    as que terminaram e ninguém viu."""
    return sorted((s for s in live if (s['unread'] or s['asking']) and s['tmux'] and s['tmux'] != here),
                  key=lambda s: (not s['asking'], s['askAt'] if s['asking'] else s['since']))


def claude_pane(name):
    """O pane do Claude numa sessão cc-*: o @cs-claude dela, ou o que roda o claude."""
    p = tmux('show-options', '-t', '=' + name + ':', '-v', '@cs-claude').stdout.strip()
    if p:
        return p
    for line in tmux('list-panes', '-t', '=' + name, '-F', '#{pane_id}\t#{pane_current_command}').stdout.splitlines():
        pid, _, cmd = line.partition('\t')
        if cmd == 'claude' or re.fullmatch(r'\d+\.\d+\.\d+', cmd):
            return pid
    return ''


def popup(client, name, here):
    """Abre a janela de resposta rápida sobre a tela do cliente."""
    # o display-popup só volta quando a janela fecha: roda solto, sem prender quem chamou
    subprocess.Popen(['tmux', 'display-popup', '-c', client, '-E', '-w', '86%', '-h', '72%', '-b', 'rounded',
                      '-S', 'fg=colour173', '-s', 'bg=default', '-T', ' ? responder sem sair daqui ',
                      "python3 -I '%s' ask '%s' '%s' '%s'" % (SELF, name, here, client)],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def go(way, here, client):
    """shift+→ / shift+← (ou alt): a sessão de baixo / de cima na lista da barra, só as do tmux.
    alt+↓: a que terminou há mais tempo sem ninguém ver (fila de "esperando você")."""
    items = scan(recents=False)
    ctx = self_ctx(items, here)
    live = [s for s in arrange(items, here, ctx) if s['status'] != 'closed' and s['tmux']]
    names = [s['tmux'] for s in live]
    if way == 'wait':
        queue = attention(live, here)
        if not queue:
            tmux('display-message', '-c', client, ' ✓ nenhuma sessão esperando você')
            return
        t = queue[0]
        if t['asking']:
            # pedindo algo: responde numa janela por cima, sem trocar de sessão
            return popup(client, t['tmux'], here)
        mark_seen(here)
        enter(t['tmux'], here, client)
        mark_seen(t['tmux'])
        rest = len(queue) - 1
        title = fit(t.get('title') or t.get('prompt') or t['id'][:8], 50)
        head = '? %s · %s' % (title, t['asking']) if t['asking'] else '✓ ' + title
        tmux('display-message', '-c', client, ' %s%s' % (head, '  · mais %d esperando (shift+↓)' % rest if rest else ''))
        return
    if here not in names or len(live) < 2:
        tmux('display-message', '-c', client, ' ✻ nenhuma outra sessão no tmux')
        return
    i = names.index(here)
    t = live[(i + (1 if way == 'next' else -1)) % len(live)]
    mark_seen(here)
    enter(t['tmux'], here, client)
    mark_seen(t['tmux'])
    k = live.index(t) + 1
    title = fit(t.get('title') or t.get('prompt') or t['id'][:8], 50)
    icon = '✻' if t['status'] == 'busy' else '●'
    tmux('display-message', '-c', client, ' %s %s  %d/%d' % (icon, title, k, len(live)))


def resume(s, here):
    name = 'cc-' + s['id'][:8]
    if tmux('has-session', '-t', '=' + name).returncode == 0:
        return enter(name, here)
    if subprocess.run(['pgrep', '-f', '--', '--resume ' + s['id']], capture_output=True).returncode == 0:
        raise RuntimeError('já está abrindo em outro lugar')
    new_session(s['cwd'] or os.getcwd(), ['--resume', s['id']], name)
    enter(name, here)


def bring(s, here):
    me = next((p for p in s['peers'] if p['pid'] == s['pid']), None)
    if me and me['isHost']:
        other = next((p for p in s['peers'] if p['tmux']), None)
        if other:
            return enter(other['tmux'], here)
        raise RuntimeError('%s segura uma janela: /exit lá' % (s['tty'] or 'ela'))
    if not is_claude(s['pid']):
        raise RuntimeError('o processo já não existe')
    os.kill(s['pid'], 15)
    for _ in range(20):
        time.sleep(0.25)
        if not alive(s['pid']):
            break
    else:
        os.kill(s['pid'], 9)
    resume(dict(s, status='closed'), here)


# ── desenho ──────────────────────────────────────────────────────────────────
C = {}


def colors():
    curses.start_color()
    curses.use_default_colors()
    rich = curses.COLORS >= 256
    table = {
        'claude': 173 if rich else curses.COLOR_RED,
        'success': 71 if rich else curses.COLOR_GREEN,
        'warning': 179 if rich else curses.COLOR_YELLOW,
        'error': 167 if rich else curses.COLOR_RED,
        'subtle': 242 if rich else curses.COLOR_WHITE,
        'inactive': 246 if rich else curses.COLOR_WHITE,
        'shine': 223 if rich else curses.COLOR_YELLOW,
        'line': 237 if rich else curses.COLOR_WHITE,
        'text': -1,
    }
    for i, (k, fg) in enumerate(table.items(), start=1):
        curses.init_pair(i, fg, -1)  # fundo -1 = o do terminal (transparente)
        C[k] = curses.color_pair(i)


def ago(ms):
    s = max(0, int(time.time() - ms / 1000))
    if s < 60:
        return 'agora'
    if s < 3600:
        return '%dm' % (s // 60)
    if s < 86400:
        return '%dh' % (s // 3600)
    return '%dd' % (s // 86400)


def fit(t, n):
    t = ' '.join((t or '').split())
    return t if len(t) <= n else t[:max(1, n - 1)] + '…'


class Sidebar:
    def __init__(self, scr, here=None, client=None):
        self.scr = scr
        # na lista em tela cheia (popup) a sessão e a tela vêm de fora
        self.popup, self.client, self.leave = bool(client), client, False
        self.here = here or tmux('display-message', '-p', '-t', os.environ.get('TMUX_PANE', ''), '#S').stdout.strip()
        self.hidden = False  # janela pequena demais: Claude em tela cheia, linha de resumo embaixo
        self.off = 0  # rolagem da lista (linhas)
        self.view = None  # (topo, base) da área que rola, enquanto desenha a lista
        self.follow = True  # a rolagem acompanha a seleção (a roda do mouse desliga)
        self.scroll_area = None
        self.status_text = ''
        self.lock = threading.RLock()  # o fio de fundo troca os dados; o desenho e as teclas leem
        self.watched = True
        self.items, self.hits = [], []
        self.cur = 0
        self.armed = ''
        self.msg, self.msg_at = '', 0.0
        self.help = False
        self.picker = False  # lista de pastas do "+ nova sessão"
        self.pick = 0
        self.acts = []  # (topo, base, ação) das linhas clicáveis que não são sessões
        self.focused = False
        self.last_scan = 0.0
        self.ctx = ''  # pasta em que o Claude desta sessão abriu
        self.prev = {}  # status de cada sessão no ciclo anterior
        self.done = {}  # id -> quando terminou (ms) das que ninguém viu ainda
        self.asked = {}  # id -> o que pedia no ciclo anterior
        self.xhits = []  # (linha, coluna inicial, coluna final, ação) dos ×
        self.cards = CardInfo()  # PRs e CI dos cards, lidos em segundo plano
        self.card_sig = {}  # id → (checks que falharam, nº de comentários novos, tudo merged)

    def context(self):
        # a sessão desta janela no registro diz a pasta; antes de ela aparecer,
        # vale a pasta do painel do Claude
        return self_ctx(self.items, self.here) or os.getcwd()

    def notify_text(self, text):
        """Aviso na tela de quem está nesta sessão e no sistema (só a barra vista avisa)."""
        clients = tmux('list-clients', '-t', '=' + self.here, '-F', '#{client_name}').stdout.split()
        for c in clients:
            tmux('display-message', '-c', c, '-d', '6000', ' ' + text)
        if clients:
            osc_notify(text)

    def notify(self, s, ask=False):
        """Uma sessão terminou de trabalhar: avisa na tela de quem está nesta sessão.
        Só a barra da sessão que alguém está vendo avisa, então o aviso sai uma vez
        por tela."""
        title = fit(s.get('title') or s.get('prompt') or s['id'][:8], 46)
        for c in tmux('list-clients', '-t', '=' + self.here, '-F', '#{client_name}').stdout.split():
            if ask:
                tmux('display-message', '-c', c, '-d', '6000', ' ? %s está %s  · shift+↓ vai' % (title, s['asking']))
            else:
                tmux('display-message', '-c', c, '-d', '4000', ' ✓ %s terminou  · shift+↓ vai' % title)

    def say(self, m):
        self.msg, self.msg_at = m, time.time()

    def put(self, y, x, text, attr=0):
        h, w = self.scr.getmaxyx()
        if self.view:  # dentro da lista: coordenada virtual, recortada na área que rola
            y -= self.off
            if not self.view[0] <= y < self.view[1]:
                return
        if 0 <= y < h and x < w:
            try:
                self.scr.addnstr(y, x, text, max(0, w - x - (1 if y == h - 1 else 0)), attr)
            except curses.error:
                pass

    def shimmer(self, y, x, text, base):
        """Texto com um brilho que corre da esquerda para a direita (o "pensando" do Claude)."""
        pos = int(time.time() / 0.08) % (len(text) + 8) - 4
        for i, ch in enumerate(text):
            d = abs(i - pos)
            attr = (C['shine'] | curses.A_BOLD) if d == 0 else (C['claude'] | curses.A_BOLD) if d == 1 else base
            self.put(y, x + i, ch, attr)

    def fresh(self, sid):
        """Terminou há pouco: pisca nos primeiros segundos, depois fica marcado até alguém ver."""
        t = self.done.get(sid)
        if t is None:
            return None
        if time.time() - t / 1000 < 6:
            return 'pulse' if int(time.time() * 3) % 2 else 'on'
        return 'on'

    def gather(self):
        """A parte lenta da atualização (processos, tmux, arquivos), sem mexer no
        estado da barra: roda no fio de fundo, longe da animação."""
        if not self.ctx:
            self.ctx = self.context()
        got = scan(self.ctx)
        # alguém está vendo esta sessão: marca como vista
        if tmux('display-message', '-p', '-t', '=' + self.here + ':', '#{session_attached}').stdout.strip() not in ('', '0'):
            mark_seen(self.here)
        # o Claude desta sessão saiu: a barra encerra a sessão junto
        claude = tmux('show-options', '-t', '=' + self.here + ':', '-v', '@cs-claude').stdout.strip()
        panes = tmux('list-panes', '-a', '-F', '#{pane_id}')
        gone = bool(claude) and panes.returncode == 0 and claude not in panes.stdout.split() and not self.popup
        return got, gone

    def refresh_data(self, gathered=None):
        try:
            got, gone = gathered or self.gather()
        except Exception as e:  # noqa
            self.say('✗ ' + str(e)[:60])
            return
        if gone:
            tmux('kill-session', '-t', '=' + self.here)
            self.leave = True
            return
        moved = False
        for s in got:
            if s['tmux'] == self.here and s['status'] != 'closed' and s['cwd'] and s['cwd'] != self.ctx:
                self.ctx = s['cwd']  # o registro chegou: a pasta certa é a dele
                moved = True
        arrange(got, self.here, self.ctx)
        # terminou de trabalhar e ninguém está olhando: marca e avisa uma vez
        for s in got:
            was = self.prev.get(s['id'])
            if was == 'busy' and s['status'] == 'idle' and not s['isSelf'] and not s.get('seen') and not s.get('asking'):
                self.notify(s)
            if s.get('asking') and not self.asked.get(s['id']) and not s['isSelf'] and s['id'] in self.prev:
                self.notify(s, ask=True)
        self.asked = {s['id']: s.get('asking') for s in got}
        # cards: CI que quebrou, comentário novo, tudo merged → avisa uma vez
        for s in got:
            if s['status'] == 'closed' or not s.get('cardRoot'):
                continue
            prs = self.cards.get(s['cardRoot'])
            if prs is None:
                continue
            st = card_state(prs)
            sig = (tuple(sorted({n for _, n, _ in st['failed']})), len(st['news']), st['merged'])
            old = self.card_sig.get(s['id'])
            self.card_sig[s['id']] = sig
            if old is None:
                continue
            card = s['card']
            if sig[0] and set(sig[0]) - set(old[0]):
                p = st['failed'][0][0]
                self.notify_text('✗ %s: CI falhou no #%d (%s)  · f na barra corrige' % (card, p['number'], st['failed'][0][1]))
            if sig[1] > old[1]:
                self.notify_text('❝ %s: %d comentário%s novo%s de revisão  · c na barra trata'
                                 % (card, sig[1], 's' if sig[1] > 1 else '', 's' if sig[1] > 1 else ''))
            if sig[2] and not old[2]:
                self.notify_text('✓ %s: tudo merged  · l na barra limpa' % card)
        # "não visto" vem do tmux (@cs-seen): igual em todas as barras e no alt+↓
        self.done = {s['id']: s['since'] for s in got if s.get('unread') and not s['isSelf']}
        self.prev = {s['id']: s['status'] for s in got}
        keep = self.items[self.cur]['id'] if 0 <= self.cur < len(self.items) else None
        self.items = got
        ids = [s['id'] for s in got]
        if keep in ids:
            self.cur = ids.index(keep)
        self.cur = min(self.cur, max(0, len(got) - 1))
        self.last_scan = 0.0 if moved else time.time()  # pasta mudou: recentes dela já no próximo ciclo

    def feeder(self):
        """Fio de fundo: tamanho da janela a cada 1 s e dados a cada 2 s. Com a
        máquina carregada, abrir cada processo do tmux pode levar centenas de ms;
        aqui isso não congela a animação, que só espera o instante de trocar a lista."""
        last_fit = 0.0
        while not self.leave:
            try:
                now = time.time()
                if not self.popup and now - last_fit > 1:
                    last_fit = now
                    self.watched = self.fit_size()
                if now - self.last_scan > 2:
                    g = self.gather()
                    with self.lock:
                        self.refresh_data(g)
                    if self.hidden:
                        self.set_status(self.summary())
            except Exception:  # noqa
                self.last_scan = time.time()
            time.sleep(0.2)

    def state(self, s, spin, blink):
        """(ícone, cor, palavra, cor da faixa) de uma sessão viva."""
        fr = self.fresh(s['id'])
        if s.get('asking') and not s['isSelf']:
            a = C['warning'] | (curses.A_BOLD if blink else 0)
            return '?', a, s['asking'], a
        if s['status'] == 'busy':
            word = 'trabalhando'
            if s.get('bg') == 'shell':
                word = 'comando rodando'
            elif s.get('bg') == 'agents':
                word = '%d agente%s rodando' % (s.get('agents', 1), 's' if s.get('agents', 1) > 1 else '')
            return spin, C['claude'], word, C['claude']
        if s['isSelf']:
            return '●', C['claude'], 'aqui', C['claude']
        if fr:
            a = C['success'] | (curses.A_BOLD if fr == 'pulse' else 0)
            return '✓', a, 'terminou', a
        return '●', C['success'], 'esperando', C['line']

    def rule(self, y, w, label=''):
        """Título de seção com régua: '── recentes · app ─────'."""
        self.put(y, 2, '──', C['line'])
        if label:
            self.put(y, 5, label, C['subtle'])
        x = 5 + len(label) + (1 if label else 0)
        if w - x > 0:
            self.put(y, x, '─' * (w - x), C['line'])

    def draw(self):
        scr = self.scr
        scr.erase()
        h, w = scr.getmaxyx()
        if not self.popup and w < 20:
            return self.draw_rail(h, w)
        if not self.popup:
            for row in range(h):  # a divisória, com uma coluna em branco depois
                self.put(row, w - EDGE, '│', C['line'])
            w -= PAD + EDGE
        else:
            w -= 1
        inner = w - 4
        now = time.time()
        spin = SPIN[int(now / 0.14) % len(SPIN)]
        blink = int(now * 3) % 2
        live = [s for s in self.items if s['status'] != 'closed']
        here = [s for s in live if s.get('group') == 0]
        away = [s for s in live if s.get('group') == 2]
        closed = [s for s in self.items if s['status'] == 'closed']
        busy = sum(1 for s in live if s['status'] == 'busy')
        asks = sum(1 for s in live if s.get('asking') and not s['isSelf'])
        news = len(self.done)
        self.hits, self.acts, self.xhits = [], [], []

        # ── cabeçalho: marca e contadores coloridos
        self.put(0, 1, (spin if busy else '✻') + ' ', C['claude'] | curses.A_BOLD)
        self.put(0, 3, 'Sessões', curses.A_BOLD)
        pills = []
        if asks:
            pills.append(('? %d' % asks, C['warning'] | curses.A_BOLD | (curses.A_REVERSE if blink else 0)))
        if news:
            pills.append(('✓ %d' % news, C['success'] | curses.A_BOLD))
        if busy:
            pills.append(('%s %d' % (spin, busy), C['claude'] | curses.A_BOLD))
        if not pills:
            pills.append(('%d abertas' % len(live), C['subtle']))
        x = w - sum(len(t) + 2 for t, _ in pills) + 1
        for t, a in pills:
            self.put(0, x, ' ' + t + ' ' if a & curses.A_REVERSE else t, a)
            x += len(t) + 2
        self.put(1, 2, '+', C['claude'] | curses.A_BOLD)
        self.put(1, 4, 'nova sessão', curses.A_BOLD if self.picker else C['inactive'])
        if asks:
            self.put(1, w - 14, '⇧↓ responde', C['warning'])
        self.acts.append((1, 2, self.toggle_picker))
        self.put(2, 1, '─' * (w - 1), C['line'])
        y = 3
        if self.picker:
            for k, folder in enumerate(self.folders()):
                sel = k == self.pick
                self.put(y, 4, '❯' if sel else ' ', C['claude'])
                self.put(y, 6, fit(folder.replace(os.path.expanduser('~'), '~'), inner - 3),
                         curses.A_BOLD if sel else C['inactive'])
                self.acts.append((y, y + 1, lambda f=folder: self.new(f)))
                y += 1
            self.put(y, 6, 'esc cancela', C['subtle'])
            y += 2
        else:
            y += 1
        # daqui até o rodapé a lista rola
        bottom = h - 1 - (1 if self.msg and now - self.msg_at < 5 else 0) - (2 if self.help else 0)
        self.view = (y - 1, bottom)

        if not here:
            self.put(y, 3, fit('nada aberto em ' + self.ctx.replace(os.path.expanduser('~'), '~'), inner), C['inactive'])
            y += 2

        # ── cartões desta pasta
        for s in here:
            i = self.items.index(s)
            sel = self.focused and i == self.cur
            icon, color, word, bar = self.state(s, spin, blink)
            ask = bool(s.get('asking')) and not s['isSelf']
            where = '' if s['isSelf'] else (s['tmux'][3:] if s['tmux'] else s['tty'])
            path = '/'.join(s['cwd'].replace(os.path.expanduser('~'), '~').split('/')[-2:])
            if s.get('card'):
                where = s['card']  # o nome do card diz mais que o da sessão
                if s.get('cardRoot') and s['cwd'].startswith(s['cardRoot']):
                    path = s['cwd'][len(s['cardRoot']):].strip('/')  # só o repo, sem repetir o card
            if not s['isSelf'] and any(p['isHost'] for p in s['peers']):
                where = 'janela ' + next(p['tty'] for p in s['peers'] if p['isHost'])
            age = ago(s['updatedAt'])
            quiet = s['status'] == 'busy' and s.get('activeAt') and now * 1000 - s['activeAt'] >= QUIET_MS
            rows = []  # (texto, atributo) das linhas de baixo; ('⎇', segmentos) é a de PRs
            if s.get('cardRoot'):
                prs = self.cards.get(s['cardRoot'])
                segs = pr_summary(prs)
                if segs:
                    rows.append(('⎇', segs))
                st = card_state(prs)
                if st['failed']:
                    rows.append(('↯', ('✗ CI falhou · f corrige · %s' % st['failed'][0][1], C['error'] | curses.A_BOLD,
                                       lambda s=s: self.fix_ci(s))))
                if st['news']:
                    n = len(st['news'])
                    rows.append(('↯', ('❝ %d novo%s de revisão · c trata' % (n, 's' if n > 1 else ''),
                                       C['warning'] | curses.A_BOLD, lambda s=s: self.treat_review(s))))
                if st['merged'] and not s['isSelf']:
                    armed = self.armed == 'clean:' + s['id']
                    rows.append(('↯', ('l de novo: fecha e remove worktrees' if armed else '✓ tudo merged · l limpa',
                                       (C['error'] if armed else C['success']) | curses.A_BOLD,
                                       lambda s=s: self.clean(s))))
            if s['status'] == 'busy' and s.get('doing') and not ask:
                rows.append((s['doing'], C['inactive']))
            elif s.get('prompt'):
                rows.append((s['prompt'], C['inactive'] | curses.A_ITALIC))
            if quiet:
                rows.append(('⚠ sem atividade há ' + ago(s['activeAt']), C['warning'] | curses.A_BOLD))
            if s['copies'] > 1:
                rows.append(('⚠ aberta %d× ao mesmo tempo' % s['copies'], C['warning']))
            if self.armed == s['id']:
                rows.append((self.arm_text(s), C['error'] | curses.A_BOLD))
            if self.armed == 'move:' + s['id']:
                rows.append(('trabalhando: enter de novo traz', C['warning']))
            if ask:
                rows.append(('clique ou shift+↓ para responder', C['warning'] | curses.A_DIM))
            lines = 2 + len(rows)
            top = y
            boxed = s['isSelf']
            if boxed:
                self.put(y, 0, '╭' + '─' * (w - 2) + '╮', C['claude'])
                for k in range(lines):
                    self.put(y + 1 + k, 0, '│', C['claude'])
                    self.put(y + 1 + k, w - 1, '│', C['claude'])
                self.put(y + 1 + lines, 0, '╰' + '─' * (w - 2) + '╯', C['claude'])
                y += 1
            else:
                for k in range(lines):  # a faixa com a cor do estado
                    self.put(y + k, 1, '▎', bar)
            self.put(y, 3, '❯' if sel else icon, C['claude'] | curses.A_BOLD if sel else color)
            self.put(y, 5, fit(s.get('title') or s['id'][:8], inner - len(age) - 6),
                     curses.A_BOLD if (s['isSelf'] or sel or ask) else 0)
            self.put(y, w - len(age) - 4, age, C['subtle'])
            self.xbtn(y, w, s)
            tail = ' · '.join(x for x in (where, path) if x)
            x = 5 + len(word)
            if s['status'] == 'busy' and not ask:
                self.shimmer(y + 1, 5, word, C['claude'])
                if s.get('since'):
                    took = ' ' + ago(s['since'])
                    self.put(y + 1, x, took, C['claude'])
                    x += len(took)
            else:
                self.put(y + 1, 5, word, color | (curses.A_BOLD if ask or word == 'terminou' else 0))
            if tail and inner - (x - 5) > 6:  # fit() come o espaço do começo: o separador vai à parte
                self.put(y + 1, x, ' · ', C['line'])
                self.put(y + 1, x + 3, fit(tail, inner - (x - 5) - 4), C['subtle'])
            for k, (text, attr) in enumerate(rows):
                if text == '↯':  # ação do card: clique faz
                    t, a, fn = attr
                    self.put(y + 2 + k, 5, fit(t, inner - 2), a)
                    self.acts.append((y + 2 + k, y + 3 + k, fn))
                    continue
                if text == '⎇':  # PRs do card: segmentos coloridos; clique abre a tabela
                    x = 5
                    for t, c in attr:
                        t = t[:max(0, w - 3 - x)]
                        self.put(y + 2 + k, x, t, 0 if c == 'text' else C[c])
                        x += len(t)
                    self.acts.append((y + 2 + k, y + 3 + k, lambda s=s: self.card_table(s)))
                    continue
                self.put(y + 2 + k, 5, fit(text, inner - 2), attr)
            y += lines
            if boxed:
                y += 1
            self.hits.append((top, y, i))
            y += 1

        # ── recentes desta pasta
        if closed:
            self.rule(y, w, 'recentes · ' + (os.path.basename(self.ctx) or '/'))
            y += 1
            for s in closed:
                i = self.items.index(s)
                sel = self.focused and i == self.cur
                age = ago(s['updatedAt'])
                self.put(y, 3, '❯' if sel else '○', C['claude'] if sel else C['line'])
                self.put(y, 5, fit(s.get('title') or s.get('prompt') or s['id'][:8], inner - len(age) - 6),
                         0 if sel else C['inactive'])
                self.put(y, w - len(age) - 4, age, C['subtle'])
                self.hits.append((y, y + 1, i))
                y += 1
            y += 1

        # ── outras pastas, uma linha cada
        if away:
            self.rule(y, w, 'outras pastas')
            y += 1
            for s in away:
                i = self.items.index(s)
                sel = self.focused and i == self.cur
                icon, color, word, bar = self.state(s, spin, blink)
                age = ago(s['updatedAt'])
                folder = ' · ' + fit(os.path.basename(s['cwd']) or '/', max(6, inner // 3))  # vai por put, não por fit
                self.put(y, 1, '▎', bar)
                self.put(y, 3, '❯' if sel else icon, C['claude'] if sel else color)
                title = fit(s.get('title') or s.get('prompt') or s['id'][:8], inner - len(age) - len(folder) - 6)
                self.put(y, 5, title, 0 if sel else C['inactive'])
                self.put(y, 5 + len(title), folder, C['subtle'])
                self.put(y, w - len(age) - 4, age, C['subtle'])
                self.xbtn(y, w, s)
                extra = ''
                if s.get('asking'):
                    extra = s['asking']
                elif s['status'] == 'busy' and s.get('doing'):
                    extra = s['doing']
                if self.armed == s['id']:
                    extra = self.arm_text(s)
                elif self.armed == 'move:' + s['id']:
                    extra = 'trabalhando: enter de novo traz'
                top = y
                if extra:
                    y += 1
                    self.put(y, 1, '▎', bar)
                    self.put(y, 5, fit(extra, inner - 2),
                             C['error'] if extra.startswith('×') else C['warning'] if s.get('asking') else C['inactive'])
                self.hits.append((top, y + 1, i))
                y += 1

        # ── rolagem: acompanha a seleção, limita e mostra o que ficou fora
        top_v, bot_v = self.view
        self.view = None
        self.scroll_area = (top_v, bot_v)
        span = bot_v - top_v
        total = y
        cur_hit = next(((a, b) for a, b, i in self.hits if i == self.cur), None)
        off = self.off
        if self.follow and cur_hit:
            if cur_hit[0] - off < top_v:
                off = cur_hit[0] - top_v
            elif cur_hit[1] - off > bot_v:
                off = cur_hit[1] - bot_v
        off = max(0, min(off, total - top_v - span))
        if off != self.off and not getattr(self, '_redraw', False):
            self.off = off
            self._redraw = True
            try:
                return self.draw()
            finally:
                self._redraw = False
        if self.off > 0:
            self.put(top_v - 1 if top_v > 3 else 2, w - 7, ' ▲ mais', C['claude'])
        if total - self.off > bot_v:
            self.put(bot_v - 1, w - 7, ' ▼ mais', C['claude'] | curses.A_BOLD)

        # ── rodapé
        if self.msg and now - self.msg_at < 5:
            self.put(h - (4 if self.help else 3), 2, fit(self.msg, inner), C['error'] if self.msg.startswith('✗') else C['inactive'])
        if self.help:
            self.put(h - 3, 2, fit('↵ abrir  n nova  x/× fechar  j/k', inner), C['subtle'])
            self.put(h - 2, 2, fit('p PRs  f CI  c revisão  l limpa', inner), C['subtle'])
            self.put(h - 1, 2, fit('shift ←→ trocar  ↓ responder  ↑ volta', inner), C['subtle'])
        else:
            self.put(h - 1, 2, '?', C['claude'])
            self.put(h - 1, 4, 'atalhos', C['subtle'])
            if self.popup:
                self.put(h - 1, 14, 'esc fecha', C['subtle'])
        scr.noutrefresh()
        curses.doupdate()

    def draw_rail(self, h, w):
        """Janela estreita: uma coluna de ícones, um por sessão aberta. Tocar num
        ícone entra; tocar no ✻ do topo abre a lista inteira em tela cheia."""
        now = time.time()
        spin = SPIN[int(now / 0.14) % len(SPIN)]
        blink = int(now * 3) % 2
        for row in range(h):
            self.put(row, w - EDGE, '│', C['line'])
        self.hits, self.acts, self.xhits = [], [], []
        self.scroll_area = None
        live = [s for s in self.items if s['status'] != 'closed']
        busy = any(s['status'] == 'busy' for s in live)
        self.put(0, 1, spin if busy else '✻', C['claude'] | curses.A_BOLD)
        self.acts.append((0, 1, self.list_popup))
        self.put(1, 1, '+', C['claude'] | curses.A_BOLD)
        self.acts.append((1, 2, self.new))
        self.put(2, 0, '─' * (w - EDGE), C['line'])
        y = 3
        for s in live:
            if y >= h - 1:
                self.put(h - 1, 1, '…', C['subtle'])
                break
            i = self.items.index(s)
            icon, color, word, bar = self.state(s, spin, blink)
            sel = self.focused and i == self.cur
            self.put(y, 0, '▌' if s['isSelf'] else '▎', C['claude'] if s['isSelf'] else bar)
            self.put(y, 1, '❯' if sel else icon, (C['claude'] if sel else color) | curses.A_BOLD)
            self.hits.append((y, y + 1, i))
            y += 1
        self.scr.noutrefresh()
        curses.doupdate()

    def list_popup(self):
        client = self.client or my_client(self.here)
        if client:
            subprocess.Popen(['tmux', 'display-popup', '-c', client, '-E', '-w', '100%', '-h', '100%', '-B',
                              "python3 -I '%s' list '%s' '%s'" % (SELF, self.here, client)],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)

    def fit_size(self):
        """Acerta a largura da barra ao tamanho da janela (cada tela que entra no
        tmux muda a janela, e as divisões não voltam sozinhas) e esconde a barra
        quando não cabe. Devolve se alguém está vendo a sessão."""
        pane = os.environ.get('TMUX_PANE', '')
        f = tmux('display-message', '-p', '-t', pane, '#{window_width}\t#{pane_width}\t#{window_zoomed_flag}'
                 '\t#{pane_active}\t#{session_attached}').stdout.strip().split('\t')
        if len(f) < 5 or not f[0].isdigit():
            return True
        win, mine, zoomed = int(f[0]), int(f[1] or 0), f[2] == '1'
        self.focused = f[3] == '1'
        want = target_width(win)
        claude = tmux('show-options', '-t', '=' + self.here + ':', '-v', '@cs-claude').stdout.strip()
        if want == 0:
            if not zoomed and claude:
                tmux('resize-pane', '-Z', '-t', claude)
            self.hidden = True
        else:
            if self.hidden:
                self.hidden = False
                self.set_status('')
                if zoomed and claude:
                    tmux('resize-pane', '-Z', '-t', claude)
                    zoomed = False
            if mine != want and not zoomed:
                tmux('resize-pane', '-t', pane, '-x', str(want))
        return f[4] not in ('', '0')

    def set_status(self, text):
        """A linha de baixo da sessão quando a barra está escondida ('' tira)."""
        if text == self.status_text:
            return
        self.status_text = text
        t = '=' + self.here + ':'
        if not text:
            for o in ('status', 'status-left', 'status-left-length', 'status-right', 'status-style'):
                tmux('set-option', '-u', '-t', t, o)
            for o in ('window-status-format', 'window-status-current-format'):
                tmux('set-option', '-u', '-w', '-t', t, o)
            return
        tmux('set-option', '-t', t, 'status', 'on')
        tmux('set-option', '-t', t, 'status-style', 'bg=colour235,fg=colour250')
        tmux('set-option', '-t', t, 'status-left-length', '200')
        tmux('set-option', '-t', t, 'status-left', text.replace('#', '##'))
        tmux('set-option', '-t', t, 'status-right', '')
        for o in ('window-status-format', 'window-status-current-format'):
            tmux('set-option', '-w', '-t', t, o, '')

    def summary(self):
        live = [s for s in self.items if s['status'] != 'closed']
        asks = sum(1 for s in live if s.get('asking') and not s['isSelf'])
        busy = sum(1 for s in live if s['status'] == 'busy')
        parts = [' ✻ %d sessões' % len(live)]
        if asks:
            parts.append('? %d pedindo' % asks)
        if self.done:
            parts.append('✓ %d' % len(self.done))
        if busy:
            parts.append('✶ %d' % busy)
        parts.append('toque aqui: lista')
        return '  ·  '.join(parts)

    # ações com a mesma regra do mod
    def open(self, i):
        if not 0 <= i < len(self.items):
            return
        s = self.items[i]
        self.cur = i
        if s.get('isSelf'):
            claude = tmux('show-options', '-t', '=' + self.here + ':', '-v', '@cs-claude').stdout.strip()
            if claude:
                tmux('select-pane', '-t', claude)
            self.leave = self.popup
            return
        try:
            if self.popup and s['tmux']:  # na lista em tela cheia: entra e fecha
                enter(s['tmux'], self.here, self.client)
                self.leave = True
                return
            if s.get('asking') and s['tmux']:
                # pedindo algo: responde por cima, sem trocar de sessão (↵ lá dentro entra)
                client = my_client(self.here)
                if client:
                    return popup(client, s['tmux'], self.here)
            if s['status'] == 'closed':
                self.say('→ retomando…')
                self.draw()
                return resume(s, self.here)
            if s['tmux']:
                return enter(s['tmux'], self.here)
            if s['status'] == 'busy' and self.armed != 'move:' + s['id']:
                self.armed = 'move:' + s['id']
                return
            self.say('→ trazendo do %s…' % (s['tty'] or 'terminal'))
            self.draw()
            bring(s, self.here)
        except Exception as e:  # noqa
            self.say('✗ ' + str(e)[:80])
        finally:
            if not self.armed.startswith('move:') or self.armed != 'move:' + s['id']:
                self.armed = ''
            self.refresh_data()

    def folders(self):
        claude = tmux('show-options', '-t', '=' + self.here + ':', '-v', '@cs-claude').stdout.strip()
        here = tmux('display-message', '-p', '-t', claude, '#{pane_current_path}').stdout.strip() if claude else ''
        seen, out = set(), []
        for f in [self.ctx, here] + [s['cwd'] for s in self.items] + [os.path.expanduser('~')]:
            if f and f not in seen and os.path.isdir(f):
                seen.add(f)
                out.append(f)
        return out[:7]

    def toggle_picker(self):
        self.picker = not self.picker
        self.pick = 0

    def new(self, folder=None):
        self.picker = False
        folder = folder or (self.folders() or [os.getcwd()])[0]
        self.say('→ nova sessão em ' + folder.replace(os.path.expanduser('~'), '~'))
        self.draw()
        try:
            enter(new_session(folder, []), self.here)
        except Exception as e:  # noqa
            self.say('✗ ' + str(e)[:80])
        self.refresh_data()

    def chosen(self, s=None):
        return s if s is not None else (self.items[self.cur] if 0 <= self.cur < len(self.items) else None)

    def send(self, s, text):
        """Escreve um pedido no Claude da sessão, como se você digitasse."""
        if not s['tmux']:
            return self.say('✗ só mando para sessões do tmux')
        if s.get('asking'):
            return self.say('✗ ela está pedindo algo: responda antes (shift+↓)')
        pane = claude_pane(s['tmux'])
        if not pane:
            return self.say('✗ não achei o Claude dessa sessão')
        tmux('send-keys', '-t', pane, '-l', text)
        tmux('send-keys', '-t', pane, 'Enter')
        return True

    def fix_ci(self, s=None):
        s = self.chosen(s)
        st = card_state(self.cards.get(s['cardRoot']) if s and s.get('cardRoot') else None)
        if not st['failed']:
            return self.say('nenhum CI falhando neste card')
        p = st['failed'][0][0]
        checks = ', '.join('%s (%s)' % (n, u) for q, n, u in st['failed'] if q is p)
        text = card_cfg()['onCiFail'].format(card=s['card'], pr='#%d' % p['number'], repo=p['repo'], checks=checks,
                                             prs=p.get('url', ''))
        if self.send(s, text) is True:
            self.say('→ pedi para corrigir o CI do #%d' % p['number'])

    def treat_review(self, s=None):
        s = self.chosen(s)
        prs = self.cards.get(s['cardRoot']) if s and s.get('cardRoot') else None
        st = card_state(prs)
        if not st['news']:
            return self.say('nenhum comentário novo neste card')
        urls = sorted({p.get('url', '') for p, _ in st['news']})
        text = card_cfg()['onReview'].format(card=s['card'], prs=' '.join(urls), pr='', repo='', checks='')
        if self.send(s, text) is True:
            mark_reviews_seen([p for p in prs if p.get('url') in urls])
            self.say('→ pedi para tratar %d comentário(s)' % len(st['news']))

    def clean(self, s=None):
        s = self.chosen(s)
        root = s.get('cardRoot') if s else ''
        st = card_state(self.cards.get(root) if root else None)
        if not root or not st['merged']:
            return self.say('só limpo card com todos os PRs merged')
        if s['tmux'] == self.here:
            return self.say('✗ esta é a sessão em que você está: limpe de outra')
        if self.armed != 'clean:' + s['id']:
            self.armed = 'clean:' + s['id']
            return
        self.armed = ''
        why = card_blockers(root)
        if why:
            return self.say('✗ não limpei: ' + why)
        if s['tmux']:
            tmux('kill-session', '-t', '=' + s['tmux'])
        done, bad = remove_worktrees(root)
        self.say(('✓ %s limpo: %s' % (s['card'], ', '.join(done))) + ('  ✗ ficou: ' + ', '.join(bad) if bad else ''))
        self.refresh_data()

    def card_table(self, s=None):
        if s is None:
            s = self.items[self.cur] if 0 <= self.cur < len(self.items) else None
        if not s or not s.get('cardRoot'):
            return self.say('esta sessão não é de um card')
        client = my_client(self.here)
        if client:
            card_popup(client, s['card'], s['cardRoot'])

    def closable(self, s):
        return s['status'] != 'closed' and not s.get('isSelf') and bool(s['tmux'] or s['pid'])

    def arm_text(self, s):
        host = next((p for p in s['peers'] if p['isHost']), None)
        if not host:
            return '× de novo fecha'
        mine = host['tty'] and any(c == '/dev/' + host['tty'] for c in tmux(
            'list-clients', '-t', '=' + self.here, '-F', '#{client_tty}').stdout.split())
        return '× de novo: %s → shell' % ('ESTA janela' if mine else host['tty'] or 'a janela')

    def xbtn(self, y, w, s):
        """O × de fechar no fim da linha do título; vermelho quando já armado."""
        if not self.closable(s):
            return
        armed = self.armed == s['id']
        self.put(y, w - 2, '×', C['error'] | curses.A_BOLD if armed else C['subtle'])
        self.xhits.append((y, w - 3, w, lambda: self.close(s)))

    def close(self, s=None):
        if s is None:
            s = self.items[self.cur] if 0 <= self.cur < len(self.items) else None
        if not s or s.get('isSelf'):
            return self.say('esta é a sessão em que você está')
        if self.armed != s['id']:
            self.armed = s['id']
            return
        self.armed = ''
        host = next((p for p in s['peers'] if p['isHost']), None)
        if host:
            # um claude comum que abriu o tmux dentro dele: a janela sai do tmux
            # (detach) e volta para ele; aí ele é encerrado e a janela cai no shell
            if not is_claude(host['pid']):
                return self.say('o processo já não existe')
            if host['tty']:
                tmux('detach-client', '-t', '/dev/' + host['tty'])
                time.sleep(0.4)
            os.kill(host['pid'], 15)
            for _ in range(16):
                time.sleep(0.25)
                if not alive(host['pid']):
                    break
            else:
                return self.say('✗ não fechou: pid %d ignorou o pedido' % host['pid'])
            self.say('✓ fechada; %s no shell' % (host['tty'] or 'a janela'))
            self.refresh_data()
            return
        if s['tmux']:
            tmux('kill-session', '-t', '=' + s['tmux'])
        else:
            # terminal comum: encerra o claude de lá; o terminal volta ao shell
            if not is_claude(s['pid']):
                return self.say('o processo já não existe')
            os.kill(s['pid'], 15)
            for _ in range(12):
                time.sleep(0.25)
                if not alive(s['pid']):
                    break
            else:
                return self.say('✗ não fechou: pid %d ignorou o pedido' % s['pid'])
        self.say('✓ fechada')
        self.refresh_data()

    def run(self):
        curses.curs_set(0)
        curses.mousemask(curses.BUTTON1_CLICKED | curses.BUTTON1_PRESSED | curses.BUTTON4_PRESSED |
                         getattr(curses, 'BUTTON5_PRESSED', 0))
        curses.mouseinterval(0)
        self.scr.timeout(140)
        self.scr.keypad(True)
        colors()
        self.refresh_data()
        # os dados e o tamanho chegam por um fio de fundo; este laço só desenha e
        # responde às teclas, então a animação não para quando a máquina pesa
        threading.Thread(target=self.feeder, daemon=True).start()
        held, tick = False, None
        while True:
            if held:
                self.lock.release()
                held = False
            if self.leave:
                return
            if self.popup:
                self.focused = True
            # ninguém vendo: sem animação, acorda a cada 1,5 s
            t = 140 if (self.popup or self.watched) else 1500
            if t != tick:
                tick = t
                self.scr.timeout(t)
            with self.lock:
                self.draw()
            k = self.scr.getch()
            if k == -1:
                continue
            self.lock.acquire()  # a tecla age sobre a lista: o fio de fundo espera
            held = True
            if self.popup and k in (27, ord('q')) and not self.picker:
                return
            if k == curses.KEY_MOUSE:
                try:
                    _, mx, my, _, bstate = curses.getmouse()
                except curses.error:
                    continue
                if bstate & curses.BUTTON4_PRESSED:  # roda / deslizar: rola sem mexer na seleção
                    self.off, self.follow = max(0, self.off - 3), False
                    continue
                if bstate & getattr(curses, 'BUTTON5_PRESSED', 0):
                    self.off, self.follow = self.off + 3, False
                    continue
                if bstate & (curses.BUTTON1_CLICKED | curses.BUTTON1_PRESSED):
                    if self.scroll_area and self.scroll_area[0] <= my < self.scroll_area[1]:
                        my += self.off  # a lista guarda as linhas sem a rolagem
                    xb = next((fn for yy, x0, x1, fn in self.xhits if yy == my and x0 <= mx < x1), None)
                    if xb:
                        xb()
                        continue
                    act = next((fn for top, bottom, fn in self.acts if top <= my < bottom), None)
                    if act:
                        act()
                        continue
                    for top, bottom, i in self.hits:
                        if top <= my < bottom:
                            self.open(i)
                            break
                continue
            if self.picker:
                n = len(self.folders())
                if k in (ord('j'), curses.KEY_DOWN):
                    self.pick = min(n - 1, self.pick + 1)
                elif k in (ord('k'), curses.KEY_UP):
                    self.pick = max(0, self.pick - 1)
                elif k in (10, 13, curses.KEY_ENTER, ord('o')):
                    folders = self.folders()
                    if folders:
                        self.new(folders[min(self.pick, len(folders) - 1)])
                elif k in (27, ord('n')):
                    self.picker = False
                continue
            if k in (ord('j'), curses.KEY_DOWN):
                self.cur = min(len(self.items) - 1, self.cur + 1)
                self.armed, self.follow = '', True
            elif k in (ord('k'), curses.KEY_UP):
                self.cur = max(0, self.cur - 1)
                self.armed, self.follow = '', True
            elif k in (10, 13, curses.KEY_ENTER, ord('o')):
                self.open(self.cur)
            elif k == ord('n'):
                self.toggle_picker()
            elif k == ord('x'):
                self.close()
            elif k == ord('p'):
                self.card_table()
            elif k == ord('f'):
                self.fix_ci()
            elif k == ord('c'):
                self.treat_review()
            elif k == ord('l'):
                self.clean()
            elif k == ord('r'):
                self.refresh_data()
            elif k == ord('?'):
                self.help = not self.help
            elif k == 27:  # esc devolve o foco ao Claude
                claude = tmux('show-options', '-t', '=' + self.here + ':', '-v', '@cs-claude').stdout.strip()
                if claude:
                    tmux('select-pane', '-t', claude)


class Ask:
    """Janela de resposta rápida (display-popup): mostra o fim da tela do Claude que
    está pedindo algo e manda a sua tecla para ele, sem trocar de sessão.
    1-9 respondem com a opção do Claude, ↵ entra na sessão, tab vai para a próxima
    da fila, esc fecha."""

    def __init__(self, scr, name, here, client):
        self.scr, self.name, self.here, self.client = scr, name, here, client
        self.queue, self.cur, self.msg = [], None, ''

    def load(self):
        live = [s for s in arrange(scan(recents=False), self.here, '') if s['status'] != 'closed' and s['tmux']]
        self.queue = attention(live, self.here)
        self.cur = next((s for s in live if s['tmux'] == self.name), None)

    def screen(self, rows):
        pane = claude_pane(self.name)
        if not pane:
            return ['(não achei o Claude nesta sessão)']
        out = tmux('capture-pane', '-p', '-J', '-t', pane, '-S', '-%d' % (rows + 20)).stdout.splitlines()
        while out and not out[-1].strip():
            out.pop()
        return out[-rows:]

    def draw(self):
        scr = self.scr
        scr.erase()
        h, w = scr.getmaxyx()
        put = lambda y, x, t, a=0: (0 <= y < h and x < w) and scr.addnstr(y, x, t, max(0, w - x - (1 if y == h - 1 else 0)), a)
        s = self.cur
        title = fit((s or {}).get('title') or (s or {}).get('prompt') or self.name, w - 30)
        k = next((i for i, q in enumerate(self.queue) if q['tmux'] == self.name), -1)
        put(0, 1, '?', C['warning'] | curses.A_BOLD)
        put(0, 3, title, curses.A_BOLD)
        if self.queue:
            pos = '%d de %d' % (k + 1, len(self.queue)) if k >= 0 else '%d na fila' % len(self.queue)
            put(0, w - len(pos) - 2, pos, C['subtle'])
        what = (s or {}).get('asking') or ('respondido ✓' if s else 'a sessão fechou')
        put(1, 3, fit(what + ' · ' + (s or {}).get('cwd', '').replace(os.path.expanduser('~'), '~'), w - 4),
            C['warning'] if (s or {}).get('asking') else C['success'])
        put(2, 1, '─' * (w - 2), C['line'])
        body = self.screen(h - 6)
        for i, line in enumerate(body):
            put(3 + i, 2, line, 0)
        put(h - 2, 1, '─' * (w - 2), C['line'])
        keys = [('1-9', 'responder'), ('↵', 'entrar'), ('tab', 'próxima'), ('esc', 'fechar')]
        x = 2
        for key, label in keys:
            put(h - 1, x, key, C['claude'] | curses.A_BOLD)
            put(h - 1, x + len(key) + 1, label, C['subtle'])
            x += len(key) + len(label) + 4
        if self.msg:
            put(h - 1, max(x, w - len(self.msg) - 2), self.msg, C['success'])
        scr.noutrefresh()
        curses.doupdate()

    def next(self):
        others = [q for q in self.queue if q['tmux'] != self.name]
        if not others:
            return False
        k = next((i for i, q in enumerate(self.queue) if q['tmux'] == self.name), -1)
        nxt = self.queue[(k + 1) % len(self.queue)] if k >= 0 else others[0]
        self.name = nxt['tmux']
        return True

    def run(self):
        curses.curs_set(0)
        self.scr.timeout(500)
        self.scr.keypad(True)
        colors()
        self.load()
        while True:
            self.draw()
            k = self.scr.getch()
            if k == -1:
                self.load()
                # respondido: vai para o próximo pedido da fila, ou fecha
                if self.cur and not self.cur.get('asking') and self.msg:
                    if not any(q['asking'] for q in self.queue) or not self.next():
                        return
                    self.msg = ''
                continue
            if k in (27, ord('q')):
                return
            if ord('1') <= k <= ord('9'):
                pane = claude_pane(self.name)
                if pane:
                    tmux('send-keys', '-t', pane, chr(k))
                    self.msg = '✓ enviado %s' % chr(k)
                    mark_seen(self.name)
                continue
            if k in (10, 13, curses.KEY_ENTER):
                mark_seen(self.here)
                enter(self.name, self.here, self.client)
                mark_seen(self.name)
                return
            if k in (9, ord('j'), curses.KEY_DOWN):
                self.load()
                self.next()
                self.msg = ''


def main():
    locale.setlocale(locale.LC_ALL, '')
    os.environ.setdefault('ESCDELAY', '25')
    if len(sys.argv) > 1 and sys.argv[1] == 'new':
        cwd = sys.argv[2] if len(sys.argv) > 2 else os.getcwd()
        if len(sys.argv) > 3 and is_card(sys.argv[3]):
            print(card_session(sys.argv[3], sys.argv[4:], cwd))
        else:
            print(new_session(cwd, sys.argv[3:]))
        return
    if len(sys.argv) > 3 and sys.argv[1] == 'card-info':
        curses.wrapper(lambda scr: CardTable(scr, sys.argv[2], sys.argv[3]).run())
        return
    if len(sys.argv) > 4 and sys.argv[1] == 'go':
        try:
            go(sys.argv[2], sys.argv[3], sys.argv[4])
        except Exception as e:  # noqa
            tmux('display-message', '-c', sys.argv[4], ' ✗ ' + str(e)[:60])
        return
    if len(sys.argv) > 4 and sys.argv[1] == 'ask':
        curses.wrapper(lambda scr: Ask(scr, sys.argv[2], sys.argv[3], sys.argv[4]).run())
        return
    if len(sys.argv) > 1 and sys.argv[1] == 'last':
        print(last())
        return
    if len(sys.argv) > 3 and sys.argv[1] == 'list':
        curses.wrapper(lambda scr: Sidebar(scr, sys.argv[2], sys.argv[3]).run())
        return
    if len(sys.argv) > 1 and sys.argv[1] == 'ensure':
        ensure()
        return
    if not os.environ.get('TMUX'):
        sys.exit('a barra roda dentro de um pane do tmux (use cs)')
    curses.wrapper(lambda scr: Sidebar(scr).run())


if __name__ == '__main__':
    main()
