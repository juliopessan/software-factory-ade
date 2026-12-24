# Origem do T3 Code

|         |                                                                                                                                                                                     |
| ------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Fonte   | [juliopessan/t3code](https://github.com/juliopessan/t3code), fork de [pingdotgg/t3code](https://github.com/pingdotgg/t3code)                                                        |
| Commit  | `a9e709f15f825cacac1b6d665fa1920c328d68b7` (2026-11-07)                                                                                                                             |
| Licença | MIT, T3 Tools Inc. (`LICENSE`). Avisos de terceiros mantidos: `third-party-licenses/`, `third-party-licenses.config.json` e os `LICENSE*`/`THIRD_PARTY_NOTICES*` dentro dos pacotes |

O commit "importa a base do T3 Code" tem a árvore da origem sem `.repos/` e sem nenhuma outra mudança. As adaptações vêm nos commits seguintes. Para conferir, com a origem adicionada como remoto `t3`:

```bash
git diff a9e709f15f825cacac1b6d665fa1920c328d68b7 <commit da importação> -- . ':!.repos'
```

## O que mudou em relação à origem

### `.repos/` ficou fora

São 24.126 arquivos (248 MB) de código de terceiros, só para consulta. Nada em `apps/`, `packages/`, `infra/` ou `scripts/` importa de lá: fora as listas de exclusão, só o usam o script que o cria e o `AGENTS.md`. O CI do próprio T3 também não o baixa (`!/.repos/`). Instalação, compilação e testes abaixo rodaram sem ele.

Para tê-lo localmente (está no `.gitignore`): `vp run sync:repos`.

### Workflows desativados

Os 24 workflows foram movidos de `.github/workflows/` para `.github/workflows-upstream/`, pasta que o GitHub Actions ignora. O conteúdo não mudou.

- **Publicam ou fazem deploy:** `release`, `release-desktop`, `publish-aur`, `deploy-relay`, `relay-preview`, `relay-preview-cleanup`, `web-preview`, `desktop-macos-preview`, `desktop-macos-preview-publish`, `mobile-android-apk`, `mobile-eas-preview`, `mobile-eas-preview-fork`, `mobile-eas-production`. O `release` roda por agenda a cada 30 minutos.
- **Dependem de runners ou segredos do T3:** `ci`, `windows-tests`, `mobile-showcase-screenshots`.
- **Cuidam da comunidade ou do processo do T3:** `pr-vouch`, `pr-size`, `issue-labels`, `stale-needs-more-info`, `mobile-fingerprint-check`, `mobile-fingerprint-label`, `agent-context-budget`, `thread-transfer-report`.

Três testes que leem esses arquivos e o `knip.jsonc` apontam para a pasta nova. Os documentos do T3 (`docs/operations/`, `infra/relay/README.md`) ainda citam o caminho antigo. Ativar um workflow é movê-lo de volta, depois de revisar gatilhos, permissões e segredos.

### Visual próprio (web e desktop)

- **Nome:** `packages/shared/src/productName.ts` é o ponto único. O título, a abertura e o manifesto são estáticos, e `apps/web/src/branding.test.ts` falha se divergirem. Textos internos e o app mobile ainda dizem "T3 Code".
- **Identidade técnica mantida:** `t3code://`, `com.t3tools`, `~/.t3` e o nome nativo do Electron. No macOS, a chave das credenciais salvas depende desse nome.
- **Tema Ledger:** fica em `packages/shared/src/themePalettes.ts` e é o padrão de quem ainda não escolheu tema. `apps/web/index.html` repete as cores e o padrão para a abertura, com paridade testada em `themeBoot.test.ts`.
- **Verbos e tempo de pensamento:** `apps/web/src/components/chat/thinkingStatus.ts`.

### O que ficou como estava e merece atenção

- `.task-cache.json` aponta para o cache remoto privado do T3. Sem credencial, o build usa só o cache local.
- O servidor envia telemetria de uso ao T3. Para desligar: `T3CODE_TELEMETRY_ENABLED=false`.

## Verificação (24/12/2026, Linux, Node 26.12.1, pnpm 12.14.0, vite-plus 1.4.0, sem `.repos/`)

| Comando                                           | Resultado                                                                                                                       |
| ------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------- |
| `vp i`                                            | OK                                                                                                                              |
| `vp run --filter t3 --filter @t3tools/web build`  | OK                                                                                                                              |
| `vp run build:desktop`                            | OK, 5/5 (exige `libsecret-1-dev` e `pkg-config`)                                                                                |
| `vp run typecheck`                                | OK, 40/40                                                                                                                       |
| `node apps/server/dist/bin.mjs serve --port 4790` | "T3 Code server is ready"; HTTP 200 com a página web                                                                            |
| `node --test .github/scripts/*.test.cjs`          | 47/47                                                                                                                           |
| Testes por pacote (`vp test run`)                 | 35 pacotes e apps: 24.440 testes passaram e 12 falharam por causa do contêiner (tabela abaixo). Nenhuma falha envolve `.repos/` |
| `vp run build` (todos os apps)                    | **Falhou** só em `apps/marketing`, que busca as estrelas de `pingdotgg/t3code` na API do GitHub (401 neste ambiente)            |
| Apps iOS e Android                                | **NOT_RUN**: exigem Xcode ou Android SDK                                                                                        |

As 12 falhas vêm do contêiner usado, não do código:

| Teste                                                 | Causa no ambiente                                                                  |
| ----------------------------------------------------- | ---------------------------------------------------------------------------------- |
| `scripts/install.test.ts` (4)                         | o `rm` do contêiner é um invólucro que não funciona com o `PATH` restrito do teste |
| `RepositoryIdentityResolver` (2) e `GitVcsDriver` (1) | o git do contêiner troca `git@github.com:` por `https://github.com/`               |
| `apps/server/src/cli/theme.test.ts` (2)               | usam `chmod` para negar acesso, e root ignora permissões                           |
| `GitVcsDriverCore` (1)                                | faltava `ssh-keygen`; passou depois de instalar `openssh-client`                   |
| `DesktopTelemetryReceiver` (1)                        | o contêiner injeta uma autoridade certificadora própria                            |
| `apps/server/src/cli/pair.test.ts` (1)                | o contêiner não tem IPv6                                                           |

## Como atualizar

Escolha um novo commit da origem, compare com o atual, traga a diferença em um PR próprio e atualize a tabela do topo. Workflows novos entram em `.github/workflows-upstream/`.
