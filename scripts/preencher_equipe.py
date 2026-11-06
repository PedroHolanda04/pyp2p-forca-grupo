# =============================================================================
# PyP2P-Forca - Jogo da Forca P2P
# Redes de Computadores - UnB - 2026/2 - Prof. Marcos F. Caetano
# >>> EQUIPE (preenchido por scripts/preencher_equipe.py a partir de equipe.json)
# Grupo: <NUMERO_DO_GRUPO>
# Integrantes:
#   <NOME_COMPLETO_1> - matrícula <MATRICULA_1>
#   <NOME_COMPLETO_2> - matrícula <MATRICULA_2>
#   <NOME_COMPLETO_3> - matrícula <MATRICULA_3>
# <<< EQUIPE
# =============================================================================
"""
preencher_equipe.py: escreve a identificação da equipe no cabeçalho de todos
os arquivos de código e no README.

Por que existe:
    A entrega exige que o código tenha um cabeçalho com a identificação
    completa dos membros. Em vez de editar arquivo por arquivo, o grupo edita
    só o equipe.json (número do grupo, nomes e matrículas) e roda:

        python3 scripts/preencher_equipe.py

    O script troca tudo que está entre as marcas ">>> EQUIPE" e "<<< EQUIPE".
    Pode rodar quantas vezes quiser: o resultado é sempre o mesmo.

Categoria: apoio à entrega (não faz parte do protocolo).
"""
from __future__ import annotations

import json
import os
import sys

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PASTAS = ["src", "tests", "scripts"]
EXTENSOES = (".py", ".sh")


def linhas_da_equipe(dados: dict, prefixo: str) -> list[str]:
    """Monta as linhas do bloco da equipe com o prefixo de comentário certo."""
    linhas = [prefixo + "Grupo: " + str(dados["grupo"])]
    linhas.append(prefixo + "Integrantes:")
    for membro in dados["integrantes"]:
        linhas.append(prefixo + "  " + membro["nome"] + " - matrícula " + membro["matricula"])
    return linhas


def substituir_bloco(texto: str, inicio: str, fim: str, novas: list[str]) -> str | None:
    """Troca as linhas entre a marca de início e a de fim. Devolve None se não achar."""
    linhas = texto.split("\n")
    try:
        i = next(n for n, l in enumerate(linhas) if inicio in l)
        j = next(n for n, l in enumerate(linhas) if fim in l and n > i)
    except StopIteration:
        return None
    return "\n".join(linhas[: i + 1] + novas + linhas[j:])


def main() -> int:
    with open(os.path.join(RAIZ, "equipe.json"), encoding="utf-8") as fh:
        dados = json.load(fh)

    alterados = 0
    for pasta in PASTAS:
        for base, _dirs, arquivos in os.walk(os.path.join(RAIZ, pasta)):
            for nome in arquivos:
                if not nome.endswith(EXTENSOES):
                    continue
                caminho = os.path.join(base, nome)
                with open(caminho, encoding="utf-8") as fh:
                    texto = fh.read()
                novo = substituir_bloco(texto, ">>> EQUIPE", "<<< EQUIPE", linhas_da_equipe(dados, "# "))
                if novo is not None and novo != texto:
                    with open(caminho, "w", encoding="utf-8") as fh:
                        fh.write(novo)
                    alterados += 1

    # README usa comentário de HTML como marca, então o bloco vira texto normal.
    readme = os.path.join(RAIZ, "README.md")
    if os.path.exists(readme):
        with open(readme, encoding="utf-8") as fh:
            texto = fh.read()
        novas = ["**Grupo:** " + str(dados["grupo"]), ""]
        novas += ["- " + m["nome"] + " (matrícula " + m["matricula"] + ")" for m in dados["integrantes"]]
        novo = substituir_bloco(texto, "<!-- >>> EQUIPE", "<!-- <<< EQUIPE", novas)
        if novo is not None and novo != texto:
            with open(readme, "w", encoding="utf-8") as fh:
                fh.write(novo)
            alterados += 1

    print(f"Cabeçalho da equipe atualizado em {alterados} arquivo(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
