import { atom, read, update } from 'claude-code'
import type { Register } from 'claude-code'

import type { Scan, Sess } from '../types'

const PANE = 'sessoes-hub'
// trabalhando e sem nenhuma ação nova há tanto tempo: avisa
const QUIET_MS = 10 * 60 * 1000
// largura da coluna lateral: o fluxo do agente fica com o resto da tela
const SIDE = 44
// o spinner do Claude Code
const SPIN = ['·', '✢', '✳', '✶', '✻', '✽', '✻', '✶', '✳', '✢']
const TITLE = 'Sessões'

const sessions = atom({ plugin: 'sessoes-hub', key: 'sessions' } as const, [], { shape: 'sessions-3' })
const inTmux = atom({ plugin: 'sessoes-hub', key: 'inTmux' } as const, false, { shape: 'intmux-1' })
const error = atom({ plugin: 'sessoes-hub', key: 'error' } as const, '', { shape: 'error-1' })
const picked = atom({ plugin: 'sessoes-hub', key: 'picked' } as const, '', { shape: 'picked-2' })
const armed = atom({ plugin: 'sessoes-hub', key: 'armed' } as const, '', { shape: 'armed-1' })
const frame = atom({ plugin: 'sessoes-hub', key: 'frame' } as const, 0, { shape: 'frame-1' })
const sidebar = atom({ plugin: 'sessoes-hub', key: 'sidebar' } as const, false, { shape: 'sidebar-1' })
const last = atom({ plugin: 'sessoes-hub', key: 'last' } as const, '', { shape: 'last-1' })

// Lê ~/.claude/sessions (registro das sessões vivas, de qualquer terminal) e o
// fim de cada histórico em ~/.claude/projects (título e última mensagem).
// argv[1] = id da sessão desta janela. A janela também é reconhecida pela
// cadeia de processos: qualquer ancestral do scanner é "esta janela".
// argv[3] = pasta em que o Claude abriu: as recentes são só dela (e subpastas).
const SCAN = String.raw`
import json, os, glob, re, sys, subprocess, time
H = os.path.expanduser('~/.claude')
self_id = sys.argv[1] if len(sys.argv) > 1 else ''
reap = len(sys.argv) > 2 and sys.argv[2] == 'reap'
ctx = (sys.argv[3] if len(sys.argv) > 3 else '').rstrip('/') or '/'
def in_ctx(c):
    return ctx == '/' or c == ctx or c.startswith(ctx + '/')
EMPTY_MS = 10 * 60 * 1000
now_ms = int(time.time() * 1000)
att = {}
try:
    r = subprocess.run(['tmux', 'list-sessions', '-F', '#{session_name} #{session_attached}'], capture_output=True, text=True, timeout=3)
    for line in r.stdout.splitlines():
        k, _, v = line.rpartition(' ')
        att[k] = v != '0'
except Exception:
    pass
anc, p = set(), os.getpid()
for _ in range(12):
    try:
        p = int(open('/proc/%d/stat' % p).read().rsplit(')', 1)[1].split()[1])
    except Exception:
        break
    if p <= 1: break
    anc.add(p)
self_pid = 0
for a in sorted(anc, reverse=True):
    try:
        if re.fullmatch(r'claude|\d+\.\d+\.\d+', open('/proc/%d/comm' % a).read().strip()):
            self_pid = a; break
    except Exception:
        pass
self_tmux = ''
if os.environ.get('TMUX'):
    try:
        self_tmux = subprocess.run(['tmux', 'display-message', '-p', '-t', os.environ.get('TMUX_PANE', ''), '#S'],
            capture_output=True, text=True, timeout=3).stdout.strip()
    except Exception:
        pass
def parent(pid):
    try:
        return int(open('/proc/%d/stat' % pid).read().rsplit(')', 1)[1].split()[1])
    except Exception:
        return 0
hosts = set()
try:
    r = subprocess.run(['tmux', 'list-clients', '-F', '#{client_pid}'], capture_output=True, text=True, timeout=3)
    for line in r.stdout.split():
        q = parent(int(line))
        for _ in range(12):
            if q <= 1: break
            hosts.add(q); q = parent(q)
except Exception:
    pass
peers = {}
def alive(pid):
    try:
        os.kill(pid, 0); return True
    except Exception:
        return False
def tail_meta(path):
    title, prompt = '', ''
    try:
        with open(path, 'rb') as f:
            f.seek(0, 2); size = f.tell(); f.seek(max(0, size - 600000))
            for raw in f.read().splitlines():
                if b'"ai-title"' in raw or b'"custom-title"' in raw:
                    try:
                        o = json.loads(raw); title = o.get('customTitle') or o.get('aiTitle') or title
                    except Exception: pass
                elif b'"last-prompt"' in raw:
                    try: prompt = json.loads(raw).get('lastPrompt') or prompt
                    except Exception: pass
    except Exception: pass
    return title, prompt
def jsonl_for(cwd, sid):
    return os.path.join(H, 'projects', re.sub(r'[^A-Za-z0-9]', '-', cwd), sid + '.jsonl')
# o que a sessão está fazendo (mesma regra da barra do tmux, bin/sidebar.py)
import datetime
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
    subs = glob.glob(os.path.join(path[:-6], 'subagents', '*.jsonl'))
    try: mt = [os.path.getmtime(path)] + [os.path.getmtime(x) for x in subs]
    except Exception: return '', 0, 0
    doing, at = last_action(path)
    if doing.startswith('◇') and subs:
        inner, sat = last_action(max(subs, key=os.path.getmtime), 120000)
        if inner and not inner.startswith('✻'): doing, at = doing + ' › ' + inner, max(at, sat)
    return doing, at, int(max(mt) * 1000)
# O Claude Code pode rodar a conversa num motor em segundo plano (kind "bg"),
# filho do processo da janela: as duas entradas do registro são a MESMA
# conversa. Vira um cartão só: conversa e status do motor, janela/tmux/tty do
# processo de cima. O motor nunca aparece sozinho (fechar ele mata a conversa).
raw = {}
for f in glob.glob(os.path.join(H, 'sessions', '*.json')):
    try: d = json.load(open(f))
    except Exception: continue
    pid = d.get('pid')
    if pid and alive(pid): raw[pid] = d
hosted = {}
for epid in raw:
    q = parent(epid)
    for _ in range(12):
        if q <= 1: break
        if q in raw:
            hosted[epid] = q; break
        q = parent(q)
windows = set(hosted.values())
by = {}
for epid, d in raw.items():
    if epid in windows: continue
    pid = hosted.get(epid, epid)
    wd = raw[pid]
    sid = d.get('sessionId', ''); cwd = d.get('cwd') or wd.get('cwd', '')
    try: tty = os.readlink('/proc/%d/fd/0' % pid).replace('/dev/', '')
    except Exception: tty = ''
    me = pid in anc or epid in anc or sid == self_id
    d = dict(d, tmux=wd.get('tmux'))
    try:
        ask = json.load(open(os.path.expanduser('~/.local/state/cs/asking/%s.json' % sid))).get('what', '')
    except Exception:
        ask = ''
    s = dict(id=sid, pid=pid, name=d.get('name', ''), title='', prompt='', cwd=cwd,
        status='busy' if d.get('status') in ('busy', 'shell') else 'idle',
        updatedAt=d.get('updatedAt') or d.get('startedAt') or 0,
        tmux=(d.get('tmux') or '').split(':')[0], tty=tty, isSelf=me, copies=1,
        startedAt=d.get('startedAt') or 0, asking=ask)
    peers.setdefault(sid, []).append(dict(pid=pid, tmux=s['tmux'], tty=tty, startedAt=s['startedAt'], isMe=pid in anc, isHost=pid in hosts,
        status=s['status'], attached=bool(s['tmux']) and att.get(s['tmux'], True)))
    old = by.get(sid)
    if old:
        s['copies'] = old['copies'] + 1
        rank = lambda x: (x['isSelf'], bool(x['tmux']), x['updatedAt'])
        keep_new = rank(s) >= rank(old)
        if not keep_new:
            old['copies'] = s['copies']; s = old
        s['isSelf'] = s['isSelf'] or old['isSelf']
    by[sid] = s
out = list(by.values())
# comandos do Bash ainda rodando (shells do snapshot) abaixo de cada processo
kids = {}
for dd in os.listdir('/proc'):
    if not dd.isdigit(): continue
    try:
        if b'shell-snapshots/snapshot-' not in open('/proc/%s/cmdline' % dd, 'rb').read(600): continue
    except Exception: continue
    q = parent(int(dd))
    for _ in range(4):
        if q <= 1: break
        kids[q] = kids.get(q, 0) + 1; q = parent(q)
for s in out:
    if s['isSelf']: self_pid = s['pid']  # a janela desta conversa
keep = []
for s in out:
    s['peers'] = peers.get(s['id'], [])
    s['title'], s['prompt'] = tail_meta(jsonl_for(s['cwd'], s['id']))
    s['doing'], s['doingAt'], s['activeAt'] = activity(jsonl_for(s['cwd'], s['id']))
    # a conversa respondeu, mas subagentes ou comandos seguem em segundo plano: não terminou
    if s['status'] == 'idle':
        jp = jsonl_for(s['cwd'], s['id'])
        live = sum(1 for x in glob.glob(os.path.join(jp[:-6], 'subagents', '*.jsonl'))
                   if time.time() - os.path.getmtime(x) < 120)
        if live or any(kids.get(p['pid']) for p in s['peers']):
            s['status'] = 'busy'
    s['isEmpty'] = not s['title'] and not s['prompt']
    # sessão vazia em segundo plano, ociosa e sem ninguém olhando há 10 min: encerra
    if (reap and s['isEmpty'] and s['tmux'] and not s['isSelf'] and s['status'] == 'idle'
            and not att.get(s['tmux'], True) and now_ms - max(s['startedAt'], s['updatedAt']) >= EMPTY_MS):
        try:
            subprocess.run(['tmux', 'kill-session', '-t', '=' + s['tmux']], timeout=3)
            continue
        except Exception:
            pass
    keep.append(s)
out = keep
n = 0
# a pasta do projeto é o cwd com tudo que não é letra ou número trocado por '-':
# o prefixo dela já separa as candidatas; o cwd gravado no histórico confirma
enc = re.sub(r'[^A-Za-z0-9]', '-', ctx) if ctx != '/' else ''
for p in sorted(glob.glob(os.path.join(H, 'projects', enc + '*', '*.jsonl')), key=os.path.getmtime, reverse=True):
    sid = os.path.basename(p)[:-6]
    if sid in by or os.path.getsize(p) < 2000: continue
    cwd = ''
    with open(p, 'rb') as f:
        for raw in f.read(200000).splitlines():
            m = re.search(rb'"cwd":"([^"]+)"', raw)
            if m:
                cwd = m.group(1).decode(); break
    if not in_ctx(cwd): continue
    title, prompt = tail_meta(p)
    if not title and not prompt: continue
    out.append(dict(id=sid, pid=0, name='', title=title, prompt=prompt, cwd=cwd, status='closed',
        updatedAt=int(os.path.getmtime(p) * 1000), tmux='', tty='', isSelf=False, copies=0, startedAt=0, isEmpty=False, peers=[], asking='',
        doing='', doingAt=0, activeAt=0))
    n += 1
    if n >= 6: break
# o motor em segundo plano não herda TMUX/TMUX_PANE: o tmux da janela vem do registro
if not self_tmux:
    self_tmux = next((s['tmux'] for s in out if s['isSelf'] and s['tmux']), '')
self_client = ''
if self_tmux:
    try:
        self_client = subprocess.run(['tmux', 'list-clients', '-t', '=' + self_tmux, '-F', '#{client_name}'],
            capture_output=True, text=True, timeout=3).stdout.split('\n')[0].strip()
    except Exception:
        pass
has_sidebar = False
if self_tmux:
    try:
        has_sidebar = bool(subprocess.run(['tmux', 'show-options', '-t', '=' + self_tmux + ':', '-v', '@cs-sidebar'],
            capture_output=True, text=True, timeout=3).stdout.strip())
    except Exception:
        pass
print(json.dumps(dict(inTmux=bool(os.environ.get('TMUX')) or bool(self_tmux), selfPid=self_pid, selfTmux=self_tmux,
    selfClient=self_client, hasSidebar=has_sidebar, list=out)))
`

// pasta em que esta janela abriu o Claude (session.start); define as recentes
let ctxDir = ''

function inCtx(dir: string) {
  const c = ctxDir.replace(/\/+$/, '')
  return c === '' || dir === c || dir.startsWith(`${c}/`)
}

// Esta sessão passou a esperar você (ou deixou de esperar). Grava a marca que a
// barra do tmux e as outras janelas leem e, se ninguém está olhando para ela
// (no tmux: nenhuma tela dela com o terminal em foco), manda a notificação do
// sistema. argv: id, o que espera ('' = parou de esperar), título.
const ASK = String.raw`
import json, os, re, sys, subprocess, time, shutil
sid, what, title = sys.argv[1], sys.argv[2], sys.argv[3]
win = sys.argv[4] if len(sys.argv) > 4 else ''  # sessão do tmux da janela (o motor não tem TMUX)
d = os.path.expanduser('~/.local/state/cs/asking')
os.makedirs(d, exist_ok=True)
p = os.path.join(d, sid + '.json')
if not what:
    try: os.remove(p)
    except OSError: pass
    sys.exit(0)
with open(p + '.tmp', 'w') as f:
    json.dump(dict(what=what, at=int(time.time() * 1000)), f)
os.replace(p + '.tmp', p)
words = {'permission prompt': 'pedindo permissão', 'input needed': 'esperando sua resposta',
         'dialog open': 'com uma pergunta aberta', 'goal proposal': 'propondo um objetivo',
         'sandbox request': 'pedindo acesso'}
pane = os.environ.get('TMUX_PANE')
if win or (pane and os.environ.get('TMUX')):
    try:
        sess = win or subprocess.run(['tmux', 'display-message', '-p', '-t', pane, '#S'], capture_output=True, text=True, timeout=3).stdout.strip()
        flags = subprocess.run(['tmux', 'list-clients', '-t', '=' + sess, '-F', '#{client_flags}'], capture_output=True, text=True, timeout=3).stdout
        if 'focused' in flags:
            sys.exit(0)
    except Exception:
        pass
body = '%s · %s' % (title or 'sessão', words.get(what, 'pedindo algo'))
clean = ''.join(ch for ch in body if ch >= ' ')
# 1) pelo terminal de cada tela do tmux: a sequência OSC 9 vira notificação do
#    sistema onde você está sentado (iTerm2, WezTerm, kitty, Ghostty…), até por ssh
sent = False
OSC = re.compile(r'iTerm|WezTerm|kitty|ghostty|foot|rio|konsole|contour|Windows', re.I)
try:
    out = subprocess.run(['tmux', 'list-clients', '-F', '#{client_tty}\t#{client_termtype}'],
                         capture_output=True, text=True, timeout=3).stdout
    for line in out.splitlines():
        tty, _, kind = line.partition('\t')
        if tty and OSC.search(kind):
            with open(tty, 'w') as f:
                f.write('\033]9;Claude Code · %s\007' % clean)
            sent = True
except Exception:
    pass
# 2) sem terminal que entenda: a notificação do desktop desta máquina
if not sent:
    try:
        if shutil.which('notify-send'):
            subprocess.run(['notify-send', '-a', 'Claude Code', '-i', 'dialog-question', 'Claude Code', clean],
                           timeout=5, capture_output=True)
        elif shutil.which('osascript'):
            subprocess.run(['osascript', '-e', 'display notification %s with title "Claude Code"' % json.dumps(clean)],
                           timeout=5, capture_output=True)
    except Exception:
        pass
`

async function markAsking($: any, what: string) {
  const id: string = await $.session.id()
  const me = (await read($, sessions)).find(s => s.isSelf)
  const title = oneLine(me?.title || me?.prompt || '').slice(0, 60)
  await $.process.run(['python3', '-I', '-c', ASK, id, what, title, me?.tmux ?? ''], { timeoutMs: 10000 })
}

// cliente do tmux desta janela: o motor em segundo plano não tem cliente "atual"
let selfClient = ''
async function clientArg($: any): Promise<string[]> {
  return selfClient ? ['-c', selfClient] : []
}

async function scan($: any, reap = false): Promise<Scan> {
  const selfId: string = await $.session.id()
  const r = await $.process.run(['python3', '-I', '-c', SCAN, selfId, reap ? 'reap' : '', ctxDir], { timeoutMs: 10000 })
  if (r.exitCode !== 0) throw new Error(r.stderr.slice(-200))
  return JSON.parse(r.stdout)
}

// status de cada sessão no ciclo anterior, para avisar quando uma termina
let prevStatus: Record<string, string> | null = null
let prevAsking: Record<string, string> = {}
// o que esta sessão espera agora ('' = nada)
let myWait = ''
// já tentou pôr a barra do tmux nesta sessão (criada fora do cs, sem barra)
let adopted = false

async function refresh($: any) {
  try {
    const got = await scan($, true)
    // terminou de trabalhar sem ninguém olhando: toast. Com a barra do tmux quem
    // avisa é ela (uma vez por tela), então aqui não.
    if (prevStatus && !got.hasSidebar) {
      for (const s of got.list) {
        const seen = s.peers.some(p => p.attached && p.tmux !== '')
        const name = fit(oneLine(s.title || s.prompt || s.id.slice(0, 8)), 50)
        if (s.asking && !prevAsking[s.id] && !s.isSelf && s.id in prevStatus)
          $.ui.toast(`? ${name} está ${askWord(s.asking)} · /sessoes para ir`)
        else if (prevStatus[s.id] === 'busy' && s.status === 'idle' && !s.isSelf && !seen && !s.asking)
          $.ui.toast(`✓ ${name} terminou · /sessoes para ir`)
      }
    }
    prevStatus = Object.fromEntries(got.list.map(s => [s.id, s.status]))
    prevAsking = Object.fromEntries(got.list.map(s => [s.id, s.asking]))
    const order = { busy: 0, idle: 1, closed: 2 }
    got.list.sort(
      (a, b) =>
        Number(b.isSelf) - Number(a.isSelf) || order[a.status] - order[b.status] || b.updatedAt - a.updatedAt,
    )
    await update($, sessions, () => got.list)
    await update($, inTmux, () => got.inTmux)
    selfClient = got.selfClient ?? ''
    await lookOnce($, got.inTmux)
    // sessão cc-* que não nasceu pelo cs (outra ferramenta, script): sem a barra do
    // tmux, o painel daqui aparecia do lado direito. Põe a barra, uma vez.
    if (got.inTmux && !got.hasSidebar && /^cc-/.test(got.selfTmux) && !adopted) {
      adopted = true
      await ensureSidebar($)
    }
    await update($, sidebar, () => got.hasSidebar)
    if (got.hasSidebar) await $.ui.close({ id: PANE })
    await update($, error, () => '')
  } catch {
    await update($, error, () => 'Não consegui ler as sessões (python3 no PATH?)')
  }
}

// Abriu uma conversa que já está viva em outro processo (--continue, --resume
// repetido)? Só logo depois de abrir, nunca num reload do mod:
// - cópia antiga trabalhando: esta cede, vai para ela e se encerra;
// - cópia antiga parada no tmux, sem ninguém olhando: esta fica (leu o histórico
//   inteiro, é a mais atual) e encerra a antiga;
// - cópia antiga num terminal comum ou sendo vista: só avisa.
async function guard($: any) {
  let got: Scan
  try {
    got = await scan($)
  } catch {
    return
  }
  const selfId: string = await $.session.id()
  const now: number = await $.clock.now()
  const mine = got.list.find(s => s.id === selfId && s.status !== 'closed')
  if (!mine || !got.selfPid) return
  const me = mine.peers.find(p => p.pid === got.selfPid)
  const myStart = me?.startedAt || now
  if (now - myStart > 60000) return
  const older = mine.peers.filter(p => p.pid !== got.selfPid && (p.startedAt || 0) < myStart)
  if (older.length === 0) return

  const working = older.find(p => p.status === 'busy' && p.tmux)
  if (working) {
    if (got.inTmux && got.selfTmux) {
      $.ui.toast(`Esta conversa está trabalhando em ${working.tmux}: indo para lá`)
      await $.process.run(['tmux', 'switch-client', ...(got.selfClient ? ['-c', got.selfClient] : []), '-t', `=${working.tmux}`])
      await $.process.run(['tmux', 'kill-session', '-t', `=${got.selfTmux}`])
      return
    }
    // num terminal comum, fechar esta janela some com a sua tela: só avisa
    $.ui.toast(`Esta conversa já está trabalhando em ${working.tmux}: vá por lá pelo painel e feche esta com /exit`)
    return
  }
  for (const p of older) {
    if (p.tmux && !p.attached && !p.isHost && p.status !== 'busy') {
      await $.process.run(['tmux', 'kill-session', '-t', `=${p.tmux}`])
      $.ui.toast(`Fechei a cópia antiga desta conversa (${p.tmux})`)
    } else {
      $.ui.toast(`Esta conversa também está aberta no ${p.tmux || p.tty || 'outro terminal'}: feche uma das duas`)
    }
  }
}

// Visual do tmux para o fluxo de sessões: mouse para o painel, sem a barra
// verde, e fechar uma sessão leva a tela para outra em vez de sair do terminal.
// Instala (ou atualiza) a barra lateral e o comando cs que vêm em bin/ do mod.
// Em outra máquina, basta instalar o mod: a primeira abertura do Claude põe tudo.
async function installBin($: any) {
  try {
    const env = await $.process.hookEnv()
    const root = env.CLAUDE_PLUGIN_ROOT
    if (!root) return
    const r = await $.process.run(['python3', '-I', `${root}/bin/install.py`], { timeoutMs: 15000 })
    for (const line of r.stdout.split('\n').filter(Boolean)) $.ui.toast(`Sessões: ${line}`)
  } catch {
    // sem python3 ou sem a pasta do mod: o painel de dentro do Claude segue funcionando
  }
}

// põe a barra lateral (~/.local/share/cs/sidebar.py) nas sessões cc-* sem ela
async function ensureSidebar($: any) {
  const code =
    "import os,runpy,sys;p=os.path.expanduser('~/.local/share/cs/sidebar.py');" +
    "sys.argv=[p,'ensure'];os.path.exists(p) and runpy.run_path(p,run_name='__main__')"
  await $.process.run(['python3', '-I', '-c', code], { timeoutMs: 10000 })
}

async function tmuxLook($: any) {
  for (const [k, v] of [['mouse', 'on'], ['status', 'off'], ['detach-on-destroy', 'off']]) {
    await $.process.run(['tmux', 'set-option', '-g', k, v])
  }
}

// anda um quadro do spinner só enquanto alguma sessão trabalha
async function spin($: any) {
  const list = await read($, sessions)
  if (list.some((s: Sess) => s.status === 'busy')) await update($, frame, n => (n + 1) % SPIN.length)
}

let looked = false
async function lookOnce($: any, isInTmux: boolean) {
  if (looked || !isInTmux) return
  looked = true
  await tmuxLook($)
}

async function hasTmux($: any) {
  try {
    return (await $.process.run(['tmux', '-V'])).exitCode === 0
  } catch {
    return false
  }
}

function ago(ms: number, now: number) {
  const s = Math.max(0, Math.floor((now - ms) / 1000))
  if (s < 60) return 'agora'
  if (s < 3600) return `${Math.floor(s / 60)}m`
  if (s < 86400) return `${Math.floor(s / 3600)}h`
  return `${Math.floor(s / 86400)}d`
}

const ASK_WORDS: Record<string, string> = {
  'permission prompt': 'pedindo permissão',
  'input needed': 'esperando sua resposta',
  'dialog open': 'com uma pergunta aberta',
  'goal proposal': 'propondo um objetivo',
  'sandbox request': 'pedindo acesso',
}
function askWord(what: string) {
  return ASK_WORDS[what] ?? 'pedindo algo'
}

// `claude`, ou o binário da versão (`2.1.334`) nas sessões de fundo que o
// próprio Claude Code hospeda
function isClaude(comm: string) {
  const c = comm.trim()
  return c === 'claude' || /^\d+\.\d+\.\d+$/.test(c)
}

function home(p: string) {
  return p.replace(/^\/home\/[^/]+/, '~')
}

function oneLine(t: string) {
  return t.replace(/\s+/g, ' ').trim()
}

function fit(t: string, n: number) {
  return t.length <= n ? t : `${t.slice(0, Math.max(1, n - 1))}…`
}

export const register: Register = on => {
  let cwd = '/'
  // uma ação por vez: um clique duplo não pode retomar a mesma sessão duas vezes
  let acting = false

  on('session.start', async ($, e, next) => {
    cwd = e.cwd
    ctxDir = e.cwd
    prevStatus = null
    prevAsking = {}
    await $.command.register({ name: 'sessoes', description: 'Painel com todas as sessões do Claude Code da máquina' })
    void installBin($)
    // com a barra lateral do tmux (cs), o painel de dentro do Claude não abre
    await refresh($)
    if (!(await read($, sidebar))) void $.ui.open({ id: PANE, title: TITLE, columns: SIDE, backgroundColor: 'transparent' })
    $.clock.every(4000, () => refresh($))
    $.clock.every(140, () => spin($))
    $.clock.after(2500, () => guard($))
    return next(e)
  })

  on('session.state', async ($, e, next) => {
    const what = e.status === 'waiting' ? (e.waitingFor ?? 'input needed') : ''
    if (what !== myWait) {
      myWait = what
      // em ordem: "pediu" e "respondeu" em seguida não podem deixar a marca para trás
      await markAsking($, what)
    }
    return next(e)
  })

  on('command.run', { command: 'sessoes' }, async $ => {
    await refresh($)
    await $.ui.open({ id: PANE, title: TITLE, focus: true, columns: SIDE, backgroundColor: 'transparent' })
    return { text: 'Painel de sessões aberto.' }
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Text, Button } = $.ui.resolve(e)
    const list = await read($, sessions)
    const tmuxHere = await read($, inTmux)
    const err = await read($, error)
    const armedId = await read($, armed)
    const lastMsg = await read($, last)
    const tick = await read($, frame)
    const focused = e.props?.isFocused === true
    const now = await $.clock.now()
    const width = Math.max(24, (e.props?.bodyColumns ?? 48) - 2)
    const inner = width - 4

    // nesta pasta (cards) primeiro; as de outras pastas numa linha cada
    const live = list.filter(s => s.status !== 'closed')
    const here = live.filter(s => s.isSelf || inCtx(s.cwd))
    const away = live.filter(s => !here.includes(s))
    const closed = list.filter(s => s.status === 'closed')
    const all = [...here, ...closed, ...away]
    const pickedId = await read($, picked)
    const cur = all.find(s => s.id === pickedId) ?? all.find(s => !s.isSelf) ?? all[0]
    const idx = cur ? all.indexOf(cur) : -1

    const busy = live.filter(s => s.status === 'busy').length
    const idle = live.length - busy

    // ── ações ────────────────────────────────────────────────────────────
    const say = (m: string) => update($, last, () => m)

    const act = (fn: () => Promise<unknown>) => async () => {
      if (acting) return
      acting = true
      try {
        await fn()
      } catch (x) {
        const msg = String((x as Error)?.message ?? x).slice(0, 120)
        await say(`✗ ${msg}`)
      } finally {
        acting = false
      }
      await update($, armed, () => '')
      await refresh($)
    }

    // Dentro do tmux, troca o cliente de sessão (instantâneo, sem aninhar).
    // Fora dele, entrega o terminal ao tmux attach; ctrl+b d volta.
    const enter = async (name: string) => {
      if (tmuxHere) {
        await say(`→ ${name}`)
        const r = await $.process.run(['tmux', 'switch-client', ...(await clientArg($)), '-t', name])
        if (r.exitCode !== 0) throw new Error(r.stderr.trim() || 'tmux switch-client falhou')
        return
      }
      await say(`→ entrando em ${name}  (ctrl+b d volta)`)
      const r = await $.process.run(['tmux', 'attach-session', '-t', name], { terminal: true })
      await say(r.exitCode === 0 ? `✓ voltou de ${name}, que segue rodando` : `✗ tmux attach saiu com ${r.exitCode}`)
    }
    // Retoma com nome fixo por sessão: o tmux recusa um segundo new-session com o
    // mesmo nome, então dois cliques (ou duas janelas) caem na mesma sessão.
    const resume = async (s: Sess) => {
      const name = `cc-${s.id.slice(0, 8)}`
      if ((await $.process.run(['tmux', 'has-session', '-t', `=${name}`])).exitCode === 0) return enter(name)
      const other = await $.process.run(['pgrep', '-f', '--', `--resume ${s.id}`])
      if (other.exitCode === 0) throw new Error('essa sessão já está sendo aberta em outro lugar; espere uns segundos')
      const r = await $.process.run(['tmux', 'new-session', '-d', '-s', name, '-c', s.cwd || cwd, 'claude', '--resume', s.id])
      if (r.exitCode !== 0 && !/duplicate session/.test(r.stderr)) throw new Error(r.stderr.trim() || 'tmux new-session falhou')
      await tmuxLook($)
      await ensureSidebar($)
      return enter(name)
    }
    const spawn = async (dir: string, args: string[]) => {
      const name = `cc-${Math.floor((await $.clock.now()) / 1000)}`
      const r = await $.process.run(['tmux', 'new-session', '-d', '-s', name, '-c', dir || cwd, 'claude', ...args])
      if (r.exitCode !== 0) throw new Error(r.stderr.trim() || 'tmux new-session falhou')
      await tmuxLook($)
      await ensureSidebar($)
      return name
    }
    // Sessão de terminal comum: encerra o processo de lá (o histórico já está
    // salvo), espera sair e retoma a mesma sessão no tmux.
    const bringHere = async (s: Sess) => {
      const me = s.peers.find(p => p.pid === s.pid)
      if (me?.isHost) {
        const inTmux = s.peers.find(p => p.tmux)
        if (inTmux) return enter(inTmux.tmux)
        throw new Error(`${s.tty || 'essa janela'} segura sua tela: feche lá com /exit`)
      }
      const comm = await $.process.run(['ps', '-o', 'comm=', '-p', String(s.pid)])
      if (!isClaude(comm.stdout)) throw new Error('o processo da sessão já não existe')
      await say(`→ trazendo do ${s.tty || 'outro terminal'}…`)
      await $.process.run(['kill', '-TERM', String(s.pid)])
      for (let i = 0; i < 20; i++) {
        await $.clock.sleep(250)
        if ((await $.process.run(['kill', '-0', String(s.pid)])).exitCode !== 0) break
        if (i === 19) await $.process.run(['kill', '-KILL', String(s.pid)])
      }
      await resume(s)
    }

    const go = (s: Sess | undefined) => async () => {
      if (!s) return
      await update($, picked, () => s.id)
      if (s.isSelf) return say('você já está nesta sessão')
      const isTerminal = !s.tmux && s.status !== 'closed'
      if (isTerminal && s.status === 'busy' && armedId !== `move:${s.id}`) {
        await update($, armed, () => `move:${s.id}`)
        return
      }
      return act(async () => {
        if (!(await hasTmux($))) throw new Error('instale o tmux: sudo apt install tmux')
        // olha de novo: a sessão pode ter mudado desde o último retrato
        const fresh = (await scan($)).list.find(x => x.id === s.id)
        if (fresh?.isSelf) return say('você já está nesta sessão')
        if (fresh && fresh.status !== 'closed') {
          if (fresh.tmux) return enter(fresh.tmux)
          return bringHere(fresh)
        }
        return resume(s)
      })()
    }
    const create = act(async () => {
      if (!(await hasTmux($))) throw new Error('instale o tmux: sudo apt install tmux')
      await enter(await spawn(cwd, []))
    })
    const killOf = (s: Sess | undefined) => async () => {
      if (!s || s.isSelf) return say('não encerro a sessão desta janela')
      if (s.status === 'closed') return
      if (armedId !== s.id) return Promise.all([update($, armed, () => s.id), update($, picked, () => s.id)])
      const host = s.peers.find(p => p.isHost)
      return act(async () => {
        if (host) {
          // um claude comum que abriu o tmux dentro dele: a janela sai do tmux e
          // volta para ele; aí ele é encerrado e a janela cai no shell
          const ps = await $.process.run(['ps', '-o', 'comm=', '-p', String(host.pid)])
          if (!isClaude(ps.stdout)) throw new Error('o processo já não existe')
          if (host.tty) {
            await $.process.run(['tmux', 'detach-client', '-t', `/dev/${host.tty}`])
            await $.clock.sleep(400)
          }
          await $.process.run(['kill', '-TERM', String(host.pid)])
          let gone = false
          for (let i = 0; i < 16 && !gone; i++) {
            await $.clock.sleep(250)
            gone = (await $.process.run(['kill', '-0', String(host.pid)])).exitCode !== 0
          }
          if (!gone) throw new Error(`não fechou: pid ${host.pid} ignorou o pedido`)
          return say(`✓ fechada; ${host.tty || 'a janela'} voltou ao shell`)
        }
        if (s.tmux) {
          await $.process.run(['tmux', 'kill-session', '-t', `=${s.tmux}`])
        } else {
          // terminal comum: encerra o claude de lá; o terminal volta ao shell
          const ps = await $.process.run(['ps', '-o', 'comm=', '-p', String(s.pid)])
          if (!isClaude(ps.stdout)) throw new Error('o processo já não existe')
          await $.process.run(['kill', '-TERM', String(s.pid)])
          let gone = false
          for (let i = 0; i < 12 && !gone; i++) {
            await $.clock.sleep(250)
            gone = (await $.process.run(['kill', '-0', String(s.pid)])).exitCode !== 0
          }
          if (!gone) throw new Error(`não fechou: pid ${s.pid} ignorou o pedido`)
        }
        await say(`✓ ${fit(oneLine(s.title || s.id.slice(0, 8)), 40)} encerrada`)
      })()
    }
    const kill = () => killOf(cur)()
    const canKill = (s: Sess) => !s.isSelf && s.status !== 'closed'
    const move = (d: number) => () => {
      const nxt = all[Math.max(0, Math.min(all.length - 1, idx + d))]
      return Promise.all([update($, picked, () => nxt?.id ?? ''), update($, armed, () => '')])
    }

    // ── peças ────────────────────────────────────────────────────────────
    const spinner = SPIN[tick % SPIN.length]
    const blink = tick % 6 < 3
    const look = (s: Sess) =>
      s.asking !== '' && !s.isSelf
        ? { icon: '?', color: 'warning', word: askWord(s.asking) }
        : s.status === 'busy'
        ? { icon: spinner, color: 'claude', word: 'trabalhando' }
        : s.status === 'idle'
          ? { icon: '●', color: s.isSelf ? 'claude' : 'success', word: s.isSelf ? 'aqui' : 'esperando' }
          : { icon: '○', color: 'inactive', word: '' }
    const where = (s: Sess) =>
      s.isSelf ? '' : s.peers.some(p => p.isHost) ? `janela ${s.peers.find(p => p.isHost)?.tty ?? ''}` : s.tmux ? s.tmux.replace(/^cc-/, '') : s.tty

    // brilho correndo pela palavra, como o "pensando" do Claude
    const Shimmer = (word: string, rest: string) => {
      const pos = (tick % (word.length + 8)) - 4
      return (
        <Text>
          {[...word].map((ch, i) => (
            <Text key={`sh-${i}`} color={Math.abs(i - pos) === 0 ? 'warning' : 'claude'} bold={Math.abs(i - pos) <= 1}>
              {ch}
            </Text>
          ))}
          <Text color="claude" dimColor>
            {rest}
          </Text>
        </Text>
      )
    }

    // A borda é só da sessão em que você está; a seleção (teclado) só aparece
    // com o painel em foco, como um ❯ discreto.
    const Card = (s: Sess) => {
      const l = look(s)
      const marked = focused && s.id === cur?.id
      const age = ago(s.updatedAt, now)
      const room = inner - age.length - 3
      const title = fit(oneLine(s.title || s.name || s.id.slice(0, 8)), room - 2)
      const meta = [l.word, where(s), home(s.cwd).split('/').slice(-2).join('/')].filter(Boolean).join(' · ')
      return (
        <Box
          key={`card-${s.id}`}
          flexDirection="column"
          borderStyle={s.isSelf ? 'round' : undefined}
          borderColor="claude"
          paddingX={1}
          marginX={s.isSelf ? 0 : 1}
          width={s.isSelf ? width : width - 2}
        >
          <Box justifyContent="space-between">
            <Button key={`card-${s.id}`} onPress={go(s)} plain>
              <Text color={marked ? 'claude' : l.color} bold={l.icon === '?' && blink}>
                {marked ? '❯' : l.icon}{' '}
              </Text>
              <Text bold={s.isSelf || marked} color={s.isSelf || marked ? 'text' : undefined}>
                {title}
              </Text>
            </Button>
            <Box columnGap={1}>
              <Text color="subtle">{age}</Text>
              {canKill(s) && (
                <Button key={`x-${s.id}`} onPress={killOf(s)} plain>
                  <Text color={armedId === s.id ? 'error' : 'subtle'} bold={armedId === s.id}>
                    ×
                  </Text>
                </Button>
              )}
            </Box>
          </Box>
          <Button key={`meta-${s.id}`} onPress={go(s)} plain>
            <Text color="subtle">{'  '}</Text>
            {s.status === 'busy' ? (
              Shimmer(l.word, fit(meta, inner - 2).slice(l.word.length))
            ) : (
              <Text color={l.color} dimColor>
                {fit(meta, inner - 2)}
              </Text>
            )}
          </Button>
          {s.status === 'busy' && s.doing !== '' && !s.asking && (
            <Text color="inactive">
              {'  '}
              {fit(oneLine(s.doing), inner - 2)}
            </Text>
          )}
          {s.status === 'busy' && s.activeAt > 0 && now - s.activeAt >= QUIET_MS && (
            <Text color="warning" bold>
              {'  '}⚠ sem atividade há {ago(s.activeAt, now)}
            </Text>
          )}
          {s.prompt !== '' && (s.status !== 'busy' || s.doing === '' || s.asking !== '') && (
            <Button key={`prompt-${s.id}`} onPress={go(s)} plain>
              <Text color="inactive" italic>
                {'  '}
                {fit(oneLine(s.prompt), inner - 2)}
              </Text>
            </Button>
          )}
          {s.isEmpty && s.tmux !== '' && !s.isSelf && (
            <Text color="inactive" italic>
              {'  '}vazia · fecha sozinha em 10 min
            </Text>
          )}
          {s.copies > 1 && <Text color="warning">{'  '}⚠ aberta {s.copies}× ao mesmo tempo</Text>}
          {armedId === `move:${s.id}` && (
            <Text color="warning">{'  '}trabalhando: clique de novo para trazer</Text>
          )}
          {armedId === s.id && <Text color="error">{'  '}× de novo encerra</Text>}
        </Box>
      )
    }

    const Row = (s: Sess) => {
      const marked = focused && s.id === cur?.id
      const l = look(s)
      const age = ago(s.updatedAt, now)
      const dir = s.status === 'closed' ? '' : ` · ${fit(home(s.cwd).split('/').pop() || '/', Math.max(6, Math.floor(inner / 3)))}`
      const title = fit(oneLine(s.title || s.prompt || s.id.slice(0, 8)), width - age.length - 9 - dir.length)
      return (
        <Box key={`row-${s.id}`} justifyContent="space-between" width={width - 2} marginX={1} paddingX={1}>
          <Button key={`row-${s.id}`} onPress={go(s)} plain>
            <Text color={marked ? 'claude' : s.status === 'closed' ? 'inactive' : l.color}>{marked ? '❯' : l.icon} </Text>
            <Text color={marked ? 'text' : 'inactive'}>{title}</Text>
            {dir !== '' && <Text color="subtle">{dir}</Text>}
          </Button>
          <Box columnGap={1}>
            <Text color="subtle">{age}</Text>
            {canKill(s) && (
              <Button key={`x-${s.id}`} onPress={killOf(s)} plain>
                <Text color={armedId === s.id ? 'error' : 'subtle'} bold={armedId === s.id}>
                  ×
                </Text>
              </Button>
            )}
          </Box>
        </Box>
      )
    }

    const Section = (label: string) => (
      <Box marginTop={1} paddingX={2}>
        <Text color="subtle">{label}</Text>
      </Box>
    )

    const Key = (k: string, label: string, hotkey: string, fn: () => unknown) => (
      <Button key={`key-${hotkey}`} hotkey={hotkey} onPress={fn} plain>
        <Text color="subtle">{k}</Text>
        <Text color="inactive"> {label}</Text>
      </Button>
    )

    // ── tela ─────────────────────────────────────────────────────────────
    const isError = lastMsg.startsWith('✗')
    return (
      <Box flexDirection="column">
        <Box justifyContent="space-between" paddingX={1} width={width}>
          <Text>
            <Text color="claude">{busy > 0 ? spinner : '✻'} </Text>
            <Text bold>Sessões</Text>
          </Text>
          <Text color="subtle">
            {busy > 0 ? `${busy} trabalhando · ` : ''}
            {idle} abertas
          </Text>
        </Box>

        {err !== '' && (
          <Box paddingX={2} marginTop={1}>
            <Text color="error">{fit(err, width - 4)}</Text>
          </Box>
        )}

        <Box marginTop={1} />
        {here.length === 0 && (
          <Box paddingX={2}>
            <Text color="inactive">nenhuma sessão aberta em {fit(home(ctxDir), width - 28)}</Text>
          </Box>
        )}
        {here.map(Card)}

        {closed.length > 0 && Section(`recentes · ${home(ctxDir).split('/').pop() || '/'}`)}
        {closed.map(Row)}

        {away.length > 0 && Section('outras pastas')}
        {away.map(Row)}

        {(isError || (focused && lastMsg !== '')) && (
          <Box paddingX={2} marginTop={1}>
            <Text color={isError ? 'error' : 'inactive'}>{fit(lastMsg, width - 4)}</Text>
          </Box>
        )}

        <Box marginTop={1} paddingX={2} width={width}>
          {focused ? (
            <Box columnGap={2} flexWrap="wrap">
              {Key('o', 'abrir', 'o', go(cur))}
              {Key('n', 'nova', 'n', create)}
              {Key('x', 'fechar', 'x', kill)}
              {Key('j/k', 'mover', 'j', move(1))}
              {Key('', '', 'k', move(-1))}
              {Key('r', '', 'r', () => refresh($))}
            </Box>
          ) : (
            <Text color="subtle">{tmuxHere ? 'ctrl+x tab · atalhos' : 'abra com cs para trocar sem cobrir a janela'}</Text>
          )}
        </Box>
      </Box>
    )
  })
}
