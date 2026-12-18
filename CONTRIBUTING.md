# Contributing

Rules for people and AI agents that change this repository. Also read [AGENTS.md](AGENTS.md). It has the migration
approach and the tested exporter behavior that all guides follow.

The repository is public. Everything that you commit is published.

## Content rules

- **Terminology.** Use the terms in [AGENTS.md](AGENTS.md#terminology). Do not use code names, project names, or other
  labels for the environments, such as "Next-Gen".
- **Technical content only.** Do not add dates, timelines, responsibilities (who does a step), contract or
  authorization identifiers, pricing, or customer names.
- **Public sources only.** Do not link to or quote internal documents, wikis, tickets, chat messages, or internal
  hostnames. Link to public sources, such as Microsoft Learn, the Databricks documentation, the Terraform Registry, and
  public GitHub repositories.
- **No real environment details.** Do not commit workspace URLs, workspace IDs, account IDs, tenant IDs, application
  IDs, user names, or email addresses from real workspaces. Use placeholders, such as
  `https://adb-<workspace-id>.<n>.databricks.azure.us` and `<application-id>`.
- **No secrets or generated output.** Do not commit tokens, client secrets, `.databrickscfg` files, Terraform state or
  plan files, or exports from real workspaces.
- **Authentication.** Do not document personal access tokens.
- **Decisions.** Do not change the migration approach in [AGENTS.md](AGENTS.md) without approval from the code
  owners.

## Repository layout

| Path | Contents |
|---|---|
| `README.md` | The purpose of the repository, the terminology, the migration approach (five stages), and the tools. It does not contain the detailed steps. |
| `docs/runbook.md` | The steps of a migration in order. Each step links to its guide. |
| `docs/<NN>-<stage>/` | The guide for one migration stage. `<NN>` is the stage number in the README, for example `docs/03-migrate-workspace-assets/` for stage 3. |
| `docs/<NN>-<stage>/<NN>-<step>.md` | One page for each step of the stage, with numbers in the order that the reader does the steps, for example `01-setup.md`. |
| `examples/<NN>-<stage>/` | Example code for the same stage. Use the same folder name as in `docs/`. |
| `src/azgov_migration/` | The Python package of the tools, such as the assessment. |
| `src/notebooks/` | The notebooks that the bundle runs as jobs. |
| `databricks.yml`, `resources/` | The bundle. One target for each place that it deploys to, for example `legacy`. |
| `scripts/` | The scripts that the bundle runs on your computer, for example `databricks bundle run export`. |
| `skills/<name>/` | A skill for AI agents, in the Agent Skills format. A skill can run the tools in `src/`. |
| `dashboards/` | The dashboards that the bundle deploys. |
| `tests/` | The tests of the code in `src/`. |
| `AGENTS.md` | Instructions for AI agents that use the repository. Keep it short: Genie Code reads it into each chat. |
| `CLAUDE.md` | Imports `AGENTS.md` and this file for Claude Code. |
| `.github/CODEOWNERS` | The required reviewers. |
| `LICENSE.md`, `NOTICE.md`, `SECURITY.md` | The license, the notice, and how to report a security problem. Do not change these files without approval from the code owners. |

When you add a stage folder, add a link to it in the "Repository contents" section of the README.

## Provider version

If you change the tested provider version, change all references to it:

- the version callout, the example output of the install script, the alias, the Windows file names, and the
  checklist in `docs/03-migrate-workspace-assets/01-setup.md`
- the default version in `install-exporter.sh`
- the `version` in `scripts/export.sh`

Recommend a version only after a test from a legacy workspace to a new workspace.

## Writing style

- Write for an administrator who knows Azure Databricks, Terraform, and a command line.
- Write in [ASD-STE100 Simplified Technical English](https://www.asd-ste100.org/) (STE). Use US English. In new and
  changed text, obey these STE rules:
  - Use the approved words of STE with their approved meanings. You can use technical names, such as product names,
    commands, options, and UI labels.
  - Write procedural sentences of 20 words or fewer, and descriptive sentences of 25 words or fewer. Write paragraphs
    of 6 sentences or fewer.
  - Write instructions in the command form. Give one instruction in each sentence.
  - Use the active voice and simple tenses (present, past, and future).
  - Do not use "-ing" forms, except in technical names.
  - Do not make noun clusters of more than three words.
  - Use a note to give information, not an instruction.
  - Do not use contractions. For example, write "does not", not "doesn't".
- Some existing pages do not obey all STE rules. When you change a page, write the text that you change in STE.
- Wrap text at 120 characters. Table rows and long links can be longer.
- For callouts, use GitHub alerts: `> [!NOTE]`, `> [!IMPORTANT]`, and `> [!WARNING]`.
- Give each code block a language, such as `sh`, `powershell`, `ini`, or `text`.
- In commands, use the example profile names `legacy` and `new`, for example
  `databricks current-user me --profile legacy` and `DATABRICKS_CONFIG_PROFILE=legacy exporter ...`. Use the
  `exporter` alias from `01-setup.md`.
- If a step uses a Bash script, also give the Windows (PowerShell) steps.
- End each step page with a link to the next page, for example `Next: [Export](02-export.md)`.
- If a page is not complete, start it with a note: `> [!NOTE]` and "This page is a stub. More detailed guidance will
  be added."

## Example code

- Scripts are examples for customers. Keep them short, easy to read, and safe to run again.
- Bash scripts start with `#!/usr/bin/env bash` and `set -euo pipefail`, read options with `getopts`, show the usage
  with `-h`, and run on macOS and Linux. Use commands that work with both the BSD and the GNU versions of tools.
  The scripts in `scripts/` get their values from the variables of the bundle, so they do not read options.
- Download only from official release sources, and verify the checksum of each download.
- The Python code in `src/` uses only the Python standard library, and it runs on Python 3.11 or later.
- A Python tool that users run on their computer starts with inline script metadata (`# /// script`), with
  `requires-python = ">=3.11"` and `dependencies = []`. Then `uv run <file>` runs it with no package index. In the
  docs, run the tools with `uv run`.
- When you change a rule in `rules.toml`, increase its `version`, because the report shows it.
- Do not put credentials in scripts. Get authentication from Databricks configuration profiles.
- Pin versions. Keep the default values in scripts the same as the values in the docs.

## Testing

- Before you merge a change to a command or a procedure, run it as the docs show it, against a legacy workspace and a
  new workspace. Use test workspaces, not production workspaces.
- Run the tests with Python 3.11 or later: `uv run --with pytest pytest`.
- In the pull request, say what you tested and what you did not test.
- Keep test harnesses, test output, and exports out of the repository.

## Commits, pull requests, and versions

- Use [Conventional Commits](https://www.conventionalcommits.org/): `type(scope): Subject`. Start the subject with a
  capital letter, for example `docs(setup): Warn about DATABRICKS_* environment variables`.
- Types:
  - `feat`: new example tooling, or a change to what customers run, such as the tested provider version
  - `fix`: a correction to a command, a script, or an instruction that did not work
  - `docs`: new or changed guide content
  - `ci` and `chore`: repository configuration and maintenance
- For the scope, use the step or the part that the change affects, for example `setup`, `export`, `modify`, `apply`,
  `exporter`, or `assessment`.
- Make one commit for each topic.
- Add `!` after the type for a breaking change. A breaking change makes the existing scripts or commands of a
  customer fail, for example when a script option or the output of a script changes. A page that moves or gets a
  new name is not a breaking change. When you move a page, update all links to it.
- The repository uses semantic versions. Each release has a `vX.Y.Z` tag and a GitHub release. A `feat` commit
  increases the minor version, a `fix` commit increases the patch version, and a breaking change increases the major
  version.
- Make a branch for each change. Start it from `main`, or from the release branch (`release/<name>`) that collects
  the changes for the next version. Open the pull request to the same branch. The code owners review each pull
  request. Do not push directly to `main` or to a release branch.
- If you squash a pull request, use a Conventional Commits title for the pull request.
