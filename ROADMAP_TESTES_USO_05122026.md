# Roadmap de Testes de Uso — DOJOCHO (v2.7.2)

**Data:** 05/12/2026  
**Versão alvo:** `v2.7.2`  
**Objetivo:** Validar manualmente no navegador as correções e funcionalidades entregues nas versões `v2.7.0`, `v2.7.1` e `v2.7.2`.

---

## 1. Abertura de Modais (Escape JSON / `data-*`)
- [ ] **Gestão (`/management`)**: Abrir modal de detalhes/edição de **usuário** e confirmar carregamento dos dados.
- [ ] **Gestão (`/management`)**: Abrir modal de detalhes/edição de **dojo** e confirmar carregamento dos dados.
- [ ] **Gestão (`/management`)**: Abrir modal de detalhes/edição de **exame** e confirmar carregamento dos dados.
- [ ] **Grade (`/schedule`)**: Abrir modal de detalhes da **aula**, lista de presentes e diário de sessão.
- [ ] **Classificados (`/classifieds`)**: Abrir modal de detalhes/edição de **anúncio**.
- [ ] **Financeiro (`/financial`)**: Abrir modal de detalhes/edição de **lançamento**.
- [ ] Confirmar ausência de erros de parsing JSON no Console do navegador (F12).

## 2. Vídeos de Técnicas no Modal de Faixa (CSP YouTube)
- [ ] Abrir o modal de programa de técnicas de uma faixa.
- [ ] Confirmar que o player incorporado do **YouTube** carrega e reproduz sem bloqueio de `Content-Security-Policy` (`frame-src`).

## 3. Tema Claro / Escuro e Gráfico do Painel (`/`)
- [ ] Alternar entre **Tema Escuro** e **Tema Claro** no cabeçalho.
- [ ] Confirmar que a legenda e os textos do gráfico (Chart.js) no Painel atualizam imediatamente e mantêm bom contraste em ambos os temas.

## 4. Grade, Aulas Extraordinárias e Contagem Pós-Exame
- [ ] Criar uma **aula extraordinária** em `/schedule` e confirmar exibição na grade semanal.
- [ ] Registrar presença na aula extraordinária e confirmar soma na contagem de treinos do aluno.
- [ ] Verificar em `/` e `/management` se a **contagem de treinos pós-exame** de um aluno graduado recentemente contabiliza apenas os treinos após a data do exame.

## 5. Notificações e Permissões por Perfil (RBAC)
- [ ] **Perfil `ADMIN` ou `SENSEI`/`INSTRUCTOR`**: Verificar o sino global de notificações e o card **Alertas & Próximos Eventos** (diários pendentes e alunos aptos a exame filtrados pelos seus dojos).
- [ ] **Perfil `STUDENT`**: Confirmar que visualiza apenas lembretes/avisos de eventos e **não** vê alertas operacionais de diários pendentes ou dados de outros alunos.
- [ ] Marcar uma notificação como lida, recarregar a página e confirmar persistência do estado.

## 6. Segurança: Formulários (CSRF) e Upload de Arquivos
- [ ] Criar, editar e excluir um registro (ex.: anúncio em `/classifieds` ou lançamento em `/financial`) para validar requisições POST/PUT/DELETE com proteção **CSRF** ativa.
- [ ] Realizar upload de imagem (foto de perfil ou anúncio) e confirmar exibição correta na interface.
