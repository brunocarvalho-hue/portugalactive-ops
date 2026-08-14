# PortugalActive Ops

Aplicação web real (Flask + SQLite) para gestão operacional de limpezas: scheduler com
alocação automática de fornecedor por custo/capacidade, SLA por fornecedor, alertas
com ações claras, e uma área de Settings para administrar propriedades, clusters,
fornecedores, tipos de limpeza e utilizadores/acessos.

Testada de ponta a ponta nesta sessão (login, todas as páginas de Settings, scheduler,
geração de PDF, importação de reviews, e o motor de alertas) — ver `test-notes` no
fundo deste ficheiro para o que foi verificado.

## 1. Correr localmente

Precisas de Python 3.10+.

```bash
cd pa_ops
python3 -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt

# só da primeira vez (cria e semeia a base de dados pa_ops.db):
python3 seed_data.py

python3 app.py
```

Abre http://127.0.0.1:5055

**Login inicial (admin):**
- Email: `bruno@portugalactive.pt`
- Password: `portugalactive2026`

**Muda esta password assim que entrares pela primeira vez** — Settings → Utilizadores
não tem ainda um formulário de "mudar a minha password" próprio; a forma mais rápida
por agora é criar um novo utilizador admin com a password que queres e desativar este,
ou pede-me para adicionar essa página.

## 2. O que está construído

- **Login + papéis de acesso**: `admin` (acesso total, incluindo Settings) e
  `operador` (Scheduler, SLA, Alertas — sem Settings). Gere utilizadores em
  Settings → Utilizadores.
- **Settings**:
  - Propriedades — edita qualquer atributo, adiciona propriedades novas, atributos
    livres (par nome/valor) e notas/comentários (com opção "sensível", ex. lock code).
  - Clusters — os 308 concelhos de Portugal com Tier 1 (macro-região NUTS II) e Estado
    (Núcleo/Satélite/Regional/Outlier/Pendente/Sem presença), editável em bloco.
  - Fornecedores — área de atuação, estado, capacidade/dia, preço/hora, notas, e
    fornecedor reserva (para reatribuição automática de alertas).
  - Tipos de limpeza — Checkin/out, Refresh, Diária, Deep Cleaning, cada um com a
    flag "a pedido do hóspede" e "sincroniza com Guesty".
- **Scheduler** — janela de 2 semanas, adiciona checkouts (um a um ou colados em
  lote), sugestão automática de fornecedor por custo + capacidade diária, checkouts
  a menos de 6 dias marcados como críticos, turnaround no mesmo dia assinalado,
  override manual de fornecedor, confirmação em massa, e download de PDF por
  fornecedor com dias/horas/propriedades/notas.
- **SLA** — dashboard de % de cumprimento e nota média de limpeza por fornecedor,
  regras de SLA (pontualidade, turnaround, qualidade) globais ou por fornecedor, e
  importação de reviews por reserva (uma nota de limpeza abaixo de 4/5 conta
  automaticamente como incumprimento).
- **Alertas** — gerados automaticamente: checkouts críticos sem fornecedor
  confirmado, propriedades sem nenhuma cobertura, turnaround no mesmo dia, e
  fornecedores com ≥2 incumprimentos de SLA nos últimos 30 dias. Cada alerta tem
  uma ação sugerida em texto, e os alertas de checkout têm um botão "Reatribuir ao
  fornecedor reserva" que atribui logo o fornecedor reserva e resolve o alerta.

## 3. Ligação ao Guesty (checkout dates)

Ainda não está ligado automaticamente — o scheduler aceita checkouts manuais ou
colados em lote. Para ligar à API do Guesty (tens as credenciais):

1. Cria um endpoint/rotina que chama a API do Guesty (reservas com `departure` nos
   próximos ~14-21 dias) e faz `INSERT INTO checkouts (...)` (ver a função
   `get_property_by_query` em `app.py` para o mapeamento propriedade→id).
2. Corre isso num agendador (cron, ou um botão "Sincronizar Guesty" no Scheduler).
3. Diz-me se queres que eu construa já essa parte — preciso de saber o formato exacto
   da resposta da API (endpoint de reservas) que tens acesso.

## 4. Publicar (deploy) a sério

Este ambiente onde construímos a aplicação não tem acesso de saída à internet para
instalar pacotes novos nem para ficar publicamente acessível, por isso o próximo
passo é publicares isto num serviço de hosting. Sugestões simples para uma app
Flask + SQLite pequena:

- **Render.com** ou **Railway.app** — ambos correm Flask diretamente a partir deste
  repositório (`pip install -r requirements.txt`, `python3 app.py` ou `gunicorn app:app`),
  sem precisares de configurar servidores.
- **Fly.io** — idem, com um `Dockerfile` simples (Python + Flask).

Passos gerais:
1. Sobe esta pasta para um repositório Git (GitHub/GitLab).
2. No serviço escolhido, liga o repositório, define o comando de arranque
   (`gunicorn app:app` é o recomendado para produção, em vez do servidor de
   desenvolvimento do Flask) e a variável de ambiente `SECRET_KEY` (uma string
   aleatória longa — não uses a que está no código).
3. Corre `python3 seed_data.py` uma vez no ambiente de produção para criar e semear
   a base de dados.
4. Muda a password do admin imediatamente após o primeiro login em produção.

### SQLite → Postgres (quando tiveres mais do que um utilizador em simultâneo)

O SQLite (`pa_ops.db`, um único ficheiro) é suficiente para começar e para testar,
mas não é ideal com vários utilizadores a escrever ao mesmo tempo. `schema.sql` foi
escrito em SQL simples e portátil — migrar para Postgres é:
1. Trocar `sqlite3.connect(...)` por uma ligação Postgres (ex. `psycopg2` ou
   `SQLAlchemy`).
2. Ajustar `AUTOINCREMENT` → `SERIAL`/`GENERATED ALWAYS AS IDENTITY` e `TEXT
   DEFAULT CURRENT_TIMESTAMP` → `TIMESTAMP DEFAULT now()` no `schema.sql`.
3. O resto da lógica (`query`/`execute` helpers, rotas) mantém-se praticamente igual.

Se preferires, digo-te quando isto crescer o suficiente para valer a pena — para o
número de propriedades e fornecedores que tens agora, SQLite aguenta bem.

## 5. Estrutura do projeto

```
pa_ops/
├── app.py                  # aplicação Flask (rotas, motor de alocação, alertas)
├── schema.sql               # esquema da base de dados (SQLite, portátil p/ Postgres)
├── seed_data.py             # cria pa_ops.db e carrega clusters/propriedades/fornecedores/tipos/SLA
├── requirements.txt
├── static/style.css
└── templates/               # todas as páginas (Jinja2)
```

## 6. O que foi testado nesta sessão (test-notes)

Corri um script de testes automáticos (cliente de testes do Flask, sem servidor
real) que percorreu: login/logout, dashboard, todas as páginas de Settings
(incluindo criar propriedade, gravar atributos livres, adicionar nota sensível),
Scheduler (adicionar checkout, ver sugestão automática, gerar PDF por fornecedor),
SLA (importar review e ver refletido no dashboard), e o motor de Alertas completo
— incluindo um caso que só apanhei ao testar a sério: um checkout crítico (menos
de 6 dias) que ainda não tinha nenhum "job" criado (porque só cria job quando
confirmas ou fazes override) não estava a gerar alerta nenhum. Corrigi isso —
agora esses casos também geram um alerta "crítico, sem fornecedor confirmado" com
a sugestão automática já incluída na mensagem, e o botão de reatribuir ao
fornecedor reserva funciona também para esses casos (cria logo o job em vez de
atualizar um já existente). 35/35 verificações passaram depois da correção.
