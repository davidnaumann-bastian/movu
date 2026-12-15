# Movu-Mechelen Ignition integration

This repository contains the Movu-Mechelen Ignition 8.3 gateway project, exported tag/configuration resources, Mockoon API fixtures, and a Docker Compose development stack.

## Start here

Read the [Movu-Mechelen developer handbook](docs/README.md). It provides the onboarding path, architecture, contracts, test strategy, deployment procedure, and troubleshooting guide.

## Quick start

1. Copy `.env.example` to `.env` and choose local credentials.
2. Run:

   ```powershell
   docker compose up -d
   ```

3. Follow [Chapter 1: Getting started](docs/GETTING_STARTED.md).

## Important

The Ignition project under `movu/ignition/projects/Movu-Mechelen` is generated output. Its source headers reference a canonical generator project that is not included here. Read [Chapter 5: Source and build model](docs/SOURCE_AND_BUILD.md) before editing Python or Ignition resources.

## Local services

| Service | Purpose | Host port |
| --- | --- | --- |
| `movu-ignition` | Ignition 8.3 gateway | `9000` / `9001` |
| `movu-mockoon` | Mock Movu APIs | `3001` / `3006` |

Do not commit `.env`, gateway credentials, certificates, private keys, or production endpoints.
