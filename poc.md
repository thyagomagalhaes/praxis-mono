## 🧪 Fluxo de Trabalho (Fase de PoC)

Este repositório está em fase de **Prova de Conceito (PoC)**. Nosso foco é validar hipóteses técnicas rapidamente e documentar os aprendizados.

### 🌿 Estrutura de Branches
* `main`: Código estável para demonstrações.
* `develop`: Integração dos experimentos validados.
* `poc/<id-redmine>-<experimento>`: Branches temporárias para testes (ex: `poc/104-teste-redis`).
  * *Nota:* Se a hipótese falhar, a branch deve ser fechada sem merge, registrando o motivo na tarefa do Redmine.

### 💬 Padrão de Commits
Mantenha mensagens curtas, claras e sempre referenciando o número da tarefa no Redmine (`#<id>`):
* `exp: <descrição> #<id>` — Testes de conceito ou bibliotecas.
* `feat: <descrição> #<id>` — Funcionalidades que funcionaram.
* `fix: <descrição> #<id>` — Correções rápidas durante os testes.
* `docs: <descrição> #<id>` — Registro de resultados e aprendizados.

**Exemplo:**
`exp: testa tempo de resposta da API de frete #104`

