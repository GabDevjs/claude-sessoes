#!/usr/bin/env python3
"""Instala a barra lateral e o comando `cs` que vêm com o mod sessoes-hub.

O mod roda este arquivo a cada abertura do Claude Code: copia só o que mudou e
nunca sobrescreve um arquivo que não seja deste mod (um `cs` seu, por exemplo).
Imprime uma linha por aviso; nada quando está tudo em dia.
"""
import filecmp
import os
import shutil

ROOT = os.path.dirname(os.path.abspath(__file__))
MARK = 'sessoes-hub'  # aparece no cabeçalho dos dois arquivos
FILES = [
    ('sidebar.py', '~/.local/share/cs/sidebar.py'),
    ('cs', '~/.local/bin/cs'),
]


def ours(path):
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            return MARK in f.read(4000)
    except OSError:
        return False


def main():
    for name, target in FILES:
        src = os.path.join(ROOT, name)
        dst = os.path.expanduser(target)
        if os.path.exists(dst):
            if filecmp.cmp(src, dst, shallow=False):
                continue
            if not ours(dst):
                print('aviso: %s já existe e não é deste mod; deixei como está' % target)
                continue
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        tmp = dst + '.novo'
        shutil.copyfile(src, tmp)
        os.chmod(tmp, 0o755)
        os.replace(tmp, dst)
        print('instalado: %s' % target)
    if shutil.which('tmux') is None:
        print('aviso: instale o tmux para usar a barra lateral (sudo apt install tmux)')
    bindir = os.path.expanduser('~/.local/bin')
    if bindir not in os.environ.get('PATH', '').split(os.pathsep):
        print('aviso: ~/.local/bin não está no PATH; o comando cs não vai ser achado')


if __name__ == '__main__':
    main()
