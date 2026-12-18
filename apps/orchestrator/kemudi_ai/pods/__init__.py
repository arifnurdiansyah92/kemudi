"""The pod workflow's decisions and numbers: gates, client answers, contract
labels, the appetite clock, the scorecard. No module here needs a model, so
all of it works with Kemudi's AI features off.

The board itself (columns, lanes, limits, history) is kemudi-back's
`kemudi_flow`; this package reads it as the caller and keeps what Taiga has
no place for. Sources: docs/superpowers/specs/2026-12-17-pod-workflow-design.md.
"""
