# sessoes-hub

Sessões do Claude Code no estilo do opencode. Cada sessão roda dentro do tmux,
com uma barra lateral à esquerda listando todas as sessões da máquina e o Claude
à direita. Clicar numa sessão troca a tela inteira para ela, sem fechar janela
nem deixar outra cópia aberta.

- Barra lateral com as sessões vivas (trabalhando, esperando você) e as
  recentes, que podem ser retomadas. Spinner nas que estão trabalhando e borda
  só na sessão em que você está.
- `+ nova sessão`: escolha a pasta e a sessão nova abre nela.
- Retomar uma conversa nunca cria uma segunda cópia. Abrir de novo uma conversa
  que já está aberta (`--continue`, `--resume`) leva você até ela.
- Sessões vazias e paradas há 10 minutos fecham sozinhas.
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
`cs --continue`, `cs --resume <id>`).

| Na barra | |
| --- | --- |
| clique ou Enter | abre a sessão |
| `n` ou `+ nova sessão` | nova sessão numa pasta |
| `x` duas vezes | fecha uma sessão do tmux |
| `j` / `k` | move a seleção |
| `Esc` | volta o foco ao Claude |
| `?` | mostra os atalhos |

Precisa de `tmux` e `python3`.
