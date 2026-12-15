> **Breadcrumbs:** [Book home](README.md) / Part I — Understand the system

# Chapter 1 — Getting started

## Prerequisites

Install:

- Docker with Docker Compose;
- access to the repository and a suitable editor;
- an environment containing the Ignition Designer when project/tag changes need inspection;
- PowerShell on Windows for the commands shown below.

The Compose services use Linux containers, while the repository is mounted from Windows. Keep line endings and generated file layout intact when editing JSON or Ignition resources.

## Environment variables

Create a local `.env` next to `compose.yaml` with:

```dotenv
IGNITION_USERNAME=admin
IGNITION_PASSWORD=choose-a-local-password
```

Do not commit real credentials.

## Start the stack

From the repository root:

```powershell
docker compose up -d
docker compose ps
docker compose logs --tail=100 movu-ignition
docker compose logs --tail=100 movu-mockoon
```

Services and exposed ports:

| Service | Container purpose | Host access |
| --- | --- | --- |
| `movu-ignition` | Ignition 8.3 gateway | `http://localhost:9000` and `https://localhost:9001` |
| `movu-mockoon` | Mock Movu API fixtures | ports `3001` and `3006` |

The Compose file bind-mounts:

- `movu/ignition/config` into the gateway configuration directory;
- `movu/ignition/projects` into the gateway projects directory;
- both Mockoon JSON fixtures into the mock server.

## Required first-time gateway configuration

The checked-in channel tag defaults are intentionally incomplete:

- `Movu-Mechelen/Config/Channel/Main/Host` defaults to `TO_FILL`;
- `Movu-Mechelen/Config/Channel/Main/Port` defaults to `0`.

Configure them before expecting the worker to process requests. From Ignition, use the Compose service name `movu-mockoon` as the Docker-network host. The Mockoon CLI overrides the fixtures to ports `3001` and `3006`; verify which listener corresponds to the lift fixture before setting production-like values.

After any project import or resource change, wait for startup to complete and inspect:

- `Movu-Mechelen/Run/ConfigValid`;
- `Movu-Mechelen/Run/ConfigErrors`.

The runtime fails closed: invalid configuration stops the integration.

## Confirm a healthy startup

1. Open the Ignition gateway at `http://localhost:9000`.
2. Sign in with the local `.env` credentials.
3. Confirm the `Movu-Mechelen` project and both timer resources are enabled.
4. In the tag browser, confirm `ConfigValid` becomes `true` and `ConfigErrors` is empty.
5. Check the `Movu-Mechelen` logger for startup or timer errors.
6. Verify a worker timer is publishing `WorkerLastRunMs`.

## Stop or rebuild the stack

```powershell
docker compose down
docker compose up -d --force-recreate
```

Use a restart only for controlled investigation or deployment. A project or gateway restart clears active in-memory mission, request, and polling state and may interrupt operations.

## Common first-run failures

| Symptom | Likely cause | Next page |
| --- | --- | --- |
| `ConfigValid=false` | Placeholder or out-of-range configuration | [Configuration](CONFIGURATION.md) |
| No HTTP traffic | Worker configuration invalid or no request eligible | [Troubleshooting](TROUBLESHOOTING.md) |
| Mock unreachable | Wrong Docker hostname/port or listener mismatch | [Troubleshooting](TROUBLESHOOTING.md) |
| PLC values unavailable | Local machine cannot reach the configured PLC | [Configuration](CONFIGURATION.md) |
| Source changes appear ignored | Edited generated gateway files rather than upstream generator input | [Development workflow](DEVELOPMENT.md) |

---

Previous: [Book home](README.md) · Next: [Chapter 2 — Repository map](REPOSITORY_MAP.md)
