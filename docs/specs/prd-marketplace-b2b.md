# PRD Template

> **SPEC-base de todo desenvolvimento.** Padrão inicial: cada feature daqui vira card da Software Factory pelo template
> [`templates/feature.md`](templates/feature.md). Origem: workshop "Mercur Marketplace B2B" (FIND, 02/12/2026).
> O material de origem (PDF) **não** fica no repositório; este documento é a referência para o time.

## 0. Como usar
1. **SPEC → Épico → Feature → Card.** Cada feature da seção 5 vira um `/factory <pedido>` com o critério observável já escrito.
2. **Números são hipóteses até validar.** Taxas, prazos e regras fiscais vêm do "Stripe Connect Brasil Blueprint v1.0" (a confirmar com a Stripe) e do blog do Mercur (visão do fabricante). Feature com dinheiro ou fisco tem gate humano com responsável de negócio/tributário.
3. **Rótulos:** **[NATIVO]** já existe no Mercur · **[CONFIG]** só configuração · **[EXTENSÃO]** código nosso em `src/` · **[DECISÃO]** depende da seção 10.
4. **Este arquivo é versionado.** Mudança de regra = PR em rascunho alterando este PRD (nunca só no chat).

## 1. Visão e problema
- **Visão:** marketplace B2B do universo tributário, fiscal e financeiro. Empresas compram software e serviços de vários fornecedores numa única compra, com a FIND como operadora e vendedora oficial.
- **Problema:** seleção e contratação hoje por e-mail e planilha: sem funil, sem critério comparável, sem trilha da decisão, sem repasse automático.
- **Por que Mercur:** código nosso (MIT), roda na nossa infraestrutura, sem percentual do GMV, mais de 60 módulos prontos.
- **Contrapartida:** exige time de desenvolvimento ou parceiro de implementação. A Software Factory é o multiplicador.

## 2. Personas e superfícies
| Persona | Superfície | Escopo de API |
|---|---|---|
| Empresa compradora | Loja (Next.js 15, pt-BR/en, Brasil padrão) | `/store/*` (público) |
| Fornecedor (seller) | Painel do Vendor (`@mercurjs/vendor`) | `/vendor/*` (escopo do seller) |
| Operador FIND | Painel do Admin (`@mercurjs/admin`) | `/admin/*` (restrito por papel) |
| Serviços (ERP, PIM, agentes de IA) | `@mercurjs/client` tipado | conforme o papel |

## 3. Linha de base
- **Stack:** Medusa 2.10, PostgreSQL, Redis, arquivos em S3/MinIO; Mercur como plugin (`withMercur()`, um processo Node); requisição = rota → workflow → módulo.
- **Módulos em uso:** `b2c-core`, `commission`, `requests`, `reviews`, `algolia`, `resend`, `stripe-connect`.
- **Integrações:** Stripe Connect (pagamento/repasse), Algolia (busca), Resend (e-mail), TalkJS (mensagens), S3/MinIO (arquivos).
- **Já nativo:** onboarding do vendedor com status (pendente → aberta → suspensa → encerrada); equipe do vendedor; produto mestre e ofertas; aprovação de alterações; carrinho multi-vendedor (um pedido por vendedor); comissão (regra mais específica vence; fixa ou percentual); devoluções; promoções; avaliações; motor de workflows (20+ grupos com pontos de extensão); isolamento por vendedor.
- **Lacuna crítica:** contas de empresa, carrinho compartilhado e RFQ **não estão ativos** no `b2c-core` → [DECISÃO].

## 4. Arquitetura de extensões (sem alterar o núcleo)
| Bloco | Uso no domínio |
|---|---|
| Módulo (entidade + tabela + serviço) | RFP, Proposta, Demanda, PerfilTributário, DocumentoFiscal, Retenção |
| Link (`defineLink`) | RFP ↔ vendedor/categoria; DocumentoFiscal ↔ pedido |
| Workflow (passos com compensação) | aprovar seller e criar conta de repasse; emitir NFS-e após captura |
| Rota de API | escopos store, vendor, admin |
| Subscriber / tarefa agendada | lembrete de prazo; expiração de autorização |
| Tela nos painéis | quadro de demandas; comparação de propostas |

**Regras:** dinheiro sempre em centavos (inteiro), arredondamento é decisão explícita; webhooks idempotentes pela chave do evento do provedor; pagamento, imposto, fiscal e notificação atrás de interface de provedor substituível.

## 5. Épicos e features
### E1 — Onboarding e aprovação do Seller [EXTENSÃO sobre NATIVO]
| ID | Feature | Critério observável |
|---|---|---|
| F1.1 | Autocadastro com dados da empresa | Conta nasce `pendente`; sem aprovação, publicar devolve 403. |
| F1.2 | Documentos (CNPJ, certidões) | Upload em S3; CNPJ com dígito verificador inválido → 422. |
| F1.3 | Análise por checklist no admin | Aprovar / devolver / recusar; cada decisão registra autor e motivo. |
| F1.4 | Aprovar cria conta Stripe Express | Workflow com compensação: falha na criação reverte o status, nada órfão. |
| F1.5 | Loja ativa | Publica só após `charges_enabled` na Stripe. |

### E2 — Pagamento e repasse (Stripe Connect Express, FIND vendedora oficial)
| ID | Feature | Critério observável |
|---|---|---|
| F2.1 | Autorização sem captura | Carrinho de R$ 5.000 gera **uma** autorização de R$ 5.000 e nenhuma cobrança. |
| F2.2 | Aceite em 72 h por pedido | Não aceito em 72 h → cancela e libera a autorização (relógio simulado). |
| F2.3 | Captura na janela | Captura até **7 d − 24 h** após autorizar; depois disso cancela e notifica. |
| F2.4 | Transferência por fornecedor | A R$ 2.000 + B R$ 3.000, comissão 15% → **A R$ 1.700, B R$ 2.550, FIND R$ 750**. |
| F2.5 | Margem líquida | R$ 1.000 no cartão: Stripe R$ 40,29 (3,99% + R$ 0,39), fornecedor R$ 850,00, FIND R$ 109,71. |
| F2.6 | Serviços longos | Aceite formal separado da execução (autorização expira em 7 dias). |
| F2.7 | Contestações | Vira caso no admin com prazo; taxa de US$ 15 e risco com a FIND. |
| F2.8 | Acima de R$ 50 mil | Checkout bloqueia Stripe e direciona a pagamento direto ao fornecedor [DECISÃO]. |

### E3 — Fiscal brasileiro [EXTENSÃO] (Stripe não emite nota nem retém)
| ID | Feature | Critério observável |
|---|---|---|
| F3.1 | NFS-e (Focus NFe) após captura | Captura dispara emissão; falha do provedor → retry idempotente, sem nota duplicada. |
| F3.2 | Retenções IRRF, CSLL, PIS, COFINS, ISS | Motor de regras versionado ajusta o repasse; caso R$ 10.000 → R$ 7.197,39 vira teste **só após validação do tributário**. |
| F3.3 | Recibo PDF | PDF com CNPJ e descrição do serviço, ligado ao pedido. |
| F3.4 | Exportações contábeis | SPED, DCTFWeb, EFD-Reinf no formato acordado com a contabilidade (sistema externo). |
| F3.5 | Provedor fiscal substituível | Trocar Focus NFe por Asaas sem mexer nos workflows. |

### E4 — Software selection por RFP [EXTENSÃO]
Abertura → requisitos com pesos → convite por categoria → propostas padronizadas no vendor → comparação por critério → decisão registrada.
**Critério:** RFP com 3 propostas gera nota ponderada reproduzível (mesma entrada, mesma nota) e trilha da decisão.

### E5 — Gestão de demandas [EXTENSÃO]
Captura → triagem (tema, porte, urgência) → encaminhamento → proposta → execução com marcos → encerramento com avaliação.
**Critério:** toda mudança de etapa notifica os envolvidos e fica no histórico; não existe demanda sem dono.

### E6 — Perfil tributário e recomendação [EXTENSÃO]
Perfil com regime, porte e ERPs. **Critério:** recomendação determinística e explicável ("recomendado porque…").

### E7 — Recursos B2B [DECISÃO]
Contas de empresa, carrinho compartilhado, carteira/ledger, RFQ. Confirmar com o Mercur a edição de cada um antes de decidir comprar × construir.

### E8 — Meios de pagamento BR
Cartão pronto · Boleto (1–3 dias úteis) · Pix só por convite (US$ 3.000/transação, US$ 10.000/mês por comprador; pedir convite já) · TED não suportada · Asaas em paralelo (Pix sem convite, NFS-e integrada).

### E9 — Conciliação e relatórios [Enterprise ou EXTENSÃO]
Ledger de partidas dobradas (pendente, a pagar, pago) conciliado com o provedor.
**Critério:** transferências + comissão retida + taxas = total capturado, por pedido.

### E10 — UX de espera e "pensando" [EXTENSÃO]
| ID | Feature | Critério observável |
|---|---|---|
| F10.1 | Indicador no chat/assistente | Estados distintos `digitando` / `pensando` / `transmitindo`; texto mostra a etapa real vinda do workflow; aparece em ≤ 150 ms; após 10 s mostra "etapa X de Y". |
| F10.2 | Acessibilidade e desempenho | `prefers-reduced-motion` vira texto estático; `aria-live="polite"` sem roubar foco; anima só `transform`/`opacity`; sem regressão de CLS; erro/timeout para a animação e oferece "tentar de novo". |

Efeitos (shimmer, pontos, cursor de streaming) como tokens de design (duração, easing) no design system.

### E11 — Automação de navegador e E2E
| ID | Feature | Critério observável |
|---|---|---|
| F11.1 | Suíte Playwright no CI | Job `e2e`: checkout multi-vendor, aprovação de seller, isolamento de vendor; falha anexa trace como artefato. |
| F11.2 | Playwright MCP para o qa | Só no perfil qa do `.mcp.json`; allowlist do `bash_guard` inalterada. |
| F11.3 | Spike computer use × browser use | 1 dia, jornada de onboarding com upload: sucesso, tokens, tempo → decide se entra e para qual papel. |
| F11.4 | Teste visual das animações | Snapshot Playwright com reduced-motion ligado e desligado. |

## 6. Requisitos não funcionais
- **Isolamento:** vendor nunca lê dado de outro; cada rota `/vendor/*` tem teste de acesso cruzado.
- **Auditoria:** trilha imutável (quem, o quê, antes/depois) em aprovações, comissões, repasses e emissões.
- **Idempotência:** todo webhook (Stripe, fiscal) processado no máximo uma vez.
- **LGPD:** dados de pessoa física minimizados; KYC fica na Stripe (Express).
- **i18n:** pt-BR padrão e en; moeda BRL.
- **Segredos:** nunca no repositório; agentes só com chaves de teste/sandbox.

## 7. Context engineering e economia de tokens (determinístico)
Na assinatura, o custo é o limite de uso: menos tokens por card = mais cards por janela. A compactação automática do Claude Code é gerada pelo modelo (não determinística); o que tornamos determinístico é **o que entra no contexto** e **o checkpoint que substitui o histórico**.

### 7.1 Princípios
1. **Estado no disco, não no contexto.** Cards, specs, reports e trilha são a memória; qualquer sessão se reconstrói a partir deles.
2. **Context pack por papel:** função pura `brief(card, papel)` (critério, fatias, arquivos-alvo, tipos/contratos, última evidência). Ordem estável, sem timestamp → mesmos bytes → acerto de cache de prompt.
3. **Teto por papel** em `factory/config.json`: builder 12k · qa 6k · security 6k · docs 8k · orquestrador 20k de base.
4. **Relatório, não transcrição:** subagente devolve o JSON do schema; o orquestrador nunca absorve o histórico dele.

### 7.2 Limiar e compactação determinística
- `context.compact_at_tokens = 400000` e `context.warn_at = 0.5`. 400k só com janela de 1M; com janela de 200k, ~160k (80%). É parâmetro, não constante.
- Ao cruzar o limiar: `checkpoint(card)` = snapshot do card + decisões da trilha + perguntas abertas + `git diff --stat` + próximo passo. O hash vai para a trilha; a sessão recomeça (ou `/compact`) a partir do checkpoint, não de resumo livre.
- **Gatilho:** hook que mede uso de tokens. **A confirmar** quais eventos/campos o hook recebe → primeiro card técnico (spike de 1 dia).

### 7.3 Alavancas de compressão (maior → menor)
1. Modelo por papel (campo `model` do agente): leve para leitura/checagem, médio para builder, maior só para o orquestrador.
2. MCP por papel: schema de ferramenta custa tokens em todo turno; cada papel só vê o que usa.
3. `CLAUDE.md` enxuto; detalhes em `docs/specs/`, lidos sob demanda.
4. Wiki (OpenWiki) como conhecimento comprimido: ler a página antes de explorar o código.
5. Saídas limitadas: testes só com falhas; `git diff --stat` antes do diff; leitura por trecho; buscas com limite.
6. Navegador: árvore de acessibilidade → DOM resumido → screenshot (o mais caro; teto por card).
7. Métricas na trilha: tokens por card e papel, compactações, acerto de cache.

### 7.4 Spinner verbs da Factory
Verbos do indicador de progresso (`spinnerVerbs` em `.claude/settings.json`, modo `append`/`replace`; **confirmar nome e modos na versão em uso**). Só cosméticos: nenhum verbo pode sugerir estado que não aconteceu ("Aprovando", "Fazendo merge", "Publicando", "Deploy" são proibidos — invariantes 4 e 5). Sugestão: "Triando o pedido", "Fatiando caminhos", "Conferindo o gate", "Lendo a trilha", "Compilando evidência", "Calculando comissão", "Conciliando repasse", "Escrevendo a wiki".

## 8. Ferramentas e MCPs
| Necessidade | Recomendação | Papel | Status |
|---|---|---|---|
| Plataforma | MCP do Mercur + `@mercurjs/client`/`types` | builder, qa | Citado na origem; validar escopo |
| Docs Medusa | MCP de docs do Medusa, se existir | builder | Verificar |
| Pagamentos | MCP oficial da Stripe, **só modo teste** | builder (E2), qa | Verificar; chave via credencial |
| Busca | MCP da Algolia ou API | builder | Verificar |
| E-mail | MCP da Resend ou API | builder | Verificar |
| Fiscal | Focus NFe (REST, sandbox); **MCP fino nosso**: emitir, consultar, cancelar | builder (E3), qa | A construir |
| Pagamento alternativo | Asaas (REST) | spike | A avaliar |
| Banco (dev) | MCP Postgres **somente leitura**, base de dev | qa, security | Nunca produção |
| E2E | Playwright (testes) + Playwright MCP | qa | Disponível |
| Exploração visual | Computer use (ferramenta da API, não MCP) | qa isolado | Avaliar no F11.3 |
| Agente de navegador | Browser use | qa isolado | Avaliar no F11.3; fora por padrão |
| Design | Figma MCP | frontend | Opcional |
| Deploy | Vercel MCP só se a loja for para a Vercel (origem indica infra própria) | integrations | Opcional |
| SSO (Enterprise) | Microsoft Learn MCP (Azure AD/OIDC) | security | Opcional |
| Mensagens | TalkJS por SDK | — | Sem MCP |
| GitHub | **CLI `gh`, sem MCP.** GitHub MCP só se faltar algo, em modo somente leitura e com toolsets mínimos | integrations (escrita); qa, pr-review (leitura) | Não necessário hoje |
| Azure DevOps | **CLI `az boards`, sem MCP.** Azure DevOps MCP só se faltar algo, com domínio `work-items` e sem escrita em repos/pipelines | integrations | Não necessário hoje |

**Regras de MCP e automação de navegador**
1. Cada MCP entra no `.mcp.json` e na allowlist do `bash_guard` **por papel**.
2. Chaves só por credencial do ambiente; nunca credencial de produção.
3. Escrita externa (Stripe, Focus NFe) só em sandbox; em produção, sempre gate humano.
4. Playwright no CI é a **única** automação de navegador que vira evidência `PASS` (com `--ref`). Computer use, browser use e Playwright MCP são exploratórios: geram achados e specs Playwright, nunca `PASS`.
5. Ciclo: exploração → achado → teste Playwright determinístico → CI → evidência `ci`.
6. Prazos (72 h, 7 dias) só com relógio simulado (`page.clock`); agente não espera prazo real.
7. Navegador do agente sem sessão pessoal logada; contas de teste.
8. GitHub e Azure DevOps ficam na CLI: o `bash_guard` inspeciona cada comando e barra merge, approve e force-push. Ferramenta MCP não passa pelo `bash_guard`; se um dia entrar, vai somente leitura, com toolsets mínimos, só no papel que precisa e com `permissions.deny` explícito para merge, review, push de arquivos e escrita de workflow.

## 9. Métricas de sucesso
- **Produto:** tempo autocadastro → loja ativa; RFPs abertas/decididas; aceite em 72 h; contestações por mil pedidos; NFS-e sem retry.
- **Financeiro:** margem líquida real × 15% (~11% esperado no cartão); divergência de conciliação = 0.
- **Engenharia:** tokens por card; cards por janela de uso; retrabalho por card (máx. 2); evidência `ci` em 100% dos cards entregues.

## 10. Decisões em aberto
| Decisão | Bloqueia | Dono sugerido |
|---|---|---|
| Ordem das extensões (recomendado: **onboarding primeiro**, E2/E3 dependem) | E1, E4, E5 | Produto |
| Open Source × Enterprise (cotação) | E7, E9 | Produto + financeiro |
| Provedor fiscal, escopo e validação das alíquotas | E3 | Tributário |
| Contas de empresa e RFQ (confirmar com o Mercur) | E7 | Produto |
| Arredondamento do centavo na divisão | E2, E9 | Financeiro |

## 11. Ordem sugerida
1. Spike de context engineering (seção 7.2) e spike F11.3, em paralelo.
2. E1 (onboarding) junto com F11.1 (E2E no CI desde o primeiro fluxo).
3. E2 → E3 → E9; E4/E5/E6 conforme a decisão de ordem.

## 12. Template de feature
Use [`templates/feature.md`](templates/feature.md). Um card por feature; critério verificável por teste/CI.
