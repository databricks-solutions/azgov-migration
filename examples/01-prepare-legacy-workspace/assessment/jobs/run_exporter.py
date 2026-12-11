# Databricks notebook source
# MAGIC %md
# MAGIC # Run the exporter
# MAGIC
# MAGIC Downloads a pinned version of the Databricks Terraform provider (which includes the exporter), verifies its
# MAGIC checksum, exports the workspace that this job runs in, and copies the export to `output_path`.
# MAGIC
# MAGIC The exporter authenticates as the identity that runs the job, which must be a workspace admin. It runs with
# MAGIC `-noformat`, so the cluster doesn't need Terraform.
# MAGIC
# MAGIC If the cluster can't reach GitHub, download the provider zip file and `SHA256SUMS` file to a folder that the
# MAGIC cluster can read, and set `exporter_source` to that folder.

# COMMAND ----------

import hashlib
import os
import shlex
import subprocess
import tempfile
import urllib.request
import zipfile

RELEASE_URL = "https://github.com/databricks/terraform-provider-databricks/releases/download/v{version}"


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch(dbutils, source, name, dest):
    """Copy `name` from a folder that dbutils can read, or download it from an https URL."""
    if source.startswith("https://"):
        urllib.request.urlretrieve(f"{source.rstrip('/')}/{name}", dest)
    else:
        dbutils.fs.cp(f"{source.rstrip('/')}/{name}", f"file:{dest}")


def install(dbutils, version, source, workdir):
    zip_name = f"terraform-provider-databricks_{version}_linux_amd64.zip"
    sums_name = f"terraform-provider-databricks_{version}_SHA256SUMS"
    zip_path, sums_path = os.path.join(workdir, zip_name), os.path.join(workdir, sums_name)
    fetch(dbutils, source, zip_name, zip_path)
    fetch(dbutils, source, sums_name, sums_path)
    with open(sums_path) as f:
        expected = {line.split()[1]: line.split()[0] for line in f if line.strip()}.get(zip_name)
    if not expected:
        raise RuntimeError(f"No checksum for {zip_name} in {sums_name}.")
    actual = sha256(zip_path)
    if actual != expected:
        raise RuntimeError(f"Checksum mismatch for {zip_name}: expected {expected}, got {actual}.")
    with zipfile.ZipFile(zip_path) as z:
        z.extractall(workdir)
    binary = os.path.join(workdir, f"terraform-provider-databricks_v{version}")
    os.chmod(binary, 0o755)
    return binary


def main(dbutils):
    widgets = {
        "output_path": "dbfs:/FileStore/azgov-migration/assessment/export",
        "exporter_version": "1.143.0",
        "exporter_source": "",
        "listing": "all,-settings,-wsconf",
        "services": "all,-settings,-wsconf",
        "exclude_regex": "azgov-migration-assessment",
        "extra_args": "",
    }
    for key, default in widgets.items():
        dbutils.widgets.text(key, default)
    p = {key: dbutils.widgets.get(key).strip() for key in widgets}
    source = p["exporter_source"] or RELEASE_URL.format(version=p["exporter_version"])

    ctx = dbutils.notebook.entry_point.getDbutils().notebook().getContext()
    workdir = tempfile.mkdtemp(prefix="exporter-")
    binary = install(dbutils, p["exporter_version"], source, workdir)
    export_dir = os.path.join(workdir, "export")

    # Run with a clean environment, so that no other DATABRICKS_* variable on the cluster changes the authentication.
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": workdir,
        "DATABRICKS_HOST": ctx.apiUrl().get(),
        "DATABRICKS_TOKEN": ctx.apiToken().get(),
        "DATABRICKS_AUTH_TYPE": "pat",
    }
    cmd = [binary, "exporter", "-skip-interactive", "-noformat", f"-directory={export_dir}",
           f"-listing={p['listing']}", f"-services={p['services']}"]
    if p["exclude_regex"]:
        cmd.append(f"-excludeRegex={p['exclude_regex']}")
    cmd += shlex.split(p["extra_args"])
    print("Running:", " ".join(shlex.quote(c) for c in cmd[1:]))
    log_path = os.path.join(workdir, "exporter.log")
    with open(log_path, "w") as log:
        result = subprocess.run(cmd, env=env, stdout=log, stderr=subprocess.STDOUT, cwd=workdir, check=False)
    with open(log_path) as log:
        lines = log.readlines()
    print("".join(lines[-40:]))
    if result.returncode != 0:
        raise RuntimeError(f"The exporter failed with exit code {result.returncode}. See the log above.")

    os.replace(log_path, os.path.join(export_dir, "exporter.log"))
    dbutils.fs.rm(p["output_path"], True)
    dbutils.fs.cp(f"file:{export_dir}", p["output_path"], True)
    print(f"Wrote the export to {p['output_path']}")


# COMMAND ----------

if __name__ == "__main__":
    main(dbutils)  # noqa: F821 - dbutils is defined in Databricks notebooks
