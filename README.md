# Birches Infrastructure

Infrastructure as Code for the Birches home network
and associated Linux workloads.

## Objectives

- Hardware-independent infrastructure deployment
- Repeatable and automated disaster recovery
- Version-controlled configuration
- Modular workload deployment
- Support for multiple Linux hosts
- Separation of configuration, secrets and persistent data

## Technology

- Ansible - infrastructure configuration
- GitHub - private source control
- Docker - containerised workloads
- Restic - backup and recovery
- QNAP - backup storage
- 1Password - credential management

## Initial scope

- PI5 infrastructure host
- Secondary Pi-hole
- Grafana, Loki and Alloy
- Syslog collection
- Docker networking
- Storage and backup services

## Future scope

- Primary Pi-hole and DHCP
- Additional Linux hosts
- Network infrastructure configuration
- Automated recovery validation
