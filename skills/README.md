# Skills

This folder contains skills that AI agents can use in a migration. Each skill follows the open
[Agent Skills](https://agentskills.io) specification: a folder with a `SKILL.md` file.

| Skill | What it does |
|---|---|
| [check-export](check-export/SKILL.md) | Runs the readiness check of the assessment on an export from a legacy workspace. It reports problems, and does not change files. |

The skills run the tools in [`src/`](../src/). So the agent needs the whole repository, not only the skill folder.

## Use a skill

### Genie Code

Make the repository available in the new workspace in one of these ways:

- Clone the repository to a Git folder.
- Deploy the bundle target `new` (see [The bundle](../README.md#the-bundle)). It uploads `skills/` and `src/` to
  `/Workspace/Users/<user>/.bundle/azgov-migration/new/files/`.

Then add the skills to Genie Code:

1. In Genie Code, click **Customizations**, then select **Skills**.
2. Click **New**, then select **Add from workspace folder**.
3. Select the `skills` folder of the Git folder or of the bundle files.

Do not upload only a skill folder from your computer: the skill then cannot find the tools in `src/`. See
[Extend Genie Code with agent skills](https://learn.microsoft.com/en-us/azure/databricks/genie-code/skills).

### Claude Code and other agents

Start the agent in the root of your copy of the repository, and add the skill folder to the skills of the agent. For
example, for Claude Code:

```sh
mkdir -p .claude/skills && cp -R skills/check-export .claude/skills/
```

The skill looks for `src/azgov_migration/assess.py` next to the skill and in the current folder.

## Requirements

- uv, or Python 3.11 or later. The tools use only the Python standard library.
- Access to the new workspace: a Databricks CLI profile, or a notebook or Genie Code in the new workspace. Or saved
  lists of the runtime versions and the node types of the new workspace.
