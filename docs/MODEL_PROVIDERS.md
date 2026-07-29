# Model providers and routing

Studio registers local and optional hosted providers by capability, version, readiness,
and lifecycle state.

Providers become active after a passing evaluation run is graduated from shadow mode.
Evaluation requirements are capability-specific and may include technical metrics,
cohort evidence, human rubrics, adversarial suites, latency, and memory.

Routing records the requested capability, eligible candidates, selected provider,
evaluation run, mode, and bounded reasons. Operational constraints include enablement,
rate and cost budgets, circuit breakers, project settings, external-processing settings,
and requested provider keys.

Provider lifecycle states are:

- `candidate`
- `active`
- `deprecated`
- `disabled`

The administration page supports provider inspection, evaluation runs, route
simulation, operational status, cache prewarming/eviction, circuit reset, and
enable/disable controls.
