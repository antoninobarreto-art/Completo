# Regras do Projeto DOJOCHO

## Nomenclatura de Arquivos de Auditoria

- Sempre incluir a data no formato `DDMMAAAA` no nome de qualquer arquivo de relatório ou documento de auditoria criado ou renomeado (ex.: `AUDITORIA_COMPLETA_RECOMENDACOES_DDMMAAAA.md`).
- Usar a data da auditoria (ou a data atual ao gerar um novo relatório) sem separadores entre dia, mês e ano (`01122026` para 01/12/2026).
- Não renomear scripts utilitários de código (ex.: `scratch/audit_*.py`) por força desta regra — ela se aplica a documentos e relatórios de auditoria.

## Fluxo de Trabalho e Segurança (Git)

- Nunca fazer alterações diretas na branch `main`. Sempre criar uma branch de trabalho (`fix/...` ou `feature/...`) a partir da `main` atualizada.
- Nunca incluir no staging ou em commits arquivos sensíveis ou ignorados: `.env`, `cookies.txt`, `*.db`, `*.xlsx`, `app/static/uploads/` e `backups/`.
- Ao realizar alterações em blocos, finalizar e validar um bloco antes de iniciar o próximo.

## Rotina de Versionamento

Sempre que o usuário pedir **"Rode a Rotina de Versionamento (patch | minor | major)"**, execute rigorosamente esta ordem:

1. **Verificação de segurança (obrigatório):**
   - Rodar `git status` e `git diff --stat`.
   - Confirmar que nenhum arquivo sensível (`.env`, `cookies.txt`, `*.db`, `*.xlsx`, `app/static/uploads/`) está na fila para commit. Se houver algum, remover do staging (`git reset`) e avisar antes de continuar.

2. **Testes rápidos:**
   - Rodar `pytest`. Se algum teste falhar, interromper o processo e exibir o erro antes de versionar.

3. **Organização da branch:**
   - Se estiver em uma branch de trabalho (`fix/...` ou `feature/...`), fazer o commit das alterações pendentes no padrão Conventional Commits (`fix:`, `feat:`, `chore:`), trocar para `main`, rodar `git pull` e fazer o merge da branch de trabalho na `main`.
   - Se já estiver na `main`, prosseguir para o passo 4.

4. **Changelog e Bump de versão:**
   - Ler os commits desde a última tag e atualizar o `CHANGELOG.md` com um resumo objetivo em português (data no formato `DD/MM/AAAA`).
   - Executar o script oficial `bump_version.py` (conforme `Controle de versão.md`) com o tipo de release solicitado (`patch`, `minor` ou `major`) para atualizar `app/version.py`, gerar o commit de release, criar a tag Git e fazer o push para `origin/main`.

5. **Resumo final:**
   - Informar de forma direta:
     - Nova versão publicada (ex.: `v2.4.3`)
     - Branch atual e hash do último commit
     - Confirmação de que a tag e o código subiram para `origin/main`
     