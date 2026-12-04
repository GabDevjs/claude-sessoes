# sessoes-hub

Sessões do Claude Code no estilo do opencode. Cada sessão roda dentro do tmux,
com uma barra lateral à esquerda listando todas as sessões da máquina e o Claude
à direita. Clicar numa sessão troca a tela inteira para ela, sem fechar janela
nem deixar outra cópia aberta.

- Barra lateral com as sessões vivas (trabalhando, esperando você) e as
  recentes, que podem ser retomadas. Spinner nas que estão trabalhando e borda
  só na sessão em que você está.
- A barra segue a pasta em que o Claude abriu: as sessões dessa pasta (e das
  subpastas) aparecem em destaque, e as recentes são só dela. As sessões de
  outras pastas ficam embaixo, uma por linha, em `outras pastas`.
- `+ nova sessão`: escolha a pasta e a sessão nova abre nela.
- Retomar uma conversa nunca cria uma segunda cópia. Abrir de novo uma conversa
  que já está aberta (`--continue`, `--resume`) leva você até ela.
- Sessões vazias e paradas há 10 minutos fecham sozinhas.
- `shift+←` / `shift+→` trocam para a sessão de cima / de baixo da lista, de
  qualquer lugar da tela. A lista fica na ordem em que as sessões abriram, para
  não pular quando uma começa ou termina de trabalhar.
- Quando uma sessão que ninguém está vendo termina de trabalhar, aparece um
  aviso embaixo da tela e um `✓` piscando na barra até você passar por ela.
- Quando uma sessão pede algo (permissão, uma resposta), ela ganha um `?`
  piscando na barra, as outras janelas avisam, e sai uma notificação do
  sistema se você não estiver olhando para ela. A notificação vai pelo seu
  terminal (iTerm2, WezTerm, kitty, Ghostty), então chega até por ssh; sem um
  desses, usa a notificação do desktop (`notify-send` ou a do macOS).
- `×` ao lado de cada sessão fecha ela (clique duas vezes). Não aparece na
  sessão em que você está nem na que segura uma janela aberta.
- **Responder sem sair daqui**: `shift+↓` (ou clicar numa sessão com `?`) abre
  uma janela por cima com o pedido como está na tela do Claude. `1`-`9`
  respondem com a opção dele, `↵` entra na sessão, `tab` vai para o próximo
  pedido, `esc` fecha. Respondido, a janela passa sozinha para o próximo.
- **O que cada sessão está fazendo**: o cartão mostra a última ação
  (`$ npm run test`, `✎ order.ts`, `◇ agente › $ …`) e há quanto tempo ela
  trabalha. Trabalhando e sem nenhuma ação nova há 10 minutos, aparece
  `⚠ sem atividade`.
- Sem nada pedindo, `shift+↓` vai para a sessão que terminou há mais tempo e
  você ainda não viu;
  apertando de novo, para a seguinte. `shift+↑` volta para onde você estava.
- `cs @máquina` entra nas sessões de outra máquina pelo ssh (Tailscale, por
  exemplo), direto na última que você usou lá. As sessões continuam rodando lá
  quando você fecha.
- Fora do tmux, o mod mostra o mesmo painel ao lado do chat.

## Instalação

No prompt de uma sessão do Claude Code, no terminal:

```
/plugin install sessoes-hub --marketplace GabDevjs/claude-sessoes
```

Responda `y` para adicionar o marketplace e escolha o escopo de usuário.

Pelo shell:

```
claude plugin install sessoes-hub --marketplace GabDevjs/claude-sessoes
```

O repositório é privado: a máquina precisa ter acesso a ele no GitHub
(`gh auth login` e depois `gh auth setup-git`, ou uma chave SSH).

Na primeira vez que o Claude Code abrir com o mod, ele instala a barra lateral
em `~/.local/share/cs/sidebar.py` e o comando `cs` em `~/.local/bin/cs`. Nada
que não seja deste mod é sobrescrito.

## Uso

Abra o Claude com `cs` em vez de `claude` (aceita os mesmos argumentos:
`cs --continue`, `cs --resume <id>`). Aberto com `claude`, fora do tmux, o
Claude mostra o painel do próprio mod, que ele só sabe encaixar à direita.

Para `claude` já abrir no layout, ponha no `~/.zshrc` ou `~/.bashrc`:

```
alias claude=cs
```

Subcomandos (`claude plugin …`, `claude mcp …`), `-p`, `--version` e saída
sem terminal passam direto para o `claude`.

### Tela pequena (celular, Termius)

A barra acerta a própria largura pelo tamanho da janela, a cada segundo (cada tela
que entra no tmux muda a janela, e as divisões não voltam sozinhas):

| janela | barra |
|---|---|
| ≥ 120 colunas | completa, 40 |
| 96–119 | completa, 30 |
| 44–95 | trilho de 6 colunas: um ícone por sessão; tocar entra, tocar no `✻` abre a lista |
| < 44 | some; o Claude fica em tela cheia e uma linha embaixo resume (`✻ 6 sessões · ? 1 pedindo`); tocar nela abre a lista |

A lista em tela cheia tem os mesmos cartões da barra, rola com a roda (ou
deslizando) e com `j`/`k`, entra na sessão com um toque e fecha com `esc`.

### Sessão por card

```
cs PROJ-1234
```

Entra na sessão do card se ela já existe. Senão, abre no worktree do card ou,
sem worktree, abre rodando o seu comando de início. O cartão mostra o card e
uma linha com os PRs e o CI de cada repositório da pasta (`⎇ 2 abertos · ✓2 ·
aprovado`), lidos do GitHub pelo `gh` em segundo plano. `p`, ou um clique nessa
linha, abre a tabela com repositório, PR, estado, CI, revisão e link.

O padrão do card e as pastas ficam em `~/.config/cs/config.json`:

```json
{
  "cards": {
    "pattern": "PROJ-[0-9]+",
    "worktrees": ["~/codigo/.worktrees/{card}"],
    "start": "/comecar-card {card}"
  }
}
```

Sem configuração, o card é reconhecido pelo padrão `ABC-123` no caminho da
pasta, e sem worktree a sessão abre na pasta atual.

O cartão também avisa o que o card pede de você, e uma tecla resolve:

- `✗ CI falhou · f corrige`: manda para a sessão do card o check que quebrou, com o link do log.
- `❝ 2 novos de revisão · c trata`: comentários ou revisões de outras pessoas desde a
  última vez; manda a sessão tratar e marca como vistos. O que já existia quando a barra
  conheceu o PR não conta como novo.
- `✓ tudo merged · l limpa`: com todos os PRs merged, `l` duas vezes fecha a sessão e
  remove os worktrees do card (`git worktree remove`, sem `--force`; recusa se houver
  mudança sem commit, commit sem push ou se a pasta for o clone principal). A branch fica.

Cada mudança dessas também vira uma notificação. Os textos mandados para a sessão são
configuráveis (`onCiFail`, `onReview`, com `{card}`, `{pr}`, `{repo}`, `{checks}`, `{prs}`):

```json
{ "cards": { "onReview": "/tratar-revisao {card}" } }
```

### Outra máquina

```
cs @pc            # um Host do ~/.ssh/config
cs @eu@100.x.y.z # ou usuário@endereço
cs @              # lista as máquinas online do Tailscale
```

A outra máquina precisa ter o mod instalado. Sem nenhuma sessão lá, abre uma
nova na pasta pessoal. Dentro do tmux, a máquina abre numa sessão `@nome` daqui
e as teclas `shift+setas` passam para o tmux de lá.

| Na barra | |
| --- | --- |
| clique ou Enter | abre a sessão |
| `n` ou `+ nova sessão` | nova sessão numa pasta |
| `x` duas vezes | fecha uma sessão do tmux |
| `shift+←` / `shift+→` | sessão de cima / de baixo (de qualquer pane) |
| `shift+↓` | próxima sessão esperando você |
| `shift+↑` | volta para a sessão anterior |

Os atalhos usam `shift` porque chega igual de qualquer terminal (inclusive o
iTerm do Mac, que por padrão não manda o Option como Alt) e nenhum sistema usa.
`alt+setas` continua valendo onde o terminal manda o Alt. Fora das sessões `cc-*`
as teclas chegam ao programa normalmente.
| `j` / `k` | move a seleção |
| `Esc` | volta o foco ao Claude |
| `?` | mostra os atalhos |

Precisa de `tmux` e `python3`.
