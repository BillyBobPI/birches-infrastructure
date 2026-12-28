# Ansible Control Node

## Validated baseline - 28 December 2026

| Component | Version |
|---|---|
| Platform | Intel x86-64 iMac |
| macOS | 26.7.3 |
| Homebrew | 7.0.22 |
| Command Line Tools | 26.6 |
| Apple Git | 2.50.1 |
| Ansible | 15.1.0 |
| Ansible Core | 2.22.1 |
| Ansible Python | 3.15.3 |
| Jinja | 3.1.6 |
| PyYAML | 6.0.4 |

## Installation method

Ansible installed using Homebrew.

## Known limitations

- Homebrew classifies Intel macOS as Tier 3.
- Dependencies may require lengthy source compilation.
- Ansible currently emits a DSA deprecation warning.
- Neither limitation prevented successful local execution.

## Recovery principles

- The control node is replaceable.
- The Git repository is the authoritative configuration source.
- Credentials are stored separately.
- The control node does not depend on PI5 being available.
- Future installations should evaluate pipx with a
  supported Python version or a Linux control node.

## Validation

- GitHub SSH authentication successful.
- Ansible inventory parsed successfully.
- Local Ansible ping successful.
- Remote host key verification remains enabled.
