# Software Factory ADE

**Agentes constroem em paralelo. Você decide o que entra.**

![Tela do Software Factory ADE numa conversa de demonstração: o tempo de trabalho do agente, o resumo, o código e os passos executados](docs/images/software-factory-ade.png)

## No capítulo de hoje: _O Preço do Merge_

Rafael, engenheiro de software, abre o computador. **Quarenta e sete pull requests esperam por ele.**

O primeiro diz: "testado". Mas testado... por quem?

A noite cai. O café esfria. A família janta sem ele. E no pull request quarenta e seis, a revelação:

> "Funciona na minha máquina."

Rafael respira fundo... e aprova. Sem ler.

Até que um dia, chega a IA. E os pull requests... **se multiplicam!**

Mas, não contente, Rafael pede ajuda à IA, que escreve o código, escreve os testes e escreve que está tudo certo. E quem confere? Rafael. Sozinho.

<sub>Rafael e os 47 pull requests são ficção. O resto deste README, não.</sub>

## A virada

Rafael não aceitou esse final. Naquela mesma noite, parou de aprovar no escuro e começou a construir.

- **Um quadro**, para todo pedido virar um card com critério que dá para observar.
- **Papéis separados**, para quem constrói nunca ser quem confere.
- **Travas em código**, porque pedir com jeitinho no prompt não segura ninguém.
- **Uma tela**, para acompanhar tudo isso acontecendo.

E uma regra para todos: **sem prova, nada passa.**

## Este é o Software Factory ADE

Um ambiente de desenvolvimento com agentes (ADE) que junta duas bases:

- **a interface do [T3 Code](https://github.com/pingdotgg/t3code)**: conversas, terminal, diffs e agentes, na web e no desktop;
- **o motor da [Software Factory](https://github.com/juliopessan/software-factory)**: quadro, papéis, gates e trilha de evidências.

Você escreve o pedido. Um orquestrador conduz dez papéis, do card ao pull request pronto. Depois, ele para e espera por você.

## Como funciona

```mermaid
flowchart LR
    P([Seu pedido]) --> T[Triagem]
    T --> B[Construção<br/>em fatias]
    B --> Q[QA e segurança]
    Q --> D[Docs]
    D --> R[PR pronto]
    R --> V{{Você revisa<br/>e mescla}}
    Q -. reprovou, até 2 vezes .-> B
```

**Só um abre o card.** O `chief-of-staff` recebe o pedido e distribui o trabalho. Pedido vago não vira código: volta para ser corrigido.

**Cada um na sua fatia.** Os agentes trabalham em paralelo, até cinco cards por onda, sem disputar o mesmo arquivo. Escrever fora da fatia é recusado.

**Quem constrói não confere.** O `builder` escreve; `qa` e `security` só leem. Todo pull request nasce em rascunho.

**Prova, não promessa.** Um PASS exige referência. Teste que não rodou é `NOT_RUN`, nunca "deve estar funcionando".

**Reprovou, volta para a construção.** No máximo duas vezes. Depois disso o card fica bloqueado e uma pessoa decide.

**E tudo aparece na tela.** Enquanto o agente pensa, você lê "Fatiando o card…" ou "Discutindo com o QA…". Quando termina, vê quanto tempo levou.

## A prova

| O que foi verificado                            | Resultado                                             |
| ----------------------------------------------- | ----------------------------------------------------- |
| Testes da Factory (24/12/2026, Linux)           | 659 rodados, 0 falhas, 4 pulados                      |
| Testes da Factory no Windows, pelo CI           | Passaram                                              |
| Pedir um merge em "Full access"                 | Recusado pela trava local, antes de chegar ao GitHub  |
| Editar o estado do quadro em "Full access"      | Recusado                                              |
| Ferramentas do T3 que criam ou comandam agentes | 20 negadas, com um teste que falha se a proteção sair |

Os testes da base do T3 estão em [`UPSTREAM.md`](UPSTREAM.md), inclusive os que falharam e por quê.

## E o que ainda não está pronto

Novela boa não esconde o vilão:

- **Não há caso de uso real para contar.** A fábrica foi montada e testada, mas nenhum produto saiu dela neste repositório.
- **O check `product-tests` cobre só parte do produto.** Ele roda os testes unitários e de Chromium de `apps/web` (o projeto `render-scenarios` fica fora) e os da leitura do quadro no servidor (`apps/server/src/factory`). Os demais testes do servidor, o desktop e o mobile ficam fora e contam como `NOT_RUN`, nunca como aprovados.
- **As travas são cinto de segurança, não cofre.** A parede final é a proteção da `main` no GitHub, e o CI fica vermelho se ela não estiver de pé.
- **O comando `t3` no terminal ainda consegue criar conversas com agentes.** Só as ferramentas internas equivalentes estão negadas.
- **O Windows nativo é experimental.**
- **Os ícones, o app mobile e parte dos textos** ainda são do T3 Code.

## Aqui a máquina para

A Factory não mescla, não aprova pull request e não força push. Ela entrega o trabalho pronto, com a evidência ao lado.

**Quem decide é você.**

## Comece aqui

Você precisa de:

<!-- prettier-ignore -->
| Ferramenta | Versão | Para quê |
|---|---|---|
| Node.js e pnpm | as de `package.json` | instalar, compilar e iniciar a interface |
| [Vite+](https://viteplus.dev/guide/) (`vp`) | 1.4.0 (testado) | rodar os comandos do projeto |
| Python | 3.13 (testado) | linha de comando, travas e MCP da Factory |
| Git | 2.38+ | um worktree por card e prova de merge |
| [Claude Code](https://claude.com/product/claude-code) | autenticado com `claude auth login` | dar vida aos agentes da Factory |
| [GitHub CLI](https://cli.github.com) | autenticado com `gh auth login` | abrir pull requests e conferir o CI |

**1. Baixe e instale**

```bash
git clone https://github.com/juliopessan/software-factory-ade.git
cd software-factory-ade
vp i
```

**2. Confira a máquina.** O diagnóstico só lê; ele diz o que falta e como resolver.

```bash
python3 factory/doctor.py --text
```

**3. Compile e abra**

```bash
vp run --filter t3 --filter @t3tools/web build
node apps/server/dist/bin.mjs serve
```

**4. Faça o primeiro pedido.** Abra o endereço que aparece no terminal, adicione esta pasta como projeto e escolha Claude. A conversa já começa com o `chief-of-staff`:

```text
/factory <seu pedido, com um critério que dê para observar>
```

`/factory-status` mostra o quadro e `/factory-wave` roda uma onda de cards em paralelo. O [modelo de pedido](docs/specs/templates/feature.md) ajuda a escrever um bom critério.

> [!IMPORTANT]
> Mantenha as conversas em **Local**. O quadro não é versionado e aparece vazio em um worktree criado pela interface.

## Para se aprofundar

| Quero...                                               | Leia                                                       |
| ------------------------------------------------------ | ---------------------------------------------------------- |
| Entender cada regra e onde ela é aplicada              | [`factory-spec.md`](docs/specs/factory-spec.md)            |
| Ver como os agentes raciocinam e trabalham em paralelo | [`harness-playbook.md`](docs/specs/harness-playbook.md)    |
| Preparar um time com Mac e Windows                     | [`team-setup.md`](docs/specs/team-setup.md)                |
| Saber o que roda no CI                                 | [`ci-cd.md`](docs/specs/ci-cd.md)                          |
| Usar a interface: permissões, atalhos, acesso remoto   | [`docs/user/`](docs/user)                                  |
| Mexer no código da interface                           | [`docs/internals/overview.md`](docs/internals/overview.md) |
| Saber o que veio do T3 e o que mudou                   | [`UPSTREAM.md`](UPSTREAM.md)                               |

## Créditos

A interface é o [T3 Code](https://github.com/pingdotgg/t3code), da T3 Tools Inc., sob [licença MIT](LICENSE). Os avisos de terceiros estão em [`third-party-licenses/`](third-party-licenses). Este projeto é independente e não é mantido pela equipe do T3 Code: para instalar o original, vá ao repositório deles.

---

E o Rafael? O pull request quarenta e sete chegou com o CI verde e a evidência ao lado. Ele leu, decidiu e fechou o computador.

**Hoje, ele janta em casa.**
