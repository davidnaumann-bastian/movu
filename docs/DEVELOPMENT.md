> **Breadcrumbs:** [Book home](README.md) / Part II — Build and change it

# Chapter 6 — Development workflow

## Before editing

1. Identify whether the change is:
   - pure business behavior;
   - runtime/tag orchestration;
   - an external adapter;
   - gateway topology/configuration;
   - documentation.
2. Read the module header, nearby functions, and [Architecture overview](ARCHITECTURE.md).
3. Search for existing tables and helpers. Route, code, class, path, and event definitions should not be duplicated.
4. Check [Open questions](open_questions.md) for unresolved behavior.

## Choose the correct layer

| Change | Correct layer |
| --- | --- |
| JSON body or enum conversion | `movulift.core.body`, `jtext`, or `routes` |
| Reply interpretation | `movulift.core.replies`, `classify`, or route tables |
| Mission/poll/direction state | the relevant `movulift.core` state module |
| Tag reads/writes and path construction | `movulift.io.tagio` and `movulift.runtime.paths` |
| Timer sequencing and retained state | `movulift.runtime.control` or `lifecycle` |
| HTTP scheduling and retry | `movulift.runtime.worker`, `requests`, `core.retry` |
| Logging/journals/events | `movulift.runtime.journal`, `core.events`, `io.log` |

## Generated-project rule

The Ignition event and Python files are marked as generated from files that are absent from this repository. Use this workflow:

1. Locate and edit the canonical generator source if the team has it.
2. Regenerate the Ignition project.
3. Review the generated diff, not only the generator input.
4. If canonical source is unavailable, do not silently treat the export as canonical. A deployment may overwrite the edit on the next regeneration.

Thin event wrappers should remain thin. Put reusable behavior in a library module.

## Coding constraints

- Runtime target: Ignition 8.3, gateway scope, Jython 2.7.
- Do not assume Python 3-only syntax, standard-library APIs, typing syntax, f-strings, or ordered-dictionary language behavior.
- Preserve tab indentation for Python files to match `.vscode/settings.json` and generated source.
- Keep core functions free of Ignition/tag/HTTP side effects.
- Keep tag path literals in `runtime.paths`.
- Bound externally supplied text before storing, logging, or writing it to tags.
- Fail closed for configuration and tag-quality decisions.
- Preserve request-field publication order: call fields first and `Req`/`Seq` last.
- Avoid state reconstruction from mirror tags; update and carry retained runtime state explicitly.

## Changing a request route

A route change may touch:

1. `core.routes` table;
2. body builder in `core.body`;
3. reply parser in `core.replies`;
4. requester state module;
5. expected-outcome logic in `runtime.worker`;
6. request priority or role ownership;
7. Mockoon lift fixture;
8. configuration and tag definitions if the route or role requires new data;
9. documentation and open-question status.

Verify request metadata, payload order, 422 representation, retry behavior, and classification as separate concerns.

## Changing state machines

For mission, polling, status, or direction work:

1. define the input shape and initial state;
2. keep state transitions in pure core code;
3. return ordered actions;
4. apply the actions through `runtime.apply`;
5. preserve retained state and generation boundaries;
6. add or update a manual bench scenario;
7. check operator recovery, restart behavior, cancellation, and stale data.

## Review checklist

- Is the right layer owning the change?
- Are path, route, event, and code constants reused?
- Can bad tag quality put the process into a false-success state?
- Does a restart or project save create an orphan or stale request?
- Does the worker release/cancel/advance the requester record correctly?
- Is a failure visible in tags, events, and logs?
- Is text bounded before persistence or logging?
- Do new channels have a timer?
- Is the change valid on Jython 2.7 and Ignition 8.3?
- Is generated source reconciled with canonical source?

## Validation

Run all checks documented in [Testing and validation](TESTING.md). Since no standalone automated test suite is present, document the gateway scenario and evidence used for a behavioral change.

---

Previous: [Chapter 5 — Source and build model](SOURCE_AND_BUILD.md) · Next: [Chapter 7 — Configuration](CONFIGURATION.md)
