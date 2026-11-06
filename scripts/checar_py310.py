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
checar_py310.py: checagem estática de compatibilidade com Python 3.10.

Por que existe:
    O programa precisa rodar em Linux com Python 3.10 ou mais novo (o Ubuntu
    22.04 vem com o 3.10). Quem escreve o código pode estar num Python mais
    novo, que aceita coisas que o 3.10 recusa. Este script pega isso sem
    precisar ter o 3.10 instalado:

      1. compila cada arquivo com a gramática do 3.10 (ast.parse com
         feature_version);
      2. proíbe string dentro de {} de f-string (no 3.12 isso virou válido com
         a PEP 701, mas no 3.10 quebra);
      3. procura APIs que só existem do 3.11 em diante;
      4. exige "from __future__ import annotations" em todo módulo (no 3.14 as
         anotações são avaliadas sob demanda e escondem erros que o 3.10 daria).

    Não escreve nada no disco (não gera .pyc) e não usa rede.

Uso: python3 scripts/checar_py310.py      (sai com código 1 se achar problema)

Categoria: [ROBUSTEZ] ferramenta do grupo, não faz parte do protocolo.
"""
from __future__ import annotations

import ast
import io
import os
import re
import sys
import tokenize

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PASTAS = ["src", "tests", "scripts"]
ESTE_ARQUIVO = os.path.abspath(__file__)

# APIs que não existem no 3.10. Cada item: (regex, explicação).
PROIBIDOS = [
    (r"\basyncio\.timeout\(", "asyncio.timeout() só existe a partir do 3.11; use asyncio.wait_for"),
    (r"\bTaskGroup\b", "asyncio.TaskGroup só existe a partir do 3.11"),
    (r"\bdatetime\.UTC\b|from datetime import[^\n]*\bUTC\b", "datetime.UTC só existe a partir do 3.11; use timezone.utc"),
    (r"\bStrEnum\b", "enum.StrEnum só existe a partir do 3.11"),
    (r"\bExceptionGroup\b|except\s*\*", "ExceptionGroup e except* só existem a partir do 3.11"),
    (r"\btomllib\b", "tomllib só existe a partir do 3.11"),
    (r"\btyping\.Self\b|from typing import[^\n]*\bSelf\b", "typing.Self só existe a partir do 3.11"),
    (r"\bitertools\.batched\b", "itertools.batched só existe a partir do 3.12"),
    (r"\basyncio\.Runner\b", "asyncio.Runner só existe a partir do 3.11"),
    (r"\.shutdown\(\s*immediate", "Queue.shutdown só existe a partir do 3.13"),
    (r"\bfromisoformat\(", "no 3.10 fromisoformat não aceita o sufixo Z"),
    (r"@override\b", "typing.override só existe a partir do 3.12"),
]


def arquivos_python() -> list[str]:
    encontrados = []
    for pasta in PASTAS:
        for base, _dirs, arquivos in os.walk(os.path.join(RAIZ, pasta)):
            if "__pycache__" in base:
                continue
            for nome in sorted(arquivos):
                if nome.endswith(".py"):
                    encontrados.append(os.path.join(base, nome))
    return encontrados


def checar_gramatica(caminho: str, fonte: str) -> list[str]:
    problemas = []
    try:
        ast.parse(fonte, filename=caminho, feature_version=(3, 10))
    except SyntaxError as exc:
        problemas.append(f"{caminho}:{exc.lineno}: sintaxe inválida no 3.10: {exc.msg}")
    try:
        compile(fonte, caminho, "exec", dont_inherit=True)
    except SyntaxError as exc:
        problemas.append(f"{caminho}:{exc.lineno}: não compila: {exc.msg}")
    return problemas


def checar_fstrings(caminho: str, fonte: str) -> list[str]:
    """Proíbe string dentro de {} de f-string. Só dá para ver isso nos tokens do 3.12+."""
    if not hasattr(tokenize, "FSTRING_START"):
        return []  # no 3.10/3.11 o próprio parser já recusa os casos perigosos
    problemas = []
    profundidade = 0
    try:
        for tok in tokenize.generate_tokens(io.StringIO(fonte).readline):
            if tok.type == tokenize.FSTRING_START:
                if profundidade > 0:
                    problemas.append(f"{caminho}:{tok.start[0]}: f-string dentro de f-string")
                profundidade += 1
            elif tok.type == tokenize.FSTRING_END:
                profundidade -= 1
            elif profundidade > 0 and tok.type == tokenize.STRING:
                problemas.append(f"{caminho}:{tok.start[0]}: string dentro de {{}} de f-string")
    except (tokenize.TokenError, SyntaxError) as exc:
        problemas.append(f"{caminho}: erro ao ler tokens: {exc}")
    return problemas


def checar_apis(caminho: str, fonte: str) -> list[str]:
    if os.path.abspath(caminho) == ESTE_ARQUIVO:
        return []  # este arquivo cita as APIs proibidas de propósito
    problemas = []
    for numero, linha in enumerate(fonte.splitlines(), start=1):
        if linha.lstrip().startswith("#"):
            continue
        for padrao, explicacao in PROIBIDOS:
            if re.search(padrao, linha):
                problemas.append(f"{caminho}:{numero}: {explicacao}")
    return problemas


def checar_future(caminho: str, fonte: str) -> list[str]:
    if not fonte.strip():
        return []  # arquivo vazio (__init__.py) não precisa
    if "from __future__ import annotations" not in fonte:
        return [f"{caminho}: falta 'from __future__ import annotations'"]
    return []


def main() -> int:
    problemas: list[str] = []
    arquivos = arquivos_python()
    for caminho in arquivos:
        with open(caminho, encoding="utf-8") as fh:
            fonte = fh.read()
        problemas += checar_gramatica(caminho, fonte)
        problemas += checar_fstrings(caminho, fonte)
        problemas += checar_apis(caminho, fonte)
        problemas += checar_future(caminho, fonte)

    if problemas:
        print("Problemas de compatibilidade com Python 3.10:")
        for p in problemas:
            print("  " + os.path.relpath(p, RAIZ) if p.startswith(RAIZ) else "  " + p)
        return 1
    print(f"OK: {len(arquivos)} arquivo(s) compatíveis com Python 3.10.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
