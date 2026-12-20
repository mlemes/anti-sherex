# Anti-Sherex

**Defina um limite de recursos para toda a equipe de agentes de programação e interrompa a execução quando o progresso parar.** O Anti-Sherex é uma biblioteca Python com uma interface de linha de comando (CLI). Antes de cada ação, o supervisor verifica o orçamento disponível e decide se a ferramenta pode rodar. Essa decisão fica fora do modelo de IA.

O nome vem de relatos envolvendo o streamer brasileiro El Gato. Segundo esses relatos, um agente autônomo teria instalado o ShareX e gerado cerca de 8 mil capturas de tela, ocupando 28 GB. **Esses números não foram verificados de forma independente.** A simulação deste projeto usa dados sintéticos.

O Anti-Sherex é um projeto da comunidade, sem vínculo com El Gato, OpenAI, Anthropic ou ShareX.

## Como funciona

```mermaid
flowchart LR
    A[Agente e subagentes] --> B[Intermediário de confiança]
    O[CLI do operador] --> S
    B --> S[Supervisor]
    S <--> D[(Registro privado da tarefa em SQLite)]
    D --> J[Auditoria em JSONL sem dados sensíveis]
    S -->|Reserva aprovada| T[Ferramenta ou captura de tela]
    T --> V[Medição e validação independentes]
    V -->|Consumo real| S
    S -->|Bloqueio| I[Relatório de incidente]
```

Cada tarefa tem um diretório privado e um banco SQLite. O agente principal e todos os subagentes registrados compartilham os mesmos contadores, histórico de evidências e mecanismo de bloqueio.

Antes de executar uma ação, o supervisor reserva o máximo de recursos que ela pode consumir. O SQLite usa `BEGIN IMMEDIATE` para processar uma reserva por vez. A ferramenta roda sem manter o banco bloqueado para escrita. Ao final, o supervisor ajusta a reserva ao consumo real. Chamadas e capturas contam mesmo quando falham.

**Segurança na implantação** — O sistema que hospeda o supervisor deve intermediar todas as operações e impedir que o agente acesse o estado do supervisor, as credenciais do operador, a política, os caminhos dos executáveis e as ferramentas sem supervisão. A CLI executa subprocessos com as permissões do usuário atual. Use-a diretamente apenas com programas confiáveis. Consulte o [modelo de ameaças](docs/threat-model.md) antes de implantar.

## Instalação e primeiros passos

O Anti-Sherex requer Python 3.11 ou superior com SQLite. A instalação inclui PyYAML e Pillow. Para instalar diretamente do GitHub, execute

```sh
python -m pip install "git+https://github.com/mlemes/anti-sherex.git@v0.1.0"
```

Para testar os exemplos a partir de uma cópia local do repositório no Linux ou macOS, execute os comandos abaixo na raiz do projeto.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
anti-sherex --task demo init --policy examples/demo.yaml
anti-sherex --task demo doctor
anti-sherex --task demo run --policy examples/demo.yaml -- echo ready
anti-sherex --task demo status
anti-sherex --task demo report
python examples/metered.py
```

**Guarde em segredo o valor de `reset_secret` exibido por `init`.** O supervisor armazena apenas o hash dessa credencial.

A demonstração permite apenas `echo ready`. A CLI descarta a saída do subprocesso e retorna um JSON com o código de saída e o consumo de recursos. Para ver o bloqueio em ação, repita o comando `run` mais duas vezes sem apresentar evidências de progresso. O supervisor negará a terceira solicitação. Execute `anti-sherex --task demo report` para consultar o motivo, os contadores e a recomendação de recuperação.

### Tarefas e subagentes

Use um identificador novo para cada tarefa e mantenha o mesmo identificador nas novas tentativas e delegações. Ele deve começar com uma letra ASCII ou um dígito e pode conter até 64 caracteres entre letras ASCII, dígitos, sublinhados e hífens. O diretório privado padrão é `$HOME/.anti-sherex`. Para alterá-lo, informe `--root /private/path` antes do subcomando.

| Comando | Função |
| --- | --- |
| `spawn` | Registra um subagente e reserva uma vaga, sem iniciar um processo |
| `spawn --agent ID` | Registra um subagente sob a responsabilidade do agente indicado |
| `run --agent ID -- ...` | Executa uma ação em nome do agente indicado |
| `retire --agent ID` | Libera a vaga de um agente que terminou o trabalho |

## Configuração e permissões

A [política padrão em YAML](policies/default.yaml) bloqueia subprocessos até que o operador aprove o comando e seus argumentos exatos. Ao iniciar a tarefa, informe apenas os valores que deseja alterar. A validação rejeita chaves desconhecidas, chaves duplicadas e valores inválidos. A política resultante fica fixa durante a tarefa. Se você informar `run --policy`, a política deverá coincidir com a registrada.

Os valores abaixo são pontos de partida. Ajuste-os ao tipo de trabalho.

| Configuração | Padrão | Significado |
| --- | ---: | --- |
| `limits.tool_calls` | 200 | Total de chamadas compartilhado por todos os agentes |
| `screenshots_per_task`, `screenshots_per_minute` | 20, 10 | Tentativas por tarefa e por janela móvel de 60 segundos, incluindo duplicatas |
| `temporary_storage_mb`, `artifact_ttl_seconds` | 100, 86400 | Espaço reservado ou ocupado em MiB e prazo de retenção das imagens em segundos |
| `execution_seconds`, `action_seconds` | 3600, 60 | Duração máxima da tarefa desde a criação e de cada ação, em segundos |
| `seconds_without_checkpoint` | 600 | Tempo máximo desde a criação ou o último progresso comprovado |
| `consecutive_failures`, `actions_without_progress` | 3, 5 | Falhas consecutivas e ações exploratórias sem progresso |
| `concurrent_agents`, `total_spawned_agents` | 4, 10 | Agentes ativos incluindo o principal e total de subagentes criados |
| `tokens`, `cost_microusd` | `null` | Limites opcionais de tokens e custo em milionésimos de dólar para integrações com medição |
| `detection.window`, `repetitions` | 12, 3 | Tamanho do histórico recente e número de ocorrências que aciona o bloqueio |
| `low_efficiency_streak`, `min_efficiency` | 4, 0 | Número de medições consecutivas de eficiência igual ou inferior ao limite e valor desse limite |
| `similarity_bits` | 4 | Distância de Hamming máxima entre os hashes perceptuais |
| `circuit_breaker.enabled`, `require_approval_to_reset` | `true` | Ambos devem permanecer ativados nesta versão |

Em cada entrada de `permissions.commands`, defina `argv` com a lista exata de argumentos e `capabilities` com as permissões aprovadas pelo operador. Por padrão, a instalação de software (`software_installation`) e o acesso à rede externa (`external_network`) exigem aprovação explícita. A elevação de privilégios (`privilege_escalation`) é proibida. Os valores aceitos são `approval_required` e `deny`. A proibição tem prioridade.

Declare todos os efeitos do comando. O supervisor faz verificações adicionais para alguns executáveis conhecidos, mas o nome de um programa não basta para prever seu comportamento. Use caminhos absolutos confiáveis ou nomes disponíveis no caminho de busca padrão da plataforma. No Windows, informe o caminho absoluto de um arquivo `.exe`.

Use `validation: true` apenas em verificações de aceitação confiáveis e protegidas contra alterações pelo agente. O primeiro sucesso de cada verificação conta como um marco. O sucesso de um comando comum, por si só, não comprova progresso. Nunca inclua credenciais na política ou em `argv`.

## Integração com um sistema de confiança

Consulte o [exemplo com medição de consumo](examples/metered.py). Crie uma tarefa com `Supervisor.create(root, task)` ou reabra uma tarefa existente com `Supervisor(root, task)`.

1. Autorize a operação e gere sua assinatura no intermediário. Registre cada subagente com `spawn(parent)`. Mantenha a escolha do caminho do banco e a produção de evidências sob controle do sistema de confiança.
2. Chame `reserve(argv, agent=..., strategy=..., tokens=..., cost=..., storage=...)` com os limites máximos. Imponha esses limites também na ferramenta ou no provedor. Consulte `remaining(ticket)` antes de começar. Se receber `Blocked`, pare. Quando todas as vagas estiverem ocupadas, aguarde a conclusão das ações em andamento.
3. Chame `finish(ticket, success=..., error=..., evidence=..., consumption=..., tokens=..., cost=..., storage=...)` uma única vez com o consumo real. Valores omitidos contam como zero. Informe o armazenamento em bytes e o custo em milionésimos inteiros de dólar. A função `budget.estimate_cost` arredonda para cima e usa tarifas de entrada e saída em milionésimos de dólar por milhão de tokens. Só informe tarifas confiáveis e aplicáveis à operação. A CLI e o hook não recebem automaticamente os dados de cobrança ou de uso de tokens do provedor.
4. Envie uma observação por vez por meio de um avaliador confiável. Ele pode informar testes com falha (`failures`), erros (`errors`), perda (`loss`), uma métrica própria (`metric`, com `name` e `value`) ou um marco validado (`milestone`).

### Como o supervisor avalia o progresso

Nas métricas numéricas, valores menores indicam melhora. A primeira medição define a referência e deixa o progresso como desconhecido. Só um novo melhor resultado ou um novo marco validado atualiza o ponto de controle. A eficiência é calculada por `(perda anterior - perda atual) / consumo incremental`. A unidade de consumo padrão é uma ação.

Um avaliador personalizado `evaluator(metrics, evidence, consumption)` pode atualizar as métricas privadas em JSON e retornar `(status, efficiency_or_None)`. Os estados possíveis são `progress` (progresso), `stalled` (estagnação) e `unknown` (desconhecido). Use o mesmo avaliador confiável sempre que reabrir a tarefa.

O supervisor identifica comandos idênticos ou equivalentes após normalização, reutilização de estratégias, erros recorrentes e dois ciclos consecutivos com a mesma sequência de ações. Quando há progresso comprovado, o supervisor limpa as assinaturas antigas. Ações com resultado desconhecido consomem a margem de exploração. Edições de arquivos e declarações do agente, isoladamente, não comprovam avanço.

### Capturas de tela

Use `s.capture(callback, max_bytes=...)` com uma função confiável que respeite os limites e devolva os bytes de uma imagem PNG estática de até 16 megapixels. O supervisor verifica a reserva antes de chamar a função.

O SHA-256 identifica cópias exatas. Para imagens parecidas, o supervisor seleciona uma amostra representativa com base em um hash perceptual de 64 bits, nas dimensões e na cor média. Imagens visualmente semelhantes podem esconder diferenças importantes.

Proteja os arquivos sensíveis. Execute `expire` para remover imagens vencidas. A limpeza também ocorre antes de cada captura e só remove arquivos registrados depois de verificar a identidade e o hash de cada um.

## Bloqueio e recuperação

- **CLOSED (fechado)** permite reservas dentro do orçamento disponível.
- **OPEN (aberto)** impede novas ações. Consulte o incidente salvo com `report`, investigue a falha, preserve as evidências e interrompa os processos em andamento. O supervisor verifica os prazos a cada acesso. As reservas de processos que falharam permanecem contabilizadas.
- **HALF_OPEN (semiaberto)** permite uma única tentativa de recuperação após `anti-sherex --task demo reset`. O operador deve fornecer a credencial no terminal ou por uma entrada padrão protegida. Se a tentativa falhar ou não demonstrar progresso objetivo, o bloqueio volta a valer. Prepare uma validação aprovada ou use um avaliador confiável. A demonstração com `echo` não consegue comprovar a recuperação.

A recuperação preserva o consumo acumulado, o histórico de medições e o horário de início da tarefa. Reservas ativas impedem a recuperação. Se a tarefa esgotar o orçamento ou consumir mais do que reservou, o operador deverá revisar o caso e criar uma nova tarefa. O agente não pode reiniciar o orçamento nem trocar de tarefa por conta própria.

## Integração com o Codex

Para instalar a [skill de orientação](skills/anti-sherex/SKILL.md) em uma cópia confiável do projeto, execute

```sh
mkdir -p .agents/skills && cp -R skills/anti-sherex .agents/skills/
```

O Codex procura [skills do repositório](https://developers.openai.com/codex/skills/) nesse diretório. A skill orienta o agente. A aplicação dos limites depende do supervisor.

Para adicionar uma verificação antes das chamadas de ferramenta, incorpore o conteúdo de [examples/hooks.json](examples/hooks.json) a `$CODEX_HOME/hooks.json` ou ao arquivo `.codex/hooks.json` de um projeto confiável. Ajuste o caminho absoluto do executável e o identificador de tarefa definido pelo operador. Revise e aprove a configuração em `/hooks`.

O exemplo intercepta chamadas de `Bash`. O adaptador aceita apenas palavras simples separadas por espaços que correspondam aos argumentos aprovados. Cada autorização conta como uma ação de progresso desconhecido. O adaptador nega explicitamente eventos malformados, chamadas bloqueadas e solicitações cujo estado não possa consultar.

O Codex controla a execução no shell. Falhas de inicialização, tempo limite excedido, hooks ignorados e ferramentas sem cobertura podem deixar uma chamada passar. O hook não acompanha o processo após a autorização, não mede o uso do modelo e não registra subagentes automaticamente. Consulte a [cobertura dos hooks e o comportamento em caso de falha](https://developers.openai.com/codex/hooks/). Restrinja as [permissões do ambiente isolado](https://developers.openai.com/codex/permissions/) e escolha uma [política de aprovação](https://developers.openai.com/codex/config-reference/) adequada, como `approval_policy = "on-request"` em sessões interativas. Para garantir que todas as ações passem pelo supervisor, use um intermediário de confiança separado.

## Simulação do incidente e testes de desempenho

Após a instalação, execute `python benchmarks/simulate.py`. Os [resultados registrados](benchmarks/results.json) vêm de uma execução no Linux x86-64 com CPython 3.12.14, SQLite 3.53.1 e armazenamento temporário em disco local.

| Cenário | Resultado observado |
| --- | --- |
| 8.000 capturas idênticas planejadas | 20 autorizadas, 21ª solicitação bloqueada e 7.980 capturas evitadas |
| Volume simulado sem supervisão | 1.224.000 bytes pela soma dos tamanhos dos arquivos PNG |
| Volume com supervisão | 3.060 bytes capturados e 153 mantidos, redução de 95% por deduplicação |
| 100 validações com melhora contínua | Nenhuma interrupção, 0% de falsos positivos nesse cenário |
| Mesmo cálculo sem e com supervisão | 0,268 ms e 233,344 ms no total, acréscimo de 2,331 ms por ação |
| Tentativas improdutivas | Terceira solicitação negada 5,787 ms após o início da primeira |
| Quatro processos com 25 ações cada | 306,9 pares de reserva e conclusão por segundo, incluindo a inicialização |

A simulação reutiliza uma imagem PNG de 64 × 64 pixels e para na primeira negativa. Para testar isoladamente o limite de 20 capturas, ela flexibiliza os limites de frequência, repetição e exploração. O cenário produtivo simula uma queda no número de testes com falha. O teste de concorrência aumenta a tolerância a falhas para permitir quatro reservas simultâneas.

Os volumes excluem o espaço ocupado pelo SQLite e pela auditoria. Os tempos e a taxa de falsos positivos dependem da carga de trabalho. A simulação não reproduz o incidente relatado nem garante o mesmo desempenho em outros ambientes.

## Limitações e solução de problemas

- **Códigos de saída.** O código 3 indica bloqueio ou estado indisponível. O código 2 indica erro de uso ou configuração. Um comando iniciado retorna seu próprio código de saída ou 124 se exceder o prazo. Consulte o JSON para distinguir os casos. Use `doctor` para verificar se o banco e a política estão acessíveis.
- **Estado da tarefa.** Use um sistema de arquivos local, diretórios privados do operador com permissões `0700` em sistemas POSIX e um relógio confiável. Se o estado estiver corrompido, isole os processos e investigue a partir de um backup confiável. Nunca edite o banco para desbloquear a execução. Uma reserva vencida exige recuperação explícita mesmo que o processo já tenha terminado.
- **Auditoria.** O JSONL registra contadores e motivos predefinidos. Ele omite comandos completos, variáveis de ambiente, imagens e mensagens de erro originais. O SQLite guarda a política e os eventos confirmados. Um acesso posterior pode restaurar o trecho final ausente do JSONL. Proteja todo o diretório.
- **Isolamento.** A CLI inicia subprocessos sem shell, com ambiente reduzido e prazo de execução. Em sistemas POSIX, encerra o grupo de processos. No Windows, tenta encerrar apenas o processo filho imediato. Para controlar processos desvinculados, gravações arbitrárias, rede, memória, processos criados pelo agente e funções não confiáveis, use isolamento externo, cotas de disco e controles do sistema operacional.
- **Armazenamento.** O orçamento cobre apenas os dados gerenciados. Uma gravação interrompida pode deixar um arquivo órfão ainda contabilizado, que exige inspeção do operador. Um agente com as mesmas permissões do supervisor pode contornar a proteção. Consulte os [requisitos de implantação](docs/threat-model.md).

## Como contribuir

Instale as dependências com `python -m pip install -e '.[dev]'` e siga as [orientações do projeto](AGENTS.md). Inclua um teste de regressão que falhe antes da correção, descreva eventuais mudanças nas garantias do supervisor e execute a suíte de testes, as verificações do Ruff e a simulação. Use apenas evidências sintéticas.

[Licença MIT](LICENSE)
