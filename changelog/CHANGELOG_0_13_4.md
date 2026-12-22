# 0.13.4 — Confiabilidade

1. **Mover entre discos:** se o original não puder ser apagado, a cópia é desfeita. Se nem isso der, a tela avisa que o
   arquivo ficou duplicado.
2. **IA Local:** cancelar ou fechar o programa não espera mais a requisição em andamento.
3. **Rede local:** as fotos enviadas a servidor local não passam pelo proxy do sistema.
4. **Testes:** regras de sequência da Auto-Triagem (`test_triage_sequences`), `test_confiabilidade_0134` e
   `test_plaintext` de volta no Windows.

Sem mudança no esquema do banco.
