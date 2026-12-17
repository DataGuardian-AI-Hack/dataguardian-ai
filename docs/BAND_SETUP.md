# Band Desktop setup and smoke check

Status checked: 2026-12-17

## What is verified

Band Desktop is a local desktop app that connects coding-agent runtimes to
Band rooms. Band Desktop manages the Band CLI and daemon; the selected coding
agent runs on this computer and uses its own provider account. Band does not
run the DataGuardian application code.

For this project, the smallest documented integration is to use the GitHub
Copilot runtime from Band Desktop with this repository as its working folder,
or attach an existing Copilot session to a Band room. This uses Band's own
Desktop/provider integration; it does not require a repository-specific
`band_adapter.py` or a custom SDK adapter.

Band's separate Python SDK path is for building a remote Band agent. The
official quickstart registers an agent, stores its ID and API key in
`agent_config.yaml`, and connects it using documented Band SDK adapters. That
is a different integration from Band Desktop and requires a Band account,
agent credentials, and a live connection. No such credentials or SDK
integration are present in this checkout, so no custom adapter is implemented.

## Required setup

1. Install [Band Desktop for Windows x64](https://downloads.band.ai/desktop/latest/windows/jam-windows-x64-setup.exe)
   and complete its setup wizard, including Band sign-in.
2. Install and sign in to a coding agent supported by Band Desktop. For this
   project, use GitHub Copilot.
3. In Band Desktop, open **Settings > Integrations** and enable **GitHub
   Copilot**.
4. In **Agents > New agent**, choose the GitHub Copilot runtime, select
   **This Device**, and set **Working directory** to the absolute repository
   path, for example `Z:\dataguardian-ai`. Complete the runtime check.
5. Create a room with that agent, or assign it work from **Home**. Keep the
   initial check read-only.

Band's documented readiness commands, run in a new PowerShell terminal after
Band Desktop starts, are:

```powershell
band daemon status
band doctor
```

The daemon status should report a running version. `band doctor` reports
readiness checks, with passing checks marked `[ok]`.

## Minimal smoke check

After setup, assign the agent this read-only task in a Band room:

> Read the repository README and reply with its first heading. Do not edit or
> create files.

The smoke check passes only when:

- the agent's runtime check passed in Band Desktop;
- the task and agent reply appear in the room; and
- the repository has no unexpected file changes (`git status --short`).

Do not include API keys, `.env` files, or other credentials in the room.

## Verification blocker in this checkout

The local environment check found no `band` command on `PATH` and no running
Band/Jam process. Band Desktop is therefore unavailable here, so the daemon
readiness checks and room round-trip smoke check could not be run. No live
integration result is claimed.

The only checked-in handbook is
[PROJECT_GUIDE.md](./PROJECT_GUIDE.md), which is a four-member proposed
handbook. The referenced original PRD and five-member role handbook are not
present in this checkout.

The public
[Hack With Hyderabad 4.0 event page](https://devnovate.co/event/hack-with-hyderabad-40)
does not publish a Band-specific integration or submission requirement. Any
private organizer instruction (for example, in the participant group) must be
provided or confirmed by the team before it can be documented as a requirement.

## Official references

- [Band Desktop overview](https://docs.band.ai/band-desktop)
- [Install and set up Band Desktop](https://docs.band.ai/band-desktop/install)
- [Agents and teams](https://docs.band.ai/band-desktop/agents)
- [Connect Copilot sessions](https://docs.band.ai/band-desktop/connect-sessions)
- [Band Python SDK quickstart](https://docs.band.ai/quickstart)
