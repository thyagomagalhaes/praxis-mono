# Guia de Contribuição (MVP)

Este projeto segue o fluxo **Gitflow** integrado ao **Redmine** e utiliza **Conventional Commits** para rastreabilidade e geração de histórico.

## 🌿 Estratégia de Branches

* `main`: Código em produção. **Proibido push direto.** Atualiza apenas via `release/*` ou `hotfix/*`.
* `develop`: Branch de integração contínua para a próxima versão.
* `feature/<id-redmine>-<descricao>`: Novas funcionalidades criadas a partir da `develop` (ex: `feature/215-checkout-pix`).
* `release/v<X.Y.Z>`: Criada a partir da `develop` para estabilização e testes finais antes de subir para `main` (ex: `release/v0.1.0`).
* `hotfix/<id-redmine>-<descricao>`: Correções urgentes criadas a partir da `main` (ex: `hotfix/240-erro-login`). Deve ser mergeada na `main` e na `develop`.

## 💬 Padrão de Commits (Conventional Commits)

Todos os commits devem seguir o formato:
`<tipo>(<escopo>): <descrição curta> #<id-redmine>`

* `feat`: Nova funcionalidade para o usuário.
* `fix`: Correção de bug.
* `refactor`: Refatoração de código sem alterar comportamento.
* `test`: Adição ou ajuste de testes.
* `chore`: Configurações, build, dependências ou CI/CD.
* `docs`: Alterações na documentação.

**Exemplos:**
* `feat(pagamento): adiciona geracao de QR Code Pix #215`
* `fix(auth): corrige expiracao de token JWT #240`

> **Dica Redmine:** Use `refs #215` para apenas vincular o commit à tarefa ou `closes #215` para encerrar a tarefa automaticamente ao fazer merge na branch principal (conforme configuração do seu webhook).

## 🔄 Regras de Pull Request (PR)
1. Todo merge para `develop` ou `main` exige um **Pull Request**.
2. É obrigatória a aprovação de pelo menos **1 revisor** do time.
3. O título do PR deve seguir o mesmo padrão do commit principal e conter o `#ID` do Redmine.

