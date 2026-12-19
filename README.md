# <img src="https://raw.githubusercontent.com/NL-BioImaging/OMERO.biomero/refs/tags/v1.2.1/webapp/src/img/biomero-logo.svg" alt="BIOMERO" height="28" style="height:28px; width:auto; vertical-align:middle;"> OMERO.biomero Plugin
[![Upload Python Package](https://github.com/NL-BioImaging/OMERO.biomero/actions/workflows/publish-to-pypi.yml/badge.svg?event=release)](https://github.com/NL-BioImaging/OMERO.biomero/actions/workflows/publish-to-pypi.yml) [![CI](https://github.com/NL-BioImaging/OMERO.biomero/actions/workflows/ci.yml/badge.svg)](https://github.com/NL-BioImaging/OMERO.biomero/actions/workflows/ci.yml)
> 🚀 **This package is part of <img src="https://raw.githubusercontent.com/NL-BioImaging/OMERO.biomero/refs/tags/v1.2.1/webapp/src/img/biomero-logo.svg" alt="BIOMERO" height="16" style="height:16px; width:auto; vertical-align:middle;"> BIOMERO 2.0** — For complete deployment and FAIR infrastructure setup, start with the [**NL-BIOMERO Documentation**](https://nl-bioimaging.github.io/NL-BIOMERO/) 📖



## Description

The OMERO.biomero plugin adds functionality to the OMERO web client, allowing users to upload images directly from the web client. The uploads are in-place, meaning that the data is not duplicated in OMERO but remains where it is. Users can monitor their uploads using a dashboard.

Additionally, the plugin provides a user-friendly interface to execute OMERO scripts and BioMero workflows and monitor their execution.

## Features

- **Image Uploads**: Upload images directly from the OMERO web client without duplicating data.
- **Upload Monitoring**: Follow your imports in **Import > Monitor**, a native page with filters, plain-language failure summaries and links to the imported data.
- **Script Execution**: Execute OMERO scripts through a user-friendly interface and monitor their execution.
- **Workflow Execution**: Execute BIOMERO workflows on SLURM cluster and follow them in **Analyze > Status**, a native page with live progress, steps, Slurm jobs, statistics and plain-language failure summaries.
- **Detached Workflow Execution**: With a compatible BIOMERO worker supervisor, queued workflows continue after the submitting browser or OMERO session ends.
- **Optional ROI Output**: Import label-image results and convert them into Polygon or Mask ROIs on the original images. BIOMERO automatically matches results to source images and selects label-like outputs on a best-effort basis.

### Detached workflows and session guidance

> **New in OMERO.biomero 1.7:** `BIOMERO_DETACHED_WORKFLOWS` is an opt-in
> feature flag. Installing or upgrading the plugin does not enable it. Existing
> and custom deployments retain inline execution while
> `BIOMERO_DETACHED_WORKFLOWS` is
> absent or false; administrators must opt in through their deployment
> configuration.

OMERO.biomero reads `BIOMERO_DETACHED_WORKFLOWS` so its submission message can
match the backend execution mode. When detached mode is enabled, the successful
response confirms that the workflow was handed to the background supervisor;
the user may close the tab or browser, and monitoring and automatic result
import continue independently of that web session. Deployments do not need
seven-day or infinite OMERO sessions, or an unusually large web-session cookie,
just to cover the complete workflow duration.

When detached mode is disabled, OMERO.biomero retains the warning to keep the
browser and OMERO session active because the workflow still runs inline.
NL-BIOMERO applies the setting consistently to the web and worker services. See the
[NL-BIOMERO detached-workflow guide](https://nl-bioimaging.github.io/NL-BIOMERO/latest/sysadmin/detached-workflows.html)
for configuration and verification.

### Native status pages and the optional Metabase backup

**Import > Monitor** and **Analyze > Status** are native pages and need no Metabase. A member sees their own imports and runs;
an administrator can also switch to all users. Set `BIOMERO_STATUS_DASHBOARD=metabase` on OMERO web to show the
Metabase dashboards instead. That mode needs `METABASE_SITE_URL`, `METABASE_SECRET_KEY` and both dashboard IDs;
with incomplete settings the plugin logs a warning and uses the native pages. Leave the variable unset (or `native`) for the native pages.

Administrators can open a bounded log excerpt in the detail of an import (the importer's files for that order) and of a
workflow run (the worker's log lines for that run). It needs the log folders mounted read-only on OMERO web and named in
`BIOMERO_IMPORTER_LOGS_PATH` and `BIOMERO_WORKER_LOGS_PATH`; where a variable is unset the page says logs are not
available. For a run or import the excerpt only reads the part of the log that covers its time (the rotated
files whose time span overlaps, entered by binary search on the line timestamps), so older runs are found too, within
bounded reads; it assumes the logs print UTC timestamps, as the containers do by default. The owner of a run also gets a link to the output OMERO keeps for the script that started it.

### File annotation destination behavior

Workflow dialogs now let users choose where non-image result files are
attached. The new UI defaults to **Auto**, which attaches to the selected
result destination when one exists and otherwise to the input container. This
is an intentional behavior change from older dialogs, which attached files to
the input Dataset or Plate. Cached and older clients that do not send the new
destination field retain that historical input-container behavior.

## Technologies Used

- **Frontend**: React
- **Backend**: Python/Django

## Group folder mapping compatibility

Administrators manage importer group-to-folder mappings in the importer Admin
Settings page. Saving mappings always writes the complete mapping object to:

- `group-mappings.json`, configured by `OMERO_BIOMERO_GROUP_MAPPINGS_FILE`.

When `biomero-config.json` already exists, saving also replaces its
`group_mappings` key. A missing legacy config is not created solely for group
mappings. Its location is configured by `OMERO_BIOMERO_CONFIG_FILE`.

The conditional second write preserves compatibility with BIOMERO scripts that still read
`biomero-config.json["group_mappings"]` directly. Both locations are replaced
with the complete submitted object, so deleting a mapping in the UI also removes
it from both files. Other top-level keys in `biomero-config.json` are preserved.

Reads remain backward compatible with deployments that only have
`biomero-config.json`: mappings from both files are merged, and values from
`group-mappings.json` take precedence when the same group exists in both.

## Development

### Reusing previous workflow settings

In the Run panel, open **Previous runs** alongside Image Workflows and Plate
Workflows, without selecting data first. The shared search accepts a workflow
name or UUID. Runs are listed newest first, with details beside the list on
wide screens and below it on narrow screens. **Load more runs** appends older
runs without changing the selected run. There is no separate history popup.

- **Run again** loads the original Image or Plate selection.
- **Use settings on selected data** is offered inside the workflow dialog when
  input data is selected, and keeps that selection instead.
- **Configure Workflow → Reuse previous settings** embeds the same picker inside either
  workflow dialog. Applying a run here restores its workflow parameters and
  version, keeping current input data, batching and output options unchanged.

Both actions open the normal workflow dialog for review; neither submits a job.
The recorded workflow version must still be installed. Missing original inputs
prevent Run again, but do not prevent applying settings to other accessible data.
Output destinations and attachments must be reviewed. ROI clearing and deletion
of label images are always off when loading history.

The existing step banners identify the source run; the title stays compact. Parameter badges
show which values were restored and which have since been modified. Output
suggestions reflect options enabled in the source run; disabled suggestions
are orange. Destructive options receive a review warning only if the source
run enabled them. The submission confirmation identifies unchanged parameter
sets without claiming that changed inputs or output destinations are identical.

History currently includes only the signed-in user's runs in the active group.
It reads the existing workflow-progress index and replays the recorded workflow
and task aggregates; it does not rely on OMERO key/value annotations or write to
the tracking database. Reuse supports runs containing one scientific workflow
with recorded Image or Plate inputs. Older incomplete records or multi-workflow
pipelines display an explanation instead of guessing settings.

This is a new execution through the existing submission path, not recovery of an
old job or a guarantee of identical results. Sharing and durable rerun lineage
are not included in this first implementation.

The following instructions assume Ubuntu OS.
For development, we use [NL-BIOMERO](https://github.com/NL-BioImaging/NL-BIOMERO) - dockerized OMERO setup.

### Plate ROI postprocessing TODO

ROI creation from workflow label Images is currently exposed only for Image
and Dataset workflows. The Plate workflow UI deliberately hides this option,
while the backend continues to normalize requests from older clients to
`createRois=false` for compatibility.

The existing result code can enumerate the original Images in a Plate, but its
general result-to-source matcher still relies on names, similarity, and stable
ordering. Plate ROI support must instead pair only label-backed result Images
to their original Images by exact Plate/well/field membership (for example,
`A/1/1` to `A/1/1`). It must also exclude the normal source-backed result Plate
from label conversion and validate matching dimensions and coordinates before
calling `Labels2Rois`. Keep the UI gate until those rules have unit coverage and
a live multi-well Plate test.

### Setup and development of plugin core/Django files

1. Install Docker.
2. Clone the [omero-biomero](https://github.com/NL-BioImaging/OMERO.biomero.git).
3. Clone the [NL-BIOMERO](https://github.com/NL-BioImaging/NL-BIOMERO) repository and enter it.
4. **Folders with both repositories must be in the same parent folder**.
5. Enter `NL-BIOMERO` repository and start OMERO containers: `docker compose --file docker-compose-dev.yml up`. This compose file enables restarting OMERO Webclient server without causing the container to exit. It does **not** automatically start the Webclient server. It also mounts omero-biomero as a volume in the Webclient container. Changes to the plugin code are automatically reflected in the Webclient because pip installs the plugin in editable mode (see below).
6. In new terminal, enter `omero-biomero` repository and execute `./omero-init.sh`. This will start the OMERO Webclient server **in background mode**. It also installs the plugin in editable mode, so changes to the plugin code are automatically reflected in the Webclient.
7. After making changes to the code **outside of the folder webapp**, they should be automatically reflected in the webclient. You can also execute `./omero-update.sh` to restart the Webclient server and apply changes.

### Workflow input formats

Workflow input defaults to OME-Zarr 0.4 / Zarr v2. Administrators can enable
**Zarr v3 input (OME-Zarr 0.5)** below **Zarr Format Required** on workflow cards.
The suboption is available when Zarr input is enabled manually or required by
the descriptor or plate mode. Hover a disabled switch for its prerequisite.
The existing workflow icon turns green for v3; its tooltip names both versions. This
stores a JSON list in `[UI] zarr_v3_workflows`; a missing or empty list uses v2.
Native Zarr workflows can opt in regardless of descriptor style, including
BIAFLOWS. The legacy TIFF conversion route always uses v2. Saved
user forms cannot override this policy. Save Settings applies to new runs;
resuming a detached run keeps its recorded format.

Bilayers descriptors currently supply Zarr and plate requirements, but no Zarr
version capability. Refreshing a descriptor preserves the manual version choice;
Zarr support alone never enables v3. Disabling Zarr clears the v3 suboption when
no descriptor or plate requirement remains. Both the form and API reject saving
v3 without Zarr or plate input. The existing INI keys and internal
`ZARR` format value are unchanged.

Deploy the matching core and scripts changes before this plugin. Matching-format
backing stores are reused directly; mismatches become temporary workflow inputs
with pixels and labels preserved. Canonical stores retain their original format.
Returned data with a different canonical format stays full, without cross-format
shallowing or a second canonical copy.

Configure workflow and storage options through the
[NL-BIOMERO administrator guide](https://nl-bioimaging.github.io/NL-BIOMERO/latest/sysadmin/omero-biomero-admin.html).
Storage joined into the import mount with symbolic links needs the
`ALLOWED_IMPORT_ROOTS` environment variable; see
[storage joined with links](https://nl-bioimaging.github.io/NL-BIOMERO/latest/sysadmin/omero-biomero-admin.html#linked-storage).

### Testing

To run tests, create virtual environment, activate it and install the package in editable mode (this automatically pulls all dependencies from setup.py):

```
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate
pip install -e .
```

Then you can run the tests using:

```
python manage.py test
```

**Note**: All dependencies, including BIOMERO core and the importer with identity support, are automatically installed from the version ranges in `setup.py` when you install with `-e .`.

### Setup and development of the plugin frontend

1. Install Node.js and Yarn.
   - For Windows, install Corepack as superuser, then you can run yarn commands like `corepack yarn install`
2. Enter `omero-biomero` repository and enter the `webapp` folder.
3. Run `yarn install` to install the necessary packages.
4. Run `yarn watch` to watch for changes in the code and automatically rebuild the code on save. Each time code is rebuilt, Webclient server will automatically restart (~30s), which will update JS bundle in the Webclient static folder. Reload the Webclient page to see changes.
5. To build the code for production, run `yarn build`. This will also copy the JS bundle to the Webclient static folder and restart the Webclient server.

### Troubleshooting

- Sometimes the plugin page loading will fail after multiple server restarts and you will see 404 error in the console, informing that plugin JS bundle could not be found, even though the files \*_are_ present on the server at the correct location. We found that the only way to fix this is to restart NL-BIOMERO containers: `docker compose --file docker-compose-dev.yml up` in the `NL-BIOMERO` repository.
