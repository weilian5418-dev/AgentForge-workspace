# Architecture (interview)

## One diagram

```mermaid
flowchart LR
  subgraph control [Control plane]
    CLI[CLI / API]
    GW[ModelGateway]
    Adm[Admission]
  end
  subgraph data [PostgreSQL]
    App[(app schema)]
    Outbox[(outbox)]
    Queue[(queue schema)]
  end
  subgraph exec [Execution]
    Worker[Queue worker]
    Adapt[Product adapters]
    Runner[Runner tickets]
    WT[Git worktrees]
  end
  CLI --> Adm
  CLI --> App
  CLI --> GW
  App --> Outbox
  Outbox --> Worker
  Worker --> Adapt
  Adapt --> WT
  CLI --> Runner
  Runner --> WT
```

## Happy-path sequence

```mermaid
sequenceDiagram
  participant U as User
  participant API as API/CLI
  participant DB as Postgres
  participant W as Worker
  participant P as Products
  U->>API: grant + register + run create
  U->>API: propose / assign / decide approve
  API->>DB: confirmed plan + assignment
  U->>API: prepare
  API->>DB: outbox rows
  W->>DB: claim outbox (at-least-once)
  W->>P: stage work in worktrees
  U->>API: stop/inspect
  API->>P: inspect childrenRunning / writesQuiesced
  U->>API: freeze → check → review → integrate → accept
  API->>DB: bind same manifest hashes
```

## Crash / inspect sequence

```mermaid
sequenceDiagram
  participant U as User
  participant API as API
  participant Sup as ProcessSupervisor
  U->>API: stop / inspect execution
  API->>Sup: inspect(execution_ref)
  alt facts known
    Sup-->>API: childrenRunning / writesQuiesced
    API-->>U: allow or block freeze from facts
  else unknown / partial
    Sup-->>API: null / unknown
    API-->>U: block freeze — do not invent quiescence
  end
```

## Why these pieces

| Choice | Why | Cost / alternative |
| --- | --- | --- |
| PostgreSQL + transactional Outbox | Same commit as business events; reclaim after crash | Ops complexity vs Redis-only queues that drift from DB truth |
| Procrastinate / PG queue | Aligns with Postgres ops model | Not a global multi-region bus |
| LangGraph where used | Interrupts and durable graph state | Must re-raise `interrupt()`; wrapping as tool errors breaks approval |
| Adapter matrix | Honest `unknown`/`unsupported` | More “no” answers in demos |
| Worktrees | Parallel candidates without clobbering user root | Not a VM/container security boundary |

## Related code

- Ready vs health: `src/agentforge/api/app.py`
- Outbox reclaim: `tests/integration/test_be02_persistence.py`
- Process supervisor: `src/agentforge/adapters/process_supervisor.py`
