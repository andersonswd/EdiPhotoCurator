"""Lança um teste de forma segura para processos `spawn` (Windows):  python -m tests._runner <nome>

No Windows, cada processo da análise paralela reimporta o módulo principal. Se ele for o próprio teste, o teste
inteiro roda de novo dentro de cada processo e trava. Aqui o módulo principal é este arquivo, que não faz nada ao ser
reimportado."""
import runpy
import sys

if __name__ == "__main__":
    runpy.run_module(f"tests.{sys.argv[1]}", run_name="__main__")
