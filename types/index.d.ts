export type Sess = {
  id: string
  pid: number
  name: string
  title: string
  prompt: string
  cwd: string
  /** busy = trabalhando, idle = esperando você, closed = encerrada (retomável) */
  status: 'busy' | 'idle' | 'closed'
  updatedAt: number
  /** sessão do tmux que segura a sessão, ou '' quando roda num terminal comum */
  tmux: string
  tty: string
  /** a sessão desta janela (nunca é encerrada nem movida pelo painel) */
  isSelf: boolean
  /** quantos processos vivos têm essa mesma sessão (mais de 1 é conflito) */
  copies: number
  startedAt: number
  /** sem nenhuma mensagem ainda */
  isEmpty: boolean
  /** o que ela está esperando de você ('' = nada): permission prompt, input needed… */
  asking: string
  /** a última ação ('$ npm run test', '✎ order.ts', '◇ agente › …'), desde quando, e a última atividade (ms) */
  doing: string
  doingAt: number
  activeAt: number
  /** cada processo vivo dessa sessão; isMe = o desta janela */
  peers: Peer[]
}

export type Peer = {
  pid: number
  tmux: string
  tty: string
  startedAt: number
  isMe: boolean
  /** segura uma janela: um cliente do tmux roda dentro dele (nunca encerrar) */
  isHost: boolean
  status: 'busy' | 'idle'
  /** alguma janela está olhando essa sessão do tmux */
  attached: boolean
}

export type Scan = { inTmux: boolean; selfPid: number; selfTmux: string; selfClient?: string; hasSidebar: boolean; list: Sess[] }

declare module 'claude-code' {
  interface PluginState {
    'sessoes-hub': {
      sessions: Shaped<Sess[]>
      inTmux: Shaped<boolean>
      error: Shaped<string>
      picked: Shaped<string>
      armed: Shaped<string>
      last: Shaped<string>
      frame: Shaped<number>
      sidebar: Shaped<boolean>
    }
  }
}
