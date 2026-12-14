# Migration runbook

This runbook lists the steps to migrate one legacy workspace, from planning to decommissioning, and links to the
guide for each step. The guides have the commands. This page shows the order, the checks between steps, and what
each step produces.

> [!NOTE]
> Guides for stages 2, 4, and 5 aren't written yet. Steps without a guide are marked *Guide to be added*. The
> assessment job hasn't been tested in the legacy environment yet. See
> [Assess the legacy workspace](01-prepare-legacy-workspace/01-assess.md#run-the-assessment-as-a-job).

## Overview

```mermaid
flowchart TD
    start([Plan the migration]) --> s11

    subgraph S1["Stage 1: Prepare the legacy workspace"]
        s11["1.1 Set up the environment and the identity for the migration"] --> s12["1.2 Run the assessment"]
        s12 --> s13["1.3 Review the report and decide the scope"]
        s13 --> s14["1.4 Fix stage 1 findings in the legacy workspace"]
        s14 --> s15["1.5 Build mapping tables and modify scripts"]
        s15 --> g16{"1.6 Assess again:<br/>stage 1 blockers fixed?"}
        g16 -- No --> s14
    end

    subgraph S2["Stage 2: Provision the new workspace"]
        s21["2.1 Deploy the workspace, networking, and Unity Catalog"] --> s22["2.2 Configure workspace settings in code"]
        s22 --> s23["2.3 Create identities, storage credentials, and external locations"]
        s23 --> s24["2.4 Record the node types of the new workspace"]
    end

    subgraph S3["Stage 3: Migrate workspace assets"]
        s31["3.1 Export again"] --> s32["3.2 Run the modify scripts on a copy"]
        s32 --> g33{"3.3 Readiness check:<br/>assess.py --fail-on blocker"}
        g33 -- Fails --> fix["Fix the modify scripts"] --> s32
        g33 -- Passes --> s34["3.4 Plan and apply to the new workspace"]
        s34 --> s35["3.5 Keep job schedules paused"]
    end

    subgraph S4["Stage 4: Migrate data to Unity Catalog"]
        s41["4.1 Register tables and views, and grant access"] --> s42["4.2 Convert tables to managed, and update code"]
    end

    subgraph S5["Stage 5: Validate and cut over"]
        s51["5.1 Validate workloads in the new workspace"] --> s52["5.2 Freeze changes in the legacy workspace"]
        s52 --> s53["5.3 Final export, modify, check, and apply<br/>(repeat 3.1 to 3.4)"]
        s53 --> s54["5.4 Cut over and unpause schedules"]
        s54 --> s55["5.5 Decommission the legacy workspace and revoke migration credentials"]
    end

    g16 -- Yes --> s21
    s24 --> s31
    s24 --> s41
    s35 --> s51
    s42 --> s51
```

Stages 3 and 4 can run at the same time. Register the tables in Unity Catalog (step 4.1) before you validate jobs that
read them (step 5.1).

The exporter runs at least three times for each workspace, and each run has a different purpose:

| Export | Step | Purpose |
|---|---|---|
| Assessment export | 1.2 | Find what has to change, and build the mapping tables and modify scripts. Don't apply it. |
| Migration export | 3.1 | The assets to apply to the new workspace, after the stage 1 fixes. |
| Final export | 5.3 | The changes made in the legacy workspace since the migration export, applied during the change freeze. |

Don't apply an earlier export: the stage 1 fixes and ordinary changes in the legacy workspace make it out of date.
Reuse the mapping tables and modify scripts instead, so you can run the same modify step on each new export.

## Plan the migration

| Step | What to do | Guide | Done when |
|---|---|---|---|
| 0.1 | List the legacy workspaces, their owners, and a target date for each. For more than one workspace, assess them all first (step 1.2), and use the portfolio report to order them. Migrate workspaces that share storage together. | [Assess many workspaces](01-prepare-legacy-workspace/01-assess.md#assess-many-workspaces) | Each workspace has an owner and a target date. |

## Stage 1: Prepare the legacy workspace

| Step | What to do | Guide | Done when |
|---|---|---|---|
| 1.1 | Set up the machine, the exporter, the identity for the migration, and a profile for the legacy workspace. | [Set up your environment](03-migrate-workspace-assets/01-setup.md) | The checklist on the setup page is complete. |
| 1.2 | Run the assessment: the export, the inventory, and `assess.py`. | [Assess the legacy workspace](01-prepare-legacy-workspace/01-assess.md) | You have `report.md`, `findings.csv`, and `external_locations.csv`. |
| 1.3 | Review the report with the workspace owner. Decide which jobs and folders to leave out (for example, inactive jobs in `ACT-001`). Decide which all-purpose clusters to create again in the new workspace (`CLU-001`), because the export for the migration doesn't include them. Record accepted exceptions. | [Limit the export](03-migrate-workspace-assets/02-export.md#limit-the-export), [Do not export all-purpose clusters](03-migrate-workspace-assets/02-export.md#do-not-export-all-purpose-clusters) | The scope and the exceptions are written down. |
| 1.4 | Fix the stage 1 findings in the legacy workspace: upgrade to Databricks Runtime 13.3 LTS or above (`DBR-001`), move init scripts, libraries, and files out of DBFS (`INIT-001`, `LIB-001`, `DBFS-001`), rebuild egg libraries as wheels (`LIB-002`), and move tables out of the DBFS root (`TBL-001`). | [Migration approach](../README.md#migration-approach), stage 1 | The workloads run in the legacy workspace after the changes. |
| 1.5 | From the assessment export, build the mapping tables and modify scripts for stage 3: node types, service principal application IDs, user names, groups, and Azure Key Vault-backed secret scopes. Test the scripts on a copy of the assessment export. | [Modify the exported Terraform](03-migrate-workspace-assets/03-modify.md) | The scripts run without manual edits. |
| 1.6 | Run the assessment again, and check that no stage 1 blockers remain: `assess.py ... --fail-on blocker --stages 1`. | [Assess the legacy workspace](01-prepare-legacy-workspace/01-assess.md) | The check exits with code 0. |

## Stage 2: Provision the new workspace

| Step | What to do | Guide | Done when |
|---|---|---|---|
| 2.1 | Deploy the new workspace, its networking (with virtual network encryption), and Unity Catalog. | [Security Reference Architecture](https://github.com/databricks/terraform-databricks-sra/tree/main/azure). *Guide to be added.* | The workspace and the metastore exist. |
| 2.2 | Configure the settings of the new workspace in code, not from the legacy export. | [`workspace-settings.example.tf`](../examples/03-migrate-workspace-assets/workspace-settings.example.tf) | The settings are applied. |
| 2.3 | Create or map the users, groups, and service principals. Create a storage credential and an external location for each storage root in `external_locations.csv`, and a volume for the artifacts moved out of DBFS. Add the identity for the migration as a workspace admin, with a Git credential. | *Guide to be added.* | Every principal and storage root in the mapping tables exists in the new environment. |
| 2.4 | Save the node types of the new workspace: `databricks clusters list-node-types --profile new --output json > node-types-new.json`. Update the node type mapping if a mapped node type isn't available. | [Map node types](03-migrate-workspace-assets/03-modify.md#map-node-types) | Every mapped node type has an empty `node_info`. |

## Stage 3: Migrate workspace assets

| Step | What to do | Guide | Done when |
|---|---|---|---|
| 3.1 | Export the legacy workspace again, with the scope from step 1.3. | [Export the legacy workspace](03-migrate-workspace-assets/02-export.md) | The export completes, with only the expected errors. |
| 3.2 | Copy the export, and run the modify scripts from step 1.5 on the copy. | [Modify the exported Terraform](03-migrate-workspace-assets/03-modify.md) | The scripts run without errors. |
| 3.3 | Run the readiness check on the modified copy: `assess.py --export-dir modified --new-node-types node-types-new.json --fail-on blocker`. Add `--allow <rule ID>` for each exception accepted in step 1.3. If the check fails, fix the modify scripts, not the copy, and repeat from step 3.2. | [Assess the legacy workspace](01-prepare-legacy-workspace/01-assess.md) | The check exits with code 0. |
| 3.4 | Run `terraform init` and `terraform plan` against the new workspace with provider 1.143.0, review the plan, then run `terraform apply`. | *Guide to be added.* | The apply completes. |
| 3.5 | Keep job schedules paused until the cutover, so jobs don't run in both workspaces. | [Common changes](03-migrate-workspace-assets/03-modify.md#common-changes) | No job in the new workspace has an active schedule. |

## Stage 4: Migrate data to Unity Catalog

| Step | What to do | Guide | Done when |
|---|---|---|---|
| 4.1 | Register the legacy tables as external tables in the catalog that the legacy `hive_metastore` maps to. Recreate views and functions, and map the table access control grants to Unity Catalog grants. Use the `TBL-*`, `FN-001`, and `GRANT-001` findings as the list. | *Guide to be added.* | Every table in scope is in Unity Catalog, with grants. |
| 4.2 | Convert the tables to managed tables where it makes sense, and update code to use Unity Catalog names and volumes (`CODE-*` findings). | *Guide to be added.* | The code findings for the workspace are fixed or accepted. |

## Stage 5: Validate and cut over

| Step | What to do | Guide | Done when |
|---|---|---|---|
| 5.1 | Run the critical workloads in the new workspace, and compare their results with the legacy workspace. | *Guide to be added.* | The workload owners sign off. |
| 5.2 | Freeze changes in the legacy workspace: no new or changed jobs, notebooks, or permissions. | *Guide to be added.* | The freeze is announced, with a start and end time. |
| 5.3 | Export again, and repeat steps 3.2 to 3.4 to apply the changes made since the migration export. | Steps 3.1 to 3.4 | The readiness check passes, and the apply completes. |
| 5.4 | Pause the schedules in the legacy workspace, unpause them in the new workspace, and move users and integrations to the new workspace URL. | *Guide to be added.* | Jobs run only in the new workspace. |
| 5.5 | Decommission the legacy workspace. Delete the client secret of the identity for the migration, remove the identity from both workspaces, and delete the exports, the inventory, and the Terraform state that you no longer need. | [Limit the credentials to the migration](03-migrate-workspace-assets/01-setup.md#limit-the-credentials-to-the-migration) | The legacy workspace and the migration credentials are removed. |
