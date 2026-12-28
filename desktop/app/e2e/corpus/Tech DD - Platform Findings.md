# Technical Due Diligence — Platform Findings

Prepared by Ashgrove Technology Advisors for Kestrel Growth Partners.

## Architecture

Harbor Route and Harbor Fleet share a single PostgreSQL cluster in AWS us-east-1. There is no warm standby in a second region. Event ingestion runs through Apache Kafka on a self-managed Kubernetes cluster.

## Findings

Single-region hosting is the most significant infrastructure risk: a regional outage in us-east-1 would take both products offline. Priya Venkataraman acknowledged the gap and owns the remediation plan.

The billing system is a Ruby on Rails monolith written in 2018 that has not been upgraded beyond Rails 5.2. Upgrading it is estimated at two engineer-quarters.

Key-person dependency on the Chief Technology Officer is high. Priya Venkataraman personally approves every production schema change.

Database backups are encrypted at rest, but restore procedures have not been tested since 2024.

## Team

The platform team of 61 engineers is split between Boston and Lisbon. Engineering attrition was 14% over the last twelve months.
