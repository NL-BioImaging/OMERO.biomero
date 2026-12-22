import datetime
import json
import logging
import os
import re
import tempfile
import threading
from collections import namedtuple
from urllib.parse import urlsplit
from django.core.cache import caches
from django.core.cache.backends.dummy import DummyCache
from django.core.cache.backends.filebased import FileBasedCache
from django.core.cache.backends.locmem import LocMemCache

from biomero import SlurmClient
from biomero.constants import workflow_batched, workflow, transfer
import biomero.constants as constants
from django.http import JsonResponse
from django.views.decorators.http import require_http_methods
from omeroweb.webclient.decorators import login_required
from omero.rtypes import unwrap, rbool, wrap, rlong, rlist
import omero.model

from biomero.detached import detached_mode_enabled
from . import cluster_status
from .config_validation import (
    MAX_DESCRIPTOR_LOOKUP_TIMEOUT_SECONDS, UI_ALLOW_DANGEROUS_JOBS,
    UI_DESCRIPTOR_LOOKUP_TIMEOUT, UI_MAX_BATCH_JOBS, valid_repository,
)
from .utils import internal_error_response, parse_bool_env

logger = logging.getLogger(__name__)


START_FAILED_MESSAGE = (
    "The workflow could not be started. Contact your administrator if this repeats."
)

# Built-in batch limits, matching the web form when [UI] does not set them.
DEFAULT_MAX_BATCH_JOBS = 100
SAFE_MAX_BATCH_JOBS = 10
# Seconds the web waits for a descriptor from GitHub when [UI] does not set it.
DEFAULT_DESCRIPTOR_LOOKUP_TIMEOUT_SECONDS = 5
# Start of the biomero core messages that are safe and useful to show.
SHOWN_DESCRIPTOR_ERRORS = ("No descriptor file found", "GitHub rate limit exceeded")


def batch_job_limit() -> int:
    """Return the most parallel jobs the administrator allows per batched run.

    Mirrors the web form: max_batch_jobs (default 100) caps the jobs, and
    exactly "false" for allow_dangerous_jobs lowers the cap to the safe range
    of 10, as the form reads it. An unreadable or invalid max_batch_jobs
    falls back to the safe range.

    Returns:
        The maximum number of jobs one batched run may start.
    """
    try:
        config = SlurmClient.load_config()
        configured = config.get("UI", UI_MAX_BATCH_JOBS, fallback="").strip()
        limit = int(configured) if configured else DEFAULT_MAX_BATCH_JOBS
        if config.get("UI", UI_ALLOW_DANGEROUS_JOBS, fallback="") == "false":
            limit = min(limit, SAFE_MAX_BATCH_JOBS)
        return limit
    except Exception as exc:
        logger.warning(f"Could not read the batch job limit: {exc}")
        return SAFE_MAX_BATCH_JOBS


def descriptor_lookup_timeout() -> int:
    """Return the seconds a web request waits for a descriptor from GitHub.

    Returns:
        The [UI] descriptor_lookup_timeout, or the default when it is blank,
        unreadable or out of range.
    """
    try:
        configured = SlurmClient.load_config().get(
            "UI", UI_DESCRIPTOR_LOOKUP_TIMEOUT, fallback="").strip()
        seconds = int(configured) if configured else DEFAULT_DESCRIPTOR_LOOKUP_TIMEOUT_SECONDS
        if 1 <= seconds <= MAX_DESCRIPTOR_LOOKUP_TIMEOUT_SECONDS:
            return seconds
        raise ValueError(f"{seconds} is out of range")
    except Exception as exc:
        logger.warning(f"Using the default descriptor lookup timeout: {exc}")
        return DEFAULT_DESCRIPTOR_LOOKUP_TIMEOUT_SECONDS


def web_descriptor_lookup(sc: SlurmClient, workflow_or_url: str) -> dict:
    """Fetch a workflow descriptor for a web request: a short wait, no retries.

    On failure the callers fall back to their cached or stale copy.

    Args:
        sc: The BIOMERO client.
        workflow_or_url: A configured workflow name or a GitHub repository URL.

    Returns:
        The descriptor in biomero-schema format.
    """
    return sc.generic_descriptor_from_github(
        workflow_or_url, timeout=descriptor_lookup_timeout(), max_retries=0)


def repository_key(repo_url: str) -> tuple | None:
    """Return the lower-case (owner, repository) of a GitHub repository URL.

    Returns:
        The pair, or None when the URL has no owner and repository.
    """
    parts = urlsplit(str(repo_url)).path.strip("/").split("/")
    return (parts[0].lower(), parts[1].lower()) if len(parts) >= 2 else None


def repo_lookup_refusal(conn, repo_url: str):
    """Check that this user may look up a repository's descriptor.

    Admins may look up any valid GitHub repository (the settings form checks
    a repository before it is saved); members only a repository of a
    configured workflow, any version of it.

    Args:
        conn: The OMERO connection of the current user.
        repo_url: The requested GitHub repository URL.

    Returns:
        An error response, or None when the lookup is allowed.
    """
    if not valid_repository(repo_url):
        return JsonResponse({"error": "Not a valid GitHub repository URL"}, status=400)
    if conn.isAdmin():
        return None
    configured = {
        repository_key(url) for url in _workflow_config().slurm_model_repos.values()}
    if repository_key(repo_url) in configured:
        return None
    logger.warning(f"Refused descriptor lookup of a repository that is not configured: {repo_url}")
    return JsonResponse(
        {"error": "Only the repositories of configured workflows can be looked up"}, status=403)


def batch_limit_error(params: dict) -> str | None:
    """Explain why a batched run breaks the batch job limit.

    Args:
        params: The submitted run parameters (IDs and batchSize).

    Returns:
        The error message, or None when the run is within the limit or its
        input selection is invalid (the run endpoint rejects that itself).
    """
    input_ids = params.get("IDs")
    if not isinstance(input_ids, list) or not input_ids:
        return None
    batch_size = params.get("batchSize", len(input_ids))
    if type(batch_size) is not int or batch_size < 1:
        return "batchSize must be a positive integer"
    job_count = -(-len(input_ids) // batch_size)
    max_jobs = batch_job_limit()
    if job_count > max_jobs:
        return (f"This run would start {job_count} parallel jobs; "
                f"the administrator allows at most {max_jobs}.")
    return None


def plate_label_preview_allowed():
    """Return the administrator-managed UI policy; missing stays disabled."""
    try:
        config = SlurmClient.load_config()
        return config.getboolean(
            "UI", "allow_plate_label_preview", fallback=False
        )
    except Exception as exc:
        logger.warning("Could not read Plate label preview policy: %s", exc)
        return False


def original_pixel_comparison_default(workflow_name):
    """Resolve the web UI's workflow default; absent or invalid stays false."""
    try:
        config = SlurmClient.load_config()
        names = json.loads(config.get(
            "UI", "original_pixels_not_required_workflows", fallback=""
        ) or "[]")
        return (isinstance(names, list)
                and all(isinstance(name, str) for name in names)
                and workflow_name in names)
    except Exception as exc:
        logger.warning("Could not read original-pixel comparison policy: %s", exc)
        return False


def workflow_compute_options(slurm_client: SlurmClient, workflow_name: str) -> dict:
    """Resolve the administrator's CPU/GPU policy for a workflow's run form.

    BIOMERO core reads the same values at submission: ``<name>_use_gpu`` in
    ``[WORKFLOWS]`` is the default when a run does not choose, and only with
    ``inject_gpu_flag`` does a run's ``use_gpu`` input change the Slurm
    resources.

    Args:
        slurm_client: A client built from the BIOMERO configuration.
        workflow_name: The configured workflow name.

    Returns:
        dict: ``gpuDefault`` (the workflow's GPU default) and ``gpuPerRun``
            (whether a run's choice changes the Slurm resources).
    """
    return {
        "gpuDefault": bool(slurm_client.slurm_model_use_gpu.get(
            workflow_name.lower(), False)),
        "gpuPerRun": bool(slurm_client.inject_gpu_flag),
    }


def get_roi_script_capability(script_service, scripts=None):
    """Ask OMERO whether the optional Labels2Rois script is installed."""
    scripts = scripts if scripts is not None else script_service.getScripts()
    matches = [script for script in scripts
               if unwrap(script.getName()) == constants.LABELS_TO_ROIS_SCRIPT]
    if not matches:
        return {
            "available": False,
            "reason": "The Labels2Rois utility script is not installed.",
        }

    return {
        "available": True,
        "reason": None,
    }


@login_required()
@require_http_methods(["POST"])
def run_workflow_script(request, conn=None, **kwargs):
    """
    Trigger a specific OMERO script to run based on the provided script name and parameters.
    """
    try:
        # Parse the incoming request body for workflow and script details
        data = json.loads(request.body)
        # Prefer workflow name from URL (new API), fallback to body (old API)
        workflow_name = kwargs.get("name") or data.get("workflow_name")
        if not workflow_name:
            return JsonResponse({"error": "workflow_name is required"}, status=400)
        params = data.get("params", {})
        if workflow.SKIP_ORIGINAL_PIXEL_COMPARISON in params:
            skip_original_pixel_comparison = params[
                workflow.SKIP_ORIGINAL_PIXEL_COMPARISON]
            if type(skip_original_pixel_comparison) is not bool:
                return JsonResponse({
                    "error": f"{workflow.SKIP_ORIGINAL_PIXEL_COMPARISON} must be a Boolean"
                }, status=400)
        else:
            skip_original_pixel_comparison = original_pixel_comparison_default(
                workflow_name)
        launch_warnings = []
        # One reader of the setting, shared with the scripts and the worker.
        execution_mode = (
            "detached" if detached_mode_enabled() else "inline"
        )
        if params.get("importPlateLabelPreview", False) and not plate_label_preview_allowed():
            return JsonResponse({
                "error": "Plate mask previews are disabled by the administrator"
            }, status=400)
        if (params.get("importPlateLabelPreview", False) and not parse_bool_env(
                os.environ.get("BIOMERO_SHALLOW_ZARR"), default=False)):
            return JsonResponse({
                "error": (
                    "Plate mask preview requires BIOMERO_SHALLOW_ZARR=true"
                )
            }, status=400)
        
        # Determine which script to use based on batch processing settings
        batch_enabled = params.get("batchEnabled", False)
        batch_error = batch_limit_error(params) if batch_enabled else None
        if batch_error:
            logger.info(
                f"Rejected batched run of workflow {workflow_name}: {batch_error}")
            return JsonResponse({"error": batch_error}, status=400)
        script_name = constants.RUN_WF_BATCHED_SCRIPT if batch_enabled else constants.RUN_WF_SCRIPT
        
        # Extract and use the active group ID if provided from the frontend
        active_group_id = params.pop("active_group_id", None)
        
        # Get the current user's username and available groups for debugging
        current_user = conn.getUser()
        username = current_user.getName()
        
        # Use group switching approach similar to BIOMERO.importer
        if active_group_id is not None:
            logger.info(
                f"Switching to group {active_group_id} for user {username} "
                f"in workflow {workflow_name}"
            )
            
            # Use the same approach as BIOMERO.importer: switch to group
            # This ensures OMERO script runs with correct group permissions
            try:
                # First, try to set the group directly if the user has access
                conn.setGroupForSession(active_group_id)
                
                # Verify the group switch was successful
                current_group = conn.getEventContext().groupId
                if current_group != active_group_id:
                    logger.warning(
                        f"Group switch may not have taken effect. "
                        f"Expected: {active_group_id}, Current: {current_group}"
                    )
                else:
                    logger.info(
                        f"Successfully switched to group {active_group_id} "
                        f"for workflow {workflow_name}"
                    )
                
            except Exception as group_error:
                logger.error(
                    f"Failed to switch to group {active_group_id}: "
                    f"{group_error}"
                )
                return JsonResponse({
                    "error": f"Cannot access group {active_group_id}. "
                             "Check group permissions."
                }, status=403)
        else:
            # Log when no group is specified (uses default)
            current_group = conn.getEventContext().groupId
            logger.info(
                f"No group specified for workflow {workflow_name}, "
                f"using current group {current_group}"
            )

        # Apply BIOMERO's type conversion logic
        params = prepare_workflow_parameters(workflow_name, params)

        # Verify group context before running script
        current_context = conn.getEventContext()
        current_group_id = current_context.groupId
        current_user_id = current_context.userId
        
        logger.info(
            f"BIOMERO GROUP DEBUG: About to run script {script_name} "
            f"for workflow {workflow_name} "
            f"with user {current_user_id} in group {current_group_id}. "
            f"Originally requested group: {active_group_id}"
        )
        
        if active_group_id and current_group_id != active_group_id:
            logger.error(
                f"Group context mismatch! Expected: {active_group_id}, "
                f"Actual: {current_group_id}"
            )
            return JsonResponse({
                "error": f"Group context failed to switch to "
                         f"{active_group_id}. "
                         f"Currently in group {current_group_id}."
            }, status=500)

        # Connect to OMERO Script Service
        svc = conn.getScriptService()

        # No start while the stored check says the cluster is unreachable.
        refusal = cluster_status.refuse_start_message(svc)
        if refusal:
            logger.info(
                f"Refused a start of {workflow_name}: cluster unreachable")
            return JsonResponse({"error": refusal}, status=503)

        # Find the workflow script by name
        scripts = svc.getScripts()
        script = None
        for s in scripts:
            if unwrap(s.getName()) == script_name:
                script = s
                break

        if not script:
            return JsonResponse(
                {"error": f"Script {script_name} not found on server"}, status=404
            )

        # Run the script with parameters
        script_id = int(unwrap(script.id))
        input_ids = params.get("IDs", [])
        data_type = params.get("Data_Type", "Image")
        if not isinstance(input_ids, list) or not input_ids or any(
            type(value) is not int or value <= 0 for value in input_ids
        ):
            return JsonResponse({
                "error": "Select at least one valid OMERO image or plate before submitting."
            }, status=400)
        out_email = params.get("receiveEmail")
        attach_og = params.get("attachToOriginalImages")
        import_zp = params.get("importAsZip")
        uploadcsv = params.get("uploadCsv")
        output_ds = params.get("selectedDatasets", [])
        output_sc = params.get("selectedScreens", [])
        output_ds_id = params.get("selectedDatasetId")  # OMERO ID (int or None)
        output_sc_id = params.get("selectedScreenId")   # OMERO ID (int or None)
        import_plate_label_preview = bool(
            params.get("importPlateLabelPreview", False))
        plate_label_preview_name = str(
            params.get("plateLabelPreviewName", "") or "").strip()
        rename_enabled = params.get("enableRename", False)
        rename_pt = params.get("renamePattern", "")
        version = params.get("version")
        attach_file_outputs = params.get("attachFileOutputs", False)
        file_output_target = params.get("fileOutputTarget")
        if file_output_target is None:
            # Cached/older clients did not send a target mode. Preserve the
            # historic input Dataset/Plate behavior for those submissions.
            file_output_target = constants.file_output_targets.INPUT_CONTAINER
        if file_output_target not in constants.file_output_targets.USER_VALUES:
            return JsonResponse({
                "error": "Invalid file annotation destination"
            }, status=400)
        create_rois = bool(params.get("createRois", False))
        delete_label_images_after_rois = bool(
            params.get("deleteLabelImagesAfterRois", False))
        clear_existing_rois = bool(params.get("clearExistingRois", False))
        clear_roi_filter = str(params.get("clearRoiFilter", "") or "").strip()
        roi_label_pattern = str(params.get("roiLabelPattern", "") or "").strip()
        roi_shape = str(params.get("roiShape", "Polygon") or "Polygon")
        roi_color = str(params.get("roiColor", "") or "").strip().upper()
        # EXPERIMENTAL: ZARR format support
        use_zarr = params.get("useZarrFormat", False)
        # The web form supplies its configured choice through the script input.
        # The legacy TIFF helper always needs v2 material.
        ome_zarr_version = (
            params.get("omeZarrVersion") or transfer.OME_ZARR_VERSION_0_4
        ) if use_zarr else transfer.OME_ZARR_VERSION_0_4
        if ome_zarr_version not in (
            transfer.OME_ZARR_VERSION_0_4, transfer.OME_ZARR_VERSION_0_5
        ):
            return JsonResponse({"error": "Unsupported OME-Zarr version"}, status=400)
        # Batch processing parameters
        batch_count = params.get("batchCount", 1)
        batch_size = params.get("batchSize", len(input_ids) if input_ids else 1)

        # This optional view is meaningful only for a Plate result imported to
        # a Screen. SLURM_Run_Workflow applies the importer/shallow feature
        # gates as the final authority; normalize the UI contract here too.
        import_plate_label_preview = bool(
            import_plate_label_preview
            and data_type == transfer.DATA_TYPE_PLATE
            and (output_sc or output_sc_id)
        )
        if not import_plate_label_preview:
            plate_label_preview_name = ""

        if create_rois and data_type == transfer.DATA_TYPE_PLATE:
            create_rois = False
            launch_warnings.append({
                "code": "roi_plate_unsupported",
                "message": (
                    "ROI postprocessing for Plate workflows is not yet "
                    "supported; the Plate result will still be imported."
                ),
            })

        if create_rois:
            roi_capability = get_roi_script_capability(svc, scripts)
            if not roi_capability["available"]:
                create_rois = False
                launch_warnings.append({
                    "code": "roi_script_unavailable",
                    "message": (
                        "ROI postprocessing was requested but will be skipped: "
                        f"{roi_capability['reason']}"
                    ),
                })
            else:
                has_import_destination = bool(
                    output_ds or output_sc or output_ds_id or output_sc_id)
                if not has_import_destination:
                    return JsonResponse({
                        "error": (
                            "ROI creation requires importing result images "
                            "into a Dataset or Screen."
                        )
                    }, status=400)
                if roi_shape not in ("Polygon", "Mask"):
                    return JsonResponse({
                        "error": "ROI shape must be Polygon or Mask"
                    }, status=400)
                if roi_color and not re.fullmatch(r"#[0-9A-F]{6}", roi_color):
                    return JsonResponse({
                        "error": "ROI color must be empty or use #RRGGBB format"
                    }, status=400)
                # An empty selector requests conservative, best-effort
                # selection after imported results are matched to sources.
                # The frontend already uses its loaded descriptor to send "*"
                # when every image output is declared as a label. Do not fetch
                # descriptors again here: that adds an external GitHub request
                # to workflow submission and can exceed Gunicorn's timeout.

        delete_label_images_after_rois = (
            create_rois and delete_label_images_after_rois)
        clear_existing_rois = create_rois and clear_existing_rois
        if not clear_existing_rois:
            clear_roi_filter = ""

        # Convert provided params to OMERO rtypes using wrap
        known_params = [
            transfer.DATA_TYPE,
            transfer.IDS,
            "receiveEmail",
            "importAsZip",
            "uploadCsv",
            "attachToOriginalImages",
            "selectedDatasets",
            "selectedScreens",
            "selectedDatasetId",
            "selectedScreenId",
            "importPlateLabelPreview",
            "plateLabelPreviewName",
            "renamePattern",
            "enableRename",
            "workflow_name",
            "cytomine_host",
            "cytomine_id_project",
            "cytomine_id_software",
            "cytomine_private_key",
            "cytomine_public_key",
            "version",
            "useZarrFormat",  # EXPERIMENTAL: ZARR format support
            workflow.SKIP_ORIGINAL_PIXEL_COMPARISON,
            "omeZarrVersion",  # handled explicitly below
            "batchEnabled",   # Frontend flag (not sent to script)
            "batchCount",     # Frontend calculated (not sent to script)
            "batchSize",      # Converted to Batch_Size for script
            "attachFileOutputs",  # Converted to workflow.OUTPUT_ATTACH_FILE_OUTPUTS
            "fileOutputTarget",   # Converted to workflow target policy
            "createRois",         # Converted to workflow.OUTPUT_CREATE_ROIS
            "deleteLabelImagesAfterRois",  # Converted to workflow.ROI_DELETE_LABEL_IMAGES
            "clearExistingRois",      # Converted to workflow.ROI_CLEAR_EXISTING
            "clearRoiFilter",         # Converted to workflow.ROI_CLEAR_FILTER
            "roiLabelPattern",    # Converted to workflow.ROI_LABEL_PATTERN
            "roiShape",           # Converted to workflow.ROI_SHAPE
            "roiColor",           # Converted to workflow.ROI_COLOR
        ]
        # File-attachment params arrive as FILE_{param_id}: int annotation ID.
        # Must be rlong — wrap() would give rstring if the value is a string.
        inputs = {
            f"{workflow_name}_|_{key}": wrap(value)
            for key, value in params.items()
            if key not in known_params and not key.startswith("FILE_")
        }
        inputs.update({
            f"{workflow_name}_|_FILE_{key[5:]}": (
                rlist([rlong(int(v)) for v in value if v not in ('', None)])
                if isinstance(value, list)
                else rlong(int(value))
            )
            for key, value in params.items()
            if key.startswith("FILE_") and value not in (None, '', [])
        })
        inputs.update(
            {
                workflow_name: rbool(True),
                f"{workflow_name}_Version": wrap(version),
                transfer.IDS: wrap([rlong(i) for i in input_ids]),
                transfer.DATA_TYPE: wrap(data_type),
                workflow.EMAIL: rbool(out_email),
                workflow.USE_ZARR_FORMAT: rbool(use_zarr),  # EXPERIMENTAL
                workflow.SKIP_ORIGINAL_PIXEL_COMPARISON: rbool(
                    skip_original_pixel_comparison),
                transfer.OME_VERSION: wrap(ome_zarr_version),
                workflow_batched.BATCH_SIZE: wrap(batch_size) if batch_enabled else None,  # Only for batched script
                workflow.SELECT_IMPORT: rbool(True),
                workflow.OUTPUT_PARENT: rbool(import_zp),
                workflow.OUTPUT_ATTACH: rbool(attach_og),
                workflow.OUTPUT_NEW_DATASET: (
                    wrap(output_ds[0]) if output_ds else wrap(workflow.NO)
                ),
                workflow.OUTPUT_NEW_SCREEN: (
                    wrap(output_sc[0]) if output_sc else wrap(workflow.NO)
                ),
                constants.results.OUTPUT_ATTACH_NEW_DATASET_ID: (
                    rlong(int(output_ds_id)) if output_ds_id else None
                ),
                constants.results.OUTPUT_ATTACH_NEW_SCREEN_ID: (
                    rlong(int(output_sc_id)) if output_sc_id else None
                ),
                constants.results.IMPORT_PLATE_LABEL_PREVIEW: rbool(
                    import_plate_label_preview),
                constants.results.PLATE_LABEL_PREVIEW_NAME: wrap(
                    plate_label_preview_name),
                workflow.OUTPUT_DUPLICATES: rbool(False),
                workflow.OUTPUT_RENAME: (
                    wrap(rename_pt) if (rename_enabled and rename_pt) else wrap(workflow.NO)
                ),
                workflow.OUTPUT_CSV_TABLE: rbool(uploadcsv),
                workflow.OUTPUT_ATTACH_FILE_OUTPUTS: rbool(attach_file_outputs),
                workflow.OUTPUT_ATTACH_FILE_OUTPUTS_TARGET: wrap(
                    file_output_target),
                workflow.OUTPUT_CREATE_ROIS: rbool(create_rois),
                workflow.ROI_LABEL_PATTERN: wrap(roi_label_pattern),
                workflow.ROI_SHAPE: wrap(roi_shape),
                workflow.ROI_COLOR: wrap(roi_color),
            }
        )
        if delete_label_images_after_rois:
            inputs[workflow.ROI_DELETE_LABEL_IMAGES] = rbool(True)
        if clear_existing_rois:
            inputs[workflow.ROI_CLEAR_EXISTING] = rbool(True)
            inputs[workflow.ROI_CLEAR_FILTER] = wrap(clear_roi_filter)
        
        # Remove None values for non-batched workflows
        inputs = {k: v for k, v in inputs.items() if v is not None}
        logger.debug(inputs)

        try:
            # Use runScript to execute
            proc = svc.runScript(script_id, inputs, None)
            omero_job_id = proc.getJob()._id
            msg = f"Started script {script_id} at {datetime.datetime.now()} with OMERO Job ID {unwrap(omero_job_id)}"
            logger.info(msg)

            # Register with OMERO.web Activities panel so the script run
            # shows up in the user's Activities view (bell icon).
            # Mirrors the pattern used by omeroweb/webclient/views.py::run_script().
            # The key must be str(proc) — a "ProcessCallback/UUID:..." Ice proxy
            # string — so the activities() poller recognises it as a script job.
            if "callback" not in request.session:
                request.session["callback"] = {}
            job_id = str(proc)
            request.session["callback"][job_id] = {
                "job_type": "script",
                "job_name": workflow_name,
                "start_time": str(datetime.datetime.now()),
                "status": "in progress",
            }
            request.session.modified = True

            return JsonResponse(
                {
                    "status": "success",
                    "message": f"Script {script_name} for {workflow_name} started successfully: {msg}",
                    "jobId": job_id,
                    "executionMode": execution_mode,
                    "warnings": launch_warnings,
                    "effectiveOptions": {
                        "createRois": create_rois,
                        "deleteLabelImagesAfterRois":
                            delete_label_images_after_rois,
                        "clearExistingRois": clear_existing_rois,
                        "clearRoiFilter": clear_roi_filter,
                        "importPlateLabelPreview":
                            import_plate_label_preview,
                        "plateLabelPreviewName": plate_label_preview_name,
                    },
                }
            )

        except Exception:
            return internal_error_response(
                logger, f"Starting script {script_name} for {workflow_name}",
                START_FAILED_MESSAGE, conn)

    except json.JSONDecodeError:
        logger.error("Invalid JSON data")
        return JsonResponse({"error": "Invalid JSON data"}, status=400)
    except Exception:
        return internal_error_response(
            logger, "Starting a workflow", START_FAILED_MESSAGE, conn)


@login_required()
@require_http_methods(["GET"])
def list_workflows(request, conn=None, **kwargs):
    """GET /api/analyzer/workflows/ → workflow names and their CPU/GPU policy.

    Returns ``{"workflows": [name, ...], "computeOptions": {name: {...}}}``
    (see ``workflow_compute_options``). The policy is read here, not with
    the cached descriptors, so a saved admin setting shows at the next page
    load, and regular users get it without the admin-only config endpoint.
    """
    try:
        config = _workflow_config()
        workflows = list(config.slurm_model_repos)
        compute_options = {
            name: workflow_compute_options(config, name) for name in workflows
        }
        return JsonResponse({
            "workflows": workflows,
            "computeOptions": compute_options,
        })
    except Exception:
        return internal_error_response(
            logger, "Listing workflows",
            "The workflows could not be listed. Contact your administrator if this repeats.",
            conn)


# The workflow settings the descriptor and list views need, read from the
# BIOMERO configuration without building a SlurmClient. Building one fetches
# and parses every configured descriptor (about 1.5 s for 20 workflows, even
# with GitHub answered from its own cache), which a name lookup or the list
# cannot afford on every request.
_WorkflowConfig = namedtuple(
    "_WorkflowConfig",
    ["slurm_model_repos", "slurm_model_use_gpu", "inject_gpu_flag"],
)
_config_lock = threading.Lock()
_client_lock = threading.Lock()
_config_cache = {"signature": None, "config": None, "client": None}


# Uses biomero's config helpers (get_config_paths, load_config,
# _get_config_value, _CONFIG_ENV_VARS) so the values match from_config; the
# parity test in test_analyzer_views guards that coupling. Other web workers
# notice a save by the files' time and size (st_mtime_ns).
def _config_signature():
    """Identify the configuration files and environment in effect now.

    Changes when an administrator saves the settings (the files change) or
    the overriding environment variable does; read once per request, this is
    a few ``stat`` calls.
    """
    files = []
    for path in SlurmClient.get_config_paths():
        try:
            stat = os.stat(path)
        except OSError:
            continue
        files.append((path, stat.st_mtime_ns, stat.st_size))
    env_names = SlurmClient._CONFIG_ENV_VARS[("SLURM", "inject_gpu_flag")]
    return (tuple(files), tuple(os.environ.get(n) for n in env_names))


def _parse_workflow_config():
    """Read the workflows from the configuration as ``from_config`` does."""
    configs = SlurmClient.load_config()
    models = {}
    for section_name in ("MODELS", "WORKFLOWS"):
        if configs.has_section(section_name):
            models.update(dict(configs.items(section_name)))
    repos, use_gpu = {}, {}
    for key, value in models.items():
        if key.endswith("_repo"):
            repos[key[:-len("_repo")]] = value
        elif key.endswith("_job"):
            continue
        elif key.endswith("_use_gpu"):
            use_gpu[key[:-len("_use_gpu")]] = (
                str(value).lower() in constants.TRUTHY_VALUES)
    inject_gpu_flag = SlurmClient._get_config_value(
        configs,
        section="SLURM",
        option="inject_gpu_flag",
        default=False,
        env_vars=SlurmClient._CONFIG_ENV_VARS[("SLURM", "inject_gpu_flag")],
        value_type=bool,
    )
    return _WorkflowConfig(repos, use_gpu, inject_gpu_flag)


def _current_config_locked():
    signature = _config_signature()
    if _config_cache["signature"] != signature:
        _config_cache.update(
            signature=signature, config=_parse_workflow_config(), client=None)
    return _config_cache["config"]


def _workflow_config():
    """Return the configured workflows, parsed again only when the files change."""
    with _config_lock:
        return _current_config_locked()


def _config_client():
    """Return a config-only SlurmClient for fetching a descriptor.

    Built once per web worker and configuration, without the descriptor
    lookups of ``init_workflows`` (``resolve_workflow_images=False``: the web
    only reads ``slurm_model_repos`` from it, never ``slurm_model_images``).
    It never opens a connection, so it is shared. The
    build runs under its own lock, so requests that only need the parsed
    workflows (the list, cache hits) are not held up by it, and a failed
    build is simply tried again by the next miss.
    """
    with _client_lock:
        with _config_lock:
            _current_config_locked()
            signature = _config_cache["signature"]
            client = _config_cache["client"]
        if client is not None:
            return client
        client = SlurmClient.from_config(
            config_only=True, resolve_workflow_images=False)
        with _config_lock:
            if _config_cache["signature"] == signature:
                _config_cache["client"] = client
        return client


def invalidate_workflow_config():
    """Forget the parsed configuration (an administrator just saved it)."""
    with _config_lock:
        _config_cache.update(signature=None, config=None, client=None)


def _is_versioned_url(url_or_name: str) -> bool:
    """Return True when the identifier points at a pinned GitHub tree ref."""
    return bool(url_or_name and "/tree/v" in str(url_or_name))


# Descriptor cache lifetimes: a pinned release is immutable, anything else
# may move. Constants, not settings: nobody needs to tune them, and a changed
# workflow version does not wait for them (the cache key holds the URL).
DESCRIPTOR_TTL_VERSIONED = 86400
DESCRIPTOR_TTL_UNVERSIONED = 3600
# The ``:stale`` copy answers when GitHub fails. It must end too, or members
# opening many version keys would fill the cache and evict real entries.
DESCRIPTOR_TTL_STALE = 30 * 86400

# Used when the site configures no real cache (OMERO.web's default is Django's
# DummyCache, which stores nothing). First choice is a file cache in the web
# user's own directory: shared by the web workers and kept over a restart, so
# the first Run load after a restart makes no GitHub request. A site cache
# (omero.web.caches) replaces both. The last fallback is per worker process.
DESCRIPTOR_CACHE_DIR = "biomero-descriptor-cache"
DESCRIPTOR_CACHE_MAX_ENTRIES = 5000
_local_descriptor_cache = LocMemCache("biomero-workflow-descriptors", {})
_file_descriptor_cache = None
_file_cache_lock = threading.Lock()
_file_cache_checked = False


def _build_file_descriptor_cache():
    """Return a FileBasedCache under ``<OMERODIR>/var``, or None when unusable.

    The directory must belong to the web user: FileBasedCache reads pickles,
    so a shared (world-writable) directory such as the temp directory is not
    acceptable. Django creates the directory with mode 0700.
    """
    omerodir = os.environ.get("OMERODIR")
    if not omerodir:
        logger.warning(
            "OMERODIR is not set: workflow descriptors are cached per web "
            "worker only (configure omero.web.caches to share them)")
        return None
    path = os.path.join(omerodir, "var", DESCRIPTOR_CACHE_DIR)
    try:
        os.makedirs(path, mode=0o700, exist_ok=True)
        if hasattr(os, "geteuid"):
            # An existing directory may be shared or writable by others.
            info = os.stat(path)
            if info.st_uid != os.geteuid() or info.st_mode & 0o022:
                logger.warning(
                    f"{path} is not private to the web user, caching per web "
                    "worker only")
                return None
        with tempfile.TemporaryFile(dir=path):
            pass
    except OSError as exc:
        logger.warning(
            f"Cannot use {path} for the descriptor cache, caching per web "
            f"worker only: {exc}")
        return None
    try:
        from importlib.metadata import version
        prefix = f"{version('omero-biomero')}-{version('biomero')}"
    except Exception as exc:
        logger.info(f"No version in the descriptor cache key prefix: {exc}")
        prefix = ""
    logger.info(f"Workflow descriptors are cached in {path}")
    # The version prefix keeps an upgraded install from reading entries of an older shape.
    return FileBasedCache(path, {
        "TIMEOUT": DESCRIPTOR_TTL_UNVERSIONED,
        "KEY_PREFIX": prefix,
        "OPTIONS": {"MAX_ENTRIES": DESCRIPTOR_CACHE_MAX_ENTRIES},
    })


def _descriptor_cache():
    """Return the cache for workflow descriptors.

    The site's default cache when it stores anything; else the file cache
    (shared by the web workers, kept over a restart); else a process-local one.
    """
    global _file_descriptor_cache, _file_cache_checked
    default = caches["default"]
    if not isinstance(default, DummyCache):
        return default
    with _file_cache_lock:
        if not _file_cache_checked:
            _file_descriptor_cache = _build_file_descriptor_cache()
            _file_cache_checked = True
        return _file_descriptor_cache or _local_descriptor_cache


def cached_descriptor(identifier, github_url, is_repo=False, no_cache=False):
    """Return a workflow descriptor from the cache, else from GitHub.

    The one lookup shared by the descriptor endpoint and the workflow start,
    so a start uses the descriptor the form was built from and makes no GitHub
    request on a hit. The key holds the URL, so a changed version reads a new
    entry at once; a failed fetch falls back to the ``:stale`` copy.

    Args:
        identifier: The configured workflow name, or the repository URL.
        github_url: The repository URL the descriptor is read from.
        is_repo: True when ``identifier`` is a ``?repo=`` URL, not a name.
        no_cache: Skip the read (the caller decides who may).

    Returns:
        (descriptor, "HIT" | "MISS" | "STALE"). The descriptor has
        ``githubUrl`` (and ``name`` for a configured workflow).

    Raises:
        Exception: The fetch error, when there is no stale copy.
    """
    cache = _descriptor_cache()
    cache_key = f"workflow_metadata:{identifier}:{github_url}"
    stale_key = f"{cache_key}:stale"
    if not no_cache:
        cached = _cache_get(cache, cache_key)
        if cached is not None:
            return cached, "HIT"
    try:
        client = _config_client()
        target = identifier
        if not is_repo and client.slurm_model_repos.get(identifier) != github_url:
            # The configuration changed between the lookup and the client:
            # fetch the URL the cache key names, not the client's own.
            target = github_url
        metadata = web_descriptor_lookup(client, target)
        if is_repo:
            enriched = {**metadata, "githubUrl": github_url}
        else:
            enriched = {**metadata, "name": identifier, "githubUrl": github_url}
    except Exception as e:
        # On GitHub rate-limit (or any transient error) try to serve stale data.
        stale = _cache_get(cache, stale_key)
        if stale is not None:
            logger.warning(
                f"GitHub error for {identifier!r} — serving stale cache: {e}")
            return stale, "STALE"
        raise
    ttl = (
        DESCRIPTOR_TTL_VERSIONED
        if _is_versioned_url(github_url)
        else DESCRIPTOR_TTL_UNVERSIONED
    )
    _cache_set(cache, cache_key, enriched, ttl)
    # Refresh the stale fallback so it survives future 429s (for 30 days).
    _cache_set(cache, stale_key, enriched, DESCRIPTOR_TTL_STALE)
    return enriched, "MISS"


def _cache_get(cache, key):
    """Read the cache; a broken cache is a miss, not a failed request."""
    try:
        return cache.get(key)
    except Exception as exc:
        logger.warning(f"Descriptor cache read failed: {exc}")
        return None


def _cache_set(cache, key, value, ttl):
    try:
        cache.set(key, value, ttl)
    except Exception as exc:
        logger.warning(f"Descriptor cache write failed: {exc}")


@login_required()
@require_http_methods(["GET"])
def get_workflow_metadata(request, conn=None, **kwargs):
    """
    GET /api/analyzer/workflows/<name>/   → descriptor for a configured workflow.
    GET /api/analyzer/workflows/?repo=URL → descriptor fetched directly from GitHub.

    Returns the biomero-schema descriptor dict enriched with ``githubUrl``.

    Caching strategy (see ``_descriptor_cache`` for where it is kept):
    - The key holds the workflow's configured repository URL, so changing a
      workflow's version in the admin settings reads a new entry at once.
    - Versioned URLs (/tree/vX.Y.Z) are immutable → 24-hour TTL.
    - Unversioned URLs                           → 1-hour TTL.
    - A separate ``*:stale`` key is stored for 30 days so that when GitHub
      returns a rate-limit error (429) the last known good data is served
      instead of a hard error.
    """
    workflow_name = kwargs.get("name")
    repo_url = request.GET.get("repo", "").strip()

    if not workflow_name and not repo_url:
        return JsonResponse(
            {"error": "Workflow name (URL segment) or ?repo= parameter required"},
            status=400,
        )

    if repo_url:
        refusal = repo_lookup_refusal(conn, repo_url)
        if refusal is not None:
            return refusal

    # Only admins may skip the cache; it protects the GitHub rate limit.
    no_cache = "no-cache" in request.headers.get("Cache-Control", "") and conn.isAdmin()

    try:
        # The key is known without building a SlurmClient, so a cached
        # descriptor is served from the parsed configuration alone.
        if repo_url:
            identifier, github_url = repo_url, repo_url
        else:
            repos = _workflow_config().slurm_model_repos
            if workflow_name not in repos:
                return JsonResponse({"error": "Workflow not found"}, status=404)
            identifier, github_url = workflow_name, repos[workflow_name]
        data, status = cached_descriptor(
            identifier, github_url, is_repo=bool(repo_url), no_cache=no_cache)
        response = JsonResponse(data)
        response["X-Cache"] = status
        return response
    except Exception as e:
        # Only core's not-found and rate-limit messages are shown; anything else gets a fixed sentence
        # and the exception stays in the log.
        if str(e).startswith(SHOWN_DESCRIPTOR_ERRORS):
            logger.error(
                f"Error fetching metadata for workflow {workflow_name or repo_url}: {str(e)}"
            )
            return JsonResponse({"error": str(e)}, status=502)
        return internal_error_response(
            logger, f"Fetching metadata for workflow {workflow_name or repo_url}",
            "The workflow description could not be loaded. Contact your administrator if this repeats.",
            conn, status=502)


# One request reads at most this many scripts; the page asks for one at a time.
MAX_SCRIPT_IDS_PER_REQUEST = 25

# Script details change only when the script file does, so they are kept per
# script ID and file hash. Plain `getParams` runs the script on the processor
# for every call (the BIOMERO scripts are dynamic), which a page load cannot
# afford repeatedly.
SCRIPT_DETAILS_TTL = 24 * 3600


def _script_name_only(script_id, script):
    """The entry for a script whose details are not read."""
    return {
        "id": script_id,
        "name": script.name.replace("_", " "),
        "description": "No description available",
        "authors": "Unknown",
        "version": "Unknown",
    }


def _script_details(script_id, params):
    return {
        "id": script_id,
        "name": params.name.replace("_", " "),
        "description": unwrap(params.description)
        or "No description available",
        "authors": ", ".join(params.authors) if params.authors else "Unknown",
        "version": params.version or "Unknown",
    }


@login_required()
@require_http_methods(["GET"])
def get_workflows(request, conn=None, **kwargs):
    """GET /api/analyzer/scripts/?script_ids=1,2 -> name, description,
    authors and version of each script.

    One ``getParams`` attempt per script, and none after the script
    processor reported it is unavailable: the answer then holds the names
    only and ``processor_available: false`` (the page shows one notice and
    stops asking). Read details are kept in the descriptor cache per script ID
    and file hash.
    """
    script_ids = request.GET.get("script_ids", "").split(",")
    script_ids = [int(id) for id in script_ids if id.isdigit()]
    if len(script_ids) > MAX_SCRIPT_IDS_PER_REQUEST:
        return JsonResponse(
            {"error": f"At most {MAX_SCRIPT_IDS_PER_REQUEST} scripts per request."},
            status=400,
        )

    script_menu_data = []
    error_logs = []
    processor_available = True
    cache = _descriptor_cache()

    scriptService = conn.getScriptService()

    for script_id in script_ids:
        try:
            script = conn.getObject("OriginalFile", script_id)
            if script is None:
                error_logs.append(f"Script {script_id} not found")
                continue
            if not processor_available:
                script_menu_data.append(_script_name_only(script_id, script))
                continue

            try:
                file_hash = script.getHash()
            except Exception:
                file_hash = None  # not cacheable without the file hash
            cache_key = (
                f"script_details:{script_id}:{file_hash}" if file_hash else None
            )
            cached = _cache_get(cache, cache_key) if cache_key else None
            if cached is not None:
                script_menu_data.append(cached)
                continue

            try:
                params = scriptService.getParams(script_id)
            except omero.NoProcessorAvailable:
                logger.warning(
                    "No script processor available; script details are not read"
                )
                processor_available = False
                script_menu_data.append(_script_name_only(script_id, script))
                continue
            except Exception as e:
                if "Can't find params" in str(e):
                    logger.warning(
                        f"Script {script_id} ({script.name}) requires SLURM cluster connection which is unavailable"
                    )
                    # Informative fallback data for SLURM scripts (not cached)
                    params = type('MockParams', (), {
                        'name': script.name.replace('_', ' '),
                        'description': 'SLURM cluster connection required but unavailable. Please ensure the SLURM cluster is running and accessible.',
                        'authors': ['BIOMERO'],
                        'version': 'Unknown (SLURM offline)'
                    })()
                    script_menu_data.append(_script_details(script_id, params))
                    continue
                logger.exception(
                    f"Failed to get params for script {script_id} ({script.name})"
                )
                script_menu_data.append(_script_name_only(script_id, script))
                continue

            if params is None:
                script_menu_data.append(_script_name_only(script_id, script))
                continue
            logger.info(f"Fetched params for script {script_id}: {params}")
            script_data = _script_details(script_id, params)
            if cache_key:
                _cache_set(cache, cache_key, script_data, SCRIPT_DETAILS_TTL)
            script_menu_data.append(script_data)
        except Exception:
            logger.exception(f"Error fetching script details for script {script_id}")
            error_logs.append(
                f"Script {script_id} could not be read. Contact your administrator if this repeats."
            )

    return JsonResponse({
        "script_menu": script_menu_data,
        "error_logs": error_logs,
        "processor_available": processor_available,
    })


def prepare_workflow_parameters(workflow_name, params):
    """
    Coerce numeric workflow params to the correct Python type before wrap().

    Blueprint's NumericInput can store a mid-edit string (e.g. "0.", "1.0")
    in formData; wrap() would produce the wrong OMERO rtype for those.
    int(float(val)) handles "1.0" -> 1 since int("1.0") raises ValueError.
    """
    try:
        # The descriptor the form was built from: no GitHub request on a hit.
        repos = _workflow_config().slurm_model_repos
        if workflow_name not in repos:
            logger.warning(
                f"Workflow {workflow_name} not found in BIOMERO config"
            )
            return params

        metadata, _ = cached_descriptor(workflow_name, repos[workflow_name])
    except Exception as e:
        logger.warning(
            f"Could not fetch workflow metadata for {workflow_name}: {e}"
        )
        return params

    # File-attachment types must be routed as OMERO FileAnnotation IDs (rlong),
    # not wrapped as generic values. Rename them to FILE_{key} so the
    # inputs-construction block below picks them up via the rlong path.
    _FILE_ATTACHMENT_TYPES = ('file', 'array', 'measurement', 'executable')

    # Coerce each param to the type declared in the descriptor
    inputs_spec = metadata.get("inputs", [])
    coerced = dict(params)
    keys_to_rename = {}  # file-attachment params: old_key -> FILE_{old_key}
    for inp in inputs_spec:
        key = inp.get("id")
        type_ = inp.get("type", "")
        if key not in coerced:
            continue
        val = coerced[key]
        # File-attachment params: mark for renaming; skip numeric coercion
        if type_ in _FILE_ATTACHMENT_TYPES:
            keys_to_rename[key] = f"FILE_{key}"
            continue
        try:
            if type_ in ("integer", "Integer"):
                coerced[key] = int(float(val))  # handle "1.0" -> 1
            elif type_ in ("float", "Float"):
                coerced[key] = float(val)
            elif type_ in ("Number", "number"):
                # Use the default-value's Python type to decide int vs float
                default_val = inp.get("default-value")
                if isinstance(default_val, float):
                    coerced[key] = float(val)
                else:
                    coerced[key] = int(float(val))
        except (ValueError, TypeError) as coerce_err:
            logger.warning(
                f"Could not coerce param {key}={val!r} to {type_}: {coerce_err}"
            )
        else:
            logger.info(f"Converted {key}: {val!r} -> {coerced[key]!r} ({type_})")
    # Apply file-attachment renames so downstream routing uses FILE_ prefix
    for old_key, new_key in keys_to_rename.items():
        coerced[new_key] = coerced.pop(old_key)
        logger.info(f"Routing file-attachment param {old_key!r} -> {new_key!r} (will be sent as rlong IDs)")
    return coerced


@login_required()
def get_slurm_status(request, conn=None, **kwargs):
    """
    Check SLURM cluster availability and get workflow version information.
    """
    import logging
    logger = logging.getLogger(__name__)
    
    # Use the main workflow script name - same approach as run_workflow_script
    script_name = constants.RUN_WF_SCRIPT  # Contains all workflow version info
    
    logger.info(f"Starting SLURM status check for script: {script_name}")
    roi_capability = {
        "available": False,
        "reason": "ROI capability could not be checked.",
    }
    
    try:
        scriptService = conn.getScriptService()
        
        # Find the script by name (same approach as run_workflow_script)
        scripts = scriptService.getScripts()
        roi_capability = get_roi_script_capability(scriptService, scripts)
        # The stored check answers without waiting for the cluster; a worker
        # without the check script gets the older check below.
        stored = cluster_status.stored_status(
            scriptService, scripts,
            refresh=request.GET.get("refresh") in ("1", "true")
            if hasattr(request, "GET") else False)
        if stored is not None:
            stored.setdefault(
                "last_checked", datetime.datetime.now().isoformat())
            stored["capabilities"] = {"roi_postprocessing": roi_capability}
            return JsonResponse(stored)
        script = None
        for s in scripts:
            if unwrap(s.getName()) == script_name:
                script = s
                break

        if not script:
            error_msg = f"SLURM script '{script_name}' not found on server"
            logger.error(error_msg)
            return JsonResponse({
                "status": "offline",
                "message": error_msg,
                "last_checked": datetime.datetime.now().isoformat(),
                "icon": "error",
                "intent": "danger",
                "workflow_versions": {},
                "capabilities": {"roi_postprocessing": roi_capability},
            })
        
        # Get the script ID and fetch params
        script_id = int(unwrap(script.id))
        logger.info(f"Found script with ID: {script_id}")
        
        params = scriptService.getParams(script_id)
        logger.info(f"Retrieved script parameters successfully")
        logger.info(f"Retrieved script parameters")
        
        # Extract workflow versions from params
        workflow_versions = {}
        
        # Parse the params inputs to find workflow versions
        if hasattr(params, 'inputs') and params.inputs:
            for key, param in params.inputs.items():
                # Look for version parameters (e.g., "stardist_Version", "cellpose_Version")
                if key.endswith('_Version') and hasattr(param, 'values') and param.values:
                    # Extract workflow name (remove "_Version" suffix)
                    workflow_name = key.replace('_Version', '')
                    
                    # Extract available versions from the values list
                    versions = []
                    if hasattr(param.values, '_val'):
                        for version_obj in param.values._val:
                            if hasattr(version_obj, '_val'):
                                versions.append(version_obj._val)
                    
                    if versions:
                        workflow_versions[workflow_name] = {
                            'available_versions': versions,
                            'latest_version': versions[0] if versions else None  # Assume first is latest
                        }
        
        # Count workflow statuses for better messaging
        total_workflows = len(workflow_versions)
        ready_workflows = sum(1 for versions in workflow_versions.values() 
                            if versions['latest_version'] and versions['latest_version'].strip())
        unavailable_workflows = total_workflows - ready_workflows
        
        if unavailable_workflows == 0:
            status_message = f"SLURM cluster is available. {ready_workflows} workflows ready."
        else:
            status_message = f"SLURM cluster is available. {ready_workflows} ready, {unavailable_workflows} unavailable."
        
        status = {
            "status": "online",
            "message": status_message,
            "last_checked": datetime.datetime.now().isoformat(),
            "icon": "tick-circle",
            "intent": "success",
            "workflow_versions": workflow_versions,
            "capabilities": {"roi_postprocessing": roi_capability},
        }
        
        logger.info(f"SLURM status check successful. Status: {status['status']}, Workflows: {total_workflows}")
        
    except Exception as e:
        error_msg = str(e)
        logger.error(f"SLURM status check failed: {error_msg}", exc_info=True)
        if "NoValidConnectionsError" in error_msg or "Connection refused" in error_msg or "timed out" in error_msg.lower():
            status = {
                "status": "offline",
                "message": "SLURM cluster is offline or unreachable",
                "last_checked": datetime.datetime.now().isoformat(),
                "icon": "error",
                "intent": "danger",
                "workflow_versions": {}
            }
        elif "Can't find params" in error_msg or "ValidationException" in error_msg:
            # Script crashed on load — SLURM may be fine but the script has an error
            status = {
                "status": "unknown",
                "message": "Run-workflow script failed to load — check script logs for details",
                "last_checked": datetime.datetime.now().isoformat(),
                "icon": "warning-sign",
                "intent": "warning",
                "workflow_versions": {}
            }
        else:
            status = {
                "status": "unknown",
                # Members see no raw exception text (OMERO.biomero#142)
                "message": "SLURM status check failed; see the server log",
                "last_checked": datetime.datetime.now().isoformat(),
                "icon": "warning-sign",
                "intent": "warning",
                "workflow_versions": {}
            }
    
    status.setdefault(
        "capabilities", {"roi_postprocessing": roi_capability})
    return JsonResponse(status)


@login_required()
@require_http_methods(["GET"])
def get_attachments(request, conn=None, **kwargs):
    """
    Return OMERO file annotations (attachments) accessible to the current user.

    Query params:
        format   (repeatable) — filter by file extension, e.g. ?format=csv&format=parquet
        search   — substring match on file name (case-insensitive)
        group    — OMERO group ID to query in; defaults to the user's active group

    Response shape:
        {
            "attachments": [
                {
                    "id": 42,
                    "name": "measurements.csv",
                    "size": 1234,
                    "mimetype": "text/csv",
                    "extension": "csv",
                    "parents": [
                        {"type": "Image", "id": 7, "name": "my_image.tif"}
                    ]
                },
                ...
            ]
        }
    """
    formats = [f.lower() for f in request.GET.getlist("format") if f]
    search = (request.GET.get("search") or "").strip().lower()
    group_id = request.GET.get("group")

    try:
        if group_id is not None:
            try:
                conn.setGroupForSession(int(group_id))
            except Exception as e:
                logger.warning(f"get_attachments: could not switch to group {group_id}: {e}")

        # listFileAnnotations() uses loadSpecifiedAnnotations which:
        # - loads OriginalFile objects (so getName/getSize work without lazy loading)
        # - excludes companion files and original metadata by default
        # - respects the current group session set above
        filtered = []
        for ann in conn.listFileAnnotations():
            orig_file = ann.getFile()
            if orig_file is None:
                continue

            name = orig_file.getName() or ""
            ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""

            if formats and ext not in formats:
                continue
            if search and search not in name.lower():
                continue

            filtered.append(ann)

        if not filtered:
            return JsonResponse({"attachments": []})

        # Bulk-fetch parent links using conn.getAnnotationLinks() — the built-in
        # omero-py gateway method that properly passes SERVICE_OPTS (including group
        # context) and wraps IDs as rlong. One call per object type.
        ann_ids = [ann.getId() for ann in filtered]
        parent_map = {}   # ann_id -> [{"type": ..., "id": ..., "name": ...}]
        linked_by_map = {}  # ann_id -> full name of the person who created the first link found

        for obj_type in ("Image", "Dataset", "Project", "Plate", "Screen"):
            try:
                for link in conn.getAnnotationLinks(obj_type, ann_ids=ann_ids):
                    child = link.getChild()
                    parent = link.getParent()
                    if child is None or parent is None:
                        continue
                    cid = child.getId()
                    parent_map.setdefault(cid, []).append({
                        "type": obj_type,
                        "id": parent.getId(),
                        "name": parent.getName() or "",
                    })
                    if cid not in linked_by_map:
                        lowner = link.getOwner()
                        linked_by_map[cid] = lowner.getFullName() if lowner else None
            except Exception:
                pass  # object type may not expose annotation links

        attachments = []
        for ann in filtered:
            orig_file = ann.getFile()
            name = orig_file.getName() or ""
            ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
            ann_id = ann.getId()
            ann_date = ann.getDate()
            ann_owner = ann.getOwner()
            attachments.append({
                "id": ann_id,
                "file_id": orig_file.getId(),
                "name": name,
                "size": orig_file.getSize(),
                "mimetype": orig_file.getMimetype() or "",
                "extension": ext,
                "ns": ann.getNs() or "",
                "description": ann.getDescription() or "",
                "date": ann_date.isoformat() if ann_date else None,
                "owner": ann_owner.getFullName() if ann_owner else None,
                "linked_by": linked_by_map.get(ann_id),
                "parents": parent_map.get(ann_id, []),
            })

        return JsonResponse({"attachments": attachments})

    except Exception:
        return internal_error_response(
            logger, "Listing attachments",
            "The attachments could not be loaded. Contact your administrator if this repeats.",
            conn)


@login_required()
@require_http_methods(["GET"])
def get_object_annotations(request, conn=None, **kwargs):
    """
    Return file annotations attached to a specific OMERO object.
    Used by the "By Parent" tree browser to lazily load annotations per node.

    Query params:
        object_type  — one of: Project, Dataset, Image, Plate, Screen
        object_id    — integer ID of the object

    Response shape:
        {"annotations": [{"id", "name", "size", "mimetype", "extension"}, ...]}
    """
    ALLOWED_TYPES = {"Project", "Dataset", "Image", "Plate", "Screen"}

    object_type = (request.GET.get("object_type") or "").strip()
    if object_type not in ALLOWED_TYPES:
        return JsonResponse({"error": f"Invalid object_type. Must be one of: {', '.join(sorted(ALLOWED_TYPES))}"}, status=400)

    try:
        object_id = int(request.GET.get("object_id", ""))
    except (ValueError, TypeError):
        return JsonResponse({"error": "object_id must be an integer"}, status=400)

    try:
        obj = conn.getObject(object_type, object_id)
        if obj is None:
            return JsonResponse({"error": f"{object_type} {object_id} not found"}, status=404)

        annotations = []
        for ann in obj.listAnnotations():
            # Only file annotations
            if ann.OMERO_TYPE != omero.model.FileAnnotationI:
                continue
            orig_file = ann.getFile()
            if orig_file is None:
                continue
            name = orig_file.getName() or ""
            ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
            ann_date = ann.getDate()
            ann_owner = ann.getOwner()
            annotations.append({
                "id": ann.getId(),
                "file_id": orig_file.getId(),
                "name": name,
                "size": orig_file.getSize(),
                "mimetype": orig_file.getMimetype() or "",
                "extension": ext,
                "ns": ann.getNs() or "",
                "description": ann.getDescription() or "",
                "date": ann_date.isoformat() if ann_date else None,
                "owner": ann_owner.getFullName() if ann_owner else None,
            })

        # Enrich with linked_by from annotation links
        if annotations:
            ann_ids_list = [a["id"] for a in annotations]
            linked_by_map = {}
            try:
                for link in conn.getAnnotationLinks(object_type, ann_ids=ann_ids_list):
                    child = link.getChild()
                    if child and child.getId() not in linked_by_map:
                        lowner = link.getOwner()
                        linked_by_map[child.getId()] = lowner.getFullName() if lowner else None
            except Exception:
                pass
            for a in annotations:
                a["linked_by"] = linked_by_map.get(a["id"])

        return JsonResponse({"annotations": annotations})

    except Exception:
        return internal_error_response(
            logger, "Listing object annotations",
            "The annotations could not be loaded. Contact your administrator if this repeats.",
            conn)
