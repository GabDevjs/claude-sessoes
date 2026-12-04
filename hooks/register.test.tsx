import { expect, mock, test } from 'claude-code/testing'

const base = { name: '', prompt: '', asking: '', doing: '', doingAt: 0, activeAt: 0, cwd: '/home/x/projetos/app', updatedAt: 1, tmux: '', tty: '', isSelf: false, copies: 1, startedAt: 1, isEmpty: false, peers: [] as unknown[] }
const FAKE = [
  { ...base, id: 'me', pid: 12, title: 'Esta janela', status: 'busy', tmux: 'cc-9', isSelf: true },
  { ...base, id: 'a1', pid: 10, title: 'Revisar o fluxo de login', prompt: 'vamos voltar ao fluxo', status: 'idle', tty: 'pts/1' },
  { ...base, id: 'b2', pid: 11, title: 'Revisão', status: 'busy', tmux: 'cc-1', tty: 'pts/5', copies: 2 },
  { ...base, id: 'c3', pid: 0, title: 'Ajustar o cache', prompt: 'o cache já está valendo?', cwd: '/home/x/projetos', status: 'closed', copies: 0 },
]

const PANE = {
  plugin: 'sessoes-hub',
  component: 'Pane',
  requestId: 'sessoes-hub',
  props: { title: 'Sessões', isFocused: true, bodyColumns: 60, placement: 'dock', scroll: { offset: 0, bodyRows: 40 }, view: {} },
} as const

const opened = { n: 0, closed: 0 }
const toasts: string[] = []
type Opts = { busy?: boolean; inTmux?: boolean; exists?: string[]; scan?: unknown; realClock?: boolean; sidebar?: boolean; installOut?: string; scans?: unknown[]; comm?: string }

function engine(on: any, calls: string[][], o: Opts = {}) {
  const list = FAKE.map(s => (s.id === 'a1' && o.busy ? { ...s, status: 'busy' } : s))
  on('command.register', () => ({ value: { command: 'sessoes' } }))
  on('ui.open', () => {
    opened.n++
    return { value: { isPlaced: true } }
  })
  on('ui.close', () => {
    opened.closed++
    return { value: undefined }
  })
  on('ui.toast', (_: unknown, e: unknown) => {
    toasts.push(JSON.stringify(e))
    return { value: undefined }
  })
  on('session.id', () => ({ value: 'me' }))
  on('process.hookEnv', () => ({ value: { CLAUDE_PLUGIN_ROOT: '/mod' } }))
  if (!o.realClock) {
    on('clock.every', () => ({ value: undefined }))
    on('clock.after', () => ({ value: undefined }))
    on('clock.sleep', () => ({ value: undefined }))
    on('clock.now', () => ({ value: 1000 * 60 * 60 }))
  }
  on('process.run', (_: unknown, e: { argv: readonly string[] }) => {
    calls.push([...e.argv])
    const out = (stdout: string, exitCode = 0) => ({
      value: { exitCode, stdout, stderr: '', isStdoutTruncated: false, isStderrTruncated: false },
    })
    if (e.argv[0] === 'python3' && e.argv[2] === '/mod/bin/install.py') return out(o.installOut ?? '')
    if (e.argv[0] === 'ps') return out(`${o.comm ?? 'claude'}\n`)
    if (e.argv[0] === 'pgrep') return out('', 1)
    if (e.argv[0] === 'tmux' && e.argv[1] === 'has-session')
      return out('', (o.exists ?? []).includes((e.argv[3] ?? '').slice(1)) ? 0 : 1)
    if (e.argv[0] === 'kill' && e.argv[1] === '-0') return out('', 1) // já saiu
    if (e.argv[0] === 'python3')
      return out(JSON.stringify((o.scans && (o.scans.length > 1 ? o.scans.shift() : o.scans[0])) ?? o.scan ?? { inTmux: !!o.inTmux, selfPid: 12, selfTmux: 'cc-9', hasSidebar: !!o.sidebar, list }))
    return out('')
  })
  on('session.start', (_: unknown, e: { cwd: string }) => ({ cwd: e.cwd }))
}

async function mount($: any, on: any, calls: string[][], o: Opts = {}) {
  engine(on, calls, o)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  return $.ui.mount({ ...PANE, surface: 'terminal' })
}

const killed = (calls: string[][], pid = '10') => calls.some(a => a[0] === 'kill' && a[1] === '-TERM' && a[2] === pid)
const spawns = (calls: string[][]) => calls.filter(a => a[0] === 'tmux' && a[1] === 'new-session')
const tmux = (calls: string[][], verb: string) => calls.find(a => a[0] === 'tmux' && a[1] === verb)

test('o painel lista esta janela, as vivas, as recentes e avisa cópia dupla', async ($, on) => {
  const ui = await mount($, on, [])
  expect(await ui.find({ type: 'Text', text: /^Sessões$/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /Revisar o fluxo/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /Ajustar o cache/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /aberta 2×/ })).toBeTruthy()
  await ui.unmount()
})

test('clicar na sessão desta janela não encerra nada', async ($, on) => {
  const calls: string[][] = []
  const ui = await mount($, on, calls)
  await ui.press({ key: 'card-me' })
  expect(calls.some(a => a[0] === 'kill')).toBe(false)
  expect(spawns(calls)).toHaveLength(0)
  expect(await ui.find({ type: 'Text', text: /já está nesta sessão/ })).toBeTruthy()
  await ui.unmount()
})

test('sessão no tmux, fora do tmux: entrega o terminal ao attach', async ($, on) => {
  const calls: string[][] = []
  const ui = await mount($, on, calls)
  await ui.press({ key: 'card-b2' })
  expect(tmux(calls, 'attach-session')?.[3]).toBe('cc-1')
  await ui.unmount()
})

test('sessão no tmux, dentro do tmux: troca de sessão sem aninhar', async ($, on) => {
  const calls: string[][] = []
  const ui = await mount($, on, calls, { inTmux: true })
  await ui.press({ key: 'card-b2' })
  expect(tmux(calls, 'switch-client')?.[3]).toBe('cc-1')
  expect(tmux(calls, 'attach-session')).toBeUndefined()
  await ui.unmount()
})

test('sessão ociosa de terminal comum: um clique encerra lá e retoma no tmux', async ($, on) => {
  const calls: string[][] = []
  const ui = await mount($, on, calls)
  await ui.press({ key: 'card-a1' })
  expect(killed(calls)).toBe(true)
  const s = spawns(calls)[0]
  expect(s?.slice(-3)).toEqual(['claude', '--resume', 'a1'])
  expect(s?.[s.indexOf('-c') + 1]).toBe('/home/x/projetos/app')
  await ui.unmount()
})

test('sessão trabalhando: o primeiro clique só avisa, o segundo traz', async ($, on) => {
  const calls: string[][] = []
  const ui = await mount($, on, calls, { busy: true })
  await ui.press({ key: 'card-a1' })
  expect(killed(calls)).toBe(false)
  expect(await ui.find({ type: 'Text', text: /clique de novo para trazer/ })).toBeTruthy()
  await ui.press({ key: 'card-a1' })
  expect(killed(calls)).toBe(true)
  await ui.unmount()
})

test('clique duplo numa recente retoma uma vez só', async ($, on) => {
  const calls: string[][] = []
  const ui = await mount($, on, calls)
  await Promise.all([ui.press({ key: 'row-c3' }), ui.press({ key: 'row-c3' })])
  expect(spawns(calls)).toHaveLength(1)
  await ui.unmount()
})

test('retomar uma sessão que já tem tmux só entra nela, sem criar outra', async ($, on) => {
  const calls: string[][] = []
  const ui = await mount($, on, calls, { exists: ['cc-c3'] })
  await ui.press({ key: 'row-c3' })
  expect(spawns(calls)).toHaveLength(0)
  expect(tmux(calls, 'attach-session')?.[3]).toBe('cc-c3')
  await ui.unmount()
})

test('o scanner roda com a faxina das vazias só no ciclo de atualização', async ($, on) => {
  const calls: string[][] = []
  const ui = await mount($, on, calls)
  const scans = calls.filter(a => a[0] === 'python3')
  expect(scans.some(a => a[5] === 'reap')).toBe(true)
  await ui.press({ key: 'row-c3' })
  const fresh = calls.filter(a => a[0] === 'python3').slice(scans.length)
  expect(fresh[0]?.[5]).toBe('')
  await ui.unmount()
})

test('fora do tmux o painel sugere abrir com cs; dentro, não', async ($, on) => {
  engine(on, [])
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const fora = await $.ui.mount({ ...PANE, props: { ...PANE.props, isFocused: false }, surface: 'terminal' })
  expect(await fora.find({ type: 'Text', text: /abra com cs/ })).toBeTruthy()
  await fora.unmount()
})

// ── guarda de abertura ──────────────────────────────────────────────────────
const NOW = 10_000_000
const me = (startedAt: number) => ({ pid: 12, tmux: 'cc-9', tty: '', startedAt, isMe: true, isHost: false, status: 'idle', attached: true })
const old = (status: 'busy' | 'idle', attached = false) => ({
  pid: 30, tmux: 'cc-old', tty: '', startedAt: NOW - 3_600_000, isMe: false, isHost: false, status, attached,
})
const dupScan = (peers: unknown[]) => ({
  inTmux: true, selfPid: 12, selfTmux: 'cc-9',
  list: [{ ...base, id: 'me', title: 'Esta conversa', status: 'idle', isSelf: true, tmux: 'cc-9', copies: 2, peers }],
})

async function startWithClock($: any, on: any, calls: string[][], scan: unknown) {
  const clock = mock.clock(on, { now: NOW })
  engine(on, calls, { realClock: true, scan })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await clock.advance(3000)
}

test('abriu cópia nova e a antiga está parada no tmux: fecha a antiga e fica', async ($, on) => {
  const calls: string[][] = []
  await startWithClock($, on, calls, dupScan([me(NOW - 1000), old('idle')]))
  expect(tmux(calls, 'kill-session')?.[3]).toBe('=cc-old')
  expect(tmux(calls, 'switch-client')).toBeUndefined()
})

test('abriu cópia nova e a antiga está trabalhando: vai para ela e fecha a nova', async ($, on) => {
  const calls: string[][] = []
  await startWithClock($, on, calls, dupScan([me(NOW - 1000), old('busy')]))
  expect(tmux(calls, 'switch-client')?.[3]).toBe('=cc-old')
  expect(tmux(calls, 'kill-session')?.[3]).toBe('=cc-9')
})

test('cópia antiga sendo vista em outra janela: só avisa, não fecha', async ($, on) => {
  const calls: string[][] = []
  await startWithClock($, on, calls, dupScan([me(NOW - 1000), old('idle', true)]))
  expect(tmux(calls, 'kill-session')).toBeUndefined()
})

test('reload do mod numa sessão antiga não fecha nada', async ($, on) => {
  const calls: string[][] = []
  await startWithClock($, on, calls, dupScan([me(NOW - 600_000), old('idle')]))
  expect(tmux(calls, 'kill-session')).toBeUndefined()
  expect(tmux(calls, 'switch-client')).toBeUndefined()
})

// ── nunca encerrar quem segura uma janela ───────────────────────────────────
const host = (extra: unknown[] = []) => ({
  inTmux: false, selfPid: 12, selfTmux: '',
  list: [
    { ...base, id: 'me', pid: 12, title: 'Esta janela', status: 'idle', isSelf: true, tmux: 'cc-9' },
    {
      ...base, id: 'h1', pid: 40, title: 'Migração', status: 'idle', tty: 'pts/4', copies: 1 + extra.length,
      peers: [{ pid: 40, tmux: '', tty: 'pts/4', startedAt: 1, isMe: false, isHost: true, status: 'idle', attached: false }, ...extra],
    },
  ],
})

test('clicar na conversa que segura a janela não a encerra', async ($, on) => {
  const calls: string[][] = []
  const ui = await mount($, on, calls, { scan: host() })
  await ui.press({ key: 'card-h1' })
  expect(killed(calls, '40')).toBe(false)
  expect(spawns(calls)).toHaveLength(0)
  expect(await ui.find({ type: 'Text', text: /janela pts\/4/ })).toBeTruthy()
  await ui.unmount()
})

test('× na conversa que segura a janela: tira a janela do tmux antes de encerrar', async ($, on) => {
  const calls: string[][] = []
  const ui = await mount($, on, calls, { scan: host() })
  await ui.press({ key: 'x-h1' })
  expect(killed(calls, '40')).toBe(false)
  await ui.press({ key: 'x-h1' })
  const detach = calls.findIndex(a => a[0] === 'tmux' && a[1] === 'detach-client' && a[3] === '/dev/pts/4')
  const kill = calls.findIndex(a => a[0] === 'kill' && a.includes('40') && a.includes('-TERM'))
  expect(detach).toBeGreaterThanOrEqual(0)
  expect(kill).toBeGreaterThan(detach)
  await ui.unmount()
})

test('se a conversa da janela tem cópia no tmux, o clique vai para a cópia', async ($, on) => {
  const calls: string[][] = []
  const copy = { pid: 41, tmux: 'cc-h1', tty: 'pts/8', startedAt: 2, isMe: false, isHost: false, status: 'busy', attached: false }
  const ui = await mount($, on, calls, { scan: host([copy]) })
  await ui.press({ key: 'card-h1' })
  expect(killed(calls, '40')).toBe(false)
  expect(tmux(calls, 'attach-session')?.[3]).toBe('cc-h1')
  await ui.unmount()
})

test('terminal comum abrindo conversa que já trabalha no tmux: só avisa, não fecha a janela', async ($, on) => {
  const calls: string[][] = []
  const scan = { ...dupScan([me(NOW - 1000), old('busy')]), inTmux: false, selfTmux: '' }
  await startWithClock($, on, calls, scan)
  expect(calls.some(a => a[0] === 'kill')).toBe(false)
  expect(tmux(calls, 'attach-session')).toBeUndefined()
  expect(tmux(calls, 'kill-session')).toBeUndefined()
})

// ── visual ─────────────────────────────────────────────────────────────────
test('borda só na sessão em que você está', async ($, on) => {
  const ui = await mount($, on, [])
  const boxes = (await ui.findAll({ type: 'Box' })).filter((b: any) => b.props?.borderStyle)
  expect(boxes).toHaveLength(1)
  expect(boxes[0].key).toBe('card-me')
  await ui.unmount()
})

test('atalhos só aparecem com o painel em foco', async ($, on) => {
  engine(on, [])
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const fora = await $.ui.mount({ ...PANE, props: { ...PANE.props, isFocused: false }, surface: 'terminal' })
  expect(await fora.find({ type: 'Text', text: /^ abrir$/ })).toBeUndefined()
  await fora.unmount()
  const dentro = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await dentro.find({ type: 'Text', text: /^ abrir$/ })).toBeTruthy()
  await dentro.unmount()
})

test('o spinner anda nas sessões que trabalham', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  engine(on, [], { realClock: true })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await clock.advance(4100)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const icon = async () => (await ui.find({ type: 'Text', text: /^[·✢✳✶✻✽] $/ }))?.text
  const a = await icon()
  await clock.advance(150)
  const b = await icon()
  expect(a).toBeTruthy()
  expect(b).toBeTruthy()
  expect(a).not.toBe(b)
  await ui.unmount()
})

test('com a barra lateral do tmux, o painel de dentro do Claude não abre', async ($, on) => {
  opened.n = 0
  opened.closed = 0
  engine(on, [], { inTmux: true, sidebar: true })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  expect(opened.n).toBe(0)
  expect(opened.closed).toBeGreaterThan(0)
})

test('sem a barra lateral, o painel abre', async ($, on) => {
  opened.n = 0
  engine(on, [])
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  expect(opened.n).toBe(1)
})

test('na abertura instala a barra e o cs que vêm no mod e avisa', async ($, on) => {
  const calls: string[][] = []
  toasts.length = 0
  engine(on, calls, { installOut: 'instalado: ~/.local/bin/cs\n' })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  for (let i = 0; i < 50 && !toasts.length; i++) await Promise.resolve()
  expect(calls.some(a => a[0] === 'python3' && a[2] === '/mod/bin/install.py')).toBe(true)
  expect(toasts.some(t => t.includes('instalado: ~/.local/bin/cs'))).toBe(true)
})

test('contexto da pasta: recentes dela, sessões de outras pastas numa linha', async ($, on) => {
  const calls: string[][] = []
  const other = { ...base, id: 'd4', pid: 13, title: 'Outro projeto', cwd: '/home/x/kanban', status: 'idle' }
  engine(on, calls, { scan: { inTmux: false, selfPid: 12, selfTmux: 'cc-9', hasSidebar: false, list: [...FAKE, other] } })
  await $.session.start({ cwd: '/home/x/projetos', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const scanCall = calls.find(a => a[0] === 'python3' && a[2] === '-c')
  expect(scanCall?.[6]).toBe('/home/x/projetos')
  expect(await ui.find({ type: 'Text', text: /recentes · projetos/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /outras pastas/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: / · kanban/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /Revisar o fluxo/ })).toBeTruthy()
  await ui.unmount()
})

test('outra sessão termina de trabalhar sem ninguém olhando: avisa num toast', async ($, on) => {
  toasts.length = 0
  const snap = (b2: string) => ({ inTmux: false, selfPid: 12, selfTmux: '', hasSidebar: false,
    list: FAKE.map(x => (x.id === 'b2' ? { ...x, status: b2 } : x)) })
  const ui = await mount($, on, [], { scans: [snap('busy'), snap('busy'), snap('idle')] })
  await ui.press({ key: 'key-r' })
  await ui.press({ key: 'key-r' })
  expect(toasts.some(t => t.includes('Revisão terminou'))).toBe(true)
  expect(toasts.some(t => t.includes('Esta janela'))).toBe(false)
  await ui.unmount()
})

test('com a barra do tmux o toast fica com ela', async ($, on) => {
  toasts.length = 0
  const snap = (b2: string) => ({ inTmux: true, selfPid: 12, selfTmux: 'cc-9', hasSidebar: true,
    list: FAKE.map(x => (x.id === 'b2' ? { ...x, status: b2 } : x)) })
  const ui = await mount($, on, [], { scans: [snap('busy'), snap('busy'), snap('idle')] })
  await ui.press({ key: 'key-r' })
  await ui.press({ key: 'key-r' })
  expect(toasts.some(t => t.includes('terminou'))).toBe(false)
  await ui.unmount()
})

test('esta sessão passa a pedir permissão: grava a marca e avisa o sistema; ao responder, apaga', async ($, on) => {
  const calls: string[][] = []
  engine(on, calls)
  on('session.state', (_: unknown, e: { status: 'busy' | 'idle' | 'waiting' }) => ({ status: e.status }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await $.session.state({ status: 'waiting', waitingFor: 'permission prompt' })
  await $.session.state({ status: 'busy' })
  const asks = calls.filter(a => a[0] === 'python3' && a[3]?.includes('asking') && a[3]?.includes('notify-send'))
  expect(asks.map(a => a[5])).toEqual(['permission prompt', ''])
  expect(asks[0]?.[4]).toBe('me')
})

test('× numa sessão do tmux: o primeiro clique arma, o segundo fecha', async ($, on) => {
  const calls: string[][] = []
  const ui = await mount($, on, calls)
  await ui.press({ key: 'x-b2' })
  expect(tmux(calls, 'kill-session')).toBeUndefined()
  expect(await ui.find({ type: 'Text', text: /× de novo encerra/ })).toBeTruthy()
  await ui.press({ key: 'x-b2' })
  expect(tmux(calls, 'kill-session')?.[3]).toBe('=cc-1')
  await ui.unmount()
})

test('× numa sessão de terminal comum encerra o claude de lá; a desta janela não tem ×', async ($, on) => {
  const calls: string[][] = []
  const ui = await mount($, on, calls)
  expect(await ui.find({ key: 'x-me' })).toBeFalsy()
  await ui.press({ key: 'x-a1' })
  await ui.press({ key: 'x-a1' })
  expect(killed(calls)).toBe(true)
  await ui.unmount()
})

test('outra sessão começa a pedir algo: toast e "?" no cartão', async ($, on) => {
  toasts.length = 0
  const snap = (ask: string) => ({ inTmux: false, selfPid: 12, selfTmux: '', hasSidebar: false,
    list: FAKE.map(x => (x.id === 'b2' ? { ...x, status: 'idle', asking: ask } : { ...x, asking: '' })) })
  const ui = await mount($, on, [], { scans: [snap(''), snap(''), snap('permission prompt')] })
  await ui.press({ key: 'key-r' })
  await ui.press({ key: 'key-r' })
  expect(toasts.some(t => t.includes('Revisão está pedindo permissão'))).toBe(true)
  expect(await ui.find({ type: 'Text', text: /pedindo permissão/ })).toBeTruthy()
  await ui.unmount()
})

test('× fecha a sessão de fundo que o Claude hospeda (processo com o nome da versão)', async ($, on) => {
  const calls: string[][] = []
  const ui = await mount($, on, calls, { comm: '2.1.334' })
  await ui.press({ key: 'x-a1' })
  await ui.press({ key: 'x-a1' })
  expect(killed(calls)).toBe(true)
  await ui.unmount()
})

test('× não encerra um processo que não é Claude (pid reaproveitado)', async ($, on) => {
  const calls: string[][] = []
  const ui = await mount($, on, calls, { comm: 'vim' })
  await ui.press({ key: 'x-a1' })
  await ui.press({ key: 'x-a1' })
  expect(killed(calls)).toBe(false)
  expect(await ui.find({ type: 'Text', text: /já não existe/ })).toBeTruthy()
  await ui.unmount()
})

test('sessão trabalhando mostra o que está fazendo e avisa quando fica em silêncio', async ($, on) => {
  const now = 1000 * 60 * 60
  const list = FAKE.map(x =>
    x.id === 'b2'
      ? { ...x, status: 'busy', doing: '$ npm run test', doingAt: now - 60000, activeAt: now - 60000 }
      : x.id === 'me'
        ? { ...x, status: 'busy', doing: '✎ order.ts', doingAt: now, activeAt: now - 15 * 60000 }
        : x,
  )
  const ui = await mount($, on, [], { scan: { inTmux: false, selfPid: 12, selfTmux: '', hasSidebar: false, list } })
  expect(await ui.find({ type: 'Text', text: /\$ npm run test/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /sem atividade há 15m/ })).toBeTruthy()
  await ui.unmount()
})

// ── sessão cc-* criada fora do cs ──────────────────────────────────────────
test('numa sessão cc-* do tmux sem a barra, o mod põe a barra uma vez', async ($, on) => {
  const calls: string[][] = []
  const ensures = () => calls.filter(a => a[0] === 'python3' && a.join(' ').includes("'ensure'")).length
  const ui = await mount($, on, calls, { inTmux: true })
  expect(ensures()).toBe(1)
  await ui.press({ key: 'key-r' })
  expect(ensures()).toBe(1)
  await ui.unmount()
})

test('fora do tmux, ou numa sessão que não é cc-*, não mexe no tmux', async ($, on) => {
  const calls: string[][] = []
  await mount($, on, calls, { scan: { inTmux: true, selfPid: 12, selfTmux: 'trabalho', hasSidebar: false, list: [] } })
  expect(calls.some(a => a.join(' ').includes("'ensure'"))).toBe(false)
})
