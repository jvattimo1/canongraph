"""Observations (Graph 2.0 A4): figures stored as dated, sourced values on the entity they describe.

A metric used to be a NODE ("Revenue"), shared by every company that ever reported one. An
observation is a FACT ABOUT an anchor: {subject, measure, period, basis} -> value, with the
document span it was read from.

  events    the `observation` event kind (validation + materialization), registered at import
  store     the `observation` table (a projection of the log), its folds and its reads
  service   `record_observation(...)` for the writers; `observations` / `observation_at` for readers
  rest      GET /api/v1/observations
"""
